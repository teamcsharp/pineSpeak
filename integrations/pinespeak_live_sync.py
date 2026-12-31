"""Receive a physical recording while it is still being made.

Firmware 1.0.1 and later closes a segment every 3 s while a transfer runs, so
almost everything has arrived when the button is pressed to stop. The existing
owner's connection is used; nothing here starts, stops or changes a recording.
The Clip keeps its complete copy. Anything short of a provably whole session
falls back to the ordinary download, which asks only for the missing segments.
"""
import asyncio
import base64
import binascii
import json
import re
from collections import OrderedDict
from types import SimpleNamespace

MIN_FIRMWARE = (1, 0, 1)
GLYPHY_FIRMWARE = (1, 0, 2)
GLYPHY_TASKS = ("reading", "typed")
ANIM_FIRMWARE = (1, 0, 5)
ANIM_SLOTS = ("idle", "stopped", "reading", "typed", "history", "triple", "watch", "heard", "sync", "synced")


class Refused(Exception):
    """Why the Clip's screen cannot be changed now. Safe to show."""


async def hci(*command):
    """One command to Spark's Bluetooth chip, or None. BlueZ itself cannot change the timing of a link that stands."""
    try:
        run = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                   stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(run.communicate(), 3)
        return out.decode("ascii", "replace") if run.returncode == 0 else None
    except (OSError, asyncio.TimeoutError):
        return None


class FastLink:
    """While a recording is made and fetched, the two radios talk every 7.5 ms instead of every 30, at 2 Mbit/s.

    Measured on a weak link (-90 dBm), same file, taking turns: 22 to 41 KB/s instead of 10 to 12. Bluetooth ends a turn
    at the second damaged packet, so more turns are what helps there. The long-range (coded) modes were slower than the
    ordinary one. It costs the Clip more battery, so the ordinary timing comes back once all is fetched.
    """
    HOLD = 8.0  # the transfer that follows a recording may be asked for a moment later
    STALLED = 1.5
    STALLED_RECORDING = 6.0  # a segment is only sent once it is closed, every 3 s

    def __init__(self, live, run=hci):
        self.live, self.run, self.task = live, run, None

    def start(self):
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._keep())

    async def _set(self, handle, phy, interval):
        h = [f"{handle & 255:02x}", f"{handle >> 8:02x}"]
        send = lambda code, *data: self.run("sudo", "-n", "hcitool", "cmd", "0x08", code, *data)
        await send("0x0032", *h, "00", f"{phy:02x}", f"{phy:02x}", "00", "00")
        # interval, no latency, 16 s until the link counts as lost
        await send("0x0013", *h, f"{interval:02x}", "00", f"{interval:02x}", "00", "00", "00", "40", "06", "00", "00", "00", "00")

    async def _keep(self):
        live, address = self.live, str(getattr(self.live.get_existing(), "address", "") or "")
        found = re.search(re.escape(address) + r" handle (\d+)", await self.run("hcitool", "con") or "", re.I) if address else None
        if not found:
            return
        handle, epoch, phy = int(found[1]), live.journal.connection_epoch, 2
        await self._set(handle, phy, 6)
        seen, moved, wanted = None, live.loop.time(), live.loop.time()
        while live.journal.connection_epoch == epoch:
            recording, now = live.journal.state == "RECORDING", live.loop.time()
            if recording or live.active or live.ordinary:
                wanted = now
            elif now - wanted > self.HOLD:
                await self._set(handle, 1, 24)
                return
            if live._progress() != seen or not (live.active or live.ordinary):
                seen, moved = live._progress(), now
            elif phy == 2 and now - moved > (self.STALLED_RECORDING if recording else self.STALLED):
                phy = 1  # reaches a little further
                await self._set(handle, phy, 6)
            await asyncio.sleep(0.25)


def chunks(directory):
    return sorted(p for p in directory.glob("*.opus") if re.fullmatch(r"[0-9]{4}", p.stem))


