"""Physical-button routing tests use synthetic journals and temporary SQLite only."""
import asyncio
import json
import time
from types import SimpleNamespace
import httpx
import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE, create_app
from pinespeak.button_link import ButtonLink
from pinespeak.config import Config
from pinespeak.live_link import LiveError, LiveLink
from pinespeak.store import Store

SID = "00000000000071"
SID2 = "00000000000072"


class Journal:
    def __init__(self):
        self.events = []
        self.boot_id = "fixture-boot"
        self.connection_epoch = 1
        self.connected = True
        self.state = "IDLE"
        self.gap = False
        self.errors = 0
        self.page = 200
        self.calls = []
        self.block = None
        self.unavailable = False

    def add(self, kind, sid=SID, source="device", at=None):
        self.events.append({"cursor": len(self.events)+1, "type": kind,
            "session_id": sid, "observed_at": time.time() if at is None else at,
            "connected": self.connected, "connection_epoch": self.connection_epoch, "source": source})

    async def __call__(self, request):
        self.calls.append((request.method, request.url.path))
        assert request.method == "GET" and request.url.path == "/api/button-events"
        if self.unavailable:
            return httpx.Response(503,json={"ok":False,"error":"fixture unavailable"})
        if self.block:
            await self.block.wait()
        after = int(request.url.params.get("after", 0))
        return httpx.Response(200, json={"ok": True, "boot_id": self.boot_id,
            "cursor": len(self.events), "oldest_cursor": 1, "gap": self.gap, "errors": self.errors,
            "connected": self.connected, "state": self.state, "connection_epoch": self.connection_epoch,
            "events": [e for e in self.events if e["cursor"] > after][:self.page]})


async def fixture(tmp_path):
    store = Store(tmp_path / "fixture.sqlite3")
    worker = SimpleNamespace(config=SimpleNamespace(clip_url="http://fixture"), store=store,
        operation=asyncio.Lock(), whisper=SimpleNamespace(inference_lock=asyncio.Lock()), next_poll=5)
    live = LiveLink(worker)
    worker.live_link = live
    link = ButtonLink(worker, live)
    worker.button_link = link
    await link.client.aclose()
    journal = Journal()
    link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(journal))
    async def wait_only(s):
        await asyncio.Event().wait()
    link.run = wait_only  # deterministic individual polls, not timing-dependent sleeps
    return link, live, journal, store


def complete(store, sid=SID, text="Words from this physical recording"):
    rid = "r" + sid
    if not store.get(rid):
        store.index({"id": rid, "device_id": "Clip_B1FB", "session_id": sid,
            "path": "/unused/synthetic.ogg", "digest": "synthetic", "size": 10,
            "duration": 1, "metadata": {"device_inventory_verified": True}})
    job = store.enqueue("transcribe", "fixture:" + sid + ":" + str(time.time_ns()),
                        recording_id=rid, session_id=sid, payload={"digest": "synthetic"})
    store.finish_transcript(job, text, "fixture", "en")
    return rid


def finals(link, lease):
    return [e for e in link.events(lease, "pinebox", 0)["items"] if e["event"] == "transcript.final"]


