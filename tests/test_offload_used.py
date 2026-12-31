"""Used recordings leave the Clip only when that is safe; no device is contacted."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from pinespeak.api import BASE
from test_management import RID, SID, app, auth, fake_device  # noqa: F401

DATED = {"id": "20261227120000", "files": 1, "size": 5}
ITEM = {"id": SID, "files": 1, "size": 100}


def ready(app, hours_ago=30, inventory=(ITEM, DATED)):
    calls = fake_device(app)
    worker = app.state.worker
    worker.inventory_ready = True
    worker.last_full_discover = time.time()
    worker.last_inventory = [dict(item) for item in inventory]
    if hours_ago is not None:
        with app.state.store.connection() as db:
            db.execute("UPDATE recordings SET used_at=? WHERE id=?", (time.time() - hours_ago * 3600, RID))
    return worker, calls


def test_used_recording_leaves_the_clip_and_stays_on_spark(app):
    worker, calls = ready(app)
    assert asyncio.run(worker.offload_used())
    row = app.state.store.get(RID)
    assert calls == [SID] and row["device_deleted"] and row["text"] == "Selected edited words"
    assert app.state.audio_fixture.read_bytes() == b"fixture-only-audio"
    assert app.state.store.get_history("recording:" + RID)["text"] == "Selected edited words"
    worker.next_offload = 0
    assert not asyncio.run(worker.offload_used()) and calls == [SID]


@pytest.mark.parametrize("why", ["unused", "recent", "no_clock", "off", "busy", "sync", "trashed", "no_words",
                                 "changed_audio", "changed_inventory", "stale_inventory", "unconfirmed"])
def test_anything_doubtful_stays_on_the_clip(app, why):
    worker, calls = ready(app, None if why == "unused" else 1 if why == "recent" else 30,
                          (ITEM,) if why == "no_clock" else ({**ITEM, "size": 200}, DATED) if why == "changed_inventory" else (ITEM, DATED))
    store = app.state.store
    if why == "off": worker.config.offload_used_after_hours = 0
    if why == "busy":
        async def status(): return {"state": "RECORDING", "recording": True}
        worker.clip.status = status
    if why == "sync": store.enqueue("sync", "pending", session_id=SID)
    if why == "trashed": store.trash(RID, "test")
    if why == "no_words": store.edit(RID, {"edited_text": " "}, "test")
    if why == "changed_audio": app.state.audio_fixture.write_bytes(b"changed")
    if why == "stale_inventory": worker.last_full_discover -= 3600
    if why == "unconfirmed": store.session(SID, state="delete_unconfirmed")
    assert not asyncio.run(worker.offload_used())
    assert calls == [] and not store.get(RID)["device_deleted"]


def test_failed_delete_backs_off_and_is_not_repeated(app):
    worker, _ = ready(app)
    calls = fake_device(app, deleted=False)
    assert not asyncio.run(worker.offload_used())
    assert calls == [SID] and app.state.store.session(SID)["state"] == "delete_unconfirmed"
    assert worker.next_offload > time.time() + 600


def test_history_paste_or_copy_counts_as_use_without_touching_the_trace(app):
    store = app.state.store
    with TestClient(app) as c:
        for mode in ("history_copied", "history_inserted"):
            with store.connection() as db: db.execute("UPDATE recordings SET used_at=NULL")
            r = c.post(BASE + "/profiler/delivery", headers=auth(), json={"session_id": RID, "delivery_mode": mode})
            assert r.json()["ok"] and store.offload_candidates(time.time() + 1) == [SID]
        with store.connection() as db:
            assert db.execute("SELECT count(*) FROM dictation_traces WHERE delivery_mode IS NOT NULL").fetchone()[0] == 0
            db.execute("UPDATE recordings SET used_at=NULL")
        store.trace_upsert(SID, delivered_at=time.time(), delivery_mode="rtc_held")
        assert store.offload_candidates(time.time() + 1) == []
        store.trace_upsert(SID, delivery_mode="inserted")
        assert store.offload_candidates(time.time() + 1) == [SID]


def test_a_crowded_clip_is_cleared_sooner(app):
    """It lists 200 at most; what is recorded after that would never be found."""
    many = [ITEM, DATED] + [{"id": str(20261227130000 + n), "files": 1, "size": 5} for n in range(130)]
    worker, calls = ready(app, 3)
    assert not asyncio.run(worker.offload_used()) and calls == []
    worker.next_offload, worker.last_inventory = 0, many
    assert asyncio.run(worker.offload_used()) and calls == [SID]


def test_a_crowded_clip_still_keeps_what_was_used_just_now(app):
    many = [ITEM, DATED] + [{"id": str(20261227130000 + n), "files": 1, "size": 5} for n in range(130)]
    worker, calls = ready(app, 1, many)
    assert not asyncio.run(worker.offload_used()) and calls == []
