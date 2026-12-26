"""Latest Clip extraction uses temporary repositories and synthetic providers only."""
import asyncio
import json
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE, create_app
from pinespeak.config import Config
from pinespeak.extraction import LatestExtraction, ExtractionError, ExtractionFailure
from pinespeak.media import Media, digest_file
from pinespeak.store import Store
from pinespeak.worker import Worker, DeviceUnavailable


class Fixture:
    def __init__(self, root):
        self.config = Config(root/'data', root/'audio', root/'legacy', root/'clients.json')
        self.config.clients_file.write_text(json.dumps({
            'alice': {'token':'alice-token', 'scopes':['read','write','device']},
            'bob': {'token':'bob-token', 'scopes':['read','write','device']},
            'reader': {'token':'reader-token', 'scopes':['read']},
            'writer': {'token':'writer-token', 'scopes':['read','write']}}))
        self.store = Store(self.config.data_dir/'fixture.sqlite')
        self.media = Media(self.config, self.store)
        self.operation = asyncio.Lock()
        self.live_link = SimpleNamespace(active=False)
        self.button_link = None
        self.status = {'state':'IDLE','recording':False}
        self.connected = True
        self.next_presence = 99
        self.inventory = [{'id':'00000000000496','files':1,'size':4}]
        self.last_inventory = []
        self.inspections = 0
        self.sync_calls = []
        self.transcribe_calls = []
        self.tasks = []
        self.auto_sync = self.auto_transcribe = True
        self.fail_sync = self.fail_transcribe = False
        self.text = 'Exact spoken words.\nSecond line.  '
        self.on_sync = None
        self.seed_text = None
        self.service = LatestExtraction(self)
        self.service.POLL_SECONDS = .001

    def presence(self): return {'connected':self.connected}

    async def refresh_status(self):
        assert self.operation.locked()
        if not self.connected: raise DeviceUnavailable('away')
        return self.status

    async def discover(self):
        assert self.operation.locked()
        self.inspections += 1
        await self.refresh_status()
        if self.status['state'] != 'IDLE': return False
        self.last_inventory = [dict(item) for item in self.inventory]
        for item in self.inventory: self.store.session(item['id'], item)
        return True

    def put(self, sid, text=None):
        path=self.config.recordings_dir/'Clip_B1FB'/sid/(sid+'.ogg')
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(b'audio-'+sid.encode())
        rid='r'+sid
        self.store.index(dict(id=rid,device_id='Clip_B1FB',session_id=sid,path=str(path),
                              digest=digest_file(path),size=path.stat().st_size,duration=1,metadata={}))
        self.store.verification(sid)
        if text is not None:
            job=self.store.enqueue('transcribe',uuid.uuid4().hex,recording_id=rid,payload={'digest':digest_file(path)})
            self.store.finish_transcript(job,text,'fixture','en')
        return self.store.get(rid)

    def queue_sync(self, sid, force=False):
        assert force
        self.sync_calls.append(sid)
        job=self.store.enqueue('sync',uuid.uuid4().hex,session_id=sid)
        async def complete():
            await asyncio.sleep(.002)
            if self.fail_sync:
                self.store.transition(job['id'],'failed',error='private provider trace')
                return
            row=self.store.get('r'+sid)
            if row is None: self.put(sid,self.seed_text)
            else: self.store.verification(sid)
            self.store.session(sid,state='complete')
            if self.on_sync: self.on_sync()
            self.store.transition(job['id'],'completed')
        if self.auto_sync: self.tasks.append(asyncio.create_task(complete()))
        return job

    def queue_transcription(self, row, force=False, priority=0):
        assert force and priority == 10
        self.transcribe_calls.append(row['id'])
        job=self.store.enqueue('transcribe',uuid.uuid4().hex,recording_id=row['id'],payload={'digest':row['digest']})
        async def complete():
            await asyncio.sleep(.002)
            if self.fail_transcribe: self.store.transition(job['id'],'failed',error='private provider trace')
            else: self.store.finish_transcript(job,self.text,'fixture','en')
        if self.auto_transcribe: self.tasks.append(asyncio.create_task(complete()))
        return job

    async def close(self):
        await self.service.close()
        for task in self.tasks:
            if not task.done(): task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)


