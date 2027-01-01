"""One process owns discovery and job execution; SQLite persists every work item."""
from . import away as away_metadata
import asyncio
import base64
import copy
import hashlib
import json
import logging
import re
import time
from collections import deque
from pathlib import Path
import httpx
from .adapters import Clip,Whisper,session_id
from .media import Media,atomic_json,digest_file
from .phantom import words_only
from .archive import clip_time
from . import onair
from .parts import Parts
from .commands import CommandCenter
from .store import StoreConflict

log=logging.getLogger("pinespeak.worker")


class LocalAsrCoordinator:
    """Fastest-wins coordinator between active desktop local ASR (e.g. Handy Parakeet V3) and Spark Whisper."""
    TTL_SECONDS = 30.0
    MAX_AUDIO_BYTES = 16 * 1024 * 1024

    def __init__(self):
        self.workers = {}
        self.pending = {}
        self.spark_ms_per_sec = 220.0

    def should_race_local(self, worker_info):
        """Only race a local PC worker when its measured speed can match or beat Spark GPU;
        slower CPU-only workers remain warm as automatic fallback if Spark Whisper fails."""
        if not worker_info:
            return False
        local_rate = float(worker_info.get("ms_per_audio_sec") or 9999.0)
        return local_rate <= (self.spark_ms_per_sec * 1.25)

    def _prune(self):
        cutoff = time.time() - self.TTL_SECONDS
        for key in [k for k, v in self.workers.items() if v["updated_at"] < cutoff]:
            self.workers.pop(key, None)

    def register(self, client_hash, available, model=None, ms_per_audio_sec=None):
        self._prune()
        if not available:
            self.workers.pop(client_hash, None)
            return {"ok": True, "available": False}
        prev = self.workers.get(client_hash)
        speed = float(ms_per_audio_sec) if (isinstance(ms_per_audio_sec, (int, float)) and ms_per_audio_sec > 0) else (prev["ms_per_audio_sec"] if prev else 250.0)
        self.workers[client_hash] = {
            "available": True,
            "model": str(model or "handy/local")[:120],
            "ms_per_audio_sec": speed,
            "updated_at": time.time(),
        }
        return {"ok": True, "available": True, "spark_ms_per_sec": round(self.spark_ms_per_sec, 1)}

    def best_worker(self, preferred_hash=None):
        self._prune()
        if preferred_hash and preferred_hash in self.workers:
            return preferred_hash, self.workers[preferred_hash]
        if not self.workers:
            return None, None
        best = min(self.workers.items(), key=lambda kv: kv[1]["ms_per_audio_sec"])
        return best[0], best[1]

    def offer(self, job_id, recording_id, audio_bytes, duration, preferred_hash=None):
        if len(audio_bytes) > self.MAX_AUDIO_BYTES:
            return None
        entry = {
            "job_id": job_id,
            "recording_id": recording_id,
            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
            "duration": float(duration or 0.0),
            "preferred_hash": preferred_hash,
            "claimed_by": set(),
            "done": asyncio.Event(),
            "result": None,
            "created_at": time.time(),
        }
        self.pending[job_id] = entry
        return entry

    def release(self, job_id):
        self.pending.pop(job_id, None)

    def poll(self, client_hash):
        self._prune()
        w = self.workers.get(client_hash)
        if w:
            w["updated_at"] = time.time()
        for entry in list(self.pending.values()):
            if entry["done"].is_set() or client_hash in entry["claimed_by"]:
                continue
            pref = entry.get("preferred_hash")
            if pref and pref != client_hash and pref in self.workers and (time.time() - entry["created_at"]) < 0.8:
                continue
            entry["claimed_by"].add(client_hash)
            return {
                "job_id": entry["job_id"],
                "recording_id": entry["recording_id"],
                "audio_b64": entry["audio_b64"],
                "duration": entry["duration"],
            }
        return {"job_id": None}

    def submit(self, client_hash, job_id, recording_id, text, model, elapsed_ms=0.0, ms_per_audio_sec=None):
        w = self.workers.get(client_hash)
        if w and isinstance(ms_per_audio_sec, (int, float)) and ms_per_audio_sec > 0:
            w["ms_per_audio_sec"] = round(w["ms_per_audio_sec"] * 0.5 + float(ms_per_audio_sec) * 0.5, 1)
            w["updated_at"] = time.time()
        entry = self.pending.get(job_id)
        if not entry or entry["recording_id"] != recording_id or entry["done"].is_set():
            return {"accepted": False}
        cleaned = str(text or "").strip()
        if not cleaned:
            return {"accepted": False, "reason": "empty_fallback_to_spark"}
        entry["result"] = {
            "text": cleaned,
            "model": str(model or "handy/local")[:120],
            "elapsed_ms": float(elapsed_ms or 0.0),
            "source": "local_asr",
        }
        entry["done"].set()
        return {"accepted": True}

    def note_spark_speed(self, elapsed_ms, duration):
        if duration and duration > 0.25 and elapsed_ms > 0:
            rate = elapsed_ms / max(0.25, float(duration))
            self.spark_ms_per_sec = round(self.spark_ms_per_sec * 0.6 + rate * 0.4, 1)

