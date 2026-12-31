"""Whisper writes "Thank you." for silence. It is taken off only when it was not said."""
import asyncio
import io
import math
import wave

import pytest

from pinespeak import phantom
from pinespeak.adapters import Whisper
from types import SimpleNamespace


def sound(*parts):
    """(seconds, loudness) pieces as a WAV."""
    pcm = b"".join(int(math.sin(n / 5) * loud).to_bytes(2, "little", signed=True) for seconds, loud in parts for n in range(int(seconds * 16000)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(pcm)
    return out.getvalue()


def seconds(wav):
    with wave.open(io.BytesIO(wav)) as r:
        return r.getnframes() / 16000


class Answer:
    def __init__(self, text): self.text = text
    def raise_for_status(self): pass
    def json(self): return {"text": self.text}


def heard(pcm, *answers):
    async def run():
        whisper, asked = Whisper(SimpleNamespace(whisper_url="http://127.0.0.1:1", language="en")), []
        await whisper.client.aclose()

        class Client:
            async def post(self, path, files, data, timeout=None):
                asked.append(seconds(files["file"][1]))
                answer = answers[len(asked) - 1]
                if isinstance(answer, Exception):
                    raise answer
                return Answer(answer)
        whisper.client = Client()
        with wave.open(io.BytesIO(pcm)) as r:
            raw = r.readframes(r.getnframes())
        return (await whisper.transcribe_pcm(raw))["text"], asked
    return asyncio.run(run())


TALK = sound((4, 6000), (3, 90))


def test_a_made_up_thank_you_is_taken_off():
    text, asked = heard(TALK, " Show it as a to-do list.\n Thank you.\n", " Show it as a to-do list.\n")
    assert text == "Show it as a to-do list." and len(asked) == 2 and 4 < asked[1] < 4.5
    assert heard(TALK, "Make it green\n Thank you.\n Thank you.\n", "Make it green")[0] == "Make it green"


def test_a_made_up_okay_is_taken_off_and_a_spoken_one_stays():
    assert heard(TALK, "When I take a breath. Okay.", "When I take a breath.")[0] == "When I take a breath."
    assert heard(TALK, "When I take a breath. Okay.", "When I take a breath. Okay.")[0] == "When I take a breath. Okay."
    assert heard(TALK, "Is that okay?")[0] == "Is that okay?"


def test_a_spoken_thank_you_stays():
    assert heard(TALK, "Send it over. Thank you.", "Send it over. Thank you.")[0] == "Send it over. Thank you."
    assert heard(sound((4, 6000)), "Send it over. Thank you.")[0] == "Send it over. Thank you."  # nothing quiet at the end


@pytest.mark.parametrize("second", ["", RuntimeError("down")])
def test_words_are_never_lost_over_the_check(second):
    assert heard(TALK, "Send it over. Thank you.", second)[0] == "Send it over. Thank you."


def test_other_endings_are_not_asked_twice():
    for text in ("I said thank you.", "Thank you.", "Buy bread."):
        assert len(heard(TALK, text)[1]) == 1
    assert phantom.spoken_part(sound((.2, 5000))) is None