def test_physical_start_stop_matches_only_new_session_and_remains_armed(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            journal.add("recording.started", SID2)
            complete(store, SID2, "Historical recording")
            start = await link.start("pinebox", "computer-one-instance")
            assert start["state"] == "armed" and not link.worker.operation.locked()
            assert not link.worker.whisper.inference_lock.locked()
            journal.add("recording.started")
            await link.poll(link.current)
            events = link.events(start["id"], "pinebox", 0)
            began = [e for e in events["items"] if e["event"] == "recording.started"]
            assert len(began) == 1 and began[0]["payload"]["started_at"] == journal.events[-1]["observed_at"]
            assert events["server_time"] >= began[0]["payload"]["started_at"]
            assert link.current["state"] == "recording" and not finals(link, start["id"])
            journal.add("recording.stopped")
            await link.poll(link.current)
            assert link.current["state"] == "processing" and link.worker.next_poll == 0
            assert store.jobs()["items"][0]["kind"] == "discover"
            complete(store)
            await link.poll(link.current)
            result = finals(link, start["id"])
            assert len(result) == 1 and result[0]["payload"]["segment_id"] == SID
            assert result[0]["payload"]["text"] == "Words from this physical recording"
            assert link.current["state"] == "armed" and link.active
            complete(store, SID, "Revised transcript must not insert again")
            journal.add("recording.started")
            journal.add("recording.stopped")
            await link.poll(link.current)
            assert len(finals(link, start["id"])) == 1
            assert all(method == "GET" for method, _ in journal.calls)
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_arm_rejects_second_computer_and_rtc_without_leaking_lease(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            first = await link.start("pinebox", "computer-one-instance")
            with pytest.raises(LiveError, match="already enabled"):
                await link.start("pinebox", "computer-two-instance")
            status = await link.capabilities()
            assert status["active"] and first["id"] not in json.dumps(status)
            assert "client_instance" not in status and "id" not in status
            with pytest.raises(KeyError): link.heartbeat("unknown", "pinebox")
            with pytest.raises(PermissionError): link.events(first["id"], "other-client", 0)
            with pytest.raises(LiveError, match="liveSpeak"):
                await live.start("pinebox")
            await link.stop(first["id"], "pinebox")
            live.current = {"closed": False}
            with pytest.raises(LiveError, match="current voice capture"):
                await link.start("pinebox", "computer-two-instance")
            live.current = None
            next_lease = await link.start("pinebox", "computer-two-instance")
            assert next_lease["id"] != first["id"]
        finally:
            live.current = None
            await link.close(); await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["disconnect", "fast_reconnect", "expiry", "disabled", "restart", "gap"])
def test_lost_unfinished_routing_never_delivers_late_words_but_preserves_recording(tmp_path, reason):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            start = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started")
            if reason in ("expiry", "disabled"):
                journal.add("recording.stopped")
            await link.poll(link.current)
            if reason == "disconnect": journal.connected = False
            elif reason == "fast_reconnect": journal.connection_epoch += 2
            elif reason == "expiry": link.current["expires_at"] = 0
            elif reason == "disabled": await link.stop(start["id"], "pinebox")
            elif reason == "restart": journal.boot_id = "different-boot"
            elif reason == "gap": journal.gap = True
            await link.poll(link.current)
            terminal = reason in ("expiry", "disabled")
            assert link.active is not terminal
            assert link.current["state"] == ("closed" if terminal else "waiting")
            rid = complete(store)
            journal.connected = True; journal.gap = False
            await link.poll(link.current)
            assert not finals(link, start["id"])
            assert store.get(rid)["text"] == "Words from this physical recording"
            assert store.get(rid)["trashed"] is False
            assert link.heartbeat(start["id"], "pinebox")["closed"] is terminal
            if not terminal:
                assert link.current["state"] == "armed"
                await link.stop(start["id"], "pinebox")
            journal.add("recording.started", SID2); journal.add("recording.stopped", SID2)
            fresh = await link.start("pinebox", "computer-two-instance")
            complete(store, SID2, "Recorded before rearming")
            await link.poll(link.current)
            assert not finals(link, fresh["id"])
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_existing_command_and_old_events_are_never_routed(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            complete(store, SID2)
            start = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started", SID2)
            journal.add("recording.stopped", SID2)
            journal.add("recording.started", source="command")
            journal.add("recording.stopped")
            journal.add("recording.started", at=1)
            journal.add("recording.stopped")
            await link.poll(link.current)
            complete(store)
            await link.poll(link.current)
            assert not finals(link, start["id"])
            assert not any(e["event"] == "recording.started" for e in link.events(start["id"], "pinebox", 0)["items"])
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_sdk_and_transcript_pages_keep_boundaries_and_fast_completions(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            start = await link.start("pinebox", "computer-one-instance")
            journal.page = 1
            journal.add("recording.started"); journal.add("recording.stopped")
            # A tiny recording may finish importing before the first HTTP poll.
            complete(store)
            await link.poll(link.current)
            assert link.current["state"] == "recording" and not finals(link, start["id"])
            await link.poll(link.current)
            assert len(finals(link, start["id"])) == 1 and link.current["state"] == "armed"
            for i in range(205): link.emit(link.current, "fixture", {"index": i})
            await link.stop(start["id"], "pinebox")
            first = link.events(start["id"], "pinebox", 0)
            assert first["more"] and not first["closed"] and len(first["items"]) <= 100
            second = link.events(start["id"], "pinebox", first["next_cursor"])
            last = link.events(start["id"], "pinebox", second["next_cursor"])
            assert last["closed"] and not last["more"]
            assert not any(e["event"] == "transcript.final" for e in first["items"] + second["items"] + last["items"])
            for i in range(300): link.emit(link.current, "fixture", {"index": i})
            with pytest.raises(LiveError, match="cursor expired"):
                link.events(start["id"], "pinebox", 0)
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_no_auto_arm_and_api_auth_validation_and_private_capability(tmp_path):
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "pinebox": {"token": "pinebox", "scopes": ["read", "write", "device"]},
        "reader": {"token": "reader", "scopes": ["read"]},
        "device": {"token": "device", "scopes": ["device", "write"]},
        "other": {"token": "other", "scopes": ["read", "write", "device"]}}))
    app = create_app(Config(tmp_path / "data", tmp_path / "audio", tmp_path / "legacy", clients, scheduler=False),
                     start_worker=False, mount_mcp=False)
    sdk = Journal()
    app.state.button_link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(sdk))
    headers = {"Authorization": "Bearer pinebox"}
    with TestClient(app) as client:
        assert app.state.button_link.current is None
        assert client.get(BASE + "/button-link").status_code == 401
        for actor in ("reader", "device"):
            response = client.post(BASE + "/button-link/start", headers={"Authorization": "Bearer " + actor},
                                   json={"client_instance": "computer-one-instance"})
            assert response.status_code == 403
        for body in ({}, {"client_instance": "short"}, {"client_instance": "x" * 16, "url": "forbidden"}):
            assert client.post(BASE + "/button-link/start", headers=headers, json=body).status_code == 422
        started = client.post(BASE + "/button-link/start", headers=headers,
                              json={"client_instance": "computer-one-instance"})
        assert started.status_code == 200
        lease = started.json()["id"]
        assert lease not in client.get(BASE + "/button-link", headers=headers).text
        assert client.post(BASE + "/button-link/start", headers=headers,
                           json={"client_instance": "computer-two-instance"}).status_code == 409
        assert client.get(BASE + "/button-link/" + lease + "/events", headers={"Authorization": "Bearer other"}).status_code == 403
        assert client.post(BASE + "/button-link/" + lease + "/heartbeat", headers=headers).status_code == 200
        assert client.get(BASE + "/button-link/" + lease + "/events?after=-1", headers=headers).status_code == 422
        stopped = client.post(BASE + "/button-link/" + lease + "/stop", headers=headers)
        assert stopped.status_code == 200 and stopped.json()["closed"]
        assert all(method == "GET" for method, _ in sdk.calls)


