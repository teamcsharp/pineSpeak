"""The sound that plays on this computer while a silence runs out, until the words are there."""
import shutil
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as service  # noqa: E402


def made(tmp_path, look=lambda source: None, room=lambda on: None):
    cues, backs, fades = [], [], []
    a = service.AnxietySound(tmp_path / "a", {}, look, lambda do, volume=1.0, music=None, back=None, fade=None: (fades.append(fade), backs.append(back), cues.append((do, round(volume, 2)) if music is None else (do, round(volume, 2), round(music, 2)))), room)
    a.backs, a.fades = backs, fades
    (tmp_path / "a").mkdir(exist_ok=True)
    a.sounds = [{"id": "0" * 12, "name": "x", "url": "", "start": 0, "end": 1, "at": 1}]
    a.change({"sound": "0" * 12, "volume": .5, "over": "none", "done": "none", "wait": .5})
    return a, cues


def run(a, *steps):
    now = 100.0
    for step, seconds, more in steps:
        until = now + seconds
        while now < until - 1e-6 and not a.over:
            a.feed({"step": step, **more}, now)
            now += .1


OUT = {"ran_out": True}


def test_it_plays_from_the_silence_until_the_words_are_there(tmp_path):
    a, cues = made(tmp_path)
    run(a, ("done", .3, {}), ("listening", 2, {}), ("pause", .3, {}), ("listening", 1, {}))
    assert not cues  # the words before, and a gap between two words
    run(a, ("pause", 1.5, {}))
    assert cues == [("play", .5)]
    run(a, ("transcribing", 3, OUT))
    assert cues == [("play", .5)] and not a.over
    run(a, ("done", .1, OUT))
    assert cues[1:] == [("end", .5)] and a.over


def test_a_drumroll_as_the_recording_stops_and_the_music_goes_on(tmp_path):
    a, cues = made(tmp_path)
    a.change({"over": "roll", "over_volume": .9})
    run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", 3, OUT))
    assert cues == [("play", .5), ("switch", .9, .5)] and a.playing and not a.over  # once, over the music
    run(a, ("done", .1, OUT))
    assert cues[2:] == [("end", .5)] and a.over
    cues.clear(); a.fresh(); a.change({"done": "bell"})
    run(a, ("listening", 2, {}), ("pause", 1, {}), ("transcribing", 1, OUT), ("done", .1, OUT))
    assert cues == [("play", .5), ("switch", .9, .5), ("over", .9)]
    cues.clear(); a.fresh(); a.change({"done": "none"})
    run(a, ("listening", 2, {}), ("pause", 1, {}), ("done", .1, OUT))  # written down at once
    assert cues == [("play", .5), ("switch", .9, 0), ("end", .5)]
    cues.clear(); a.fresh()
    run(a, ("listening", 2, {}), ("pause", 1, {}), ("transcribing", 2, {"ran_out": False}), ("done", .1, {}))
    assert cues == [("play", .5), ("stop", .5)]  # the button: nothing to hear


def test_the_drumroll_plays_as_the_words_are_typed_and_not_before(tmp_path):
    a, cues = made(tmp_path)
    a.change({"done": "roll", "over_volume": .9})
    run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", 5, OUT))
    assert cues == [("play", .5)]  # the recording has stopped: only the music
    run(a, ("done", .1, OUT))
    assert cues == [("play", .5), ("over", .9)] and a.over
    cues.clear(); a.fresh()
    run(a, ("listening", 2, {}), ("pause", 1, {}), ("done", .1, OUT))  # written down at once
    assert cues == [("play", .5), ("over", .9)]
    cues.clear(); a.fresh()
    run(a, ("listening", 2, {}), ("transcribing", 2, {"ran_out": False}), ("done", .1, {}))
    assert not cues  # the button
    a.fresh()
    run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", 1, OUT), ("failed", .1, OUT))
    assert cues == [("play", .5), ("stop", .5)]  # no words, no drumroll


