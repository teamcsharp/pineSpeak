"""RTC HTTP adapter inside the existing Clip Control process; never opens BLE."""
import asyncio
import base64
import importlib
import os
import sys
import time
import types
from collections import deque
from pathlib import Path
from typing import Literal
from fastapi import HTTPException,Query
from pydantic import BaseModel,Field,ConfigDict


def official_protocol():
    name="_pinespeak_official_clip"
    if name not in sys.modules:
        root=Path(os.environ.get("PINESPEAK_CLIP_SDK",
            "/home/ehm_eckx/services/reSpeaker_Clip/sdk/src/clip"))
        if not (root/"protocol.py").is_file():
            raise RuntimeError("Official Clip protocol parser is not installed")
        package=types.ModuleType(name)
        package.__path__=[str(root)]
        sys.modules[name]=package
    return importlib.import_module(name+".protocol")


class RtcStart(BaseModel):
    model_config=ConfigDict(extra="forbid")
    id: str=Field(min_length=32,max_length=32,pattern=r"^[a-f0-9]+$")


class RtcOwner:
    def __init__(self,get_device,sync_state,protocol=None):
        self.get_device=get_device
        self.sync_state=sync_state
        self.protocol=protocol or official_protocol()
        self.lock=asyncio.Lock()
        self.current=None
        self.watchdog=None

    def active(self):
        return bool(self.current and self.current["state"] in ("starting","streaming","stopping"))

    def check(self,lease_id):
        if not self.current or self.current["id"]!=lease_id:
            raise HTTPException(404,"RTC lease not found")
        return self.current

    def view(self,s):
        return {k:s.get(k) for k in ("id","session_id","state","reason","last_frame_at","expires_at",
            "frames_received","sequence_gaps","cursor")}|{
            "triple_press":bool(getattr(s["device"],"_pinespeak_rtc_triple_press",False))}

    async def command(self,device,command):
        device._pinespeak_rtc_command_task=asyncio.current_task()
        try:
            async with asyncio.timeout(6):
                response=await device.send_command(command)
            if not response.get("ok"):
                raise RuntimeError(str(response.get("error","Clip rejected RTC command"))[:200])
            return response
        finally:
            device._pinespeak_rtc_command_task=None

    def release(self,s):
        device=s["device"]
        device._pinespeak_rtc_active=False
        device._pinespeak_rtc_feed=None

    def feed(self,s,raw):
        if self.current is not s or s["state"] not in ("starting","streaming","stopping"):
            return
        try:
            frame=self.protocol.decode_file_frame(raw)
            if isinstance(frame,self.protocol.StreamStartFrame):
                if s.get("stream_started"):
                    raise ValueError("Duplicate RTC stream start")
                if s.get("session_id") and frame.session_id!=s["session_id"]:
                    raise ValueError("RTC session mismatch")
                s["session_id"]=frame.session_id
                s["stream_started"]=True
                s["state"]="streaming"
                s["started"].set()
            elif isinstance(frame,self.protocol.StreamDataFrame):
                if not s.get("stream_started"):
                    raise ValueError("RTC data before stream start")
                if frame.sequence!=s["expected_sequence"]:
                    s["sequence_gaps"]+=1
                s["expected_sequence"]=(frame.sequence+1)&65535
                s["cursor"]+=1
                s["frames_received"]+=1
                s["last_frame_at"]=time.time()
                s["frames"].append((s["cursor"],bytes(frame.payload),s["last_frame_at"]))
            elif isinstance(frame,self.protocol.StreamEndFrame):
                self.finish(s,{0:"stopped",1:"timeout",2:"disconnected"}.get(frame.reason,"device_ended"))
            else:
                raise ValueError("Unexpected file transfer frame in RTC stream")
        except Exception as exc:
            s["reason"]="protocol_error: "+str(exc)[:160]
            s["started"].set()
            asyncio.create_task(self.stop(s["id"],s["reason"]))

    async def start(self,lease_id):
        # Bound the entire startup, not just discovery. Cancellation runs the
        # existing cleanup before a later client could take ownership.
        return await asyncio.wait_for(self._start(lease_id),22)

    async def _start(self,lease_id):
        async with self.lock:
            if self.active():
                if self.current["id"]==lease_id:
                    return self.view(self.current)
                raise HTTPException(409,"Another RTC lease owns the Clip")
            if self.sync_state():
                raise HTTPException(409,"A stored recording transfer is active")
            deadline=time.monotonic()+15
            device=await asyncio.wait_for(self.get_device(),15)
            if time.monotonic()>deadline:
                raise HTTPException(503,"Clip connection was not ready; enable Live link again")
            status=(await device.send_command("AT+GSTAT")).get("data",{})
            if status.get("state")!="IDLE" or status.get("recording") or status.get("sync"):
                raise HTTPException(409,"Stop the existing recording or transfer before Live link")
            s={"id":lease_id,"session_id":None,"device":device,"state":"starting","reason":None,
               "expires_at":time.time()+20,"last_frame_at":None,"frames_received":0,"sequence_gaps":0,
               "cursor":0,"expected_sequence":0,"frames":deque(maxlen=1500),
               "started":asyncio.Event(),"ended":asyncio.Event()}
            self.current=s
            device._pinespeak_rtc_feed=lambda raw:self.feed(s,raw)
            device._pinespeak_rtc_active=True
            device._pinespeak_rtc_triple_press=False
            try:
                response=await self.command(device,"AT+START=rtc")
                sid=str((response.get("data") or {}).get("session") or response.get("session") or "")
                if not sid or not sid.replace("_","").replace("-","").isalnum() or len(sid)>80:
                    raise RuntimeError("Clip returned no valid RTC session")
                s["session_id"]=sid
                await self.command(device,"AT+DOWNLOAD="+sid)
                await asyncio.wait_for(s["started"].wait(),12)
                if s["state"]!="streaming":
                    raise RuntimeError(s["reason"] or "RTC stream did not start")
                return self.view(s)
            except BaseException:
                s["reason"]=s["reason"] or "start_failed"
                try:
                    if s["session_id"]:
                        await asyncio.wait_for(self._stop_locked(s,s["reason"]),8)
                    else:
                        # A lost START response leaves ownership uncertain. Closing
                        # this existing BLE connection stops RTC without issuing STOP
                        # against a later physical-button recording.
                        await asyncio.wait_for(device.disconnect(),8)
                        self.finish(s,s["reason"])
                except Exception:
                    s["state"]="stopping"
                    s["expires_at"]=0
                raise

    def heartbeat(self,lease_id):
        s=self.check(lease_id)
        if not self.active():
            return self.view(s)
        s["expires_at"]=time.time()+20
        return self.view(s)

    def frames(self,lease_id,after):
        s=self.check(lease_id)
        if s["frames"] and after<s["frames"][0][0]-1:
            raise HTTPException(409,"RTC reader fell behind; audio is incomplete")
        rows=[{"id":i,"data":base64.b64encode(data).decode(),"received_at":at}
              for i,data,at in s["frames"] if i>after][:250]
        return {**self.view(s),"items":rows,"next_cursor":rows[-1]["id"] if rows else after}

    def finish(self,s,reason):
        if s["state"]=="ended" and s.get("reason") not in (None,"stopped"):
            reason=s["reason"]
        s["state"]="ended"
        s["reason"]=reason
        s["ended"].set()
        s["started"].set()
        self.release(s)

    async def _stop_locked(self,s,reason):
        if s["state"]=="ended":
            return self.view(s)
        s["state"]="stopping"
        s["reason"]=reason
        s["expires_at"]=0
        device=s["device"]
        try:
            if device.is_connected:
                current=(await self.command(device,"AT+GSTAT")).get("data",{})
                if current.get("session")==s["session_id"] and s["session_id"]:
                    await self.command(device,"AT+STOP")
                elif current.get("state")!="IDLE" and not current.get("session"):
                    raise RuntimeError("RTC stop has not been confirmed")
                # A different session belongs to a later physical-button recording.
                # Even when already IDLE, retain the old tap for ordered final data.
                if s.get("stream_started") and not s["ended"].is_set():
                    try:
                        await asyncio.wait_for(s["ended"].wait(),2)
                    except asyncio.TimeoutError:
                        check=(await self.command(device,"AT+GSTAT")).get("data",{})
                        if check.get("state")=="IDLE" or (check.get("session") and check["session"]!=s["session_id"]):
                            self.finish(s,"audio_tail_unconfirmed")
                        raise RuntimeError("RTC final audio was not confirmed")
            else:
                reason="disconnected"
            self.finish(s,reason)
        except BaseException:
            # The watchdog retries while ownership remains exclusive.
            if s["state"]!="ended":
                s["state"]="stopping"
            raise
        return self.view(s)

    async def stop(self,lease_id,reason="stopped"):
        async with self.lock:
            return await self._stop_locked(self.check(lease_id),reason)

    async def glyphy(self,lease_id,task):
        """Tell the Clip that this stream is watch mode, or that it caught a word. Needs firmware 1.0.5."""
        async with self.lock:
            s=self.check(lease_id)
            if s["state"]!="streaming":
                raise HTTPException(409,"Watch mode is not running")
            try:
                await self.command(s["device"],"AT+GLYPHY="+task)
            except Exception as exc:
                raise HTTPException(409,"The pendant needs firmware 1.0.5 for watch mode" if task=="watch" else "The pendant did not answer") from exc
            return self.view(s)

    async def run(self):
        while True:
            try:
                if self.active():
                    s=self.current
                    if not s["device"].is_connected:
                        self.finish(s,"disconnected")
                    elif time.time()>s["expires_at"]:
                        await self.stop(s["id"],s["reason"] if s["state"]=="stopping" else "lease_expired")
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(1)


