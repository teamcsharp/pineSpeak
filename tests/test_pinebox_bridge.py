"""Behavior checks for the narrow PineBox/PineSpeak boundary."""
import importlib.util
import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

MODULE = Path(__file__).parents[1] / "integrations/pinebox_pinespeak.py"
spec = importlib.util.spec_from_file_location("pinebox_pinespeak", MODULE)
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)

AUTH = {"Authorization": "Bearer pinebox-client-test"}
SERVER_TOKEN = "dedicated-pinespeak-server-test"


@pytest.fixture
def harness(tmp_path, monkeypatch):
    token = tmp_path / "pinespeak.token"
    token.write_text(SERVER_TOKEN)
    monkeypatch.setenv("PINESPEAK_TOKEN_FILE", str(token))
    monkeypatch.setenv("PINESPEAK_SERVICE_URL", "http://127.0.0.1:8179")
    seen = []
    state = {"status": 200, "payload": {"items": [], "total": 0}}

    def transport(request):
        seen.append(request)
        if state.get("exception"):
            raise state["exception"]("Simulated upstream failure", request=request)
        if "raw" in state:
            return httpx.Response(state["status"], content=state["raw"], headers=state.get("headers", {}))
        return httpx.Response(state["status"], json=state["payload"])

    monkeypatch.setattr(bridge, "_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False, follow_redirects=False,
    ))

    def require_auth(value):
        if value != AUTH["Authorization"]:
            raise HTTPException(401, "Unauthorized")

    app = FastAPI()
    # The public-read helper must never be consulted by this integration.
    bridge.install(app, {"require_auth": require_auth,
                         "require_read_auth": lambda value: pytest.fail("Public read helper used")})
    with TestClient(app) as client:
        yield client, seen, state, token


def test_private_routes_require_pinebox_auth_before_upstream(harness):
    client, seen, _, _ = harness
    routes = [
        ("GET", "/status", None), ("GET", "/entries", None),
        ("GET", "/history", None), ("GET", "/history/capture:example", None),
        ("POST", "/extract/latest", {}), ("GET", "/extract/request1", None),
        ("GET", "/entries/recording1", None), ("GET", "/jobs", None),
        ("GET", "/sessions", None), ("POST", "/sync", None),
        ("POST", "/jobs/transcribe", {"recording_id": "recording1"}),
        ("POST", "/sessions/0001/sync", None),
        ("POST", "/devices/Clip_B1FB/record/start", None),
        ("GET", "/destinations", None), ("GET", "/deliveries/delivery1", None),
        ("POST", "/deliveries", {"destination_id": "agent1", "text": "My words"}),
        ("GET", "/button-link", None),
        ("POST", "/button-link/start", {"client_instance": "computer-one-instance"}),
        ("POST", "/button-link/lease1/heartbeat", None), ("POST", "/button-link/lease1/stop", None),
        ("GET", "/button-link/lease1/events", None),
        ("POST", "/button-link/lease1/settings", {"silence_seconds": 1.5}),
        ("GET", "/live-link", None), ("POST", "/live-link/start", {"mode": "dictation"}),
        ("POST", "/live-link/lease1/heartbeat", None), ("POST", "/live-link/lease1/stop", None),
        ("GET", "/live-link/lease1/events", None),
        ("POST", "/live-link/lease1/settings", {"silence_seconds": 1.5}),
        ("PATCH", "/entries/recording1", {"edited_text": "Review"}),
        ("POST", "/entries/recording1/transcript", {"edited_text": "Review"}),
        ("POST", "/entries/recording1/session-reference", {"session_reference": "PineStack"}),
        ("POST", "/entries/recording1/trash", {}), ("POST", "/entries/recording1/restore", {}),
        ("GET", "/entries/recording1/export", None),
        ("GET", "/recordings/recording1/audio", None), ("GET", "/recordings/recording1/content", None),
        ("POST", "/devices/Clip_B1FB/sessions/00000000000001/delete",
         {"confirm": True, "session_id": "00000000000001"}),
    ]
    for method, route, body in routes:
        assert client.request(method, "/api/pinespeak" + route, json=body).status_code == 401
    assert seen == []


def test_credential_boundary_query_and_transcription_passthrough(harness):
    client, seen, state, _ = harness
    state["payload"] = {"items": [{"id": "recording1", "text": "A recorded thought"}], "total": 1}
    response = client.get("/api/pinespeak/entries", params={"q": "recorded thought", "limit": 2, "offset": 3},
                          headers=AUTH)
    assert response.status_code == 200 and response.json() == state["payload"]
    assert seen[-1].url.path == "/api/v1/pinespeak/entries"
    assert dict(seen[-1].url.params) == {"q": "recorded thought", "limit": "2", "offset": "3", "trash": "exclude"}
    assert seen[-1].headers["authorization"] == "Bearer " + SERVER_TOKEN
    assert AUTH["Authorization"] not in str(seen[-1].headers)
    assert SERVER_TOKEN not in response.text
    assert response.headers["cache-control"] == "no-store"
    state.update(status=202, payload={"id": "job1", "state": "queued"})
    response = client.post("/api/pinespeak/jobs/transcribe", headers=AUTH,
                           json={"recording_id": "recording1", "force": True})
    assert response.status_code == 202
    assert seen[-1].url.path == "/api/v1/pinespeak/jobs/transcribe"
    assert json.loads(seen[-1].content) == {"recording_id": "recording1", "force": True}
    assert seen[-1].url.host == "127.0.0.1"


