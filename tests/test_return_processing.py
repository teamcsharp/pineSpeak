"""Headless arrival and interrupted-transfer behavior; no Bluetooth hardware used."""
import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest
from pinespeak.adapters import Clip, TransferIncomplete
from pinespeak.config import Config
from pinespeak.media import Media
from pinespeak.store import Store
from pinespeak.worker import Worker


@pytest.fixture
def setup(tmp_path):
    config=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",tmp_path/"clients.json",scheduler=True)
    config.presence_interval=.01
    store=Store(config.data_dir/"test.sqlite")
    return config,store


def put_recording(store,config,rid,sid):
    path=config.recordings_dir/"Clip_B1FB"/sid/(sid+".ogg")
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(b"fixture")
    store.index({"id":rid,"device_id":"Clip_B1FB","session_id":sid,"path":str(path),
                 "digest":"fixture","size":7,"duration":2,"metadata":{}})
    return store.get(rid)


def test_return_extracts_new_audio_while_previous_rant_transcribes(setup):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        row=put_recording(store,config,"previous","old")
        worker.queue_transcription(row)
        arrived=asyncio.Event()
        inference=asyncio.Event()
        extracted=asyncio.Event()
        seen_away=asyncio.Event()
        async def status():
            if not arrived.is_set():
                seen_away.set()
                raise RuntimeError("Out of range")
            return {"state":"IDLE","recording":False}
        async def sessions():return [{"id":"new","files":1,"size":4}]
        async def sync(sid):
            assert sid=="new" and inference.is_set()
        def imported(sid):
            return {"machine_text":"ready"}
        execute=worker.execute
        async def stalled_transcription(job):
            if job["kind"]=="transcribe":
                worker.transcription_job=job
                inference.set()
                try:await asyncio.Event().wait()
                finally:worker.transcription_job=None
            else:
                await execute(job)
                extracted.set()
        worker.clip.status=status
        worker.clip.sessions=sessions
        worker.clip.sync=sync
        worker.media.import_synced=imported
        worker.execute=stalled_transcription
        worker.task=asyncio.create_task(worker.run())
        try:
            await asyncio.wait_for(inference.wait(),2)
            await asyncio.wait_for(seen_away.wait(),2)
            arrived.set()
            worker.next_presence=0
            await asyncio.wait_for(extracted.wait(),5)
            state=worker.automation()
            assert state["enabled"] and state["background"]
            assert state["last_discovered"] and state["transcription_phase"]=="transcribing"
            assert store.session("new")["state"]=="complete"
            assert not worker.task.done()
        finally:await worker.close()
        assert worker.device_task.done() and worker.presence_task.done()
    asyncio.run(scenario())


def test_distinct_queue_claims_allow_other_audio_but_protect_same_session(setup):
    config,store=setup
    put_recording(store,config,"r1","s1")
    put_recording(store,config,"r2","s2")
    first=store.enqueue("transcribe","t1",recording_id="r1")
    second=store.enqueue("sync","s1",session_id="s1")
    other=store.enqueue("sync","s2",session_id="s2")
    assert store.claim(kind="transcribe")["id"]==first["id"]
    assert store.claim(kind="device")["id"]==other["id"]
    assert store.claim(kind="device") is None
    store.transition(first["id"],"completed")
    assert store.claim(kind="device")["id"]==second["id"]
    with pytest.raises(ValueError):store.claim(kind="arbitrary")


def test_resume_uses_verified_contiguous_local_chunks(setup):
    config,store=setup
    media=Media(config,store)
    sid="20261225000001"
    store.session(sid,{"id":sid,"files":3,"size":12,"synced_files":3})
    folder=config.recordings_dir/"Clip_B1FB"/sid
    folder.mkdir(parents=True)
    frame=bytes([2,0])+b"ab"
    assert media.resume_file(sid)=="0001.opus"
    (folder/"0001.opus").write_bytes(frame)
    (folder/"0003.opus").write_bytes(frame)
    assert media.resume_file(sid)=="0002.opus"
    (folder/"0002.opus").write_bytes(bytes([2,0])+b"a")
    assert media.resume_file(sid)=="0002.opus"
    (folder/"0002.opus").write_bytes(frame)
    assert media.resume_file(sid) is None
    store.session(sid,{"id":sid,"files":3,"size":15,"synced_files":3})
    assert media.resume_file(sid)=="0001.opus"
    with pytest.raises(ValueError):media.resume_file("../escape")


def test_adapter_sends_local_offset_and_recognizes_durable_progress(setup):
    async def scenario():
        config,store=setup
        media=Media(config,store)
        sid="20261225000001"
        store.session(sid,{"id":sid,"files":3,"size":12,"synced_files":3})
        folder=config.recordings_dir/"Clip_B1FB"/sid
        folder.mkdir(parents=True)
        frame=bytes([2,0])+b"ab"
        (folder/"0001.opus").write_bytes(frame)
        requests=[]
        def request(req):
            requests.append(json.loads(req.content))
            (folder/"0002.opus").write_bytes(frame)
            return httpx.Response(200,json={"ok":True,"complete":False})
        clip=Clip("http://clip",media.resume_file)
        await clip.client.aclose()
        clip.client=httpx.AsyncClient(base_url="http://clip",transport=httpx.MockTransport(request))
        try:
            with pytest.raises(TransferIncomplete) as exc:await clip.sync(sid)
            assert exc.value.progress
            assert requests==[{"delete_after":False,"start_file":"0002.opus"}]
            with pytest.raises(TransferIncomplete) as exc:await clip.sync(sid)
            assert not exc.value.progress
            assert requests[-1]["start_file"]=="0003.opus"
        finally:await clip.client.aclose()
    asyncio.run(scenario())


