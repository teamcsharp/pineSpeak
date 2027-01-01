"""Synthetic Clip button event tests: no hardware, microphone, or user text."""
import asyncio
import json
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from integrations.pinespeak_button_events import ButtonEvents, install

SID = "20261225010101"
NEXT = "20261225010102"


def fixture(capacity=512, callback=None):
    device = SimpleNamespace(is_connected=True, event_callback=callback)
    owner = ButtonEvents(lambda: device, capacity=capacity, clock=lambda: 1000.0)
    owner.attach(device)
    ticket = owner.command_started(device, "AT+GSTAT")
    owner.command_finished(device, ticket, {"ok": True, "data": {"state": "IDLE"}})
    return owner, device


def state(device, value, sid=SID, **fields):
    device.event_callback({"event": "state", "state": value, "session": sid, **fields})


def test_new_button_start_pause_resume_stop_is_ordered_and_deduplicated():
    owner, device = fixture()
    for value in ("RECORDING", "RECORDING", "PAUSED", "PAUSED", "RECORDING", "IDLE", "IDLE"):
        state(device, value, duration=3 if value == "IDLE" else None)
    snapshot = owner.snapshot()
    assert [item["type"] for item in snapshot["events"]] == [
        "recording.started", "recording.paused", "recording.resumed", "recording.stopped"]
    assert [item["cursor"] for item in snapshot["events"]] == [1, 2, 3, 4]
    assert all(item["source"] == "device" and item["connected"] for item in snapshot["events"])
    assert snapshot["events"][-1]["duration"] == 3
    assert len(owner.snapshot(after=3)["events"]) == 1


def test_snapshot_never_invents_start_or_stop_for_existing_outdoor_recording():
    owner, device = fixture()
    ticket = owner.command_started(device, "AT+GSTAT")
    owner.command_finished(device, ticket, {"ok": True, "data": {"state": "RECORDING", "session": SID}})
    assert owner.snapshot()["events"] == []
    for value in ("PAUSED", "RECORDING", "IDLE"):
        state(device, value)
    assert owner.snapshot()["events"] == []
    state(device, "RECORDING", NEXT)
    assert owner.snapshot()["events"][0]["session_id"] == NEXT


def test_local_rest_start_before_or_after_reply_is_not_physical_dictation():
    for response_first in (False, True):
        owner, device = fixture()
        ticket = owner.command_started(device, "AT+START=normal")
        response = {"ok": True, "data": {"session": SID}}
        if response_first:
            owner.command_finished(device, ticket, response)
        state(device, "RECORDING")
        if not response_first:
            owner.command_finished(device, ticket, response)
        state(device, "IDLE")
        assert [item["source"] for item in owner.snapshot()["events"]] == ["command", "command"]
        state(device, "RECORDING", NEXT)
        assert owner.snapshot()["events"][-1]["source"] == "device"


def test_uncertain_start_keeps_late_event_excluded_but_explicit_rejection_does_not():
    owner, device = fixture()
    ticket = owner.command_started(device, "AT+START")
    owner.command_finished(device, ticket, failed=True)
    state(device, "RECORDING")
    assert owner.snapshot()["events"][-1]["source"] == "command"
    owner, device = fixture()
    ticket = owner.command_started(device, "AT+START")
    owner.command_finished(device, ticket, {"ok": False})
    state(device, "RECORDING")
    assert owner.snapshot()["events"][-1]["source"] == "device"


def test_rtc_stream_is_never_a_physical_recording():
    owner, device = fixture()
    state(device, "STREAMING")
    state(device, "IDLE")
    device._pinespeak_rtc_active = True
    state(device, "RECORDING", NEXT)
    state(device, "IDLE", NEXT)
    assert owner.snapshot()["events"] == []


def test_prior_callback_is_preserved_and_failures_are_bounded_diagnostics():
    received = []
    def prior(event):
        received.append(event)
        raise RuntimeError("private provider data must not leak")
    owner, device = fixture(callback=prior)
    owner.attach(device)
    state(device, "RECORDING")
    snapshot = owner.snapshot()
    assert len(received) == 1 and len(snapshot["events"]) == 1
    assert snapshot["errors"] == 1 and snapshot["last_error"] == "previous_callback_failed"
    assert "private provider" not in json.dumps(snapshot)


def test_disconnect_reconnect_changes_epoch_even_between_reads_and_stops_identity():
    owner, device = fixture()
    baseline = owner.snapshot()
    state(device, "RECORDING")
    device.is_connected = False
    owner.connection(device, False)
    device.is_connected = True
    owner.connection(device, True)
    state(device, "IDLE")
    snapshot = owner.snapshot()
    assert snapshot["connected"] is True
    assert snapshot["connection_epoch"] == baseline["connection_epoch"] + 2
    assert [item["type"] for item in snapshot["events"]] == ["recording.started"]