def test_only_whitelisted_paths_and_valid_payloads_reach_upstream(harness):
    client, seen, _, _ = harness
    for route in ["/proxy", "/configuration", "/entries/recording1/audio", "/devices/Other/record/start"]:
        assert client.get("/api/pinespeak" + route, headers=AUTH).status_code in (404, 405)
    assert client.post("/api/pinespeak/devices/Clip_B1FB/record/delete", headers=AUTH).status_code == 422
    assert client.get("/api/pinespeak/entries?limit=0", headers=AUTH).status_code == 422
    assert client.get("/api/pinespeak/entries?offset=-1", headers=AUTH).status_code == 422
    assert client.get("/api/pinespeak/entries?" + "q=" + "a" * 501, headers=AUTH).status_code == 422
    assert client.get("/api/pinespeak/entries/bad.name", headers=AUTH).status_code == 422
    for body in [{"recording_id": "recording1", "url": "http://other"},
                 {"recording_id": "../secret"}, {"recording_id": ""}]:
        assert client.post("/api/pinespeak/jobs/transcribe", headers=AUTH, json=body).status_code == 422
    assert seen == []


def test_status_online_offline_unavailable_and_missing_credentials(harness):
    client, seen, state, token = harness
    state["payload"] = {"items": [{"id": "Clip_B1FB", "connected": True, "availability": "online"}]}
    response = client.get("/api/pinespeak/status", headers=AUTH)
    assert response.json()["connected"] is True
    assert response.json()["service_connected"] is True
    state["payload"]["items"][0].update(connected=False, availability="offline")
    assert client.get("/api/pinespeak/status", headers=AUTH).json()["connected"] is False
    state["exception"] = httpx.ConnectError
    response = client.get("/api/pinespeak/status", headers=AUTH)
    assert response.status_code == 503
    assert response.json()["connected"] is False and response.json()["items"] == []
    assert response.json()["service_connected"] is False
    count = len(seen)
    token.unlink()
    response = client.get("/api/pinespeak/status", headers=AUTH)
    assert response.status_code == 503
    assert len(seen) == count
    assert str(token) not in response.text


def test_upstream_errors_are_safe_and_posts_are_not_retried(harness):
    client, seen, state, _ = harness
    state.update(status=409, payload={"detail": "A device operation is active; retry shortly"})
    response = client.post("/api/pinespeak/devices/Clip_B1FB/record/start", headers=AUTH)
    assert response.status_code == 409 and response.json() == state["payload"]
    state.update(status=500, payload={"detail": "Bearer " + SERVER_TOKEN})
    response = client.get("/api/pinespeak/entries", headers=AUTH)
    assert response.status_code == 500 and SERVER_TOKEN not in response.text
    state.update(status=500, payload={"detail": "/home/private/path"})
    assert "/home" not in client.get("/api/pinespeak/entries", headers=AUTH).text
    state["exception"] = httpx.ReadTimeout
    count = len(seen)
    response = client.post("/api/pinespeak/sync", headers=AUTH)
    assert response.status_code == 503 and len(seen) == count + 1
    del state["exception"]
    state.update(status=302, payload={})
    response = client.get("/api/pinespeak/status", headers=AUTH)
    assert response.status_code == 502 and response.json()["connected"] is False
    state.update(status=200, raw=b"not JSON")
    assert client.get("/api/pinespeak/entries", headers=AUTH).status_code == 502


def test_inventory_and_sync_route_mapping(harness):
    client, seen, state, _ = harness
    for route in ["/jobs", "/sessions"]:
        assert client.get("/api/pinespeak" + route + "?limit=20&offset=4", headers=AUTH).status_code == 200
        assert seen[-1].url.path == "/api/v1/pinespeak" + route
        assert dict(seen[-1].url.params) == {"limit": "20", "offset": "4"}
    state.update(status=202, payload={"id": "job2", "state": "queued"})
    for route in ["/sync", "/sessions/00000000000007/sync"]:
        response = client.post("/api/pinespeak" + route, headers=AUTH)
        assert response.status_code == 202
        assert seen[-1].url.path == "/api/v1/pinespeak" + route


