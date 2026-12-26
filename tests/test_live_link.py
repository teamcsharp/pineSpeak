"""RTC lifecycle tests use synthetic PCM and fake HTTP/device transports only."""
import asyncio
import base64
import importlib.util
import json
import struct
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE,create_app
from pinespeak.config import Config
from pinespeak.live_link import LiveLink,LiveError,OpusDecoder,PhraseBuffer

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("rtc_owner",ROOT/"integrations/clip_rtc_owner.py")
rtc=importlib.util.module_from_spec(spec)
spec.loader.exec_module(rtc)

VOICE=struct.pack("<h",2000)*320
SILENCE=bytes(640)

class Decoder:
    def decode(self,packet):
        return packet
    def close(self):
        pass

class Whisper:
    def __init__(self):
        self.inference_lock=asyncio.Lock()
        self.calls=[]
        self.entered=asyncio.Event()
        self.release=asyncio.Event()
        self.release.set()
        self.fail=False
    async def transcribe_pcm(self,pcm):
        self.calls.append(pcm)
        self.entered.set()
        await self.release.wait()
        if self.fail:raise RuntimeError("fixture provider unavailable")
        return {"text":" fixture spoken words "}

class SDK:
    def __init__(self,packets=()):
        self.frames=[{"id":i+1,"data":base64.b64encode(p).decode(),"received_at":time.time()}
                     for i,p in enumerate(packets)]
        self.state="streaming"
        self.reason=None
        self.stops=0
        self.starts=0
        self.stop_entered=asyncio.Event()
        self.stop_release=asyncio.Event()
        self.stop_release.set()
        self.stop_failure=False
    async def __call__(self,request):
        path=request.url.path
        if path.endswith("/start"):
            self.starts+=1
        elif path.endswith("/stop"):
            self.stops+=1
            self.stop_entered.set()
            await self.stop_release.wait()
            if self.stop_failure:
                self.state="ended";self.reason="stop_unconfirmed"
                return httpx.Response(503,json={"ok":False,"error":"fixture stop failure"})
            self.state="ended";self.reason="stopped"
        body={"ok":True,"supported":True,"state":self.state,"reason":self.reason,
              "cursor":len(self.frames),"sequence_gaps":0}
        if path.endswith("/frames"):
            after=int(request.url.params.get("after",0))
            body["items"]=[f for f in self.frames if f["id"]>after][:250]
            body["last_frame_at"]=time.time()
        return httpx.Response(200,json=body)

async def make_link(monkeypatch,packets=()):
    monkeypatch.setattr("pinespeak.live_link.OpusDecoder",Decoder)
    worker=SimpleNamespace(config=SimpleNamespace(clip_url="http://fixture"),
        operation=asyncio.Lock(),whisper=Whisper(),note_status=lambda _:None,note_unavailable=lambda _:None,next_poll=1,next_presence=1)
    link=LiveLink(worker)
    await link.client.aclose()
    sdk=SDK(packets)
    link.client=httpx.AsyncClient(base_url="http://fixture",transport=httpx.MockTransport(sdk))
    return link,sdk

async def completed(link):
    await asyncio.wait_for(link.current["task"],4)
    return link.events(link.current["id"],"alice",0)

def test_energy_gate_bounds_phrase_and_preserves_start_id():
    starts=[]
    buffer=PhraseBuffer(lambda sid,at:starts.append((sid,at)),silence_seconds=.6)
    for _ in range(50):assert buffer.feed(SILENCE,1) is None
    for _ in range(12):assert buffer.feed(VOICE,2) is None
    result=None
    for _ in range(30):result=buffer.feed(SILENCE,3) or result
    assert result["boundary"]=="silence" and result["voiced_seconds"]==pytest.approx(.24)
    assert result["segment_id"]==starts[0][0] and result["started_at"]==2
    assert len(result["pcm"])<32000*2
    for _ in range(400):result=buffer.feed(VOICE,4) or result
    assert result["boundary"]=="max_duration" and len(result["pcm"])==32000*8