def test_replaced_device_cannot_emit_events_into_current_owner():
    owner, old = fixture()
    state(old, "RECORDING")
    replacement = SimpleNamespace(is_connected=True, event_callback=None)
    owner.get_existing = lambda: replacement
    owner.attach(replacement)
    ticket = owner.command_started(replacement, "AT+GSTAT")
    owner.command_finished(replacement, ticket, {"ok": True, "data": {"state": "IDLE"}})
    state(old, "IDLE")
    state(replacement, "RECORDING", NEXT)
    assert [item["session_id"] for item in owner.snapshot()["events"]] == [SID, NEXT]


def test_bounded_journal_reports_lost_cursor_and_returns_copies():
    owner, device = fixture(capacity=2)
    state(device, "RECORDING")
    state(device, "IDLE")
    state(device, "RECORDING", NEXT)
    snapshot = owner.snapshot(after=0)
    assert snapshot["gap"] is True and snapshot["oldest_cursor"] == 2
    assert len(snapshot["events"]) == 2 and snapshot["cursor"] == 3
    snapshot["events"][0]["session_id"] = "changed"
    assert owner.snapshot(after=1)["gap"] is False
    assert owner.snapshot(after=1)["events"][0]["session_id"] == SID
    assert owner.snapshot(after=20)["gap"] is True


def test_invalid_events_never_become_capture_sessions_or_expose_extra_data():
    owner, device = fixture()
    state(device, "RECORDING", "../../private")
    state(device, "not-a-state")
    device.event_callback({"event": "mark", "session": SID, "secret": "hidden"})
    snapshot = owner.snapshot()
    assert snapshot["events"] == [] and snapshot["errors"] == 2
    assert "hidden" not in json.dumps(snapshot)


def test_status_reply_cannot_overwrite_newer_recording_event():
    owner, device = fixture()
    ticket = owner.command_started(device, "AT+GSTAT")
    state(device, "RECORDING")
    owner.command_finished(device, ticket, {"ok": True, "data": {"state": "IDLE", "session": None}})
    assert owner.snapshot()["state"] == "RECORDING"
    state(device, "IDLE")
    assert owner.snapshot()["events"][-1]["type"] == "recording.stopped"


def test_http_journal_reads_do_not_connect_or_issue_commands():
    class Existing:
        is_connected = False
        event_callback = None
        async def connect(self, *args, **kwargs):
            raise AssertionError("Observation must never connect")
        async def send_command(self, *args, **kwargs):
            raise AssertionError("Observation must never send commands")
    device = Existing()
    app = FastAPI()
    owner = install(app, lambda: device)
    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/button-events?after=0")
            assert response.status_code == 200
            data = response.json()
            assert data["connected"] is False and data["events"] == []
            assert data["boot_id"] == owner.boot_id
            assert (await client.get("/api/button-events?after=-1")).status_code == 422
    asyncio.run(check())


def test_unknown_initial_state_never_treats_outdoor_resume_as_new_press():
    device = SimpleNamespace(is_connected=True, event_callback=None)
    owner = ButtonEvents(lambda: device)
    owner.attach(device)
    state(device, "RECORDING")
    state(device, "IDLE")
    assert owner.snapshot()["events"] == []
    state(device, "RECORDING", NEXT)
    assert owner.snapshot()["events"][0]["session_id"] == NEXT


def test_a_button_that_is_held_is_no_silence():
    """Firmware 1.0.11 tells of the press at once: no countdown, no music, and only the button ends the recording."""
    now = [1000.0]
    device = SimpleNamespace(is_connected=True, event_callback=None)
    owner = ButtonEvents(lambda: device, clock=lambda: now[0])
    owner.attach(device)
    owner.command_finished(device, owner.command_started(device, "AT+GSTAT"), {"ok": True, "data": {"state": "IDLE"}})
    state(device, "RECORDING")
    button = lambda status: device.event_callback({"event": "button", "status": status})  # noqa: E731

    def still(seconds, levels=(0,) * 13):
        for _ in range(round(seconds / .2)):
            now[0] += .2
            owner.audio_vis(device, bytes(levels))
        quiet = owner.audio_activity["quiet_since"]
        return None if quiet is None else round(now[0] - quiet, 2)
    voice = [3, 4, 3, 3, 2, 2, 3, 3, 4, 3, 3, 2, 3]
    still(.2, voice)
    assert still(1.8) >= 1.59
    button("down")
    assert owner.audio_activity["quiet_since"] is None  # at once, also when a weak link brings no further levels
    assert still(1.0) is None
    button("up")  # only a click: the silence begins again
    assert still(1.0) == .8
    button("down")
    assert still(5.0) < 1.3  # its end was never heard of: after four seconds it is a silence again
    device.event_callback({"event": "button", "status": "up"})
    assert not [e for e in owner.events if e["type"].startswith("button.")]