def test_destination_delivery_and_receipt_are_explicit_drafts(harness):
    client, seen, state, _ = harness
    state["payload"] = {"items": [{"id": "agent1", "name": "Coding", "kind": "agent", "available": True}],
                        "heartbeat_ttl": 120}
    response = client.get("/api/pinespeak/destinations?kind=agent", headers=AUTH)
    assert response.status_code == 200
    assert seen[-1].url.path == "/api/v1/pinespeak/destinations"
    assert dict(seen[-1].url.params) == {"kind": "agent", "limit": "200", "offset": "0"}
    count = len(seen)
    assert client.get("/api/pinespeak/destinations?kind=shell", headers=AUTH).status_code == 422
    assert len(seen) == count
    state.update(status=201, payload={"id": "delivery1", "status": "pending", "mode": "draft",
                                     "untrusted_text": True})
    body = {"destination_id": "agent1", "recording_id": "recording1", "text": "Review this thought"}
    response = client.post("/api/pinespeak/deliveries", json=body, headers=AUTH)
    assert response.status_code == 201 and response.json()["mode"] == "draft"
    assert json.loads(seen[-1].content) == body
    assert seen[-1].url.path == "/api/v1/pinespeak/deliveries"
    assert client.post("/api/pinespeak/deliveries", headers=AUTH,
                       json={**body, "execute": True}).status_code == 422
    assert client.post("/api/pinespeak/deliveries", headers=AUTH,
                       json={**body, "destination_id": "../shell"}).status_code == 422
    state.update(status=200)
    assert client.get("/api/pinespeak/deliveries/delivery1", headers=AUTH).json()["id"] == "delivery1"
    assert seen[-1].url.path == "/api/v1/pinespeak/deliveries/delivery1"


def test_bridge_against_real_pinespeak_api_with_synthetic_library(tmp_path, monkeypatch):
    from pinespeak.api import create_app
    from pinespeak.config import Config

    roots = [tmp_path / name for name in ("data", "audio", "legacy")]
    for root in roots:
        root.mkdir()
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "pinebox": {"token": SERVER_TOKEN, "scopes": ["read", "write", "device"]},
        "agent": {"token": "test-agent-private", "scopes": ["read", "write"]},
    }))
    token = tmp_path / "bridge.token"
    token.write_text(SERVER_TOKEN)
    monkeypatch.setenv("PINESPEAK_TOKEN_FILE", str(token))
    monkeypatch.setenv("PINESPEAK_SERVICE_URL", "http://127.0.0.1:8179")
    service = create_app(Config(*roots, clients, scheduler=False),
                         start_worker=False, mount_mcp=False)
    store = service.state.store
    store.index({"id": "recording1", "device_id": "Clip_B1FB", "session_id": "0001",
                 "path": "/synthetic/audio.ogg", "digest": "digest", "size": 10,
                 "duration": 4.5, "metadata": {}}, {"text": "A synthetic review thought"})
    store.session("0001", {"id": "0001", "files": 1, "size": 10})
    store.save_capture("fixture-capture", "live_link", [("fixture-segment", "Full captured words\nSecond line")])
    store.register_destination("agent", "Coding review", "agent", "coding1")
    monkeypatch.setattr(bridge, "_client", lambda: httpx.AsyncClient(
        transport=httpx.ASGITransport(app=service), trust_env=False))

    def require_auth(value):
        if value != AUTH["Authorization"]:
            raise HTTPException(401, "Unauthorized")

    app = FastAPI()
    bridge.install(app, {"require_auth": require_auth})
    with TestClient(service), TestClient(app) as client:
        status = client.get("/api/pinespeak/status", headers=AUTH).json()
        assert status["service_connected"] and status["connected"] is False
        service.state.worker.note_status({"state": "IDLE", "battery": 76})
        assert client.get("/api/pinespeak/status", headers=AUTH).json()["connected"] is True
        library = client.get("/api/pinespeak/entries?q=synthetic", headers=AUTH).json()
        assert library["total"] == 1 and library["items"][0]["text"] == "A synthetic review thought"
        assert "path" not in library["items"][0]
        history = client.get("/api/pinespeak/history?limit=30", headers=AUTH).json()
        assert history["total"] == 2 and history["items"][0]["id"] == "capture:fixture-capture"
        detail = client.get("/api/pinespeak/history/capture%3Afixture-capture", headers=AUTH).json()
        assert detail["text"] == "Full captured words\nSecond line" and not detail["audio_available"]
        inventory = client.get("/api/pinespeak/sessions", headers=AUTH).json()
        assert inventory["total"] == 1 and inventory["items"][0]["id"] == "0001"
        response = client.post("/api/pinespeak/jobs/transcribe", headers=AUTH,
                               json={"recording_id": "recording1", "force": False})
        assert response.status_code == 202 and response.json()["state"] == "queued"
        jobs = client.get("/api/pinespeak/jobs", headers=AUTH).json()
        assert jobs["items"][0]["recording_id"] == "recording1"
        targets = client.get("/api/pinespeak/destinations?kind=agent", headers=AUTH).json()
        assert targets["items"][0]["id"] == "coding1"
        response = client.post("/api/pinespeak/deliveries", headers=AUTH,
                               json={"destination_id": "coding1", "recording_id": "recording1",
                                     "text": "Review these words; do not execute."})
        assert response.status_code == 202
        delivery = response.json()
        assert delivery["mode"] == "draft" and delivery["status"] == "pending"
        receipt = client.get("/api/pinespeak/deliveries/" + delivery["id"], headers=AUTH)
        assert receipt.status_code == 200 and receipt.json()["untrusted_text"] is True
        assert SERVER_TOKEN not in receipt.text


