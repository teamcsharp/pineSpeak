"""Genuine idle-button History gestures, using synthetic firmware events only."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from integrations.pinespeak_button_events import ButtonEvents
from test_button_events import fixture as observer_fixture, state, SID
from test_button_link import fixture as link_fixture


RAW = {"event": "button", "status": "double_click"}


async def setup(tmp_path):
    link, live, unused, store = await link_fixture(tmp_path)
    device = SimpleNamespace(is_connected=True, event_callback=None)
    owner = ButtonEvents(lambda: device)
    owner.attach(device)
    ticket = owner.command_started(device, "AT+GSTAT")
    owner.command_finished(device, ticket, {"ok": True, "data": {"state": "IDLE"}})
    calls = []

    async def request(req):
        calls.append((req.method, req.url.path))
        assert req.method == "GET" and req.url.path == "/api/button-events"
        return httpx.Response(200, json=owner.snapshot(int(req.url.params.get("after", 0))))

    await link.client.aclose()
    link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(request))
    return link, live, owner, device, calls, store


def requests(link, lease, after=0):
    return [e for e in link.events(lease, "pinebox", after)["items"] if e["event"] == "history.requested"]


def test_only_exact_idle_raw_firmware_gesture_is_journaled():
    owner, device = observer_fixture()
    assert owner.snapshot()["history_gesture_protocol_supported"] is True
    assert owner.snapshot()["history_gesture_supported"] is False
    for raw in ({"event": "button", "status": "quadruple_click"},
                {"event": "button", "status": "double_tap"},
                {"event": "double_click"}, {"event": "state", "state": "IDLE"}):
        device.event_callback(raw)
    assert owner.snapshot()["events"] == []
    device.event_callback(RAW)
    event = owner.snapshot()["events"][0]
    assert event == {"cursor": 1, "type": "button.double_tap", "session_id": None,
                     "observed_at": 1000, "source": "device", "connected": True,
                     "connection_epoch": 1, "state": "IDLE"}
    assert owner.snapshot()["history_gesture_supported"] is True
    device.is_connected = False
    owner.connection(device, False)
    assert owner.snapshot()["history_gesture_supported"] is False
    device.event_callback(RAW)
    assert len(owner.snapshot()["events"]) == 1


@pytest.mark.parametrize("state_name", ["RECORDING", "PAUSED", "STREAMING", "WIFI_SYNC", None])
def test_recording_pause_resume_and_unknown_state_are_not_history_gestures(state_name):
    owner, device = observer_fixture()
    owner.state = state_name
    device.event_callback(RAW)
    assert not owner.snapshot()["events"]
    assert not owner.snapshot()["history_gesture_supported"]


def test_start_stop_or_pause_resume_never_synthesizes_gesture():
    owner, device = observer_fixture()
    for value in ("RECORDING", "PAUSED", "RECORDING", "IDLE"):
        state(device, value)
    assert [e["type"] for e in owner.snapshot()["events"]] == [
        "recording.started", "recording.paused", "recording.resumed", "recording.stopped"]
    assert not owner.snapshot()["history_gesture_supported"]


def test_real_observer_to_owned_link_has_stable_id_and_no_capture_or_jobs(tmp_path):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            result = await link.start("pinebox", "history-test-computer")
            assert not (await link.capabilities())["history_gesture_supported"]
            device.event_callback(RAW)
            await link.poll(link.current)
            events = requests(link, result["id"])
            assert len(events) == 1
            assert events[0]["payload"] == {
                "requested_at": owner.events[0]["observed_at"], "source": "device_double_tap",
                "gesture_id": owner.boot_id + ":1"}
            await link.poll(link.current)
            assert len(requests(link, result["id"])) == 1
            assert requests(link, result["id"], events[0]["id"]) == []
            assert link.current["state"] == "armed" and not link.current["pending"]
            assert store.jobs()["items"] == []
            assert all(method == "GET" for method, path in calls)
            capabilities = await link.capabilities()
            assert capabilities["history_gesture_supported"]
            assert capabilities["history_gesture_protocol_supported"]
            with pytest.raises(PermissionError):
                link.events(result["id"], "another-client", 0)
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_pre_arm_gesture_never_replayed(tmp_path):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            device.event_callback(RAW)
            result = await link.start("pinebox", "history-test-computer")
            await link.poll(link.current)
            assert not requests(link, result["id"])
            # Advance past the 0.55s hardware switch-bounce debounce window for the next real tap.
            owner._last_double_tap_at -= 1.0
            device.event_callback(RAW)
            await link.poll(link.current)
            assert requests(link, result["id"])[0]["payload"]["gesture_id"].endswith(":2")
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_hardware_double_tap_bounce_within_debounce_window_is_suppressed():
    now = [1000.0]
    owner, device = observer_fixture()
    owner.clock = lambda: now[0]
    device.event_callback(RAW)
    now[0] += 0.20  # Hardware button bounce within 0.55s window
    device.event_callback(RAW)
    assert len(owner.snapshot()["events"]) == 1
    now[0] += 0.40  # Total 0.60s elapsed -> distinct user double-tap
    device.event_callback(RAW)
    assert len(owner.snapshot()["events"]) == 2


@pytest.mark.parametrize("age", [5.01, -1])
def test_stale_or_future_raw_gesture_does_not_emit(tmp_path, age):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            result = await link.start("pinebox", "history-test-computer")
            device.event_callback(RAW)
            owner.events[-1]["observed_at"] = time.time() - age
            link.current["armed_at"] = time.time() - 10
            await link.poll(link.current)
            assert not requests(link, result["id"])
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("close_first", [True, False])
def test_queued_gesture_is_suppressed_after_disable_or_expiry(tmp_path, close_first):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            result = await link.start("pinebox", "history-test-computer")
            device.event_callback(RAW)
            await link.poll(link.current)
            assert len(requests(link, result["id"])) == 1
            if close_first:
                await link.stop(result["id"], "pinebox")
            else:
                link.current["expires_at"] = time.time() - 1
            assert not requests(link, result["id"])
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_queued_gesture_expires_monotonically_even_if_wall_clock_returns(tmp_path):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            result = await link.start("pinebox", "history-test-computer")
            device.event_callback(RAW)
            await link.poll(link.current)
            at = requests(link, result["id"])[0]["payload"]["requested_at"]
            with patch("pinespeak.button_link.time.monotonic", return_value=time.monotonic() + 6):
                with patch("pinespeak.button_link.time.time", return_value=at + .5):
                    assert not requests(link, result["id"])
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


@pytest.mark.parametrize("polled_before_gap", [False, True])
def test_gap_suppresses_gesture_without_replaying_after_return(tmp_path, polled_before_gap):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            result = await link.start("pinebox", "history-test-computer")
            device.event_callback(RAW)
            if polled_before_gap:
                await link.poll(link.current)
                assert len(requests(link, result["id"])) == 1
            device.is_connected = False
            owner.connection(device, False)
            await link.poll(link.current)
            assert not requests(link, result["id"])
            device.is_connected = True
            owner.connection(device, True)
            state(device, "IDLE")
            await link.poll(link.current)
            assert not requests(link, result["id"])
            assert not (await link.capabilities())["history_gesture_supported"]
            device.event_callback(RAW)
            await link.poll(link.current)
            assert len(requests(link, result["id"])) == 1
            assert requests(link, result["id"])[0]["payload"]["gesture_id"].endswith(":2")
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_gesture_followed_by_recording_before_poll_does_not_open_history(tmp_path):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            result = await link.start("pinebox", "history-test-computer")
            device.event_callback(RAW)
            state(device, "RECORDING")
            await link.poll(link.current)
            assert not requests(link, result["id"])
            assert SID in link.current["pending"]
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_held_event_request_returns_gesture_immediately_and_rechecks_ownership(tmp_path):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        try:
            lease = (await link.start("pinebox", "history-test-computer"))["id"]
            after = link.events(lease, "pinebox", 0)["next_cursor"]
            # Without wait the response contract is unchanged.
            assert "long_poll" not in await link.wait_events(lease, "pinebox", after)
            empty = await link.wait_events(lease, "pinebox", after, .05)
            assert empty["items"] == [] and empty["long_poll"] is True and empty["held_seconds"] >= .04

            held = [asyncio.create_task(link.wait_events(lease, "pinebox", after, 5)) for _ in range(2)]
            await asyncio.sleep(.05)
            assert not any(task.done() for task in held)
            device.event_callback(RAW)
            await link.poll(link.current)
            for page in await asyncio.wait_for(asyncio.gather(*held), 1):
                assert [e["event"] for e in page["items"]] == ["history.requested"]
                assert page["next_cursor"] > after and page["held_seconds"] < 4
                after_gesture = page["next_cursor"]

            # Another client cannot hold a request on this private lease.
            with pytest.raises(PermissionError):
                await link.wait_events(lease, "another-client", after_gesture, 5)

            # Disabling releases the request instead of leaving it hanging.
            closing = asyncio.create_task(link.wait_events(lease, "pinebox", after_gesture, 5))
            await asyncio.sleep(.05)
            await link.stop(lease, "pinebox")
            assert (await asyncio.wait_for(closing, 1))["closed"] is True
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_third_press_is_journaled_only_when_idle():
    owner, device = observer_fixture()
    raw = {"event": "button", "status": "triple_click"}
    device.event_callback(RAW)
    device.event_callback(raw)
    device.event_callback(raw)  # the same press reported twice
    assert [e["type"] for e in owner.snapshot()["events"]] == ["button.double_tap", "button.triple_tap"]
    owner.state = "RECORDING"
    owner.clock = lambda: 2000.0
    device.event_callback(raw)
    assert len(owner.snapshot()["events"]) == 2


@pytest.mark.parametrize("armed", [True, False])
def test_third_press_opens_the_notebook_once_with_or_without_live_link(tmp_path, armed):
    async def scenario():
        link, live, owner, device, calls, store = await setup(tmp_path)
        asked = []
        link.on_press = lambda press, gesture: asked.append((press, gesture))
        try:
            lease = await link.start("pinebox", "history-test-computer")
            look = lambda: link.poll(link.current)
            if not armed:
                await link.stop(lease["id"], "pinebox")
                look = lambda: link.poll_history_wake("pinebox", "history-test-computer", "fresh-desktop-process-one")
            await look()
            device.event_callback(RAW)
            device.event_callback({"event": "button", "status": "triple_click"})
            await look()
            await look()
            assert asked == [("triple", owner.boot_id + ":2")]
            owner._last_single_tap_at = 0.0
            device.event_callback({"event": "button", "status": "single_click"})
            await look()
            await look()
            assert asked[1:] == [("single", owner.boot_id + ":3")]
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())
