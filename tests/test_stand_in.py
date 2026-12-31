"""What others hear in place of your voice while the pendant or Nabu records."""
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as service  # noqa: E402


def test_only_sensible_choices_are_kept():
    s = service.StandIn({"style": "nonsense", "volume": 9, "level": float("nan"), "follow": "yes", "mic": 4, "other": 1})
    assert s.settings == {"style": "off", "volume": 1.0, "level": 1.0, "follow": True, "everywhere": True, "talkback": False, "tinkle": False, "mic": "", "folder": s.SONGS, "file": "", "tune": s.TUNES}
    s.change({"level": .4})
    assert s.settings["level"] == .4
    s.change({"style": "wah", "volume": 0.25, "folder": ' "D:\\Songs" '})
    assert (s.settings["style"], s.settings["volume"], s.settings["folder"]) == ("wah", 0.25, "D:\\Songs")


def test_a_sound_is_adjusted_and_plays_while_its_settings_are_open():
    s = service.StandIn({"style": "violin", "tune": {"violin": {"speed": 9, "drums": .8, "tone": "x", "other": 1}, "wah": {"speed": 1}}})
    assert s.settings["tune"]["violin"] == {**s.TUNES["violin"], "speed": 1.6, "drums": .8}
    s.change({"tune": {"violin": {"room": 0}, "lofi": {"drums": .2}}})
    assert s.settings["tune"]["violin"]["drums"] == .8 and s.settings["tune"]["violin"]["room"] == 0 and s.settings["tune"]["lofi"] == {"speed": 1.0, "drums": .2}
    assert service.StandIn(s.settings).settings == s.settings  # it is still so after a restart
    s.change({"tune": {"violin": None}})
    assert s.settings["tune"]["violin"] == s.TUNES["violin"] and s.TUNES["lofi"]["drums"] == 1.0
    assert s.wait("", 0)["trying"] is False
    s.change({"trying": True})
    assert s.wait("", 0)["trying"] is True
    s._trying -= 9  # the window vanished without a word
    assert s.wait("", 0)["trying"] is False
    s.change({"trying": True})
    s.change({"trying": False})
    assert s.wait("", 0)["trying"] is False and "trying" not in s.settings


def test_a_recording_is_told_at_once_and_ends_by_itself(tmp_path):
    s = service.StandIn({"style": "wah"})
    speakers = service.CaptureMute(tmp_path / "s.json", False, object(), partner=service.CaptureMute(tmp_path / "m.json", True, object(), partner=s))
    first = s.wait("", 0)
    assert first["recording"] is False and first["settings"]["style"] == "wah" and first["preview"] is False
    got = []
    waiting = threading.Thread(target=lambda: got.append((s.wait(first["known"], 5), time.monotonic())))
    waiting.start()
    time.sleep(.1)
    began = time.monotonic()
    speakers.hold("clip", .4)
    waiting.join(3)
    assert got[0][0]["recording"] is True and got[0][1] - began < .1
    over = s.wait(got[0][0]["known"], 5)  # the end was lost: it does not stay on
    assert over["recording"] is False and .25 < time.monotonic() - began < 1.5
    s.change({"preview": True})
    tried = s.wait(over["known"], 1)
    assert tried["preview"] is True and s.wait(tried["known"], .05)["preview"] is False


def test_it_is_started_when_needed_and_not_over_and_over():
    started = []
    s = service.StandIn({}, lambda: started.append(1))
    s.keep_running()
    assert not started
    s.change({"style": "melody"})
    s.keep_running()
    assert len(started) == 1
    s.told({"live": True})
    s._launched = -99
    s.keep_running()
    assert len(started) == 1 and s.live
    s.seen_at -= 60
    s.keep_running()
    assert len(started) == 2 and not s.live


