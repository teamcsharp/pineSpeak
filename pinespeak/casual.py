"""Casual speak: words go into one growing document in the background. Nothing is typed or copied on the computer.

Spark decides this, so it holds for the pendant and Nabu alike and on every computer. Each thing said is
still kept on its own and found by searching, but only the document is listed.
"""
import html
import json
import logging
import time
from datetime import datetime

from . import archive
from .adapters import format_dialogue

log = logging.getLogger("pinespeak.devices")
_KEY, KEEP = "casual_speak", 300
DEVICES = ("pendant", "nabu")
ENTRY = {"name": "Casual speak", "target": "document"}  # older clients leave words alone when they come with a command


def _read(db):
    row = db.execute("SELECT value FROM library_metadata WHERE key=?", (_KEY,)).fetchone()
    try:
        state = json.loads(row["value"]) if row else {}
    except ValueError:
        state = {}
    state = {"on": False, "page": None, "last": 0, "added": [], "show": 0, "devices": list(DEVICES), **state}
    state["devices"] = [d for d in DEVICES if d in state["devices"]] or list(DEVICES)  # which ones, whenever it is on
    return state


def _device(prompt_id):
    return "pendant" if prompt_id.startswith("recording:") else "nabu"


def _write(db, state):
    db.execute("INSERT INTO library_metadata(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (_KEY, json.dumps(state)))


def _page(db, state):
    return state["page"] and db.execute("SELECT id,page,text,title,spoken_at FROM prompts WHERE id=? AND removed_at IS NULL", (state["page"],)).fetchone()


def _paragraph(text):
    return "".join("<p>" + html.escape(part.strip(), quote=False) + "</p>" for part in text.splitlines() if part.strip())


class Casual:
    def __init__(self, store):
        self.store = store
        self._taking = []  # when the Notebook was dictating into a page: those words belong there

    def dictating(self, on):
        """The Notebook takes the pendant's words into the page it shows. It says so again every few seconds."""
        now, last = time.time(), self._taking[-1] if self._taking else None
        if last and last[1] >= now:
            last[1] = now + 15 if on else now
        elif on:
            self._taking = [*self._taking[-20:], [now - 4, now + 15]]

    def _for_a_page(self, prompt_id):
        if not self._taking or _device(prompt_id) != "pendant":
            return False
        with self.store.connection() as db:
            row = db.execute("SELECT spoken_at FROM prompts WHERE id=?", (prompt_id,)).fetchone()
        return bool(row) and any(a <= row["spoken_at"] <= b for a, b in self._taking)

    def _view(self, db, state):
        page = _page(db, state)
        return {"on": state["on"], "devices": state["devices"] if state["on"] else [], "chosen": state["devices"], "page": page["id"] if page else None, "title": page["title"] if page else None,
                "words": len((page["text"] or "").split()) if page else 0, "last": state["last"], "show": state["show"]}

    def view(self):
        with self.store.connection() as db:
            return self._view(db, _read(db))

    def _change(self, change):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            state = _read(db)
            change(db, state)
            _write(db, state)
            return self._view(db, state)

    def switch(self, on=None, devices=None):
        """Turn it on or off. Turned on again the same day, it goes on in the same document.
        With `devices` it is on for just these; the others type as usual."""
        def change(db, state):
            if devices is not None:
                state["on"] = bool(devices)
                state["devices"] = [d for d in DEVICES if d in devices] or state["devices"]
            else:
                state["on"] = (not state["on"]) if on is None else bool(on)
            page = _page(db, state)
            if state["on"] and page and datetime.fromtimestamp(max(state["last"], page["spoken_at"])).date() != datetime.now().date():
                state["page"] = None
        return self._change(change)

    def fresh(self):
        """The next words start a new document."""
        return self._change(lambda db, state: state.update(page=None, on=True))

    def show(self):
        """Ask the computers to show the desktop widget again."""
        return self._change(lambda db, state: state.update(show=time.time()))

    def take(self, prompt_id, text):
        """Add words to the document while casual speak is on. None when it is off, so they are delivered as usual."""
        try:
            if _device(prompt_id) not in self.view()["devices"] or self._for_a_page(prompt_id):
                return None
            words = format_dialogue(self.store.apply_saved_vocabulary(str(text or "").strip()))
            if not words:
                return None

            def change(db, state):
                if not state["on"] or _device(prompt_id) not in state["devices"] or any(a["id"] == prompt_id for a in state["added"]):
                    return
                part, page = _paragraph(words), _page(db, state)
                if page:
                    archive.update(db, page["id"], {"page": (page["page"] or _paragraph(page["text"])) + part}, "casual speak")
                else:
                    day = datetime.now()
                    state["page"] = archive.create(db, part, f"Casual speak, {day:%B} {day.day}")["id"]
                archive.put_inline(db, prompt_id, state["page"])
                # The page's own time, so that a window which has these words is not given them twice.
                now = db.execute("SELECT updated_at FROM prompts WHERE id=?", (state["page"],)).fetchone()[0]
                state["last"] = now
                state["added"] = [*state["added"], {"id": prompt_id, "page": state["page"], "at": now, "part": part}][-KEEP:]
            view = self._change(change)
            return {"id": view["page"], "title": view["title"], "words": view["words"]}
        except Exception:
            log.exception("casual_speak_failed")
            return None  # delivered as usual, never lost

    @staticmethod
    def missed(db, page_id, seen):
        """What was said since the window last had this page, so that saving it there does not drop those words."""
        return "".join(a["part"] for a in _read(db)["added"] if a["page"] == page_id and a["at"] > seen)
