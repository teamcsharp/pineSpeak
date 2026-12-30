"""Green on the speaker must mean: words spoken now reach the text box."""
import asyncio
import types
from datetime import datetime, timedelta, timezone

import pytest

from pinespeak.nabu_dictation import ExternalDictationRouter
from pinespeak.store import Store
from tests.test_nabu_dictation import _auth, nabu_app  # noqa: F401
from tests.test_nabu_never_lost import controller_class  # noqa: F401

GREEN = (41, 255, 167)


class States(dict):
    def set(self, entity, state, **attributes):
        self[entity] = types.SimpleNamespace(state=state, attributes=attributes)


def build(mod):
    c = mod.NabuDictationController(
        types.SimpleNamespace(states=States()), types.SimpleNamespace(options={"nabu_dictation_mode": True}))
    c.hass.states.set(mod.NABU_SATELLITE_ENTITY, "idle")
    c.hass.states.set(mod.NABU_LED_ENTITY, "off")
    c.missing, c.writes = None, []

    async def check():
        return c.missing if c.enabled else "assistant"

    async def led(on):
        c.writes.append(on)
        c.hass.states.set(mod.NABU_LED_ENTITY, "on" if on else "off", rgb_color=GREEN if on else None)
    c._check_ready, c._set_led = check, led
    return c


def test_ring_is_green_only_while_everything_answers(controller_class):  # noqa: F811
    mod = controller_class

    async def main():
        c = build(mod)
        await c.async_update_ready()
        assert not c.ready and c.writes == []  # one good answer is not enough
        await c.async_update_ready()
        assert c.ready and c._led_is_green()
        for reason in ("pc", "locked", "speech", "pinespeak", "muted", "speaker"):
            c.missing = reason
            await c.async_update_ready()
            assert not c.ready and not c._led_is_green() and c.not_ready_reason == reason
            c.missing = None
            await c.async_update_ready()
            assert not c._led_is_green()
            await c.async_update_ready()
            assert c._led_is_green()
        c.enabled = False
        await c.async_update_ready()
        assert not c._led_is_green()
    asyncio.run(main())


def test_a_ring_left_green_is_corrected_and_other_colours_are_left_alone(controller_class):  # noqa: F811
    async def main():
        c = build(controller_class)
        c.enabled = False
        c.hass.states.set(controller_class.NABU_LED_ENTITY, "on", rgb_color=GREEN)
        await c.async_update_ready()
        assert c.writes == [False]
        c.hass.states.set(controller_class.NABU_LED_ENTITY, "on", rgb_color=(24, 187, 242))
        await c.async_update_ready()
        assert c.writes == [False]
    asyncio.run(main())


def test_ring_goes_out_when_home_assistant_stops(controller_class):  # noqa: F811
    async def main():
        c = build(controller_class)
        await c.async_update_ready()
        await c.async_update_ready()
        await c._handle_stop()
        assert not c._led_is_green()
    asyncio.run(main())


def test_double_press_switches_the_mode_and_triple_press_opens_the_notebook(controller_class):  # noqa: F811
    c = build(controller_class)
    did = []
    c.async_set_mode = lambda on, announce: did.append("mode")
    c.async_open_notebook = lambda: did.append("notebook")
    c.hass.async_create_task = lambda value: None
    for seconds, kind in enumerate(("double_press", "triple_press", "long_press")):
        at = datetime.now(timezone.utc) + timedelta(milliseconds=seconds)
        new = types.SimpleNamespace(state=at.isoformat(), attributes={"event_type": kind})
        type(c)._handle_button_state_change(c, types.SimpleNamespace(data={"old_state": types.SimpleNamespace(state="earlier"), "new_state": new}))
    assert did == ["mode", "notebook"]


