"""Words that Whisper makes up over noise are told from what somebody said."""
import asyncio
import io
import math
import time
import wave
from types import SimpleNamespace

import pytest

from pinespeak import archive, failed, sense
from pinespeak.adapters import Whisper
from pinespeak.store import Store

LOOP = "Pee! " + "I'm going to the next level. " * 60 + "What was that?"
TALK = ("Put the new button beside the search box and make it green, then move the clock up a little, so that the list below it has more room on a phone, "
        "and when I press it twice it should open the page I had open before, with the cursor where it was.")


def wav(seconds):
    pcm = b"".join(int(math.sin(n / 5) * (3000 if n // 16000 % 7 else 0)).to_bytes(2, "little", signed=True) for n in range(int(seconds * 16000)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(pcm)
    return out.getvalue()


def test_loops_and_ordinary_talk():
    assert sense.stuck(LOOP) > .9 and sense.stuck(TALK) == 0 and sense.stuck("No, no, no, no, that is wrong.") == 0 and sense.stuck("") == 0
    assert sense.doubtful(LOOP, 90) and not sense.doubtful(TALK, 20) and sense.doubtful("Yeah.", 60) and not sense.doubtful("Commit and merge all.", 5) and not sense.doubtful("", 60)
    assert failed.kind(LOOP) == "repeat" and failed.sure(LOOP) and failed.kind(LOOP + TALK * 3) is None and failed.kind(TALK * 3) is None


def test_pieces_are_short_and_cut_where_it_is_quiet():
    parts = sense.pieces(wav(70))
    assert len(parts) == 3 and all(sense.length(p) <= 28.1 for p in parts) and abs(sum(map(sense.length, parts)) - 70) < .1
    assert 21 <= sense.length(parts[0]) <= 22  # the 22nd second is silent


def listen(first, *pieces, seconds=50):
    async def run():
        whisper, asked = Whisper(SimpleNamespace(whisper_url="http://127.0.0.1:1", language="en")), []
        await whisper.client.aclose()

        async def post(path, files, data, timeout=None):
            asked.append(data)
            answer = first if data["response_format"] == "json" else pieces[(len(asked) - 2) % len(pieces)]
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"text": answer} if isinstance(answer, str) else {"segments": [{"text": t, "avg_logprob": p} for t, p in answer]})
        whisper.client = SimpleNamespace(post=post)
        with wave.open(io.BytesIO(wav(seconds))) as r:
            result = await whisper.transcribe_pcm(r.readframes(r.getnframes()))
        return result["text"], result.get("noise"), len(asked)
    return asyncio.run(run())


def test_only_doubtful_words_are_listened_to_again():
    assert listen(TALK, seconds=20) == (TALK, None, 1)  # nothing is slower for ordinary dictation
    text, noise, asked = listen(LOOP, [("*thunder*", -.3), ("Oh yeah.", -.2)], [("Slow brothers", -.95), (". . .", -.1)], [])
    assert (text, noise) == ("Oh yeah.", True) and asked > 2
    text, noise, _ = listen(LOOP, [(TALK, -.2)], [("It rains.", -1.2)], [])
    assert (text, noise) == (TALK, False)  # what was said is there without the loop
    assert listen(LOOP, RuntimeError("gone"))[:2] == (LOOP.strip(), None)
    assert listen("Buy bread.", [("Buy bread.", -.2)], [("*wind*", -.5)])[:2] == ("Buy bread.", False)  # few words, but clear
    assert listen("Peas brothers.", [("Peas brothers.", -.9)])[:2] == ("Peas brothers.", True)


def test_stray_words_in_minutes_of_noise():
    stray, thunder, quiet = [("I love this video, dude.", -.2)], [("*thunder*", -.3)], [("[BLANK_AUDIO]", -.3)]
    said = "I love this video, dude."
    assert listen(said, stray, thunder, thunder, [("Slow brothers", -.9)], thunder, seconds=130)[:2] == (said, True)
    assert listen(said, stray, quiet, quiet, quiet, quiet, seconds=130)[:2] == (said, False)  # one thought, and then a quiet room
    assert listen(said, stray, thunder, thunder, seconds=60)[:2] == (said, False)


@pytest.mark.parametrize("change", [None, {"title": "Kept"}])
def test_noise_has_its_own_place_until_somebody_cares(tmp_path, change):
    store = Store(tmp_path / "book.sqlite")
    for key, words in (("a", LOOP), ("b", "Yeah, I love this video, dude, look at that one go"), ("c", TALK)):
        store.save_capture(key, "nabu", [("s", words)], started_at=time.time() - 90)
    with store.connection() as db:
        db.execute("INSERT INTO mostly_noise(id) VALUES('capture:b')")
        if change:
            for key in "ab":
                archive.update(db, "capture:" + key, change, "user")
        ids = lambda **k: {i["id"][-1]: i["failed"] for i in archive.listing(db, **k)["items"]}
        assert ids() == ({"c": None} if not change else {"a": "repeat", "b": "noise", "c": None})
        assert ids(view="failed") == ({"a": "repeat", "b": "noise"} if not change else {})


def test_what_a_computer_transcribed_gets_the_same_second_look(monkeypatch, tmp_path):
    whisper, sounds = Whisper(SimpleNamespace(whisper_url="http://127.0.0.1:1", language="en")), []

    async def fetched(path):
        sounds.append(path)
        return wav(130)

    async def post(path, files, data, timeout=None):
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"segments": [{"text": "*thunder*", "avg_logprob": -.3}]})
    whisper._wav, whisper.client = fetched, SimpleNamespace(post=post)
    good, bad = {"text": TALK, "model": "pc"}, {"text": "I love this video, dude.", "model": "pc"}
    assert asyncio.run(whisper.check("a", good, 20)) is good and not sounds
    assert asyncio.run(whisper.check("a", bad, 130)) == {**bad, "noise": True} and sounds == ["a"]
