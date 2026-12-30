"""Casual speak: words go into one document and are typed nowhere."""
import time

from fastapi.testclient import TestClient

from pinespeak import archive
from pinespeak.api import BASE, create_app
from pinespeak.casual import Casual
from pinespeak.store import Store
from test_service import auth, config  # noqa: F401 (config is a fixture)


def said(store, key, text):
    store.save_capture(key, "nabu", [(key, text)], complete=True)
    return "capture:" + key


def page(store, pid):
    with store.connection() as db:
        return archive.get(db, pid)


def test_words_grow_one_document(tmp_path):
    store = Store(tmp_path / "c.db")
    speech = Casual(store)
    first = said(store, "a", "the bevel tool feels slow")
    assert speech.take(first, "the bevel tool feels slow") is None and speech.view()["page"] is None  # off: delivered as usual
    assert speech.switch()["on"] is True
    one = speech.take(first, "the bevel tool feels slow")
    two = speech.take(said(store, "b", "<b>maybe</b> cache it & reuse it"), "<b>maybe</b> cache it & reuse it")
    assert one["id"] == two["id"] and two["title"].startswith("Casual speak, ")
    speech.take(first, "the bevel tool feels slow")  # reported twice
    doc = page(store, one["id"])
    assert doc["page"].count("<p>") == 2 and "&lt;b&gt;maybe" in doc["page"].lower() and doc["text"].lower().count("bevel") == 1
    assert page(store, first)["parent"] is None and speech.view()["words"] == two["words"] > 8
    speech.switch(False)
    assert speech.take(said(store, "c", "typed again please"), "typed again please") is None
    assert speech.switch(True)["page"] == one["id"]  # the same day goes on in the same document
    assert speech.fresh()["page"] is None
    assert speech.take(said(store, "d", "a new subject starts here"), "a new subject starts here")["id"] != one["id"]


def test_words_in_a_page_are_no_entries_of_their_own(tmp_path):
    store = Store(tmp_path / "c.db")
    speech = Casual(store)
    speech.switch(True)
    first = said(store, "a", "the bevel tool feels slow")
    doc = speech.take(first, "the bevel tool feels slow")["id"]
    idea = said(store, "b", "an idea about the bevel tool")
    speech.take(idea, "an idea about the bevel tool")
    with store.connection() as db:
        ids = lambda **w: {i["id"] for i in archive.listing(db, **w)["items"]}
        assert ids() == {doc} and archive.days(db)["counts"]["all"] == 1 and archive.days(db)["items"][0]["count"] == 1
        # Nothing is lost: they are found by searching, an idea is among the ideas, and the timeline counts them.
        assert first in ids(q="bevel") and ids(view="ideas") >= {idea} and ids(inline=True) == {doc, first, idea}
        archive.update(db, doc, {"removed": True}, "test")
        assert ids() == {first, idea}


def test_the_pendant_speaks_into_the_page_the_notebook_asked_for(tmp_path):
    store = Store(tmp_path / "c.db")
    speech = Casual(store)
    speech.switch(True)
    with store.connection() as db:
        for key, ago in (("before", 60), ("during", 0)):
            db.execute("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at) VALUES(?,'clip','x','x',?,?,?)", ("recording:" + key, *[time.time() - ago] * 3))
    speech.dictating(True)
    speech.dictating(False)
    assert speech.take("recording:during", "into the open page please") is None  # also when the words come after it was over
    assert speech.take("recording:before", "into the casual document")["words"] == 4


def test_older_subpages_become_part_of_the_document(tmp_path):
    store = Store(tmp_path / "c.db")
    speech = Casual(store)
    speech.switch(True)
    first = said(store, "a", "the bevel tool feels slow")
    doc = speech.take(first, "the bevel tool feels slow")["id"]
    with store.connection() as db:
        db.execute("UPDATE prompts SET parent=? WHERE id=?", (doc, first))
        db.execute("ALTER TABLE prompts DROP COLUMN inline_in")
    store = Store(tmp_path / "c.db")
    with store.connection() as db:
        row = db.execute("SELECT parent,inline_in FROM prompts WHERE id=?", (first,)).fetchone()
        assert tuple(row) == (None, doc)