def transient_provider_error(error):
    """Retry transport/service outages; malformed input and source errors stay finite."""
    if isinstance(error,httpx.HTTPStatusError):
        return error.response.status_code in (408,429) or 500<=error.response.status_code<600
    return isinstance(error,(httpx.TimeoutException,httpx.NetworkError,httpx.RemoteProtocolError))

class DeviceUnavailable(RuntimeError):
    """The existing Clip owner could not confirm a live device connection."""

class DeviceDeleteError(RuntimeError):
    """A device copy was not deleted; status is the matching HTTP status."""
    def __init__(self,status,message):
        super().__init__(message)
        self.status=status

class Worker:
    def __init__(self,config,store):
        self.config,self.store=config,store
        self.quick_retries={}
        self.media=Media(config,store)
        self.clip,self.whisper=Clip(config.clip_url,self.media.resume_file),Whisper(config)
        self.whisper.prompt_provider=self.store.vocabulary_prompt
        self.local_asr=LocalAsrCoordinator()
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
        self.device_wake=asyncio.Event()
        self.transcribe_wake=asyncio.Event()
        self.transcription_job=None
        self.discovering=False
        self.inventory_ready=False
        self.last_discovered=None
        self.last_full_discover=0.0
        self.FULL_DISCOVER_INTERVAL=600.0
        # Listing keeps the Clip busy, and firmware discards a double-tap that
        # waits over a second. On a link that keeps dropping, list less often;
        # finished recordings are synced from their own stop event regardless.
        self.UNSTABLE_DROPS,self.UNSTABLE_WINDOW=3,1800.0
        self.UNSTABLE_FULL_DISCOVER_INTERVAL,self.UNSTABLE_INTERVAL=3600.0,180.0
        self.RECONNECT_FAST_WINDOW,self.RECONNECT_FAST_SECONDS=300.0,2.0
        # Away longer: near-continuous search, so walking in connects promptly.
        self.RECONNECT_AWAY_SECONDS=3.0
        # Wi-Fi someone turned on by hand is switched off after this long unused.
        self.WIFI_IDLE_SECONDS=20.0
        self.wifi_idle_since=None
        self.drops=deque(maxlen=16)
        self.recent_unknown=0
        self.last_inventory=[]
        self.next_offload=0.0
        self.next_unfinished,self.unfinished=0.0,{}
        self.inventory_receipt=None
        self.inventory_sequence=0
        self.last_synced=None
        self.last_transcribed=None
        self.operation=asyncio.Lock()
        self.live_link=None
        self.commands=CommandCenter(store,config.clients_file.parent/"targets.json")
        self.parts=Parts(store,self.transcribe_part,self.sound_of)
        self.commands.recorded=lambda pid,triggers:onair.clip(store,self.whisper,pid,triggers)

    def look_now(self):
        """Somebody is waiting for the Clip: do not sit out the pause until the next try."""
        if not self.connected and not self.checking:self.next_presence=0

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
        if was_recording and status.get("state") in ("IDLE","WIFI_SYNC") and not status.get("recording"):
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

    def reconcile_local_transcriptions(self,priority=0):
        # Covers interruption after a verified import but before enqueueing its
        # transcript. The deterministic job key preserves failed/cancelled work.
        with self.store.connection() as db:
            rows=db.execute("SELECT * FROM recordings WHERE machine_text IS NULL AND trashed_at IS NULL").fetchall()
        for raw in rows:
            row=self.store.decode(raw)
            if not row["metadata"].get("verification_error"):
                self.queue_transcription(row,priority=priority)

    def note_unavailable(self,error):
        changed=self.connected or self.last_checked is None
        if self.connected:self.drops.append(time.time())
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

    def _fresh_ble_connected(self,max_age=2.0):
        observer=getattr(self,"button_link",None)
        snapshot=getattr(observer,"last_snapshot",None)
        recent=time.time()-getattr(observer,"last_snapshot_at",0)
        return bool(snapshot and 0<=recent<=max_age and snapshot.get("connected") is True),snapshot

    def _ble_dropped(self):
        """The owner's journal reports a lost link before the next status check."""
        observer=getattr(self,"button_link",None)
        snapshot=getattr(observer,"last_snapshot",None)
        seen=getattr(observer,"last_snapshot_at",0)
        return bool(self.connected and snapshot and snapshot.get("connected") is False
                    and 0<=time.time()-seen<=2.0 and seen>(self.last_seen or 0))

    def link_unstable(self):
        now=time.time()
        return sum(now-at<=self.UNSTABLE_WINDOW for at in self.drops)>=self.UNSTABLE_DROPS

    def recent_discovery_is_enough(self):
        """A brief gap needs only the newest page, not every stored recording."""
        limit=self.UNSTABLE_FULL_DISCOVER_INTERVAL if self.link_unstable() else self.FULL_DISCOVER_INTERVAL
        if not self.last_full_discover or time.time()-self.last_full_discover>=limit:
            return False
        if self.inventory_ready:
            return True
        # Recovering an interrupted recording requires a complete inventory.
        lease=getattr(getattr(self,"button_link",None),"current",None)
        return not (lease and not lease["closed"] and any(
            item.get("continuity") for item in lease["pending"].values()))

    def _should_yield_discovery(self):
        connected,snapshot=self._fresh_ble_connected(2.0)
        if connected and snapshot.get("state") in ("RECORDING","PAUSED"):
            return True
        try:
            return self.store.has_urgent_device_job()
        except Exception:
            return False

    async def refresh_status(self,allow_cached_idle=False):
        self.checking=True
        try:
            connected,snapshot=self._fresh_ble_connected(1.5)
            if connected and snapshot.get("state") in ("RECORDING","PAUSED"):
                # Fresh notifications already prove the SD recorder is busy.
                # Avoid repeated GSTAT/LIST traffic during a physical utterance.
                status={**self.status,"connected":True,"state":snapshot["state"],
                        "recording":True,"session":snapshot.get("session_id")}
            elif allow_cached_idle and self.connected and connected and snapshot.get("state") in ("IDLE","WIFI_SYNC"):
                status={**self.status,"connected":True,"state":snapshot.get("state","IDLE"),"recording":False,"sync":False}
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
            ble_up,_=self._fresh_ble_connected(2.0)
            if self.connected:retry_in=self.config.presence_interval
            elif ble_up:retry_in=1.5
            # The Clip was just here: keep trying, then settle to the away pace.
            elif self.last_seen and time.time()-self.last_seen<=self.RECONNECT_FAST_WINDOW:retry_in=self.RECONNECT_FAST_SECONDS
            else:retry_in=min(self.RECONNECT_AWAY_SECONDS,self.config.presence_interval)
            self.next_presence=time.time()+retry_in

    async def release_wifi(self):
        """Never leave the Clip in Wi-Fi mode, where its button does nothing useful."""
        status=self.status
        if not self.connected or status.get("state")!="WIFI_SYNC" or status.get("recording") or status.get("sync"):
            self.wifi_idle_since=None
            return
        now=time.monotonic()
        if self.wifi_idle_since is None:self.wifi_idle_since=now
        if now-self.wifi_idle_since<self.WIFI_IDLE_SECONDS:return
        self.wifi_idle_since=None  # a failed attempt is retried after the same wait
        async with self.operation:
            await self.clip.request("POST","/api/wifi/off",{})
            log.info("clip_wifi_released")
            self.next_presence=0

    async def poll_presence(self):
        # This task continues during local Whisper inference. All Bluetooth
        # requests still go through Clip Control and the one operation lock.
        while True:
            try:
                if self._ble_dropped() and not self.operation.locked():
                    self.note_unavailable("Clip disconnected; reconnecting")
                    self.next_presence=0
                if ((self.config.scheduler or self.config.device_operations) and not self.config.legacy_scheduler
                        and not (self.live_link and self.live_link.active)
                        and time.time()>=self.next_presence and not self.operation.locked()):
                    async with self.operation:
                        try:
                            await self.refresh_status()
                        except DeviceUnavailable:
                            log.info("device_away; retrying in %.1fs",max(0,self.next_presence-time.time()))
                if (self.config.device_operations and not self.config.legacy_scheduler
                        and not (self.live_link and self.live_link.active) and not self.operation.locked()):
                    await self.release_wifi()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("presence_loop_error")
                self.next_presence=time.time()+self.config.presence_interval
            await asyncio.sleep(1)

    def wake_device(self):
        try: self.device_wake.set()
        except Exception: pass

    def wake_transcribe(self):
        try: self.transcribe_wake.set()
        except Exception: pass

    def recording_ended(self,row):
        """When the speaker stopped, or None when neither Spark nor the Clip knows."""
        with self.store.connection() as db:
            seen=db.execute("SELECT recording_stopped_at FROM dictation_traces WHERE session_id=?",(row["session_id"],)).fetchone()
        started=clip_time(row["session_id"])
        return seen[0] if seen and seen[0] else started and started+(row.get("duration") or 0)

    def queue_transcription(self,row,force=False,priority=0):
        if row.get("trashed"):
            raise ValueError("Restore this recording before transcription")
        if row["metadata"].get("verification_error"):
            raise ValueError("Audio source is unverified; synchronize it before transcription")
        import uuid
        key="transcribe:"+row["id"]+":"+row["digest"]+":"+self.config.model+":"+self.config.language
        if force:
            key+=":"+uuid.uuid4().hex
        job=self.store.enqueue("transcribe",key,recording_id=row["id"],
                               payload={"digest":row["digest"]},priority=priority)
        self.wake_transcribe()
        return job

    def queue_sync(self,sid,force=False,priority=0):
        session_id(sid)
        row=self.store.session(sid)
        fingerprint=row["fingerprint"] if row else "unknown"
        key="sync:"+sid+":"+hashlib.sha256(fingerprint.encode()).hexdigest()
        if force:
            import uuid
            key+=":"+uuid.uuid4().hex
        job=self.store.enqueue("sync",key,session_id=sid,priority=priority)
        self.wake_device()
        return job

    UNFINISHED_DAYS=14
    UNFINISHED_WAITS=(0,20,120,900,3600)

    def fetch_unfinished(self,now=None):
        """Fetch what was recorded while listening went to another computer, or Spark restarted.

        Its start was seen, so its name is known: it needs no place in the Clip's list."""
        now=now or time.time()
        if now<self.next_unfinished:
            return []
        self.next_unfinished=now+3
        link=getattr(self,"button_link",None)
        snapshot=getattr(link,"last_snapshot",None) or {}
        fresh=now-getattr(link,"last_snapshot_at",0)<=5
        state=snapshot.get("state") if fresh else self.status.get("state")
        if state not in ("IDLE","WIFI_SYNC"):
            return []  # one may be running, and which one is not known for certain
        lease=getattr(link,"current",None)
        watched=lease["pending"] if lease and not lease["closed"] else {}
        asked=[]
        for sid,stopped in self.store.unfinished_recordings(now-self.UNFINISHED_DAYS*86400):
            tries,at=self.unfinished.get(sid,(0,0))
            if sid in watched or tries>=len(self.UNFINISHED_WAITS) or now<at:
                continue
            self.unfinished[sid]=(tries+1,now+(self.UNFINISHED_WAITS[tries+1] if tries+1<len(self.UNFINISHED_WAITS) else 0))
            self.queue_sync(sid,force=tries>0,priority=10)
            log.info("fetching_unfinished session=%s try=%d",sid,tries+1)
            asked.append(sid)
        return asked

    async def discover_recent(self,priority=10):
        """Fast Page-1-only sync check (newest 12 sessions) that avoids a 45s multi-page BLE crawl."""
        self.discovering=True
        try:
            await self.refresh_status(allow_cached_idle=True)
            if self.status.get("recording") or self.status.get("state") not in ("IDLE","WIFI_SYNC") or self.status.get("sync"):
                return False
            recent=await self.clip.recent_sessions(per_page=12)
            self.note_status(self.status)
            self.recent_unknown=0
            for item in recent:
                sid=session_id(str(item["id"]))
                if self.store.session(sid) is None:self.recent_unknown+=1
                if item.get("recording") or item.get("state") in ("RECORDING","PAUSED") or item.get("size")==0:
                    continue
                self.store.session(sid,item)
                row=self.store.session(sid)
                if row["state"] not in ("complete","deleting","device_deleted","delete_unconfirmed") and not self.store.is_trashed_session(sid):
                    self.queue_sync(sid,priority=priority)
            self.reconcile_local_transcriptions(priority=priority)
            self.last_discovered=time.time()
            return True
        finally:
            self.discovering=False

    async def show_glyphy(self,sid,task):
        """Glyphy on the Clip shows what happens to a recording just made, not a backlog."""
        with self.store.connection() as db:
            row=db.execute("SELECT recording_stopped_at FROM dictation_traces WHERE session_id=?",(sid,)).fetchone()
        if sid.isdigit() and row and row[0] and time.time()-row[0]<=120:
            await self.clip.glyphy(task)

    async def discover(self):
        self.discovering=True
        was_ready=self.inventory_ready
        self.inventory_ready=False
        try:
            result=await self._discover()
            if result is None:
                self.inventory_ready=was_ready
                return False
            return result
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
                    or value.get("state") not in ("IDLE","WIFI_SYNC") or not isinstance(value.get("boot_id"),str)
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
        if self.status.get("recording") or self.status.get("state") not in ("IDLE","WIFI_SYNC") or self.status.get("sync"):
            return False
        started=time.monotonic()
        before=await self.inventory_observation()
        if (isinstance(before,dict) and before.get("connected") is True
                and before.get("state") in ("RECORDING","PAUSED")):
            self.note_status({**self.status,"state":before["state"],"recording":True})
            return False
        self.clip._should_yield=self._should_yield_discovery
        try:
            sessions=await self.clip.sessions()
        finally:
            self.clip._should_yield=None
        if sessions is None:
            return None
        after=await self.inventory_observation() if before is not None else None
        self.store.reconcile_device_deletions(sessions)
        self.note_status(self.status)
        for item in sessions:
            sid=session_id(str(item["id"]))
            if item.get("recording") or item.get("state") in ("RECORDING","PAUSED") or item.get("size")==0:
                continue
            self.store.session(sid,item)
            row=self.store.session(sid)
            if row["state"] not in ("complete","deleting","device_deleted","delete_unconfirmed") and not self.store.is_trashed_session(sid):
                self.queue_sync(sid)
        self.last_inventory=copy.deepcopy(sessions)
        self.last_discovered=time.time()
        self.last_full_discover=self.last_discovered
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
                recent_only=bool(job.get("payload",{}).get("recent_only"))
                ok=await (self.discover_recent(priority=max(10,int(job.get("priority") or 10))) if recent_only else self.discover())
                if ok is False:
                    self.store.transition(job["id"],"awaiting_retry","Device is busy",1 if recent_only else 3,refund_attempt=True)
                else:
                    self.store.transition(job["id"],"completed")
            elif job["kind"]=="sync":
                urgent=int(job.get("priority") or 0)>=10
                status=await self.refresh_status(allow_cached_idle=urgent)
                if status.get("recording") or status.get("state") not in ("IDLE","WIFI_SYNC") or status.get("sync"):
                    self.store.transition(job["id"],"awaiting_retry","Device is busy",1,refund_attempt=True)
                    return
                self.store.trace_upsert(job["session_id"],sync_started_at=time.time(),status="syncing")
                transfer_pending=True
                # Always Bluetooth. Firmware ignores double-taps and refuses to record
                # while Wi-Fi is on, and a backlog arrives just as the user walks in
                # and reaches for the button. Taps still work during a BLE transfer.
                sync_resp=await self.clip.sync(job["session_id"])
                transfer_pending=False
                t_sync_done=time.time()
                self.note_status(self.status)
                existing_sess=self.store.session(job["session_id"])
                existing_meta=(existing_sess or {}).get("metadata") if isinstance(existing_sess,dict) else {}
                needs_inventory=(
                    not existing_sess
                    or not isinstance(existing_meta,dict)
                    or not isinstance(existing_meta.get("size"),int) or existing_meta.get("size",0)<=0
                    or not isinstance(existing_meta.get("files"),int) or existing_meta.get("files",0)<=0
                )
                if needs_inventory:
                    if (isinstance(sync_resp,dict)
                            and isinstance(sync_resp.get("file_count"),int) and sync_resp["file_count"]>0
                            and isinstance(sync_resp.get("total_size"),int) and sync_resp["total_size"]>0):
                        self.store.session(job["session_id"],{
                            "id":job["session_id"],
                            "files":sync_resp["file_count"],
                            "size":sync_resp["total_size"],
                            "bookmarks":0,
                        })
                    else:
                        fast_item=await self.clip.session_info(job["session_id"])
                        if fast_item is not None and isinstance(fast_item.get("size"),int) and fast_item["size"]>0:
                            self.store.session(job["session_id"],fast_item)
                        else:
                            await self.discover()
                row=await asyncio.to_thread(self.media.import_synced,job["session_id"])
                t_import_done=time.time()
                self.store.session(job["session_id"],state="complete")
                self.store.trace_upsert(
                    job["session_id"],
                    recording_id=row.get("id"),
                    sync_completed_at=t_sync_done,
                    import_completed_at=t_import_done,
                    audio_duration_sec=row.get("duration"),
                    audio_bytes=row.get("size"),
                    asr_queued_at=t_import_done if row.get("machine_text") is None else None,
                    status="transcribing" if row.get("machine_text") is None else "synced",
                )
                if row["machine_text"] is None:
                    self.queue_transcription(row,priority=max(0,int(job.get("priority") or 0)))
                self.store.transition(job["id"],"completed")
                self.last_synced=time.time()
                # Avoid firing a redundant 2-4s BLE AT+LIST?1&12 right after a fresh clip synced.
                self.next_poll=max(self.next_poll,self.last_synced+20.0)
                with self.store.connection() as db:
                    db.execute("UPDATE jobs SET payload=json_remove(payload,'$.retry_on_return') WHERE kind='sync' AND session_id=?",(job["session_id"],))
            elif job["kind"]=="transcribe":
                row=self.store.get(job["recording_id"])
                path=self.media.audio(row["id"])
                if row["digest"]!=job["payload"]["digest"] or await asyncio.to_thread(digest_file,path)!=row["digest"]:
                    raise ValueError("Recording changed before transcription")
                artifact=self.media.artifact(job)
                t_asr_start=time.time()
                asr_local_ms=None
                asr_spark_ms=None
                self.store.trace_upsert(row["session_id"],recording_id=row["id"],asr_started_at=t_asr_start,status="transcribing")
                self.glyphy_task=asyncio.create_task(self.show_glyphy(row["session_id"],"reading"))
                if artifact.exists():
                    result=json.loads(artifact.read_text())
                else:
                    preferred_hash=None
                    btn=getattr(self,"button_link",None)
                    if btn:
                        if btn.active and btn.current:
                            preferred_hash=btn.instance_hash(btn.current["client_instance"])
                        elif isinstance(btn.history_recipient,dict):
                            preferred_hash=btn.history_recipient.get("client_hash")
                    worker_hash,worker_info=self.local_asr.best_worker(preferred_hash)
                    duration=float(row.get("duration") or 0.0)
                    local_entry=None
                    if worker_info and self.local_asr.should_race_local(worker_info):
                        try:
                            audio_bytes=await asyncio.to_thread(path.read_bytes)
                            local_entry=self.local_asr.offer(job["id"],row["id"],audio_bytes,duration,worker_hash)
                        except Exception:
                            local_entry=None
                    provider_result=None
                    used_model=self.config.model
                    try:
                        if local_entry is not None:
                            self.store.transition(job["id"],"transcribing")
                            # True 0ms-overhead parallel race: start Spark GPU Whisper AND
                            # local Handy Parakeet V3 simultaneously — whichever finishes first wins!
                            t_spark=time.perf_counter()
                            spark_task=asyncio.create_task(self.whisper.transcribe(path,lambda:None))
                            local_task=asyncio.create_task(local_entry["done"].wait())
                            done_tasks,pending_tasks=await asyncio.wait(
                                [spark_task,local_task],return_when=asyncio.FIRST_COMPLETED
                            )
                            if local_task in done_tasks and local_entry["result"] is not None:
                                for pt in pending_tasks:
                                    pt.cancel()
                                provider_result=local_entry["result"]
                                used_model=provider_result["model"]
                                asr_local_ms=round(float(provider_result.get("elapsed_ms") or ((time.perf_counter()-t_spark)*1000.0)),1)
                            else:
                                try:
                                    provider_result=await spark_task
                                    asr_spark_ms=round((time.perf_counter()-t_spark)*1000.0,1)
                                    for pt in pending_tasks:
                                        pt.cancel()
                                    self.local_asr.note_spark_speed(asr_spark_ms,duration)
                                except Exception:
                                    # Spark errored: fall back to local Handy Parakeet if still running
                                    await asyncio.wait_for(local_task,timeout=30.0)
                                    if local_entry["result"] is None:
                                        raise
                                    provider_result=local_entry["result"]
                                    used_model=provider_result["model"]
                                    asr_local_ms=round(float(provider_result.get("elapsed_ms") or ((time.perf_counter()-t_spark)*1000.0)),1)
                        else:
                            t_spark=time.perf_counter()
                            try:
                                provider_result=await self.whisper.transcribe(path,
                                    lambda:self.store.transition(job["id"],"transcribing"))
                                asr_spark_ms=round((time.perf_counter()-t_spark)*1000.0,1)
                                self.local_asr.note_spark_speed(asr_spark_ms,duration)
                            except Exception:
                                # Spark Whisper unavailable: automatically fall back to local PC Parakeet V3
                                if not worker_info:
                                    raise
                                audio_bytes=await asyncio.to_thread(path.read_bytes)
                                local_entry=self.local_asr.offer(job["id"],row["id"],audio_bytes,duration,worker_hash)
                                if local_entry is None:
                                    raise
                                await asyncio.wait_for(local_entry["done"].wait(),timeout=30.0)
                                if local_entry["result"] is None:
                                    raise
                                provider_result=local_entry["result"]
                                used_model=provider_result["model"]
                                asr_local_ms=round(float(provider_result.get("elapsed_ms") or ((time.perf_counter()-t_spark)*1000.0)),1)
                    finally:
                        if local_entry is not None:
                            self.local_asr.release(job["id"])
                    if local_entry is not None and provider_result is local_entry["result"]:
                        provider_result=await self.whisper.check(path,provider_result,duration)
                    if await asyncio.to_thread(digest_file,path)!=row["digest"]:
                        raise ValueError("Recording changed during transcription")
                    final_text=self.store.apply_saved_vocabulary(words_only(provider_result["text"]))
                    result={"text":final_text,"provider_response":provider_result,"digest":row["digest"],
                            "model":used_model,"language":self.config.language,"noise":provider_result.get("noise") is True}
                    await asyncio.to_thread(atomic_json,artifact,result)
                if result.get("digest")!=row["digest"]:
                    raise ValueError("Saved result belongs to another audio revision")
                # Claimed before the words are released, so a command is never typed into a text box.
                noise=result.get("noise") is True
                into_page=self.store.page_dictation.recording_target(row)
                command=None if into_page else await self.commands.consider("recording:"+row["id"],result["text"],self.recording_ended(row))
                self.store.finish_transcript(job,result["text"],result["model"],result["language"],noise)
                self.commands.start(command)
                if getattr(self,"parts",None) and not noise and not into_page:
                    self.parts.begin(row,command)
                self.last_transcribed=time.time()
                txt_clean=str(result.get("text") or "").strip()
                self.store.trace_upsert(
                    row["session_id"],
                    recording_id=row["id"],
                    asr_completed_at=self.last_transcribed,
                    asr_winner=result.get("model"),
                    asr_local_ms=asr_local_ms,
                    asr_spark_ms=asr_spark_ms,
                    asr_chars=len(txt_clean),
                    transcript_preview=txt_clean[:180],
                    status="transcribed",
                )
            else:
                raise ValueError("Unknown job kind")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            offline=isinstance(exc,DeviceUnavailable)
            ble_up,_=self._fresh_ble_connected(2.0)
            if job["kind"] in ("sync","discover") and not offline and not isinstance(exc,ValueError):
                # Progress restores the quick retries; without it they run out,
                # because each one occupies the link the button taps need.
                quick=0 if getattr(exc,"progress",False) else self.quick_retries.get(job["id"],0)
                if ble_up and quick<self.QUICK_RETRIES:
                    # BLE link is still live (single transient AT command timeout
                    # on a weak signal); retry quickly without blacking out the Clip.
                    self.quick_retries[job["id"]]=quick+1
                    self.store.transition(job["id"],"awaiting_retry",str(exc)[:300],1.5,refund_attempt=True)
                    self.wake_device()
                    return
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

    OFFLOAD_PAUSE=5
    # The Clip lists 200 recordings at most: past that, new ones are missing from its list.
    OFFLOAD_CROWDED=120
    OFFLOAD_CROWDED_HOURS=2.0
    QUICK_RETRIES=20
    OFFLOAD_BACKOFF=900
    OFFLOAD_INVENTORY_MAX_AGE=600

    async def transcribe_part(self,pcm):
        async with self.whisper.inference_lock:
            return await self.whisper.transcribe_pcm(pcm)

    async def sound_of(self,rid):
        """A recording as 16 kHz mono samples."""
        proc=await asyncio.create_subprocess_exec("ffmpeg","-nostdin","-loglevel","error","-i",str(self.media.audio(rid)),
            "-ar","16000","-ac","1","-c:a","pcm_s16le","-f","s16le","pipe:1",stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL)
        try:
            pcm,_=await asyncio.wait_for(proc.communicate(),120)
        finally:
            if proc.returncode is None:
                proc.kill()
        if proc.returncode or not pcm:
            raise RuntimeError("Audio preprocessing failed")
        return pcm

    async def delete_device_session(self,sid,actor,inventory=None):
        """Delete one verified session from the Clip; the caller holds operation.

        The saved audio and words always stay. inventory may be a recent complete
        listing, otherwise a fresh one is read.
        """
        try:
            status=await self.refresh_status()
        except DeviceUnavailable as exc:
            raise DeviceDeleteError(503,str(exc)) from exc
        if status.get("state")!="IDLE" or status.get("recording") or status.get("sync"):
            raise DeviceDeleteError(409,"Stop the recording or transfer before deleting a device session")
        with self.store.connection() as db:
            row=self.store.decode(db.execute("SELECT * FROM recordings WHERE session_id=? AND device_id='Clip_B1FB' AND trashed_at IS NULL",(sid,)).fetchone())
        if row is None or not row["metadata"].get("device_inventory_verified") or row["verification_error"]:
            raise DeviceDeleteError(409,"A verified saved recording is required before deleting its device copy")
        try:
            path=self.media.audio(row["id"])
            if await asyncio.to_thread(digest_file,path)!=row["digest"]:
                raise ValueError("Saved recording changed")
        except (KeyError,ValueError,OSError) as exc:
            raise DeviceDeleteError(409,"Saved audio must be available and unchanged before device deletion") from exc
        previous=None
        attempted=False
        try:
            # Reserve before awaiting inventory so trash/sync cannot race this action.
            previous=self.store.begin_device_delete(sid)
            if inventory is None:
                inventory=await self.clip.sessions()
            item=next((item for item in inventory if str(item.get("id"))==sid),None)
            if item is None:
                self.store.finish_device_delete(sid,actor,previous,True)
                return {"ok":True,"session_id":sid,"device_deleted":True,"local_preserved":True,"already_deleted":True}
            if item.get("recording") or item.get("state") in ("RECORDING","PAUSED"):
                raise DeviceDeleteError(409,"Cannot delete an active recording")
            saved=self.store.session(sid)["metadata"]
            if any(item.get(key)!=saved.get(key) for key in ("files","size")):
                raise DeviceDeleteError(409,"Device session changed; synchronize and review it first")
            attempted=True
            await self.clip.delete_session(sid)
            self.store.finish_device_delete(sid,actor,previous,True)
            return {"ok":True,"session_id":sid,"device_deleted":True,"local_preserved":True}
        except BaseException as exc:
            if previous is not None:
                self.store.finish_device_delete(sid,actor,previous,False,uncertain=attempted)
            if isinstance(exc,StoreConflict):
                raise DeviceDeleteError(409,str(exc)) from exc
            if isinstance(exc,(DeviceDeleteError,asyncio.CancelledError)):
                raise
            raise DeviceDeleteError(503,"Device deletion was not confirmed; saved copy retained") from exc

    async def offload_used(self):
        """Free one already-used recording from the Clip, after a grace period."""
        now=time.time()
        hours=self.config.offload_used_after_hours
        if (not hours or not self.config.device_operations or now<self.next_offload
                or not self.inventory_ready or now-self.last_full_discover>self.OFFLOAD_INVENTORY_MAX_AGE):
            return False
        self.next_offload=now+self.OFFLOAD_PAUSE
        # Without a clock the Clip names recordings by uptime, and a restart can
        # hand a deleted name to a new recording. Dated names prove the clock is set.
        if not any(re.fullmatch(r"20[0-9]{12}",str(item.get("id"))) for item in self.last_inventory):
            return False
        present={str(item.get("id")) for item in self.last_inventory}
        if len(present)>self.OFFLOAD_CROWDED:
            hours=min(hours,self.OFFLOAD_CROWDED_HOURS)
        sid=next((sid for sid in self.store.offload_candidates(now-hours*3600)
                  if sid in present and re.fullmatch(r"[0-9]{14}",sid)),None)
        if sid is None:
            self.next_offload=now+60
            return False
        try:
            await self.delete_device_session(sid,"auto-offload",self.last_inventory)
        except DeviceDeleteError as exc:
            self.next_offload=now+self.OFFLOAD_BACKOFF
            log.warning("offload_deferred session=%s reason=%s",sid,str(exc)[:200])
            return False
        self.last_inventory=[item for item in self.last_inventory if str(item.get("id"))!=sid]
        log.info("offloaded session=%s",sid)
        return True

    async def run_device(self):
        # BLE extraction is independent of local inference. A returning Clip
        # gets its chance to transfer even while a previous long rant processes.
        while True:
            try:
                live=bool(self.live_link and self.live_link.active)
                if not live and not self.config.legacy_scheduler and not self.operation.locked() and self.presence()["connected"]:
                    async with self.operation:
                        # Priority fast-path: run urgent (priority >= 10) direct
                        # sync or recent-only checks BEFORE multi-page BLE inventory
                        # discovery so live recordings & double-tap syncs run instantly.
                        ran_fast=False
                        if self.connected:
                            self.fetch_unfinished()
                            fast_job=self.store.claim(device_ready=True,kind="device",min_priority=10)
                            if fast_job:
                                await self.execute(fast_job)
                                ran_fast=True
                        if not ran_fast and self.config.scheduler and time.time()>=self.next_poll:
                            discovered=False
                            try:
                                if self.recent_discovery_is_enough():
                                    returning=not self.inventory_ready
                                    discovered=await self.discover_recent(priority=10 if returning else 5)
                                    if discovered and returning:
                                        # Nothing new: the last full inventory still holds.
                                        # Otherwise fetch it, after the new recording syncs.
                                        if self.recent_unknown:
                                            self.last_full_discover=0.0
                                            discovered=False
                                        else:self.inventory_ready=True
                                else:
                                    discovered=await self.discover()
                                self.failures=0
                            except Exception as exc:
                                self.error=str(exc)[:300]
                                self.failures+=1
                                log.warning("discovery_failed error=%s",type(exc).__name__)
                            self.next_poll=time.time()+((max(self.config.interval,self.UNSTABLE_INTERVAL) if self.link_unstable() else self.config.interval) if discovered else 3)
                        if not ran_fast and self.connected and (self.inventory_ready or not self.config.scheduler):
                            job=self.store.claim(device_ready=True,kind="device")
                            if job:
                                await self.execute(job)
                            elif self.config.scheduler:
                                await self.offload_used()
                self.device_wake.clear()
                try: await asyncio.wait_for(self.device_wake.wait(),timeout=0.25)
                except asyncio.TimeoutError: pass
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
                    self.transcribe_wake.clear()
                    try: await asyncio.wait_for(self.transcribe_wake.wait(),timeout=0.25)
                    except asyncio.TimeoutError: pass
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
        await self.commands.close()
        await self.clip.client.aclose()
        await self.whisper.client.aclose()
