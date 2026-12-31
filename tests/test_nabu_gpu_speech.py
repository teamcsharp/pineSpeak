"""Nabu speech goes to the GPU Whisper and never drops words said after a pause."""
import array
import asyncio
import importlib.util
import random
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pinespeak.api import BASE
from tests.test_nabu_dictation import _auth, nabu_app  # noqa: F401

SOURCE = Path(__file__).resolve().parents[1] / "integrations/ha_spark_agent_conversation/stt.py"


class _Any:
    def __getattr__(self, name):
        return name


@pytest.fixture
def stt_module(monkeypatch):
    def module(name, **values):
        mod = types.ModuleType(name)
        mod.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    class Result:
        def __init__(self, text, result):
            self.text, self.result = text, result

    entity = type("SpeechToTextEntity", (), {})
    stt = module("homeassistant.components.stt", SpeechToTextEntity=entity, SpeechResult=Result,
                 SpeechMetadata=object, **{n: _Any() for n in ("AudioFormats", "AudioCodecs", "AudioBitRates",
                 "AudioSampleRates", "AudioChannels", "SpeechResultState")})
    pipeline = module("homeassistant.components.assist_pipeline.pipeline")
    module("homeassistant")
    module("homeassistant.components", stt=stt)
    module("homeassistant.components.assist_pipeline", pipeline=pipeline)
    module("homeassistant.config_entries", ConfigEntry=object)
    module("homeassistant.core", HomeAssistant=object)
    module("homeassistant.helpers")
    module("homeassistant.helpers.aiohttp_client", async_get_clientsession=None)
    module("homeassistant.helpers.entity_platform", AddEntitiesCallback=object)
    module("aiohttp", ClientError=type("ClientError", (Exception,), {}), ClientTimeout=object)
    spec = importlib.util.spec_from_file_location("nabu_stt_under_test", SOURCE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sound(seconds, level):
    rng = random.Random(level)
    return array.array("h", [int(rng.gauss(0, level)) for _ in range(int(16000 * seconds))]).tobytes()


def run(mod, pieces, replies, chunk=2048, enabled=True, breaks=None, music=0.0):
    calls = []
    controller = types.SimpleNamespace(last_asr=None, steps=[], kept=[], sent=[], gone=[], enabled=enabled)
    controller.report_activity = controller.steps.append
    controller.music_seconds = lambda: music
    controller.new_utterance = lambda: "key"
    controller.release = lambda key: None

    def keep_audio(key, pcm, *, inject):
        controller.kept.append((len(pcm), inject))
        return asyncio.get_running_loop().create_task(asyncio.sleep(0))

    async def deliver(key, text, *, inject):
        controller.sent.append((text, inject))

    async def discard(key):
        controller.gone.append(key)
    controller.keep_audio, controller.async_deliver, controller.async_discard = keep_audio, deliver, discard
    entity = mod.PineSpeakSpeechToText(types.SimpleNamespace(
        runtime_data=types.SimpleNamespace(nabu_dictation=controller), entry_id="e"))

    async def transcribe(pcm):
        calls.append(len(pcm))
        reply = replies[min(len(calls), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    async def fallback(pcm):
        calls.append(-len(pcm))
        return "cpu words"

    entity._transcribe, entity._fallback = transcribe, fallback

    async def stream():
        data = b"".join(pieces)
        for start in range(0, len(data), chunk):
            yield data[start : start + chunk]
            await asyncio.sleep(0)
        if breaks:
            raise breaks

    async def main():
        entity.hass = types.SimpleNamespace(async_create_task=asyncio.get_running_loop().create_task)
        try:
            result = await entity.async_process_audio_stream(None, stream())
        except asyncio.CancelledError:
            result = None
        await asyncio.sleep(0.01)
        return result

    return asyncio.run(main()), calls, controller, sum(map(len, pieces))


def test_words_are_ready_when_listening_ends(stt_module):
    result, calls, controller, total = run(
        stt_module, [sound(1, 40), sound(3, 2000), sound(2.5, 40)], ["early words"])
    assert result.text == "early words"
    assert len(calls) == 1 and calls[0] < total
    assert controller.last_asr[2].endswith("early")
    assert controller.steps == ["transcribing"]


def test_music_at_the_end_of_a_silence_does_not_cost_a_second_transcription(stt_module):
    said = [sound(1, 40), sound(3, 2000), sound(2, 40), sound(.5, 1500)]
    result, calls, _, _ = run(stt_module, said, ["early words"], music=.6)
    assert result.text == "early words" and len(calls) == 1
    result, calls, _, total = run(stt_module, said, ["early words", "all words"])  # no music: it may be speech
    assert result.text == "all words" and calls[-1] == total


def test_silence_is_shown_as_nothing_heard(stt_module):
    _, _, controller, _ = run(stt_module, [sound(1, 40)], [""])
    assert controller.steps == ["transcribing", "empty"] and controller.kept == [] and controller.sent == []


SPEECH = [sound(0.5, 40), sound(2, 2000)]


def test_audio_is_kept_and_words_are_sent_before_any_assistant_step(stt_module):
    _, _, controller, total = run(stt_module, SPEECH, ["my words"])
    assert controller.kept == [(total, True)] and controller.sent == [("my words", True)] and not controller.gone


def test_assistant_requests_go_to_history_without_being_typed(stt_module):
    result, _, controller, _ = run(stt_module, SPEECH, ["lights on"], enabled=False)
    assert result.text == "lights on" and controller.sent == [("lights on", False)]


def test_speech_the_gpu_returns_nothing_for_gets_a_second_opinion(stt_module):
    result, calls, controller, total = run(stt_module, SPEECH, [""])
    assert result.text == "cpu words" and calls == [total, -total] and controller.sent == [("cpu words", True)]


def test_interrupted_speech_is_kept_for_history(stt_module):
    result, _, controller, total = run(stt_module, SPEECH, ["x"], breaks=asyncio.CancelledError())
    assert result is None and controller.kept == [(total, False)]
    _, _, controller, total = run(stt_module, SPEECH, ["x"], breaks=OSError("link lost"))
    assert controller.kept == [(total, True)] and controller.steps == ["failed"]


@pytest.mark.parametrize("level", [2000, 250])
def test_speech_after_a_pause_is_never_dropped(stt_module, level):
    """Also quiet speech, and a second press that ends listening mid-word."""
    result, calls, _, total = run(
        stt_module, [sound(1, 40), sound(2, 2000), sound(0.6, 40), sound(0.3, level)], ["early", "everything"])
    assert result.text == "everything" and calls[-1] == total


def test_second_press_without_a_pause_sends_everything(stt_module):
    result, calls, _, total = run(stt_module, [sound(0.5, 40), sound(2, 2000)], ["all"])
    assert result.text == "all" and calls == [total]


def test_cpu_whisper_answers_when_spark_gpu_cannot(stt_module):
    result, calls, controller, total = run(
        stt_module, [sound(0.5, 40), sound(2, 2000)], [ValueError("down")])
    assert result.text == "cpu words" and calls[-1] == -total
    assert controller.last_asr[2] == "wyoming-whisper"


def test_transcribe_route_checks_scope_and_audio(nabu_app, monkeypatch):  # noqa: F811
    app, _ = nabu_app
    from pinespeak.adapters import Whisper
    seen = []

    async def fake(self, pcm):
        seen.append(pcm)
        return {"text": "Hello."}

    monkeypatch.setattr(Whisper, "transcribe_pcm", fake)
    url = BASE + "/dictations/transcribe"
    with TestClient(app) as client:
        assert client.post(url, content=b"\0" * 6400, headers=_auth("nabu-reader-tok")).status_code == 403
        assert client.post(url, content=b"\0" * 10, headers=_auth("nabu-voice-tok")).status_code == 422
        assert client.post(url, content=b"\0" * 11_200_002, headers=_auth("nabu-voice-tok")).status_code == 413
        ok = client.post(url, content=b"\0" * 6400, headers=_auth("nabu-voice-tok"))
        assert ok.status_code == 200 and ok.json()["text"] == "Hello."
    assert seen == [b"\0" * 6400]