def test_notebook_opens_once_on_the_pc_in_use(router):
    router.poll("laptop", idle_seconds=400)
    router.poll("desk", idle_seconds=0)
    assert router.request_notebook("pendant", "boot:7")["accepted"]
    assert router.poll("laptop", idle_seconds=400)["notebook"] is None
    assert router.poll("desk", idle_seconds=0)["notebook"] == {"source": "pendant"}
    assert router.poll("desk", idle_seconds=0)["notebook"] is None
    assert not router.request_notebook("pendant", "boot:7")["accepted"]
    router.request_notebook("nabu")
    router._notebook["at"] -= 6  # nobody was there in time
    assert router.poll("desk", idle_seconds=0)["notebook"] is None


def test_notebook_route_needs_write_and_device(nabu_app):  # noqa: F811
    from fastapi.testclient import TestClient
    from pinespeak.api import BASE
    with TestClient(nabu_app[0]) as client:
        assert client.post(BASE + "/nabu/notebook").status_code == 401
        assert client.post(BASE + "/nabu/notebook", headers={"Authorization": "Bearer nabu-reader-tok"}).status_code == 403
        assert client.post(BASE + "/nabu/notebook", headers={"Authorization": "Bearer nabu-voice-tok"}).json()["accepted"]


def test_replayed_press_after_a_reconnect_does_not_switch_the_mode(controller_class):  # noqa: F811
    c = build(controller_class)
    now = datetime.now(timezone.utc)
    switched = []
    c.async_set_mode = lambda on, announce: switched.append(on)
    c.hass.async_create_task = lambda value: None

    def press(old, at):
        new = types.SimpleNamespace(state=at.isoformat(), attributes={"event_type": "double_press"})
        event = types.SimpleNamespace(data={"old_state": types.SimpleNamespace(state=old), "new_state": new})
        type(c)._handle_button_state_change(c, event)
        c._last_toggle_mono = 0.0
    press("unavailable", now - timedelta(minutes=13))
    assert switched == []
    press("earlier", now)
    assert switched == [False]
    press("unavailable", now)  # the same press again after a quick reconnect
    assert switched == [False]


@pytest.fixture
def router(tmp_path):
    r = ExternalDictationRouter(Store(tmp_path / "s.sqlite"))
    r.set_mode("dictation")
    return r


def test_the_receiving_pc_must_be_there_and_unlocked(router):
    assert router.not_ready() == "pc"
    router.poll("desk", idle_seconds=0, can_insert=True)
    assert router.not_ready() is None
    router.note_active_pc("desk", idle_seconds=0)  # a report without the field keeps the last answer
    assert router.not_ready() is None
    router.poll("desk", idle_seconds=0, can_insert=False)
    assert router.not_ready() == "locked"
    router.poll("desk", idle_seconds=0, can_insert=True)
    router.seen_pcs["desk"]["last_seen"] -= 4
    assert router.not_ready() == "pc"
    router.poll("other", idle_seconds=500, can_insert=True)
    assert router.not_ready() == "pc"  # words would still wait for the silent PC
    router.poll("desk", idle_seconds=0)
    router.set_mode("assistant")
    assert router.not_ready() == "mode"