def test_only_the_chosen_device(tmp_path):
    store = Store(tmp_path / "c.db")
    speech = Casual(store)
    assert speech.switch(devices=["nabu"])["devices"] == ["nabu"]
    assert speech.take("recording:r1", "typed as usual please") is None
    assert speech.take(said(store, "a", "kept in the document"), "kept in the document")["words"] == 4
    assert speech.switch(False)["devices"] == [] and speech.switch()["devices"] == ["nabu"]  # the choice is remembered
    assert speech.switch(devices=["nabu", "pendant"])["devices"] == ["pendant", "nabu"] and speech.switch(devices=[])["on"] is False


def test_a_new_day_and_a_deleted_document_start_a_new_one(tmp_path, monkeypatch):
    store = Store(tmp_path / "c.db")
    speech = Casual(store)
    speech.switch(True)
    old = speech.take(said(store, "a", "yesterday's thoughts here"), "yesterday's thoughts here")["id"]
    with store.connection() as db:
        db.execute("UPDATE prompts SET spoken_at=spoken_at-90000 WHERE id=?", (old,))
        state = __import__("pinespeak.casual", fromlist=["x"])._read(db)
        state["last"] -= 90000
        __import__("pinespeak.casual", fromlist=["x"])._write(db, state)
    assert speech.take(said(store, "b", "still going past midnight"), "still going past midnight")["id"] == old
    with store.connection() as db:
        archive.update(db, old, {"removed": True}, "test")
    assert speech.take(said(store, "c", "after it was removed"), "after it was removed")["id"] != old


def test_saving_a_page_keeps_what_was_said_meanwhile(config):  # noqa: F811
    app = create_app(config, start_worker=False, mount_mcp=False)
    store, writer, url = app.state.store, auth("write-test-token"), BASE + "/notebook/casual"
    with TestClient(app) as c:
        assert c.post(url, json={"do": "on"}, headers=auth()).status_code == 403
        assert c.post(url, json={"do": "casual"}, headers=writer).json()["on"] is True
        speech = Casual(store)
        doc = speech.take(said(store, "a", "first thought about it"), "first thought about it")["id"]
        seen = page(store, doc)["updated_at"]
        time.sleep(.02)
        speech.take(said(store, "b", "second thought about it"), "second thought about it")
        save = lambda html, seen: c.post(BASE + "/notebook/pages/" + doc, json={"page": html, "seen": seen}, headers=writer).json()
        got = save("<p>First thought, reworded.</p>", seen)
        assert "second thought" in got["joined"].lower() and "reworded" in got["page"] and "second thought" in got["page"].lower()
        again = save(got["page"], got["updated_at"])
        assert "joined" not in again and again["page"].lower().count("second thought") == 1
        assert c.post(url, json={"do": "show"}, headers=writer).json()["show"] > 0
        assert c.post(url, json={"do": "command", "text": "mow the lawn"}, headers=writer).status_code == 422
        # Nabu's words are not handed to a computer either.
        r = c.post(BASE + "/dictations/ingest", json={"text": "and this came through Nabu", "source": "nabu", "dictation_id": "casual000001"}, headers=auth("device-test-token"))
        assert r.status_code == 200 and r.json()["id"] is None and "came through nabu" in page(store, doc)["text"].lower()


def test_a_rebuild_is_left_for_the_deploy_job(config, tmp_path):  # noqa: F811
    app, url = create_app(config, start_worker=False, mount_mcp=False), BASE + "/notebook/rebuild"
    with TestClient(app) as c:
        assert c.post(url, headers=auth("read-test-token")).status_code == 403
        asked = c.post(url, headers=auth("write-test-token")).json()["id"]
        [request] = tmp_path.rglob("rebuild-request")
        assert request.read_text() == asked
        look = lambda: c.get(url, params={"id": asked}, headers=auth("read-test-token")).json()  # noqa: E731
        assert look() == {"lines": [], "done": False}
        (request.parent / "rebuild-status").write_text(f"{'c' * 32}\tdone\t\tan earlier one\n{asked}\tpull\tgood\tfetched\n{asked}\tdone\tgood\trestarted\n{asked}\tha")
        assert [n["text"] for n in look()["lines"]] == ["fetched", "restarted"]
        assert c.get(url, params={"id": "../x"}, headers=auth("read-test-token")).status_code == 422