def test_songs_are_finished_ones_and_change(tmp_path):
    for name in ("a_mix.mp3", "a_input.mp3", "notes.txt", "one/mix.mp3", "one/01-Track 1.wav", "one/retro-capture-mp3-1.mp3", "one/theme.wav"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x" * 250_000)
    s = service.StandIn({"style": "songs", "folder": str(tmp_path)})
    heard = [s.song()["name"] for _ in range(40)]
    assert set(heard) == {"a_mix.mp3", "mix.mp3", "theme.wav"} and all(a != b for a, b in zip(heard, heard[1:]))
    s.change({"style": "file", "file": str(tmp_path / "notes.txt")})
    assert s.song() is None
    s.change({"file": str(tmp_path / "one/theme.wav")})
    assert s.song()["name"] == "theme.wav"
    s.change({"style": "songs", "folder": str(tmp_path / "gone")})
    assert s.song() is None


def test_your_own_microphone_stays_shut_unless_only_pinespeak_listens(monkeypatch):
    names = {1: "PineSpeak", 2: "Discord"}
    heard = {"{0.0.1.00000000}.{real}": {1}, "{0.0.1.00000000}.{desk}": {1, 2}, "{0.0.1.00000000}.{idle}": set(), "{0.0.1.00000000}.{steam}": {2}}
    monkeypatch.setattr(service, "program_of", names.get)
    monkeypatch.setattr(service, "sound_devices", lambda kind: [{"id": "{0.0.1.00000000}.{STEAM}", "maker": "Steam Streaming Microphone"}])
    monkeypatch.setattr(service.WindowsMicrophones, "ids", lambda self: list(heard))
    mics = service.StandInMicrophones.__new__(service.StandInMicrophones)
    mics.stand_in, mics.listeners = types.SimpleNamespace(live=True), heard.get
    assert [d[-6:] for d in mics.ids()] == ["{desk}", "{idle}"]
    mics.stand_in.live = False
    assert len(mics.ids()) == 4


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_the_notebook_gets_the_whole_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "pinelink_data_dir", lambda: tmp_path)
    me = types.SimpleNamespace(every_program=types.SimpleNamespace(active=False), stand_in=service.StandIn({}), win32=types.SimpleNamespace(is_win=True), anxiety=types.SimpleNamespace(sounds=[]), mic_mute=types.SimpleNamespace(enabled=True))
    me.voice_state = lambda: service.PineLinkService.voice_state(me)
    ask = lambda sub, method="GET", query="", body=None: service.PineLinkService.voice_request(me, sub, method, query, body or {})
    status, now = ask("/local/voice", "POST", body={"style": "robot"})  # the microphones are only looked at
    assert status == 200 and now["settings"]["style"] == "robot" and now["discord"] in ("", "real", "virtual") and isinstance(now["others"], list)
    assert json.loads((tmp_path / "config.json").read_text())["stand_in"]["style"] == "robot" and service.load_config()["stand_in"]["style"] == "robot"
    assert ask("/local/voice/status", "POST", body={"live": True})[0] == 200 and me.stand_in.live
    assert ask("/local/voice/none")[0] == 404


def test_the_bubble_is_told_what_others_hear_once_and_when_it_ends():
    s, shown = service.StandIn({"style": "songs"}), []
    s.show = shown.append
    for playing in ("", "", "Live at the Pines, part 2.MP3", "Live at the Pines, part 2.MP3", "Nanny", "", ""):
        s.told({"live": True, "playing": playing})
    s.told({"live": True})  # an older window program does not say it
    assert shown == ["", "Live at the Pines, part 2", "Nanny", ""]


def font(ranges, picture=0, kind=(3, 1)):
    import struct
    n, ends, starts = len(ranges), [b for _, b in ranges], [a for a, _ in ranges]
    sub = struct.pack(">HHHHHHH", 4, 0, 0, n * 2, 0, 0, 0) + struct.pack(f">{n}H", *ends) + b"\0\0" + struct.pack(f">{n}H", *starts)
    cmap, os2 = struct.pack(">HHHHI", 0, 1, *kind, 12) + sub, bytes(32) + bytes([picture]) + bytes(20)
    at = 12 + 32
    return b"\0\1\0\0" + struct.pack(">HHHH", 2, 0, 0, 0) + b"cmap" + struct.pack(">III", 0, at, len(cmap)) + b"OS/2" + struct.pack(">III", 0, at + len(cmap), len(os2)) + cmap + os2


def test_only_fonts_with_letters_write_a_name():
    whole = [(32, 126), (0xFFFF, 0xFFFF)]
    assert service.can_write(font(whole))
    assert not service.can_write(font(whole, picture=5))
    assert not service.can_write(font(whole, kind=(3, 0)))  # signs in the place of letters
    assert not service.can_write(font([(65, 90), (0xFFFF, 0xFFFF)]))  # capitals only
    assert not service.can_write(b"") and not service.can_write(font(whole)[:60]) and not service.can_write(b"wOF2" + bytes(80))


