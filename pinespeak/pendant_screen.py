"""Animations for the moments the pendant's screen shows. Made in the notebook, kept here, sent to the pendant.

A frame is one 88x48 page buffer (528 bytes), the pendant's own layout. The pendant keeps its copy,
so an animation also plays away from Spark. Whatever could not be sent waits for the pendant.
"""
import asyncio
import base64
import json
import logging
import struct
import zlib
from pathlib import Path

import httpx

log = logging.getLogger("pinespeak.devices")
FRAME, MAX_FRAMES, MAX_MS, EVERY = 528, 120, 15000, 15
SLOTS = {"idle": ("Idle", "Now and then while nothing is happening"),
         "stopped": ("Recording ended", "Right after you stop a recording"),
         "reading": ("Reading", "While Spark works out your words; repeats until done"),
         "typed": ("Typed", "When the words reached your text box"),
         "history": ("Two presses", "When Clipboard History opens"),
         "triple": ("Three presses", "When the pendant's three presses are noticed"),
         "watch": ("Watch mode", "When watch mode begins"),
         "heard": ("Heard a word", "When watch mode hears one of its words"),
         "sync": ("Syncing", "While recordings are fetched; repeats until done"),
         "synced": ("Synced", "When everything was fetched")}
_KEY = "pendant_screen"


class NotNow(Exception):
    """Why the pendant could not be reached. Safe to show."""


class PendantScreen:
    RETRY_SECONDS = 20

    def __init__(self, store, folder, clip_url):
        self.store, self.folder, self.clip_url = store, Path(folder), clip_url
        self.task, self.problem, self.lock = None, None, asyncio.Lock()

    def _state(self, change=None):
        """{"slots": {slot: {name, count, step}}, "every": minutes, "waiting": [slot or "every"]}"""
        with self.store.connection() as db:
            if change:
                db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM library_metadata WHERE key=?", (_KEY,)).fetchone()
            state = {"slots": {}, "every": EVERY, "waiting": [], **(json.loads(row["value"]) if row else {})}
            if change:
                change(state)
                db.execute("INSERT INTO library_metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_KEY, json.dumps(state)))
        return state

    def view(self):
        state = self._state()
        return {"every": state["every"], "sending": bool(state["waiting"]), "problem": self.problem if state["waiting"] else None,
                "slots": [{"id": i, "name": n, "when": w, "custom": state["slots"].get(i), "waiting": i in state["waiting"]} for i, (n, w) in SLOTS.items()]}

    def _file(self, slot):
        if slot not in SLOTS:
            raise KeyError(slot)
        return self.folder / (slot + ".anim")

    def frames(self, slot):
        try:
            return self._file(slot).read_bytes()[16:]
        except FileNotFoundError:
            raise KeyError(slot) from None

    def save(self, slot, name, step, frames):
        """step is the time of one frame in milliseconds, in tens."""
        count = len(frames) // FRAME
        if not count or len(frames) % FRAME or count > MAX_FRAMES or not 50 <= step <= 2550 or count * step > MAX_MS:
            raise ValueError("An animation can have up to 120 frames and last 15 seconds")
        path = self._file(slot)
        self.folder.mkdir(parents=True, exist_ok=True)
        fresh = path.with_suffix(".new")
        fresh.write_bytes(b"PLA1" + struct.pack("<BBH8x", step // 10, 0, count) + frames)
        fresh.replace(path)
        return self._changed(slot, lambda s: s["slots"].__setitem__(slot, {"name": name, "count": count, "step": step // 10 * 10}))

    def original(self, slot):
        self._file(slot).unlink(missing_ok=True)
        return self._changed(slot, lambda s: s["slots"].pop(slot, None))

    def set_every(self, minutes):
        return self._changed("every", lambda s: s.__setitem__("every", minutes))

    def _changed(self, what, change):
        def both(state):
            change(state)
            state["waiting"] = [w for w in state["waiting"] if w != what] + [what]
        self._state(both)
        self.kick()
        return self.view()

    # --- sending
    def kick(self):
        """Start sending what waits, unless that is already going on. Needs the service's loop."""
        if self._state()["waiting"] and (self.task is None or self.task.done()):
            self.task = asyncio.get_running_loop().create_task(self._send_all())

    async def _send_all(self):
        while waiting := self._state()["waiting"]:
            what = waiting[0]
            state = self._state()
            try:
                if what == "every":
                    sent = state["every"]
                    await self._ask({"every": sent})
                elif what in state["slots"]:
                    sent = self._file(what).read_bytes()
                    await self._ask({"slot": what, "data": base64.b64encode(sent).decode(), "crc": zlib.crc32(sent)})
                else:
                    sent = None
                    await self._ask({"slot": what, "data": None})
            except NotNow as exc:
                if self.problem != str(exc):
                    log.info("Pendant screen: waiting (%s)", exc)
                self.problem = str(exc)
                await asyncio.sleep(self.RETRY_SECONDS)
                continue
            self.problem = None

            def done(now, what=what, sent=sent):
                # Changed again while it was being sent: that newer one still has to go.
                newest = (now["every"] if what == "every" else self._file(what).read_bytes() if what in now["slots"] else None)
                if newest == sent:
                    now["waiting"] = [w for w in now["waiting"] if w != what]
            self._state(done)
            log.info("Pendant screen: %s sent", "idle interval" if what == "every" else SLOTS[what][0])

    async def _ask(self, body):
        async with self.lock:
            try:
                async with httpx.AsyncClient(base_url=self.clip_url, timeout=httpx.Timeout(180, connect=4), trust_env=False) as client:
                    answer = await client.post("/api/anim", json=body)
                if answer.status_code == 200:
                    return
                why = answer.json().get("detail")
            except (httpx.HTTPError, ValueError, AttributeError):
                why = None
            raise NotNow(why if isinstance(why, str) else "The pendant could not be reached")

    async def show(self, slot):
        """Play it on the pendant now."""
        self._file(slot)
        if self._state()["waiting"]:
            raise NotNow("The pendant does not have the newest version yet")
        await self._ask({"show": slot})

    async def tell(self, line):
        """Scroll a line of text over the pendant once."""
        await self._ask({"tell": line})

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