@pytest.mark.parametrize("state", [None, "RECORDING", "PAUSED", "STREAMING"])
def test_enable_waits_for_observed_idle_baseline_without_device_commands(tmp_path, state):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            journal.state = state
            started = await link.start("pinebox", "computer-one-instance")
            assert started["state"] == "waiting" and link.active
            assert not link.worker.operation.locked() and not link.worker.whisper.inference_lock.locked()
            journal.add("recording.started")
            complete(store)
            await link.poll(link.current)
            assert link.current["state"] == "waiting" and not finals(link, started["id"])
            journal.state = "IDLE"
            await link.poll(link.current)
            assert link.current["state"] == "armed" and not finals(link, started["id"])
            journal.add("recording.stopped")
            journal.add("recording.started", SID2); journal.add("recording.stopped", SID2)
            await link.poll(link.current)
            complete(store, SID2, "New recording after idle baseline")
            await link.poll(link.current)
            assert [e["payload"]["session_id"] for e in finals(link, started["id"])] == [SID2]
            assert all(method == "GET" for method, _ in journal.calls)
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_processing_failure_is_visible_and_cannot_later_insert(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            started = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); journal.add("recording.stopped")
            await link.poll(link.current)
            job = store.enqueue("sync", "fixture-failed-sync", session_id=SID)
            store.transition(job["id"], "failed", "Synthetic transport failure")
            await link.poll(link.current)
            events = link.events(started["id"], "pinebox", 0)["items"]
            failed = [e for e in events if e["event"] == "recording.failed"]
            assert len(failed) == 1 and failed[0]["payload"]["segment_id"] == SID
            assert link.current["state"] == "armed" and link.active
            complete(store)
            await link.poll(link.current)
            assert not finals(link, started["id"])
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("problem", ["observer_error", "boolean_time"])
def test_invalid_observation_waits_for_fresh_baseline_without_routing(tmp_path, problem):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            started = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started")
            if problem == "observer_error": journal.errors += 1
            else: journal.events[-1]["observed_at"] = True
            await link.poll(link.current)
            assert link.active and link.current["state"] == "waiting"
            assert link.current["reason"] == "observation_gap"
            assert not finals(link, started["id"])
            await link.poll(link.current)
            assert link.current["state"] == "armed"
            assert not finals(link, started["id"])
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("unavailable",[False,True])
def test_enable_while_away_is_passive_and_returns_without_offline_backlog(tmp_path,unavailable):
    async def scenario():
        link,live,journal,store=await fixture(tmp_path)
        try:
            journal.connected=False
            journal.unavailable=unavailable
            started=await link.start("pinebox","computer-one-instance")
            assert started["state"]=="waiting" and not started["closed"] and link.active
            assert store.jobs()["total"]==0 and store.list_entries()["total"]==0
            assert not link.worker.operation.locked() and not link.worker.whisper.inference_lock.locked()
            with pytest.raises(LiveError,match="already enabled"):
                await link.start("pinebox","computer-two-instance")
            journal.add("recording.started")
            journal.add("recording.stopped")
            journal.connected=True;journal.unavailable=False;journal.connection_epoch+=1
            journal.state="RECORDING"
            await link.poll(link.current)
            assert link.current["state"]=="waiting"
            complete(store)
            journal.state="IDLE"
            await link.poll(link.current)
            assert link.current["state"]=="armed" and not finals(link,started["id"])
            # A historical transcription arriving after re-arm is also ignored.
            complete(store,SID,"Updated offline transcription")
            journal.add("recording.started",SID2);journal.add("recording.stopped",SID2)
            await link.poll(link.current)
            complete(store,SID2,"New button cycle")
            await link.poll(link.current)
            result=finals(link,started["id"])
            assert len(result)==1 and result[0]["payload"]["session_id"]==SID2
            assert link.current["state"]=="armed" and link.active
            assert store.get("r"+SID)["text"]=="Updated offline transcription"
            assert all(method=="GET" for method,_ in journal.calls)
        finally:
            await link.close();await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("discontinuity",["disconnect","observer_unavailable","restart","gap"])