def test_music_from_the_computer_does_not_pass_for_speech():
    now = [1000.0]
    device = SimpleNamespace(is_connected=True, event_callback=None)
    owner = ButtonEvents(lambda: device, clock=lambda: now[0])
    owner.attach(device)
    owner.command_finished(device, owner.command_started(device, "AT+GSTAT"), {"ok": True, "data": {"state": "IDLE"}})
    state(device, "RECORDING")

    def hear(*packets):
        for levels in packets:
            now[0] += .2
            owner.audio_vis(device, bytes(levels))
        quiet = owner.audio_activity["quiet_since"]
        return None if quiet is None else round(now[0] - quiet, 2)
    voice, still = [3, 4, 3, 3, 2, 2, 3, 3, 4, 3, 3, 2, 3], [0] * 13
    music = [1, 1, 2, 1, 1, 1, 3, 2, 1, 1, 1, 0, 1], [1, 0, 1, 1, 3, 3, 3, 1, 1, 1, 1, 1, 1]
    assert hear(voice, *[still] * 5) >= .79
    assert hear(music[0]) < .5  # nobody has said that there is music
    owner.expect_music(1.0, 60)
    assert hear(voice, *[still] * 4) < .9 and hear(still, *music, *music) >= 1.59  # the silence goes on under it
    assert hear(voice) is None  # speech at the pendant is speech
    assert hear(still, still) < .5 and hear([0, 0, 0, 0, 2, 2, 2, 0, 0, 0, 0, 0, 0]) < .4  # and before the music begins, soft words count
    hear(*[still] * 6)
    owner.expect_music(None, 60)
    assert hear([2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2]) is None
    owner.expect_music(1.0, 60)
    # A weak link holds everything back for seconds, then something drives past: nobody has spoken, and the silence ends.
    hear(voice, *[still] * 5)
    now[0] += 4.3
    assert .7 < hear(still) < 1.1
    hear(still)
    now[0] += 3
    hum = [1] * 12 + [2], [2, 1, 1, 2, 2, 1, 1, 2, 2, 1, 1, 1, 2], [2] * 12 + [4], [2] * 13, [2, 3, 3, 3, 3, 3, 3, 3, 3, 3, 2, 2, 2], [3] * 13, [3, 3, 3, 3, 2, 3, 2, 2, 2, 3, 2, 3, 3]
    assert hear(*hum) > 2
    assert hear([2, 2, 2, 1, 2, 3, 3, 3, 2, 1, 0, 0, 0], [0, 2, 3, 3, 3, 3, 3, 3, 2, 2, 2, 2, 3]) is None  # as this was said
    now[0] += 61  # a computer that went away
    hear(voice, *[still] * 6)
    assert hear([2] * 13) is None


def test_a_name_that_was_not_known_at_connecting_is_learned_from_the_status():
    """Otherwise every recording is filed under Unknown_Device, and its words never reach a computer."""
    owner, device = fixture()
    for before, after in ((None, "Clip B1FB"), ("Unknown_Device", "Clip B1FB"), ("Clip 7777", "Clip 7777")):
        device._device_name = before
        ticket = owner.command_started(device, "AT+GSTAT")
        owner.command_finished(device, ticket, {"ok": True, "data": {"state": "IDLE", "device": "Clip B1FB"}})
        assert device._device_name == after
    for reply in ({"ok": False}, {"ok": True, "data": None}, None, {"ok": True, "data": {"state": "IDLE", "device": 3}}):
        device._device_name = None
        owner.command_finished(device, owner.command_started(device, "AT+GSTAT"), reply)
        assert device._device_name is None


def test_reconnect_only_marks_the_link_and_never_during_a_recording():
    """The service's next status request reconnects under its own lock; a disconnect from here would cross it."""
    async def scenario():
        async def disconnect():
            raise AssertionError("not from here")
        device = SimpleNamespace(is_connected=True, event_callback=None, _unsynced=False, disconnect=disconnect)
        app = FastAPI()
        owner = install(app, lambda: device)
        owner.attach(device)
        owner.command_finished(device, owner.command_started(device, "AT+GSTAT"), {"ok": True, "data": {"state": "IDLE"}})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
            assert (await client.post("/api/button-events/reconnect")).json() == {"ok": True, "reconnecting": True}
            assert device._unsynced is True
            device._unsynced = False
            state(device, "RECORDING")
            assert (await client.post("/api/button-events/reconnect")).status_code == 409 and device._unsynced is False
    asyncio.run(scenario())
