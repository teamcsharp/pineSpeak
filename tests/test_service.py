import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pinespeak.adapters import Clip
from pinespeak.api import BASE,create_app
from pinespeak.config import Config
from pinespeak.media import Media,contained
from pinespeak.store import Store
from pinespeak.worker import Worker

@pytest.fixture
def config(tmp_path):
    roots=[tmp_path/"data",tmp_path/"audio",tmp_path/"legacy"]
    for root in roots:
        root.mkdir()
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({
        "reader":{"token":"read-test-token","scopes":["read"]},
        "writer":{"token":"write-test-token","scopes":["read","write"]},
        "operator":{"token":"device-test-token","scopes":["read","write","device"]}}))
    return Config(*roots,clients,scheduler=False)

def seed(store,path="/unused.ogg",digest="digest"):
    row={"id":"recording1","device_id":"Clip_B1FB","session_id":"123","path":path,
         "digest":digest,"size":10,"duration":1,"metadata":{}}
    store.index(row,{"text":"Original thought"})
    return store.get("recording1")

def auth(token="read-test-token"):
    return {"Authorization":"Bearer "+token}

def test_duplicate_claim_restart_and_events(config):
    store=Store(config.data_dir/"test.sqlite")
    seed(store)
    def enqueue(_):
        return store.enqueue("transcribe","same",recording_id="recording1",payload={"digest":"digest"})["id"]
    with ThreadPoolExecutor(8) as pool:
        ids=list(pool.map(enqueue,range(16)))
    assert len(set(ids))==1
    with ThreadPoolExecutor(8) as pool:
        claims=list(pool.map(lambda _:store.claim(),range(8)))
    assert sum(x is not None for x in claims)==1
    store.recover()
    assert store.job(ids[0])["state"]=="queued"
    assert any(e["event"]=="job.recovered" for e in store.events()["items"])
    store.control_job(ids[0],"cancel")
    assert store.claim() is None
    store.control_job(ids[0],"retry")
    assert store.claim()["id"]==ids[0]
    with pytest.raises(ValueError):
        store.control_job(ids[0],"cancel")

def test_publication_preserves_edits_and_rejects_stale_audio(config):
    store=Store(config.data_dir/"test.sqlite")
    seed(store)
    store.edit("recording1",{"edited_text":"My corrected wording"},"editor")
    job=store.enqueue("transcribe","one",recording_id="recording1",payload={"digest":"digest"})
    store.finish_transcript(job,"New machine output","whisper","en")
    assert store.get("recording1")["text"]=="My corrected wording"
    assert store.get("recording1")["machine_text"]=="New machine output"
    event=store.events()["items"][-1]
    assert event["event"]=="transcription.completed"
    assert store.job(job["id"])["state"]=="completed"
    seed(store,digest="changed")
    with pytest.raises(ValueError):
        store.finish_transcript(job,"Stale result","whisper","en")
    assert store.get("recording1")["machine_text"] is None

def test_permissions_entry_edits_pagination_and_jobs(config):
    app=create_app(config,start_worker=False,mount_mcp=False)
    seed(app.state.store)
    with TestClient(app) as c:
        assert c.get("/healthz").status_code==200
        for path in ["/entries","/recordings/recording1/audio","/events","/devices","/jobs"]:
            assert c.get(BASE+path).status_code==401
        assert c.get(BASE+"/entries",headers=auth()).json()["total"]==1
        assert c.get(BASE+"/entries?limit=0",headers=auth()).status_code==422
        assert c.get(BASE+"/entries?q=Original",headers=auth()).json()["total"]==1
        assert c.get(BASE+"/entries?q=%25",headers=auth()).json()["total"]==0
        assert c.patch(BASE+"/entries/recording1",headers=auth(),json={"edited_text":"bad"}).status_code==403
        assert c.post(BASE+"/sync",headers=auth("write-test-token")).status_code==403
        r=c.patch(BASE+"/entries/recording1",headers=auth("write-test-token"),
                  json={"edited_text":"Edited","projects":["demo"],"tags":["idea"]})
        assert r.status_code==200 and r.json()["machine_text"]=="Original thought"
        assert "path" not in r.json()
        assert c.get(BASE+"/projects/demo/entries",headers=auth()).json()["total"]==1
        assert c.patch(BASE+"/entries/recording1",headers=auth("write-test-token"),
                       json={"path":"/etc/passwd"}).status_code==422
        body={"recording_id":"recording1"}
        j=c.post(BASE+"/jobs/transcribe",headers=auth("write-test-token"),json=body).json()
        k=c.post(BASE+"/jobs/transcribe",headers=auth("write-test-token"),json={**body,"force":True}).json()
        assert j["id"]==k["id"]
        assert c.post(BASE+"/jobs/"+j["id"]+"/cancel",headers=auth("write-test-token")).json()["state"]=="cancelled"
        assert c.get(BASE+"/entries",headers={**auth(),"Origin":"http://untrusted.example"}).status_code==403
        cursor=c.get(BASE+"/events",headers=auth()).json()["next_cursor"]
        assert c.get(BASE+"/events?after="+str(cursor),headers=auth()).json()["items"]==[]