def test_unconsumed_confirmed_words_are_replayed_only_for_retained_pins(tmp_path,discontinuity):
    async def scenario():
        link,live,journal,store=await fixture(tmp_path)
        try:
            started=await link.start("pinebox","computer-one-instance")
            journal.add("recording.started");journal.add("recording.stopped")
            await link.poll(link.current)
            complete(store)
            await link.poll(link.current)
            assert any(e["event"]=="transcript.final" for e in link.current["events"])
            if discontinuity=="disconnect":journal.connected=False
            elif discontinuity=="observer_unavailable":journal.unavailable=True
            elif discontinuity=="restart":journal.boot_id="restarted"
            else:journal.gap=True
            await link.poll(link.current)
            if discontinuity=="observer_unavailable":
                link.current["observer_failure_since"]=time.time()-4
                await link.poll(link.current)
            page=link.events(started["id"],"pinebox",0)
            assert not page["closed"] and page["state"]=="waiting"
            assert any(e["event"]=="watch.reset" for e in page["items"])
            assert page["retained_segments"]==[SID]
            assert [e["event"] for e in page["items"] if e["event"] in link.ROUTING_EVENTS]==["recording.stopped","transcript.final"]
            assert not link.current["pending"]
            journal.connected=True;journal.unavailable=False;journal.gap=False
            await link.poll(link.current)
            assert link.current["state"]=="armed" and [e["payload"]["session_id"] for e in finals(link,started["id"])]==[SID]
            # Re-arm does not resurrect completed events left in the bounded journal.
            journal.add("recording.started",SID2);journal.add("recording.stopped",SID2)
            await link.poll(link.current)
            complete(store,SID2)
            await link.poll(link.current)
            assert [e["payload"]["session_id"] for e in finals(link,started["id"])]==[SID,SID2]
            assert not any(key.startswith('_') for e in link.events(started["id"],"pinebox",0)["items"] for key in e)
        finally:
            await link.close();await live.close()
    asyncio.run(scenario())


