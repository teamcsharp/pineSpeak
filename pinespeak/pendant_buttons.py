"""What one and three presses of the pendant's button do on the computer. Chosen in the notebook.

Two presses always open Clipboard History, and a recording keeps its own button controls. The
pendant reports two presses at once, so History is already open when a third press arrives.
"""
import asyncio
import json
import logging

from . import commands

log = logging.getLogger("pinespeak.devices")
CHOICES = {"notebook": "Open the Notebook", "casual": "Casual speak on or off", "watch": "Start or end watch mode", "command": "Run a voice command", "dictation": "Turn Nabu dictation on or off",
           "sync": "Fetch new recordings", "none": "Nothing on the computer"}
PRESSES = {"single": 1, "triple": 3}
_KEY = "pendant_buttons"


class PendantButtons:
    def __init__(self, store, nabu, center, gadgets, watch=None, casual=None):
        self.watch, self.casual = watch, casual
        self.store, self.nabu, self.center, self.gadgets, self.tasks = store, nabu, center, gadgets, set()

    async def doing(self):
        """What is being heard right now; replaced when there are devices to ask."""
        return {}

    def _set_up(self, db):
        row = db.execute("SELECT value FROM library_metadata WHERE key=?", (_KEY,)).fetchone()
        try:
            kept = json.loads(row["value"]) if row else {}
        except ValueError:
            kept = {}
        return {p: kept.get(p) or {"do": "watch" if p == "triple" else "notebook", "text": ""} for p in PRESSES}

    def view(self):
        with self.store.connection() as db:
            return {**self._set_up(db), "choices": [{"id": i, "name": n} for i, n in CHOICES.items()]}

    def save(self, chosen):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for press, c in chosen.items():
                c["text"] = " ".join(c["text"].split())
                if c["do"] == "command":
                    found = commands.match(commands.listing(db), c["text"])
                    if not found or found[0]["target"] == "ideas":
                        raise ValueError(f"\u201c{c['text']}\u201d does not start one of your voice commands" if not found
                                         else "The idea board needs words you say, so a button cannot fill it")
            db.execute("INSERT INTO library_metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (_KEY, json.dumps({**self._set_up(db), **chosen})))
        return self.view()

    def pressed(self, press, gesture_id):
        """Called on the service's own loop, perhaps twice for one gesture. Never raises."""
        try:
            with self.store.connection() as db:
                todo = self._set_up(db)[press]
            if todo["do"] == "notebook":
                self.nabu.request_notebook("pendant", gesture_id)
                return
            if not self.nabu.first_time(gesture_id) or todo["do"] == "none":
                return
            if press == "triple":
                self.nabu.close_history()
            task = asyncio.get_running_loop().create_task(self._do(todo, gesture_id))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        except Exception:
            log.exception("Pendant button failed")

    async def run(self, todo, key):
        """Do one of the choices, for a press or for the desktop widget."""
        if todo["do"] == "casual":
            self.casual.switch()
        elif todo["do"] == "watch":
            self.watch.toggle()
        elif todo["do"] == "dictation":
            on = self.nabu.status()["mode"] == "dictation"
            self.nabu.set_mode("assistant" if on else "dictation")
        elif todo["do"] == "sync":
            await self.gadgets.act("pendant", "sync")
        elif todo["do"] == "command":
            await self.center.order(todo["text"], key)

    async def _do(self, todo, gesture_id):
        try:
            await self.run(todo, "press:" + gesture_id)
            log.info("Pendant button: %s", CHOICES[todo["do"]] + (f" ({todo['text']})" if todo["do"] == "command" else ""))
        except Exception as exc:
            log.warning("Pendant button: %s", exc if isinstance(exc, commands.CommandError) else type(exc).__name__)
