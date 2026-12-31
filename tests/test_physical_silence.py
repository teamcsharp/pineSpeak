"""Physical pause handling and recovery; no real BLE/device/audio commands."""
import asyncio
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace, ModuleType
from unittest.mock import patch

import httpx
import pytest
from integrations.pinespeak_button_events import ButtonEvents
from test_button_link import fixture, complete, finals, SID, SID2
from pinespeak.live_link import LiveError
from pinespeak.worker import Worker
from pinespeak.config import Config
from pinespeak.store import Store

ROOT=Path(__file__).resolve().parents[1]


def packed(levels):
    assert len(levels)==13
    return bytes([levels[i] | levels[i+1]<<4 for i in range(0,12,2)]+[levels[-1]])


def validate(observer,device,boot,epoch,sid,seconds):
    return observer.validate_silence_stop(device,boot,epoch,sid,seconds,"1"*32,observer.clock()+3)


def energy_fixture():
    now=[1000.0]
    device=SimpleNamespace(is_connected=True,event_callback=None)
    observer=ButtonEvents(lambda:device,clock=lambda:now[0])
    observer.attach(device)
    device.event_callback({'event':'state','state':'IDLE','session':SID})
    device.event_callback({'event':'state','state':'RECORDING','session':SID})
    return observer,device,now


def speak_then_quiet(observer,device,now):
    observer.audio_vis(device,packed([3]*13))
    now[0]+=.2;observer.audio_vis(device,packed([0]*13))
    now[0]+=1.5;observer.audio_vis(device,packed([0]*13))
    # A missing notification interval restarts silence; follow with a real run.
    for _ in range(8):
        now[0]+=.2;observer.audio_vis(device,packed([0]*13))


def test_energy_no_voice_missing_packets_stale_and_recent_window():
    observer,device,now=energy_fixture()
    observer.audio_vis(device,packed([0]*13))
    assert observer.audio_activity['quiet_since'] is None
    with pytest.raises(ValueError):validate(observer,device,observer.boot_id,1,SID,.02)
    observer.audio_vis(device,packed([3]*13))
    now[0]+=.2
    observer.audio_vis(device,packed([3]*8+[0]*5))
    assert observer.audio_activity['quiet_since']==pytest.approx(now[0]-.1)  # the pause began after the last loud slice
    now[0]+=.2;observer.audio_vis(device,packed([0]*13))
    validate(observer,device,observer.boot_id,1,SID,.02)
    now[0]+=1
    with pytest.raises(ValueError):validate(observer,device,observer.boot_id,1,SID,.02)
    observer.audio_vis(device,packed([0]*13))
    assert observer.audio_activity['quiet_since']==now[0]
    now[0]+=.2;observer.audio_vis(device,packed([0]*13))
    validate(observer,device,observer.boot_id,1,SID,.02)
    observer.audio_vis(device,packed([0]*8+[3]*5))
    with pytest.raises(ValueError):validate(observer,device,observer.boot_id,1,SID,.02)


def test_energy_never_controls_old_command_rtc_or_reconnected_session():
    observer,device,now=energy_fixture();speak_then_quiet(observer,device,now)
    for boot,epoch,sid in [('wrong',1,SID),(observer.boot_id,3,SID),(observer.boot_id,1,SID2)]:
        with pytest.raises(ValueError):validate(observer,device,boot,epoch,sid,1.5)
    device._pinespeak_rtc_active=True
    with pytest.raises(ValueError):validate(observer,device,observer.boot_id,1,SID,1.5)
    device._pinespeak_rtc_active=False
    observer.connection(device,False);observer.connection(device,True)
    assert observer.audio_activity is None
    observer.audio_vis(device,packed([3]*13));assert observer.audio_activity is None


def staged_device():
    sdk=Path('/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests')
    if str(sdk) not in sys.path:sys.path.insert(0,str(sdk))
    spec=importlib.util.spec_from_file_location('clip.physical_guard_staged',ROOT/'runtime/rtc-stage/client.py')
    module=importlib.util.module_from_spec(spec)
    bleak=ModuleType('bleak');exceptions=ModuleType('bleak.exc')
    class NoHardware:
        def __init__(self,*args,**kwargs):raise AssertionError('No real BLE client may be constructed')
    bleak.BleakClient=bleak.BleakScanner=NoHardware;exceptions.BleakError=RuntimeError
    package=ModuleType('clip');package.__path__=[str(sdk/'clip')]
    with patch.dict(sys.modules,{'bleak':bleak,'bleak.exc':exceptions,'clip':package}):
        spec.loader.exec_module(module)
    device=module.ClipDevice.__new__(module.ClipDevice)
    device._debug=False;device._connected=True;device._unsynced=False
    device._response_queue=asyncio.Queue();device._response_buffer=bytearray();device._buffer_lock=threading.Lock()
    device._loop=asyncio.get_running_loop();device._audio_vis_callback=None
    writes=[]
    async def write(*args):writes.append(args)
    device.client=SimpleNamespace(is_connected=True,write_gatt_char=write)
    device._drain=lambda:None
    async def settled():pass
    device._settle=settled
    async def reply(*args):return {'ok':True,'data':{'session':SID,'duration':3}}
    device._next_reply=reply
    now=[1000.0]
    observer=ButtonEvents(lambda:device,clock=lambda:now[0]);observer.attach(device)
    device.event_callback({'event':'state','state':'IDLE','session':SID})
    device.event_callback({'event':'state','state':'RECORDING','session':SID})
    speak_then_quiet(observer,device,now)
    return device,observer,now,writes


