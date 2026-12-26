"""Behavioral tests for a Clip that repeatedly leaves and returns."""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE,create_app
from pinespeak.config import Config
from pinespeak.store import Store
from pinespeak.worker import Worker,DeviceUnavailable

@pytest.fixture
def config(tmp_path):
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({"reader":{"token":"test","scopes":["read"]}}))
    return Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",clients,scheduler=False)

def test_offline_cycles_do_not_exhaust_attempts_and_restart_keeps_wait(config):
    async def scenario():
        config.max_attempts=1
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        async def away():
            raise RuntimeError("Device disconnected")
        async def present():
            return {"state":"IDLE"}
        job=worker.queue_sync("123")
        for _ in range(8):
            worker.clip.status=away
            await worker.execute(store.claim())
            waiting=store.job(job["id"])
            assert waiting["state"]=="waiting_for_device" and waiting["attempts"]==0
            assert store.claim() is None
            store.recover()
            assert store.job(job["id"])["state"]=="waiting_for_device"
            assert worker.queue_sync("123",force=True)["id"]==job["id"]
            worker.clip.status=present
            await worker.refresh_status()
            assert store.job(job["id"])["state"]=="queued"
        events=store.events(limit=500)["items"]
        assert sum(x["event"]=="device.connected" for x in events)==8
        assert sum(x["event"]=="job.resumed" for x in events)==8
        await worker.close()
    asyncio.run(scenario())

def test_disconnect_during_transfer_resumes_once_and_preserves_other_failures(config):
    async def scenario():
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        store.session("123",{"id":"123","files":1,"size":12})
        calls=0
        async def status():
            nonlocal calls
            calls+=1
            if calls==2:
                raise RuntimeError("Device disconnected during transfer")
            return {"state":"IDLE"}
        async def failed_sync(sid):
            raise RuntimeError("Clip transfer incomplete")
        worker.clip.status=status
        worker.clip.sync=failed_sync
        job=worker.queue_sync("123")
        await worker.execute(store.claim())
        assert store.job(job["id"])["state"]=="waiting_for_device"
        other=store.enqueue("sync","bad-source",session_id="456")
        store.transition(other["id"],"failed","Recording does not match device inventory")
        cancelled=store.enqueue("sync","cancelled",session_id="789")
        store.wait_for_device(cancelled["id"])
        store.control_job(cancelled["id"],"cancel")
        await worker.refresh_status()
        assert store.job(job["id"])["state"]=="queued"
        assert store.job(other["id"])["state"]=="failed"
        assert store.job(cancelled["id"])["state"]=="cancelled"
        transferred=[]
        async def sync(sid):
            transferred.append(sid)
            return {"complete":True}
        worker.clip.sync=sync
        worker.media.import_synced=lambda sid: {"machine_text":"Existing text"}
        await worker.execute(store.claim())
        assert transferred==["123"]
        assert store.job(job["id"])["state"]=="completed"
        assert store.session("123")["state"]=="complete"
        assert store.claim() is None
        await worker.close()
    asyncio.run(scenario())

def test_source_validation_failure_stays_failed_after_return(config):
    async def scenario():
        config.max_attempts=1
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        store.session("123",{"id":"123"})
        async def status():
            return {"state":"IDLE"}
        async def sync(sid):
            return {"complete":True}
        def invalid(sid):
            raise ValueError("Recording does not match device inventory")
        worker.clip.status=status
        worker.clip.sync=sync
        worker.media.import_synced=invalid
        job=worker.queue_sync("123")
        await worker.execute(store.claim())
        assert store.job(job["id"])["state"]=="failed"
        worker.note_unavailable("away")
        await worker.refresh_status()
        assert store.job(job["id"])["state"]=="failed"
        await worker.close()
    asyncio.run(scenario())

def test_presence_staleness_active_transfer_and_read_only_api(config):
    async def scenario():
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        assert worker.presence()["availability"]=="unknown"
        worker.note_status({"state":"IDLE"})
        assert worker.presence()["connected"]
        worker.last_seen=time.time()-config.presence_stale_after-1
        assert not worker.presence()["connected"] and worker.presence()["stale"]
        async with worker.operation:
            assert worker.presence()["connected"]
            worker.checking=True
            assert not worker.presence()["connected"]
            assert worker.presence()["availability"]=="checking"
        worker.checking=False
        worker.note_unavailable("out of range")
        assert worker.presence()["availability"]=="offline"
        await worker.close()
    asyncio.run(scenario())
    app=create_app(config,start_worker=False,mount_mcp=False)
    with TestClient(app) as c:
        response=c.get(BASE+"/devices",headers={"Authorization":"Bearer test"})
        device=response.json()["items"][0]
        assert response.status_code==200
        assert not device["connected"] and device["availability"]=="unknown"
        assert {"last_seen","last_checked","checking","busy","stale","retry_at","poll_interval"} <= device.keys()

