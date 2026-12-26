"""One process owns discovery and job execution; SQLite persists every work item."""
from . import away as away_metadata
import asyncio
import copy
import hashlib
import json
import logging
import time
from pathlib import Path
import httpx
from .adapters import Clip,Whisper,session_id
from .media import Media,atomic_json,digest_file

log=logging.getLogger("pinespeak.worker")

def transient_provider_error(error):
    """Retry transport/service outages; malformed input and source errors stay finite."""
    if isinstance(error,httpx.HTTPStatusError):
        return error.response.status_code in (408,429) or 500<=error.response.status_code<600
    return isinstance(error,(httpx.TimeoutException,httpx.NetworkError,httpx.RemoteProtocolError))

class DeviceUnavailable(RuntimeError):
    """The existing Clip owner could not confirm a live device connection."""

class Worker:
    def __init__(self,config,store):
        self.config,self.store=config,store
        self.media=Media(config,store)
        self.clip,self.whisper=Clip(config.clip_url,self.media.resume_file),Whisper(config)
        self.status={"state":"unknown"}
        self.error=None
        self.last_seen=None
        self.last_checked=None
        self.checking=False
        self.connected=False
        self.next_presence=0
        self.presence_task=None
        self.next_import=0
        self.next_reconcile=0
        self.import_report=None
        self.next_poll=0
        self.failures=0
        self.task=None
        self.device_task=None
        self.device_job=None
        self.transcription_job=None
        self.discovering=False
        self.inventory_ready=False
        self.last_discovered=None
        self.last_inventory=[]
        self.inventory_receipt=None
        self.inventory_sequence=0
        self.last_synced=None
        self.last_transcribed=None
        self.operation=asyncio.Lock()
        self.live_link=None

    def presence(self):
        now=time.time()
        busy=self.operation.locked() or bool(self.live_link and self.live_link.active)
        stale=self.last_seen is None or now-self.last_seen>self.config.presence_stale_after
        # A long transfer keeps the last confirmed connection until it returns.
        # A long status/reconnect attempt never makes an old sighting look fresh.
        connected=self.connected and (not stale or (busy and not self.checking))
        availability="online" if connected else ("checking" if self.checking else
            ("offline" if self.last_checked is not None else "unknown"))
        return {"status":self.status,"error":self.error,"connected":connected,
                "availability":availability,"last_seen":self.last_seen,"last_checked":self.last_checked,
                "checking":self.checking,"busy":busy,"stale":stale and not connected,
                "retry_at":None if connected else (self.next_presence or None),
                "poll_interval":self.config.presence_interval,"automation":self.automation()}

    def automation(self):
        """Small read-only snapshot; background work never depends on a client UI."""
        with self.store.connection() as db:
            rows=db.execute("SELECT kind,state,count(*) AS n FROM jobs GROUP BY kind,state").fetchall()
        pending={"sync":0,"transcribe":0}
        waiting=failed=0
        for row in rows:
            if row["state"] in ("queued","awaiting_retry","waiting_for_device","synchronizing","preprocessing","transcribing"):
                pending["transcribe" if row["kind"]=="transcribe" else "sync"]+=row["n"]
            if row["state"]=="waiting_for_device":waiting+=row["n"]
            if row["state"]=="failed":failed+=row["n"]
        enabled=self.config.scheduler and not self.config.legacy_scheduler
        live=bool(self.live_link and self.live_link.active)
        if live:device_phase="paused_live_link"
        elif self.discovering:device_phase="discovering"
        elif self.device_job:device_phase="discovering" if self.device_job["kind"]=="discover" else "synchronizing"
        elif self.checking:device_phase="checking"
        elif self.status.get("state") in ("RECORDING","PAUSED"):device_phase="recording"
        elif not self.connected:device_phase="waiting_for_device"
        else:device_phase="idle" if enabled else "manual"
        transcription_phase="transcribing" if self.transcription_job else ("paused_live_link" if live and pending["transcribe"] else "idle")
        phase=device_phase
        if transcription_phase=="transcribing" and device_phase not in ("discovering","synchronizing"):
            phase="transcribing"
        return {"enabled":enabled,"background":True,"phase":phase,
                "device_phase":device_phase,"transcription_phase":transcription_phase,
                "pending_sync":pending["sync"],"pending_transcriptions":pending["transcribe"],
                "waiting_for_device":waiting,"failed":failed,
                "last_discovered":self.last_discovered,"last_synced":self.last_synced,
                "last_transcribed":self.last_transcribed,
                "active_session_id":self.device_job.get("session_id") if self.device_job else None,
                "active_recording_id":self.transcription_job.get("recording_id") if self.transcription_job else None}

    def note_status(self,status):
        previous=self.connected
        prior_state=self.status.get("state")
        was_recording=prior_state in ("RECORDING","PAUSED") or (
            self.status.get("recording") and prior_state!="STREAMING")
        if was_recording and status.get("state")=="IDLE" and not status.get("recording"):
            self.next_poll=0
        self.status=status
        self.connected=True
        self.last_seen=self.last_checked=time.time()
        self.error=None
        self.store.resume_device_jobs()
        if not previous:
            self.inventory_ready=False
            self.resume_return_retries()
            self.next_poll=0
            with self.store.connection() as db:
                self.store.event(db,"device.connected",{"device_id":"Clip_B1FB","last_seen":self.last_seen})
                away_metadata.connected(db,"Clip_B1FB",self.last_seen)

    def resume_return_retries(self, fresh_inventory=False):
        # A real return retries immediately. A quick flap can be hidden by the
        # owner's reconnect: complete idle inventory may retry only after the
        # existing bounded backoff, never on every successful status read.
        # Source validation failures and explicit cancellations remain visible.
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows=db.execute("""SELECT min(j.id) AS id FROM jobs j WHERE j.kind IN ('sync','discover')
                AND j.state='failed' AND json_extract(j.payload,'$.retry_on_return')=1
                AND (?=0 OR j.available_at<=?)
                AND NOT EXISTS (SELECT 1 FROM recordings r WHERE r.trashed_at IS NOT NULL
                  AND (r.id=j.recording_id OR r.session_id=j.session_id))
                AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.id=j.session_id
                  AND s.state IN ('deleting','device_deleted','delete_unconfirmed'))
                AND NOT EXISTS (SELECT 1 FROM jobs other WHERE other.id!=j.id AND other.kind=j.kind
                  AND (other.session_id=j.session_id OR j.kind='discover')
                  AND other.state IN ('queued','waiting_for_device','awaiting_retry','synchronizing'))
                GROUP BY j.kind,j.session_id""",(int(fresh_inventory),time.time())).fetchall()
            for row in rows:
                db.execute("""UPDATE jobs SET state='queued',attempts=0,error=NULL,updated_at=?,available_at=?,
                    payload=json_remove(payload,'$.retry_on_return') WHERE id=?""",(time.time(),time.time(),row["id"]))
                self.store.event(db,"job.resumed",{"job_id":row["id"],"reason":
                    "fresh_inventory_after_transfer_failure" if fresh_inventory else "device_returned_after_transfer_failure"})
        return len(rows)

    def reconcile_local_transcriptions(self):
        # Covers interruption after a verified import but before enqueueing its
        # transcript. The deterministic job key preserves failed/cancelled work.
        with self.store.connection() as db:
            rows=db.execute("SELECT * FROM recordings WHERE machine_text IS NULL AND trashed_at IS NULL").fetchall()
        for raw in rows:
            row=self.store.decode(raw)
            if not row["metadata"].get("verification_error"):
                self.queue_transcription(row)

    def note_unavailable(self,error):
        changed=self.connected or self.last_checked is None
        self.connected=False
        self.inventory_ready=False
        self.status={"state":"unavailable"}
        self.last_checked=time.time()
        self.error=str(error)[:300] or "Clip is out of range or powered off"
        self.store.wait_for_device(error=self.error)
        if changed:
            with self.store.connection() as db:
                self.store.event(db,"device.disconnected",{"device_id":"Clip_B1FB","last_seen":self.last_seen})
                away_metadata.disconnected(db,"Clip_B1FB",self.last_seen,self.last_checked)

    async def refresh_status(self):
        self.checking=True
        try:
            observer=getattr(self,"button_link",None)
            snapshot=getattr(observer,"last_snapshot",None)
            recent=time.time()-getattr(observer,"last_snapshot_at",0)
            if (snapshot and 0<=recent<=1.5 and snapshot.get("connected") is True
                    and snapshot.get("state") in ("RECORDING","PAUSED")):
                # Fresh notifications already prove the SD recorder is busy.
                # Avoid repeated GSTAT/LIST traffic during a physical utterance.
                status={**self.status,"connected":True,"state":snapshot["state"],
                        "recording":True,"session":snapshot.get("session_id")}
            else:
                status=await self.clip.status()
            if not isinstance(status,dict) or not status.get("state") or status.get("connected") is False:
                raise RuntimeError("Clip did not confirm a live connection")
            if str(status["state"]).lower() in ("unavailable","disconnected","offline"):
                raise RuntimeError("Clip is disconnected")
            self.note_status(status)
            return status
        except Exception as exc:
            self.note_unavailable(exc)
            raise DeviceUnavailable(self.error) from exc
        finally:
            self.checking=False
            self.next_presence=time.time()+self.config.presence_interval

    async def poll_presence(self):
        # This task continues during local Whisper inference. All Bluetooth
        # requests still go through Clip Control and the one operation lock.
        while True:
            try:
                if ((self.config.scheduler or self.config.device_operations) and not self.config.legacy_scheduler
                        and not (self.live_link and self.live_link.active)
                        and time.time()>=self.next_presence and not self.operation.locked()):
                    async with self.operation:
                        try:
                            await self.refresh_status()
                        except DeviceUnavailable:
                            log.info("device_away; retrying in %ss",self.config.presence_interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("presence_loop_error")
                self.next_presence=time.time()+self.config.presence_interval
            await asyncio.sleep(1)

    def queue_transcription(self,row,force=False,priority=0):
        if row.get("trashed"):
            raise ValueError("Restore this recording before transcription")
        if row["metadata"].get("verification_error"):
            raise ValueError("Audio source is unverified; synchronize it before transcription")
        import uuid
        key="transcribe:"+row["id"]+":"+row["digest"]+":"+self.config.model+":"+self.config.language
        if force:
            key+=":"+uuid.uuid4().hex
        return self.store.enqueue("transcribe",key,recording_id=row["id"],
                                  payload={"digest":row["digest"]},priority=priority)

    def queue_sync(self,sid,force=False):
        session_id(sid)
        row=self.store.session(sid)
        fingerprint=row["fingerprint"] if row else "unknown"
        key="sync:"+sid+":"+hashlib.sha256(fingerprint.encode()).hexdigest()
        if force:
            import uuid
            key+=":"+uuid.uuid4().hex
        return self.store.enqueue("sync",key,session_id=sid)

    async def discover(self):
        self.discovering=True
        self.inventory_ready=False
        try:
            return await self._discover()
        finally:
            self.discovering=False

    async def inventory_observation(self):
        # This endpoint reads the existing owner journal; it never connects or
        # sends device commands. A missing observer cannot block library sync.
        observer=getattr(self,"button_link",None)
        if observer is None:
            return None
        try:
            return await observer.journal()
        except Exception:
            return None

    def publish_inventory_receipt(self,before,after,started,sessions):
        def stable_key(value):
            if (not isinstance(value,dict) or value.get("connected") is not True
                    or value.get("state")!="IDLE" or not isinstance(value.get("boot_id"),str)
                    or not value["boot_id"]):
                return None
            numbers=[value.get("connection_epoch"),value.get("cursor"),value.get("errors",0)]
            if any(not isinstance(item,int) or isinstance(item,bool) or item<0 for item in numbers):
                return None
            return (value["boot_id"],*numbers)
        key=stable_key(before)
        if key is None or key!=stable_key(after):
            return
        # Publish once, with no shared mutable inventory references. Consumers
        # compare the sequence; an invalid later observation cannot refresh it.
        self.inventory_sequence+=1
        self.inventory_receipt={"sequence":self.inventory_sequence,
            "started_monotonic":started,"observed_monotonic":time.monotonic(),"observed_at":time.time(),
            "boot_id":key[0],"connection_epoch":key[1],"cursor":key[2],
            "items":copy.deepcopy(sessions)}

    async def _discover(self):
        await self.refresh_status()
        if self.status.get("recording") or self.status.get("state")!="IDLE" or self.status.get("sync"):
            return False
        started=time.monotonic()
        before=await self.inventory_observation()
        if (isinstance(before,dict) and before.get("connected") is True
                and before.get("state") in ("RECORDING","PAUSED")):
            self.note_status({**self.status,"state":before["state"],"recording":True})
            return False
        sessions=await self.clip.sessions()
        after=await self.inventory_observation() if before is not None else None
        self.store.reconcile_device_deletions(sessions)
        self.note_status(self.status)
        for item in sessions:
            sid=session_id(str(item["id"]))
            if item.get("recording") or item.get("state") in ("RECORDING","PAUSED"):
                continue
            self.store.session(sid,item)
            row=self.store.session(sid)
            if row["state"] not in ("complete","deleting","device_deleted","delete_unconfirmed") and not self.store.is_trashed_session(sid):
                self.queue_sync(sid)
        self.last_inventory=copy.deepcopy(sessions)
        self.last_discovered=time.time()
        self.inventory_ready=True
        previous_receipt=self.inventory_receipt
        self.publish_inventory_receipt(before,after,started,sessions)
        current_receipt=self.inventory_receipt
        if current_receipt is not previous_receipt:
            with self.store.connection() as db:
                away_metadata.inventory(db,"Clip_B1FB",current_receipt["items"],current_receipt["observed_at"])
        returned=bool(previous_receipt and current_receipt is not previous_receipt and
            (previous_receipt["boot_id"],previous_receipt["connection_epoch"])!=
            (current_receipt["boot_id"],current_receipt["connection_epoch"]))
        # One complete inventory in a new owner/connection generation proves a
        # return even if SDK reconnect hid the outage from status polling.
        self.resume_return_retries(fresh_inventory=not returned)
        return True

    async def execute(self,job):
        slot="transcription_job" if job["kind"]=="transcribe" else "device_job"
        setattr(self,slot,job)
        try:
            await self._execute(job)
        finally:
            setattr(self,slot,None)

    async def _execute(self,job):
        transfer_pending=False
        try:
            if job["kind"]=="discover":
                if await self.discover() is False:
                    self.store.transition(job["id"],"awaiting_retry","Device is busy",3,refund_attempt=True)
                else:
                    self.store.transition(job["id"],"completed")
            elif job["kind"]=="sync":
                status=await self.refresh_status()
                if status.get("recording") or status.get("state")!="IDLE" or status.get("sync"):
                    self.store.transition(job["id"],"awaiting_retry","Device is busy",3,refund_attempt=True)
                    return
                if not self.store.session(job["session_id"]):
                    await self.discover()
                transfer_pending=True
                await self.clip.sync(job["session_id"])
                transfer_pending=False
                self.note_status(self.status)
                row=await asyncio.to_thread(self.media.import_synced,job["session_id"])
                self.store.session(job["session_id"],state="complete")
                if row["machine_text"] is None:
                    self.queue_transcription(row)
                self.store.transition(job["id"],"completed")
                self.last_synced=time.time()
                with self.store.connection() as db:
                    db.execute("UPDATE jobs SET payload=json_remove(payload,'$.retry_on_return') WHERE kind='sync' AND session_id=?",(job["session_id"],))
            elif job["kind"]=="transcribe":
                row=self.store.get(job["recording_id"])
                path=self.media.audio(row["id"])
                if row["digest"]!=job["payload"]["digest"] or await asyncio.to_thread(digest_file,path)!=row["digest"]:
                    raise ValueError("Recording changed before transcription")
                artifact=self.media.artifact(job)
                if artifact.exists():
                    result=json.loads(artifact.read_text())
                else:
                    result=await self.whisper.transcribe(path,
                        lambda:self.store.transition(job["id"],"transcribing"))
                    if await asyncio.to_thread(digest_file,path)!=row["digest"]:
                        raise ValueError("Recording changed during transcription")
                    result={"text":result["text"],"provider_response":result,"digest":row["digest"],
                            "model":self.config.model,"language":self.config.language}
                    await asyncio.to_thread(atomic_json,artifact,result)
                if result.get("digest")!=row["digest"]:
                    raise ValueError("Saved result belongs to another audio revision")
                self.store.finish_transcript(job,result["text"],result["model"],result["language"])
                self.last_transcribed=time.time()
            else:
                raise ValueError("Unknown job kind")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            offline=isinstance(exc,DeviceUnavailable)
            if job["kind"] in ("sync","discover") and not offline and not isinstance(exc,ValueError):
                # A partial transfer can mean a lost link or an actual source
                # error. Confirm absence before suspending its retry budget.
                try:
                    await self.refresh_status()
                except DeviceUnavailable:
                    offline=True
            if offline and job["kind"] in ("sync","discover"):
                self.store.wait_for_device(job["id"],self.error,refund_attempt=True)
                return
            progressed=bool(getattr(exc,"progress",False)) and job["kind"]=="sync"
            provider_retry=job["kind"]=="transcribe" and transient_provider_error(exc)
            # Local audio is durable: a provider outage must never strand it
            # after the ordinary retry budget. Persist a capped delay so later
            # healthy jobs can run and a restart cannot turn this into a spin.
            delay=(min(300,15*2**min(max(0,job["attempts"]),5)) if provider_retry else
                   3 if progressed else min(300,15*2**min(job["attempts"],4)))
            state="awaiting_retry" if provider_retry or progressed or job["attempts"]<self.config.max_attempts else "failed"
            self.store.transition(job["id"],state,str(exc)[:500],delay,refund_attempt=progressed)
            if state=="failed" and not isinstance(exc,ValueError) and (transfer_pending or job["kind"]=="discover"):
                with self.store.connection() as db:
                    db.execute("UPDATE jobs SET payload=json_set(payload,'$.retry_on_return',1) WHERE id=?",(job["id"],))
            log.warning("job_failed id=%s kind=%s state=%s error=%s",job["id"],job["kind"],state,type(exc).__name__)

    async def run_device(self):
        # BLE extraction is independent of local inference. A returning Clip
        # gets its chance to transfer even while a previous long rant processes.
        while True:
            try:
                live=bool(self.live_link and self.live_link.active)
                if not live and not self.config.legacy_scheduler and not self.operation.locked() and self.presence()["connected"]:
                    async with self.operation:
                        # Refresh the inventory before resuming work after a
                        # return, including sessions extended while out of range.
                        if self.config.scheduler and time.time()>=self.next_poll:
                            discovered=False
                            try:
                                discovered=await self.discover()
                                self.failures=0
                            except Exception as exc:
                                self.error=str(exc)[:300]
                                self.failures+=1
                                log.warning("discovery_failed error=%s",type(exc).__name__)
                            self.next_poll=time.time()+(self.config.interval if discovered else 3)
                        if self.connected and (self.inventory_ready or not self.config.scheduler):
                            job=self.store.claim(device_ready=True,kind="device")
                            if job:
                                await self.execute(job)
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("device_worker_loop_error")
                await asyncio.sleep(5)

    async def run(self):
        self.presence_task=asyncio.create_task(self.poll_presence())
        self.device_task=asyncio.create_task(self.run_device())
        try:
            while True:
                try:
                    if self.config.scheduler and not self.config.legacy_scheduler and time.time()>=self.next_reconcile:
                        self.reconcile_local_transcriptions()
                        self.next_reconcile=time.time()+self.config.interval
                    if self.config.legacy_scheduler and time.time()>=self.next_import:
                        self.import_report=await asyncio.to_thread(self.media.import_legacy)
                        self.next_import=time.time()+self.config.interval
                        self.error="Device control and synchronization remain owned by the existing respeaker-sync service"
                    if self.live_link and self.live_link.active:
                        await asyncio.sleep(.25)
                        continue
                    job=self.store.claim(device_ready=False,kind="transcribe")
                    if job:
                        await self.execute(job)
                        await asyncio.sleep(0)
                        continue
                    await asyncio.sleep(1)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("worker_loop_error")
                    await asyncio.sleep(5)
        finally:
            for task in (self.presence_task,self.device_task):
                task.cancel()
            await asyncio.gather(self.presence_task,self.device_task,return_exceptions=True)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        await self.clip.client.aclose()
        await self.whisper.client.aclose()