def test_disconnect_during_recording_abandons_target_but_keeps_normal_import(tmp_path):
    async def scenario():
        link,live,journal,store=await fixture(tmp_path)
        try:
            started=await link.start("pinebox","computer-one-instance")
            journal.add("recording.started")
            await link.poll(link.current)
            assert link.current["state"]=="recording"
            journal.connected=False;journal.connection_epoch+=1
            await link.poll(link.current)
            assert link.current["state"]=="waiting"
            journal.connected=True;journal.connection_epoch+=1;journal.state="RECORDING"
            journal.add("recording.resumed")
            await link.poll(link.current)
            assert link.current["state"]=="waiting"
            journal.add("recording.stopped");journal.state="IDLE"
            await link.poll(link.current)
            complete(store)
            await link.poll(link.current)
            assert not finals(link,started["id"])
            assert store.get("r"+SID)["text"]=="Words from this physical recording"
            assert link.current["state"]=="armed" and link.active
        finally:
            await link.close();await live.close()
    asyncio.run(scenario())


def test_idle_baseline_race_ignores_start_observed_before_arming_time(tmp_path):
    async def scenario():
        link,live,journal,store=await fixture(tmp_path)
        try:
            journal.connected=False
            started=await link.start("pinebox","computer-one-instance")
            original=link.store_cursor
            def raced_cursor():
                journal.add("recording.started")
                return original()
            link.store_cursor=raced_cursor
            journal.connected=True
            await link.poll(link.current)
            link.store_cursor=original
            journal.add("recording.stopped")
            await link.poll(link.current)
            complete(store)
            await link.poll(link.current)
            assert not finals(link,started["id"])
            assert not any(e["event"]=="recording.started" for e in link.events(started["id"],"pinebox",0)["items"])
            assert link.active
        finally:
            await link.close();await live.close()
    asyncio.run(scenario())