def install(app,get_device,sync_state):
    owner=RtcOwner(get_device,sync_state)
    @app.get("/api/rtc")
    def capabilities():
        return {"ok":True,"supported":True,"codec":"opus","sample_rate":16000,"channels":1,
                "lease_seconds":20,"active":owner.active()}
    @app.post("/api/rtc/start")
    async def start(req:RtcStart):
        return {"ok":True,**await owner.start(req.id)}
    @app.get("/api/rtc/{lease_id}/frames")
    def frames(lease_id:str,after:int=Query(0,ge=0)):
        return {"ok":True,**owner.frames(lease_id,after)}
    @app.post("/api/rtc/{lease_id}/heartbeat")
    def heartbeat(lease_id:str):
        return {"ok":True,**owner.heartbeat(lease_id)}
    @app.post("/api/rtc/{lease_id}/stop")
    async def stop(lease_id:str):
        return {"ok":True,**await owner.stop(lease_id)}
    @app.post("/api/rtc/{lease_id}/glyphy/{task}")
    async def glyphy(lease_id:str,task:Literal["watch","heard"]):
        return {"ok":True,**await owner.glyphy(lease_id,task)}
    @app.on_event("startup")
    async def begin_watchdog():
        owner.watchdog=asyncio.create_task(owner.run())
    @app.on_event("shutdown")
    async def close_watchdog():
        if owner.active():
            try:
                await owner.stop(owner.current["id"],"service_shutdown")
            except Exception:
                pass
        if owner.watchdog:
            owner.watchdog.cancel()
            await asyncio.gather(owner.watchdog,return_exceptions=True)
    return owner
