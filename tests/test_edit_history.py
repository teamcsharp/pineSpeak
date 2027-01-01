"""Context-menu notebook copies and content/activity dates reuse the page version graph."""
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, board, versions
from pinespeak.api import BASE, create_app
from pinespeak.store import Store
from test_page_folders import attach, register
from test_service import auth, config  # noqa: F401

URL = BASE + "/notebook"
WRITER = auth("write-test-token")
P = lambda *parts: "".join("<p>" + part + "</p>" for part in parts)


def test_section_dates_keep_duplicates_and_noop_saves(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    clock = [1000.]
    monkeypatch.setattr(archive.time, "time", lambda: clock[0])
    with store.connection() as db:
        pid = archive.create(db, P("same"))["id"]
        first = versions.edit_info(db, pid)
        clock[0] = 2000
        archive.update(db, pid, {"page": P("same", "same")}, "Desk")
        duplicate = versions.edit_info(db, pid)
        assert [s["last_edited_at"] for s in duplicate["sections"]] == [1000, 2000]
        clock[0] = 3000
        archive.update(db, pid, {"page": P("changed", "same")}, "Laptop")
        edited = versions.edit_info(db, pid)
        assert [s["last_edited_at"] for s in edited["sections"]] == [3000, 2000]
        assert [s["by"] for s in edited["sections"]] == ["Laptop", "Desk"]
        clock[0] = 4000
        archive.update(db, pid, {"page": P("changed", "same")}, "Desk")
        archive.update(db, pid, {"tags": ["reference"]}, "Desk")
        assert versions.edit_info(db, pid) == edited
        clock[0] = 5000
        archive.update(db, pid, {"title": "A new title"}, "Desk")
        titled = versions.edit_info(db, pid)
        assert titled["last_edited_at"] == 5000
        assert titled["sections"] == edited["sections"]
        assert titled["history_count"] == first["history_count"] + 3
        clock[0] = 6000
        archive.update(db, pid, {"page": P("same", "changed")}, "Desk")
        moved = versions.edit_info(db, pid)
        assert [s["last_edited_at"] for s in moved["sections"]] == [2000, 3000]


def test_old_unchanged_paragraph_survives_over_400_versions(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    clock = [1000.]
    monkeypatch.setattr(archive.time, "time", lambda: clock[0])
    with store.connection() as db:
        pid = archive.create(db, P("kept", "counter 0"))["id"]
        versions.ensure(db, pid)
        for number in range(1, 405):
            clock[0] += 1
            archive.update(db, pid, {"page": P("kept", "counter " + str(number))}, "Desk")
        info = versions.edit_info(db, pid)
        assert info["history_count"] == 405
        assert info["sections"][0]["last_edited_at"] == 1000
        assert info["sections"][1]["last_edited_at"] == 1404


def test_activity_is_explicit_throttled_and_searchable(tmp_path, monkeypatch):
    store = Store(tmp_path / "book.db")
    clock = [datetime(2027, 1, 1, 12).timestamp()]
    monkeypatch.setattr(archive.time, "time", lambda: clock[0])
    with store.connection() as db:
        one = archive.create(db, P("reference one"))["id"]
        clock[0] += 86400
        two = archive.create(db, P("reference two"))["id"]
        before = dict(db.execute("SELECT * FROM prompts WHERE id=?", (one,)).fetchone())
        assert versions.edit_info(db, one)["last_active_at"] is None
        assert archive.get(db, one)["last_active_at"] is None
        active = archive.active(db, one)
        assert active == {"id": one, "last_active_at": clock[0], "changed": True}
        assert archive.active(db, one)["changed"] is False
        clock[0] += 29
        assert archive.active(db, one)["last_active_at"] == active["last_active_at"]
        clock[0] += 1
        assert archive.active(db, one)["changed"] is True
        after = dict(db.execute("SELECT * FROM prompts WHERE id=?", (one,)).fetchone())
        assert {k: v for k, v in after.items() if k != "last_active_at"} == {k: v for k, v in before.items() if k != "last_active_at"}
        ids = lambda **kw: [p["id"] for p in archive.listing(db, **kw)["items"]]
        assert ids(q='edited:"2027-01-01"') == [one]
        assert ids(q="edited:2027-01-02 reference") == [two]
        assert ids(q='active:"last 1 hour"') == [one]
        assert ids(q="active:2027-01-01") == []
        assert ids(q='edited:"nonsense"') == []
        assert ids(order="edited") == [two, one]
        assert ids(order="active") == [one, two]


def test_selection_copies_model_resources_and_keeps_original(tmp_path):
    data = tmp_path / "data"
    store = Store(data / "book.db")
    with store.connection() as db:
        original_book = archive.save_book(db, name="Original")["id"]
        pid = archive.create(db, P("Model documentation"), book=original_book)["id"]
    mesh = attach(store, data, pid, "model.obj", b"v 0 0 0", "robot")
    texture = attach(store, data, pid, "paint.png", b"texture", "robot")
    view = {"position": [1, 2, 3], "target": [0, 0, 0], "zoom": 1}
    register(store, mesh, None, [texture], view)
    selection = '<p><img data-file="' + mesh + '" alt="Model"></p>'
    with store.connection() as db:
        archive.update(db, pid, {"page": P("Model documentation") + selection}, "Desk")
        old = archive.get(db, pid)
        result = archive.to_notebook(db, pid, "New selection notebook", {"html": selection})
        new = result["page"]
        assert new["id"] != pid
        assert new["notebooks"] == [result["book"]["id"]]
        assert archive.get(db, pid) == old
        original_files = board.of_page(db, pid)
        copied_files = board.of_page(db, new["id"])
        assert {f["name"] for f in copied_files} == {"model.obj", "paint.png"}
        assert {f["blob"] for f in copied_files} == {f["blob"] for f in original_files}
        copied_mesh = next(f["id"] for f in copied_files if f["name"] == "model.obj")
        assert copied_mesh != mesh and copied_mesh in new["page"] and mesh not in new["page"]
        registered = db.execute("SELECT * FROM notebook_models WHERE file=?", (copied_mesh,)).fetchone()
        assert json.loads(registered["view"]) == view
        assert set(json.loads(registered["resources"])) == {f["id"] for f in copied_files if f["id"] != copied_mesh}
        whole = archive.to_notebook(db, pid, "Whole document")
        assert set(whole["page"]["notebooks"]) == {original_book, whole["book"]["id"]}


def test_context_routes_atomic_errors_and_read_scope(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        pid = client.post(URL + "/pages", json={"page": P("source")}, headers=WRITER).json()["id"]
        endpoint = URL + "/pages/" + pid
        assert client.get(endpoint + "/edit-info").status_code == 401
        first = client.get(endpoint + "/edit-info", headers=auth()).json()
        assert first["last_active_at"] is None
        assert client.post(endpoint + "/activity", json={}, headers=auth()).status_code == 403
        ping = client.post(endpoint + "/activity", json={}, headers=WRITER)
        assert ping.status_code == 200 and ping.json()["changed"]
        assert not client.post(endpoint + "/activity", headers=WRITER).json()["changed"]
        before = client.get(URL + "/books", headers=auth()).json()
        for selection in ({"html": "<p> </p>"}, {"html": '<p><img data-file="' + "a" * 32 + '" alt="Foreign"></p>'}):
            bad = client.post(endpoint + "/to-notebook", json={"name": "Unmade", "selection": selection}, headers=WRITER)
            assert bad.status_code == 422
        assert client.get(URL + "/books", headers=auth()).json() == before
        copied = client.post(endpoint + "/to-notebook", json={"name": "Copied", "selection": {"text": "source"}}, headers=WRITER)
        assert copied.status_code == 200, copied.text
        assert copied.json()["page"]["text"] == "source"
        assert copied.json()["page"]["id"] != pid
        assert client.get(endpoint, headers=auth()).json()["page"] == P("source")
        assert client.get(URL + "/pages", params={"order": "active"}, headers=auth()).json()["items"][0]["id"] == pid
        assert client.get(URL + "/folders/shared", headers=auth()).status_code == 200
