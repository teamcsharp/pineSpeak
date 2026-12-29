"""Watch mode: only what follows a watched word is kept. Synthetic sound, no device."""
import asyncio
import json
import struct
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from pinespeak import commands, watch
from pinespeak.api import BASE, create_app
from pinespeak.live_link import LiveError
from pinespeak.pendant_screen import NotNow
from test_live_link import SDK, SILENCE, VOICE, Decoder, owner_device, rtc
from test_service import auth, config  # noqa: F401 (config is a fixture)

PHRASE = [VOICE] * 15 + [SILENCE] * 41


class Pendant(SDK):
    old = False

    def __init__(self, packets=()):
        super().__init__(packets)
        self.shown, self.triple = [], False

    async def __call__(self, request):
        path = request.url.path
        if "/glyphy/" in path:
            self.shown.append(path.rsplit("/", 1)[1])
            return httpx.Response(409 if self.old else 200, json={"detail": "needs firmware 1.0.5"} if self.old else {"ok": True})
        answer = await super().__call__(request)
        if path.endswith("/frames"):
            answer = httpx.Response(200, json={**answer.json(), "triple_press": self.triple, "sequence_gaps": 3})
        return answer


@pytest.fixture
def setup(config, monkeypatch):  # noqa: F811
    monkeypatch.setattr("pinespeak.live_link.OpusDecoder", Decoder)
    app = create_app(config, start_worker=False, mount_mcp=False)
    worker, store = app.state.worker, app.state.store
    made = {}

    def make(texts, pause=0):
        sdk = Pendant(PHRASE * len(texts))
        app.state.live_link.client = httpx.AsyncClient(base_url="http://fixture", transport=httpx.MockTransport(sdk))
        heard = iter(texts)

        async def transcribe(pcm):
            assert worker.whisper.inference_lock.locked()
            return {"text": next(heard)}
        monkeypatch.setattr(worker.whisper, "transcribe_pcm", transcribe)
        told = []

        class Screen:
            tries = 0

            async def tell(self, line):
                Screen.tries += 1
                if Screen.tries == 1:
                    raise NotNow("away")
                told.append(line)
        mode = watch.WatchMode(store, app.state.live_link, worker, Screen(), config.data_dir / "watch")
        mode._pause = lambda: pause
        monkeypatch.setattr(asyncio, "sleep", quick)
        made.update(sdk=sdk, told=told, mode=mode)
        return mode, sdk, told
    real = asyncio.sleep

    async def quick(seconds):
        await real(min(seconds, .02))
    return app, make


def kept(store):
    with store.connection() as db:
        return [dict(r) for r in db.execute("SELECT * FROM capture_history ORDER BY started_at,rowid")]


async def until(what, seconds=5):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(.02)


def test_only_what_follows_a_watched_word_is_kept(setup, caplog):
    app, make = setup
    store = app.state.store
    secret = "My private talk about the bank account."

    async def go():
        mode, sdk, told = make([secret, secret + " I have no idea.", "So here is an idea for the garden.", "It needs a pond."])
        with caplog.at_level("INFO"):
            await mode.start()
            assert mode.view()["active"] and sdk.shown == ["watch"]
            assert not app.state.worker.whisper.inference_lock.locked()  # other dictation still works
            await until(lambda: mode.live.current["queue"].empty() and not mode.live.current["busy"] and mode.clip is None and mode.clips)
            sdk.triple = True
            await until(lambda: not mode.active)
            await until(lambda: told)
        return mode, sdk, told
    mode, sdk, told = asyncio.run(go())
    rows = kept(store)
    assert rows and rows[0]["source"] == "watch" and rows[0]["text"].startswith("idea for the garden.")
    assert "heard" in sdk.shown and sdk.stops == 1
    with store.connection() as db:
        tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        everything = "\n".join(str(tuple(r)) for t in tables for r in db.execute(f'SELECT * FROM "{t}"'))
    assert "bank account" not in everything and "bank account" not in caplog.text
    assert "bank account" not in json.dumps([e for e in mode.live.current["events"]])
    assert told[0].startswith("{e} Watch over  {c} ") and "{m} 1 clip  {i} idea 1" in told[0]
    last = mode.view()["last"]
    assert last["clips"] == 1 and last["found"] == [{"kind": "idea", "name": "idea", "count": 1}] and last["problem"] is None
    # It plays like any recording, and goes away with its sound.
    with TestClient(app) as c:
        pid = "capture:" + rows[0]["id"]
        page = c.get(BASE + "/notebook/pages/" + pid, headers=auth()).json()
        assert page["idea"] and page["audio"] and page["seconds"] > 1
        file = app.state.config.data_dir / "watch" / (rows[0]["id"] + ".wav")
        # The page's sound comes from the app's own watch mode, in the same folder.
        got = c.get(BASE + "/notebook/pages/" + pid + "/audio", headers=auth())
        assert got.status_code == 200 and got.content == file.read_bytes() and got.content[:4] == b"RIFF"
        store.delete_history(pid, "test", app.state.config.data_dir, app.state.config.recordings_dir, page=True)
        assert not file.exists()
        assert c.get(BASE + "/notebook/pages/" + pid + "/audio", headers=auth()).status_code == 404


