"""Nabu words survive restarts and outages of every service between the speaker and history."""
import asyncio
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from pinespeak.nabu_dictation import ExternalDictationRouter
from pinespeak.store import Store

SOURCE = Path(__file__).resolve().parents[1] / "integrations/ha_spark_agent_conversation"


class _Any:
    def __getattr__(self, name):
        return _Any()

    def __call__(self, *args, **kwargs):
        return args[0] if args and callable(args[0]) else _Any()


@pytest.fixture
def controller_class(monkeypatch):
    names = ["homeassistant", "homeassistant.components", "homeassistant.components.assist_pipeline",
             "homeassistant.components.esphome", "homeassistant.config_entries", "homeassistant.const", "homeassistant.core",
             "homeassistant.helpers", "homeassistant.helpers.aiohttp_client", "homeassistant.helpers.event", "aiohttp"]
    for name in names:
        mod = types.ModuleType(name)
        mod.__getattr__ = lambda attr: _Any()
        monkeypatch.setitem(sys.modules, name, mod)
    sys.modules["aiohttp"].ClientError = type("ClientError", (Exception,), {})
    package = types.ModuleType("nabu_pkg")
    package.__path__ = [str(SOURCE)]
    monkeypatch.setitem(sys.modules, "nabu_pkg", package)
    for name in ("nabu_outbox", "nabu_silence", "nabu_dictation"):
        spec = importlib.util.spec_from_file_location("nabu_pkg." + name, SOURCE / (name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, "nabu_pkg." + name, mod)
        spec.loader.exec_module(mod)
    return mod


def make(mod, tmp_path, router, up):
    loop = asyncio.get_running_loop()
    hass = types.SimpleNamespace(
        async_create_task=loop.create_task,
        async_add_executor_job=lambda fn, *a: loop.run_in_executor(None, fn, *a))
    c = mod.NabuDictationController(hass, types.SimpleNamespace(options={"nabu_dictation_mode": True}))
    c.outbox = mod.NabuOutbox(tmp_path / "outbox")
    c.report_activity = lambda phase: None

    async def send(text, *, dictation_id=None, inject=True):
        if up["state"] == "down":
            return False, "refused"
        router.ingest(text, dictation_id=dictation_id, inject=inject)
        return (False, "reply lost") if up["state"] == "reply_lost" else (True, None)
    c.async_send_dictation = send
    return c


def history(store):
    with store.connection() as db:
        return [r[0] for r in db.execute("SELECT text FROM capture_history ORDER BY created_at")]


def test_words_wait_on_disk_until_history_has_them_once(controller_class, tmp_path):
    store = Store(tmp_path / "s.sqlite")
    router = ExternalDictationRouter(store)

    async def main():
        up = {"state": "down"}
        c = make(controller_class, tmp_path, router, up)
        key = c.new_utterance()
        await c.keep_audio(key, b"\0\1" * 100, inject=True)
        assert await c.async_deliver(key, "Do not lose this.", inject=True) is False
        assert c.already_delivered("Do not lose this.") and not c.already_delivered("Do not lose this.")
        c.release(key)
        await c.async_retry_outbox()
        assert history(store) == [] and len(c.outbox.entries()) == 1
        c = make(controller_class, tmp_path, router, up)  # Home Assistant restarted meanwhile
        up["state"] = "reply_lost"
        await c.async_retry_outbox()
        up["state"] = "up"
        await c.async_retry_outbox()
        assert history(store) == ["Do not lose this."] and c.outbox.entries() == []
        assert list(c.outbox.directory.iterdir()) == []
    asyncio.run(main())
    assert len(router.poll("pc", idle_seconds=0)["items"]) == 1  # typed once although sent twice


def test_audio_without_words_is_transcribed_later_and_a_bad_entry_does_not_block(controller_class, tmp_path):
    store = Store(tmp_path / "s.sqlite")
    router = ExternalDictationRouter(store)

    async def main():
        c = make(controller_class, tmp_path, router, {"state": "up"})
        c.outbox.add("0000000000001_broken00", b"", inject=True)
        (c.outbox.directory / "0000000000001_broken00.pcm").unlink()
        c.outbox.add("0000000000002_interrup", b"\1\0" * 50, inject=False)
        busy = c.new_utterance()
        c.outbox.add(busy, b"\2\0" * 50, inject=True)

        async def words(pcm):
            assert pcm == b"\1\0" * 50
            return "Cut off mid sentence"
        c.transcriber = words
        await c.async_retry_outbox()
        assert [e["id"] for e in c.outbox.entries()] == [busy]
    asyncio.run(main())
    assert len(history(store)) == 1 and router.poll("pc", idle_seconds=0)["items"] == []


def test_a_restart_of_pinespeak_does_not_hide_new_dictations(tmp_path):
    store = Store(tmp_path / "s.sqlite")
    before = ExternalDictationRouter(store)
    for n in range(5):
        before.ingest(f"Old words {n}.")
    seen = before.poll("pc", idle_seconds=0)["next_cursor"]
    after = ExternalDictationRouter(store)
    after.cursor = max(after.cursor, seen)  # the clock moved on by at least this much
    after.ingest("New words.")
    assert [i["text"] for i in after.poll("pc", idle_seconds=0, after=seen)["items"]] == ["New words."]


def test_pinelink_asks_again_when_spark_counts_from_a_lower_number():
    sys.path.insert(0, str(SOURCE.parents[1] / "pinelink"))
    service_mod = pytest.importorskip("pinelink_service")
    asked, stop = [], types.SimpleNamespace(done=False)
    stop.is_set, stop.wait = (lambda: stop.done), (lambda _s: None)

    def post(route, body, timeout=0):
        asked.append(body["after"])
        if len(asked) == 3:
            stop.done = True
        return 200, {"ok": True, "nabu_mode": "dictation", "next_cursor": 1, "items": []}
    me = types.SimpleNamespace(
        _stop=stop, spark=types.SimpleNamespace(configured=True, post=post), effective_client_instance="x",
        capture_mute=types.SimpleNamespace(hold=lambda *a: None, release=lambda *a: None), _ext_dictation_cursor=9, _nabu_activity_seq=0, _seen_ext_ids=set(), nabu_mode="dictation",
        events=types.SimpleNamespace(publish=lambda *a: None), win32=types.SimpleNamespace(idle_seconds=lambda: 0, can_insert=lambda: True))
    cls = next(v for v in vars(service_mod).values() if hasattr(v, "_external_dictation_loop"))
    cls._external_dictation_loop(me)
    assert asked == [9, 0, 1]