def test_the_music_goes_on_while_the_words_take_long(tmp_path):
    a, cues = made(tmp_path)
    a.change({"done": "roll", "over_volume": .9})
    run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", 100, {**OUT, "takes": 30}))
    assert cues == [("play", .5)] and not a.over
    run(a, ("transcribing", .5, {**OUT, "soon": .8}), ("done", .1, OUT))
    assert cues == [("play", .5), ("roll", .9), ("over", .9)] and a.over
    page = (Path(__file__).resolve().parents[1] / "pinelink/window/pinespeak-voice.html").read_text("utf-8")
    assert "loop:true}),gain" in page


def test_the_music_begins_so_that_it_ends_with_the_words(tmp_path):
    a, cues = made(tmp_path)
    late = lambda left: {"left": left, "takes": 3.9}
    run(a, ("listening", 2, {}), ("pause", 2, late(1.6)))
    assert cues == [("play", .5)] and a.backs == [5.5]  # what is left of the silence, and the writing down
    run(a, ("listening", 3, {}), ("pause", 3.5, late(3.1)))
    assert a.backs == [5.5, None, 7.0]  # a longer pause the next time
    a.fresh(); a.backs.clear(); a.change({"over": "roll"})
    run(a, ("listening", 2, {}), ("transcribing", .2, {**OUT, "takes": 3.9}))
    assert cues[-1][0] == "switch" and a.backs == [3.9]
    a.change({"begin": "fixed", "back": 7})
    assert a.back(late(1)) == 7
    a.change({"begin": "start"})
    assert a.back(late(1)) is None
    a.change({"begin": "elsewhere"})
    assert a.settings["begin"] == "start"
    a.change({"begin": "auto"})
    assert a.back({}) == 5.0  # an older Spark does not say


def test_a_breath_does_not_start_it_and_it_fades_in(tmp_path):
    a, cues = made(tmp_path)
    a.change({"wait": 1.0})
    for _ in range(3):
        run(a, ("listening", 2, {}), ("pause", .9, {}))  # between two words
    assert not cues
    run(a, ("listening", 2, {}), ("pause", .4, {"quiet": .5, "left": 1.0}))
    assert not cues
    a.feed({"step": "pause", "quiet": 1.0, "left": .5}, 200.0)
    assert cues == [("play", .5)] and a.fades == [.9]
    a.fresh(); cues.clear()
    a.feed({"step": "pause", "quiet": 1.2, "left": 1.8}, 300.0)  # a pause of three seconds: thinking
    assert not cues
    a.feed({"step": "pause", "quiet": 1.5, "left": 1.5}, 300.3)
    assert cues == [("play", .5)]


def test_the_pendant_is_told_of_the_music(tmp_path):
    a, _ = made(tmp_path, lambda: {"step": "done"})
    told = []
    a.expect = lambda after, source: told.append(after)
    a.begun = True
    a._follow_one()
    assert told == [.5, None]


def test_its_choices(tmp_path):
    a, cues = made(tmp_path)
    assert service.AnxietySound(tmp_path / "b", {"over": "drums"}, None, None).settings["done"] == "roll"  # chosen before there was a drumroll
    assert service.AnxietySound(tmp_path / "b", {"over": "drums", "over_volume": .8}, None, None).settings["done"] == "drums"
    kept = lambda saved: (lambda s: (s["over"], s["done"]))(service.AnxietySound(tmp_path / "b", saved, None, None).settings)
    assert kept({}) == kept({"over": "roll", "done": "none", "over_volume": .8}) == ("none", "roll")  # it moves to where the words are typed
    assert kept({"over": "roll", "done": "bell", "over_volume": .8}) == ("none", "bell")
    assert kept({"over": "drums", "done": "roll", "over_volume": .8, "at_end": True}) == ("none", "roll")  # drums are for the words only
    assert kept({"over": "roll", "done": "none", "over_volume": .8, "at_end": True, "end_only": True}) == ("roll", "none")  # chosen since: it stays
    a.change({"over": "0" * 12, "long": 99, "over_volume": -1, "done": "f" * 12})
    assert (a.settings["over"], a.settings["long"], a.settings["over_volume"], a.settings["done"]) == ("0" * 12, 1.5, 0.0, "none")
    assert a.chosen()["clips"] == {"0" * 12: 1}
    a.hear("over")
    assert cues == [("try-over", 0)]
    a.remove("0" * 12)
    assert a.settings["over"] == "none" and a.settings["sound"] == ""
    with pytest.raises(ValueError, match="Choose an anxiety sound"):
        a.hear("over")