@pytest.mark.parametrize('change',['new_session','voice','disconnect','missing_telemetry','revoked','expired','valid'])
def test_guard_runs_after_command_settling_before_ble_write(change):
    async def run():
        device,observer,now,writes=staged_device()
        async def settle():
            if change=='new_session':
                device.event_callback({'event':'state','state':'IDLE','session':SID})
                device.event_callback({'event':'state','state':'RECORDING','session':SID2})
            elif change=='voice':observer.audio_vis(device,packed([3]*13))
            elif change=='disconnect':observer.connection(device,False)
            elif change=='missing_telemetry':now[0]+=2
            elif change=='revoked':observer.revoke('1'*32)
            elif change=='expired':now[0]+=4
        device._settle=settle
        if change=='valid':
            result=await device._pinespeak_stop_physical(observer.boot_id,1,SID,1.5,"1"*32,now[0]+3)
            assert result['ok'] and len(writes)==1 and b'AT+STOP' in writes[0][1]
            assert [e['type'] for e in observer.snapshot()['events']]==['recording.started','recording.stopped']
            assert observer.state=='IDLE'
        else:
            with pytest.raises(ValueError):await device._pinespeak_stop_physical(observer.boot_id,1,SID,1.5,"1"*32,now[0]+3)
            assert not writes
            if change=='new_session':assert observer.active['session_id']==SID2
    asyncio.run(run())


def test_button_pause_requests_one_guarded_stop_and_remains_armed(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path);link.LEAST_SILENCE=0  # how it ends, not when
        original=journal.__call__;stops=[];audio={}
        async def transport(request):
            if request.method=='POST':
                if request.url.path=='/api/button-events/revoke':return httpx.Response(200,json={'ok':True})
                assert request.url.path=='/api/button-events/stop-on-silence'
                stops.append(json.loads(request.content))
                return httpx.Response(200,json={'ok':True,'session_id':SID})
            response=await original(request);data=response.json()
            data.update(silence_stop_supported=True,audio_activity=audio or None,session_id=SID)
            return httpx.Response(200,json=data)
        await link.client.aclose();link.client=httpx.AsyncClient(base_url='http://fixture',transport=httpx.MockTransport(transport))
        link.EARLY_SILENCE=0
        try:
            start=await link.start('pinebox','computer-one-instance',.02)
            assert not stops
            journal.state='RECORDING';journal.add('recording.started')
            await link.poll(link.current)
            began=journal.events[-1]['observed_at']
            audio.update(session_id=SID,connection_epoch=1,voice_seen=True,observed_at=time.time(),quiet_since=began+.001)
            link.current['silence_seconds']=2;await link.poll(link.current)
            shown=link.events(start['id'],'pinebox',0)['pause']  # the ring on the computer
            assert shown['session_id']==SID and shown['seconds']==2 and 1.5<shown['remaining']<=2 and not stops
            audio['quiet_since']=None;await link.poll(link.current)
            assert link.events(start['id'],'pinebox',0)['pause'] is None  # speaking again
            audio.update(observed_at=time.time(),quiet_since=began+.001);link.current['silence_seconds']=.02
            await asyncio.sleep(.025);await link.poll(link.current)
            assert link.events(start['id'],'pinebox',0)['pause']['remaining']==0
            assert len(stops)==1 and stops[0]['silence_seconds']==.02
            await link.poll(link.current);assert len(stops)==1
            journal.state='IDLE';journal.add('recording.stopped')
            await link.poll(link.current);complete(store);await link.poll(link.current)
            assert link.events(start['id'],'pinebox',0)['pause'] is None
            assert len(finals(link,start['id']))==1 and link.current['state']=='armed'
            assert link.settings(start['id'],'pinebox',4)['silence_seconds']==4
            with pytest.raises(PermissionError):link.settings(start['id'],'other',1.5)
            for value in (0,.01,4.1,float('nan'),True):
                with pytest.raises(LiveError):link.settings(start['id'],'pinebox',value)
        finally:await link.close();await live.close()
    asyncio.run(run())


