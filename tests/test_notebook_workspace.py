"""Notebook documents, focus leases, and speech kept inside the original page."""
import asyncio
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from pinespeak import archive
from pinespeak.api import BASE, create_app
from pinespeak.nabu_dictation import ExternalDictationRouter
from pinespeak.store import Store
from test_service import auth, config  # noqa: F401


def notebook(store, name="Thoughts"):
    with store.connection() as db:
        b = archive.save_book(db, name=name)
        page = archive.create(db, "<p>Opening thoughts</p>", name)
        archive.save_book(db, b["id"], add=[page["id"]])
    return b["id"], page["id"]


def listed(store, **kw):
    with store.connection() as db:
        return archive.listing(db, **kw)["items"]


def read(store, pid):
    with store.connection() as db:
        return archive.get(db, pid)


def test_focus_routes_speech_once_and_ideas_find_whole_page(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    book, page = notebook(store)
    store.page_dictation.focus("window-a", page)
    started = time.time() + .001
    monkeypatch.setattr("pinespeak.page_dictation.time.time", lambda: started + .01)
    store.page_dictation.focus("window-a", None)
    # Recognition finishes after leaving the application.
    for _ in range(2):
        store.save_capture("a", "nabu", [("s", "An idea: reuse the wheel & <frame>")], complete=True, started_at=started)
    assert read(store, page)["text"].count("reuse the wheel") == 1
    assert "&lt;frame&gt;" in read(store, page)["page"]
    assert [p["id"] for p in listed(store, workspace="notebooks", book=book, view="ideas", q="wheel")] == [page]
    assert listed(store, workspace="requests", q="wheel") == []
    assert listed(store, workspace="requests", view="ideas") == []
    assert store.page_dictation.delivered("capture:a") == {"id": page}
    with store.connection() as db:
        assert len(archive.said_in(db, page)) == 1
    store.save_capture("b", "nabu", [("s", "Outside the notebook this is a request")], complete=True)
    assert [p["id"] for p in listed(store, workspace="requests")] == ["capture:b"]


def test_switch_pages_lease_expiry_and_restart(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    _, a = notebook(store, "A")
    _, b = notebook(store, "B")
    clock = [time.time()]
    monkeypatch.setattr("pinespeak.page_dictation.time.time", lambda: clock[0])
    store.page_dictation.focus("win", a)
    clock[0] += 1
    start = clock[0]
    clock[0] += 1
    store.page_dictation.focus("win", b)
    store.save_capture("late", "nabu", [("s", "Belongs to page A")], complete=True, started_at=start)
    assert "Belongs to page A" in read(store, a)["text"]
    assert "Belongs to page A" not in read(store, b)["text"]
    # Restart expires the active lease, retaining the old destination and receipt.
    clock[0] += 1
    store = Store(store.path)
    assert store.page_dictation.target_at(start) == a
    assert store.page_dictation.target_at(clock[0] + 1) is None
    assert store.page_dictation.delivered("capture:late")["id"] == a
    store.page_dictation.focus("win", b)
    assert store.page_dictation.target_at(clock[0] + 9) is None


def test_partial_capture_waits_for_complete_and_never_native_pastes(tmp_path):
    store = Store(tmp_path / "book.db")
    _, page = notebook(store)
    store.page_dictation.focus("win", page)
    start = time.time()
    store.save_capture("stream", "live_link", [("s1", "First thought")], complete=False, started_at=start)
    assert read(store, page)["text"] == "Opening thoughts"
    store.save_capture("stream", "live_link", [("s2", "Second thought")], complete=True, started_at=start)
    assert "First thought Second thought" in read(store, page)["text"]
    router = ExternalDictationRouter(store)
    result = router.ingest("Another thought for this page", dictation_id="12345678", started_at=time.time())
    assert result["id"] is None and not router.queue
    assert "Another thought" in read(store, page)["text"]


def test_reloaded_window_cannot_leave_an_old_page_listening(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    _, page = notebook(store)
    clock = [time.time()]
    monkeypatch.setattr("pinespeak.page_dictation.time.time", lambda: clock[0])
    store.page_dictation.focus("before-reload", page)
    clock[0] += 1
    store.page_dictation.focus("after-reload", page)
    clock[0] += 1
    store.page_dictation.focus("after-reload", None)
    assert store.page_dictation.target_at(clock[0] + .1) is None


def test_pendant_timestamp_and_deleted_page_fallback(tmp_path):
    store = Store(tmp_path / "book.db")
    _, page = notebook(store)
    store.page_dictation.focus("win", page)
    # The device ID records start time at whole-second precision.
    at = time.time() + 1
    sid = datetime.fromtimestamp(at, timezone.utc).strftime("%Y%m%d%H%M%S")
    store.index({"id": "pendant", "device_id": "Clip_B1FB", "session_id": sid, "path": "/unused.ogg", "digest": "d", "size": 10, "duration": 1, "metadata": {}}, {"text": "The pendant adds one paragraph here"})
    assert store.page_dictation.delivered("recording:pendant") == {"id": page}
    with store.connection() as db:
        archive.update(db, page, {"removed": True}, "test")
    store.save_capture("safe", "nabu", [("s", "Words survive a removed page")], complete=True, started_at=at)
    assert store.page_dictation.delivered("capture:safe") is None
    assert any(i["id"] == "capture:safe" for i in listed(store, workspace="requests"))


def test_focus_sequences_and_passive_windows_cannot_restore_stale_destination(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    _, a = notebook(store, "A")
    _, b = notebook(store, "B")
    clock = [time.time()]
    monkeypatch.setattr("pinespeak.page_dictation.time.time", lambda: clock[0])
    store.page_dictation.focus("one", a, sequence=1)
    clock[0] += 1
    store.page_dictation.focus("two", b, sequence=1)
    clock[0] += 1
    assert store.page_dictation.focus("one", a, sequence=2, claim=False)["superseded"]
    assert store.page_dictation.target_at(clock[0]) == b
    store.page_dictation.focus("two", None, sequence=3, claim=False)
    # A delayed renewal cannot arrive after pagehide and resume listening.
    assert store.page_dictation.focus("two", b, sequence=2, claim=False)["superseded"]
    assert store.page_dictation.focus("one", a, sequence=3, claim=False)["superseded"]
    assert store.page_dictation.target_at(clock[0]) is None
    clock[0] += 1
    store.page_dictation.focus("one", a, sequence=4, claim=True)
    store.page_dictation.focus("two", None, sequence=4, claim=False)
    assert store.page_dictation.target_at(clock[0]) == a


def test_live_segments_append_to_page_without_native_paste(tmp_path, monkeypatch):
    from test_live_link import make_link, completed, VOICE, SILENCE

    async def scenario():
        store = Store(tmp_path / "book.db")
        _, page = notebook(store)
        store.page_dictation.focus("win", page)
        link, sdk = await make_link(monkeypatch, [VOICE] * 12 + [SILENCE] * 30)
        link.worker.store = store
        try:
            started = await link.start("alice", "dictation", .6)
            await asyncio.wait_for(link.worker.whisper.entered.wait(), 2)
            await link.stop(started["id"], "alice")
            result = await completed(link)
            final = next(e["payload"] for e in result["items"] if e["event"] == "segment.final")
            assert final["text"] == "" and final["document"] == {"id": page}
            assert "fixture spoken words" in read(store, page)["text"]
            assert listed(store, workspace="requests") == []
        finally:
            await link.close()

    asyncio.run(scenario())


def test_pendant_delivery_suppresses_native_paste_after_page_switch(tmp_path):
    from test_button_link import fixture, complete, finals

    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            _, page = notebook(store)
            store.page_dictation.focus("win", page)
            start = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started")
            await link.poll(link.current)
            journal.add("recording.stopped")
            await link.poll(link.current)
            store.page_dictation.focus("win", None)
            complete(store, text="These words are part of my notebook page")
            await link.poll(link.current)
            final = finals(link, start["id"])[0]["payload"]
            assert final["text"] == "" and final["document"] == {"id": page}
            assert final["command"]["target"] == "document"
            assert "part of my notebook" in read(store, page)["text"]
        finally:
            await link.close()
            await live.close()

    asyncio.run(scenario())


def test_workspace_api_atomic_create_and_focus_authorization(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as c:
        url, writer = BASE + "/notebook", auth("write-test-token")
        book = c.post(url + "/books", json={"name": "Research"}, headers=writer).json()["id"]
        page = c.post(url + "/pages", json={"title": "A new page", "page": "<p><br></p>", "book": book}, headers=writer).json()["id"]
        assert c.get(url + "/pages?workspace=notebooks&book=" + book, headers=auth()).json()["items"][0]["id"] == page
        assert c.get(url + "/pages?workspace=requests", headers=auth()).json()["total"] == 0
        focus = {"window": "window123", "page": page}
        assert c.post(url + "/focus", json=focus, headers=auth()).status_code == 403
        assert c.post(url + "/focus", json=focus, headers=writer).status_code == 200
        assert c.post(url + "/pages", json={"page": "<p>no orphan</p>", "book": "0" * 32}, headers=writer).status_code == 404
        assert c.get(url + "/pages", headers=auth()).json()["total"] == 1
        assert c.get(url + "/pages?workspace=invalid", headers=auth()).status_code == 422
        c.post(url + "/books/" + book, json={"removed": True}, headers=writer)
        assert c.post(url + "/focus", json=focus, headers=writer).status_code == 404
        assert c.get(url + "/pages?workspace=requests", headers=auth()).json()["total"] == 1


def test_focused_speech_is_not_executed_as_a_command(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    _, page = notebook(app.state.store)
    app.state.store.page_dictation.focus("win", page)
    with TestClient(app) as c:
        result = c.post(BASE + "/dictations/ingest", json={"text": "add to idea board this idea belongs on my page", "dictation_id": "abcdefgh", "started_at": time.time()}, headers=auth("device-test-token"))
        assert result.status_code == 200 and result.json()["id"] is None
    assert "add to idea board" in read(app.state.store, page)["text"].lower()
    with app.state.store.connection() as db:
        assert db.execute("SELECT count(*) FROM command_runs").fetchone()[0] == 0
