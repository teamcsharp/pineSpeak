"""PineNote for the other devices in the house, at http://pine.local.

This opens a second door on port 80 of Spark and announces the name on the network. It belongs to the service, so it is there
whenever Spark runs, whatever the computers do, and it is on unless somebody switched it off. A device is let in once, with a
code shown in PineNote on the computer, and is remembered by a cookie. Switched off, the door is closed. Only the
fingerprint of each device's key is kept.
"""
import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import secrets
import shutil
import socket
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from . import qr

log = logging.getLogger(__name__)
NAME, NICE = "pine.local", "pine.note"
COOKIE, YEAR = "pinenote", 400 * 86400  # as long as browsers keep one
CODE_LASTS, WRONG_CODES = 600, 5
AGAIN = 15  # seconds until a door that could not be opened, or fell shut, is tried again
SCOPES = ["read", "write", "device"]


class NotAllowed(ValueError):
    pass


class _Door(uvicorn.Server):
    """A server beside the main one: the signals of the program stay with that."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield


def _mark(key):
    return hashlib.sha256(key.encode()).hexdigest()


class Share:
    def __init__(self, folder, address, port=80, announce=True):
        self.file, self.address, self.port, self.announce = Path(folder) / "share.json", address, port, announce
        self.lock, self.code, self.tries = threading.Lock(), None, []
        self.app = self.door = self.task = self.names = self.guard = None
        self.error = ""
        try:
            self.kept = json.loads(self.file.read_text())
        except (OSError, ValueError):
            self.kept = {"on": True, "devices": []}

    def _save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        new = self.file.with_suffix(".new")
        new.touch(mode=0o600)
        new.write_text(json.dumps(self.kept))
        new.replace(self.file)

    # ---- the door

    @property
    def open(self):
        return bool(self.task and not self.task.done())

    async def start(self):
        """Open it, when it is switched on, and see to it that it stays open."""
        if not self.kept["on"]:
            return
        if not self.guard or self.guard.done():
            self.guard = asyncio.create_task(self._watch())
        await self._open()

    async def _watch(self):
        while True:
            await asyncio.sleep(AGAIN)
            if not self.open:
                try:
                    await self._open()
                except Exception as exc:
                    log.warning("PineNote on the network: %s", exc)

    async def _open(self):
        if self.open:
            return
        if self.names:  # of a door that fell shut
            self.names.cancel()
        trouble = self.error
        self.error = ""
        listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # on Windows this would share the port with another program
                listening.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listening.bind(("0.0.0.0", self.port))
        except OSError as exc:
            listening.close()
            self.error = "Spark may not open port 80" if isinstance(exc, PermissionError) else "Port 80 on Spark is taken by another program"
            if self.error != trouble:
                log.warning("PineNote on the network: %s (%s)", self.error, exc)
            return
        self.port_now = listening.getsockname()[1]
        self.door = _Door(uvicorn.Config(self.app, lifespan="off", log_config=None, access_log=False, timeout_graceful_shutdown=2))
        self.task = asyncio.create_task(self.door.serve(sockets=[listening]))
        self.names = asyncio.create_task(self._announce()) if self.announce else None

    async def _announce(self):
        """Tell the network who pine.local is, for as long as the door is open."""
        tool = shutil.which("avahi-publish")
        while tool:
            said = await asyncio.create_subprocess_exec(tool, "-a", "-R", NAME, self.address, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            try:
                await said.wait()
            except asyncio.CancelledError:
                if said.returncode is None:
                    said.terminate()
                    await said.wait()
                raise
            await asyncio.sleep(10)

    async def close(self):
        if self.guard:
            self.guard.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.guard
            self.guard = None
        if self.names:
            self.names.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.names
        if self.open:
            self.door.should_exit = True
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(self.task, 5)
        self.names = self.task = self.door = None

    async def switch(self, on):
        with self.lock:
            self.kept["on"] = bool(on)
            self._save()
        if on:
            await self.start()
        else:
            self.code = None
            await self.close()

    # ---- the devices

    def view(self):
        return {"on": self.kept["on"], "open": self.open, "error": self.error, "name": NAME, "nice": NICE, "address": self.address,
                "devices": [{k: d.get(k) for k in ("id", "name", "added", "used")} for d in self.kept["devices"]]}

    def new_code(self):
        """Six digits to type, and a longer one for the picture to scan. Both let one device in."""
        if not self.open:
            raise NotAllowed("Switch it on first")
        self.code = {"typed": f"{secrets.randbelow(10**6):06d}", "scanned": secrets.token_urlsafe(12), "until": time.time() + CODE_LASTS, "wrong": 0}
        link = f"http://{NAME}/#join={self.code['scanned']}"
        return {"code": self.code["typed"], "link": link, "until": self.code["until"], "dots": ["".join("1" if x else "0" for x in row) for row in qr.matrix(link)]}

    def join(self, code, name):
        """The key for a device that knows the code."""
        now = time.time()
        with self.lock:
            self.tries[:] = [t for t in self.tries if now - t < 60]
            if len(self.tries) >= 10:
                raise NotAllowed("Too many attempts. Try again in a minute")
            code, want = "".join(code.split()), self.code
            right = bool(want and now < want["until"] and any(hmac.compare_digest(code.encode(), want[k].encode()) for k in ("typed", "scanned")))
            if not right:
                self.tries.append(now)
                if want:
                    want["wrong"] += 1
                    if want["wrong"] >= WRONG_CODES or now >= want["until"]:
                        self.code = None
                raise NotAllowed("That code is not right, or no longer valid. PineNote on your computer shows a new one")
            self.code = None
            device = {"id": secrets.token_hex(6), "name": " ".join(name.split())[:60] or "A device", "added": now, "used": now}
            key = secrets.token_urlsafe(32)
            self.kept["devices"].append(device | {"mark": _mark(key)})
            self._save()
        return device, f"{device['id']}.{key}"

    def known(self, cookie):
        """Who this key belongs to, or None. Nobody gets in while it is switched off."""
        if not self.kept["on"] or "." not in (cookie or ""):
            return None
        did, key = cookie.split(".", 1)
        device = next((d for d in self.kept["devices"] if d["id"] == did), None)
        if not device or not hmac.compare_digest(_mark(key), device["mark"]):
            return None
        if time.time() - device["used"] > 300:
            with self.lock:
                device["used"] = time.time()
                self._save()
        return {"name": "device-" + did, "scopes": list(SCOPES), "device": did}

    def remove(self, did):
        with self.lock:
            left = [d for d in self.kept["devices"] if d["id"] != did]
            if len(left) == len(self.kept["devices"]):
                return False
            self.kept["devices"] = left
            self._save()
        return True


def address_of(url):
    return urlsplit(url).hostname
