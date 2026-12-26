"""Provider outages never discard or strand verified local Clip recordings."""
import asyncio
import hashlib
import time

import httpx
import pytest

from pinespeak.config import Config
from pinespeak.store import Store
from pinespeak.worker import Worker


@pytest.fixture
def setup(tmp_path):
    config=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",tmp_path/"clients.json",max_attempts=1)
    store=Store(config.data_dir/"test.sqlite")
    return config,store


def recording(config,store,rid="one"):
    path=config.recordings_dir/"Clip_B1FB"/rid/(rid+".ogg")
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(("synthetic local audio "+rid).encode())
    store.index({"id":rid,"device_id":"Clip_B1FB","session_id":rid,"path":str(path),
                 "digest":hashlib.sha256(path.read_bytes()).hexdigest(),"size":path.stat().st_size,
                 "duration":1,"metadata":{}})
    return store.get(rid)


def http_error(status):
    request=httpx.Request("POST","http://provider.invalid/inference")
    response=httpx.Response(status,request=request)
    return httpx.HTTPStatusError("synthetic provider response",request=request,response=response)


def due(store,jid):
    with store.connection() as db:
        db.execute("UPDATE jobs SET available_at=0 WHERE id=?",(jid,))


async def execute_failure(worker,store,error):
    async def failed(path,on_transcribing):
        on_transcribing()
        raise error
    worker.whisper.transcribe=failed
    job=store.claim(kind="transcribe")
    assert job is not None
    await worker.execute(job)
    return store.job(job["id"])


@pytest.mark.parametrize("error",[
    httpx.ConnectError("synthetic connection"),httpx.ReadError("synthetic read"),
    httpx.ReadTimeout("synthetic timeout"),httpx.PoolTimeout("synthetic pool"),
    httpx.RemoteProtocolError("synthetic remote protocol"),
    http_error(408),http_error(429),http_error(500),http_error(503),
])
def test_transient_provider_failure_remains_durably_retryable_after_budget(setup,error):
    async def scenario():
        config,store=setup
        row=recording(config,store)
        worker=Worker(config,store)
        try:
            job=worker.queue_transcription(row)
            before=time.time()
            failed=await execute_failure(worker,store,error)
            assert failed["state"]=="awaiting_retry" and failed["attempts"]==config.max_attempts
            assert before<failed["available_at"]<=time.time()+300
            assert store.claim(kind="transcribe") is None
            store.recover()
            worker.reconcile_local_transcriptions()
            assert store.job(job["id"])["state"]=="awaiting_retry"
            assert store.jobs()["total"]==1 and store.get(row["id"])["machine_text"] is None
            assert worker.media.audio(row["id"]).exists()
        finally:
            await worker.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("error",[
    http_error(400),http_error(401),http_error(403),http_error(404),http_error(422),
    ValueError("source digest changed"),RuntimeError("invalid audio preprocessing"),
    httpx.LocalProtocolError("bad local request"),httpx.UnsupportedProtocol("bad URL"),
])
def test_permanent_provider_or_source_error_still_has_finite_budget(setup,error):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        try:
            row=recording(config,store)
            job=worker.queue_transcription(row)
            failed=await execute_failure(worker,store,error)
            assert failed["state"]=="failed"
            worker.reconcile_local_transcriptions()
            assert store.job(job["id"])["state"]=="failed"
            assert worker.media.audio(row["id"]).exists()
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_outage_recovers_after_restart_without_starvation_or_losing_edits(setup):
    async def scenario():
        config,store=setup
        first=recording(config,store)
        worker=Worker(config,store)
        job=worker.queue_transcription(first)
        try:
            for _ in range(7):
                due(store,job["id"])
                failed=await execute_failure(worker,store,http_error(503))
                assert failed["state"]=="awaiting_retry"
                assert 0<failed["available_at"]-failed["updated_at"]<=300.001
            assert failed["available_at"]-failed["updated_at"]==pytest.approx(300,abs=.001)
            # A delayed failing job does not block later healthy work.
            second=recording(config,store,"two")
            healthy=worker.queue_transcription(second)
            async def succeeds(path,on_transcribing):
                on_transcribing()
                return {"text":"Complete synthetic transcription."}
            worker.whisper.transcribe=succeeds
            claimed=store.claim(kind="transcribe")
            assert claimed["id"]==healthy["id"]
            await worker.execute(claimed)
            assert store.job(healthy["id"])["state"]=="completed"
            store.edit(first["id"],{"edited_text":"User-authored draft."},"test")
        finally:
            await worker.close()
        # Retry eligibility and delay survive worker/process recreation.
        store=Store(store.path)
        store.recover()
        restarted=Worker(config,store)
        try:
            restarted.reconcile_local_transcriptions()
            assert store.claim(kind="transcribe") is None
            due(store,job["id"])
            restarted.whisper.transcribe=succeeds
            claimed=store.claim(kind="transcribe")
            assert claimed["id"]==job["id"]
            await restarted.execute(claimed)
            result=store.get(first["id"])
            assert store.job(job["id"])["state"]=="completed"
            assert result["machine_text"]=="Complete synthetic transcription."
            assert result["edited_text"]=="User-authored draft."
            assert restarted.media.audio(first["id"]).exists()
        finally:
            await restarted.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("action",["cancel","trash"])
def test_automatic_provider_retry_respects_explicit_user_stop(setup,action):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        try:
            row=recording(config,store)
            job=worker.queue_transcription(row)
            await execute_failure(worker,store,http_error(429))
            if action=="cancel":
                store.control_job(job["id"],"cancel")
            else:
                store.trash(row["id"],"test")
            due(store,job["id"])
            worker.reconcile_local_transcriptions()
            store.recover()
            assert store.job(job["id"])["state"]=="cancelled"
            assert store.claim(kind="transcribe") is None
            assert store.jobs()["total"]==1
            assert (config.recordings_dir/"Clip_B1FB"/"one"/"one.ogg").exists()
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_source_change_after_provider_outage_never_publishes_wrong_audio_result(setup):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        try:
            row=recording(config,store)
            job=worker.queue_transcription(row)
            await execute_failure(worker,store,http_error(503))
            path=worker.media.audio(row["id"])
            path.write_bytes(b"different audio revision")
            due(store,job["id"])
            called=[]
            async def should_not_run(path,on_transcribing):
                called.append(True)
                return {"text":"Wrong revision."}
            worker.whisper.transcribe=should_not_run
            await worker.execute(store.claim(kind="transcribe"))
            assert not called
            assert store.job(job["id"])["state"]=="failed"
            assert store.get(row["id"])["machine_text"] is None
        finally:
            await worker.close()
    asyncio.run(scenario())


def test_large_attempt_count_has_bounded_delay_and_keeps_existing_text(setup):
    async def scenario():
        config,store=setup
        worker=Worker(config,store)
        try:
            row=recording(config,store)
            with store.connection() as db:
                db.execute("UPDATE recordings SET machine_text=? WHERE id=?",("Existing useful text.",row["id"]))
            job=worker.queue_transcription(store.get(row["id"]),force=True)
            with store.connection() as db:
                db.execute("UPDATE jobs SET attempts=1000000 WHERE id=?",(job["id"],))
            failed=await execute_failure(worker,store,httpx.ConnectTimeout("synthetic long outage"))
            assert failed["state"]=="awaiting_retry"
            assert failed["available_at"]-failed["updated_at"]==pytest.approx(300,abs=.001)
            assert store.get(row["id"])["machine_text"]=="Existing useful text."
            assert store.claim(kind="transcribe") is None
        finally:
            await worker.close()
    asyncio.run(scenario())
