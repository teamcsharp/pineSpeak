"""The Clip ignores its button in Wi-Fi mode, so PineSpeak must keep it out of it."""
import asyncio
import time

import pytest

from pinespeak.config import Config
from pinespeak.store import Store
from pinespeak.worker import Worker


@pytest.fixture
def worker(tmp_path):
    config = Config(data_dir=tmp_path, recordings_dir=tmp_path / "r", legacy_transcripts_dir=tmp_path / "t",
                    clients_file=tmp_path / "c.json")
    w = Worker(config, Store(tmp_path / "test.sqlite"))
    w.calls = []

    async def request(method, path, body=None, **_):
        w.calls.append((method, path))
        return {"ok": True, "router_configured": True, "sta_up": False}
    w.clip.request = request
    return w


def test_arriving_home_with_a_big_backlog_never_turns_wifi_on(worker):
    async def scenario():
        synced = []

        async def status():
            return {"state": "IDLE"}

        async def sync(sid):
            synced.append(sid)
            raise ValueError("stop before import")
        worker.clip.status, worker.clip.sync = status, sync
        worker.note_status({"state": "IDLE"})
        for n in range(6):
            sid = f"2026122820000{n}"
            worker.store.session(sid, {"id": sid, "files": 9, "size": 400000})
            worker.store.enqueue("sync", "sync:" + sid, session_id=sid, priority=5)
        for _ in range(6):
            await worker.execute(worker.store.claim(device_ready=True, kind="device"))
        assert len(set(synced)) == 6
        assert not [c for c in worker.calls if "wifi" in c[1]]
        await worker.close()
    asyncio.run(scenario())


def test_wifi_left_on_is_switched_off_only_when_unused(worker):
    async def scenario():
        off = ("POST", "/api/wifi/off")
        worker.WIFI_IDLE_SECONDS = .05
        for state, extra in (("IDLE", {}), ("WIFI_SYNC", {"recording": True}), ("WIFI_SYNC", {"sync": True})):
            worker.note_status({"state": state, **extra})
            for _ in range(2):
                await worker.release_wifi()
                await asyncio.sleep(.06)
            assert off not in worker.calls
        worker.note_status({"state": "WIFI_SYNC"})
        await worker.release_wifi()
        assert off not in worker.calls  # not at first sight
        await asyncio.sleep(.06)
        await worker.release_wifi()
        assert worker.calls.count(off) == 1 and worker.next_presence == 0
        await worker.close()
    asyncio.run(scenario())


def test_failed_switch_off_is_retried_by_the_presence_loop(worker):
    async def scenario():
        tries = []

        async def status():
            return {"state": "IDLE" if len(tries) > 1 else "WIFI_SYNC"}

        async def request(method, path, body=None, **_):
            tries.append(path)
            if len(tries) == 1:
                raise RuntimeError("weak link")
            return {"ok": True}
        worker.clip.status, worker.clip.request = status, request
        worker.WIFI_IDLE_SECONDS = .1
        worker.note_status({"state": "WIFI_SYNC"})
        worker.next_presence = 0
        poll = asyncio.create_task(worker.poll_presence())
        end = time.monotonic() + 12
        while worker.status.get("state") != "IDLE" and time.monotonic() < end:
            await asyncio.sleep(.05)
        poll.cancel()
        await asyncio.gather(poll, return_exceptions=True)
        assert tries == ["/api/wifi/off"] * 2 and worker.status["state"] == "IDLE"
        await worker.close()
    asyncio.run(scenario())
