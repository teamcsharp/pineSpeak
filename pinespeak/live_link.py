"""Opt-in RTC dictation with ephemeral audio/events and durable finalized text."""
import asyncio
import base64
import ctypes
import ctypes.util
import logging
import math
import time
import uuid
from collections import deque
import httpx
from .phantom import words_only


class LiveError(RuntimeError):
    pass


class OpusDecoder:
    def __init__(self):
        self.lib=ctypes.CDLL(ctypes.util.find_library("opus") or "libopus.so.0")
        self.lib.opus_decoder_create.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.POINTER(ctypes.c_int)]
        self.lib.opus_decoder_create.restype=ctypes.c_void_p
        self.lib.opus_decode.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p,ctypes.c_int,ctypes.c_int]
        self.lib.opus_decode.restype=ctypes.c_int
        self.lib.opus_decoder_destroy.argtypes=[ctypes.c_void_p]
        error=ctypes.c_int()
        self.handle=self.lib.opus_decoder_create(16000,1,ctypes.byref(error))
        if not self.handle or error.value:
            raise LiveError("Opus decoder is unavailable")
        self.output=(ctypes.c_int16*1920)()

    def decode(self,packet):
        data=ctypes.create_string_buffer(packet)
        n=self.lib.opus_decode(self.handle,data,len(packet),self.output,1920,0)
        if n<=0 or n>1920:
            raise LiveError("Invalid live Opus audio")
        return ctypes.string_at(self.output,n*2)

    def close(self):
        if self.handle:
            self.lib.opus_decoder_destroy(self.handle)
            self.handle=None


class PhraseBuffer:
    """Energy gate on decoded speech, with bounded phrases and a short lead-in."""
    def __init__(self,on_start,threshold=450,silence_seconds=1.5):
        self.on_start=on_start
        self.threshold=threshold
        self.silence_seconds=silence_seconds
        self.pre=deque(maxlen=10)
        self.data=bytearray()
        self.segment_id=None
        self.started_at=None
        self.silence=0
        self.voiced=0

    @staticmethod
    def rms(pcm):
        samples=memoryview(pcm).cast("h")
        return math.sqrt(sum(int(x)*int(x) for x in samples)/max(1,len(samples)))

    def feed(self,pcm,at):
        duration=len(pcm)/32000
        voice=self.rms(pcm)>=self.threshold
        if self.segment_id is None:
            if not voice:
                self.pre.append(pcm)
                return None
            self.segment_id=uuid.uuid4().hex
            self.started_at=at
            self.data=bytearray(b"".join(self.pre))
            self.pre.clear()
            self.on_start(self.segment_id,at)
        self.data.extend(pcm)
        if voice:
            self.voiced+=duration
            self.silence=0
        else:
            self.silence+=duration
        if self.silence+1e-9>=self.silence_seconds:
            return self.flush("silence")
        if len(self.data)>=8*32000:
            return self.flush("max_duration")
        return None

    def flush(self,boundary="stop"):
        if self.segment_id is None:
            return None
        result={"segment_id":self.segment_id,"started_at":self.started_at,
                "flushed_at":time.time(),
                "pcm":bytes(self.data),"boundary":boundary,"voiced_seconds":self.voiced}
        self.data.clear()
        self.segment_id=None
        self.started_at=None
        self.silence=self.voiced=0
        return result