def test_first_poll_after_reset_has_atomic_clipboard_recovery_proof(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            start = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started")
            await link.poll(link.current)
            start_event = next(e for e in link.current["events"] if e["event"] == "recording.started")
            journal.add("recording.stopped")
            await link.poll(link.current)
            complete(store)
            await link.poll(link.current)
            original_deadline = link.current["recent_finals"][SID]["expires_monotonic"]
            journal.connected = False
            await link.poll(link.current)
            page = link.events(start["id"], "pinebox", 0)
            assert not any(e["event"] == "recording.started" for e in page["items"])
            final = next(e for e in page["items"] if e["event"] == "transcript.final")
            proof = final["payload"]["observed_capture"]
            assert proof["start_event_id"] == start_event["id"] < final["id"]
            assert proof["started_at"] == start_event["payload"]["started_at"]
            assert proof["stopped_at"] == journal.events[-1]["observed_at"]
            assert start_event["payload"]["started_at"] <= proof["stopped_at"] <= page["server_time"]
            assert page["server_time"] < proof["expires_at"] <= page["server_time"] + 600
            assert link.current["recent_finals"][SID]["expires_monotonic"] == original_deadline
            link.wait(link.current, "waiting_for_idle")
            replay = finals(link, start["id"])[-1]
            assert replay["payload"]["observed_capture"] == proof
            assert link.current["recent_finals"][SID]["expires_monotonic"] == original_deadline
            assert start["id"] not in json.dumps(final["payload"])
            with pytest.raises(PermissionError):
                link.events(start["id"], "another-app", 0)
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_recovery_expires_monotonically_and_replay_cannot_restore_it(tmp_path):
    from unittest.mock import patch
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            started = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); journal.add("recording.stopped")
            await link.poll(link.current); complete(store); await link.poll(link.current)
            final = finals(link, started["id"])[0]
            assert "observed_capture" in final["payload"]
            deadline = link.current["recent_finals"][SID]["expires_monotonic"]
            # Wall-clock adjustments cannot keep recovery alive past its
            # monotonic deadline, even with a continuously renewed lease.
            with patch("pinespeak.button_link.time.monotonic", return_value=deadline + 1):
                page = link.events(started["id"], "pinebox", 0)
                assert not any(e["event"] == "transcript.final" for e in page["items"])
                assert not link.current["recent_finals"]
            link.wait(link.current, "disconnected")
            assert not finals(link, started["id"])
            assert not link.retained_segments(link.current)
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_recovery_proof_never_crosses_disabled_or_new_lease(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            first = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); journal.add("recording.stopped")
            await link.poll(link.current); complete(store); await link.poll(link.current)
            assert "observed_capture" in finals(link, first["id"])[0]["payload"]
            await link.stop(first["id"], "pinebox")
            assert not finals(link, first["id"])
            second = await link.start("pinebox", "computer-two-instance")
            assert second["id"] != first["id"]
            assert not finals(link, second["id"])
            journal.add("recording.started", SID2)
            await link.poll(link.current)
            journal.connected = False
            await link.poll(link.current)
            journal.add("recording.stopped", SID2); complete(store, SID2)
            await link.poll(link.current)
            assert not finals(link, second["id"])
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_how_long_the_words_usually_take(tmp_path):
    import contextlib
    import sqlite3
    import types
    from pinespeak.button_link import ButtonLink
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE dictation_traces(audio_duration_sec,delivered_at,client_received_at,final_emitted_at,recording_stopped_at,recording_started_at)")
    link = ButtonLink.__new__(ButtonLink)
    link.worker = types.SimpleNamespace(store=types.SimpleNamespace(connection=lambda: contextlib.nullcontext(db)))
    assert link.takes() == ButtonLink.TAKES  # nothing to go by yet
    for n in range(40):  # short ones take 2 seconds, long ones 6
        long = n % 2
        db.execute("INSERT INTO dictation_traces VALUES(?,?,NULL,NULL,?,?)", (90 if long else 10, 1000 + n + (6 if long else 2), 1000 + n, n))
    db.execute("INSERT INTO dictation_traces VALUES(10,9000,NULL,NULL,1000,99)")  # one that got stuck
    ago = lambda seconds: {"pending": {"a": {"started_at": time.time() - seconds, "stopped": False}}}
    assert link.takes(ago(12)) == 2 and link.takes(ago(80)) == 6
    db.execute("DELETE FROM dictation_traces")
    s = ago(50)
    link.takes(s)
    db.close()
    assert link.takes(s) == ButtonLink.TAKES  # asked ten times a second, looked up every few seconds