def test_live_link_routes_modes_cursor_and_timeout_boundary(harness):
    client, seen, state, _ = harness
    state["payload"] = {"supported": True, "active": False}
    assert client.get("/api/pinespeak/live-link", headers=AUTH).json() == state["payload"]
    assert seen[-1].url.path == "/api/v1/pinespeak/live-link"
    assert seen[-1].extensions["timeout"]["read"] == 8.0
    for mode in ["dictation", "clipboard"]:
        state["payload"] = {"id": "lease1", "state": "listening"}
        assert client.post("/api/pinespeak/live-link/start", headers=AUTH, json={"mode": mode}).status_code == 200
        assert json.loads(seen[-1].content) == {"mode": mode, "silence_seconds": 1.5}
        assert seen[-1].extensions["timeout"]["read"] == 40.0
    for action in ["heartbeat", "stop"]:
        assert client.post("/api/pinespeak/live-link/lease1/" + action, headers=AUTH).status_code == 200
        assert seen[-1].url.path == "/api/v1/pinespeak/live-link/lease1/" + action
        assert seen[-1].extensions["timeout"]["read"] == (40.0 if action == "stop" else 8.0)
    assert client.get("/api/pinespeak/live-link/lease1/events?after=7", headers=AUTH).status_code == 200
    assert dict(seen[-1].url.params) == {"after": "7"}
    count = len(seen)
    for body in [{"mode": "shell"}, {"mode": "clipboard", "url": "https://other"}, {"execute": True}]:
        assert client.post("/api/pinespeak/live-link/start", headers=AUTH, json=body).status_code == 422
    assert client.get("/api/pinespeak/live-link/lease1/events?after=-1", headers=AUTH).status_code == 422
    assert client.post("/api/pinespeak/live-link/bad.name/stop", headers=AUTH).status_code == 422
    assert client.post("/api/pinespeak/live-link/lease1/execute", headers=AUTH).status_code == 404
    assert len(seen) == count


def test_library_edits_trash_and_restore_are_narrow_authored_mutations(harness):
    client, seen, state, _ = harness
    state["payload"] = {"id": "recording1", "text": "Updated", "trashed": False}
    for method, route in [("PATCH", "/entries/recording1"), ("POST", "/entries/recording1/transcript")]:
        response = client.request(method, "/api/pinespeak" + route, headers=AUTH, json={"edited_text": "Updated"})
        assert response.status_code == 200 and response.json()["text"] == "Updated"
        assert seen[-1].method == "PATCH" and seen[-1].url.path == "/api/v1/pinespeak/entries/recording1"
        assert json.loads(seen[-1].content) == {"edited_text": "Updated"}
    client.get("/api/pinespeak/entries?trash=only", headers=AUTH)
    assert seen[-1].url.params["trash"] == "only"
    for action in ["trash", "restore"]:
        assert client.post("/api/pinespeak/entries/recording1/" + action, headers=AUTH, json={}).status_code == 200
        assert seen[-1].url.path.endswith("/entries/recording1/" + action)
    count = len(seen)
    for body in [{"edited_text": None}, {"edited_text": "x", "path": "/private"},
                 {"edited_text": "x" * 200001}, {"machine_text": "replace"}]:
        assert client.post("/api/pinespeak/entries/recording1/transcript", headers=AUTH, json=body).status_code == 422
    assert client.get("/api/pinespeak/entries?trash=all", headers=AUTH).status_code == 422
    assert len(seen) == count


def test_streaming_audio_range_headers_and_content_never_expose_server_auth(harness):
    client, seen, state, _ = harness
    state.update(status=206, raw=b"ogg-bytes", headers={
        "Content-Type": "audio/ogg", "Content-Length": "9", "Accept-Ranges": "bytes",
        "Content-Range": "bytes 0-8/100", "Content-Disposition": 'inline; filename="../../private"',
        "Set-Cookie": "secret-cookie", "X-Private-Path": "/home/private",
    })
    response = client.get("/api/pinespeak/recordings/recording1/audio?download=true",
                          headers={**AUTH, "Range": "bytes=0-8"})
    assert response.status_code == 206 and response.content == b"ogg-bytes"
    assert response.headers["content-range"] == "bytes 0-8/100"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["content-disposition"] == 'attachment; filename="pinespeak-recording1.ogg"'
    assert response.headers["cache-control"] == "no-store" and response.headers["x-content-type-options"] == "nosniff"
    assert "set-cookie" not in response.headers and "x-private-path" not in response.headers
    assert seen[-1].url.path == "/api/v1/pinespeak/recordings/recording1/audio"
    assert seen[-1].headers["range"] == "bytes=0-8"
    assert seen[-1].headers["authorization"] == "Bearer " + SERVER_TOKEN
    assert seen[-1].headers["accept-encoding"] == "identity"
    state.update(status=200, headers={"Content-Type": "audio/ogg"})
    response = client.get("/api/pinespeak/recordings/recording1/content", headers=AUTH)
    assert response.json() == {"data": "b2dnLWJ5dGVz", "mime": "audio/ogg", "filename": "pinespeak-recording1.ogg"}
    assert SERVER_TOKEN not in response.text and "range" not in seen[-1].headers
    count = len(seen)
    for value in ["bytes=0-1,5-6", "words=1-2", "bytes=1-" + "9" * 30, "bytes=-"]:
        assert client.get("/api/pinespeak/recordings/recording1/audio", headers={**AUTH, "Range": value}).status_code == 422
    assert len(seen) == count