class LiveLink:
    LEASE_SECONDS=15
    def __init__(self,worker):
        self.worker=worker
        self.client=httpx.AsyncClient(base_url=worker.config.clip_url,timeout=8,trust_env=False)
        self.sessions={}
        self.current=None
        self.start_lock=asyncio.Lock()
        self.supported=False
        self.support_reason="RTC owner capability has not been checked"
        self.capability_checked=0

    @property
    def active(self):
        return bool(self.current and not self.current["closed"])

    async def sdk(self,method,path,body=None,timeout=None):
        result=await self.client.request(method,"/api/rtc"+path,json=body,timeout=timeout or 8)
        try:
            data=result.json()
        except Exception as exc:
            raise LiveError("Clip RTC owner returned an invalid response") from exc
        if result.is_error or not data.get("ok"):
            raise LiveError(str(data.get("detail",data.get("error","Clip RTC owner is unavailable")))[:200])
        return data

    async def capabilities(self,actor):
        if time.time()-self.capability_checked>10:
            try:
                result=await self.sdk("GET","")
                OpusDecoder().close()
                self.supported=bool(result.get("supported"))
                self.support_reason=None if self.supported else "RTC owner is unavailable"
            except Exception as exc:
                self.supported=False
                self.support_reason=str(exc)[:200]
            self.capability_checked=time.time()
        s=self.current
        return {"supported":self.supported,"mode":"rtc_chunked_dictation","active":self.active,
                "owned_by_me":bool(s and s["owner"]==actor),"id":s["id"] if s and s["owner"]==actor else None,
                "lease_seconds":self.LEASE_SECONDS,"heartbeat_after":5,
                "silence_seconds":s.get("silence_seconds",1.5) if s else 1.5,
                "state":s["state"] if s else "idle","reason":self.support_reason or (s.get("reason") if s else None)}

    def owned(self,lease_id,actor):
        s=self.sessions.get(lease_id)
        if s is None:
            raise KeyError("Live link lease not found")
        if s["owner"]!=actor:
            raise PermissionError("Live link belongs to another client")
        return s

    def view(self,s):
        return {k:s.get(k) for k in ("id","mode","state","reason","expires_at","closed","silence_seconds")} | {
            "lease_seconds":self.LEASE_SECONDS,"heartbeat_after":5,
            "audio":{"codec":"opus","sample_rate":16000,"channels":1},
            "transcription":"finalized phrases"}

    def emit(self,s,event,payload):
        s["cursor"]+=1
        s["events"].append({"id":s["cursor"],"event":event,"payload":payload})

    async def start(self,actor,mode="dictation",silence_seconds=1.5,preempt_button=False,listener=None):
        """With a listener (watch mode) phrases go to it alone: no events, history or traces."""
        if not math.isfinite(silence_seconds) or not .02<=silence_seconds<=4:
            raise LiveError("Silence delay must be between 0.02 and 4 seconds")
        async with self.start_lock:
            if self.active:
                if preempt_button and self.current and not listener:
                    old_live=self.current
                    await self.request_stop(old_live,"transferred")
                    if old_live.get("task") and not old_live["task"].done():
                        try:
                            await asyncio.wait_for(asyncio.shield(old_live["task"]),timeout=6.0)
                        except Exception:
                            pass
                if self.active:
                    raise LiveError("Another Live link is active; stop it first")
            btn=getattr(self.worker,"button_link",None)
            if btn and btn.active:
                if preempt_button and btn.current:
                    old=btn.current
                    btn.finish(old,"watch" if listener else "transferred")
                    if old.get("revoke_task"):
                        await old["revoke_task"]
                else:
                    raise LiveError("Turn off liveSpeak before starting Live link")
            if self.worker.operation.locked() or self.worker.whisper.inference_lock.locked():
                raise LiveError("A device operation or transcription is active; try again shortly")
            for key,value in list(self.sessions.items()):
                if value["closed"] and time.time()-value["updated_at"]>600:
                    del self.sessions[key]
            if len(self.sessions)>=16:
                oldest=min(self.sessions,key=lambda key:self.sessions[key]["updated_at"])
                del self.sessions[oldest]
            await self.worker.whisper.inference_lock.acquire()
            s={"id":uuid.uuid4().hex,"owner":actor,"mode":mode,"silence_seconds":silence_seconds,"state":"starting","reason":None,
               "expires_at":time.time()+self.LEASE_SECONDS,"closed":False,"cursor":0,"events":deque(maxlen=1000),
               "updated_at":time.time(),"started_at":time.time(),"stop_requested":None,"stop_lock":asyncio.Lock(),
               "queue":asyncio.Queue(maxsize=16 if listener else 4),"listener":listener,"busy":False,"failure":None,"task":None,
               "history_id":uuid.uuid4().hex,"history_parts":{}}
            self.sessions[s["id"]]=self.current=s
            self.emit(s,"state",{"state":"starting"})
            try:
                s["decoder"]=OpusDecoder()
                async with self.worker.operation:
                    await self.sdk("POST","/start",{"id":s["id"]},timeout=35)
                s["state"]="listening"
                s["expires_at"]=time.time()+self.LEASE_SECONDS
                self.worker.note_status({"state":"STREAMING","recording":True})
                self.emit(s,"state",{"state":"listening"})
                if listener:
                    # It may last for hours; each phrase takes the lock for itself.
                    self.worker.whisper.inference_lock.release()
                s["task"]=asyncio.create_task(self.run(s))
                return self.view(s)
            except BaseException as exc:
                try:
                    await self.sdk("POST","/"+s["id"]+"/stop",{},timeout=3)
                except Exception:
                    pass
                s["closed"]=True;s["state"]="error";s["reason"]="start_failed"
                self.emit(s,"error",{"reason":"start_failed","message":str(exc)[:200]})
                if s.get("decoder"):s["decoder"].close()
                self.worker.whisper.inference_lock.release()
                self.worker.next_poll=self.worker.next_presence=0
                raise LiveError(str(exc)) from exc

    def heartbeat(self,lease_id,actor):
        s=self.owned(lease_id,actor)
        if not s["closed"] and s["state"]!="finishing":
            s["expires_at"]=time.time()+self.LEASE_SECONDS
        return self.view(s)

    def settings(self,lease_id,actor,silence_seconds):
        s=self.owned(lease_id,actor)
        if not math.isfinite(silence_seconds) or not .02<=silence_seconds<=4:
            raise LiveError("Silence delay must be between 0.02 and 4 seconds")
        if s["closed"] or s["stop_requested"]:
            raise LiveError("Live link is no longer listening")
        s["silence_seconds"]=silence_seconds
        self.emit(s,"settings",{"silence_seconds":silence_seconds})
        return self.view(s)

    async def request_stop(self,s,reason="stopped"):
        async with s["stop_lock"]:
            if s["closed"] or s["stop_requested"]:
                return self.view(s)
            s["stop_requested"]=reason
            s["stop_requested_at"]=time.time()
            s["state"]="finishing"
            self.emit(s,"state",{"state":"finishing","reason":reason})
            try:
                result=await self.sdk("POST","/"+s["id"]+"/stop",{},timeout=20)
                if result.get("reason") not in (None,"stopped"):
                    s["failure"]=s["failure"] or result["reason"]
            except Exception as exc:
                s["failure"]=s["failure"] or "stop_unconfirmed"
                self.emit(s,"error",{"reason":"stop_unconfirmed","message":str(exc)[:200]})
            return self.view(s)

    async def stop(self,lease_id,actor):
        return await self.request_stop(self.owned(lease_id,actor))

    def events(self,lease_id,actor,after):
        s=self.owned(lease_id,actor)
        if s["events"] and after<s["events"][0]["id"]-1:
            raise LiveError("Live transcript cursor expired; review the link before resuming")
        items=[e for e in s["events"] if e["id"]>after][:200]
        return {"items":items,"next_cursor":items[-1]["id"] if items else after,
                "state":s["state"],"reason":s["reason"],
                "closed":s["closed"] and (items[-1]["id"] if items else after)>=s["cursor"],
                "more":bool(items and items[-1]["id"]<s["cursor"]),"server_time":time.time()}

    async def enqueue_phrase(self,s,phrase):
        if not phrase:
            return
        if phrase["voiced_seconds"]<.18:
            self.emit(s,"segment.skipped",{"segment_id":phrase["segment_id"],"reason":"too_short"})
            return
        try:
            s["queue"].put_nowait(phrase)
        except asyncio.QueueFull:
            # Keep this one bounded phrase while capture stops, then let the
            # current inference free a slot. Do not discard a flushed phrase.
            if s["listener"]:
                return
            s["failure"]="transcription_backpressure"
            self.emit(s,"error",{"reason":"transcription_backpressure",
                "message":"Transcription is falling behind; capture stopped and captured phrases are draining"})
            await self.request_stop(s,"transcription_backpressure")
            await asyncio.wait_for(s["queue"].put(phrase),65)

    async def retain_history(self,s,phrase=None,text=None,complete=False):
        """History failures are visible but cannot suppress a usable final event."""
        try:
            if s["mode"]=="clipboard":
                if phrase and text:
                    s["history_parts"].setdefault(phrase["segment_id"],text)
                if not s["history_parts"]:
                    return
                await asyncio.to_thread(self.worker.store.save_capture,s["history_id"],"quick_clipboard",
                    list(s["history_parts"].items()),complete=complete,started_at=s["started_at"])
            elif phrase and text:
                await asyncio.to_thread(self.worker.store.save_capture,phrase["segment_id"],"live_link",
                    [(phrase["segment_id"],text)],complete=True,started_at=phrase["started_at"])
        except Exception:
            self.emit(s,"history.warning",{"reason":"history_save_failed",
                "message":"This transcription could not be saved to History. Copy the current text to keep it."})

    async def listen(self,s):
        failures=0
        while True:
            phrase=await s["queue"].get()
            if phrase is None:
                return
            s["busy"]=True
            try:
                pcm=phrase.pop("pcm")
                async with self.worker.whisper.inference_lock:
                    result=await self.worker.whisper.transcribe_pcm(pcm)
                failures=0
                await s["listener"].heard(phrase,pcm,str(result.get("text") or "").strip())
            except Exception:
                failures+=1
                if failures>=5:
                    s["failure"]="provider_error"
                    await self.request_stop(s,"provider_error")
            finally:
                s["busy"]=False

    async def infer(self,s):
        if s["listener"]:
            return await self.listen(s)
        from .media import _pcm_to_wav_bytes
        while True:
            phrase=await s["queue"].get()
            if phrase is None:
                return
            try:
                seg_id=phrase["segment_id"]
                flushed_at=float(phrase.get("flushed_at") or time.time())
                pcm=phrase.pop("pcm")
                duration=round(len(pcm)/32000.0,3)
                t_asr_start=time.time()
                self.emit(s,"segment.processing",{"segment_id":seg_id,
                    "started_at":phrase["started_at"],"boundary":phrase["boundary"]})
                store=getattr(self.worker,"store",None)
                if store is not None and hasattr(store,"trace_upsert"):
                    store.trace_upsert(
                        seg_id,
                        recording_started_at=phrase["started_at"],
                        recording_stopped_at=flushed_at,
                        sync_queued_at=flushed_at,
                        sync_started_at=flushed_at,
                        sync_completed_at=flushed_at,
                        import_completed_at=flushed_at,
                        audio_duration_sec=duration,
                        audio_bytes=len(pcm),
                        asr_queued_at=flushed_at,
                        asr_started_at=t_asr_start,
                        status="transcribing",
                    )

                # Race Local Handy Parakeet V3 against Spark GPU Whisper from 0ms!
                asr_local_ms=None
                asr_spark_ms=None
                used_model=getattr(getattr(self.worker,"config",None),"model","large-v3-turbo")
                local_asr=getattr(self.worker,"local_asr",None)
                local_entry=None
                if local_asr is not None:
                    preferred_hash=None
                    btn=getattr(self.worker,"button_link",None)
                    if btn and isinstance(getattr(btn,"history_recipient",None),dict):
                        preferred_hash=btn.history_recipient.get("client_hash")
                    worker_hash,worker_info=local_asr.best_worker(preferred_hash)
                    if worker_info and local_asr.should_race_local(worker_info):
                        try:
                            wav_bytes=_pcm_to_wav_bytes(pcm)
                            local_entry=local_asr.offer("rtc:"+seg_id,seg_id,wav_bytes,duration,worker_hash)
                        except Exception:
                            local_entry=None

                t_race=time.perf_counter()
                try:
                    if local_entry is not None:
                        spark_task=asyncio.create_task(self.worker.whisper.transcribe_pcm(pcm))
                        local_task=asyncio.create_task(local_entry["done"].wait())
                        done_tasks,pending_tasks=await asyncio.wait(
                            [spark_task,local_task],return_when=asyncio.FIRST_COMPLETED
                        )
                        if local_task in done_tasks and local_entry["result"] is not None:
                            for pt in pending_tasks:
                                pt.cancel()
                            result=local_entry["result"]
                            used_model=result.get("model") or "handy/parakeet"
                            asr_local_ms=round(float(result.get("elapsed_ms") or ((time.perf_counter()-t_race)*1000.0)),1)
                        else:
                            try:
                                result=await spark_task
                                asr_spark_ms=round((time.perf_counter()-t_race)*1000.0,1)
                                for pt in pending_tasks:
                                    pt.cancel()
                                local_asr.note_spark_speed(asr_spark_ms,duration)
                            except Exception:
                                await asyncio.wait_for(local_task,timeout=15.0)
                                if local_entry["result"] is None:
                                    raise
                                result=local_entry["result"]
                                used_model=result.get("model") or "handy/parakeet"
                                asr_local_ms=round(float(result.get("elapsed_ms") or ((time.perf_counter()-t_race)*1000.0)),1)
                    else:
                        result=await self.worker.whisper.transcribe_pcm(pcm)
                        asr_spark_ms=round((time.perf_counter()-t_race)*1000.0,1)
                finally:
                    if local_entry is not None and local_asr is not None:
                        local_asr.release("rtc:"+seg_id)

                t_asr_done=time.time()
                text=words_only(str(result.get("text") or "")).strip()
                if text and store is not None and hasattr(store,"apply_saved_vocabulary"):
                    text=store.apply_saved_vocabulary(text)
                if text:
                    await self.retain_history(s,phrase,text)
                router=getattr(store,"page_dictation",None)
                document=router.delivered("capture:"+seg_id) if router and s["mode"]!="clipboard" else None
                self.emit(s,"segment.final",{**phrase,"text":"" if document else text,"model":used_model,
                    **({"document":document,"command":{"name":"Notebook page","target":"document"}} if document else {})})
                if store is not None and hasattr(store,"trace_upsert"):
                    store.trace_upsert(
                        seg_id,
                        asr_completed_at=t_asr_done,
                        asr_winner=used_model,
                        asr_local_ms=asr_local_ms,
                        asr_spark_ms=asr_spark_ms,
                        asr_chars=len(text),
                        transcript_preview=text[:180],
                        final_emitted_at=time.time(),
                        status="delivering" if text else "transcribed",
                    )
            except Exception as exc:
                s["failure"]="provider_error"
                self.emit(s,"error",{"reason":"provider_error","message":str(exc)[:200]})
                await self.request_stop(s,"provider_error")

    async def run(self,s):
        phrase=PhraseBuffer(lambda segment_id,at:self.emit(s,"segment.started",
            {"segment_id":segment_id,"started_at":at}))
        inference=asyncio.create_task(self.infer(s))
        cursor=0;heartbeat_at=0;ended=False
        try:
            while not ended:
                now=time.time()
                if s["listener"]:
                    s["expires_at"]=now+self.LEASE_SECONDS
                    await s["listener"].tick(phrase.segment_id is not None or s["busy"] or not s["queue"].empty())
                if now>s["expires_at"] and not s["stop_requested"]:
                    s["failure"]="lease_expired"
                    await self.request_stop(s,"lease_expired")
                if s["mode"]=="clipboard" and now-s["started_at"]>=30 and not s["stop_requested"]:
                    await self.request_stop(s,"time_limit")
                if now>=heartbeat_at and not s["stop_requested"]:
                    status=await self.sdk("POST","/"+s["id"]+"/heartbeat",{})
                    if status.get("state") in ("starting","streaming"):
                        self.worker.note_status({"state":"STREAMING","recording":True})
                    heartbeat_at=now+5
                result=await self.sdk("GET","/"+s["id"]+"/frames?after="+str(cursor))
                if s["listener"] and result.get("triple_press"):
                    await self.request_stop(s,"stopped")
                if result.get("sequence_gaps") and not s["listener"]:
                    raise LiveError("RTC stream sequence changed; audio may be incomplete")
                for row in result["items"]:
                    cursor=row["id"]
                    if s["mode"]=="clipboard" and s["stop_requested"]=="speech_pause":
                        continue
                    pcm=s["decoder"].decode(base64.b64decode(row["data"],validate=True))
                    phrase.silence_seconds=s["silence_seconds"]
                    complete=phrase.feed(pcm,row["received_at"])
                    await self.enqueue_phrase(s,complete)
                    if complete and complete["boundary"]=="silence" and s["mode"]=="clipboard":
                        await self.request_stop(s,"speech_pause")
                if result.get("state")=="ended" and cursor>=result.get("cursor",cursor):
                    reason=result.get("reason") or "device_ended"
                    if reason!="stopped":
                        s["failure"]=s["failure"] or reason
                        if reason=="disconnected":
                            self.worker.note_unavailable("Clip disconnected during Live link")
                    ended=True
                elif s["stop_requested"] and now-s["stop_requested_at"]>22:
                    raise LiveError("RTC stop was not confirmed within its deadline")
                elif not result["items"] and not s["stop_requested"]:
                    last=result.get("last_frame_at") or s["started_at"]
                    if now-last>8:
                        raise LiveError("Live audio stopped arriving")
                await asyncio.sleep(.1 if s["listener"] else .025)
            await self.enqueue_phrase(s,phrase.flush("stop"))
        except asyncio.CancelledError:
            s["failure"]="service_shutdown"
            await self.request_stop(s,"service_shutdown")
        except Exception as exc:
            s["failure"]=s["failure"] or "audio_unavailable"
            self.emit(s,"error",{"reason":s["failure"],"message":str(exc)[:200]})
            await self.request_stop(s,s["failure"])
        finally:
            s["state"]="finishing"
            # Stop capture before waiting for the bounded inference queue.
            if not s["stop_requested"] and not ended:
                await self.request_stop(s,"stopped")
            async def drain():
                await s["queue"].put(None)
                await inference
            try:
                await asyncio.wait_for(drain(),90)
            except (asyncio.TimeoutError,asyncio.CancelledError):
                inference.cancel()
                await asyncio.gather(inference,return_exceptions=True)
                s["failure"]=s["failure"] or "provider_timeout"
            # A concurrent stop request must finish before publishing its receipt.
            async with s["stop_lock"]:
                pass
            s["decoder"].close()
            if s["listener"]:
                try:
                    await s["listener"].ended(s)
                except Exception:
                    logging.getLogger("pinespeak.devices").exception("Watch mode did not end cleanly")
            else:
                await self.retain_history(s,complete=not bool(s["failure"]))
            s["closed"]=True;s["updated_at"]=time.time()
            s["state"]="error" if s["failure"] else "closed"
            s["reason"]=s["failure"] or s["stop_requested"] or "stopped"
            if s["failure"]:
                self.emit(s,"error",{"reason":s["failure"]})
            self.emit(s,"state",{"state":s["state"],"reason":s["reason"]})
            if not s["listener"]:
                self.worker.whisper.inference_lock.release()
            self.worker.next_poll=self.worker.next_presence=0

    async def close(self):
        if self.active:
            s=self.current
            await self.request_stop(s,"service_shutdown")
            if s["task"]:
                s["task"].cancel()
                await asyncio.gather(s["task"],return_exceptions=True)
        await self.client.aclose()