async def settled(fixture, request):
    async with asyncio.timeout(2):
        while True:
            result=fixture.service.get(request['id'],'alice')
            if result['closed']: return result
            await asyncio.sleep(.001)


async def until(fixture, request, state):
    async with asyncio.timeout(2):
        while fixture.service.get(request['id'],'alice')['state'] != state:
            await asyncio.sleep(.001)


def test_fresh_inventory_sync_transcribe_exact_machine_words(tmp_path):
    async def run():
        f=Fixture(tmp_path)
        try:
            old=f.put('00000000001962','Older words')
            f.last_inventory=[{'id':old['session_id'],'files':1,'size':4}]
            request=f.service.start('alice')
            assert request['state']=='queued' and 'text' not in request
            result=await settled(f,request)
            assert result['state']=='ready' and result['text']==f.text
            assert result['session_id']=='00000000000496' and f.sync_calls==['00000000000496']
            assert result['history_id']=='recording:r00000000000496'
            assert f.transcribe_calls==['r00000000000496'] and f.inspections==1
            assert not {'owner','task','digest','path'} & result.keys()
        finally: await f.close()
    asyncio.run(run())


def test_clock_ordering_and_reset_ambiguity(tmp_path):
    f=Fixture(tmp_path)
    dated=[{'id':'20260102030405','files':1,'size':4},{'id':'20260202030405','files':1,'size':4}]
    assert f.service.choose(dated,({},{}))[0]['id']==dated[1]['id']
    reset=[{'id':'00000000001962','files':1,'size':4},{'id':'00000000000496','files':1,'size':4}]
    with pytest.raises(ExtractionFailure) as error: f.service.choose(reset,({},{}))
    assert error.value.reason=='ambiguous_latest'
    with pytest.raises(ExtractionFailure): f.service.choose(dated+reset,({},{}))
    assert f.service.timestamp('20260230000000',time.time()) is None
    assert f.service.timestamp('20991231000000',time.time()) is None


def test_observed_new_low_id_requires_other_recordings_proven_older(tmp_path):
    f=Fixture(tmp_path)
    old={'id':'00000000001962','files':1,'size':4}
    new={'id':'00000000000496','files':1,'size':4}
    started=time.time()
    prior=({old['id']:dict(old)},{old['id']:{'synced_at':started-1}})
    journal={'connected':True,'state':'IDLE','gap':False,'errors':0,'connection_epoch':3,
        'events':[{'type':'recording.started','session_id':new['id'],'observed_at':started,'connection_epoch':3},
                  {'type':'recording.stopped','session_id':new['id'],'observed_at':started+1,'connection_epoch':3}]}
    chosen,basis=f.service.choose([old,new],prior,journal)
    assert chosen==new and basis=='observed_recording'
    for broken in [dict(journal,connection_epoch=4),dict(journal,gap=True),dict(journal,errors=1),dict(journal,connected=False)]:
        with pytest.raises(ExtractionFailure): f.service.choose([old,new],prior,broken)
    with pytest.raises(ExtractionFailure): f.service.choose([dict(old,size=8),new],prior,journal)
    with pytest.raises(ExtractionFailure): f.service.choose([old,new],({},{}),journal)


def test_timestamped_offline_recordings_accept_proven_old_reset_ids(tmp_path):
    f=Fixture(tmp_path)
    old={'id':'00000000001962','files':1,'size':4}
    new={'id':'20261224000000','files':1,'size':4}
    before=f.service.timestamp(new['id'],time.time())-1
    assert f.service.choose([old,new],({old['id']:old},{old['id']:{'synced_at':before}}))[0]==new


def test_away_and_recording_wait_without_remote_capture(tmp_path):
    async def run():
        f=Fixture(tmp_path);f.connected=False
        try:
            request=f.service.start('alice')
            await until(f,request,'waiting_for_device')
            assert not f.sync_calls and f.inspections==0 and f.next_presence==0
            f.connected=True;f.status={'state':'RECORDING','recording':True}
            await until(f,request,'waiting_for_idle')
            assert not f.sync_calls
            f.inventory=[{'id':'00000000000497','files':1,'size':4}]
            f.status={'state':'IDLE','recording':False}
            result=await settled(f,request)
            assert result['state']=='ready' and result['session_id']=='00000000000497'
        finally: await f.close()
    asyncio.run(run())