def test_progress_does_not_exhaust_budget_but_no_progress_is_bounded(setup):
    async def scenario():
        config,store=setup
        config.max_attempts=1
        worker=Worker(config,store)
        store.session("s1",{"id":"s1","files":3,"size":12})
        async def status():return {"state":"IDLE"}
        async def partial(sid):raise TransferIncomplete("Incomplete",progress=True)
        worker.clip.status=status
        worker.clip.sync=partial
        job=worker.queue_sync("s1")
        try:
            for _ in range(8):
                await worker.execute(store.claim(kind="device"))
                row=store.job(job["id"])
                assert row["state"]=="awaiting_retry" and row["attempts"]==0
                with store.connection() as db:db.execute("UPDATE jobs SET available_at=0 WHERE id=?",(job["id"],))
            async def stalled(sid):raise TransferIncomplete("Incomplete",progress=False)
            worker.clip.sync=stalled
            await worker.execute(store.claim(kind="device"))
            assert store.job(job["id"])["state"]=="failed"
        finally:await worker.close()
    asyncio.run(scenario())


def test_live_link_pauses_background_transfer_without_cancelling_queue(setup):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        class Lease:active=True
        worker.live_link=Lease()
        worker.note_status({"state":"STREAMING","recording":True})
        job=store.enqueue("sync","pending",session_id="123")
        async def forbidden():raise AssertionError("Live link owns the Clip")
        worker.clip.status=forbidden
        worker.task=asyncio.create_task(worker.run())
        try:
            await asyncio.sleep(1.1)
            assert store.job(job["id"])["state"]=="queued"
            assert worker.automation()["device_phase"]=="paused_live_link"
        finally:await worker.close()
    asyncio.run(scenario())


def test_terminal_transport_failure_retries_only_on_return_and_never_cancellation(setup):
    async def scenario():
        config,store=setup
        config.max_attempts=1
        worker=Worker(config,store)
        store.session("s1",{"id":"s1","files":1,"size":4})
        async def present():return {"state":"IDLE"}
        async def no_progress(sid):raise RuntimeError("Timed out during transfer")
        worker.clip.status=present
        worker.clip.sync=no_progress
        job=worker.queue_sync("s1")
        try:
            await worker.execute(store.claim(kind="device"))
            assert store.job(job["id"])["state"]=="failed"
            await worker.refresh_status()
            assert store.job(job["id"])["state"]=="failed"
            worker.note_unavailable("away")
            await worker.refresh_status()
            recovered=store.job(job["id"])
            assert recovered["state"]=="queued" and recovered["attempts"]==0
            store.control_job(job["id"],"cancel")
            worker.note_unavailable("away again")
            await worker.refresh_status()
            assert store.job(job["id"])["state"]=="cancelled"
        finally:await worker.close()
    asyncio.run(scenario())


def test_startup_reconciles_verified_audio_missing_job_once_and_preserves_cancel(setup):
    config,store=setup
    row=put_recording(store,config,"r1","s1")
    worker=Worker(config,store)
    try:
        worker.reconcile_local_transcriptions()
        assert store.jobs()["total"]==1
        job=store.jobs()["items"][0]
        assert job["kind"]=="transcribe" and job["recording_id"]==row["id"]
        store.control_job(job["id"],"cancel")
        worker.reconcile_local_transcriptions()
        assert store.jobs()["total"]==1
        assert store.job(job["id"])["state"]=="cancelled"
    finally:asyncio.run(worker.close())


def test_return_refreshes_inventory_before_resuming_stale_transfer(setup):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        store.session("s1",{"id":"s1","files":1,"size":4})
        job=worker.queue_sync("s1")
        worker.note_unavailable("away")
        inventory_allowed=asyncio.Event()
        inventory_failed=asyncio.Event()
        synced=asyncio.Event()
        async def status():return {"state":"IDLE"}
        async def sessions():
            if not inventory_allowed.is_set():
                inventory_failed.set()
                raise RuntimeError("Incomplete inventory")
            return [{"id":"s1","files":2,"size":8}]
        async def sync(sid):
            assert inventory_allowed.is_set()
            assert store.session(sid)["metadata"]["files"]==2
            synced.set()
        worker.clip.status=status
        worker.clip.sessions=sessions
        worker.clip.sync=sync
        worker.media.import_synced=lambda sid:{"machine_text":"Existing text"}
        worker.task=asyncio.create_task(worker.run())
        try:
            await asyncio.wait_for(inventory_failed.wait(),3)
            await asyncio.sleep(1.1)
            assert not synced.is_set()
            assert store.job(job["id"])["state"]=="queued"
            inventory_allowed.set()
            worker.next_poll=0
            await asyncio.wait_for(synced.wait(),3)
        finally:await worker.close()
    asyncio.run(scenario())
