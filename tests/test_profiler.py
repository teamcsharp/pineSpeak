"""Tests for end-to-end dictation latency profiler analytics & API routes."""
import json
import time
from fastapi.testclient import TestClient

from pinespeak.api import create_app
from pinespeak.config import Config
from pinespeak.store import Store

TOKEN = "test-profiler-token"


def _auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def test_profiler_trace_stages_bottleneck_and_api(tmp_path):
    roots = [tmp_path / "data", tmp_path / "recs", tmp_path / "legacy"]
    for root in roots:
        root.mkdir(parents=True)
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "operator": {"token": TOKEN, "scopes": ["read", "write", "device"]}
    }))
    cfg = Config(*roots, clients, scheduler=False)
    app = create_app(cfg, start_worker=False, mount_mcp=False)
    store: Store = app.state.store

    t0 = time.time() - 10.0
    sid = "00000000999001"
    store.trace_upsert(
        sid,
        recording_id="rec-1",
        recording_started_at=t0 - 3.0,
        recording_stopped_at=t0,
        sync_queued_at=t0 + 0.03,
        sync_started_at=t0 + 0.08,
        sync_completed_at=t0 + 2.48,
        import_completed_at=t0 + 2.60,
        audio_duration_sec=3.0,
        audio_bytes=15360,
        asr_queued_at=t0 + 2.60,
        asr_started_at=t0 + 2.62,
        asr_completed_at=t0 + 3.02,
        asr_winner="handy/parakeet-tdt-0.6b-v3-int8",
        asr_local_ms=400.0,
        asr_chars=18,
        transcript_preview="Hello from pendant",
        final_emitted_at=t0 + 3.04,
        status="delivering",
    )

    with TestClient(app) as client:
        r_del = client.post(
            "/api/v1/pinespeak/profiler/delivery",
            headers=_auth(),
            json={
                "session_id": sid,
                "client_received_at": t0 + 3.09,
                "delivered_at": t0 + 3.16,
                "probe_ms": 18.5,
                "paste_ms": 51.5,
                "delivery_mode": "pasted",
                "client_name": "pinebox",
                "target_app": "notepad.exe",
            },
        )
        assert r_del.status_code == 200
        assert r_del.json()["ok"] is True

        r_list = client.get("/api/v1/pinespeak/profiler/traces?limit=10", headers=_auth())
        assert r_list.status_code == 200
        data = r_list.json()
        assert len(data["traces"]) == 1
        tr = data["traces"][0]
        assert tr["session_id"] == sid
        assert tr["bottleneck_stage"] == "ble_transfer"
        assert tr["stages"]["ble_transfer"] == 2400.0
        assert tr["stages"]["import_verify"] == 120.0
        assert tr["stages"]["asr_race"] == 400.0
        assert tr["stages"]["event_delivery"] == 50.0
        assert tr["stages"]["win32_insert"] == 70.0
        assert tr["e2e_ms"] == 3160.0
        assert tr["ble_kbps"] == 6.25
        assert tr["target_app"] == "notepad.exe"
        assert data["summary"]["top_bottleneck"] == "ble_transfer"
        assert data["summary"]["asr_winners"]["handy/parakeet-tdt-0.6b-v3-int8"] == 1
        assert any(item["stage"] == "ble_transfer" for item in data["summary"]["triage"])