def test_rtc_and_worker_busy_wait(tmp_path):
    async def run():
        f=Fixture(tmp_path);f.live_link.active=True
        try:
            request=f.service.start('alice')
            await until(f,request,'synchronizing')
            assert f.inspections==0 and not f.sync_calls
            async with f.operation:
                f.live_link.active=False
                await asyncio.sleep(.01)
                assert f.inspections==0
            assert (await settled(f,request))['state']=='ready'
        finally: await f.close()
    asyncio.run(run())


@pytest.mark.parametrize('failure,reason',[('fail_sync','synchronizing_failed'),('fail_transcribe','transcribing_failed')])
def test_failed_newest_does_not_return_older_text(tmp_path,failure,reason):
    async def run():
        f=Fixture(tmp_path);setattr(f,failure,True)
        f.put('00000000001962','Older already ready')
        try:
            result=await settled(f,f.service.start('alice'))
            assert result['reason']==reason and result['state']=='error' and 'text' not in result
            assert 'private' not in json.dumps(result)
        finally: await f.close()
    asyncio.run(run())


def test_existing_machine_text_not_old_user_edit(tmp_path):
    async def run():
        f=Fixture(tmp_path)
        row=f.put(f.inventory[0]['id'],'New machine words  ')
        f.store.edit(row['id'],{'edited_text':'Stale edit from prior audio'},'alice')
        try:
            result=await settled(f,f.service.start('alice'))
            assert result['text']=='New machine words  ' and not f.transcribe_calls
            assert f.sync_calls==[row['session_id']]
        finally: await f.close()
    asyncio.run(run())


@pytest.mark.parametrize('case,reason',[('trashed','latest_trashed'),('empty','no_audio'),('ambiguous','ambiguous_latest'),('no-recordings','no_recordings')])
def test_unusable_newest_never_falls_back(tmp_path,case,reason):
    async def run():
        f=Fixture(tmp_path)
        if case=='trashed':
            row=f.put(f.inventory[0]['id'],'Newest words')
            with f.store.connection() as db: db.execute('UPDATE recordings SET trashed_at=? WHERE id=?',(time.time(),row['id']))
        if case=='empty': f.inventory[0]['files']=0
        if case=='ambiguous': f.inventory.append({'id':'00000000001962','files':1,'size':4})
        if case=='no-recordings': f.inventory=[]
        try:
            result=await settled(f,f.service.start('alice'))
            assert result['reason']==reason and 'text' not in result and not f.sync_calls
        finally: await f.close()
    asyncio.run(run())


def test_changed_audio_and_inventory_rejected(tmp_path):
    async def run(case):
        f=Fixture(tmp_path/case);f.seed_text='Ready words'
        def change():
            if case=='inventory': f.store.session(f.inventory[0]['id'],dict(f.inventory[0],size=99))
            else: Path(f.store.get('r'+f.inventory[0]['id'])['path']).write_bytes(b'X'*24)
        f.on_sync=change
        try:
            result=await settled(f,f.service.start('alice'))
            assert result['state']=='error' and 'text' not in result
            assert result['reason'] in ('recording_changed','audio_changed','extraction_failed')
        finally: await f.close()
    for case in ('inventory','bytes'):
        (tmp_path/case).mkdir()
        asyncio.run(run(case))


def test_timeout_shutdown_ownership_and_bounds(tmp_path):
    async def run():
        f=Fixture(tmp_path);f.connected=False;f.service.REQUEST_SECONDS=.02
        try:
            request=f.service.start('alice')
            with pytest.raises(PermissionError): f.service.get(request['id'],'bob')
            with pytest.raises(KeyError,match='restarted'): f.service.get('missing','alice')
            assert (await settled(f,request))['reason']=='timed_out'
            f.service.MAX_ACTIVE=1
            pending=f.service.start('alice')
            with pytest.raises(ExtractionError): f.service.start('bob')
            await f.service.close()
            assert f.service.get(pending['id'],'alice')['reason']=='service_stopped'
            assert not f.sync_calls
            with pytest.raises(ExtractionError): f.service.start('alice')
        finally: await f.close()
    asyncio.run(run())


