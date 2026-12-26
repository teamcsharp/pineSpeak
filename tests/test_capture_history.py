"""Retained RTC text and unified history, using temporary databases and fake audio."""
import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE, create_app
from pinespeak.config import Config
from pinespeak.store import Store, StoreConflict
from test_live_link import make_link, completed, VOICE, SILENCE


@pytest.fixture
def history_config(tmp_path):
    roots=[tmp_path/name for name in ("data","audio","legacy")]
    for root in roots:root.mkdir()
    clients=tmp_path/"clients.json"
    clients.write_text(json.dumps({
        "reader":{"token":"history-reader","scopes":["read"]},
        "writer":{"token":"history-writer","scopes":["write"]}}))
    return Config(*roots,clients,scheduler=False)


def seed(store,rid="clip1",text="Clip words",at=10):
    store.index({"id":rid,"device_id":"Clip_B1FB","session_id":rid,
        "path":"/fixture/private.ogg","digest":"fixture","size":10,"duration":1,"metadata":{}},
        {"text":text} if text is not None else None)
    with store.connection() as db:
        db.execute("UPDATE recordings SET synced_at=? WHERE id=?",(at,rid))


def test_unified_history_current_clip_text_search_order_paging_and_privacy(tmp_path):
    store=Store(tmp_path/"history.sqlite")
    seed(store)
    seed(store,"pending",None,20)
    store.save_capture("live1","live_link",[("seg1","Live 100% words\nsecond line")],started_at=25)
    store.save_capture("quick1","quick_clipboard",[("seg2","Quick words")],complete=False,started_at=26)
    with store.connection() as db:
        db.execute("UPDATE capture_history SET saved_at=30 WHERE id='live1'")
        db.execute("UPDATE capture_history SET saved_at=40 WHERE id='quick1'")
    page=store.list_history(2)
    assert page["total"]==4 and page["limit"]==2 and page["offset"]==0
    assert [x["id"] for x in page["items"]]==["capture:quick1","capture:live1"]
    assert page["items"][0]["status"]=="partial" and page["items"][0]["transcript_ready"]
    assert page["items"][1]["status"]=="ready"
    assert all(not x["audio_available"] and x["recording_id"] is None for x in page["items"])
    second=store.list_history(2,2)["items"]
    assert [x["id"] for x in second]==["recording:pending","recording:clip1"]
    assert second[0]["status"]=="pending" and not second[0]["transcript_ready"]
    assert second[1]["audio_available"] and second[1]["capture_id"] is None
    assert store.list_history(q="100%")["total"]==1
    assert store.list_history(q="_")["total"]==0
    store.edit("clip1",{"edited_text":"Corrected thought"},"fixture")
    assert store.get_history("recording:clip1")["text"]=="Corrected thought"
    store.trash("clip1","fixture")
    assert store.get_history("recording:clip1") is None
    assert store.list_history()["total"]==3
    serialized=json.dumps(store.list_history())
    for private in ("/fixture",'"segments"','"owner"','"lease_id"','"path"'):
        assert private not in serialized
    assert store.list_entries()["total"]==1  # Capture text is not fake recording/audio.


def test_incremental_quick_aggregate_is_idempotent_and_survives_reopen(tmp_path):
    path=tmp_path/"history.sqlite"
    store=Store(path)
    first=store.save_capture("quick","quick_clipboard",[("one","First line.\nNext line.")],complete=False)
    assert first["completion"]=="partial"
    before=first["saved_at"]
    store.save_capture("quick","quick_clipboard",[("one","DO NOT REPLACE")],complete=False)
    assert store.get_history("capture:quick")["saved_at"]==before
    store=Store(path)
    store.save_capture("quick","quick_clipboard",[("one","First line.\nNext line."),("two","Second sentence.")],complete=False)
    expected="First line.\nNext line. Second sentence."
    assert store.get_history("capture:quick")["text"]==expected
    ready=store.save_capture("quick","quick_clipboard",[("one","First line.\nNext line."),("two","Second sentence.")],complete=True)
    assert ready["text"]==expected and ready["status"]=="ready" and ready["completion"]=="complete"
    store.save_capture("quick","quick_clipboard",[("two","Second sentence.")],complete=False)
    assert store.get_history("capture:quick")["completion"]=="complete"
    events=store.events()["items"]
    assert len(events)==3 and all(x["event"]=="capture.history_saved" for x in events)
    assert all(set(x["payload"])=={"history_id","source","completion"} for x in events)
    assert expected not in json.dumps(events)
    with pytest.raises(StoreConflict):store.save_capture("quick","live_link",[("other","Words")])
    assert store.save_capture("empty","live_link",[("one"," \n ")]) is None
    assert store.list_history()["total"]==1


def test_version_four_upgrade_keeps_recordings_and_revisions(tmp_path):
    path=tmp_path/"history.sqlite"
    store=Store(path)
    seed(store)
    store.edit("clip1",{"edited_text":"Saved edit"},"fixture")
    with store.connection() as db:
        db.execute("DROP TABLE capture_history")
        db.execute("PRAGMA user_version=4")
    upgraded=Store(path)
    assert upgraded.get_history("recording:clip1")["text"]=="Saved edit"
    with upgraded.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0]==6
        assert db.execute("SELECT count(*) FROM revisions").fetchone()[0]==1
    upgraded.save_capture("new","live_link",[("segment","After upgrade")])
    assert upgraded.list_history()["total"]==2


