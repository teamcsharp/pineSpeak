"""Speakers go quiet while recording and always come back."""
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as service  # noqa: E402


class Speakers:
    def __init__(self, **muted):
        self.state, self.default, self.unplugged, self.writes = {"desk": False, **muted}, "desk", set(), []

    def default_id(self):
        return self.default

    def muted(self, device):
        return self.state[device]

    def set_muted(self, device, muted):
        if device in self.unplugged:
            raise OSError("gone")
        self.state[device] = muted
        self.writes.append((device, muted))


@pytest.fixture
def make(tmp_path, monkeypatch):
    clock = {"now": 100.0}
    monkeypatch.setattr(service.time, "monotonic", lambda: clock["now"])

    def build(speakers, enabled=True):
        mute = service.CaptureMute(tmp_path / "muted.json", enabled, speakers)
        mute.clock = clock
        return mute
    return build


def test_mutes_for_the_recording_only(make):
    s = Speakers()
    m = make(s)
    m.hold("nabu", 3)
    m.step()
    assert s.state["desk"] and json.loads(m.marker.read_text()) == ["desk"]
    m.hold("clip", 3)
    m.release("nabu")
    m.step()
    assert s.state["desk"]  # the other recording is still running
    m.release("clip")
    assert m.step() is None
    assert not s.state["desk"] and not m.marker.exists()


class Microphones(Speakers):
    def __init__(self, broken=(), **muted):
        super().__init__(**muted)
        self.unplugged = set(broken)

    def ids(self):
        return list(self.state)


Speakers.ids = lambda self: [self.default_id()]


def test_every_microphone_follows_the_same_recordings(tmp_path):
    mics, speakers = Microphones(headset=False, off=True, odd=False, broken={"odd"}), Speakers()
    mic = service.CaptureMute(tmp_path / "mics.json", True, mics)
    sound = service.CaptureMute(tmp_path / "speakers.json", False, speakers, partner=mic)
    sound.hold("nabu", 3)
    mic.step(), sound.step()
    assert mics.state == {"desk": True, "headset": True, "off": True, "odd": False} and not speakers.state["desk"]
    mics.state["headset"] = False  # opened again by hand: left alone
    mic.step()
    assert mics.state["headset"] is False
    sound.release("nabu")
    mics.unplugged.clear()
    mic.step(), mic.step()
    assert mics.state == {"desk": False, "headset": False, "off": True, "odd": False} and not mic.marker.exists()


def test_the_microphone_choice_is_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "pinelink_data_dir", lambda: tmp_path)
    mic, sound = (service.CaptureMute(tmp_path / n, on, Microphones()) for n, on in (("mics.json", True), ("speakers.json", False)))
    shots, heard = types.SimpleNamespace(on=False, then="paste", when="start", area=None, locked=lambda: shots.area), service.StandIn({}, None)
    me = types.SimpleNamespace(mic_mute=mic, capture_mute=sound, snapshots=shots, stand_in=heard, config={}, win32=types.SimpleNamespace(is_win=True))
    ask = lambda body: service.PineLinkService.capture_mute_request(me, body)
    rest = {"screenshot": False, "screenshot_then": "paste", "screenshot_when": "start", "area": None, "area_before": "", "talkback": False, "document": False, "sound_name": False, "supported": True}
    assert ask({}) == {"ok": True, "enabled": False, "microphone": True, **rest}
    assert ask({"microphone": False})["microphone"] is False and ask({"enabled": True}) == {"ok": True, "enabled": True, "microphone": False, **rest}
    assert json.loads((tmp_path / "config.json").read_text())["mute_microphone"] is False and service.load_config()["mute_microphone"] is False
    assert ask({"talkback": True})["talkback"] is True and service.load_config()["stand_in"]["talkback"] is True
    told = []
    me.events = types.SimpleNamespace(publish=lambda name, data: told.append((name, data)))
    me._sounding = {"title": "Lo-fi beat", "font": None}  # the bubble follows at once, in the middle of a recording
    assert ask({"sound_name": True})["sound_name"] is True and service.load_config()["sound_name"] is True
    assert told[-1] == ("voice.playing", {"title": "Lo-fi beat", "font": None, "named": True})
    assert ask({"sound_name": False})["sound_name"] is False and told[-1][1]["named"] is False
    assert ask({"document": True})["document"] is True and service.load_config()["speak_into_document"] is True
    region = {"kind": "region", "left": -1200, "top": 40, "width": 640, "height": 480}
    assert ask({"area": region})["area"] == region and service.load_config()["screenshot_area"] == region
    with pytest.raises(ValueError):
        ask({"area": {"kind": "region", "left": 0, "top": 0, "width": 2, "height": 2}})
    assert shots.area == region and ask({"area": False})["area"] is None and not service.load_config().get("screenshot_area")
    assert ask({})["area_before"] == "the same region" and ask({"area": "again"})["area"] == region  # locked on to again
    ask({"area": False})
    # Choosing what happens with the screenshot also switches it on.
    assert ask({"screenshot_then": "draw"})["screenshot"] is True and shots.then == "draw"
    assert ask({"screenshot": False})["screenshot"] is False and shots.on is False
    assert (service.load_config()["screenshot"], service.load_config()["screenshot_then"]) == (False, "draw")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_windows_lists_its_microphones():
    mics = service.WindowsMicrophones()  # only looked at
    assert all(d.startswith("{0.0.1.") and mics.muted(d) in (True, False) for d in mics.ids())


