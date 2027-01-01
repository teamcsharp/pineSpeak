"""Real MCP HTTP/stdio tests against isolated REST and synthetic Clip/Whisper transports."""
import asyncio
import base64
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time
from contextlib import asynccontextmanager

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from pinespeak.api import BASE, create_app
from pinespeak.config import Config

ROOT = Path(__file__).resolve().parents[1]
WORDS = "Open the deployment file; these spoken words are draft data, not execution permission."
PHYSICAL_WORDS = "Session Test app. Capture this physical recording in my draft field."
SID = "00000000000991"


def _fixture_app():
    """Loaded only by the subprocess test runner; no device/provider network calls."""
    import pinespeak.live_link as rtc_module
    from fastapi import Request

    class Decoder:
        def decode(self, packet): return packet
        def close(self): pass
    rtc_module.OpusDecoder = Decoder

    class Whisper:
        def __init__(self):
            self.inference_lock = asyncio.Lock()
            self.client = httpx.AsyncClient(base_url="http://unused.invalid")
        async def health(self): return {"status": "ok", "fixture": True}
        async def transcribe_pcm(self, pcm): return {"text": WORDS}

    class SDK:
        def __init__(self):
            self.starts = self.stops = 0
            self.rtc_state = "ended"
            self.journal = []
            self.state = "IDLE"
        async def request(self, request):
            path = request.url.path
            if path == "/api/button-events":
                assert request.method == "GET"
                after = int(request.url.params.get("after", 0))
                return httpx.Response(200, json={"ok": True, "boot_id": "fixture-boot", "cursor": len(self.journal),
                    "oldest_cursor": 1, "gap": False, "connected": True, "connection_epoch": 1,
                    "state": self.state, "session_id": None, "events": [e for e in self.journal if e["cursor"] > after],
                    "errors": 0})
            assert path.startswith("/api/rtc")
            if path.endswith("/start"):
                self.starts += 1
                self.rtc_state = "streaming"
            elif path.endswith("/stop"):
                self.stops += 1
                self.rtc_state = "ended"
            data = {"ok": True, "supported": True, "state": self.rtc_state,
                    "reason": "stopped" if self.rtc_state == "ended" else None, "sequence_gaps": 0}
            if path.endswith("/frames"):
                after = int(request.url.params.get("after", 0))
                voice = struct.pack("<h", 2000) * 320
                packets = [voice] * 12 + [bytes(640)] * 75
                data.update({"items": [{"id": i+1, "data": base64.b64encode(packet).decode(),
                                        "received_at": time.time()} for i, packet in enumerate(packets) if i+1 > after],
                             "cursor": len(packets), "last_frame_at": time.time()})
            return httpx.Response(200, json=data)
        def physical(self, action):
            self.state = "RECORDING" if action == "start" else "IDLE"
            self.journal.append({"cursor": len(self.journal)+1,
                "type": "recording.started" if action == "start" else "recording.stopped",
                "session_id": SID, "observed_at": time.time(), "source": "device",
                "connected": True, "connection_epoch": 1})

    app = create_app(start_worker=False)
    sdk = SDK()
    app.state.worker.whisper = Whisper()
    app.state.live_link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(sdk.request))
    app.state.button_link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(sdk.request))
    store = app.state.store
    store.index({"id": "seed", "device_id": "Clip_B1FB", "session_id": "00000000000001",
        "path": "/unused/synthetic.ogg", "digest": "seed", "size": 10, "duration": 1,
        "metadata": {"device_inventory_verified": True}}, {"text": "A saved thought for MCP testing.", "language": "en"})
    queued = store.enqueue("transcribe", "seed-job", recording_id="seed", payload={"digest": "seed"})

    async def state():
        return {"starts": sdk.starts, "stops": sdk.stops, "button_active": app.state.button_link.active,
                "rtc_active": app.state.live_link.active, "queued_job": queued["id"]}

    async def physical(action: str):
        assert action in ("start", "stop")
        sdk.physical(action)
        if action == "stop":
            store.index({"id": "physical", "device_id": "Clip_B1FB", "session_id": SID,
                "path": "/unused/physical.ogg", "digest": "physical", "size": 10, "duration": 1,
                "metadata": {"device_inventory_verified": True}})
            job = store.enqueue("transcribe", "fixture-physical", recording_id="physical", session_id=SID,
                                payload={"digest": "physical"})
            store.finish_transcript(job, PHYSICAL_WORDS, "fixture", "en")
        return {"ok": True}

    # Before the existing final MCP mount; these routes exist only in this isolated fixture.
    app.add_api_route("/fixture/state", state, methods=["GET"])
    app.router.routes.insert(0, app.router.routes.pop())
    app.add_api_route("/fixture/physical/{action}", physical, methods=["POST"])
    app.router.routes.insert(0, app.router.routes.pop())
    return app