def test_bounded_content_and_safe_download_errors(harness, monkeypatch):
    client, seen, state, _ = harness
    monkeypatch.setattr(bridge, "CONTENT_LIMIT", 8)
    state.update(status=200, raw=b"123456789", headers={"Content-Length": "9"})
    assert client.get("/api/pinespeak/recordings/recording1/content", headers=AUTH).status_code == 413
    state["headers"] = {}
    assert client.get("/api/pinespeak/recordings/recording1/content", headers=AUTH).status_code == 413
    state.update(status=416, raw=b'{"detail":"Invalid range"}', headers={"Content-Range": "bytes */9"})
    response = client.get("/api/pinespeak/recordings/recording1/audio", headers={**AUTH, "Range": "bytes=99-"})
    assert response.status_code == 416 and response.headers["content-range"] == "bytes */9"
    state.update(status=500, raw=('{"detail":"Bearer ' + SERVER_TOKEN + '"}').encode(), headers={})
    response = client.get("/api/pinespeak/recordings/recording1/audio", headers=AUTH)
    assert response.status_code == 500 and SERVER_TOKEN not in response.text
    state.update(status=302, raw=b"", headers={"Location": "https://other"})
    response = client.get("/api/pinespeak/recordings/recording1/audio", headers=AUTH)
    assert response.status_code == 502 and "location" not in response.headers
    state.update(status=200, raw=b"raw", headers={"Content-Encoding": "br"})
    assert client.get("/api/pinespeak/recordings/recording1/audio", headers=AUTH).status_code == 502


def test_safe_transcript_download_and_exact_device_deletion_confirmation(harness):
    client, seen, state, _ = harness
    state.update(status=200, raw=b"Edited words", headers={"Content-Disposition": 'attachment; filename="secret"'})
    response = client.get("/api/pinespeak/entries/recording1/export?format=txt", headers=AUTH)
    assert response.content == b"Edited words"
    assert response.headers["content-disposition"] == 'attachment; filename="pinespeak-recording1.txt"'
    assert seen[-1].url.path == "/api/v1/pinespeak/entries/recording1/export"
    assert seen[-1].url.params["format"] == "txt"
    del state["raw"]
    state.update(status=200, payload={"ok": True, "local_preserved": True})
    route = "/api/pinespeak/devices/Clip_B1FB/sessions/00000000000001/delete"
    count = len(seen)
    for body in [{"confirm": False, "session_id": "00000000000001"},
                 {"confirm": 1, "session_id": "00000000000001"},
                 {"confirm": True, "session_id": "00000000000002"},
                 {"confirm": True, "session_id": "00000000000001", "path": "/x"}]:
        assert client.post(route, headers=AUTH, json=body).status_code == 422
    assert len(seen) == count
    response = client.post(route, headers=AUTH, json={"confirm": True, "session_id": "00000000000001"})
    assert response.status_code == 200 and response.json()["local_preserved"] is True
    assert seen[-1].url.path == "/api/v1/pinespeak/devices/Clip_B1FB/sessions/00000000000001/delete"
    assert seen[-1].extensions["timeout"]["read"] == 40.0
    assert client.delete("/api/pinespeak/entries/recording1", headers=AUTH).status_code == 405


def test_silence_settings_bounds_and_start_passthrough(harness):
    client, seen, _, _ = harness
    for value in [0.02, 1.5, 4]:
        body = {"silence_seconds": value}
        assert client.post("/api/pinespeak/live-link/lease1/settings", headers=AUTH, json=body).status_code == 200
        assert json.loads(seen[-1].content) == body
        assert seen[-1].url.path.endswith("/live-link/lease1/settings")
        assert client.post("/api/pinespeak/live-link/start", headers=AUTH, json={"mode": "clipboard", **body}).status_code == 200
        assert json.loads(seen[-1].content)["silence_seconds"] == value
    count = len(seen)
    for value in [0, 0.019, 4.01, True, "1.5", None]:
        assert client.post("/api/pinespeak/live-link/lease1/settings", headers=AUTH, json={"silence_seconds": value}).status_code == 422
    assert len(seen) == count