def test_system_libopus_decodes_silence_without_capture():
    decoder=OpusDecoder()
    try:
        pcm=decoder.decode(bytes.fromhex("f8fffe"))
        assert len(pcm)==640 and PhraseBuffer.rms(pcm)==0
    finally:decoder.close()

def test_clipboard_stops_on_first_pause_and_drains_provider(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch,[VOICE]*12+[SILENCE]*30+[VOICE]*20)
        link.worker.whisper.release.clear()
        try:
            started=await link.start("alice","clipboard",.6)
            await asyncio.wait_for(link.worker.whisper.entered.wait(),2)
            assert not link.current["closed"] and sdk.stops==1
            events=link.events(started["id"],"alice",0)["items"]
            assert [e["event"] for e in events].count("segment.started")==1
            assert any(e["event"]=="segment.processing" for e in events)
            link.worker.whisper.release.set()
            result=await completed(link)
            assert result["closed"] and result["state"]=="closed" and result["reason"]=="speech_pause"
            selected=[e for e in result["items"] if e["event"].startswith("segment.")]
            assert [e["event"] for e in selected]==["segment.started","segment.processing","segment.final"]
            assert len({e["payload"]["segment_id"] for e in selected})==1
            assert selected[-1]["payload"]["boundary"]=="silence"
            assert selected[-1]["payload"]["text"]=="fixture spoken words"
            assert not link.worker.whisper.inference_lock.locked()
            assert sdk.starts==1
        finally:await link.close()
    asyncio.run(scenario())


def test_manual_stop_flushes_phrase_and_drains_inference_once(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch,[VOICE]*12)
        link.worker.whisper.release.clear()
        try:
            started=await link.start("alice","dictation",4)
            # The spoken phrase has no silence boundary; explicit STOP flushes it.
            for _ in range(40):
                if any(e["event"]=="segment.started" for e in link.current["events"]):
                    break
                await asyncio.sleep(.01)
            assert any(e["event"]=="segment.started" for e in link.current["events"])
            assert not link.worker.whisper.calls
            first,second=await asyncio.gather(
                link.stop(started["id"],"alice"),link.stop(started["id"],"alice"))
            assert first["state"]==second["state"]=="finishing"
            await asyncio.wait_for(link.worker.whisper.entered.wait(),2)
            pending=link.events(started["id"],"alice",0)
            assert pending["state"]=="finishing" and not pending["closed"]
            assert not any(e["event"]=="segment.final" for e in pending["items"])
            assert sdk.stops==1 and len(link.worker.whisper.calls)==1
            assert link.worker.whisper.calls[0]==VOICE*12
            assert link.worker.whisper.inference_lock.locked()
            link.worker.whisper.release.set()
            result=await completed(link)
            finals=[e for e in result["items"] if e["event"]=="segment.final"]
            starts=[e for e in result["items"] if e["event"]=="segment.started"]
            assert len(finals)==len(starts)==1
            assert finals[0]["payload"]["boundary"]=="stop"
            assert finals[0]["payload"]["segment_id"]==starts[0]["payload"]["segment_id"]
            assert finals[0]["payload"]["text"]=="fixture spoken words"
            assert result["closed"] and result["state"]=="closed" and result["reason"]=="stopped"
            assert sdk.stops==1 and not link.worker.whisper.inference_lock.locked()
        finally:
            link.worker.whisper.release.set()
            await link.close()
    asyncio.run(scenario())


def test_owner_lease_expiry_and_explicit_reenable(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch)
        try:
            started=await link.start("alice",silence_seconds=.6)
            with pytest.raises(PermissionError):link.heartbeat(started["id"],"bob")
            with pytest.raises(PermissionError):link.events(started["id"],"bob",0)
            with pytest.raises(LiveError):await link.start("bob")
            link.current["expires_at"]=0
            result=await completed(link)
            assert result["closed"] and result["state"]=="error" and result["reason"]=="lease_expired"
            assert sdk.starts==1 and sdk.stops==1
            await asyncio.sleep(.2)
            assert sdk.starts==1
        finally:await link.close()
    asyncio.run(scenario())

