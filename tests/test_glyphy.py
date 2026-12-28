"""Glyphy on the Clip follows only a recording that was just made, and never gets in the way."""
import asyncio
import time

import httpx

from pinespeak.adapters import Clip
from test_offload_used import BASE, SID, TestClient, app, auth  # noqa: F401 (app is a fixture)


def test_typed_is_shown_for_a_fresh_delivery_only(app):
    worker, store, shown = app.state.worker, app.state.store, []

    async def glyphy(task):
        shown.append(task)
    worker.clip.glyphy = glyphy

    with TestClient(app) as c:
        def deliver(stopped, mode="pasted"):
            with store.connection() as db:
                db.execute("DELETE FROM dictation_traces")
            store.trace_upsert(SID, recording_stopped_at=stopped)
            r = c.post(BASE + "/profiler/delivery", headers=auth(), json={"session_id": SID, "delivery_mode": mode})
            assert r.json()["ok"]
        deliver(time.time() - 3600)
        deliver(time.time() - 3, "rtc_held")
        assert shown == []
        deliver(time.time() - 3)
        assert shown == ["typed"]


def test_an_unreachable_clip_is_ignored():
    async def main():
        clip = Clip("http://127.0.0.1:9")
        await clip.lock.acquire()  # a long download holds the ordinary queue
        await asyncio.wait_for(clip.glyphy("typed"), 5)
        await clip.client.aclose()
    asyncio.run(main())
