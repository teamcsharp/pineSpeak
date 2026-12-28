"""An empty last segment must not keep the Clip busy forever."""
import asyncio
import os
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from pinespeak.adapters import TransferIncomplete
from pinespeak.config import Config
from pinespeak.store import Store
from pinespeak.worker import Worker

SDK = Path(os.environ.get("PINESPEAK_TEST_CLIP_SDK", "/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests"))


def worker_with(tmp_path, progress):
    config = Config(tmp_path / "data", tmp_path / "audio", tmp_path / "legacy", tmp_path / "c.json", scheduler=False)
    store = Store(config.data_dir / "t.sqlite")
    worker = Worker(config, store)

    async def status():
        return {"state": "IDLE", "recording": False}

    async def sync(sid):
        raise TransferIncomplete("incomplete", progress=progress)

    worker.clip.status, worker.clip.sync = status, sync
    worker._fresh_ble_connected = lambda *_: (True, {})
    return worker, store


def run_until_slow(worker, store, limit):
    async def scenario():
        job = worker.queue_sync("20261228230730")
        for count in range(1, limit + 1):
            with store.connection() as db:
                db.execute("UPDATE jobs SET available_at=0")
            claimed = store.claim()
            row = store.job(job["id"])
            assert claimed, (count, row["state"], row["error"], row["available_at"] - time.time())
            await worker.execute(claimed)
            row = store.job(job["id"])
            if row["state"] == "failed" or row["available_at"] - time.time() > 5:
                return count, row
        return None, row
    return asyncio.run(scenario())


def test_quick_retries_without_progress_run_out(tmp_path):
    worker, store = worker_with(tmp_path, progress=False)
    count, row = run_until_slow(worker, store, 60)
    assert count == Worker.QUICK_RETRIES + 1
    assert row["state"] == "awaiting_retry"


def test_a_transfer_that_progresses_stays_quick(tmp_path):
    worker, store = worker_with(tmp_path, progress=True)
    count, row = run_until_slow(worker, store, Worker.QUICK_RETRIES + 10)
    assert count is None and row["state"] == "awaiting_retry"


@pytest.mark.skipif(not (SDK / "clip/transfer.py").exists(), reason="Clip SDK is on Spark")
@pytest.mark.parametrize("sizes, files, device_size, complete", [
    ([10, 20], 3, 30, True),     # empty last segment
    ([10, 20], 3, 45, False),    # the last segment has audio
    ([10, 20], 4, 30, False),    # more than the last one is missing
    ([10], 3, 10, False),
])
def test_empty_last_segment_counts_as_complete(tmp_path, monkeypatch, sizes, files, device_size, complete):
    monkeypatch.syspath_prepend(str(SDK))
    for name in [n for n in sys.modules if n == "clip" or n.startswith("clip.")]:
        monkeypatch.delitem(sys.modules, name)
    bleak, exceptions = ModuleType("bleak"), ModuleType("bleak.exc")
    bleak.BleakClient = bleak.BleakScanner = object
    exceptions.BleakError = OSError
    monkeypatch.setitem(sys.modules, "bleak", bleak)
    monkeypatch.setitem(sys.modules, "bleak.exc", exceptions)
    from clip.transfer import SessionSync
    for number, size in enumerate(sizes, 1):
        (tmp_path / f"{number:04d}.opus").write_bytes(b"x" * size)
    sync = SessionSync.__new__(SessionSync)

    async def info(sid):
        return SimpleNamespace(files=files, size=device_size, synced_files=len(sizes))

    async def download(*args, **kwargs):
        return {"files": [], "total_files": files}

    sync.commands = SimpleNamespace(get_session_info=info)
    sync.download_session = download
    result = asyncio.run(sync.sync("20261228230730", tmp_path, start_file=f"{len(sizes) + 1:04d}.opus"))
    assert result["complete"] is complete
    assert result["status"] == ("synced" if complete else "incomplete")