def test_disconnect_and_provider_failure_are_not_successful_receipts(monkeypatch):
    async def scenario():
        for reason in ("disconnected","provider"):
            link,sdk=await make_link(monkeypatch,[VOICE]*12+[SILENCE]*30 if reason=="provider" else [])
            try:
                if reason=="provider":link.worker.whisper.fail=True
                else:sdk.state="ended";sdk.reason="disconnected"
                await link.start("alice",silence_seconds=.6)
                result=await completed(link)
                assert result["state"]=="error" and result["closed"]
                assert result["reason"]==("provider_error" if reason=="provider" else "disconnected")
                assert any(e["event"]=="error" for e in result["items"])
            finally:await link.close()
    asyncio.run(scenario())

def test_terminal_receipt_waits_for_stop_confirmation_and_all_pages(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch)
        try:
            started=await link.start("alice",silence_seconds=.6)
            sdk.stop_release.clear();sdk.stop_failure=True
            stop=asyncio.create_task(link.stop(started["id"],"alice"))
            await sdk.stop_entered.wait()
            await asyncio.sleep(.25)
            assert not link.current["closed"]
            sdk.stop_release.set()
            await stop
            result=await completed(link)
            assert result["reason"]=="stop_unconfirmed" and result["state"]=="error"
            s=link.current
            for _ in range(430):link.emit(s,"fixture",{})
            first=link.events(s["id"],"alice",0)
            assert first["more"] and not first["closed"] and len(first["items"])==200
            second=link.events(s["id"],"alice",first["next_cursor"])
            assert second["more"] and not second["closed"]
            final=link.events(s["id"],"alice",second["next_cursor"])
            assert final["closed"] and not final["more"]
        finally:await link.close()
    asyncio.run(scenario())

def test_existing_device_or_inference_work_excludes_rtc(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch)
        try:
            for lock in (link.worker.operation,link.worker.whisper.inference_lock):
                await lock.acquire()
                with pytest.raises(LiveError,match="active"):await link.start("alice",silence_seconds=.6)
                lock.release()
            assert sdk.starts==0
        finally:await link.close()
    asyncio.run(scenario())

class Device:
    def __init__(self):
        self.is_connected=True
        self.session=None
        self.sent=[]
        self.fail_stop=False
        self.fail_status=False
    async def disconnect(self):
        self.is_connected=False
    async def send_command(self,command):
        self.sent.append(command)
        if command=="AT+GSTAT":
            if self.fail_status:raise RuntimeError("fixture lost status")
            return {"ok":True,"data":{"state":"STREAMING" if self.session else "IDLE","session":self.session}}
        if command=="AT+START=rtc":
            self.session="00000000000001"
            return {"ok":True,"data":{"session":self.session}}
        if command.startswith("AT+DOWNLOAD="):
            raw=self.session.encode()
            self._pinespeak_rtc_feed(bytes([0x13,len(raw)])+raw)
        if command=="AT+STOP":
            if self.fail_stop:raise RuntimeError("fixture lost stop")
            self.session=None
            self._pinespeak_rtc_feed(bytes([0x15,0]))
        return {"ok":True}

async def owner_device():
    device=Device()
    async def get_device():return device
    return rtc.RtcOwner(get_device,lambda:False),device

def test_sdk_owner_uses_official_frames_and_same_device_with_bounded_reader():
    async def scenario():
        owner,device=await owner_device()
        result=await owner.start("a"*32)
        assert result["state"]=="streaming"
        for i in range(1510):
            owner.feed(owner.current,b"\x14"+struct.pack("<HH",i,1)+b"x")
        assert len(owner.current["frames"])==1500
        with pytest.raises(rtc.HTTPException):owner.frames("a"*32,0)
        rows=owner.frames("a"*32,10)
        assert len(rows["items"])==250 and rows["sequence_gaps"]==0
        result=await owner.stop("a"*32)
        assert result["state"]=="ended" and not device._pinespeak_rtc_active
        assert device.sent.count("AT+START=rtc")==1
    asyncio.run(scenario())