@pytest.mark.parametrize("virtual, real, muted", [
    ({"Discord"}, {"PineSpeak", "vidBox"}, False),  # a recorder on the same microphone does not silence the stand-in
    ({"Discord"}, {"PineSpeak"}, False),
    (set(), {"PineSpeak"}, False),
    (set(), {"PineSpeak", "vidBox"}, True),  # nobody hears the stand-in
    ({"Discord"}, {"PineSpeak", "Zoom"}, True),  # a call on the real microphone would hear your words
    (set(), {"PineSpeak", "Discord"}, True),
    ({"Discord"}, {"vidBox"}, True),  # not the one it is made from
])
def test_the_microphone_the_stand_in_is_made_from_stays_open(monkeypatch, virtual, real, muted):
    who = {"virtual": virtual, "real": real}
    mics = service.StandInMicrophones.__new__(service.StandInMicrophones)
    mics.stand_in = types.SimpleNamespace(live=True)
    mics.listeners = lambda device: who[device]
    monkeypatch.setattr(service.WindowsMicrophones, "ids", lambda self: ["virtual", "real"])
    monkeypatch.setattr(service, "sound_devices", lambda kind: [{"id": "virtual", "maker": "Steam Streaming Microphone"}, {"id": "real", "maker": "Arctis"}])
    monkeypatch.setattr(service, "program_of", lambda pid: pid)
    assert mics.ids() == (["real"] if muted else [])


def test_the_level_is_looked_at_each_time_the_virtual_microphone_opens():
    s, done = service.StandIn({"style": "wah"}), threading.Semaphore(0)
    s.opened = done.release
    for live in (False, True, True, False, True):
        s.told({"live": live})
    assert done.acquire(timeout=2) and done.acquire(timeout=2) and not done.acquire(timeout=.1)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_only_a_boosted_virtual_microphone_is_turned_down(monkeypatch):
    levels, was = {"steam": 30.0, "vb": -4.0, "real": 12.0}, []

    class Mics:
        def _volume(self, device, slot, types, *args):
            if slot == 8:
                args[0]._obj.value = levels[device]
            else:
                was.append((device, slot, args[0]))

        def close(self):
            was.append("closed")
    monkeypatch.setattr(service, "WindowsMicrophones", Mics)
    monkeypatch.setattr(service, "sound_devices", lambda kind: [{"id": "steam", "maker": "Steam Streaming Microphone", "on": True}, {"id": "vb", "maker": "VB-Audio Cable", "on": True},
                                                               {"id": "real", "maker": "Arctis", "on": True}, {"id": "off", "maker": "Steam Streaming Microphone", "on": False}])
    monkeypatch.setattr(Mics, "match_format", lambda self, like, device: was.append((like, device)), raising=False)
    service.natural_sound()
    assert was == [("steam", 6, 0.0), ("steam", "steam"), "closed"]


def test_the_level_of_what_others_hear_goes_to_the_bubble():
    said = []
    me = types.SimpleNamespace(stand_in=service.StandIn({}), events=types.SimpleNamespace(publish=lambda *a: said.append(a)))
    ask = lambda bars: service.PineLinkService.voice_request(me, "/local/voice/level", "POST", "", {"bars": bars})[0]  # noqa: E731
    assert ask([0, 41.6, 100]) == 200 and said == [("voice.level", {"bars": [0, 42, 100]})]
    assert [ask(bad) for bad in (None, "9", [101], [True], [float("nan")], [1] * 33)] == [400] * 6 and len(said) == 1


def test_other_small_windows_are_listed_for_the_widgets_size():
    for found in service.small_windows():
        assert set(found) == {"name", "x", "y", "width", "height"} and found["name"].lower() != "pinespeak"
        assert 32 <= found["width"] <= 640 and .75 <= found["width"] / found["height"] <= 1.34


class Audio:
    now = {0: "REAL", 1: "REAL", 2: "HEADSET"}
    gone: set = set()

    def default_of(self, flow, role):
        return self.now.get(role)

    def set_default(self, device, role):
        if device in self.gone:
            raise OSError("not there")
        self.now[role] = device


