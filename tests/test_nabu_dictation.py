"""Tests for Nabu Voice PE triple-press dictation mode, history ingest, and active-PC routing."""
import json
import time

import pytest
from fastapi.testclient import TestClient

from pinespeak.api import BASE, create_app
from pinespeak.config import Config
from pinespeak.nabu_dictation import ExternalDictationRouter
from pinespeak.store import Store


@pytest.fixture
def nabu_app(tmp_path):
    roots = [tmp_path / name for name in ("data", "audio", "legacy")]
    for root in roots:
        root.mkdir()
    clients = tmp_path / "clients.json"
    clients.write_text(
        json.dumps(
            {
                "reader": {"token": "nabu-reader-tok", "scopes": ["read"]},
                "nabu-voice": {"token": "nabu-voice-tok", "scopes": ["read", "write", "device"]},
                "pinebox-pip": {"token": "pinebox-pip-tok", "scopes": ["read", "write", "device"]},
            }
        )
    )
    cfg = Config(*roots, clients, scheduler=False)
    app = create_app(cfg, start_worker=False, mount_mcp=False)
    return app, cfg


def _auth(tok: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {tok}"}


def test_nabu_mode_persists_across_router_restarts(tmp_path):
    store = Store(tmp_path / "nabu.sqlite")
    router = ExternalDictationRouter(store)
    assert router.status()["mode"] == "assistant"
    assert router.status()["dictation_active"] is False

    st = router.set_mode("dictation", device_id="Nabu_09f8a8")
    assert st["mode"] == "dictation"
    assert st["dictation_active"] is True

    # Reload from SQLite
    router2 = ExternalDictationRouter(store)
    assert router2.status()["mode"] == "dictation"

    st2 = router2.set_mode("assistant")
    assert st2["mode"] == "assistant"
    assert ExternalDictationRouter(store).status()["mode"] == "assistant"


def test_nabu_ingest_saves_history_auto_tags_trace_and_routes_to_active_pc_once(nabu_app):
    app, _cfg = nabu_app
    with TestClient(app) as client:
        # Configure a saved auto-tag rule first
        r = client.post(f"{BASE}/tags", headers=_auth("pinebox-pip-tok"), json={"tags": ["gbox", "media"]})
        assert r.status_code == 200

        # Toggle Nabu into dictation mode
        r = client.post(
            f"{BASE}/nabu/mode",
            headers=_auth("nabu-voice-tok"),
            json={"mode": "dictation", "device_id": "Nabu_09f8a8"},
        )
        assert r.status_code == 200
        assert r.json()["dictation_active"] is True

        # Two Windows PCs poll: desktop is active (idle=0.2s), living-room PC is idle (45s)
        pc_desk = "desktop_instance_1234567890"
        pc_room = "livingroom_inst_1234567890"
        p_room = client.post(
            f"{BASE}/dictations/poll",
            headers=_auth("pinebox-pip-tok"),
            json={"client_instance": pc_room, "client_name": "LivingRoomPC", "idle_seconds": 45.0, "after": 0},
        )
        assert p_room.status_code == 200 and p_room.json()["nabu_mode"] == "dictation"
        p_desk = client.post(
            f"{BASE}/dictations/poll",
            headers=_auth("pinebox-pip-tok"),
            json={"client_instance": pc_desk, "client_name": "DeskPC", "idle_seconds": 0.2, "after": 0},
        )
        assert p_desk.status_code == 200 and p_desk.json()["active_pc"] is True

        # Speak into Nabu in dictation mode -> HA sends text to /dictations/ingest
        ing = client.post(
            f"{BASE}/dictations/ingest",
            headers=_auth("nabu-voice-tok"),
            json={
                "text": "check out this gbox media clip",
                "source": "nabu",
                "device_id": "Nabu_09f8a8",
                "inject": True,
                "asr_ms": 340.0,
            },
        )
        assert ing.status_code == 200
        ing_data = ing.json()
        assert ing_data["ok"] is True
        assert ing_data["source"] == "nabu"
        assert ing_data["history_id"].startswith("capture:nabu_")
        assert ing_data["target_pc"] == "DeskPC"

        # Living-room (inactive) PC polls right away -> does NOT steal the dictation!
        p_room2 = client.post(
            f"{BASE}/dictations/poll",
            headers=_auth("pinebox-pip-tok"),
            json={"client_instance": pc_room, "client_name": "LivingRoomPC", "idle_seconds": 46.0, "after": 0},
        )
        assert p_room2.status_code == 200
        assert p_room2.json()["items"] == []

        # Active DeskPC polls -> claims and receives the dictation immediately!
        p_desk2 = client.post(
            f"{BASE}/dictations/poll",
            headers=_auth("pinebox-pip-tok"),
            json={"client_instance": pc_desk, "client_name": "DeskPC", "idle_seconds": 0.4, "after": 0},
        )
        assert p_desk2.status_code == 200
        items = p_desk2.json()["items"]
        assert len(items) == 1
        assert items[0]["text"] == "Check out this gbox media clip."
        assert items[0]["source"] == "nabu"

        # Polling again does NOT re-deliver (atomic single-injection guarantee)
        p_desk3 = client.post(
            f"{BASE}/dictations/poll",
            headers=_auth("pinebox-pip-tok"),
            json={"client_instance": pc_desk, "client_name": "DeskPC", "idle_seconds": 0.5, "after": 0},
        )
        assert p_desk3.json()["items"] == []

        # Verify entry appears in unified Dictation/Clipboard History with auto-tags!
        hist = client.get(f"{BASE}/history", headers=_auth("nabu-reader-tok")).json()
        assert hist["total"] == 1
        entry = hist["items"][0]
        assert entry["id"] == ing_data["history_id"]
        assert entry["source"] == "nabu"
        assert entry["text"] == "Check out this gbox media clip."
        assert set(entry["tags"]) == {"gbox", "media"}

        # Verify 3D Latency Profiler trace was recorded and accepts delivery timing!
        deliv = client.post(
            f"{BASE}/profiler/delivery",
            headers=_auth("pinebox-pip-tok"),
            json={
                "session_id": ing_data["session_id"],
                "probe_ms": 12.0,
                "paste_ms": 85.0,
                "delivery_mode": "nabu_inserted",
                "client_name": "PineLink-Nabu@DeskPC",
                "target_app": "Discord",
            },
        )
        assert deliv.status_code == 200
        traces = client.get(f"{BASE}/profiler/traces?limit=5", headers=_auth("nabu-reader-tok")).json()["traces"]
        assert traces[0]["session_id"] == ing_data["session_id"]
        assert traces[0]["device_id"] == "Nabu_09f8a8"
        assert traces[0]["delivery_mode"] == "nabu_inserted"
        assert traces[0]["status"] == "delivered"


def test_nabu_endpoints_enforce_auth_scopes(nabu_app):
    app, _cfg = nabu_app
    with TestClient(app) as client:
        # Read-only credential can query status, cannot toggle mode or ingest
        assert client.get(f"{BASE}/nabu/status", headers=_auth("nabu-reader-tok")).status_code == 200
        assert (
            client.post(f"{BASE}/nabu/mode", headers=_auth("nabu-reader-tok"), json={"mode": "dictation"}).status_code
            == 403
        )
        assert (
            client.post(f"{BASE}/dictations/ingest", headers=_auth("nabu-reader-tok"), json={"text": "hi"}).status_code
            == 403
        )


def test_vocabulary_correction_updates_history_whisper_prompt_and_future_dictations(nabu_app):
    app, _cfg = nabu_app
    with TestClient(app) as client:
        # 1. Seed both a Clip recording and a Nabu capture containing misspelled "Naboo"
        ing1 = client.post(
            f"{BASE}/dictations/ingest",
            headers=_auth("nabu-voice-tok"),
            json={"text": "Press the Naboo button three times to use naboo.", "source": "nabu", "inject": False},
        )
        assert ing1.status_code == 200
        hid1 = ing1.json()["history_id"]

        # Also configure an auto-tag rule for "Nabu" to prove correcting Naboo -> Nabu applies tags
        assert client.post(f"{BASE}/tags", headers=_auth("pinebox-pip-tok"), json={"tags": ["Nabu"]}).status_code == 200

        # 2. Correct "Naboo" -> "Nabu" via the vocabulary correction endpoint
        corr = client.post(
            f"{BASE}/vocabulary/corrections",
            headers=_auth("pinebox-pip-tok"),
            json={"wrong": "Naboo", "right": "Nabu", "history_id": hid1, "update_history": True},
        )
        assert corr.status_code == 200
        cdata = corr.json()
        assert cdata["ok"] is True
        assert cdata["updated_count"] == 1
        assert cdata["entry"]["text"] == "Press the Nabu button three times to use Nabu."
        assert "Nabu" in cdata["entry"]["tags"]

        # 3. Verify Whisper prompt now includes "Nabu"
        vlist = client.get(f"{BASE}/vocabulary/corrections", headers=_auth("nabu-reader-tok")).json()
        assert vlist["rules"] == [{"wrong": "Naboo", "right": "Nabu"}]
        assert "Nabu" in vlist["prompt"]

        # 4. Future dictations automatically rewrite "Naboo" -> "Nabu" on ingest (with dialogue formatting)!
        ing2 = client.post(
            f"{BASE}/dictations/ingest",
            headers=_auth("nabu-voice-tok"),
            json={"text": "hey naboo  start dictation please", "source": "nabu", "inject": True},
        )
        assert ing2.status_code == 200
        assert ing2.json()["text"] == "Hey Nabu start dictation please."

        # 5. Active PC receives the already-corrected spelling for text-box injection
        poll = client.post(
            f"{BASE}/dictations/poll",
            headers=_auth("pinebox-pip-tok"),
            json={"client_instance": "desktop_vocab_test_123456", "client_name": "DeskPC", "idle_seconds": 0.1, "after": 0},
        )
        assert poll.status_code == 200
        assert poll.json()["items"][0]["text"] == "Hey Nabu start dictation please."

        # 6. Deleting the correction removes it from rules
        d = client.delete(f"{BASE}/vocabulary/corrections/Naboo", headers=_auth("pinebox-pip-tok"))
        assert d.status_code == 200
        assert d.json()["rules"] == []


def test_trace_upsert_preserves_earliest_sync_started_at(tmp_path):
    store = Store(tmp_path / "trace_preserve.sqlite")
    store.trace_upsert("00000000199999", recording_started_at=100.0, recording_stopped_at=125.0, sync_started_at=125.1)
    # A duplicate follow-up sync 30s later must NOT overwrite sync_started_at
    store.trace_upsert("00000000199999", sync_started_at=155.0, sync_completed_at=155.2, status="transcribing")
    with store.connection() as db:
        row = db.execute("SELECT sync_started_at, sync_completed_at FROM dictation_traces WHERE session_id='00000000199999'").fetchone()
    assert row["sync_started_at"] == pytest.approx(125.1)
    assert row["sync_completed_at"] == pytest.approx(155.2)