def test_sdk_failed_stop_keeps_ownership_and_retry_stops_without_normal_recording_damage():
    async def scenario():
        owner,device=await owner_device()
        await owner.start("b"*32)
        device.fail_stop=True
        with pytest.raises(RuntimeError):await owner.stop("b"*32)
        assert owner.active() and device._pinespeak_rtc_active and owner.current["expires_at"]==0
        device.fail_stop=False
        await owner.stop("b"*32)
        assert not owner.active()
        await owner.start("c"*32)
        device.session="later-physical-recording"
        before=device.sent.count("AT+STOP")
        with pytest.raises(RuntimeError,match="final audio"):
            await owner.stop("c"*32)
        assert owner.current["reason"]=="audio_tail_unconfirmed"
        assert device.sent.count("AT+STOP")==before and device.session=="later-physical-recording"
    asyncio.run(scenario())

def test_sdk_watchdog_stops_expired_owner_and_disconnect_is_terminal():
    async def scenario():
        owner,device=await owner_device()
        await owner.start("d"*32)
        owner.current["expires_at"]=0
        watchdog=asyncio.create_task(owner.run())
        try:
            await asyncio.wait_for(owner.current["ended"].wait(),2)
            assert owner.current["reason"]=="lease_expired"
            await owner.start("e"*32)
            device.is_connected=False
            await asyncio.wait_for(owner.current["ended"].wait(),2)
            assert owner.current["reason"]=="disconnected"
        finally:
            watchdog.cancel()
            await asyncio.gather(watchdog,return_exceptions=True)
    asyncio.run(scenario())

def test_sdk_rejects_sync_and_bounds_slow_connection(monkeypatch):
    async def scenario():
        owner,device=await owner_device()
        owner.sync_state=lambda:True
        with pytest.raises(rtc.HTTPException):await owner.start("f"*32)
        assert device.sent==[]
        owner.sync_state=lambda:False
        original=asyncio.wait_for
        async def bounded(awaitable,timeout):
            if timeout==15:
                return await original(awaitable,.01)
            return await original(awaitable,timeout)
        monkeypatch.setattr(rtc.asyncio,"wait_for",bounded)
        async def slow():
            await asyncio.sleep(.1)
            return device
        owner.get_device=slow
        with pytest.raises(asyncio.TimeoutError):await owner.start("f"*32)
        await asyncio.sleep(.15)
        assert device.sent==[] and not owner.active()
    asyncio.run(scenario())

def test_live_api_scopes_ownership_and_normal_record_stop_discovery(tmp_path,monkeypatch):
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({
        "alice":{"token":"alice","scopes":["read","write","device"]},
        "bob":{"token":"bob","scopes":["read","write","device"]},
        "reader":{"token":"reader","scopes":["read"]}}))
    config=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",clients,scheduler=False)
    app=create_app(config,start_worker=False,mount_mcp=False)
    live=app.state.live_link
    monkeypatch.setattr("pinespeak.live_link.OpusDecoder",Decoder)
    sdk=SDK()
    live.client=httpx.AsyncClient(base_url="http://fixture",transport=httpx.MockTransport(sdk))
    worker=app.state.worker
    async def control(action):return {"ok":True,"action":action}
    async def status():return {"state":"IDLE"}
    worker.clip.control=control;worker.clip.status=status
    def headers(name):return {"Authorization":"Bearer "+name}
    with TestClient(app) as client:
        assert client.post(BASE+"/live-link/start",json={},headers=headers("reader")).status_code==403
        response=client.post(BASE+"/live-link/start",json={},headers=headers("alice"))
        assert response.status_code==200
        lease=response.json()["id"]
        assert client.get(BASE+f"/live-link/{lease}/events",headers=headers("bob")).status_code==403
        assert client.post(BASE+f"/live-link/{lease}/stop",headers=headers("bob")).status_code==403
        assert client.post(BASE+"/devices/Clip_B1FB/record/stop",headers=headers("alice")).status_code==409
        assert client.post(BASE+f"/live-link/{lease}/stop",headers=headers("alice")).status_code==200
        for _ in range(30):
            if live.current["closed"]:break
            time.sleep(.05)
        assert client.post(BASE+"/devices/Clip_B1FB/record/stop",headers=headers("alice")).status_code==200
        jobs=app.state.store.jobs()["items"]
        assert any(j["kind"]=="discover" and j["priority"]==10 for j in jobs)