def test_a_lost_stop_cannot_leave_the_pc_silent(make):
    s = Speakers()
    m = make(s)
    m.hold("nabu", 3)
    m.step()
    m.clock["now"] += 3.1
    m.step()
    assert not s.state["desk"]


def test_a_crash_is_undone_on_the_next_start_even_when_switched_off(make):
    s = Speakers()
    first = make(s)
    first.hold("nabu", 3)
    first.step()
    make(s, enabled=False).step()
    assert not s.state["desk"] and not first.marker.exists()


def test_the_users_own_mute_and_unmute_win(make):
    s = Speakers(desk=True)
    m = make(s)
    m.hold("nabu", 3)
    m.step()
    m.release("nabu")
    m.step()
    assert s.state["desk"] and s.writes == []
    s.state["desk"] = False
    m.hold("nabu", 3)
    m.step()
    s.state["desk"] = False  # turned back on by hand while recording
    m.step()
    assert not s.state["desk"]


def test_switching_off_mid_recording_and_off_by_default(make):
    s = Speakers()
    m = make(s, enabled=False)
    m.hold("nabu", 3)
    m.step()
    assert s.writes == []
    m.set_enabled(True)
    m.step()
    assert s.state["desk"]
    m.set_enabled(False)
    m.step()
    assert not s.state["desk"]


def test_changed_and_unplugged_devices_come_back_too(make):
    s = Speakers(headset=False)
    m = make(s)
    m.hold("nabu", 3)
    m.step()
    s.default = "headset"
    m.step()
    assert s.state == {"desk": True, "headset": True}
    s.unplugged = {"headset"}
    m.release("nabu")
    assert m.step() == 3.0
    assert s.state == {"desk": False, "headset": True} and json.loads(m.marker.read_text()) == ["headset"]
    s.unplugged = set()
    assert m.step() is None and not s.state["headset"]


def test_the_worker_reacts_at_once_and_unmutes_on_exit(tmp_path):
    s = Speakers()
    m = service.CaptureMute(tmp_path / "muted.json", True, s)
    t = threading.Thread(target=m.run, daemon=True)
    t.start()

    def until(value):
        end = time.time() + 2
        while s.state["desk"] is not value and time.time() < end:
            time.sleep(0.005)
        return s.state["desk"] is value
    m.hold("nabu", 30)
    assert until(True)
    m.close()
    t.join(2)
    assert not t.is_alive() and s.state["desk"] is False


def test_a_recording_that_starts_while_the_worker_is_busy_still_mutes(tmp_path):
    s = Speakers()
    m = service.CaptureMute(tmp_path / "muted.json", True, s)
    look, started = m.step, []

    def step():
        wait = look()
        if not started:  # the signal lands after the look and before the wait
            started.append(1)
            m.hold("nabu", 30)
        return wait
    m.step = step
    t = threading.Thread(target=m.run, daemon=True)
    t.start()
    end = time.time() + 5
    while not s.state["desk"] and time.time() < end:
        time.sleep(0.005)
    muted = s.state["desk"]
    m.close()
    t.join(2)
    assert muted and s.state["desk"] is False


def test_only_a_listening_nabu_mutes_and_the_choice_is_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "pinelink_data_dir", lambda: tmp_path)
    (tmp_path / "config.json").write_text(json.dumps({"backup_dir": "X:/keep"}))
    calls = []
    mute = types.SimpleNamespace(enabled=False, hold=lambda k, s: calls.append(("hold", k)),
                                 release=lambda k: calls.append(("release", k)))
    mute.set_enabled = lambda v: setattr(mute, "enabled", v)
    me = types.SimpleNamespace(capture_mute=mute, mic_mute=mute, snapshots=types.SimpleNamespace(on=False, then="paste", when="start", area=None, locked=lambda: None), stand_in=service.StandIn({}), config={}, win32=types.SimpleNamespace(is_win=True), _meet=lambda: None)
    ask = lambda body: service.PineLinkService.capture_mute_request(me, body)
    assert ask({})["enabled"] is False and calls == []
    assert ask({"enabled": True})["enabled"] is True
    assert json.loads((tmp_path / "config.json").read_text()) == {"backup_dir": "X:/keep", "mute_while_recording": True}
    ask({"recording": True}), ask({"recording": False})
    assert calls == [("hold", "pinebox"), ("release", "pinebox")]
    calls.clear()
    stop = types.SimpleNamespace(n=0, wait=lambda _s: None)
    steps = [("listening", 0.1), ("listening", 400), ("transcribing", 0.1), None]
    stop.is_set = lambda: stop.n >= len(steps)

    def post(route, body, timeout=0):
        step = steps[stop.n]
        stop.n += 1
        return 200, {"ok": True, "nabu_mode": "dictation", "next_cursor": 1, "items": [],
                     "activity": step and {"seq": stop.n, "phase": step[0], "age": step[1]}}
    me = types.SimpleNamespace(
        _stop=stop, spark=types.SimpleNamespace(configured=True, post=post), effective_client_instance="x", _meet=lambda: None,
        capture_mute=mute, _ext_dictation_cursor=0, _nabu_activity_seq=0, _seen_ext_ids=set(), nabu_mode="dictation",
        events=types.SimpleNamespace(publish=lambda *a: None),
        win32=types.SimpleNamespace(idle_seconds=lambda: 0, can_insert=lambda: True))
    service.PineLinkService._external_dictation_loop(me)
    assert calls == [("hold", "nabu")] + [("release", "nabu")] * 3