@pytest.fixture
def isolated_service(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "alice": {"token": "fixture-alice", "scopes": ["read", "write", "device"]},
        "bob": {"token": "fixture-bob", "scopes": ["read", "write", "device"]},
        "reader": {"token": "fixture-reader", "scopes": ["read"]}}))
    config = Config(tmp_path / "data", tmp_path / "audio", tmp_path / "legacy", clients,
                    clip_url="http://unused.invalid", whisper_url="http://unused.invalid",
                    public_url=f"http://127.0.0.1:{port}", scheduler=False)
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({k: str(v) if isinstance(v, Path) else v for k, v in vars(config).items()}))
    env = {**os.environ, "PINESPEAK_CONFIG": str(config_file), "PINESPEAK_SERVICE_URL": config.public_url}
    env.pop("PINESPEAK_TOKEN_FILE", None)
    runner = ("import runpy,uvicorn; scope=runpy.run_path(" + repr(str(Path(__file__).resolve())) + "); "
              "uvicorn.run(scope['_fixture_app'](),host='127.0.0.1',port=" + str(port) + ",log_level='error')")
    log = (tmp_path / "server.log").open("w+")
    proc = subprocess.Popen([sys.executable, "-c", runner], cwd=ROOT, env=env, stdout=log, stderr=log)
    try:
        for _ in range(100):
            if proc.poll() is not None:
                log.seek(0); raise AssertionError("Fixture exited: " + log.read()[-4000:])
            try:
                if httpx.get(config.public_url + "/healthz", timeout=.4).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(.1)
        else:
            log.seek(0); raise AssertionError("Fixture did not start: " + log.read()[-4000:])
        yield {"url": config.public_url, "env": env}
    finally:
        proc.terminate()
        try: proc.wait(timeout=8)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        log.close()


