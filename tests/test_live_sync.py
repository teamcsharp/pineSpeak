"""Recordings received while they are being made are used only when provably whole."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1] / "integrations"


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


live_sync, button_events = load("pinespeak_live_sync"), load("pinespeak_button_events")
SID, OTHER = "20261228010203", "20261228010909"


class Device:
    is_connected = True

    def __init__(self, version="1.0.1"):
        self.version, self.sent = version, []
        self._session_files, self._current_file_data = {}, bytearray()
        self._pinespeak_transfer_done = None

    async def send_command(self, command):
        self.sent.append(command)
        return {"ok": True, "firmware": self.version}


class Transfer:
    """Stands in for the SDK transfer: segments appear until `finish` is set."""
    plan = {}

    def __init__(self, device):
        self.device, self.canceled = device, False

    async def download_session(self, sid, directory, **options):
        plan = self.plan
        assert options["continuous"] is True
        plan["starts"] = plan.get("starts", 0) + 1
        if plan["starts"] <= plan.get("not_ready", 0):
            raise RuntimeError("Session or file not found")
        directory.mkdir(parents=True, exist_ok=True)
        rows = []
        for name in plan["segments"]:
            (directory / name).write_bytes(b"x" * 10)
            self.device._session_files[name] = b"x"
            rows.append({"name": name})
            await asyncio.sleep(0)
        await plan["finish"].wait()
        self.device._pinespeak_transfer_done = (sid, plan["count"])
        return {"files": rows, "channels": 1, "sample_rate": 16000}

    async def cancel(self):
        self.canceled = True
        self.plan["cancelled"] = True


def scenario(tmp_path, body, version="1.0.1", **plan):
    async def main():
        Transfer.plan = {"segments": ["0001.opus", "0002.opus"], "count": 2, "finish": asyncio.Event(), **plan}
        device = Device(version)
        journal = button_events.ButtonEvents(lambda: device)
        journal.attach(device)
        live = live_sync.LiveSync(lambda: device, journal, lambda _d, sid: tmp_path / sid, Transfer)
        live.attach_loop(asyncio.get_running_loop())
        say = lambda state, sid=None: journal.receive(device, {"event": "state", "state": state, "session": sid})
        say("IDLE")
        say("RECORDING", SID)
        for _ in range(20):
            await asyncio.sleep(0)
        return await body(SimpleNamespace(live=live, say=say, device=device, plan=Transfer.plan, dir=tmp_path / SID))
    return asyncio.run(main())


def test_recording_is_ready_when_it_stops(tmp_path):
    async def body(x):
        assert x.live.receiving(SID) and x.live.active
        x.say("IDLE", SID)
        x.plan["finish"].set()
        result = await x.live.collect(SID)
        assert result["complete"] is True and result["file_count"] == 2 and result["total_size"] == 20
        assert await x.live.collect(SID) is None
    scenario(tmp_path, body)


@pytest.mark.parametrize("plan", [
    {"count": 3},                                               # the Clip says there is more
    {"segments": ["0001.opus", "0003.opus"], "count": 2},       # a gap
    {"segments": [], "count": 0},
])
def test_anything_short_of_whole_falls_back(tmp_path, plan):
    async def body(x):
        x.say("IDLE", SID)
        x.plan["finish"].set()
        assert await x.live.collect(SID) is None
        assert not x.live.receiving(SID)
    scenario(tmp_path, body, **plan)


def test_transfer_that_ends_while_still_recording_is_not_trusted(tmp_path):
    async def body(x):
        x.plan["finish"].set()
        assert await x.live.collect(SID) is None
    scenario(tmp_path, body)


def test_older_firmware_is_left_alone(tmp_path):
    async def body(x):
        assert "starts" not in x.plan and x.device.sent == ["AT+VERSION"]
        assert await x.live.collect(SID) is None
    scenario(tmp_path, body, version="1.0.0")


def test_start_retries_until_the_first_segment_exists(tmp_path, monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(live_sync.asyncio, "sleep", lambda _s: real(0))

    async def body(x):
        x.say("IDLE", SID)
        x.plan["finish"].set()
        # A stop during the retries ends them; started in time it completes.
        assert x.plan["starts"] == 3
        assert (await x.live.collect(SID))["complete"] is True
    scenario(tmp_path, body, not_ready=2)


def test_stalled_transfer_is_cancelled_and_resumed_from_the_missing_segment(tmp_path):
    async def body(x):
        x.live.STALL_SECONDS = 0.1
        x.say("IDLE", SID)
        assert await x.live.collect(SID) is None
        assert x.plan["cancelled"] and not x.live.active
        assert x.live.resume_point(x.dir) == "0003.opus"
        (x.dir / "0001.opus").unlink()
        assert x.live.resume_point(x.dir) is None
    scenario(tmp_path, body)


def test_a_silent_link_is_waited_for_instead_of_starting_over(tmp_path):
    async def body(x):
        x.live.STALL_SECONDS, x.live.PROBE_SECONDS = 0.1, 0.05
        x.say("IDLE", SID)

        async def nothing(command):
            await asyncio.sleep(9)
        x.device.send_command = nothing
        waiting = asyncio.create_task(x.live.collect(SID))
        await asyncio.sleep(1)
        assert not waiting.done() and "cancelled" not in x.plan
        x.plan["finish"].set()
        assert (await waiting)["complete"] is True
        assert "cancelled" not in x.plan
    scenario(tmp_path, body)


def test_a_link_that_stays_silent_is_given_up(tmp_path):
    async def body(x):
        x.live.STALL_SECONDS, x.live.PROBE_SECONDS, x.live.SILENT_SECONDS = 0.1, 0.05, 0.5
        x.say("IDLE", SID)

        async def nothing(command):
            await asyncio.sleep(9)
        x.device.send_command = nothing
        assert await x.live.collect(SID) is None and x.plan["cancelled"]
    scenario(tmp_path, body)


@pytest.mark.parametrize("files,size,whole", [(2, 20, True), (3, 30, False), (2, 21, False), (0, 0, False)])
def test_all_of_it_is_here_after_all(tmp_path, files, size, whole):
    async def main():
        for n in (1, 2):
            (tmp_path / f"000{n}.opus").write_bytes(b"x" * 10)

        class Commands:
            async def get_session_info(self, sid):
                return SimpleNamespace(files=files, size=size)
        live = live_sync.LiveSync(lambda: None, SimpleNamespace(), None, lambda d: SimpleNamespace(commands=Commands()))
        short = {"complete": False, "status": "incomplete", "files": [{"name": "0002.opus"}]}
        result = await live.confirm(None, SID, tmp_path, short)
        assert (result["complete"] is True) is whole
        assert result == short if not whole else (result["file_count"], result["total_size"]) == (2, 20)
        (tmp_path / "0001.opus").unlink()
        assert await live.confirm(None, SID, tmp_path, short) == short  # a gap
    asyncio.run(main())


def test_second_recording_keeps_the_first_result(tmp_path):
    async def body(x):
        x.say("IDLE", SID)
        x.plan["finish"].set()
        while x.live.active:
            await asyncio.sleep(0.01)
        x.say("RECORDING", OTHER)
        await asyncio.sleep(0.01)
        assert (await x.live.collect(SID))["session_id"] == SID
    scenario(tmp_path, body)


def test_running_download_is_never_disturbed(tmp_path):
    async def body(x):
        x.say("IDLE", SID)
        x.plan["finish"].set()
        await x.live.collect(SID)
        x.live.ordinary = 1
        x.say("RECORDING", OTHER)
        await asyncio.sleep(0.01)
        assert not x.live.active and not x.live.receiving(OTHER)
    scenario(tmp_path, body)


def test_the_link_is_fast_only_while_it_is_needed(tmp_path):
    async def body(x):
        sent, live = [], x.live
        x.device.address = "F9:6B:1C:0B:81:12"

        async def run(*command):
            sent.append(command)
            return "\t< LE F9:6B:1C:0B:81:12 handle 512 state 1 lm CENTRAL AUTH ENCRYPT" if command[-1] == "con" else ""
        live.fast = fast = live_sync.FastLink(live, run)
        fast.HOLD = fast.STALLED = .3
        phy = lambda: [c[9] for c in sent if "0x0032" in c]
        timing = lambda: [c[8] for c in sent if "0x0013" in c]
        fast.start()
        fast.start()
        await asyncio.sleep(.1)
        assert phy() == ["02"] and timing() == ["06"] and sent[1][5:8] == ("0x0032", "00", "02")
        x.say("IDLE", SID)
        await asyncio.sleep(.8)  # nothing arrives any more: the mode that reaches further
        assert phy() == ["02", "01"] and timing() == ["06", "06"]
        x.plan["finish"].set()
        await live.collect(SID)
        await asyncio.wait_for(fast.task, 3)
        assert phy()[-1] == "01" and timing() == ["06", "06", "18"]
    scenario(tmp_path, body)


def test_a_radio_that_cannot_be_changed_is_left_alone(tmp_path):
    async def body(x):
        x.device.address = "F9:6B:1C:0B:81:12"
        sent = []

        async def run(*command):
            sent.append(command)
        fast = live_sync.FastLink(x.live, run)
        fast.start()
        await fast.task
        assert len(sent) == 1
        assert await live_sync.hci("no such program") is None
    scenario(tmp_path, body)


def test_glyphy_is_shown_only_on_an_idle_link_with_new_firmware():
    async def main():
        for version, state, expected in (("1.0.2", "IDLE", True), ("1.0.1", "IDLE", False), ("1.0.2", "RECORDING", False)):
            device = Device(version)
            journal = button_events.ButtonEvents(lambda: device)
            journal.attach(device)
            live = live_sync.LiveSync(lambda: device, journal, None, Transfer)
            assert live.show_glyphy("typed") is False  # version not known yet
            await live._supported(device)
            journal.receive(device, {"event": "state", "state": state, "session": SID if state == "RECORDING" else None})
            assert live.show_glyphy("typed") is expected
            assert live.show_glyphy("anything") is False
            if expected:
                await live.glyphy_task
            assert ("AT+GLYPHY=typed" in device.sent) is expected
    asyncio.run(main())
