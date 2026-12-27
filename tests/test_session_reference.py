"""Spoken labels annotate recordings without routing or changing their words."""
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from pinespeak.api import BASE, create_app
from pinespeak.config import Config
from pinespeak.session_reference import describe, normalize, parse
from pinespeak.store import SCHEMA, Store, StoreConflict


@pytest.mark.parametrize("prefix", [
    "Session Garden plan.", "Session: Garden plan.", "Session Garden plan:",
    "For session Garden plan.", "This is for session Garden plan.",
    "  THIS IS FOR SESSION   Garden plan: ",
])
def test_explicit_spoken_opening(prefix):
    raw = prefix + " Plant tomatoes. Keep these exact words."
    result, body = describe(raw)
    assert result == {"label": "Garden plan", "source": "spoken", "match_status": "unmatched"}
    assert body == "Plant tomatoes. Keep these exact words."
    assert raw.endswith(body)


@pytest.mark.parametrize("text", [
    "", "My session Garden plan. Plant tomatoes.",
    "I would like to talk about session Garden plan.",
    "Session Garden plan and then some words without a separator",
    "Session . Plant tomatoes.", "Session: . Plant tomatoes.",
    "Session " + "x" * 161 + ". Body.", "Session Garden\nplan. Body.",
    "Session Garden? Body.", "This session Garden plan. Body.",
    "Session\nGarden. Body.", "For\nsession Garden. Body.", "Session Garden\x00hidden. Body.",
])
def test_no_guessing_for_missing_or_unclear_prefix(text):
    assert parse(text) is None
    result, body = describe(text)
    assert result == {"label": "", "source": "none", "match_status": "none"}
    assert body == text


def test_exact_names_ids_unicode_and_collisions():
    targets = [{"id": "garden_1", "name": "Garden Plan", "kind": "agent"},
               {"id": "pinebox", "name": "Pine Box", "kind": "pinebox"}]
    result, body = describe("Session garden plan. My thoughts.", destinations=targets)
    assert result["destination_id"] == "garden_1" and result["kind"] == "agent"
    assert body == "My thoughts."
    assert describe("Session GARDEN_1. Words.", destinations=targets)[0]["match_status"] == "matched"
    assert describe("Session garden. Words.", destinations=targets)[0]["match_status"] == "unmatched"
    assert describe("Session garden plan. Words.", destinations=targets + [
        {"id": "different", "name": "GARDEN  PLAN", "kind": "pinebox"}
    ])[0]["match_status"] == "ambiguous"
    # Name/ID collisions never select one by priority.
    assert describe("Session garden_1. Words.", destinations=targets + [
        {"id": "different", "name": "garden_1", "kind": "pinebox"}
    ])[0]["match_status"] == "ambiguous"
    assert normalize("  \uff27\uff21\uff32\uff24\uff25\uff2e   Plan  ") == "garden plan"


def seed(store, rid="recording1", text="Session Garden plan. My exact rant.", digest="digest"):
    data = {"id": rid, "device_id": "Clip_B1FB", "session_id": rid,
            "path": "/unused", "digest": digest, "size": 1, "duration": 1, "metadata": {}}
    store.index(data, {"text": text} if text is not None else None)
    return data