class LiveSync:
    STALL_SECONDS = 8.0
    SILENT_SECONDS = 30.0  # the Clip answers nothing at all: a weak link, on which a new transfer would only start over
    PROBE_SECONDS = 4.0
    START_ATTEMPTS = 6

    def __init__(self, get_existing, journal, session_dir, transfer_factory, busy=lambda: False):
        self.get_existing, self.journal, self.session_dir = get_existing, journal, session_dir
        self.transfer_factory, self.busy = transfer_factory, busy
        self.loop = None
        self.sid = self.task = self.transfer = None
        self.stopped = False
        self.ordinary = 0  # ordinary downloads running; they share the receive buffers
        self.results = OrderedDict()
        self.firmware = None  # (connection_epoch, version)
        self.glyphy_task = None
        self.anim_lock = asyncio.Lock()
        self.fast = FastLink(self)
        journal.listener = self.observe

    def attach_loop(self, loop):
        self.loop = loop

    @property
    def active(self):
        return bool(self.task and not self.task.done())

    def receiving(self, sid):
        return sid in self.results or (self.sid == sid and self.active)

    def observe(self, event):
        """Called by the journal, possibly from another thread."""
        if self.loop is not None and event["type"] in ("recording.started", "recording.stopped"):
            self.loop.call_soon_threadsafe(self._event, dict(event))

    def _event(self, event):
        sid = event["session_id"]
        if event["type"] == "recording.stopped":
            if sid == self.sid:
                self.stopped = True
            return
        if event["source"] == "device":
            self.fast.start()
        if event["source"] == "device" and not self.active and not self.ordinary and not self.busy():
            self.sid, self.stopped = sid, False
            self.task = asyncio.create_task(self._run(sid))

    async def _run(self, sid):
        try:
            result = await self._receive(sid)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[live-sync] {sid}: {type(exc).__name__}: {exc}; will download after the recording")
            return
        if result is not None:
            self.results[sid] = result
            while len(self.results) > 8:
                self.results.popitem(last=False)

    async def _supported(self, device):
        epoch = self.journal.connection_epoch
        if not self.firmware or self.firmware[0] != epoch:
            reply = await device.send_command("AT+VERSION")
            match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", str(reply.get("firmware", "")))
            self.firmware = (epoch, tuple(map(int, match.groups())) if match else (0, 0, 0))
        return self.firmware[1] >= MIN_FIRMWARE

    def show_glyphy(self, task):
        """Put a task on the Clip's screen, only when the link has nothing better to do."""
        device = self.get_existing()
        if (task not in GLYPHY_TASKS or device is None or not device.is_connected
                or not self.firmware or self.firmware[0] != self.journal.connection_epoch
                or self.firmware[1] < GLYPHY_FIRMWARE
                or self.journal.state != "IDLE" or self.active or self.ordinary or self.busy()):
            return False

        async def send():
            try:
                await device.send_command("AT+GLYPHY=" + task)
            except Exception:
                pass  # Decoration only.

        self.glyphy_task = asyncio.create_task(send())
        return True

    async def screen(self, slot=None, data=None, crc=0, every=None, show=None, tell=None):
        """Change an animation on the Clip. It gives way to recordings between any two pieces."""
        async with self.anim_lock:
            device = self.get_existing()
            if device is None or not device.is_connected:
                raise Refused("The pendant is not connected")
            if not await self._supported(device) or self.firmware[1] < ANIM_FIRMWARE:
                raise Refused("The pendant needs firmware 1.0.5 for animations")
            epoch = self.journal.connection_epoch

            async def ask(command):
                for _ in range(150):
                    if self.journal.connection_epoch != epoch or not device.is_connected:
                        raise Refused("The pendant went out of range")
                    if self.journal.state == "IDLE" and not (self.active or self.ordinary or self.busy()):
                        break
                    await asyncio.sleep(0.2)
                else:
                    raise Refused("The pendant is busy with a recording")
                try:
                    reply = await device.send_command("AT+ANIM=" + command)
                except Exception as exc:
                    raise Refused("The pendant did not answer") from exc
                if not reply.get("ok"):
                    raise Refused(str(reply.get("msg") or "The pendant refused the animation")[:100])

            if every is not None:
                await ask(f"every,{int(every)}")
            if slot in ANIM_SLOTS and data is None:
                await ask("drop," + slot)
            elif slot in ANIM_SLOTS:
                await ask(f"new,{len(data)}")
                for at in range(0, len(data), 168):  # a command holds at most 255 characters
                    await ask(f"w,{at},{base64.b64encode(data[at:at + 168]).decode()}")
                await ask(f"keep,{slot},{crc:08x}")
            if tell:
                await ask("tell," + tell)
            if show in ANIM_SLOTS:
                await ask("show," + show)

    async def _receive(self, sid):
        device = self.get_existing()
        if device is None or not await self._supported(device):
            return None
        directory = self.session_dir(device, sid)
        if directory.exists() and chunks(directory):
            return None  # Not a fresh recording: leave it to the ordinary download.
        info = SimpleNamespace(id=sid, files=0, size=None, bookmarks=0, mode="normal", channels=1, sample_rate=16000)
        self.transfer = self.transfer_factory(device)
        for attempt in range(self.START_ATTEMPTS):
            try:
                received = await self.transfer.download_session(
                    sid, directory, continuous=True, timeout=86400.0, session_info=info)
                break
            except Exception as exc:
                # The first segment may not be on the card yet.
                if self.stopped or attempt + 1 == self.START_ATTEMPTS or "not found" not in str(exc).lower():
                    raise
                await asyncio.sleep(0.3)
        return self._whole(device, sid, directory, received)

    def _whole(self, device, sid, directory, received):
        """The device's own end-of-session count must match gapless local segments."""
        files = chunks(directory)
        done = getattr(device, "_pinespeak_transfer_done", None)
        names = [f"{n:04d}.opus" for n in range(1, len(files) + 1)]
        if (not files or done != (sid, len(files)) or [p.name for p in files] != names
                or {f["name"] for f in received.get("files", [])} != set(names)
                or (self.journal.state == "RECORDING" and self.journal.session_id == sid)):
            print(f"[live-sync] {sid}: {len(files)} segments, device reported {done}; will complete it normally")
            return None
        rows = [{"name": p.name, "path": str(p), "size": p.stat().st_size} for p in files]
        return {**received, "session_id": sid, "files": rows, "file_count": len(rows), "bookmarks": [],
                "total_size": sum(r["size"] for r in rows), "status": "synced", "complete": True, "transport": "ble-live"}

    def _progress(self):
        device = self.get_existing()
        return (len(getattr(device, "_session_files", ())), len(getattr(device, "_current_file_data", b"")))

    async def collect(self, sid):
        """The finished live result, or None when the ordinary download must run.

        Also waits out a live transfer of another session, which would
        otherwise share its receive buffers with the download that follows.
        """
        if sid in self.results:
            return self.results.pop(sid)
        if not self.active:
            return None
        task, seen, quiet_from = self.task, self._progress(), self.loop.time()
        while not task.done():
            await asyncio.wait([task], timeout=0.25)
            now = self._progress()
            if now != seen:
                seen, quiet_from = now, self.loop.time()
            elif self.loop.time() - quiet_from > self.STALL_SECONDS:
                if self.loop.time() - quiet_from < self.SILENT_SECONDS and not await self._answers():
                    continue
                if task.done() or self._progress() != seen:
                    continue
                print(f"[live-sync] {self.sid}: stalled; completing it normally")
                if self.transfer is not None:
                    try:
                        await asyncio.wait_for(self.transfer.cancel(), 5)
                    except Exception:
                        pass
                    await asyncio.wait([task], timeout=3)
                if not task.done():
                    task.cancel()
                    await asyncio.wait([task], timeout=3)
                break
        return self.results.pop(sid, None)

    async def _answers(self):
        """Does the Clip still answer? Then a transfer that brings nothing has really stopped."""
        try:
            await asyncio.wait_for(self.get_existing().send_command("AT+GSTAT"), self.PROBE_SECONDS)
            return True
        except Exception:
            return False

    async def confirm(self, device, sid, directory, result):
        """A download that counts as incomplete although all of it is here: the Clip's list was not understood before it.

        Asked again, the Clip must name exactly these segments and bytes. That is one answer instead of another download.
        """
        try:
            files = chunks(directory)
            if result.get("complete") is True or [p.name for p in files] != [f"{n:04d}.opus" for n in range(1, len(files) + 1)]:
                return result
            now = await self.transfer_factory(device).commands.get_session_info(sid)
            if files and now.files == len(files) and now.size == sum(p.stat().st_size for p in files):
                return {**self.whole_totals(result, directory), "complete": True, "status": "synced"}
        except Exception:
            pass
        return result

    async def save_bookmarks(self, device, sid, directory):
        """After the words are on their way; the link is idle by then."""
        try:
            marks = await self.transfer_factory(device).commands.get_bookmarks(sid)
            (directory / "bookmarks.json").write_text(json.dumps([{"offset": b.offset} for b in marks], indent=2))
        except Exception:
            pass

    @staticmethod
    def resume_point(directory):
        """First segment still missing after a partial live transfer, or None for all of it."""
        have = {p.name for p in chunks(directory)} if directory.exists() else set()
        number = 1
        while f"{number:04d}.opus" in have:
            number += 1
        return f"{number:04d}.opus" if number > 1 else None

    @staticmethod
    def whole_totals(result, directory):
        """A resumed download reports only its own segments; count the session."""
        files = chunks(directory)
        return {**result, "files": [{"name": p.name, "path": str(p), "size": p.stat().st_size} for p in files],
                "file_count": len(files), "total_size": sum(p.stat().st_size for p in files)}