def test_sdk_stop_keeps_audio_tail_until_stream_end():
    async def scenario():
        owner,device=await owner_device()
        await owner.start("a"*32)
        original=device.send_command
        async def delayed(command):
            if command=="AT+STOP":
                loop=asyncio.get_running_loop()
                loop.call_later(.02,device._pinespeak_rtc_feed,bytes([0x14])+struct.pack("<HH",0,4)+b"tail")
                loop.call_later(.04,device._pinespeak_rtc_feed,bytes([0x15,0]))
                device.session=None
                return {"ok":True}
            return await original(command)
        device.send_command=delayed
        await owner.stop("a"*32)
        rows=owner.frames("a"*32,0)
        assert rows["state"]=="ended" and len(rows["items"])==1
        assert base64.b64decode(rows["items"][0]["data"])==b"tail"
    asyncio.run(scenario())

def test_backpressure_preserves_completed_phrase_while_stopping(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch)
        try:
            await link.start("alice",silence_seconds=.6)
            s=link.current
            s["task"].cancel()
            await asyncio.gather(s["task"],return_exceptions=True)
            # Isolate the enqueue lifecycle with a deliberately full bounded queue.
            s["closed"]=False;s["stop_requested"]=None;s["failure"]=None
            s["queue"]=asyncio.Queue(maxsize=1)
            await s["queue"].put({"existing":True})
            phrase={"segment_id":"retained","started_at":1,"pcm":VOICE*12,
                    "voiced_seconds":.24,"boundary":"max_duration"}
            pending=asyncio.create_task(link.enqueue_phrase(s,phrase))
            await sdk.stop_entered.wait()
            await asyncio.sleep(.02)
            assert not pending.done()
            assert (await s["queue"].get())=={"existing":True}
            await pending
            assert await s["queue"].get() is phrase
            assert s["failure"]=="transcription_backpressure"
            s["closed"]=True
        finally:await link.close()
    asyncio.run(scenario())


def test_disconnect_during_explicit_stop_cannot_be_success(monkeypatch):
    async def scenario():
        owner,device=await owner_device()
        await owner.start("b"*32)
        original=device.send_command
        async def disconnect_stop(command):
            if command=="AT+STOP":
                device._pinespeak_rtc_feed(bytes([0x15,2]))
                return {"ok":True}
            return await original(command)
        device.send_command=disconnect_stop
        result=await owner.stop("b"*32)
        assert result["reason"]=="disconnected"
        link,sdk=await make_link(monkeypatch)
        try:
            started=await link.start("alice",silence_seconds=.6)
            sdk.stop_release.clear()
            stop=asyncio.create_task(link.stop(started["id"],"alice"))
            await sdk.stop_entered.wait()
            sdk.state="ended";sdk.reason="disconnected"
            await asyncio.sleep(.2)
            sdk.stop_release.set()
            await stop
            result=await completed(link)
            assert result["state"]=="error" and result["reason"]=="disconnected"
        finally:await link.close()
    asyncio.run(scenario())


def test_concurrent_stop_empty_page_does_not_skip_later_tail(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch)
        try:
            started=await link.start("alice",silence_seconds=.6)
            sdk.stop_release.clear()
            stop=asyncio.create_task(link.stop(started["id"],"alice"))
            await sdk.stop_entered.wait()
            await asyncio.sleep(.2)  # Capture sees an empty page while STOP is pending.
            sdk.frames=[{"id":i+1,"data":base64.b64encode(VOICE).decode(),"received_at":time.time()}
                        for i in range(12)]
            await asyncio.sleep(.2)
            sdk.stop_release.set()
            await stop
            result=await completed(link)
            finals=[e for e in result["items"] if e["event"]=="segment.final"]
            assert len(finals)==1 and finals[0]["payload"]["boundary"]=="stop"
            assert result["closed"] and result["state"]=="closed"
        finally:await link.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("delay,quiet_frames",[(.02,1),(1.5,75),(4,200)])