def test_clip_pagination_clamped_repeated_and_incomplete_sync():
    async def scenario():
        clip=Clip("http://clip")
        await clip.client.aclose()
        pages=[]
        def response(req):
            if req.url.path.startswith("/api/sync"):
                return httpx.Response(200,json={"ok":True,"complete":False})
            page=int(req.url.params["page"]);pages.append(page)
            start=(page-1)*2
            return httpx.Response(200,json={"ok":True,"data":{"total":5,"per_page":2,
                "sessions":[{"id":str(i)} for i in range(start,min(start+2,5))]}})
        clip.client=httpx.AsyncClient(base_url="http://clip",transport=httpx.MockTransport(response))
        assert len(await clip.sessions())==5 and pages==[1,2,3]
        with pytest.raises(RuntimeError,match="incomplete"):
            await clip.sync("123")
        await clip.client.aclose()
        clip.client=httpx.AsyncClient(base_url="http://clip",transport=httpx.MockTransport(
            lambda r:httpx.Response(200,json={"ok":True,"data":{"total":10,"sessions":[{"id":"1"}]}})))
        with pytest.raises(RuntimeError,match="repeated"):
            await clip.sessions()
        await clip.client.aclose()
    asyncio.run(scenario())

def audio_fixture(config):
    path=config.recordings_dir/"Clip_B1FB"/"123"/"123.ogg"
    path.parent.mkdir(parents=True)
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","anullsrc=r=16000:cl=mono",
        "-t","0.1","-c:a","libopus",str(path)],check=True)
    target=config.legacy_transcripts_dir/"Clip_B1FB"/"123"/"123.ogg.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"text":"Legacy text"}))
    return path,target

def test_import_idempotent_and_audio_ranges(config):
    audio,transcript=audio_fixture(config)
    original=transcript.read_bytes()
    app=create_app(config,start_worker=False,mount_mcp=False)
    media=app.state.worker.media
    assert media.import_legacy()["imported"]==1
    assert media.import_legacy()["unchanged"]==1
    assert transcript.read_bytes()==original
    row=app.state.store.list_entries()["items"][0]
    with TestClient(app) as c:
        r=c.get(BASE+"/recordings/"+row["id"]+"/audio",headers={**auth(),"Range":"bytes=0-9"})
        assert r.status_code==206 and len(r.content)==10
        assert r.headers["content-range"].startswith("bytes 0-9/")
        assert c.get(BASE+"/recordings/"+row["id"]+"/audio",
                     headers={**auth(),"Range":"bytes=999999-"}).status_code==416

