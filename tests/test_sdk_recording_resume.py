"""Synthetic observer continuity: no Bluetooth, capture, or clipboard actions."""
import asyncio
from types import SimpleNamespace
import httpx
import pytest
from fastapi import FastAPI
from integrations.pinespeak_button_events import ButtonEvents, install

SID="20261225120000"
OTHER="20261225120001"
LEASE="a"*32

def setup(reconnect=True):
    clock=[1000.0]
    device=SimpleNamespace(is_connected=True,event_callback=None)
    observer=ButtonEvents(lambda:device,clock=lambda:clock[0]);observer.attach(device)
    device.event_callback({"event":"state","state":"IDLE","session":SID})
    device.event_callback({"event":"state","state":"RECORDING","session":SID})
    start=observer.snapshot()["events"][-1]
    observer.audio_vis(device,bytes([3]*13))
    if reconnect:
        device.is_connected=False;observer.connection(device,False)
        device.is_connected=True;observer.connection(device,True)
        ticket=observer.command_started(device,"AT+GSTAT")
        observer.command_finished(device,ticket,{"ok":True,"data":{"state":"RECORDING","session":SID}})
    clock[0]+=5
    args=dict(device=device,boot_id=observer.boot_id,epoch=observer.connection_epoch,sid=SID,
        start_cursor=start["cursor"],start_epoch=start["connection_epoch"],lease_id=LEASE,not_after=clock[0]+3)
    return observer,device,clock,args

def test_resume_restores_observation_only_and_requires_fresh_voice():
    o,d,clock,args=setup();events=list(o.events)
    result=o.resume_observation(**args)
    assert result["ok"] and o.audio_activity is None and list(o.events)==events
    assert o.active["continuity_lease_id"]==LEASE
    o.audio_vis(d,bytes([0]*13));assert not o.audio_activity["voice_seen"]
    with pytest.raises(ValueError):o.validate_silence_stop(d,o.boot_id,o.connection_epoch,SID,.02,LEASE,clock[0]+3)
    o.audio_vis(d,bytes([3]*13));clock[0]+=.2;o.audio_vis(d,bytes([0]*13))
    before=dict(o.audio_activity);o.resume_observation(**args);assert o.audio_activity==before
    clock[0]+=.2;o.audio_vis(d,bytes([0]*13))
    o.validate_silence_stop(d,o.boot_id,o.connection_epoch,SID,.02,LEASE,clock[0]+3)
    with pytest.raises(ValueError):o.validate_silence_stop(d,o.boot_id,o.connection_epoch,SID,.02,"b"*32,clock[0]+3)
    d.event_callback({"event":"state","state":"IDLE","session":SID})
    assert o.snapshot()["events"][-1]["type"]=="recording.stopped"
    assert o.snapshot()["events"][-1]["source"]=="device"

@pytest.mark.parametrize("bad",["boot","epoch","sid","cursor","start_epoch","expired","revoked","rtc","disconnected","command","stopped","reused","evicted","too_old","other_lease"])
def test_resume_rejects_changed_expired_or_unowned_recording(bad):
    o,d,clock,args=setup()
    if bad=="boot":args["boot_id"]="other"
    elif bad=="epoch":args["epoch"]+=1
    elif bad=="sid":args["sid"]=OTHER
    elif bad=="cursor":args["start_cursor"]+=1
    elif bad=="start_epoch":args["start_epoch"]+=1
    elif bad=="expired":args["not_after"]=clock[0]
    elif bad=="revoked":o.revoke(LEASE)
    elif bad=="rtc":d._pinespeak_rtc_active=True
    elif bad=="disconnected":d.is_connected=False
    elif bad=="command":o.command_started(d,"AT+START")
    elif bad=="stopped":o.append("recording.stopped",SID,"device")
    elif bad=="reused":o.append("recording.started",SID,"device")
    elif bad=="evicted":o.events.clear()
    elif bad=="too_old":clock[0]+=3601;args["not_after"]=clock[0]+3
    elif bad=="other_lease":o.resume_observation(**args);args["lease_id"]="b"*32
    with pytest.raises(ValueError):o.resume_observation(**args)

def test_resume_http_route_only_uses_existing_metadata():
    async def run():
        d=SimpleNamespace(is_connected=True,event_callback=None)
        app=FastAPI();o=install(app,lambda:d);o.attach(d)
        d.event_callback({"event":"state","state":"IDLE","session":SID})
        d.event_callback({"event":"state","state":"RECORDING","session":SID})
        start=o.events[-1]
        d.is_connected=False;o.connection(d,False);d.is_connected=True;o.connection(d,True)
        ticket=o.command_started(d,"AT+GSTAT");o.command_finished(d,ticket,{"ok":True,"data":{"state":"RECORDING","session":SID}})
        body=dict(boot_id=o.boot_id,connection_epoch=o.connection_epoch,session_id=SID,start_cursor=start["cursor"],
            start_connection_epoch=start["connection_epoch"],lease_id=LEASE,not_after=o.clock()+3)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as c:
            assert (await c.get("/api/button-events")).json()["continuity_resume_supported"] is True
            assert (await c.post("/api/button-events/resume-observation",json={**body,"start_cursor":True})).status_code==422
            assert (await c.post("/api/button-events/resume-observation",json={**body,"extra":1})).status_code==422
            assert (await c.post("/api/button-events/resume-observation",json=body)).status_code==200
            assert (await c.post("/api/button-events/revoke",json={"lease_id":LEASE})).status_code==200
            assert (await c.post("/api/button-events/resume-observation",json=body)).status_code==409
    asyncio.run(run())


def test_http_gap_binds_exact_active_recording_and_preserves_fresh_energy():
    o,d,clock,args=setup(reconnect=False)
    o.audio_vis(d,bytes([3]*13));clock[0]+=.2;o.audio_vis(d,bytes([0]*13))
    clock[0]+=.2;o.audio_vis(d,bytes([0]*13))
    energy=dict(o.audio_activity);events=list(o.events)
    assert o.resume_observation(**args)["ok"]
    assert o.audio_activity==energy and list(o.events)==events
    o.validate_silence_stop(d,o.boot_id,o.connection_epoch,SID,.02,LEASE,clock[0]+3)
    with pytest.raises(ValueError):
        o.validate_silence_stop(d,o.boot_id,o.connection_epoch,SID,.02,"b"*32,clock[0]+3)
    clock[0]+=1
    with pytest.raises(ValueError):
        o.validate_silence_stop(d,o.boot_id,o.connection_epoch,SID,.02,LEASE,clock[0]+3)


@pytest.mark.parametrize("change",["missing_active","other_session","command_source","claimed_by_other"])
def test_http_gap_cannot_adopt_unowned_same_connection_baseline(change):
    o,d,clock,args=setup(reconnect=False)
    if change=="missing_active":o.active=None
    elif change=="other_session":o.active["session_id"]=OTHER
    elif change=="command_source":o.active["source"]="command"
    else:o.active["continuity_lease_id"]="b"*32
    with pytest.raises(ValueError):o.resume_observation(**args)


def test_a_status_without_a_session_right_after_a_start_does_not_lose_the_stop():
    o,d,clock,_=setup(reconnect=False)
    ticket=o.command_started(d,"AT+GSTAT")
    o.command_finished(d,ticket,{"ok":True,"data":{"state":"RECORDING","session":None,"recording":False}})
    d.event_callback({"event":"state","state":"RECORDING","session":None})
    d.event_callback({"event":"state","state":"IDLE","session":SID,"duration":18})
    assert [e["type"] for e in o.snapshot()["events"]][-2:]==["recording.started","recording.stopped"]