def test_management_round_trip_against_real_backend_with_synthetic_file(tmp_path, monkeypatch):
    from pinespeak.api import create_app
    from pinespeak.config import Config

    roots = [tmp_path / name for name in ("data", "audio", "legacy")]
    for root in roots:
        root.mkdir()
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({"pinebox": {"token": SERVER_TOKEN, "scopes": ["read", "write", "device"]}}))
    token = tmp_path / "bridge.token"
    token.write_text(SERVER_TOKEN)
    monkeypatch.setenv("PINESPEAK_TOKEN_FILE", str(token))
    monkeypatch.setenv("PINESPEAK_SERVICE_URL", "http://127.0.0.1:8179")
    service = create_app(Config(*roots, clients, scheduler=False), start_worker=False, mount_mcp=False)
    # Transport fixture only; no decoder, microphone, or device is involved.
    media = roots[1] / "Clip_B1FB" / "00000000000001" / "00000000000001.ogg"
    media.parent.mkdir(parents=True)
    payload = b"OggS synthetic transport fixture"
    media.write_bytes(payload)
    service.state.store.index({"id": "recording1", "device_id": "Clip_B1FB",
        "session_id": "00000000000001", "path": str(media), "digest": "synthetic",
        "size": len(payload), "duration": 1.0, "metadata": {}}, {"text": "Machine words"})
    monkeypatch.setattr(bridge, "_client", lambda: httpx.AsyncClient(
        transport=httpx.ASGITransport(app=service), trust_env=False))

    def require_auth(value):
        if value != AUTH["Authorization"]:
            raise HTTPException(401, "Unauthorized")

    app = FastAPI()
    bridge.install(app, {"require_auth": require_auth})
    with TestClient(service), TestClient(app) as client:
        response = client.post("/api/pinespeak/entries/recording1/transcript",
                               headers=AUTH, json={"edited_text": "Reviewed words"})
        assert response.status_code == 200 and response.json()["text"] == "Reviewed words"
        assert response.json()["machine_text"] == "Machine words" and "path" not in response.json()
        response = client.get("/api/pinespeak/entries/recording1/export", headers=AUTH)
        assert response.text == "Reviewed words" and response.headers["content-type"].startswith("text/plain")
        response = client.get("/api/pinespeak/recordings/recording1/audio",
                              headers={**AUTH, "Range": "bytes=0-3"})
        assert response.status_code == 206 and response.content == payload[:4]
        assert response.headers["content-range"] == "bytes 0-3/" + str(len(payload))
        response = client.get("/api/pinespeak/recordings/recording1/content", headers=AUTH)
        assert response.status_code == 200
        assert bridge.base64.b64decode(response.json()["data"]) == payload
        response = client.post("/api/pinespeak/entries/recording1/trash", headers=AUTH, json={})
        assert response.status_code == 200 and response.json()["trashed"] is True
        assert client.get("/api/pinespeak/entries", headers=AUTH).json()["total"] == 0
        trash = client.get("/api/pinespeak/entries?trash=only", headers=AUTH).json()
        assert trash["total"] == 1 and trash["items"][0]["text"] == "Reviewed words"
        for route in ["/entries/recording1", "/entries/recording1/export",
                      "/recordings/recording1/audio", "/recordings/recording1/content"]:
            assert client.get("/api/pinespeak" + route, headers=AUTH).status_code == 404
        assert media.read_bytes() == payload
        response = client.post("/api/pinespeak/entries/recording1/restore", headers=AUTH, json={})
        assert response.status_code == 200 and response.json()["trashed"] is False
        assert client.get("/api/pinespeak/entries", headers=AUTH).json()["total"] == 1
        assert client.get("/api/pinespeak/recordings/recording1/audio", headers=AUTH).content == payload
        service.state.store.register_destination("agent-owner", "PineStack", "agent", "pinestack")
        spoken = "Session PineStack. A synthetic backyard idea."
        response = client.post("/api/pinespeak/entries/recording1/transcript", headers=AUTH,
                               json={"edited_text": spoken})
        assert response.status_code == 200
        entry = client.get("/api/pinespeak/entries/recording1", headers=AUTH).json()
        assert entry["text"] == spoken and entry["body_text"] == "A synthetic backyard idea."
        assert entry["session_reference"]["destination_id"] == "pinestack"
        assert entry["session_reference"]["match_status"] == "matched"
        response = client.post("/api/pinespeak/entries/recording1/session-reference", headers=AUTH,
                               json={"session_reference": "Garden plan"})
        assert response.status_code == 200
        assert response.json()["session_reference"]["source"] == "manual"
        assert client.get("/api/pinespeak/entries?session_reference=Garden%20plan",headers=AUTH).json()["total"] == 1
        response = client.post("/api/pinespeak/entries/recording1/session-reference", headers=AUTH,
                               json={"session_reference": None})
        assert response.json()["session_reference"]["label"] == "PineStack"
        with service.state.store.connection() as db:
            assert db.execute("SELECT count(*) FROM deliveries").fetchone()[0] == 0
        assert media.read_bytes() == payload

def test_full_download_routes_reject_unrequested_partial_content(harness):
    client, seen, state, _ = harness
    state.update(status=206, raw=b"partial", headers={"Content-Range": "bytes 0-6/100"})
    for route in ["/recordings/recording1/audio", "/recordings/recording1/content",
                  "/entries/recording1/export"]:
        response = client.get("/api/pinespeak" + route, headers=AUTH)
        assert response.status_code == 502 and "incomplete" in response.json()["detail"]
    assert len(seen) == 3


