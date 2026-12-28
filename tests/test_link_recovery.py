"""Fast recovery and gentle listing on a weak Clip link; no Bluetooth is used."""
import asyncio
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from pinespeak.config import Config
from pinespeak.store import Store
from pinespeak.worker import DeviceUnavailable, Worker

SDK = Path("/home/ehm_eckx/services/reSpeaker_Clip/applications/clip/tests")
STAGED = Path(__file__).resolve().parents[1] / "runtime/rtc-stage/client.py"


@pytest.fixture
def worker(tmp_path):
    config = Config(data_dir=tmp_path, recordings_dir=tmp_path / "r", legacy_transcripts_dir=tmp_path / "t",
                    clients_file=tmp_path / "c.json")
    return Worker(config, Store(tmp_path / "test.sqlite"))


def journal(worker, connected, **lease):
    current = {"closed": False, "pending": lease} if lease else None
    worker.button_link = SimpleNamespace(last_snapshot={"connected": connected, "state": "IDLE"},
                                         last_snapshot_at=time.time(), current=current)


def test_observed_drop_reconnects_at_once_and_keeps_trying(worker):
    async def scenario():
        answers = []

        async def status():
            answers.append(time.monotonic())
            if len(answers) < 3:
                raise RuntimeError("not found")
            return {"state": "IDLE"}
        worker.clip.status = status
        worker.note_status({"state": "IDLE"})
        worker.next_presence = time.time() + 60
        journal(worker, True)
        poll = asyncio.create_task(worker.poll_presence())
        await asyncio.sleep(.2)
        assert not answers and worker.connected
        journal(worker, False)
        began = time.monotonic()
        while len(answers) < 3 and time.monotonic() - began < 9:
            await asyncio.sleep(.05)
        poll.cancel()
        await asyncio.gather(poll, return_exceptions=True)
        assert len(answers) == 3 and worker.connected and len(worker.drops) == 1
        assert answers[0] - began < 1.5 and answers[2] - began < 8
        await worker.close()
    asyncio.run(scenario())


def test_long_absence_keeps_searching_so_arrival_connects_promptly(worker):
    async def scenario():
        async def status():
            raise RuntimeError("away")
        worker.clip.status = status
        for age, limit in ((10, 2), (900, 3), (86400, 3)):
            worker.last_seen = time.time() - age
            with pytest.raises(DeviceUnavailable):
                await worker.refresh_status()
            assert limit - 2 < worker.next_presence - time.time() <= limit
        await worker.close()
    asyncio.run(scenario())


def test_brief_gap_uses_newest_page_but_new_work_or_continuity_needs_full(worker):
    assert not worker.recent_discovery_is_enough()  # never fully listed
    worker.last_full_discover = time.time() - 60
    worker.inventory_ready = False
    journal(worker, True)
    assert worker.recent_discovery_is_enough()
    journal(worker, True, sid={"continuity": True})
    assert not worker.recent_discovery_is_enough()
    journal(worker, True)
    worker.last_full_discover = time.time() - 700
    assert not worker.recent_discovery_is_enough()
    # A link that keeps dropping gets fewer full listings, not none.
    worker.drops.extend([time.time()] * 3)
    assert worker.link_unstable() and worker.recent_discovery_is_enough()
    worker.last_full_discover = time.time() - 3700
    assert not worker.recent_discovery_is_enough()
    worker.drops.clear()
    worker.drops.extend([time.time() - 3600] * 5)
    assert not worker.link_unstable()


def test_return_with_an_unseen_recording_syncs_it_then_lists_everything(worker):
    async def scenario():
        items = [{"id": "20261227120000", "files": 1, "size": 10}]

        async def recent(per_page=12):
            return items
        worker.clip.recent_sessions = recent
        worker.note_status({"state": "IDLE"})
        journal(worker, True)
        assert await worker.discover_recent(priority=10)
        assert worker.recent_unknown == 1
        assert worker.store.jobs()["items"][0]["session_id"] == "20261227120000"
        assert await worker.discover_recent(priority=10)
        assert worker.recent_unknown == 0
        await worker.close()
    asyncio.run(scenario())


@pytest.mark.skipif(not (STAGED.exists() and SDK.exists()), reason="staged Clip SDK is only on Spark")
@pytest.mark.parametrize("outstanding", [0, 1])
def test_command_on_a_lost_link_fails_immediately(outstanding):
    before = list(sys.path)
    sys.path.insert(0, str(SDK))
    # bleak lives in the Clip service environment, not in PineSpeak's.
    sys.path.extend(map(str, SDK.glob(".venv/lib/python3*/site-packages")))
    try:
        spec = importlib.util.spec_from_file_location("clip.link_recovery_staged", STAGED)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = before

    async def scenario():
        device = module.ClipDevice(address="00:00:00:00:00:00", debug=False)
        written = []

        async def write(_uuid, data):
            written.append(data)
        device.client = SimpleNamespace(is_connected=True, write_gatt_char=write)
        device._connected, device._loop, device._response_queue = True, asyncio.get_running_loop(), asyncio.Queue()
        device._outstanding = outstanding
        pending = asyncio.create_task(device.send_command("AT+GSTAT"))
        await asyncio.sleep(.05)
        assert not pending.done() and len(written) == 1 - outstanding
        began = time.monotonic()
        device.client.is_connected = False
        device._pinespeak_button_disconnected(device.client)
        with pytest.raises(module.ConnectionError):
            await asyncio.wait_for(pending, 2)
        assert time.monotonic() - began < 1
        # An old client's late callback never disturbs the current link.
        device._reset_link_state()
        device._response_queue, device.client = asyncio.Queue(), SimpleNamespace(is_connected=True, write_gatt_char=write)
        device._pinespeak_button_disconnected(object())
        pending = asyncio.create_task(device.send_command("AT+GSTAT"))
        await asyncio.sleep(.05)
        device._response_queue.put_nowait(json.dumps({"ok": True, "data": {"state": "IDLE"}}))
        assert (await asyncio.wait_for(pending, 1))["ok"] is True
    asyncio.run(scenario())
