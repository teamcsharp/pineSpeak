"""The recording for the radio: the launching words cut out, and the station's own route for it."""
import asyncio
import json
import math
import shutil
import wave

import httpx
import pytest

from pinespeak import archive, commands, onair
from pinespeak.store import Store


def words(text, each=.4):
    return [(" " + w, n * each, n * each + each - .05) for n, w in enumerate(text.split())]


def test_where_the_message_starts():
    at = lambda text, *triggers: (onair.after_launch(words(text), triggers) or [None])[0]
    assert at("From the manager's office. Rip it out", "from the manager", "from the managers office") == pytest.approx(1.55)
    assert at("Okay, call in, the toast is burnt", "call in") == pytest.approx(1.15)
    assert at("Call-in the toast is burnt", "call in") == pytest.approx(.35)
    assert at("Something else was heard here", "call in") is None and at("Call in", "call in") is None and at("", "call in") is None


def test_the_cut_is_moved_until_it_is_right():
    said = [("from", 0, .3), ("the", .3, .5), ("manager", .5, 1.3), ("rip", 1.9, 2.2), ("it", 2.2, 2.4), ("out", 2.4, 2.8)]

    async def listen(second):
        return " ".join(w for w, start, end in said if start >= second - .02)
    for guess in (.4, 1.2, 1.7, 2.1, 2.5):
        assert 1.32 < asyncio.run(onair.exactly(listen, guess, ["rip", "it", "out"])) <= 1.92 or guess < 1.3


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg")
def test_the_recording_is_cut(tmp_path):
    store, path = Store(tmp_path / "pinespeak.db"), tmp_path / "said.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"".join(int(math.sin(n / 9) * (3000 if n < 64000 else 0)).to_bytes(2, "little", signed=True) for n in range(112000)))
    with store.connection() as db:
        columns = {r["name"]: r for r in db.execute("PRAGMA table_info(recordings)")}
        row = {"id": "a1", "device_id": "d", "session_id": "s1", "path": str(path), "size": 1, "digest": "x", "synced_at": 1.0}
        row.update({n: 0 for n, c in columns.items() if c["notnull"] and c["dflt_value"] is None and n not in row and not c["pk"]})
        db.execute("INSERT INTO recordings(" + ",".join(row) + ") VALUES(" + ",".join("?" * len(row)) + ")", list(row.values()))

    class Whisper:
        async def word_times(self, wav):
            self.heard = getattr(self, "heard", 0) + 1
            return words("Call in the toast is burnt" if self.heard == 1 else "the toast is burnt")
    mp3 = asyncio.run(onair.clip(store, Whisper(), "recording:a1", ["call in"], 0))
    assert mp3 and (mp3[:3] == b"ID3" or mp3[0] == 0xff)
    (tmp_path / "out.mp3").write_bytes(mp3)
    asyncio.run(onair._ffmpeg("-i", tmp_path / "out.mp3", "-ar", 16000, "-ac", 1, tmp_path / "out.wav"))
    with wave.open(str(tmp_path / "out.wav")) as r:
        assert 3 < r.getnframes() / 16000 < 3.8  # 4 seconds of sound, less the launch, without the silence
    assert asyncio.run(onair.clip(store, Whisper(), "capture:s1", ["from the manager"], 0)) is None
    assert asyncio.run(onair.clip(store, Whisper(), "recording:gone", ["call in"], 0)) is None


def center(tmp_path, monkeypatch, station):
    real = httpx.AsyncClient
    monkeypatch.setattr(commands.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(station), headers=k.get("headers")))
    targets = tmp_path / "targets.json"
    targets.write_text(json.dumps({"targets": [{"id": "pinebox", "url": "http://box"}]}))
    return commands.CommandCenter(Store(tmp_path / "pinespeak.db"), targets)


def test_the_station_gets_the_recording(tmp_path, monkeypatch):
    got = []

    def station(request):
        if request.method == "GET":
            return httpx.Response(200, json={"kinds": ["manager", "song"]})
        got.append(request.read())
        return httpx.Response(200, json={"reply": "On now"}) if b"lost" not in got[-1] else httpx.Response(422, json={"detail": "No such song"})

    async def go():
        c = center(tmp_path, monkeypatch, station)

        async def recorded(prompt, triggers):
            assert prompt == "recording:x" and "from the manager" in triggers
            return b"MP3!"
        c.recorded = recorded
        run = {"id": "r1", "prompt_id": "recording:x", "target": "manager", "sent": "Rip it out", "created_at": 5}
        item = {"triggers": ["from the manager"]}
        assert await c.on_air(run, item) == "On the radio: On now"
        assert await c.on_air({**run, "target": "djs", "sent": "Play marsh pipe"}, item) == "On the radio: On now"
        assert await c.on_air({**run, "target": "callin"}, item) is None and await c.on_air({**run, "target": "gbox"}, item) is None
        with pytest.raises(commands.CommandError, match="No such song"):
            await c.on_air({**run, "target": "djs", "sent": "Play lost"}, item)
    asyncio.run(go())
    assert b"MP3!" in got[0] and b"Rip it out" in got[0] and b"message.mp3" in got[0]
    assert b"MP3!" not in got[1] and b"\r\nmarsh pipe\r\n" in got[1] and b"\r\nsong\r\n" in got[1]