def test_speaking_on_stops_it_and_the_next_silence_starts_it_again(tmp_path):
    a, cues = made(tmp_path)
    run(a, ("listening", 2, {}), ("pause", 1, {}), ("listening", 3, {}), ("pause", 1, {}))
    assert cues == [("play", .5), ("stop", .5), ("play", .5)]


def test_the_button_ends_it_without_a_sound(tmp_path):
    a, cues = made(tmp_path)
    run(a, ("listening", 2, {}), ("transcribing", 2, {"ran_out": False}), ("done", .1, {}))
    assert cues == [] and a.over
    a.fresh()
    run(a, ("listening", 2, {}), ("pause", 1, {}), ("transcribing", 2, {"ran_out": False}))
    assert cues == [("play", .5), ("stop", .5)] and a.over  # pressed while it played: no last sound either


def test_a_weak_link_does_not_play_it_after_the_button(tmp_path):
    """The button is held for a second and ends the recording, but that is heard of only nine seconds later."""
    a, cues = made(tmp_path)
    a.change({"wait": 2.0})
    a.feed({"step": "listening"}, 0)
    for at in range(1, 46):  # until then the last silence that was heard of stands still
        a.feed({"step": "pause", "quiet": min(at * .2, 1.8), "left": 1.0}, at * .2)
    a.feed({"step": "transcribing", "ran_out": False}, 9.2)
    a.feed({"step": "done", "ran_out": False}, 11)
    assert not cues and a.over


def test_a_silence_that_is_broken_off_by_a_noise_does_not_play_it_twice(tmp_path):
    a, cues = made(tmp_path)
    run(a, ("listening", 2, {}), *[("pause", .8, {}), ("listening", .2, {})] * 8, ("pause", 2, {}))
    assert cues == [("play", .5), ("stop", .5)]
    run(a, ("transcribing", 2, OUT))
    assert len(cues) == 2  # and not as the recording stops either
    run(a, ("listening", 2, {}), ("pause", 1, {}))
    assert cues[2:] == [("play", .5)]  # really spoken on


def test_the_drumroll_leads_up_to_the_words(tmp_path):
    a, cues = made(tmp_path)
    a.change({"done": "roll", "over_volume": .9, "long": 1.4})
    run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", 2, {**OUT, "soon": None}), ("transcribing", .5, {**OUT, "soon": 2.0}))
    assert cues == [("play", .5)]
    run(a, ("transcribing", 1.5, {**OUT, "soon": 1.3}))
    assert cues[1:] == [("roll", .9)]  # once
    run(a, ("done", .1, OUT))
    assert cues[2:] == [("over", .9)] and a.over  # its last stroke
    for step, end in (("failed", 0), ("off", 0)):
        cues.clear(); a.fresh()
        run(a, ("listening", 2, {}), ("transcribing", 1, {**OUT, "soon": .5}), (step, .1, OUT))
        assert ("over", .9) not in cues and cues[-1][0] == "stop"


def test_a_recording_without_words_ends_it(tmp_path):
    a, cues = made(tmp_path)
    run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", 1, OUT), ("failed", .1, OUT))
    assert cues == [("play", .5), ("stop", .5)] and a.over


def test_it_follows_each_recording_and_only_when_a_sound_is_chosen(tmp_path):
    now, looked, rooms = {"step": "off"}, [], []
    a, cues = made(tmp_path, lambda source: (looked.append(source), dict(now))[1], rooms.append)
    a.change({"sound": ""})
    a.hold("clip", 6)
    time.sleep(.2)
    assert not looked
    a.change({"sound": "0" * 12})
    for source in ("clip", "nabu"):
        looked.clear()
        a.hold(source, 6)
        now["step"] = "listening"
        time.sleep(.25)
        now["step"] = "pause"
        time.sleep(.75)
        now.update(step="transcribing", ran_out=True)
        a.release(source)
        time.sleep(.2)
        now.update(step="done", ran_out=False)
        time.sleep(.45)
        assert [c[0] for c in cues] == ["play", "end"] and rooms[0] is True and rooms[-1] is False
        assert set(looked) == {source}
        cues.clear()
        rooms.clear()
    n = len(looked)
    time.sleep(.3)
    assert len(looked) == n  # nothing is asked between recordings