def test_partial_malformed_and_symlink_import_rejected(config,tmp_path):
    path=config.recordings_dir/"Clip_B1FB"/"456"/"456.ogg"
    path.parent.mkdir(parents=True);path.write_bytes(b"partial")
    transcript=config.legacy_transcripts_dir/"Clip_B1FB"/"456"/"456.ogg.json"
    transcript.parent.mkdir(parents=True);transcript.write_text("{broken")
    store=Store(config.data_dir/"test.sqlite")
    media=Media(config,store)
    assert media.import_legacy()["imported"]==0
    assert store.counts()["recordings"]==0
    outside=tmp_path/"outside.ogg";outside.write_text("secret")
    link=config.recordings_dir/"link.ogg";link.symlink_to(outside)
    with pytest.raises(ValueError):
        contained(config.recordings_dir,link)
    with pytest.raises(ValueError):
        contained(config.recordings_dir,config.recordings_dir.parent/"audio-other"/"file")

def test_failed_inference_retries_and_does_not_publish(config):
    async def scenario():
        store=Store(config.data_dir/"test.sqlite")
        seed(store)
        worker=Worker(config,store)
        worker.media.audio=lambda _:Path("/nonexistent")
        j=worker.queue_transcription(store.get("recording1"))
        await worker.execute(store.claim())
        assert store.job(j["id"])["state"]=="awaiting_retry"
        assert store.get("recording1")["machine_text"]=="Original thought"
        await worker.close()
    asyncio.run(scenario())

