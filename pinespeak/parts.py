"""One recording, several requests: a press on the pendant's button while it records ends one and begins the next.

The pendant goes on recording, so nothing said around a press is lost. Afterwards the sound is
cut where it is quietest near each press, and every part is written down as an entry of its own,
below the whole conversation. Each is sorted by its own words, like anything else that was said."""
import array
import asyncio
import logging
import sys
import time
from collections import OrderedDict

from . import failed

log = logging.getLogger("pinespeak")
RATE = 16000
_KEY = "split_on_press"
SHORTEST = 0.7  # seconds; two presses closer than this are one


def quietest(pcm, press):
    """Where to cut, in seconds. A press is told about half a second late, once no second one followed."""
    frame = RATE // 50  # 20 ms
    first, last = max(0, int((press - 1.8) * 50)), min(len(pcm) // 2 // frame, int((press + 0.4) * 50))
    if last - first < 15:
        return press
    sound = array.array("h", pcm[first * frame * 2:last * frame * 2])
    if sys.byteorder == "big":
        sound.byteswap()
    loud = [sum(v * v for v in sound[n:n + frame]) / frame for n in range(0, len(sound) - frame + 1, frame)]
    spots = [(sum(loud[n:n + 15]) / 15, n) for n in range(len(loud) - 14)]  # 0.3 s each
    calm = min(spots)[0] * 1.5 + 50
    at = lambda n: (first + n + 7.5) / 50  # noqa: E731
    return min((at(n) for level, n in spots if level <= calm), key=lambda t: abs(t - (press - 0.5)))


def cuts(pcm, presses):
    end, made = len(pcm) / 2 / RATE, [0.0]
    for press in sorted(p for p in presses if 0 < p):
        spot = quietest(pcm, min(press, end))
        if spot - made[-1] >= SHORTEST:
            made.append(spot)
    if len(made) > 1 and end - made[-1] < SHORTEST:
        made.pop()
    return made


class Parts:
    def __init__(self, store, transcribe, sound):
        self.store, self.transcribe, self.sound = store, transcribe, sound
        self.marks = OrderedDict()  # session -> when its recording began, and the presses in it
        self.done, self.tasks = OrderedDict(), set()

    @property
    def on(self):
        with self.store.connection() as db:
            row = db.execute("SELECT value FROM library_metadata WHERE key=?", (_KEY,)).fetchone()
        return bool(row and row["value"] == "1")

    def switch(self, on):
        with self.store.connection() as db:
            db.execute("INSERT OR REPLACE INTO library_metadata(key,value) VALUES(?,?)", (_KEY, "1" if on else "0"))

    def began(self, session, at):
        self.marks[session] = {"began": at, "at": []}
        while len(self.marks) > 16:
            self.marks.popitem(last=False)

    def marked(self, session, at):
        if session in self.marks and len(self.marks[session]["at"]) < 60:
            self.marks[session]["at"].append(at)

    def latest(self):
        """The presses in the newest recording, as ages, as the clocks of the computers differ."""
        if not self.marks:
            return None
        session = next(reversed(self.marks))
        return {"session": session, "ages": [round(time.time() - at, 2) for at in self.marks[session]["at"]]}

    def presses(self, row):
        """Seconds into the recording. Those made with no computer around are only known to the pendant, in whole seconds."""
        live = self.marks.get(row["session_id"])
        if live and live["at"]:
            return [at - live["began"] for at in live["at"]]
        kept = (row.get("metadata") or {}).get("bookmarks.json")
        kept = kept.get("bookmarks") if isinstance(kept, dict) else kept
        return [b["offset"] + 0.9 for b in kept if isinstance(b, dict) and isinstance(b.get("offset"), (int, float))
                and not isinstance(b["offset"], bool)] if isinstance(kept, list) else []

    @staticmethod
    def name(session, number):
        return f"{session}-part{number}"

    def page(self, db, session, mark):
        """The entry that the press with this number ended. None: not written down yet. False: the recording was not split."""
        if not self.on or not (self.marks.get(session) or {}).get("at"):
            return False
        for number in range(mark, 0, -1):  # a part without words has no entry: the one before it then
            row = db.execute("SELECT id FROM prompts WHERE id=? AND removed_at IS NULL", ("capture:" + self.name(session, number),)).fetchone()
            if row and (number == mark or session in self.done):
                return row["id"]
        return False if session in self.done else None

    def begin(self, row, command=None):
        """Called once the words of the whole recording are out, so that nobody waits for this."""
        task = asyncio.create_task(self._begin(row, command))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _begin(self, row, command):
        try:
            if not command and self.on:
                await self.split(row)
        except Exception as exc:
            log.warning("recording_not_split session=%s error=%s", row.get("session_id"), type(exc).__name__)
        finally:
            self.done[row["session_id"]] = True
            while len(self.done) > 64:
                self.done.popitem(last=False)

    def _apart(self, db, pid):
        """Words that went into a document, or were a command, stay in one piece."""
        row = db.execute("SELECT inline_in,removed_at FROM prompts WHERE id=?", (pid,)).fetchone()
        return bool(row and not row["inline_in"] and not row["removed_at"]
                    and not db.execute("SELECT 1 FROM command_runs WHERE prompt_id=?", (pid,)).fetchone())

    async def split(self, row):
        presses, session, whole = self.presses(row), row["session_id"], "recording:" + row["id"]
        if not presses:
            return []
        with self.store.connection() as db:
            if db.execute("SELECT 1 FROM capture_history WHERE id GLOB ?", (session + "-part*",)).fetchone():
                return []  # written down before
        pcm = await self.sound(row["id"])
        spots = await asyncio.to_thread(cuts, pcm, presses)
        ends, said = [*spots[1:], len(pcm) / 2 / RATE], []
        for number, (start, end) in enumerate(zip(spots, ends), 1):
            text = (await self.transcribe(pcm[int(start * RATE) * 2:int(end * RATE) * 2]))["text"].strip()
            if text and failed.kind(text) not in ("silence", "sound"):
                said.append((number, start, text))
        if len(said) < 2:
            return []
        with self.store.connection() as db:
            if not self._apart(db, whole):
                return []
            head = db.execute("SELECT spoken_at,parent,date(spoken_at,'unixepoch','localtime') AS day,filed_day FROM prompts WHERE id=?", (whole,)).fetchone()
        made = []
        for number, start, text in said:
            name = self.name(session, number)
            self.store.save_capture(name, "clip", [(name, text)], started_at=head["spoken_at"] + start)
            pid = "capture:" + name
            with self.store.connection() as db:
                # A part is about what it names. One that names nothing is about the project it was spoken into, like the whole.
                db.execute("UPDATE prompts SET parent=?,filed_day=?,projects_set=CASE WHEN projects!='[]' THEN 1 ELSE projects_set END,updated_at=? WHERE id=?",
                           (head["parent"] or whole, head["filed_day"] or head["day"], time.time(), pid))
            made.append(pid)
        log.info("recording_split session=%s parts=%s", session, len(made))
        return made