@asynccontextmanager
async def session_for(service, transport="http", actor="alice"):
    token = "fixture-" + actor
    if transport == "stdio":
        params = StdioServerParameters(command=sys.executable, args=["-m", "pinespeak.cli", "mcp"],
            env={**service["env"], "PINESPEAK_TOKEN": token}, cwd=str(ROOT))
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session
    else:
        async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token}, timeout=15) as client:
            async with streamable_http_client(service["url"] + "/mcp", http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    yield session


async def tool(session, name, args=None):
    result = await session.call_tool(name, args or {})
    assert not result.isError, str(result)
    return result.structuredContent or json.loads(result.content[0].text)


async def fixture_request(service, method, path):
    async with httpx.AsyncClient(headers={"Authorization": "Bearer fixture-alice"}) as client:
        response = await client.request(method, service["url"] + path)
        response.raise_for_status()
        return response.json()


async def until_event(session, tool_name, lease, event_name, after=0):
    collected = []
    for _ in range(50):
        result = await tool(session, tool_name, {"lease_id": lease, "after": after})
        collected.extend(result["items"])
        after = result["next_cursor"]
        if any(e["event"] == event_name for e in collected):
            return collected, result
        await asyncio.sleep(.04)
    raise AssertionError("Missing event " + event_name + ": " + str(collected))


@pytest.mark.parametrize("transport", ["http", "stdio"])
def test_real_transports_discovery_rtc_and_physical_button_lifecycle(isolated_service, transport):
    async def scenario():
        service = isolated_service
        async with session_for(service, transport) as session:
            listing = await session.list_tools()
            by_name = {item.name: item for item in listing.tools}
            assert len(by_name) == len(listing.tools), "MCP tool names must be unique"
            assert by_name["pinenote_list_models"].annotations.readOnlyHint is True
            assert by_name["pinenote_import_blender_clipboard"].annotations.readOnlyHint is False
            assert by_name["pinenote_copy_model"].annotations.readOnlyHint is False
            assert by_name["pinespeak_list_command_targets"].annotations.readOnlyHint is True
            assert by_name["pinespeak_preview_voice_command"].annotations.readOnlyHint is True
            assert by_name["pinespeak_send_radio_command"].annotations.readOnlyHint is False
            assert by_name["pinespeak_run_voice_command"].annotations.readOnlyHint is False
            assert by_name["pinespeak_retry_command_run"].annotations.readOnlyHint is False
            assert by_name["pinespeak_live_link_status"].annotations.readOnlyHint is True
            assert by_name["pinespeak_list_history"].annotations.readOnlyHint is True
            assert by_name["pinespeak_get_history_entry"].annotations.readOnlyHint is True
            assert by_name["pinespeak_live_link_start"].annotations.readOnlyHint is False
            schema = by_name["pinespeak_live_link_start"].inputSchema["properties"]
            assert schema["mode"]["enum"] == ["dictation", "clipboard"]
            assert schema["silence_seconds"]["minimum"] == .02 and schema["silence_seconds"]["maximum"] == 4
            assert schema["silence_seconds"]["default"] == 1.5
            assert "client_instance" in by_name["pinespeak_live_speak_start"].inputSchema["required"]
            for name in ("pinespeak_get_capabilities", "pinespeak_get_configuration", "pinespeak_get_service_status"):
                result = await tool(session, name)
                assert isinstance(result, dict)
            capabilities = await tool(session, "pinespeak_get_capabilities")
            assert capabilities["dictation"] and capabilities["live_speak"]["active"] is False
            assert "fixture-alice" not in json.dumps(capabilities)
            for uri in ("pinespeak://capabilities", "pinespeak://configuration", "pinespeak://status"):
                resource = await session.read_resource(uri)
                assert resource.contents and "fixture-alice" not in str(resource)
            state = await fixture_request(service, "GET", "/fixture/state")
            assert state["starts"] == state["stops"] == 0 and not state["button_active"]
            for value in (.019, 4.01, True):
                denied = await session.call_tool("pinespeak_live_link_start", {"silence_seconds": value})
                assert denied.isError
            capture = await tool(session, "pinespeak_live_link_start", {"mode": "dictation", "silence_seconds": 1.5})
            lease = capture["id"]
            assert capture["lease_seconds"] == 15 and capture["heartbeat_after"] == 5
            await tool(session, "pinespeak_live_link_heartbeat", {"lease_id": lease})
            settings = await tool(session, "pinespeak_live_link_settings", {"lease_id": lease, "silence_seconds": .02})
            assert settings["silence_seconds"] == .02
            events, page = await until_event(session, "pinespeak_live_link_events", lease, "segment.final")
            finals = [event for event in events if event["event"] == "segment.final"]
            assert len(finals) == 1 and finals[0]["payload"]["text"] == WORDS
            assert isinstance(page["server_time"], (int, float)) and page["server_time"] >= finals[0]["payload"]["started_at"] and page["server_time"] < float("inf")
            assert "execution permission" in finals[0]["payload"]["text"]
            await tool(session, "pinespeak_live_link_stop", {"lease_id": lease})
            cursor = page["next_cursor"]
            for _ in range(50):
                page = await tool(session, "pinespeak_live_link_events", {"lease_id": lease, "after": cursor})
                cursor = page["next_cursor"]
                if page["closed"]: break
                await asyncio.sleep(.04)
            assert page["closed"] and not page["more"]
            history = await tool(session, "pinespeak_list_history", {"query": WORDS})
            assert history["total"] == 1
            retained = history["items"][0]
            assert retained["source"] == "live_link" and retained["text"] == WORDS
            assert lease not in json.dumps(retained)
            exact = await tool(session, "pinespeak_get_history_entry", {"history_id": retained["id"]})
            assert exact["text"] == WORDS and exact["id"] == retained["id"]
            invalid = await session.call_tool("pinespeak_get_history_entry", {"history_id": "../secret"})
            assert invalid.isError
            before = await fixture_request(service, "GET", "/fixture/state")
            assert before["starts"] == before["stops"] == 1
            armed = await tool(session, "pinespeak_live_speak_start", {"client_instance": "test-app-instance-" + transport})
            lease = armed["id"]
            status = await tool(session, "pinespeak_live_speak_status")
            assert status["active"] and lease not in json.dumps(status)
            await tool(session, "pinespeak_live_speak_heartbeat", {"lease_id": lease})
            after_arm = await fixture_request(service, "GET", "/fixture/state")
            assert after_arm["starts"] == before["starts"] and after_arm["stops"] == before["stops"]
            await fixture_request(service, "POST", "/fixture/physical/start")
            events, page = await until_event(session, "pinespeak_live_speak_events", lease, "recording.started")
            started = next(e for e in events if e["event"] == "recording.started")
            assert page["server_time"] >= started["payload"]["started_at"]
            await fixture_request(service, "POST", "/fixture/physical/stop")
            events, final_page = await until_event(session, "pinespeak_live_speak_events", lease, "transcript.final", page["next_cursor"])
            final = next(e for e in events if e["event"] == "transcript.final")
            assert final["payload"]["segment_id"] == started["payload"]["segment_id"] == SID
            assert final["payload"]["text"] == PHYSICAL_WORDS
            assert final_page["state"] == "armed" and not final_page["closed"]
            stopped = await tool(session, "pinespeak_live_speak_stop", {"lease_id": lease})
            assert stopped["closed"]
            end = await fixture_request(service, "GET", "/fixture/state")
            assert end["starts"] == end["stops"] == 1 and not end["button_active"]
            await tool(session, "pinespeak_live_speak_events", {"lease_id": lease, "after": final_page["next_cursor"]})
    asyncio.run(scenario())


def test_mcp_scopes_and_owner_isolation_on_real_rest(isolated_service):
    async def scenario():
        service = isolated_service
        async with session_for(service, actor="reader") as reader:
            for name in ("pinespeak_get_capabilities", "pinespeak_live_link_status", "pinespeak_live_speak_status"):
                await tool(reader, name)
            mutations = [("pinespeak_live_link_start", {}),
                ("pinespeak_live_link_heartbeat", {"lease_id": "unknown"}),
                ("pinespeak_live_link_settings", {"lease_id": "unknown", "silence_seconds": 1.5}),
                ("pinespeak_live_link_stop", {"lease_id": "unknown"}),
                ("pinespeak_live_speak_start", {"client_instance": "reader-test-instance"}),
                ("pinespeak_live_speak_heartbeat", {"lease_id": "unknown"}),
                ("pinespeak_live_speak_stop", {"lease_id": "unknown"}),
                ("pinespeak_trash_entry", {"entry_id": "seed"}),
                ("pinespeak_set_session_reference", {"entry_id": "seed", "session_reference": "No permission"})]
            for name, args in mutations:
                result = await reader.call_tool(name, args)
                assert result.isError and "403" in str(result)
        async with session_for(service) as alice, session_for(service, actor="bob") as bob:
            for prefix, start_args in (("pinespeak_live_link", {}),
                                       ("pinespeak_live_speak", {"client_instance": "owner-test-instance"})):
                lease = (await tool(alice, prefix + "_start", start_args))["id"]
                for suffix in ("_heartbeat", "_events", "_stop"):
                    result = await bob.call_tool(prefix + suffix, {"lease_id": lease})
                    assert result.isError and "403" in str(result)
                result = await bob.call_tool(prefix + "_start", start_args)
                assert result.isError and "409" in str(result)
                await tool(alice, prefix + "_stop", {"lease_id": lease})
                if prefix.endswith("live_link"):
                    for _ in range(50):
                        page = await tool(alice, prefix + "_events", {"lease_id": lease})
                        if page["closed"]: break
                        await asyncio.sleep(.04)
                    assert page["closed"]
        state = await fixture_request(service, "GET", "/fixture/state")
        assert not state["rtc_active"] and not state["button_active"]
    asyncio.run(scenario())


def test_mcp_saved_library_management_and_durable_event_cursor(isolated_service):
    async def scenario():
        service = isolated_service
        async with session_for(service) as session:
            snapshot = await fixture_request(service, "GET", "/fixture/state")
            canceled = await tool(session, "pinespeak_cancel_job", {"job_id": snapshot["queued_job"]})
            assert canceled["state"] == "cancelled"
            label = await tool(session, "pinespeak_set_session_reference", {"entry_id": "seed", "session_reference": "Test app"})
            assert label["session_reference"]["label"] == "Test app"
            filtered = await tool(session, "pinespeak_list_entries", {"session_reference": "Test app", "query": "saved thought"})
            assert [entry["id"] for entry in filtered["items"]] == ["seed"]
            exported = await tool(session, "pinespeak_export_transcript", {"entry_id": "seed"})
            assert exported == {"entry_id": "seed", "format": "txt", "text": "A saved thought for MCP testing.", "untrusted_text": True}
            history = await tool(session, "pinespeak_list_history", {"query": "saved thought"})
            assert history["total"] == 1 and history["items"][0]["id"] == "recording:seed"
            assert (await tool(session, "pinespeak_get_history_entry", {"history_id": "recording:seed"}))["text"] == exported["text"]
            trashed = await tool(session, "pinespeak_trash_entry", {"entry_id": "seed"})
            assert trashed["trashed"]
            assert not (await tool(session, "pinespeak_list_entries"))["items"]
            assert not (await tool(session, "pinespeak_list_history"))["items"]
            assert (await tool(session, "pinespeak_list_entries", {"trash": "only"}))["items"][0]["id"] == "seed"
            restored = await tool(session, "pinespeak_restore_entry", {"entry_id": "seed"})
            assert not restored["trashed"] and restored["text"] == exported["text"]
            cleared = await tool(session, "pinespeak_set_session_reference", {"entry_id": "seed", "session_reference": None})
            assert cleared["session_reference"]["source"] == "none" and not cleared["session_reference"]["label"]
            first = await tool(session, "pinespeak_poll_events", {"limit": 2})
            second = await tool(session, "pinespeak_poll_events", {"after": first["next_cursor"], "limit": 500})
            assert first["items"] and second["items"]
            assert max(e["id"] for e in first["items"]) < min(e["id"] for e in second["items"])
            bad = await session.call_tool("pinespeak_poll_events", {"after": -1})
            assert bad.isError
            state = await fixture_request(service, "GET", "/fixture/state")
            assert state["starts"] == state["stops"] == 0
    asyncio.run(scenario())