def test_dynamic_match_offline_and_no_automatic_delivery(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    raw = "Session Garden plan. My exact rant."
    seed(store, text=raw)
    assert store.get("recording1")["session_reference"]["match_status"] == "unmatched"
    store.register_destination("owner", "Garden plan", "agent", "garden")
    with store.connection() as db:
        db.execute("UPDATE destinations SET last_seen=0")
    entry = store.get("recording1")
    assert entry["session_reference"]["destination_id"] == "garden"
    assert entry["machine_text"] == entry["text"] == raw
    assert entry["body_text"] == "My exact rant."
    assert "session_reference_override" not in entry
    assert store.list_entries()["items"][0]["session_reference"] == entry["session_reference"]
    store.register_destination("owner", "Renamed", "agent", "garden")
    assert store.get("recording1")["session_reference"]["match_status"] == "unmatched"
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0


def test_manual_override_reset_suppress_and_restart(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    data = seed(store)
    entry = store.edit("recording1", {"session_reference": "  Other session  "}, "editor")
    assert entry["session_reference"] == {
        "label": "Other session", "source": "manual", "match_status": "unmatched"}
    assert entry["machine_text"] == "Session Garden plan. My exact rant."
    # A new audio digest cannot discard deliberate user metadata.
    store.index({**data, "digest": "new"})
    assert Store(store.path).get("recording1")["session_reference"]["label"] == "Other session"
    store.edit("recording1", {"edited_text": "Session Updated. The body."}, "editor")
    assert store.get("recording1")["session_reference"]["label"] == "Other session"
    reset = store.edit("recording1", {"session_reference": None}, "editor")
    assert reset["session_reference"]["source"] == "spoken"
    assert reset["session_reference"]["label"] == "Updated"
    suppressed = store.edit("recording1", {"session_reference": ""}, "editor")
    assert suppressed["session_reference"] == {
        "label": "", "source": "manual", "match_status": "none"}
    assert suppressed["body_text"] == suppressed["text"]
    store.trash("recording1", "editor")
    with pytest.raises(StoreConflict):
        store.edit("recording1", {"session_reference": "Other"}, "editor")


def test_filter_counts_pages_and_effective_edits(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    for index in range(4):
        seed(store, "recording" + str(index))
    seed(store, "another", "Different opening.")
    store.edit("recording1", {"session_reference": "Other"}, "editor")
    store.edit("recording2", {"edited_text": "For session Other. Updated words."}, "editor")
    result = store.list_entries(limit=1, offset=1, session_reference="  GARDEN   plan ")
    assert result["total"] == 2 and len(result["items"]) == 1
    assert store.list_entries(session_reference="Other")["total"] == 2
    assert store.list_entries(q="Updated", session_reference="Other")["total"] == 1


def test_transcription_event_is_annotated_and_raw_text_preserved(tmp_path):
    store = Store(tmp_path / "test.sqlite3")
    seed(store, text=None)
    store.register_destination("owner", "Garden plan", "pinebox", "garden")
    job = store.enqueue("transcribe", "test", recording_id="recording1", payload={"digest": "digest"})
    raw = "For session Garden plan. New ideas!"
    store.finish_transcript(job, raw, "test-model", "en")
    entry = store.get("recording1")
    assert entry["machine_text"] == raw and entry["body_text"] == "New ideas!"
    event = [event for event in store.events()["items"] if event["event"] == "transcription.completed"][0]
    assert event["payload"]["session_reference"]["destination_id"] == "garden"
    assert event["payload"]["text"] == raw
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0


def test_schema_three_migration_preserves_existing_recording(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    old_schema = SCHEMA.replace(",\n session_reference_override TEXT", "").replace(
        "PRAGMA user_version=7", "PRAGMA user_version=3").replace(
        "PRAGMA user_version=6", "PRAGMA user_version=3")
    with sqlite3.connect(path) as db:
        db.executescript(old_schema)
        db.execute("DROP TABLE capture_history")
        db.execute("""INSERT INTO recordings
            (id,device_id,session_id,path,digest,size,synced_at,machine_text)
            VALUES ('old','clip','1','/unused','digest',1,1,'Session Legacy. Words.')""")
    store = Store(path)
    assert store.get("old")["session_reference"]["label"] == "Legacy"
    assert store.get("old")["machine_text"] == "Session Legacy. Words."
    with store.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 7


def test_api_scopes_limits_and_reset(tmp_path):
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "reader": {"token": "reader-token", "scopes": ["read"]},
        "editor": {"token": "editor-token", "scopes": ["read", "write"]},
    }))
    cfg = Config(tmp_path / "data", tmp_path / "audio", tmp_path / "legacy", clients, scheduler=False)
    app = create_app(cfg, start_worker=False, mount_mcp=False)
    seed(app.state.store)
    reader = {"Authorization": "Bearer reader-token"}
    editor = {"Authorization": "Bearer editor-token"}
    with TestClient(app) as client:
        url = BASE + "/entries/recording1"
        assert client.patch(url, json={"session_reference": "Other"}).status_code == 401
        assert client.patch(url, headers=reader, json={"session_reference": "Other"}).status_code == 403
        for value in ("x" * 161, "New\nline", "Hidden\x00text", {"label": "Other"}):
            assert client.patch(url, headers=editor, json={"session_reference": value}).status_code == 422
        response = client.patch(url, headers=editor, json={"session_reference": "Other"})
        assert response.status_code == 200 and response.json()["session_reference"]["source"] == "manual"
        assert client.get(BASE + "/entries?session_reference=Other", headers=reader).json()["total"] == 1
        assert client.get(BASE + "/entries?session_reference=Garden", headers=reader).json()["total"] == 0
        assert client.patch(url, headers=editor, json={"session_reference": None}).json()[
            "session_reference"]["label"] == "Garden plan"
        assert client.patch(url, headers=editor, json={"session_reference": ""}).json()[
            "session_reference"]["match_status"] == "none"
