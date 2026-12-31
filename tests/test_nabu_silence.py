"""A dictation to the Nabu ends after one long silence, never after several short ones."""
import asyncio
import importlib.util
import types
from pathlib import Path

from tests.test_nabu_never_lost import controller_class  # noqa: F401

SOURCE = Path(__file__).resolve().parents[1] / "integrations/ha_spark_agent_conversation/nabu_silence.py"
spec = importlib.util.spec_from_file_location("nabu_silence_under_test", SOURCE)
silence = importlib.util.module_from_spec(spec)
spec.loader.exec_module(silence)


def listen(end, *parts):
    """The second at which it ends, or None."""
    at = 0.0
    for seconds, heard in parts:
        for _ in range(round(seconds / .01)):
            at += .01
            if not end.process(.01, heard):
                return round(at, 2)


def made(music=None, timeout=300):
    told = []
    return silence.DictationEnd(2.5, timeout, lambda q: told.append(q and round(q, 1)), lambda: music), told


def test_breaths_are_not_added_up():
    end, told = made()
    assert listen(end, (2, .9), *[(1.4, .05), (.8, .9)] * 6, (3, .05)) == 17.7 and end.finished  # 2 + 6 * 2.2 + 2.5
    assert told == [.6, None] * 6 + [.6]


def test_a_click_does_not_restart_it_but_a_short_word_does():
    end, told = made()
    assert listen(end, (2, .9), (1.5, .05), (.05, .9), (3, .05)) == 4.5 and told == [.6]
    end, told = made()
    assert listen(end, (2, .9), (1.5, .05), (.2, .9), (3, .05)) == 6.2


def test_the_computers_music_is_not_speech_but_a_voice_over_it_is():
    end, told = made(music=2.0)
    assert listen(end, (2, .9), (2, .05), (3, .6)) == 4.5 and told == [.6]
    end, told = made(music=2.0)
    assert listen(end, (2, .9), (2.1, .05), (.4, .95), (3, .05)) == 7.0
    end, told = made()  # no music: the same sound is speech
    assert listen(end, (2, .9), (2, .05), (3, .6)) is None


def test_nothing_ends_before_somebody_has_spoken_and_nothing_goes_on_for_ever():
    end, told = made()
    assert listen(end, (20, .05), (.1, .9), (5, .05)) is None and not told
    end, _ = made(timeout=10)
    assert listen(end, (12, .9)) == 10 and end.timed_out and not end.finished
    assert listen(made()[0], (5, None)) is None


def test_pinespeak_is_told_of_pauses_and_of_how_it_ended(controller_class, monkeypatch):  # noqa: F811
    async def main():
        c = controller_class.NabuDictationController(types.SimpleNamespace(), types.SimpleNamespace(options={"nabu_dictation_mode": True}))
        sent = []
        c._send_step = sent.append
        c._install_vad_hook()
        c.report_activity("listening")
        end = controller_class.assist_pipeline_mod.VoiceCommandSegmenter(silence_seconds=1.25)
        assert end is c.end and end.silence_seconds == 2.5
        c.music_from = 2.0
        assert listen(end, (2, .9), (1, .05), (1, .9), (3, .05)) == 6.5
        assert abs(c.music_seconds() - .5) < .02
        c.report_activity("transcribing")
        c.report_pause(1.0)  # too late
        assert [s["phase"] for s in sent] == ["listening", "pause", "listening", "pause", "transcribing"]
        assert len({s["turn"] for s in sent}) == 1 and sent[1]["silence"] == 2.5 and sent[-1]["ran_out"] is True
        c.report_activity("listening")
        c.report_activity("transcribing")  # the button
        assert sent[-1]["ran_out"] is False and c.music_seconds() == 0
        c._uninstall_vad_hook()
    asyncio.run(main())