def test_nabu_is_read_in_the_pendants_words():
    doing, sent = {"pendant": {"step": "off"}, "nabu": {"step": "pause", "left": .5}}, []
    me = types.SimpleNamespace(spark=types.SimpleNamespace(get=lambda *a, **k: (200, {"doing": doing}), post=lambda path, body, **k: (sent.append(body), (200, {}))[1]))
    now = lambda source: service.PineLinkService._pendant_now(me, source)
    assert now("nabu") == {"step": "pause", "left": .5} and now("clip")["step"] == "off"
    for phase, step in (("inserted", "done"), ("casual", "done"), ("empty", "failed"), ("transcribing", "transcribing"), (None, "off")):
        doing["nabu"] = {"step": phase}
        assert now("nabu")["step"] == step
    service.PineLinkService._expect_music(me, 2.0, "nabu")
    service.PineLinkService._expect_music(me, None, "clip")
    assert sent == [{"after": 2.0, "device": "nabu"}, {"after": None}]


def test_the_page_hears_of_it_at_once(tmp_path):
    a, _ = made(tmp_path)
    s = service.StandIn({})
    assert s.wait("", 0)["anxiety"] is None
    s.anxiety = a
    first = s.wait("", 0)
    assert first["anxiety"] == {"mark": "0" * 12 + ":1", "over": "none", "done": "none", "long": 1.4, "clips": {}} and first["cue"]["do"] == "stop"
    threading.Timer(.1, lambda: s.cue("play", .3)).start()
    began = time.monotonic()
    got = s.wait(first["known"], 5)
    assert got["cue"] == {"n": 1, "do": "play", "volume": .3} and time.monotonic() - began < .4
    launched = []
    s.launch = lambda: launched.append(1)
    s.keep_running()
    assert launched  # its page is needed although others hear nothing special


@pytest.mark.parametrize("url,video", [
    ("https://www.youtube.com/watch?v=09FF5_aM9rY&list=RD09FF5_aM9rY&start_radio=1", "09FF5_aM9rY"), ("https://www.youtube.com/watch?list=x&v=09FF5_aM9rY", "09FF5_aM9rY"),
    ("https://youtu.be/09FF5_aM9rY?t=15", "09FF5_aM9rY"), ("https://m.youtube.com/shorts/09FF5_aM9rY", "09FF5_aM9rY"),
    ("https://example.com/song.mp3?x=1", "https://example.com/song.mp3?x=1"), ("https://soundcloud.com/a/b", "https://soundcloud.com/a/b"), ("--exec=calc", None), ("file:///c:/x.mp3", None), ("https://localhost/x", None), ("https://a.b/x y", None)])
def test_any_address_is_fetched_and_nothing_else(tmp_path, url, video):
    a, _ = made(tmp_path)
    got = []
    a._fetch = got.append
    if video is None:
        with pytest.raises(ValueError):
            a.fetch(url)
    else:
        a.fetch(url)
        time.sleep(.05)
        assert got == [video if video.startswith("http") else "https://www.youtube.com/watch?v=" + video]


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_part_is_cut_kept_changed_and_deleted(tmp_path):
    a = service.AnxietySound(tmp_path / "a", {}, None, None)
    a._download = lambda video, to: subprocess.run([shutil.which("ffmpeg"), "-loglevel", "error", "-f", "lavfi", "-i", "sine=440:duration=6", "-f", "wav", str(to)], check=True) and "Think Music"
    a._fetch("https://youtu.be/09FF5_aM9rY")
    assert a.error == "" and a.draft["name"] == "Think Music" and a.chosen() is None
    key = a.draft["id"]
    for bad in ({"start": 3, "end": 3}, {"start": "0", "end": 2}, {"start": float("nan"), "end": 2}):
        with pytest.raises(ValueError):
            a.cut({"id": key, **bad})
    a.cut({"id": key, "start": 1.5, "end": 4})
    assert a.path(key).read_bytes()[:3] == b"ID3" and a.settings["sound"] == key and a.path("../" + key) is None
    first = a.chosen()["mark"]
    again = service.AnxietySound(tmp_path / "a", dict(a.settings), None, None)  # after a restart
    assert again.chosen()["mark"] == first
    time.sleep(.01)
    again.cut({"id": key, "start": 0, "end": 2, "name": "Shorter"})
    assert again.chosen()["mark"] != first and [s["name"] for s in again.sounds] == ["Shorter"]
    again.remove(key)
    assert again.settings["sound"] == "" and [f.name for f in (tmp_path / "a").iterdir()] == ["sounds.json"]