def test_stopped_pending_routes_but_unfinished_requires_return_inventory(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path)
        try:
            start=await link.start('pinebox','computer-one-instance')
            journal.add('recording.started');journal.add('recording.stopped')
            journal.add('recording.started',SID2)
            await link.poll(link.current)
            journal.connected=False;await link.poll(link.current)
            page=link.events(start['id'],'pinebox',0)
            assert page['state']=='waiting' and page['retained_segments']==[SID]
            assert list(link.current['pending'])==[SID,SID2]
            assert link.current['pending'][SID2]['continuity'] and not link.current['pending'][SID2].get('completion_verified')
            complete(store);complete(store,SID2)
            await link.poll(link.current)
            assert [e['payload']['session_id'] for e in finals(link,start['id'])]==[SID]
            journal.connected=True;journal.connection_epoch+=2
            await link.poll(link.current)
            assert link.current['state']=='armed'
        finally:await link.close();await live.close()
    asyncio.run(run())


def test_transient_observer_read_recovers_without_dropping_start_and_pending_times_out(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path)
        try:
            start=await link.start('pinebox','computer-one-instance')
            journal.add('recording.started');await link.poll(link.current)
            journal.unavailable=True;await link.poll(link.current)
            assert link.current['state']=='recording' and SID in link.current['pending']
            journal.unavailable=False;journal.add('recording.stopped');await link.poll(link.current)
            link.current['pending'][SID]['stopped_at']=time.time()-601
            await link.poll(link.current)
            failures=[e for e in link.events(start['id'],'pinebox',0)['items'] if e['event']=='recording.failed']
            assert failures[-1]['payload']['reason']=='processing_timeout'
            assert link.current['state']=='armed'
        finally:await link.close();await live.close()
    asyncio.run(run())


def test_worker_uses_fresh_recording_telemetry_but_refreshes_idle_or_stale(tmp_path):
    async def run():
        config=Config(tmp_path/'data',tmp_path/'audio',tmp_path/'legacy',tmp_path/'clients.json')
        worker=Worker(config,Store(config.data_dir/'fixture.sqlite'));calls=[]
        async def status():calls.append(True);return {'state':'IDLE','recording':False}
        worker.clip.status=status
        worker.button_link=SimpleNamespace(last_snapshot={'connected':True,'state':'RECORDING','session_id':SID},last_snapshot_at=time.time())
        try:
            assert (await worker.refresh_status())['recording'] is True and not calls
            worker.button_link.last_snapshot_at=time.time()-2
            assert (await worker.refresh_status())['state']=='IDLE' and len(calls)==1
            worker.button_link.last_snapshot_at=time.time();worker.button_link.last_snapshot['state']='IDLE'
            await worker.refresh_status();assert len(calls)==2
        finally:await worker.close()
    asyncio.run(run())


def test_disable_revokes_inflight_silence_stop_and_suppresses_late_event(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path);link.LEAST_SILENCE=0  # how it ends, not when
        entered=asyncio.Event();release=asyncio.Event();revoked=[]
        original=journal.__call__;audio={}
        async def transport(request):
            if request.method=='POST':
                if request.url.path.endswith('/revoke'):
                    revoked.append(json.loads(request.content)['lease_id'])
                    return httpx.Response(200,json={'ok':True})
                body=json.loads(request.content)
                assert body['not_after']<=link.current['expires_at']
                assert body['not_after']<=time.time()+3
                entered.set();await release.wait()
                return httpx.Response(200,json={'ok':True,'session_id':SID})
            data=(await original(request)).json()
            data.update(silence_stop_supported=True,audio_activity=audio or None,session_id=SID)
            return httpx.Response(200,json=data)
        await link.client.aclose();link.client=httpx.AsyncClient(base_url='http://fixture',transport=httpx.MockTransport(transport))
        link.EARLY_SILENCE=0
        try:
            start=await link.start('pinebox','computer-one-instance',.02)
            journal.state='RECORDING';journal.add('recording.started');await link.poll(link.current)
            audio.update(session_id=SID,connection_epoch=1,voice_seen=True,observed_at=time.time(),quiet_since=journal.events[-1]['observed_at']+.001)
            await asyncio.sleep(.025)
            polling=asyncio.create_task(link.poll(link.current));await asyncio.wait_for(entered.wait(),1)
            result=await link.stop(start['id'],'pinebox')
            assert result['closed'] and revoked==[start['id']]
            release.set();await polling
            assert not any(e['event']=='recording.silence' for e in link.current['events'])
        finally:release.set();await link.close();await live.close()
    asyncio.run(run())