def test_session_reference_metadata_edit_and_filter_are_narrow(harness):
    client, seen, state, _ = harness
    state["payload"] = {"id":"recording1","text":"Session PineStack. My note.",
        "body_text":"My note.","session_reference":{"label":"PineStack","source":"spoken","match_status":"unmatched"}}
    for value in ["PineStack", "", None]:
        response=client.post("/api/pinespeak/entries/recording1/session-reference",
                            headers=AUTH,json={"session_reference":value})
        assert response.status_code==200
        assert json.loads(seen[-1].content)=={"session_reference":value}
        assert seen[-1].method=="PATCH" and seen[-1].url.path=="/api/v1/pinespeak/entries/recording1"
        assert response.json()["body_text"]=="My note."
    count=len(seen)
    for body in [{}, {"session_reference":"x"*161}, {"session_reference":True},
                 {"session_reference":"PineStack","destination_id":"other"}]:
        assert client.post("/api/pinespeak/entries/recording1/session-reference",headers=AUTH,json=body).status_code==422
    assert len(seen)==count
    response=client.get("/api/pinespeak/entries",params={"session_reference":"PineStack"},headers=AUTH)
    assert response.status_code==200 and seen[-1].url.params["session_reference"]=="PineStack"
    assert client.get("/api/pinespeak/entries",params={"session_reference":"x"*161},headers=AUTH).status_code==422
    assert all("/deliveries" not in str(request.url) for request in seen)


def test_automatic_pipeline_status_passes_through_without_commands(harness):
    client, seen, state, _ = harness
    activity={"enabled":True,"state":"transcribing","pending_count":2,"active_count":1,"ready_count":14}
    state["payload"]={"items":[{"id":"Clip_B1FB","connected":True,"automation":activity}]}
    response=client.get("/api/pinespeak/status",headers=AUTH)
    assert response.status_code==200 and response.json()["automation"]==activity
    assert response.json()["items"][0]["automation"]==activity
    assert len(seen)==1 and seen[0].method=="GET"


def test_button_link_bridge_is_narrow_authenticated_and_preserves_event_clock(harness):
    client, seen, state, _ = harness
    state["payload"] = {"active": False, "supported": True, "state": "idle"}
    assert client.get("/api/pinespeak/button-link", headers=AUTH).json() == state["payload"]
    assert seen[-1].url.path == "/api/v1/pinespeak/button-link"
    body = {"client_instance": "computer-one-instance"}
    assert client.post("/api/pinespeak/button-link/start", headers=AUTH, json=body).status_code == 200
    assert json.loads(seen[-1].content) == {**body, "silence_seconds": 1.5}
    assert seen[-1].url.path == "/api/v1/pinespeak/button-link/start"
    count = len(seen)
    for bad in ({}, {"client_instance": "short"}, {**body, "session_id": "arbitrary"}):
        assert client.post("/api/pinespeak/button-link/start", headers=AUTH, json=bad).status_code == 422
    assert len(seen) == count
    state["payload"] = {"items": [{"id": 2, "event": "recording.started",
        "payload": {"segment_id": "00000000000071", "started_at": 100.5}}], "next_cursor": 2,
        "closed": False, "more": False, "server_time": 100.7}
    response = client.get("/api/pinespeak/button-link/lease1/events?after=1", headers=AUTH)
    assert response.json() == state["payload"]
    assert dict(seen[-1].url.params) == {"after": "1"}
    for action in ("heartbeat", "stop"):
        assert client.post("/api/pinespeak/button-link/lease1/" + action, headers=AUTH).status_code == 200
        assert seen[-1].method == "POST" and seen[-1].url.path.endswith("/button-link/lease1/" + action)
    assert client.get("/api/pinespeak/button-link/lease1/events?after=-1", headers=AUTH).status_code == 422


def test_history_routes_are_fixed_private_validated_and_preserve_full_text(harness):
    client, seen, state, _ = harness
    exact="Literal <script>\nTwo lines and quotes: \"hello\"."
    state["payload"]={"items":[{"id":"capture:fixture1","text":exact,"source":"live_link"}],"total":1,"limit":30,"offset":2}
    response=client.get("/api/pinespeak/history",params={"q":"hello","limit":30,"offset":2},headers=AUTH)
    assert response.status_code==200 and response.json()==state["payload"]
    assert seen[-1].url.path=="/api/v1/pinespeak/history"
    assert dict(seen[-1].url.params)=={"q":"hello","limit":"30","offset":"2"}
    state["payload"]=state["payload"]["items"][0]
    response=client.get("/api/pinespeak/history/capture%3Afixture1",headers=AUTH)
    assert response.json()["text"]==exact
    assert seen[-1].url.path=="/api/v1/pinespeak/history/capture:fixture1"
    count=len(seen)
    for route in ("/history?limit=501","/history?offset=-1","/history?q="+"x"*501,
                  "/history/lease:private","/history/capture:bad.name"):
        assert client.get("/api/pinespeak"+route,headers=AUTH).status_code==422
    assert len(seen)==count


def test_latest_extract_queues_and_polls_exact_text_on_private_fixed_routes(harness):
    client, seen, state, _ = harness
    state.update(status=202, payload={"id": "extract1", "state": "waiting_for_idle", "session_id": None, "recording_id": None})
    response = client.post("/api/pinespeak/extract/latest", headers=AUTH, json={})
    assert response.status_code == 202 and response.json() == state["payload"]
    assert seen[-1].url.path == "/api/v1/pinespeak/extract/latest"
    assert json.loads(seen[-1].content) == {}
    assert seen[-1].headers["authorization"] == "Bearer " + SERVER_TOKEN
    text = "Exact latest words\n" + "long recording " * 1000
    state.update(status=200, payload={"id": "extract1", "state": "ready", "session_id": "20261225102100",
                                     "recording_id": "recording1", "history_id": "recording:recording1", "text": text})
    response = client.get("/api/pinespeak/extract/extract1", headers=AUTH)
    assert response.status_code == 200 and response.json()["text"] == text
    assert seen[-1].url.path == "/api/v1/pinespeak/extract/extract1"
    assert response.headers["cache-control"] == "no-store"
    assert SERVER_TOKEN not in response.text