def test_the_other_programs_go_quiet_before_the_speakers_come_on(tmp_path):
    log = []

    class Kind:
        def __init__(self, name, ids):
            self.name, self.all, self.off = name, ids, set()

        def ids(self):
            return self.all

        def muted(self, i):
            return i in self.off

        def set_muted(self, i, on):
            (self.off.add if on else self.off.discard)(i)
            log.append((self.name, i, on))
    one = types_service(tmp_path, Kind("speakers", ["jack"]), Kind("programs", ["game", "browser"]))
    one.capture_mute.hold("clip", 30)
    one.capture_mute.settled(1)
    one._room_for_anxiety(True)
    one.capture_mute.settled(.5)
    assert log == [("speakers", "jack", True), ("programs", "game", True), ("programs", "browser", True), ("speakers", "jack", False)]
    log.clear()
    one._room_for_anxiety(None)
    one.capture_mute.settled(.5)
    assert log == [("speakers", "jack", True)]
    log.clear()
    one._room_for_anxiety(False)
    one.other_sounds.settled(.5)
    assert sorted(log) == [("programs", "browser", False), ("programs", "game", False)]
    one.capture_mute.close()
    one.other_sounds.close()


def test_it_is_heard_on_a_muted_computer_and_everything_is_put_back(tmp_path):
    log = []

    class Speakers:
        off = {"jack"}  # by hand

        def ids(self):
            return ["jack", "monitor"]

        def muted(self, i):
            return i in self.off

        def set_muted(self, i, on):
            (self.off.add if on else self.off.discard)(i)
            log.append((i, on))

    class Programs(Speakers):
        off = set()

        def ids(self):
            return ["game"]

    class Mixer:
        kept = {"pinespeak": [True, .2]}

        def output(self):
            return "jack", "jack" in speakers.off

        def set_output(self, device, muted):
            speakers.set_muted(device, muted)

        def levels(self):
            return {k: list(v) for k, v in self.kept.items()}

        def set_levels(self, wanted):
            self.kept.update({k: list(v) for k, v in wanted.items()})
            log.append(("mixer", wanted["pinespeak"]))
    speakers, mixer = Speakers(), Mixer()
    one = types_service(tmp_path, speakers, Programs(), lambda: mixer)
    one.capture_mute.hold("clip", 30)
    one.capture_mute.settled(1)
    assert speakers.off == {"jack", "monitor"}
    one._room_for_anxiety(True)
    assert log.index(("game", True)) < log.index(("jack", False)) and speakers.off == set() and mixer.kept == {"pinespeak": [False, .5]}
    one._room_for_anxiety(None)  # speaking on
    one.capture_mute.settled(.5)
    assert speakers.off == {"jack", "monitor"} and mixer.kept == {"pinespeak": [True, .2]} and one.capture_mute._ours == {"monitor"}
    one._room_for_anxiety(True)
    one.audible = service.Audible(tmp_path / "v.json", lambda: mixer)  # PineLink came back after a crash
    one.audible.restore()
    assert "jack" in speakers.off and mixer.kept == {"pinespeak": [True, .2]} and not (tmp_path / "v.json").exists()
    one._room_for_anxiety(True)
    one.capture_mute.release("clip")
    one._room_for_anxiety(False)
    one.capture_mute.settled(.5)
    one.other_sounds.settled(.5)
    assert speakers.off == {"jack"} and not Programs.off and mixer.kept == {"pinespeak": [True, .2]}  # as it was
    one.capture_mute.close()
    one.other_sounds.close()