def install(app, get_existing, journal, session_dir, transfer_factory, busy):
    live = LiveSync(get_existing, journal, session_dir, transfer_factory, busy)

    @app.on_event("startup")
    async def _attach():
        live.attach_loop(asyncio.get_running_loop())

    @app.get("/api/live-sync/{session_id}")
    async def live_sync_status(session_id: str):
        return {"ok": True, "receiving": live.receiving(session_id)}

    @app.post("/api/glyphy/{task}")
    async def glyphy(task: str):
        return {"ok": True, "shown": live.show_glyphy(task)}

    from fastapi import Body, HTTPException

    @app.post("/api/anim")
    async def anim(body: dict = Body(...)):
        data, every, tell = body.get("data"), body.get("every"), body.get("tell")
        try:
            data = None if data is None else base64.b64decode(data, validate=True)
            if every is not None and not 0 <= int(every) <= 240 or data is not None and len(data) > 16 + 120 * 528:
                raise ValueError
            if tell is not None and not re.fullmatch(r"[ -~]{1,199}", str(tell)):
                raise ValueError
            await live.screen(body.get("slot"), data, int(body.get("crc") or 0), every, body.get("show"), tell)
        except (ValueError, TypeError, binascii.Error):
            raise HTTPException(422, "Not an animation")
        except Refused as exc:
            raise HTTPException(503, str(exc))
        return {"ok": True}

    return live