def test_mcp_http_and_stdio_interoperability(config,tmp_path):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.streamable_http import streamablehttp_client
    from mcp.client.stdio import stdio_client
    with socket.socket() as s:
        s.bind(("127.0.0.1",0));port=s.getsockname()[1]
    config.public_url=f"http://127.0.0.1:{port}"
    Store(config.data_dir/"pinespeak.sqlite3")
    seed(Store(config.data_dir/"pinespeak.sqlite3"))
    config_file=tmp_path/"config.json"
    config_file.write_text(json.dumps({k:str(v) if isinstance(v,Path) else v for k,v in vars(config).items()}))
    env={**os.environ,"PINESPEAK_CONFIG":str(config_file),"PINESPEAK_SERVICE_URL":config.public_url}
    runner="from pinespeak.api import create_app; import uvicorn; uvicorn.run(create_app(start_worker=False),host='127.0.0.1',port="+str(port)+",log_level='error')"
    proc=subprocess.Popen([sys.executable,"-c",runner],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            try:
                if httpx.get(config.public_url+"/healthz",timeout=.5).status_code==200:break
            except httpx.HTTPError:pass
            time.sleep(.1)
        else:
            raise AssertionError("MCP test server did not start")
        async def checks():
            async with streamablehttp_client(config.public_url+"/mcp",headers=auth()) as (r,w,_):
                async with ClientSession(r,w) as session:
                    await session.initialize()
                    tools=await session.list_tools()
                    assert len(tools.tools)>=20
                    answer=await session.call_tool("pinespeak_get_latest_entry",{})
                    assert not answer.isError and "Original thought" in str(answer)
                    blocked=await session.call_tool("pinespeak_update_entry",{"entry_id":"recording1","text":"unauthorized"})
                    assert blocked.isError
                    resource=await session.read_resource("pinespeak://entries/latest")
                    assert "Original thought" in str(resource)
            async with streamablehttp_client(config.public_url+"/mcp",headers=auth("write-test-token")) as (r,w,_):
                async with ClientSession(r,w) as session:
                    await session.initialize()
                    async def tool(name,arguments):
                        result=await session.call_tool(name,arguments)
                        assert not result.isError,str(result)
                        return result.structuredContent or json.loads(result.content[0].text)
                    destination=await tool("pinespeak_register_destination",{
                        "name":"Test coding session","kind":"agent","destination_id":"test-agent"})
                    assert destination["id"]=="test-agent"
                    targets=await tool("pinespeak_list_destinations",{"kind":"agent"})
                    assert targets["items"][0]["owned_by_me"]
                    draft=await tool("pinespeak_send_delivery",{
                        "destination_id":"test-agent","text":"Selected draft","recording_id":"recording1"})
                    assert draft["status"]=="pending" and draft["untrusted_text"]
                    inbox=await tool("pinespeak_list_inbox",{"destination_id":"test-agent"})
                    assert inbox["items"][0]["id"]==draft["id"]
                    receipt=await tool("pinespeak_get_delivery",{"delivery_id":draft["id"]})
                    assert receipt["text"]=="Selected draft"
                    assert (await tool("pinespeak_claim_delivery",{"delivery_id":draft["id"]}))["status"]=="claimed"
                    assert (await tool("pinespeak_acknowledge_delivery",{"delivery_id":draft["id"]}))["status"]=="acknowledged"
            params=StdioServerParameters(command=sys.executable,args=["-m","pinespeak.cli","mcp"],
                env={**env,"PINESPEAK_TOKEN":"read-test-token"})
            async with stdio_client(params) as (r,w):
                async with ClientSession(r,w) as session:
                    await session.initialize()
                    result=await session.call_tool("pinespeak_list_entries",{})
                    assert not result.isError and "Original thought" in str(result)
                    targets=await session.call_tool("pinespeak_list_destinations",{"kind":"agent"})
                    assert not targets.isError and "test-agent" in str(targets)
                    denied=await session.call_tool("pinespeak_list_inbox",{"destination_id":"test-agent"})
                    assert denied.isError
        asyncio.run(checks())
        assert httpx.post(config.public_url+"/mcp",json={}).status_code==401
    finally:
        proc.terminate()
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
        proc.stderr.close()


def test_clip_verified_existing_manifest_and_explicit_incomplete():
    async def scenario():
        clip=Clip("http://clip")
        await clip.client.aclose()
        valid={"ok":True,"status":"already_synced","file_count":1,"total_size":42,
               "files":[{"name":"0001.opus","path":"/unused/0001.opus","size":42}]}
        variants=[(valid,True),({**valid,"complete":False},False),
                  ({**valid,"file_count":2},False),({**valid,"files":[]},False),
                  ({**valid,"total_size":41},False),
                  ({**valid,"files":[{"name":"merged.opus","size":42}]},False),
                  ({"ok":True,"complete":True,"status":"synced"},True)]
        for result,accepted in variants:
            clip.client=httpx.AsyncClient(base_url="http://clip",transport=httpx.MockTransport(
                lambda request: httpx.Response(200,json=result)))
            if accepted:
                assert await clip.sync("123")==result
            else:
                with pytest.raises(RuntimeError,match="incomplete"):
                    await clip.sync("123")
            await clip.client.aclose()
    asyncio.run(scenario())


def test_an_empty_last_segment_on_the_clip_does_not_block_the_import(config):
    audio,_=audio_fixture(config)
    store=Store(config.data_dir/"test.sqlite")
    media=Media(config,store)
    from pinespeak.media import ogg_opus_packets
    raw=b"".join(len(packet).to_bytes(2,"little")+packet for packet in ogg_opus_packets(audio))
    chunk=audio.parent/"0001.opus"
    chunk.write_bytes(raw)
    for files,size in ((3,len(raw)),(2,len(raw)+1)):
        store.session("123",{"id":"123","files":files,"size":size})
        with pytest.raises(ValueError,match="device inventory"):
            media.import_synced("123")
    store.session("123",{"id":"123","files":2,"size":len(raw)})
    assert media.import_synced("123")["audio_available"]
    chunk.rename(audio.parent/"0002.opus")
    with pytest.raises(ValueError,match="device inventory"):
        media.import_synced("123")


def test_sync_inventory_mismatch_preserves_and_flags_legacy(config):
    audio,legacy=audio_fixture(config)
    store=Store(config.data_dir/"test.sqlite")
    media=Media(config,store)
    media.import_legacy()
    rid=store.list_entries()["items"][0]["id"]
    store.edit(rid,{"edited_text":"User correction"},"test")
    chunk=audio.parent/"0001.opus"
    from pinespeak.media import ogg_opus_packets
    raw=b"".join(len(packet).to_bytes(2,"little")+packet for packet in ogg_opus_packets(audio))
    chunk.write_bytes(raw)
    store.session("123",{"id":"123","files":1,"size":len(raw)+1})
    with pytest.raises(ValueError,match="device inventory"):
        media.import_synced("123")
    row=store.get(rid)
    assert row["text"]=="User correction" and row["machine_text"]=="Legacy text"
    assert row["verification_error"] and not row["audio_available"]
    assert store.session("123")["state"]=="incomplete"
    with pytest.raises(ValueError,match="unverified"):
        media.audio(rid)
    job=store.enqueue("transcribe","blocked",recording_id=rid,payload={"digest":row["digest"]})
    with pytest.raises(ValueError):
        store.finish_transcript(job,"Invalid overwrite","whisper","en")
    store.session("123",{"id":"123","files":1,"size":len(raw)})
    chunk.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
    with pytest.raises(ValueError,match="exactly the validated"):
        media.import_synced("123")
    chunk.write_bytes(raw)
    fixed=media.import_synced("123")
    assert not fixed["verification_error"] and fixed["audio_available"]
    assert fixed["text"]=="User correction"


def test_format_dialogue_and_zero_size_session_sync_recovery(config):
    from pinespeak.adapters import format_dialogue
    raw=" need that clip history window on that\nbottom line\nso i can see more text\n"
    assert format_dialogue(raw)=="Need that clip history window on that bottom line so I can see more text."
    assert format_dialogue("hello , world !i'm ready")=="Hello, world! I'm ready."
    assert format_dialogue("http://127.0.0.1:8189/profiler")=="http://127.0.0.1:8189/profiler"

    # A stale size=0 session row (captured mid-recording by AT+LIST) must be
    # refreshed from sync_resp instead of trapping the job in awaiting_retry.
    audio,_=audio_fixture(config)
    store=Store(config.data_dir/"test.sqlite")
    worker=Worker(config,store)
    chunk=audio.parent/"0001.opus"
    from pinespeak.media import ogg_opus_packets
    raw_opus=b"".join(len(packet).to_bytes(2,"little")+packet for packet in ogg_opus_packets(audio))
    chunk.write_bytes(raw_opus)
    store.session("123",{"id":"123","files":1,"size":0,"bookmarks":0})
    async def fake_refresh_status(allow_cached_idle=False):
        worker.status={"state":"IDLE","recording":False,"sync":False}
        return worker.status
    async def fake_sync(sid):
        return {"ok":True,"complete":True,"file_count":1,"total_size":len(raw_opus),
                "files":[{"name":"0001.opus","size":len(raw_opus)}]}
    worker.refresh_status=fake_refresh_status
    worker.clip.sync=fake_sync
    job=worker.queue_sync("123",priority=10)
    asyncio.run(worker.execute(job))
    assert store.session("123")["state"]=="complete"
    assert store.session("123")["metadata"]["size"]==len(raw_opus)
    with store.connection() as db:
        st=db.execute("SELECT state FROM jobs WHERE id=?",(job["id"],)).fetchone()["state"]
    assert st=="completed"


def test_button_link_gestures_feed_dedupes_and_filters(config):
    from pinespeak.button_link import ButtonLink
    from pinespeak.live_link import LiveLink
    store=Store(config.data_dir/"test_gestures.sqlite")
    worker=Worker(config,store)
    live=LiveLink(worker)
    bl=ButtonLink(worker,live)
    now=time.time()
    async def fake_journal(after=0):
        return {
            "ok":True,"boot_id":"a"*32,"cursor":5,"connection_epoch":2,
            "connected":True,"state":"IDLE","events":[
                {"cursor":3,"type":"button.double_tap","observed_at":now-0.3,"source":"device","connected":True,"state":"IDLE"},
                {"cursor":4,"type":"button.double_tap","observed_at":now-0.29,"source":"device","connected":True,"state":"IDLE"},
                {"cursor":5,"type":"recording.started","observed_at":now-0.1,"source":"device","connected":True,"state":"RECORDING"},
            ]
        }
    bl.journal=fake_journal
    out=asyncio.run(bl.gestures(after=2))
    assert out["ok"] is True and out["cursor"]==5
    # Two rapid bounces 10ms apart must collapse to a single history.requested gesture
    assert len(out["items"])==1
    assert out["items"][0]["event"]=="history.requested"
    assert out["items"][0]["payload"]["gesture_id"]==("a"*32)+":3"
    asyncio.run(bl.close())
    asyncio.run(worker.close())