def types_service(tmp_path, speakers, programs, mixer=None):
    import types
    one = types.SimpleNamespace(_anxious=False, stand_in=types.SimpleNamespace(talks_back=False))
    one.capture_mute = service.CaptureMute(tmp_path / "s.json", True, speakers)
    one.capture_mute.unless = lambda: one._anxious
    one.other_sounds = service.CaptureMute(tmp_path / "p.json", False, programs)
    class Loud:
        output, levels = lambda self: ("jack", False), lambda self: {}
    one.audible = service.Audible(tmp_path / "v.json", mixer or Loud)
    one._room_for_anxiety = lambda on: service.PineLinkService._room_for_anxiety(one, on)
    for c in (one.capture_mute, one.other_sounds):
        threading.Thread(target=c.run, daemon=True).start()
    return one


def test_a_sound_from_a_link_is_what_others_hear(tmp_path):
    sounds, stand = service.AnxietySound(tmp_path, {"sound": ""}, None, None), service.StandIn({})
    stand.anxiety, stand.keep_running = sounds, lambda *a: None
    me = type("Me", (), {"anxiety": sounds, "stand_in": stand, "win32": type("W", (), {"is_win": True})(), "_pendant_now": lambda self: {}, "_others_hear": service.PineLinkService._others_hear,
                         "voice_state": lambda self: {"ok": 1}})()
    keys = "a" * 12, "b" * 12
    for k in keys:
        (tmp_path / f"{k}.mp3").write_bytes(b"x")
        sounds.sounds.append({"id": k, "name": "Song " + k[0], "url": "", "start": 0, "end": 1, "at": 1})
    kept, before = [], service.save_config_values
    service.save_config_values = kept.append
    try:
        ask = lambda body: service.PineLinkService.voice_request(me, "/local/voice", "POST", "", body)  # noqa: E731
        assert ask({"clip": keys[0]})[0] == 200 and stand.settings["style"] == "file" and stand.song() == {"path": str(tmp_path / f"{keys[0]}.mp3"), "name": "Song a"}
        assert kept[-1]["stand_in"]["file"].endswith("a.mp3") and ask({"clip": "c" * 12})[0] == 422
        first = stand.wait("")["settings"]["file"]
        time.sleep(.02)
        (tmp_path / f"{keys[0]}.mp3").write_bytes(b"another part")
        assert stand.wait("")["settings"]["file"] != first  # the page fetches it again
        sounds._make = lambda what, to: to.write_bytes(b"cut")
        (tmp_path / f"{keys[1]}.whole.mp3").write_bytes(b"w")
        assert service.PineLinkService.anxiety_request(me, "POST", {"cut": {"id": keys[1], "start": 0, "end": 1, "use": "others"}})[0] == 200
        assert stand.settings["file"].endswith("b.mp3") and sounds.settings["sound"] == ""  # what you hear yourself stays as it was
        assert service.PineLinkService.anxiety_request(me, "POST", {"remove": keys[1]})[0] == 200 and stand.settings["style"] == "off"
    finally:
        service.save_config_values = before


def test_the_music_gives_up_when_the_words_do_not_come(tmp_path):
    for takes, least, most in ((None, 45, 46), (4, 45, 46), (20, 80, 81), (60, 120, 121)):
        a, cues = made(tmp_path)
        more = {**OUT, **({} if takes is None else {"takes": takes})}
        run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", least - 1, more))
        assert a.playing and not a.over
        a, cues = made(tmp_path)
        run(a, ("listening", 2, {}), ("pause", 1.5, {}), ("transcribing", most, more))
        assert cues[-1] == ("stop", .5) and a.over and not a.playing


def test_hush_ends_it_at_once_while_the_pendant_still_says_transcribing(tmp_path):
    says = {"step": "listening"}
    a, cues = made(tmp_path, look=lambda source: dict(says))
    a.hold("clip", 60)
    time.sleep(.25); says.update(step="transcribing", ran_out=True)
    until = time.monotonic() + 3
    a.talked = 5
    while not a.playing and time.monotonic() < until:
        time.sleep(.02)
    assert a.playing
    a.hush()
    assert cues[-1] == ("stop", 0) and not a.playing
    until = time.monotonic() + 6
    while a._following and time.monotonic() < until:
        time.sleep(.02)
    assert not a._following and cues[-1] == ("stop", 0)
