"""Library management fixtures never delete real data or contact a device."""
import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pinespeak.adapters import Clip
from pinespeak.api import BASE,create_app
from pinespeak.config import Config
from pinespeak.media import Media,digest_file
from pinespeak.store import SCHEMA,Store,StoreConflict
from pinespeak.worker import Worker

SID="00000000000007"
RID="fixture-recording"

@pytest.fixture
def app(tmp_path):
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({
        "read":{"token":"read","scopes":["read"]},
        "write":{"token":"write","scopes":["read","write"]},
        "device":{"token":"device","scopes":["read","device"]},
        "operator":{"token":"operator","scopes":["read","write","device"]}}))
    config=Config(tmp_path/"data",tmp_path/"audio",tmp_path/"legacy",clients,scheduler=False)
    app=create_app(config,start_worker=False,mount_mcp=False)
    audio=config.recordings_dir/"Clip_B1FB"/SID/(SID+".ogg")
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"fixture-only-audio")
    app.state.store.index({"id":RID,"device_id":"Clip_B1FB","session_id":SID,"path":str(audio),
        "digest":digest_file(audio),"size":audio.stat().st_size,"duration":1,
        "metadata":{"device_inventory_verified":True}},{"text":"Original words"})
    app.state.store.edit(RID,{"edited_text":"Selected edited words","projects":["project"],"tags":["tag"]},"test")
    app.state.store.session(SID,{"id":SID,"files":1,"size":100},state="complete")
    app.state.audio_fixture=audio
    return app

def auth(name="operator"):
    return {"Authorization":"Bearer "+name}

def test_trash_hides_regular_paths_preserves_files_and_restore(app):
    store=app.state.store
    with TestClient(app) as c:
        assert c.post(BASE+f"/entries/{RID}/trash",headers=auth("read")).status_code==403
        text=c.get(BASE+f"/entries/{RID}/export",headers=auth("read"))
        assert text.text=="Selected edited words" and text.headers["content-disposition"].endswith('.txt"')
        exported=c.get(BASE+f"/entries/{RID}/export?format=json",headers=auth("read")).json()
        assert exported["text"]=="Selected edited words" and "path" not in exported
        response=c.post(BASE+f"/entries/{RID}/trash",headers=auth("write"),json={})
        assert response.status_code==200 and response.json()["trashed"] and not response.json()["audio_available"]
        stamp=response.json()["trashed_at"]
        assert c.post(BASE+f"/entries/{RID}/trash",headers=auth("write")).json()["trashed_at"]==stamp
        for route in ("/entries","/recordings","/transcripts","/search?q=Selected","/projects/project/entries"):
            assert c.get(BASE+route,headers=auth("read")).json()["total"]==0
        assert c.get(BASE+"/projects",headers=auth("read")).json()["items"]==[]
        for route in ("/entries/latest",f"/entries/{RID}",f"/recordings/{RID}/audio",
                      f"/entries/{RID}/export",f"/entries/{RID}/revisions"):
            assert c.get(BASE+route,headers=auth("read")).status_code==404
        assert c.patch(BASE+f"/entries/{RID}",headers=auth("write"),json={"edited_text":"blocked"}).status_code==404
        assert c.post(BASE+"/jobs/transcribe",headers=auth("write"),json={"recording_id":RID}).status_code==404
        trash=c.get(BASE+"/entries?trash=only",headers=auth("read")).json()
        assert trash["total"]==1 and trash["items"][0]["text"]=="Selected edited words"
        assert "path" not in trash["items"][0]
        assert store.counts()["recordings"]==0
        assert app.state.audio_fixture.read_bytes()==b"fixture-only-audio"
        with pytest.raises(KeyError):app.state.worker.media.audio(RID)
        restored=c.post(BASE+f"/entries/{RID}/restore",headers=auth("write")).json()
        assert not restored["trashed"] and restored["text"]=="Selected edited words"
        assert c.get(BASE+f"/recordings/{RID}/audio",headers=auth("read")).content==b"fixture-only-audio"
        assert c.get(BASE+"/entries/latest",headers=auth("read")).json()["id"]==RID