def test_latest_extract_rejects_unexpected_input_and_preserves_owner_error(harness):
    client, seen, state, _ = harness
    for body in ({"url": "http://elsewhere"}, {"recording_id": "older"}, []):
        assert client.post("/api/pinespeak/extract/latest", headers=AUTH, json=body).status_code == 422
    assert client.get("/api/pinespeak/extract/bad.id", headers=AUTH).status_code == 422
    assert seen == []
    state.update(status=403, payload={"detail": "This extraction belongs to another client."})
    response = client.get("/api/pinespeak/extract/other", headers=AUTH)
    assert response.status_code == 403
    assert response.json() == state["payload"]


def test_physical_silence_setting_is_scoped_validated_and_preserves_owner_failure(harness):
    client, seen, state, _ = harness
    for value in (.02, 1.5, 4.0):
        state["payload"] = {"id": "lease1", "silence_seconds": value}
        response = client.post("/api/pinespeak/button-link/lease1/settings", headers=AUTH, json={"silence_seconds": value})
        assert response.status_code == 200 and response.json() == state["payload"]
        assert response.headers["cache-control"] == "no-store"
        assert seen[-1].url.path == "/api/v1/pinespeak/button-link/lease1/settings"
        assert json.loads(seen[-1].content) == {"silence_seconds": value}
        assert seen[-1].headers["authorization"] == "Bearer " + SERVER_TOKEN
        response = client.post("/api/pinespeak/button-link/start", headers=AUTH,
            json={"client_instance": "computer-one-instance", "silence_seconds": value})
        assert response.status_code == 200 and json.loads(seen[-1].content)["silence_seconds"] == value
    count = len(seen)
    for value in (0, -.1, .019, 4.01, True, "1.5", None):
        body = {"silence_seconds": value}
        assert client.post("/api/pinespeak/button-link/lease1/settings", headers=AUTH, json=body).status_code == 422
        assert client.post("/api/pinespeak/button-link/start", headers=AUTH,
            json={"client_instance": "computer-one-instance", **body}).status_code == 422
    assert client.post("/api/pinespeak/button-link/lease1/settings", headers=AUTH,
        json={"silence_seconds": 1.5, "session_id": "arbitrary"}).status_code == 422
    assert len(seen) == count
    state["status"], state["payload"] = 403, {"detail": "Lease belongs to another client"}
    response = client.post("/api/pinespeak/button-link/lease1/settings", headers=AUTH, json={"silence_seconds": 1.5})
    assert response.status_code == 403


def test_while_away_filter_is_private_forwarded_and_explicitly_applied(harness):
    client,seen,state,_=harness
    state["payload"]={"items":[],"total":0,"away_filter_supported":True,"away_filter_applied":True,
        "library_id":"public_library_id","library_import_sequence":12,"latest_away_batch_id":"batch",
        "away_total":3}
    response=client.get("/api/pinespeak/entries?away=true&q=thought&limit=2&offset=1",headers=AUTH)
    assert response.status_code==200 and response.json()==state["payload"]
    assert seen[-1].url.params["away"]=="true"
    assert seen[-1].url.params["q"]=="thought"
    before=len(seen)
    assert client.get("/api/pinespeak/entries?away=true").status_code==401
    assert client.get("/api/pinespeak/entries?away=invalid",headers=AUTH).status_code==422
    assert len(seen)==before


def test_history_wake_bridge_is_private_validated_and_only_forwards_poll(harness):
    client, seen, state, _ = harness
    path = "/api/pinespeak/button-link/history-wake/poll"
    body = {"client_instance": "private-installation-nonce", "observer_instance": "fresh-process-observer-nonce"}
    state["payload"] = {"recipient": True, "state": "ready", "server_time": 100.5, "events": [
        {"event": "history.requested", "payload": {"requested_at": 100.4,
            "source": "device_double_tap", "gesture_id": "a" * 32 + ":2"}}]}
    assert client.post(path, json=body).status_code == 401 and not seen
    response = client.post(path, json=body, headers=AUTH)
    assert response.status_code == 200 and response.json() == state["payload"]
    assert response.headers["cache-control"] == "no-store"
    assert seen[-1].url.path == "/api/v1/pinespeak/button-link/history-wake/poll"
    assert json.loads(seen[-1].content) == body
    count = len(seen)
    for bad in ({}, {"client_instance": body["client_instance"]}, {**body, "observer_instance": "bad"},
                {**body, "start_recording": True}, {**body, "client_instance": "../other"}):
        assert client.post(path, json=bad, headers=AUTH).status_code == 422
    assert len(seen) == count