def test_when_the_words_are_about_to_come_and_a_silence_the_link_interrupts():
    import contextlib
    import sqlite3
    import time
    import types

    from pinespeak.button_link import ButtonLink
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE dictation_traces(session_id,audio_duration_sec,asr_started_at,asr_completed_at,delivered_at,client_received_at,final_emitted_at,recording_stopped_at,recording_started_at)")
    link = ButtonLink.__new__(ButtonLink)
    link.worker = types.SimpleNamespace(store=types.SimpleNamespace(connection=lambda: contextlib.nullcontext(db)))
    link.last_snapshot = None
    for n in range(40):  # short ones are written down in 1 second, long ones in 5
        db.execute("INSERT INTO dictation_traces VALUES(?,?,?,?,NULL,NULL,NULL,NULL,?)", (str(n), 90 if n % 2 else 10, 100, 105 if n % 2 else 101, n))
    now = time.time()
    link.current = {"closed": False, "expires_at": now + 60, "silence_seconds": 2, "pending": {"new": {"started_at": now - 90, "stopped": True}}}
    link.step = ("transcribing", now)
    assert link.now("IDLE")["soon"] is None  # not being written down yet
    db.execute("INSERT INTO dictation_traces VALUES('new',88,?,NULL,NULL,NULL,NULL,NULL,99)", (now,))
    assert 4.9 < link.now("IDLE")["soon"] <= 5.15
    link.step = ("listening", now)
    link.current["pending"]["new"]["stopped"] = False
    link.current["pause"] = {"session_id": "new", "since": now - 5, "seconds": 2}
    link.last_snapshot = {"audio_activity": {"observed_at": now - 4.8}}
    told = link.now("RECORDING")
    assert told["quiet"] == 1.0 and told["left"] == 1.0 and told["soon"] is None  # it stands still
    item = {}
    link.picked_up(item, now - 5)
    link.picked_up(item, now - 1, 4)
    assert not item.get("picked_up")  # the same silence
    link.picked_up(item, None, 4)
    assert item["picked_up"] == 1


def test_words_that_cannot_be_handed_out_do_not_keep_the_pendant_transcribing(tmp_path, monkeypatch):
    """2027-01-01: every recording was filed under Unknown_Device, and the music played for ten minutes each time."""
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            start = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); journal.add("recording.stopped")
            await link.poll(link.current)
            store.index({"id": "other", "device_id": "Some_Other", "session_id": SID, "path": "/unused.ogg", "digest": "d", "size": 1, "duration": 1, "metadata": {}})
            store.finish_transcript(store.enqueue("transcribe", "x", recording_id="other", session_id=SID, payload={"digest": "d"}), "Words", "fixture", "en")
            await link.poll(link.current)
            assert link.now()["step"] == "transcribing"  # they may still be written down again
            later = time.time() + link.UNUSABLE_SECONDS + 1
            monkeypatch.setattr("pinespeak.button_link.time.time", lambda: later)
            link.current["expires_at"] = later + 60
            link.process_store(link.current)
            assert link.now()["step"] == "failed" and not link.current["pending"] and link.current["state"] == "armed"
            failed = [e for e in link.current["events"] if e["event"] == "recording.failed"]
            assert [e["payload"]["reason"] for e in failed] == ["words_unusable"] and not finals(link, start["id"])
        finally:
            monkeypatch.undo(); await link.close(); await live.close()
    asyncio.run(scenario())


def test_reset_gives_up_what_is_stuck_and_keeps_the_link(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        try:
            await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started"); journal.add("recording.stopped")
            await link.poll(link.current)
            assert link.now()["step"] == "transcribing"
            asked, answer = [], [httpx.Response(200, json={"ok": True}), httpx.Response(409), httpx.Response(503)]

            def reply(request):
                asked.append(request.url.path)
                return answer.pop(0)
            await link.client.aclose()
            link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(reply))
            assert await link.reset() == {"ok": True, "ended": 1, "connection": "renewed"}
            assert link.now()["step"] == "off" and link.active and link.current["state"] == "armed" and not link.current["pending"]
            assert [(await link.reset())["connection"] for _ in range(2)] == ["recording", "unavailable"]
            assert set(asked) == {"/api/button-events/reconnect"}
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_recordings_filed_without_a_name_belong_to_the_pendant(tmp_path):
    store = Store(tmp_path / "x.sqlite3")
    store.index({"id": "a", "device_id": "Unknown_Device", "session_id": SID, "path": "/a.ogg", "digest": "d", "size": 1, "duration": 1, "metadata": {}})
    assert Store(tmp_path / "x.sqlite3").get("a")["device_id"] == "Clip_B1FB"
