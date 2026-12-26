"""Passive History wake uses only synthetic journals, temporary stores and mocks."""
import asyncio
import hashlib
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pinespeak.api import BASE, create_app
from pinespeak.button_link import ButtonLink
from pinespeak.config import Config
from pinespeak.live_link import LiveError
from test_button_link import fixture

CLIENT = "private-desktop-one-instance"
OTHER = "private-desktop-two-instance"
OBSERVER = "fresh-desktop-process-one"
OBSERVER2 = "fresh-desktop-process-two"
ACTOR = "pinebox"
PATH = BASE + "/button-link/history-wake/poll"


def gesture(journal, **changes):
    journal.add("button.double_tap")
    journal.events[-1].update({"state": "IDLE", **changes})


async def select(link, client=CLIENT, actor=ACTOR):
    lease = await link.start(actor, client)
    await link.stop(lease["id"], actor)
    return lease


async def poll(link, client=CLIENT, observer=OBSERVER, actor=ACTOR):
    return await link.poll_history_wake(actor, client, observer)


def test_only_explicit_successful_use_selects_private_recipient_and_never_arms_from_poll(tmp_path):
    async def scenario():
        link, live, journal, store = await fixture(tmp_path)
        journal.boot_id = "a" * 32
        try:
            assert (await poll(link))["recipient"] is False
            assert not journal.calls and not link.sessions
            lease = await link.start(ACTOR, CLIENT)
            with pytest.raises(LiveError):
                await link.start(ACTOR, OTHER)
            assert (await poll(link, OTHER))["recipient"] is False
            assert (await poll(link))["state"] == "active"
            await link.stop(lease["id"], ACTOR)
            with store.connection() as db:
                raw = db.execute("SELECT value FROM library_metadata WHERE key='history_wake_recipient'").fetchone()[0]
            assert CLIENT not in raw and json.loads(raw)["client_hash"] == hashlib.sha256(CLIENT.encode()).hexdigest()
            gesture(journal)  # Pre-baseline event is never replayed.
            assert (await poll(link))["events"] == []
            gesture(journal)
            page = await poll(link)
            assert page["recipient"] and page["state"] == "ready"
            assert page["events"] == [{"event": "history.requested", "payload": {
                "requested_at": journal.events[-1]["observed_at"], "source": "device_double_tap",
                "gesture_id": "a" * 32 + ":2"}}]
            assert (await poll(link))["events"] == []
            assert not link.active and len(link.sessions) == 1
            assert all(method == "GET" and path == "/api/button-events" for method, path in journal.calls)
            serialized = json.dumps(page)
            assert CLIENT not in serialized and lease["id"] not in serialized
            assert not any(word in page for word in ("text", "owner", "client_hash", "client_instance"))
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_recipient_moves_only_on_successful_start_and_is_actor_scoped(tmp_path):
    async def scenario():
        link, live, journal, _ = await fixture(tmp_path)
        journal.boot_id = "a" * 32
        try:
            await select(link)
            await poll(link)
            before = len(journal.calls)
            assert not (await poll(link, actor="other-credential"))["recipient"]
            assert len(journal.calls) == before
            await select(link, OTHER)
            assert not (await poll(link))["recipient"]
            assert (await poll(link, OTHER))["events"] == []
            gesture(journal)
            assert len((await poll(link, OTHER))["events"]) == 1
            assert not link.active
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_service_and_desktop_restarts_preserve_recipient_but_never_replay(tmp_path):
    async def scenario():
        link, live, journal, _ = await fixture(tmp_path)
        journal.boot_id = "a" * 32
        replacement = None
        try:
            await select(link)
            await poll(link)
            gesture(journal)
            assert (await poll(link, observer=OBSERVER2))["events"] == []
            gesture(journal)
            assert len((await poll(link, observer=OBSERVER2))["events"]) == 1
            gesture(journal)
            replacement = ButtonLink(link.worker, live)
            await replacement.client.aclose()
            replacement.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(journal))
            page = await poll(replacement)
            assert page["recipient"] and page["events"] == []
            gesture(journal)
            assert len((await poll(replacement))["events"]) == 1
            assert not replacement.active and not replacement.sessions
        finally:
            if replacement: await replacement.close()
            await link.close(); await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("problem", ["disconnected", "busy", "unknown", "epoch", "boot", "errors",
    "gap", "unavailable", "slow_poll", "partial_page", "event_gap", "event_epoch", "event_disconnected", "boolean_time", "stale", "future"])