def test_trash_cancels_pending_jobs_blocks_retry_and_survives_reimport(app):
    store=app.state.store
    transcription=store.enqueue("transcribe","fixture-transcribe",recording_id=RID,payload={"digest":"fixture"})
    sync=store.enqueue("sync","fixture-sync",session_id=SID)
    old=store.get(RID)
    store.trash(RID,"test")
    for job in (transcription,sync):
        assert store.job(job["id"])["state"]=="cancelled"
        with pytest.raises(StoreConflict):store.control_job(job["id"],"retry")
    with pytest.raises(StoreConflict):store.enqueue("sync","new",session_id=SID)
    with pytest.raises(StoreConflict):store.enqueue("transcribe","new",recording_id=RID)
    assert store.claim() is None
    changed={**old,"digest":"different","size":999,"metadata":{}}
    assert store.index(changed,{"text":"must not overwrite"}) is False
    restarted=Store(store.path)
    assert restarted.get(RID)["trashed"] and restarted.get(RID)["digest"]==old["digest"]
    assert restarted.get(RID)["text"]=="Selected edited words"
    assert restarted.list_entries()["total"]==0
    with pytest.raises(ValueError):store.finish_transcript(transcription,"late output","model","en")
    assert store.get(RID)["machine_text"]=="Original words"

def test_trash_and_claim_are_transactionally_exclusive(app):
    store=app.state.store
    job=store.enqueue("transcribe","race",recording_id=RID,payload={"digest":"fixture"})
    def trash():
        try:return store.trash(RID,"test")
        except StoreConflict:return "busy"
    with ThreadPoolExecutor(2) as pool:
        futures=[pool.submit(store.claim),pool.submit(trash)]
        claimed,trashed=[f.result() for f in futures]
    if claimed:
        assert trashed=="busy" and not store.get(RID)["trashed"]
        assert store.job(job["id"])["state"]=="preprocessing"
    else:
        assert trashed["trashed"] and store.job(job["id"])["state"]=="cancelled"

def test_trashed_session_is_not_rediscovered_into_sync(app):
    async def scenario():
        worker=app.state.worker;store=app.state.store
        store.trash(RID,"test")
        store.session(SID,state="discovered")
        async def status():return {"state":"IDLE","recording":False}
        async def sessions():return [{"id":SID,"files":1,"size":100}]
        worker.clip.status=status;worker.clip.sessions=sessions
        await worker.discover()
        assert store.jobs()["items"]==[] and store.get(RID)["trashed"]
        await worker.close()
        await app.state.live_link.close()
    asyncio.run(scenario())

def test_schema_two_migrates_without_changing_recordings(tmp_path):
    path=tmp_path/"old.sqlite"
    old_schema=SCHEMA.replace(", trashed_at REAL, device_deleted_at REAL","").replace(",\n session_reference_override TEXT","").replace("user_version=7","user_version=2").replace("user_version=6","user_version=2")
    with sqlite3.connect(path) as db:
        db.executescript(old_schema)
        db.execute("DROP TABLE capture_history")
        db.execute("INSERT INTO recordings(id,device_id,session_id,path,digest,size,synced_at,metadata,machine_text) VALUES('old','Clip_B1FB','123','/saved','hash',1,1,'{}','preserved')")
    store=Store(path)
    row=store.get("old")
    assert row["text"]=="preserved" and not row["trashed"] and not row["device_deleted"]
    with store.connection() as db:assert db.execute("PRAGMA user_version").fetchone()[0]==7

def fake_device(app,status=None,inventory=None,deleted=True):
    calls=[]
    async def get_status():return status or {"state":"IDLE","recording":False}
    async def sessions():return inventory if inventory is not None else [{"id":SID,"files":1,"size":100}]
    async def delete(sid):
        calls.append(sid)
        if not deleted:raise RuntimeError("fixture device refusal")
        return {"ok":True,"data":{"deleted":True}}
    app.state.worker.clip.status=get_status
    app.state.worker.clip.sessions=sessions
    app.state.worker.clip.delete_session=delete
    return calls

def deletion(c,body=None,name="operator"):
    return c.post(BASE+f"/devices/Clip_B1FB/sessions/{SID}/delete",
        headers=auth(name),json=body if body is not None else {"confirm":True,"session_id":SID})

def test_device_delete_requires_exact_explicit_confirmation_and_both_scopes(app):
    calls=fake_device(app)
    with TestClient(app) as c:
        for actor in ("read","write","device"):
            assert deletion(c,name=actor).status_code==403
        for body in ({},{"confirm":False,"session_id":SID},{"confirm":1,"session_id":SID},
                     {"confirm":True,"session_id":"00000000000008"},{"confirm":True,"session_id":"../all"},
                     {"confirm":True,"session_id":SID,"purge":True}):
            assert deletion(c,body).status_code==422
        assert calls==[]
        response=deletion(c)
        assert response.status_code==200 and response.json()["local_preserved"] and calls==[SID]
        row=app.state.store.get(RID)
        assert row["device_deleted"] and not row["trashed"] and row["text"]=="Selected edited words"
        assert app.state.audio_fixture.read_bytes()==b"fixture-only-audio"
        assert app.state.store.session(SID)["state"]=="device_deleted"
        with pytest.raises(StoreConflict):app.state.worker.queue_sync(SID,force=True)