def test_every_program_gets_the_virtual_microphone_only_while_it_works(tmp_path):
    devices = lambda kind: [{"id": "real", "name": "Desk (A)", "maker": "A", "on": True}, {"id": "headset", "name": "Headset (B)", "maker": "B", "on": True},  # noqa: E731
                            {"id": "VIRT", "name": "Microphone (Steam Streaming Microphone)", "maker": "Steam Streaming Microphone", "on": True}]
    marker, live = tmp_path / "before.json", {"live": True}
    Audio.now, Audio.gone = {0: "REAL", 1: "REAL", 2: "HEADSET"}, set()

    def start(style="wah"):
        s = service.StandIn({"style": style})
        s.told(dict(live))
        e = service.EveryProgram(s, marker, Audio, devices)
        e._began -= 60
        return s, e
    s, e = start()
    e.step()
    assert set(Audio.now.values()) == {"VIRT"} and e.active and json.loads(marker.read_text()) == {"0": "REAL", "1": "REAL", "2": "HEADSET"}
    assert s.wait("")["settings"]["mic"] == "Headset (B)" and s.settings["mic"] == ""  # it is never made from itself
    Audio.now[0] = "OTHER"  # another microphone was plugged in, and Windows took it
    e.step()
    assert Audio.now[0] == "VIRT" and e.before[0] == "OTHER"
    s.change({"everywhere": False})
    e.step()
    assert Audio.now == {0: "OTHER", 1: "REAL", 2: "HEADSET"} and not e.active and not marker.exists()
    s.change({"everywhere": True})
    e.step()
    # PineLink was ended hard: the next start knows what was there before, and waits for the window program.
    s, e = start()
    s.status = {}
    e._began = time.monotonic()
    e.step()
    assert Audio.now[1] == "VIRT"
    e._began -= 60
    Audio.gone = {"REAL"}
    e.step()
    assert Audio.now == {0: "OTHER", 1: "VIRT", 2: "HEADSET"} and e.before == {1: "REAL"}
    Audio.gone = set()
    s.told({"live": True})
    e.step(ending=True)
    assert Audio.now[1] == "REAL" and not marker.exists()
    s, e = start("off")
    e.step()
    assert Audio.now[1] == "REAL"


def test_talkback_keeps_the_speakers_on_only_while_it_can_be_heard(tmp_path):
    class Speakers:
        state = {"desk": False}
        ids = lambda self: ["desk"]
        muted = lambda self, d: self.state[d]
        set_muted = lambda self, d, on: self.state.update({d: on})
    s, mine = service.StandIn({"style": "chorus"}), Speakers()
    mute = service.CaptureMute(tmp_path / "s.json", True, mine)
    mute.unless = lambda: s.talks_back
    s.told({"live": True})
    mute.hold("clip", 9)
    mute.step()
    assert mine.state["desk"] and s.settings["talkback"] is False
    s.settings = s.clean({"talkback": True}, s.settings)  # switched on in the middle of a recording
    assert mute.step() == 0.25 and not mine.state["desk"]
    for gone in ({"style": "off"}, {"style": "silence"}):
        s.settings = s.clean(gone, s.settings)
        mute.step()
        assert mine.state["desk"]
        s.settings = s.clean({"style": "chorus"}, s.settings)
        mute.step()
        assert not mine.state["desk"]
    s.told({"live": False})  # nothing plays: the speakers are quiet as asked
    mute.step()
    assert mine.state["desk"]
    mute.release("clip")
    assert mute.step() is None and not mine.state["desk"]


def test_random_gives_every_recording_another_sound(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp3"
    clip.write_bytes(b"x")
    s = service.StandIn({"style": "random", "folder": str(tmp_path)})
    s.anxiety = types.SimpleNamespace(sounds=[{"id": "a", "name": "From a link"}], path=lambda key: clip, chosen=lambda: None)
    s._look_for_songs()
    everything = {*s.MADE, "songs", "file"}
    monkeypatch.setattr(s, "REST", 0.0)
    heard = []
    for _ in range(3 * len(everything)):
        first = s.wait("", 0)["settings"]["style"]
        s.hold("pendant", 60)
        assert s.wait("", 0)["settings"]["style"] == first  # it stays the same while it is heard
        heard.append(first)
        s.release("pendant")
        s.wait("", 0)
        s.wait("", 0)
    n = len(everything)
    assert all(set(heard[k:k + n]) == everything for k in (0, n, 2 * n)) and all(a != b for a, b in zip(heard, heard[1:]))
    assert s.settings["style"] == "random" and s.settings["file"] == ""  # what is kept is the choice, not the draw
    s._drawn = ("file", str(clip))
    assert s.song() == {"path": str(clip), "name": "From a link"}
    clip.unlink()
    assert s.song() is None and s._drawn != ("file", str(clip))  # what cannot be played is passed over
    s._drawn = ("radio", "")
    s.told({"live": True, "trouble": "Pine Box radio is not answering. Trying again"})
    assert s._drawn != ("radio", "")


def test_the_next_random_sound_is_drawn_after_the_last_one_has_faded(monkeypatch):
    s = service.StandIn({"style": "random"})
    monkeypatch.setattr(s, "REST", 0.3)
    s.hold("nabu", 60)
    now = s.wait("", 0)
    s.release("nabu")
    ended = s.wait(now["known"], 2)
    assert ended["recording"] is False and ended["settings"]["style"] == now["settings"]["style"]
    began = time.monotonic()
    after = s.wait(ended["known"], 5)  # it is told by itself
    assert 0.2 < time.monotonic() - began < 2 and after["settings"]["style"] != now["settings"]["style"]
    s.change({"style": "violin"})
    assert s.wait("", 0)["settings"]["style"] == "violin"