def test_presence_polls_during_local_inference_but_never_during_device_operation(config):
    async def scenario():
        config.scheduler=True
        config.presence_interval=.01
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        inference_started=asyncio.Event()
        second_status=asyncio.Event()
        calls=0
        async def status():
            nonlocal calls
            calls+=1
            if calls>=2:
                second_status.set()
            return {"state":"IDLE"}
        worker.clip.status=status
        worker.next_poll=time.time()+1000
        store.enqueue("transcribe","local",recording_id="local")
        original=worker.execute
        async def execute(job):
            if job["kind"]=="transcribe":
                inference_started.set()
                await asyncio.Event().wait()
            else:
                await original(job)
        worker.execute=execute
        worker.task=asyncio.create_task(worker.run())
        await asyncio.wait_for(inference_started.wait(),2)
        await asyncio.wait_for(second_status.wait(),3)
        assert not worker.task.done()
        await worker.close()
        calls=0
        second_status.clear()
        worker.next_presence=0
        await worker.operation.acquire()
        poll=asyncio.create_task(worker.poll_presence())
        await asyncio.sleep(1.1)
        assert calls==0
        worker.operation.release()
        try:
            await asyncio.wait_for(second_status.wait(),3)
            assert calls>=2
        finally:
            poll.cancel()
            await asyncio.gather(poll,return_exceptions=True)
    asyncio.run(scenario())


def test_recording_busy_preserves_retry_budget_and_waiting_job_blocks_duplicate_retry(config):
    async def scenario():
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        async def recording():
            return {"state":"RECORDING","recording":True}
        worker.clip.status=recording
        job=worker.queue_sync("123")
        await worker.execute(store.claim())
        assert store.job(job["id"])["state"]=="awaiting_retry"
        assert store.job(job["id"])["attempts"]==0
        store.transition(job["id"],"failed","original failure")
        second=worker.queue_sync("123",force=True)
        store.wait_for_device(second["id"])
        with pytest.raises(ValueError,match="already has active work"):
            store.control_job(job["id"],"retry")
        assert store.job(second["id"])["state"]=="waiting_for_device"
        await worker.close()
    asyncio.run(scenario())


def test_reconnection_automatically_discovers_syncs_and_transcribes(config):
    async def scenario():
        from pinespeak.media import digest_file
        config.scheduler=True
        config.presence_interval=.01
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        present=asyncio.Event()
        absent_observed=asyncio.Event()
        published=asyncio.Event()
        transfers=[]
        async def status():
            if not present.is_set():
                absent_observed.set()
                raise RuntimeError("Clip not in range")
            return {"state":"IDLE"}
        async def sessions():
            return [{"id":"new-session","files":1,"size":6}]
        async def sync(sid):
            transfers.append(sid)
            return {"complete":True}
        audio=config.recordings_dir/"Clip_B1FB"/"new-session"/"new-session.ogg"
        audio.parent.mkdir(parents=True)
        audio.write_bytes(b"fixture audio")
        def index(sid):
            store.index({"id":"new-recording","device_id":"Clip_B1FB","session_id":sid,
                "path":str(audio),"digest":digest_file(audio),"size":audio.stat().st_size,
                "duration":1,"metadata":{}})
            return store.get("new-recording")
        async def transcribe(path,on_transcribing):
            assert path==audio
            on_transcribing()
            return {"text":"Words recorded while away"}
        worker.clip.status=status
        worker.clip.sessions=sessions
        worker.clip.sync=sync
        worker.media.import_synced=index
        worker.whisper.transcribe=transcribe
        original_finish=store.finish_transcript
        def finish(*args):
            original_finish(*args)
            published.set()
        store.finish_transcript=finish
        worker.task=asyncio.create_task(worker.run())
        try:
            await asyncio.wait_for(absent_observed.wait(),2)
            assert store.counts()["recordings"]==0
            present.set()
            worker.next_presence=0
            await asyncio.wait_for(published.wait(),6)
            assert transfers==["new-session"]
            assert store.get("new-recording")["text"]=="Words recorded while away"
            assert store.session("new-session")["state"]=="complete"
            assert store.counts()["jobs"]=={"completed":2}
            assert any(event["event"]=="transcription.completed" for event in store.events()["items"])
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_slow_presence_check_does_not_delay_local_jobs(config):
    async def scenario():
        config.scheduler=True
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        worker.note_status({"state":"IDLE"})
        entered=asyncio.Event()
        inferred=asyncio.Event()
        async def slow_status():
            entered.set()
            await asyncio.Event().wait()
        worker.clip.status=slow_status
        async def execute(job):
            assert job["kind"]=="transcribe"
            inferred.set()
            store.transition(job["id"],"completed")
        worker.execute=execute
        worker.next_poll=time.time()+1000
        worker.task=asyncio.create_task(worker.run())
        try:
            await asyncio.wait_for(entered.wait(),2)
            worker.next_poll=0
            # The inference arrives while the existing owner is still scanning.
            store.enqueue("transcribe","during-scan",recording_id="local")
            await asyncio.wait_for(inferred.wait(),2)
            assert worker.checking
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_physical_record_stop_requests_immediate_discovery_without_rtc_confusion(config):
    async def scenario():
        store=Store(config.data_dir/"test.sqlite")
        worker=Worker(config,store)
        try:
            for state in ("RECORDING","PAUSED"):
                worker.note_status({"state":state,"recording":True})
                worker.next_poll=time.time()+60
                worker.note_status({"state":"IDLE","recording":False})
                assert worker.next_poll==0
            worker.note_status({"state":"STREAMING","recording":True})
            worker.next_poll=time.time()+60
            before=worker.next_poll
            worker.note_status({"state":"IDLE","recording":False})
            assert worker.next_poll==before
        finally:await worker.close()
    asyncio.run(scenario())