def test_history_api_read_scope_bounded_queries_and_exact_detail(history_config):
    app=create_app(history_config,start_worker=False,mount_mcp=False)
    store=app.state.store
    seed(store)
    text="Literal <script> words\nKeep \"quotes\" and \u2603."
    store.save_capture("capture-1","live_link",[("seg-1",text)])
    reader={"Authorization":"Bearer history-reader"}
    writer={"Authorization":"Bearer history-writer"}
    with TestClient(app) as client:
        for route in ("/history","/history/capture%3Acapture-1"):
            assert client.get(BASE+route).status_code==401
            assert client.get(BASE+route,headers=writer).status_code==403
            assert client.get(BASE+route,headers=reader).status_code==200
        result=client.get(BASE+"/history?limit=1&offset=0&q=Literal",headers=reader).json()
        assert result["total"]==1 and result["items"][0]["text"]==text
        detail=client.get(BASE+"/history/capture%3Acapture-1",headers=reader).json()
        assert detail["text"]==text and detail["source"]=="live_link"
        assert client.get(BASE+"/history/capture:missing",headers=reader).status_code==404
        for query in ("limit=0","limit=501","offset=-1","q="+"x"*501):
            assert client.get(BASE+"/history?"+query,headers=reader).status_code==422
        for bad in ("unknown:x","capture:a.b","capture:"+"x"*81):
            assert client.get(BASE+"/history/"+bad,headers=reader).status_code==422
        assert client.delete(BASE+"/history/capture:capture-1",headers=reader).status_code==405
        discovery=client.get("/.well-known/pinespeak.json").json()
        assert discovery["history"]["path"]==BASE+"/history"


def test_live_final_saved_once_and_remains_after_stop_failure(tmp_path,monkeypatch):
    async def scenario():
        link,sdk=await make_link(monkeypatch,[VOICE]*12+[SILENCE]*75)
        link.worker.store=Store(tmp_path/"history.sqlite")
        try:
            lease=await link.start("alice")
            finals=[]
            for _ in range(100):
                finals=[e for e in link.events(lease["id"],"alice",0)["items"] if e["event"]=="segment.final"]
                if finals:break
                await asyncio.sleep(.02)
            rows=link.worker.store.list_history()["items"]
            assert len(rows)==1 and rows[0]["source"]=="live_link"
            assert rows[0]["text"]==finals[0]["payload"]["text"]=="fixture spoken words"
            assert lease["id"] not in json.dumps(rows)
            sdk.stop_failure=True
            await link.stop(lease["id"],"alice")
            page=await completed(link)
            assert page["state"]=="error"
            assert link.worker.store.list_history()["total"]==1
            assert link.worker.store.list_entries()["total"]==0
        finally:await link.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("failure",[False,True])
def test_quick_capture_retains_incremental_aggregate_and_marks_completion(tmp_path,monkeypatch,failure):
    async def scenario():
        link,sdk=await make_link(monkeypatch,[VOICE]*412+[SILENCE]*75)
        link.worker.store=Store(tmp_path/"history.sqlite")
        calls=0
        entered_second=asyncio.Event();release_second=asyncio.Event()
        async def transcribe(pcm):
            nonlocal calls
            calls+=1
            if calls==2:
                entered_second.set()
                await release_second.wait()
            return {"text":"  First final.  " if calls==1 else " Second final.\nAnother line. "}
        link.worker.whisper.transcribe_pcm=transcribe
        sdk.stop_failure=failure
        try:
            lease=await link.start("alice","clipboard")
            await asyncio.wait_for(entered_second.wait(),3)
            partial=link.worker.store.list_history()["items"]
            assert len(partial)==1 and partial[0]["text"]=="First final."
            assert partial[0]["completion"]=="partial"
            release_second.set()
            page=await completed(link)
            finals=[e["payload"]["text"] for e in page["items"] if e["event"]=="segment.final"]
            rows=link.worker.store.list_history()["items"]
            assert len(rows)==1 and rows[0]["id"]==partial[0]["id"]
            assert rows[0]["text"]==" ".join(finals).strip()=="First final. Second final.\nAnother line."
            assert rows[0]["completion"]==("partial" if failure else "complete")
            assert rows[0]["source"]=="quick_clipboard"
            assert lease["id"] not in json.dumps(rows)
            assert Store(link.worker.store.path).list_history()["items"]==rows
        finally:
            release_second.set()
            await link.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("result",["empty","provider_failure","history_failure"])
def test_empty_and_failed_results_not_saved_history_errors_do_not_lose_final(tmp_path,monkeypatch,result):
    async def scenario():
        link,sdk=await make_link(monkeypatch,[VOICE]*12+[SILENCE]*75)
        link.worker.store=Store(tmp_path/"history.sqlite")
        async def transcribe(pcm):
            if result=="provider_failure":raise RuntimeError("Fixture provider error")
            return {"text":" \n " if result=="empty" else "Keep these words"}
        link.worker.whisper.transcribe_pcm=transcribe
        if result=="history_failure":
            def fail(*args,**kwargs):raise sqlite3.OperationalError("fixture private path /secret.sqlite")
            monkeypatch.setattr(link.worker.store,"save_capture",fail)
        try:
            await link.start("alice","clipboard")
            page=await completed(link)
            assert link.worker.store.list_history()["total"]==0
            finals=[e for e in page["items"] if e["event"]=="segment.final"]
            if result=="history_failure":
                assert finals[0]["payload"]["text"]=="Keep these words" and page["state"]=="closed"
                assert any(e["event"]=="history.warning" for e in page["items"])
                assert "/secret" not in json.dumps(page)
            elif result=="empty":assert finals[0]["payload"]["text"]==""
            else:assert not finals
        finally:await link.close()
    asyncio.run(scenario())