def test_gap_invalidates_delivery_and_recovers_only_future_gestures(tmp_path, problem):
    async def scenario():
        link, live, journal, _ = await fixture(tmp_path)
        journal.boot_id = "a" * 32
        try:
            await select(link); await poll(link)
            gesture(journal)
            if problem == "disconnected": journal.connected = False
            elif problem == "busy": journal.state = "RECORDING"
            elif problem == "unknown": journal.state = None
            elif problem == "epoch": journal.connection_epoch += 1
            elif problem == "boot": journal.boot_id = "b" * 32
            elif problem == "errors": journal.errors += 1
            elif problem == "gap": journal.gap = True
            elif problem == "unavailable": journal.unavailable = True
            elif problem == "slow_poll": link.history_wake["polled_monotonic"] -= 6
            elif problem == "partial_page": journal.page = 1; gesture(journal)
            elif problem == "event_gap": journal.events[-1]["cursor"] += 1
            elif problem == "event_epoch": journal.events[-1]["connection_epoch"] += 1
            elif problem == "event_disconnected": journal.events[-1]["connected"] = False
            elif problem == "boolean_time": journal.events[-1]["observed_at"] = True
            elif problem == "stale": journal.events[-1]["observed_at"] = time.time() - 6
            elif problem == "future": journal.events[-1]["observed_at"] = time.time() + 6
            assert (await poll(link))["events"] == []
            journal.connected, journal.state, journal.gap, journal.unavailable, journal.page = True, "IDLE", False, False, 200
            for index, event in enumerate(journal.events):
                event["cursor"] = index + 1
            # First restored observation rebaselines if needed, never delivers
            # an event from the unavailable interval.
            assert (await poll(link))["events"] == []
            gesture(journal)
            assert len((await poll(link))["events"]) == 1
            assert not link.active
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("changes", [{"source": "command"}, {"state": "RECORDING"},
    {"observed_at": -1}, {"observed_at": float("nan")}, {"observed_at": float("inf")},
    {"type": "recording.started"}])
def test_non_genuine_or_invalid_events_do_not_open_history(tmp_path, changes):
    async def scenario():
        link, live, journal, _ = await fixture(tmp_path)
        journal.boot_id = "a" * 32
        try:
            await select(link); await poll(link)
            gesture(journal, **changes)
            # JSON must remain standards compliant in the synthetic transport.
            if changes.get("observed_at") in (float("inf"),) or str(changes.get("observed_at")) == "nan":
                original = link.journal
                async def fake(after=0):
                    result = await original(after)
                    result["events"][-1]["observed_at"] = changes["observed_at"]
                    return result
                journal.events[-1]["observed_at"] = time.time()
                link.journal = fake
            assert (await poll(link))["events"] == []
            assert not link.active
        finally:
            await link.close(); await live.close()
    asyncio.run(scenario())


def test_active_rtc_suppresses_passive_stream_without_adopting_it(tmp_path):
    async def scenario():
        link, real_live, journal, _ = await fixture(tmp_path)
        journal.boot_id = "a" * 32
        try:
            await select(link); await poll(link)
            link.live = SimpleNamespace(active=True)
            gesture(journal)
            assert (await poll(link))["state"] == "busy"
            link.live.active = False
            assert (await poll(link))["events"] == []
            gesture(journal)
            assert len((await poll(link))["events"]) == 1
            assert not link.active
        finally:
            await link.close(); await real_live.close()
    asyncio.run(scenario())


def test_passive_poll_is_private_scoped_validated_and_does_not_fill_audit_log(tmp_path):
    roots = [tmp_path / name for name in ("data", "audio", "legacy")]
    for root in roots: root.mkdir()
    clients = tmp_path / "clients.json"
    clients.write_text(json.dumps({
        "reader": {"token": "reader", "scopes": ["read"]},
        "writer": {"token": "writer", "scopes": ["read", "write"]},
        "operator": {"token": "operator", "scopes": ["read", "write", "device"]}}))
    app = create_app(Config(*roots, clients, scheduler=False), start_worker=False, mount_mcp=False)
    body = {"client_instance": CLIENT, "observer_instance": OBSERVER}
    with TestClient(app) as client:
        assert client.post(PATH, json=body).status_code == 401
        for token in ("reader", "writer"):
            assert client.post(PATH, json=body, headers={"Authorization": "Bearer " + token}).status_code == 403
        with app.state.store.connection() as db:
            denied = [tuple(row) for row in db.execute("SELECT actor,outcome FROM audit")]
        # The middleware rejects missing authentication before the scoped
        # dependency; authenticated denied scopes retain their audit entries.
        assert denied == [("reader", "denied"), ("writer", "denied")]
        headers = {"Authorization": "Bearer operator"}
        for bad in ({}, {"client_instance": CLIENT}, {**body, "observer_instance": "short"}, {**body, "lease_id": "private"}):
            assert client.post(PATH, json=bad, headers=headers).status_code == 422
        with app.state.store.connection() as db:
            before = db.execute("SELECT count(*) FROM audit").fetchone()[0]
        for _ in range(3):
            response = client.post(PATH, json=body, headers=headers)
            assert response.status_code == 200 and response.json()["recipient"] is False
        with app.state.store.connection() as db:
            assert db.execute("SELECT count(*) FROM audit").fetchone()[0] == before
        assert not app.state.button_link.active