def test_silence_delay_boundaries_use_frame_duration(delay,quiet_frames):
    started=[]
    buffer=PhraseBuffer(lambda *args:started.append(args),silence_seconds=delay)
    assert PhraseBuffer(lambda *args:None).silence_seconds==1.5
    for _ in range(12):assert buffer.feed(VOICE,1) is None
    for _ in range(quiet_frames-1):assert buffer.feed(SILENCE,2) is None
    result=buffer.feed(SILENCE,2)
    assert result["boundary"]=="silence" and result["segment_id"]==started[0][0]

def test_silence_setting_updates_current_phrase_and_owner_controls(monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch,[VOICE]*12+[SILENCE]*10)
        try:
            initial=await link.start("alice","clipboard")
            assert initial["silence_seconds"]==1.5
            await asyncio.sleep(.2)
            assert not link.current["closed"] and not link.worker.whisper.calls
            with pytest.raises(PermissionError):link.settings(initial["id"],"bob",.02)
            view=link.settings(initial["id"],"alice",.02)
            assert view["silence_seconds"]==.02
            sdk.frames.append({"id":len(sdk.frames)+1,"data":base64.b64encode(SILENCE).decode(),"received_at":time.time()})
            result=await completed(link)
            assert result["closed"] and result["reason"]=="speech_pause"
            assert any(e["event"]=="settings" and e["payload"]["silence_seconds"]==.02 for e in result["items"])
        finally:await link.close()
    asyncio.run(scenario())

def test_silence_api_validation_scopes_and_start_settings_echo(tmp_path,monkeypatch):
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({
        "alice":{"token":"alice","scopes":["read","write","device"]},
        "bob":{"token":"bob","scopes":["read","write","device"]},
        "writer":{"token":"writer","scopes":["read","write"]},
        "reader":{"token":"reader","scopes":["read"]}}))
    app=create_app(Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",clients,scheduler=False),
                   start_worker=False,mount_mcp=False)
    monkeypatch.setattr("pinespeak.live_link.OpusDecoder",Decoder)
    sdk=SDK()
    app.state.live_link.client=httpx.AsyncClient(base_url="http://fixture",transport=httpx.MockTransport(sdk))
    def headers(who):return {"Authorization":"Bearer "+who}
    with TestClient(app) as client:
        for value in (0,.019,4.001,-1,True,False,"NaN","Infinity","-Infinity"):
            assert client.post(BASE+"/live-link/start",headers=headers("alice"),json={"silence_seconds":value}).status_code==422
        started=client.post(BASE+"/live-link/start",headers=headers("alice"),json={"silence_seconds":4}).json()
        assert started["silence_seconds"]==4
        route=BASE+"/live-link/"+started["id"]+"/settings"
        for actor in ("bob","writer","reader"):
            assert client.post(route,headers=headers(actor),json={"silence_seconds":.02}).status_code==403
        for value in (0,.019,4.001,-1,True,False,"NaN","Infinity","-Infinity"):
            assert client.post(route,headers=headers("alice"),json={"silence_seconds":value}).status_code==422
        for raw in ('{"silence_seconds":NaN}','{"silence_seconds":Infinity}','{"silence_seconds":-Infinity}'):
            response=client.post(route,headers={**headers("alice"),"Content-Type":"application/json"},content=raw)
            assert response.status_code in (400,422)  # Invalid JSON tokens or nonfinite values are rejected.
        updated=client.post(route,headers=headers("alice"),json={"silence_seconds":.02})
        assert updated.status_code==200 and updated.json()["silence_seconds"]==.02
        assert client.post(BASE+"/live-link/"+started["id"]+"/stop",headers=headers("alice")).status_code==200