def test_start_consumed_stop_unconsumed_reset_retains_stop_proof(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path)
        try:
            start=await link.start('pinebox','computer-one-instance')
            journal.add('recording.started');await link.poll(link.current)
            after=link.events(start['id'],'pinebox',0)['next_cursor']
            journal.add('recording.stopped');await link.poll(link.current)
            complete(store);await link.poll(link.current)
            journal.connected=False;await link.poll(link.current)
            page=link.events(start['id'],'pinebox',after)
            kinds=[e['event'] for e in page['items']]
            assert kinds.index('recording.stopped')<kinds.index('watch.reset')<kinds.index('transcript.final')
            assert 'recording.started' not in kinds and page['retained_segments']==[SID]
        finally:await link.close();await live.close()
    asyncio.run(run())


def test_speaking_again_while_the_pause_runs_out_keeps_the_recording_open():
    observer,device,now=energy_fixture()
    def hear(*blocks):
        for b in blocks:now[0]+=.2;observer.audio_vis(device,packed(b))
    def left(seconds=1.5):
        q=observer.audio_activity['quiet_since'];return seconds if q is None else seconds-(now[0]-q)
    silent=[0]*13
    hear([3]*13,*[silent]*7);assert 0<left()<.4
    hear([0]*3+[4]*4+[0]*6);assert left()>1.3            # a short word between two notifications
    hear(*[silent]*6);assert left()<.4
    hear([0]*7+[1]*6);assert left()==1.5                 # a soft start
    with pytest.raises(ValueError):validate(observer,device,observer.boot_id,1,SID,1.5)
    hear(*[[1]*13]*20);assert left()<0                   # but a murmur alone does not go on for ever
    validate(observer,device,observer.boot_id,1,SID,1.5)
    # A room whose own noise reads as soft sound still ends in time.
    observer,device,now=energy_fixture()
    hear([3]*13,*[[1]*13]*9);validate(observer,device,observer.boot_id,1,SID,1.5)


def test_a_thought_that_was_picked_up_again_gets_longer_pauses():
    from pinespeak.button_link import ButtonLink
    item={};now=time.time()
    ButtonLink.picked_up(item,now-1);ButtonLink.picked_up(item,None);assert item['picked_up']==1
    ButtonLink.picked_up(item,time.time()-.2);ButtonLink.picked_up(item,None);assert item['picked_up']==1  # an ordinary gap between words
    ButtonLink.picked_up(item,time.time()-1);ButtonLink.picked_up(item,time.time());assert item['picked_up']==2


def test_a_first_word_gets_longer_before_silence_ends_it(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path)
        original=journal.__call__;stops=[];audio={}
        async def transport(request):
            if request.method=='POST':
                if request.url.path.endswith('/revoke'):return httpx.Response(200,json={'ok':True})
                stops.append(json.loads(request.content));return httpx.Response(200,json={'ok':True,'session_id':SID})
            data=(await original(request)).json()
            data.update(silence_stop_supported=True,audio_activity=audio or None,session_id=SID)
            return httpx.Response(200,json=data)
        await link.client.aclose();link.client=httpx.AsyncClient(base_url='http://fixture',transport=httpx.MockTransport(transport))
        try:
            await link.start('pinebox','computer-one-instance',1.5)
            journal.state='RECORDING';journal.add('recording.started');await link.poll(link.current)
            item=link.current['pending'][SID];now=time.time()
            def heard(began,quiet):
                item['started_at']=time.time()-began
                audio.update(session_id=SID,connection_epoch=1,voice_seen=True,observed_at=time.time(),quiet_since=time.time()-quiet)
            heard(3,2);await link.poll(link.current);assert not stops      # one second of sound, two of quiet
            heard(10,2.3);await link.poll(link.current);assert not stops   # a breath, although the computer asked for 1.5 s
            heard(10,2.6);await link.poll(link.current);assert len(stops)==1 and stops[0]['silence_seconds']==2.5
        finally:await link.close();await live.close()
    asyncio.run(run())


def test_a_lost_stop_does_not_leave_a_recording_open(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path)
        try:
            await link.start('pinebox','computer-one-instance')
            journal.state='RECORDING';journal.add('recording.started');await link.poll(link.current)
            journal.add('recording.started',SID2);await link.poll(link.current)
            pending=link.current['pending'];assert pending[SID]['stopped'] and not pending[SID2]['stopped']
            journal.state='IDLE';await link.poll(link.current);assert not pending[SID2]['stopped']
            pending[SID2]['idle_since']-=3;await link.poll(link.current);assert pending[SID2]['stopped']
        finally:await link.close();await live.close()
    asyncio.run(run())


def test_a_noise_is_never_typed(tmp_path):
    async def run():
        link,live,journal,store=await fixture(tmp_path)
        try:
            start=await link.start('pinebox','computer-one-instance')
            journal.add('recording.started');journal.add('recording.stopped');await link.poll(link.current)
            complete(store,text='*clap*');await link.poll(link.current)
            assert [e['payload']['text'] for e in finals(link,start['id'])]==['']
        finally:await link.close();await live.close()
    asyncio.run(run())