def test_ready_route_follows_mode_pc_and_speech_engine(nabu_app, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from pinespeak import adapters, api
    status, clock = {"value": "ok"}, {"now": 100.0}

    async def health(self):
        if status["value"] is None:
            raise OSError("down")
        return {"status": status["value"]}
    monkeypatch.setattr(adapters.WhisperAdapter if hasattr(adapters, "WhisperAdapter") else next(
        v for v in vars(adapters).values() if hasattr(v, "transcribe_pcm")), "health", health)
    monkeypatch.setattr(api, "time", types.SimpleNamespace(
        monotonic=lambda: clock["now"], time=api.time.time, perf_counter=api.time.perf_counter, sleep=api.time.sleep))
    app, _ = nabu_app
    voice = _auth("nabu-voice-tok")
    with TestClient(app) as client:
        reason = lambda: client.get(api.BASE + "/nabu/ready", headers=voice).json()["reason"]
        assert client.get(api.BASE + "/nabu/ready").status_code == 401
        assert reason() == "mode"
        client.post(api.BASE + "/nabu/mode", json={"mode": "dictation"}, headers=voice)
        assert reason() == "pc"
        poll = {"client_instance": "desk-pc-0123456789", "idle_seconds": 0, "can_insert": True}
        assert client.post(api.BASE + "/dictations/poll", json=poll, headers=voice).status_code == 200
        assert reason() is None
        for bad in (None, "loading model"):
            status["value"] = bad
            clock["now"] += 3
            assert reason() == "speech"
        status["value"] = "ok"
        clock["now"] += 3
        assert reason() is None
        client.post(api.BASE + "/dictations/poll", json={**poll, "can_insert": False}, headers=voice)
        assert reason() == "locked"


def test_green_gets_dimmer_and_brighter_with_the_volume(controller_class):  # noqa: F811
    mod = controller_class

    async def main():
        c = build(mod)
        shown = []

        async def led(on):
            shown.append(c._led_brightness())
            c.hass.states.set(mod.NABU_LED_ENTITY, "on", rgb_color=GREEN, brightness=shown[-1] - 1)
        c._set_led = led

        async def volume(*levels):
            for level in levels:
                c.hass.states.set(mod.NABU_PLAYER_ENTITY, "idle", volume_level=level)
                await c.async_update_ready()
        await volume(1.0, 1.0, 1.0)
        assert shown == [180]
        await volume(0.7, 0.5, 0.3)  # still turning: the speaker is drawing the volume
        assert shown == [180]
        await volume(0.3, 0.3, 0.3)
        assert len(shown) == 2 and 64 < shown[1] < 120
        await volume(0.0, 0.0)
        assert shown[-1] == 64  # silent, but still visibly green
        await volume(None, None)
        assert len(shown) == 3  # an unknown volume changes nothing
        await volume(1.0, 1.0)
        assert shown[-1] == 180
    asyncio.run(main())


def test_the_ring_is_blue_during_casual_speak(controller_class):  # noqa: F811
    mod = controller_class

    async def main():
        c = build(mod)
        calls = []

        async def call(domain, service, data, blocking=False):
            calls.append(data.get("rgb_color"))
            c.hass.states.set(mod.NABU_LED_ENTITY, "on" if service == "turn_on" else "off", rgb_color=data.get("rgb_color"), brightness=data.get("brightness"))
        c.hass.services = types.SimpleNamespace(async_call=call)
        del c._set_led
        for casual in (False, True, False, True):
            c.casual = casual
            for _ in range(3):
                await c.async_update_ready()
        assert calls == [mod.DICTATION_LED_RGB, mod.CASUAL_LED_RGB] * 2  # each change once
        c.missing = "speech"
        await c.async_update_ready()
        assert calls[-1] is None and len(calls) == 5
        c.hass.states.set(mod.NABU_LED_ENTITY, "on", rgb_color=(24, 187, 242))  # the speaker's own colour
        await c.async_update_ready()
        assert len(calls) == 5
    asyncio.run(main())


def test_casual_speak_needs_no_computer_for_the_light(nabu_app):  # noqa: F811
    from fastapi.testclient import TestClient
    from pinespeak import api
    from pinespeak.casual import Casual
    app = nabu_app[0]
    voice = {"Authorization": "Bearer nabu-voice-tok"}
    with TestClient(app) as client:
        client.post(api.BASE + "/nabu/mode", json={"mode": "dictation", "device_id": "Nabu_09f8a8"}, headers=voice)
        ask = lambda: client.get(api.BASE + "/nabu/ready", headers=voice).json()  # noqa: E731
        assert (ask()["reason"], ask()["casual"]) == ("pc", False)
        speech = Casual(app.state.store)
        speech.switch(devices=["pendant"])
        assert ask()["casual"] is False
        speech.switch(devices=["nabu"])
        assert ask()["casual"] is True and ask()["reason"] in (None, "speech")