@pytest.mark.parametrize("blocked",["recording","live","sync","unverified","changed_audio","changed_inventory","trashed"])
def test_device_delete_refuses_busy_or_unverified_sources(app,blocked):
    status={"state":"RECORDING","recording":True} if blocked=="recording" else None
    inventory=[{"id":SID,"files":2,"size":200}] if blocked=="changed_inventory" else None
    calls=fake_device(app,status,inventory)
    store=app.state.store
    if blocked=="sync":store.enqueue("sync","pending-sync",session_id=SID)
    if blocked=="unverified":store.verification(SID,"fixture mismatch")
    if blocked=="changed_audio":app.state.audio_fixture.write_bytes(b"changed")
    if blocked=="trashed":store.trash(RID,"test")
    with TestClient(app) as c:
        if blocked=="live":
            app.state.live_link.current={"closed":False}
        try:assert deletion(c).status_code==409
        finally:
            if blocked=="live":app.state.live_link.current=None
        assert calls==[] and not store.get(RID)["device_deleted"]

def test_device_failure_does_not_delete_or_trash_saved_copy(app):
    calls=fake_device(app,deleted=False)
    with TestClient(app) as c:
        assert deletion(c).status_code==503
        assert calls==[SID]
        assert app.state.store.session(SID)["state"]=="delete_unconfirmed"
        app.state.store.reconcile_device_deletions([{"id":SID,"files":1,"size":100}])
        assert app.state.store.session(SID)["state"]=="complete"
        assert not app.state.store.get(RID)["device_deleted"]
        assert app.state.audio_fixture.read_bytes()==b"fixture-only-audio"

def test_deleting_reservation_blocks_trash_and_sync(app):
    store=app.state.store
    previous=store.begin_device_delete(SID)
    try:
        with pytest.raises(StoreConflict):store.trash(RID,"test")
        with pytest.raises(StoreConflict):store.enqueue("sync","during-delete",session_id=SID)
    finally:store.finish_device_delete(SID,"test",previous,False)

def test_adapter_delete_validates_id_and_requires_firmware_receipt():
    async def scenario():
        clip=Clip("http://fixture")
        await clip.client.aclose()
        sent=[]
        def handler(req):
            sent.append((req.method,req.url.path))
            return httpx.Response(200,json={"ok":True,"data":{"deleted":True}})
        clip.client=httpx.AsyncClient(base_url="http://fixture",transport=httpx.MockTransport(handler))
        try:
            for sid in ("123","../all","AT+PURGE","00000000000007\n"):
                with pytest.raises(ValueError):await clip.delete_session(sid)
            assert sent==[]
            await clip.delete_session(SID)
            assert sent==[("DELETE","/api/sessions/"+SID)]
        finally:await clip.client.aclose()
    asyncio.run(scenario())


def test_already_absent_device_session_is_idempotent_without_delete_command(app):
    calls=fake_device(app,inventory=[])
    with TestClient(app) as c:
        result=deletion(c)
        assert result.status_code==200 and result.json()["already_deleted"]
        assert calls==[] and app.state.store.get(RID)["device_deleted"]
        assert app.state.audio_fixture.read_bytes()==b"fixture-only-audio"


@pytest.mark.parametrize("present",[True,False])
def test_interrupted_deletion_reconciles_without_replaying_delete(app,present):
    store=app.state.store
    store.begin_device_delete(SID)
    store.recover()
    assert store.session(SID)["state"]=="delete_unconfirmed"
    with pytest.raises(StoreConflict):store.enqueue("sync","during-recovery",session_id=SID)
    inventory=[{"id":SID,"files":1,"size":100}] if present else []
    store.reconcile_device_deletions(inventory)
    assert store.session(SID)["state"]==("complete" if present else "device_deleted")
    assert store.get(RID)["device_deleted"] is (not present)
    assert not store.get(RID)["trashed"]
    assert app.state.audio_fixture.read_bytes()==b"fixture-only-audio"