def test_words_after_the_word_join_until_a_pause_and_a_bare_word_is_dropped(setup):
    app, make = setup

    async def go():
        mode, sdk, told = make([])
        mode._pause = lambda: 4
        mode.session = {"id": "x", "closed": True}
        say = lambda text, at: mode.heard({"started_at": at, "flushed_at": at}, VOICE, text)
        now = time.time()
        await say("Idea.", now - 6)
        await mode.tick(False)
        assert mode.clip  # what it is about may still come
        await say("A bird house.", now - 5)
        await mode.tick(True)
        assert mode.clip  # still talking
        await mode.tick(False)
        assert mode.clip is None and mode.clips == 1
        await say("Idea.", now - 13)
        await mode.tick(False)
        assert mode.clip is None and mode.clips == 1
        await say("Add to idea board", now - 13)
        await mode.tick(False)
        assert mode.clips == 1
        await say("Pine Box sounds great and so on", now - 200)
        await mode.tick(True)
        await say("My private talk.", now)
        assert mode.clip is None and mode.clips == 2  # never longer than three minutes
    asyncio.run(go())
    assert [r["text"] for r in kept(app.state.store)] == ["Pine Box sounds great and so on", "Idea. A bird house."]


def test_commands_run_only_at_the_start_of_a_sentence(setup):
    app, make = setup
    worker, sent = app.state.worker, []

    async def send(target, words, item=None):
        sent.append((target, words))
        return "ok"
    worker.commands.send, worker.commands.ready = send, lambda target: True

    async def go(texts):
        mode, sdk, told = make([])
        mode._pause = lambda: 0
        mode.session = {"id": "x", "closed": True}
        for text in texts:
            await mode.heard({"started_at": time.time(), "flushed_at": time.time() - 20}, VOICE, text)
            await mode.tick(False)
        await asyncio.gather(*worker.commands.tasks)
        return mode
    mode = asyncio.run(go(["Then he said it to the radio host.", "Never mind. To the radio, good morning everyone."]))
    assert sent == [("radio", "good morning everyone.")] and mode.clips == 1
    mode.save({**watch.DEFAULTS, "commands": False})
    sent.clear()
    mode = asyncio.run(go(["To the radio, good night everyone."]))
    assert not sent and mode.clips == 0


def test_finding_words_and_the_results_line():
    items = []
    chosen = {**watch.DEFAULTS, "words": ["remind me"]}
    assert watch.find("I have no idea", chosen, items) is None
    assert watch.find("no idea, but Remind me about BoxCutter", chosen, items) == (13, [("word", "remind me"), ("product", "BoxCutter")])
    assert watch.find("ideal weather", chosen, items) is None
    assert [watch.length(s) for s in (45, 61, 4320)] == ["45s", "1m", "1h 12m"]
    found = [{"kind": "product", "name": "Caf\u00e9 {\u2603} " + str(n), "count": n} for n in range(20)]
    line = watch.ticker({"seconds": 4320, "clips": 0, "found": found})
    assert line.startswith("{e} Watch over  {c} 1h 12m  {m} 0 clips  {k} Cafe") and len(line) < 200 and line.endswith("more")
    assert line.isascii() and commands


def test_an_old_pendant_or_a_lost_one_ends_it_with_a_reason(setup):
    app, make = setup

    async def go():
        mode, sdk, told = make([])
        sdk.old = True
        with pytest.raises(LiveError, match="1.0.5"):
            await mode.start()
        await until(lambda: not mode.active)
        assert "1.0.5" in mode.view()["problem"] and mode.view()["last"] is None and not told
        mode, sdk, told = make(["Idea, a longer rope for the swing."])
        await mode.start()
        sdk.state, sdk.reason = "ended", "disconnected"
        await until(lambda: told)
        assert mode.view()["last"]["clips"] == 1 and "range" in mode.view()["last"]["problem"]
    asyncio.run(go())


def test_live_speak_steps_aside_and_stays_wanted(setup):
    app, make = setup
    button = app.state.button_link

    async def go():
        mode, sdk, told = make([])
        button.set_live_link_wanted(True)
        old = {"id": "a", "closed": False, "state": "ready", "reason": None, "expires_at": time.time() + 60, "cursor": 0}
        from collections import deque
        old |= {"pending": {}, "recent_finals": {}, "events": deque(), "event_bytes": 0, "updated_at": 0, "routing_generation": 0}
        button.current = old
        await mode.start()
        assert old["closed"] and old["reason"] == "watch" and button.live_link_wanted
        await mode.stop()
        await until(lambda: not mode.active)
    asyncio.run(go())


def test_settings_need_permission_and_something_to_hear(setup):
    app, _ = setup
    U = BASE + "/notebook/watch"
    good = {**watch.DEFAULTS, "words": ["  remind   me ", "remind me", "ab"]}
    with TestClient(app) as c:
        assert c.post(U, json=good, headers=auth()).status_code == 403
        assert c.post(U + "/start", headers=auth()).status_code == 403
        assert c.post(U, json=good, headers=auth("write-test-token")).json()["words"] == ["remind me"]
        assert c.post(U, json={**good, "ideas": False, "products": False, "commands": False, "words": []}, headers=auth("write-test-token")).status_code == 422


def test_bridge_marks_watch_mode_and_three_presses():
    try:
        rtc.official_protocol()
    except RuntimeError:
        pytest.skip("needs the Clip's own protocol parser, which is on Spark")

    async def run():
        owner, device = await owner_device()
        await owner.start("a" * 32)
        assert owner.view(owner.current)["triple_press"] is False
        await owner.glyphy("a" * 32, "watch")
        assert device.sent[-1] == "AT+GLYPHY=watch"
        device._pinespeak_rtc_triple_press = True
        assert owner.view(owner.current)["triple_press"] is True
        await owner.stop("a" * 32)
        with pytest.raises(rtc.HTTPException):
            await owner.glyphy("a" * 32, "heard")
        await owner.start("b" * 32)
        assert owner.view(owner.current)["triple_press"] is False
        await owner.stop("b" * 32)
    asyncio.run(run())