def test_real_worker_discover_publishes_only_successful_fresh_inventory(tmp_path):
    async def run():
        f=Fixture(tmp_path);w=Worker(f.config,f.store)
        async def status():return {'state':'IDLE','recording':False}
        async def sessions():return f.inventory
        w.clip.status=status;w.clip.sessions=sessions
        try:
            async with w.operation: assert await w.discover()
            assert w.last_inventory==f.inventory and w.last_inventory is not f.inventory
            async def busy():return {'state':'RECORDING','recording':True}
            w.clip.status=busy
            async with w.operation: assert not await w.discover()
        finally: await w.close();await f.close()
    asyncio.run(run())


def test_rest_scopes_owner_and_restart_error(tmp_path):
    f=Fixture(tmp_path)
    app=create_app(f.config,start_worker=False,mount_mcp=False)
    app.state.extraction.worker=f
    def auth(actor):return {'Authorization':'Bearer '+actor+'-token'}
    with TestClient(app) as client:
        assert client.post(BASE+'/extract/latest').status_code==401
        for actor in ('reader','writer'):
            assert client.post(BASE+'/extract/latest',headers=auth(actor)).status_code==403
        f.connected=False
        response=client.post(BASE+'/extract/latest',headers=auth('alice'))
        assert response.status_code==202
        request=response.json();assert request['state']=='queued'
        assert client.get(BASE+'/extract/'+request['id'],headers=auth('bob')).status_code==403
        own=client.get(BASE+'/extract/'+request['id'],headers=auth('alice'))
        assert own.status_code==200 and 'text' not in own.json()
        missing=client.get(BASE+'/extract/unknown',headers=auth('alice'))
        assert missing.status_code==404 and 'restarted' in missing.json()['detail']
        descriptor=client.get('/.well-known/pinespeak.json').json()
        assert 'latest-recording-extraction' in descriptor['capabilities']
        assert descriptor['extraction']['starts_recording'] is False
        assert client.get(BASE+'/configuration',headers=auth('alice')).json()['extraction']==descriptor['extraction']
    assert all(item['task'].done() for item in app.state.extraction.requests.values())


def test_calendar_rollback_before_or_after_automatic_import_is_ambiguous(tmp_path):
    f=Fixture(tmp_path)
    higher={'id':'20261224000000','files':1,'size':4}
    lower={'id':'20251224000000','files':1,'size':4}
    prior=({higher['id']:higher},{higher['id']:{'synced_at':100}})
    with pytest.raises(ExtractionFailure): f.service.choose([higher,lower],prior)
    prior[0][lower['id']]=lower
    prior[1][lower['id']]={'synced_at':200,'first_seen_at':150}
    with pytest.raises(ExtractionFailure): f.service.choose([higher,lower],prior)
    # A normal multi-recording inventory queues both before importing either;
    # differing transfer completion times do not invent a clock rollback.
    prior[1][lower['id']]['first_seen_at']=90
    assert f.service.choose([higher,lower],prior)[0]==higher


def test_final_hash_is_serialized_with_transfer_lock(tmp_path,monkeypatch):
    async def run():
        f=Fixture(tmp_path);f.seed_text='Ready words'
        import pinespeak.extraction as module
        calls=[]
        def checked_hash(path):
            calls.append(f.operation.locked())
            return digest_file(path)
        monkeypatch.setattr(module,'digest_file',checked_hash)
        try:
            assert (await settled(f,f.service.start('alice')))['state']=='ready'
            assert calls==[True]
        finally: await f.close()
    asyncio.run(run())


def test_existing_automatic_transcription_is_reused(tmp_path):
    async def run():
        f=Fixture(tmp_path);w=Worker(f.config,f.store)
        row=f.put(f.inventory[0]['id'])
        try:
            automatic=w.queue_transcription(row)
            explicit=w.queue_transcription(row,force=True,priority=10)
            assert automatic['id']==explicit['id']
            w.store.transition(automatic['id'],'failed')
            retried=w.queue_transcription(row,force=True,priority=10)
            assert retried['id']!=automatic['id']
        finally: await w.close();await f.close()
    asyncio.run(run())
