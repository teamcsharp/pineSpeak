"""Focused notebook pages receive speech as part of their document.

Focus intervals are short leases, retained so slow transcripts use the page that
was open when recording began. Appending and hiding the source share the source
transcript's transaction; retries cannot append it twice.
"""
import html
import time

from . import archive, failed


SCHEMA = """
CREATE TABLE IF NOT EXISTS notebook_focus (
 id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, page TEXT NOT NULL,
 started_at REAL NOT NULL, until_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS notebook_focus_time ON notebook_focus(started_at,until_at);
CREATE TABLE IF NOT EXISTS notebook_dictations (
 prompt_id TEXT PRIMARY KEY, page TEXT NOT NULL, added_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notebook_focus_windows (
 owner TEXT PRIMARY KEY, sequence INTEGER NOT NULL, seen_at REAL NOT NULL);
"""
MEMBER = ("EXISTS(SELECT 1 FROM prompt_book_pages bp JOIN prompt_books b ON b.id=bp.book_id "
          "WHERE bp.prompt_id=p.id AND b.removed_at IS NULL)")


class PageDictation:
    LEASE_SECONDS = 8

    def __init__(self, store):
        self.store = store
        with store.connection() as db:
            db.executescript(SCHEMA)
            # A restart cannot establish that a window is still in the foreground.
            db.execute("UPDATE notebook_focus SET until_at=min(until_at,?)", (time.time(),))

    def focus(self, owner, page, sequence=None, claim=True):
        now = time.time()
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if sequence is not None:
                seen = db.execute("SELECT sequence FROM notebook_focus_windows WHERE owner=?", (owner,)).fetchone()
                if seen and sequence <= seen[0]:
                    return {"page": None, "expires_in": 0, "superseded": True}
                db.execute("INSERT INTO notebook_focus_windows VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET sequence=excluded.sequence,seen_at=excluded.seen_at", (owner, sequence, now))
            if page and not db.execute("SELECT 1 FROM prompts p WHERE p.id=? AND p.removed_at IS NULL AND " + MEMBER, (page,)).fetchone():
                raise KeyError(page)
            if page:
                active = db.execute("SELECT value FROM library_metadata WHERE key='notebook_focus_owner'").fetchone()
                if not claim and active and active[0] != owner:
                    return {"page": None, "expires_in": 0, "superseded": True}
                # Heartbeats from another PC cannot steal or resurrect a
                # destination. Only an explicit focus/user action can claim it.
                db.execute("INSERT INTO library_metadata VALUES('notebook_focus_owner',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (owner,))
                # Only one foreground page owns a moment of speech. In
                # particular, a reloaded window must retire its old lease.
                db.execute("UPDATE notebook_focus SET until_at=min(until_at,?) WHERE owner!=? AND until_at>?", (now, owner, now))
            current = db.execute("SELECT * FROM notebook_focus WHERE owner=? ORDER BY id DESC LIMIT 1", (owner,)).fetchone()
            if page and current and current["page"] == page and current["until_at"] > now:
                db.execute("UPDATE notebook_focus SET until_at=? WHERE id=?", (now + self.LEASE_SECONDS, current["id"]))
            else:
                db.execute("UPDATE notebook_focus SET until_at=min(until_at,?) WHERE owner=?", (now, owner))
                if page:
                    db.execute("INSERT INTO notebook_focus(owner,page,started_at,until_at) VALUES(?,?,?,?)", (owner, page, now, now + self.LEASE_SECONDS))
            # Old focus history is only needed for delayed/offline transcription.
            db.execute("DELETE FROM notebook_focus WHERE until_at<?", (now - 7 * 86400,))
            db.execute("DELETE FROM notebook_focus_windows WHERE seen_at<?", (now - 7 * 86400,))
        return {"page": page, "expires_in": self.LEASE_SECONDS if page else 0}

    def _target(self, db, at):
        row = db.execute("SELECT f.page FROM notebook_focus f JOIN prompts p ON p.id=f.page "
                         "WHERE f.started_at<=? AND f.until_at>? AND p.removed_at IS NULL AND " + MEMBER +
                         " ORDER BY f.started_at DESC,f.id DESC LIMIT 1", (at, at)).fetchone()
        return row["page"] if row else None

    def target_at(self, at):
        with self.store.connection() as db:
            return self._target(db, at or time.time())

    def recording_target(self, row):
        with self.store.connection() as db:
            return self._target(db, self._recording_at(db, row["session_id"], row["synced_at"]))

    @staticmethod
    def _recording_at(db, session_id, fallback):
        trace = db.execute("SELECT recording_started_at FROM dictation_traces WHERE session_id=?", (session_id,)).fetchone()
        return (trace[0] if trace and trace[0] else None) or archive.clip_time(session_id) or fallback

    def delivered(self, prompt_id):
        with self.store.connection() as db:
            row = db.execute("SELECT page FROM notebook_dictations WHERE prompt_id=?", (prompt_id,)).fetchone()
        return {"id": row["page"]} if row else None

    def route(self, db, prompt_id):
        if not prompt_id:
            return
        row = db.execute("SELECT * FROM prompts WHERE id=? AND source IN ('clip','nabu','live_link') AND removed_at IS NULL", (prompt_id,)).fetchone()
        if not row or row["inline_in"] or db.execute("SELECT 1 FROM notebook_dictations WHERE prompt_id=?", (prompt_id,)).fetchone():
            return
        if prompt_id.startswith("capture:"):
            capture = db.execute("SELECT completion FROM capture_history WHERE id=?", (prompt_id[8:],)).fetchone()
            if not capture or capture["completion"] != "complete":
                return
        at = row["spoken_at"]
        if prompt_id.startswith("recording:"):
            recording = db.execute("SELECT session_id FROM recordings WHERE id=?", (prompt_id[10:],)).fetchone()
            if recording:
                at = self._recording_at(db, recording[0], at)
        target = self._target(db, at)
        if not target or target == prompt_id:
            return
        host = db.execute("SELECT page,text FROM prompts WHERE id=?", (target,)).fetchone()
        paragraphs = lambda text: "".join("<p>" + html.escape(p.strip(), quote=False) + "</p>" for p in text.splitlines() if p.strip())
        words = (row["library_text"] or row["original"]).strip()
        kind = failed.kind(words)
        if not words or kind in ("silence", "sound") or len(words) > failed.LONGEST and kind == "repeat" or db.execute("SELECT 1 FROM mostly_noise WHERE id=?", (prompt_id,)).fetchone():
            return
        part = paragraphs(words)
        # Retain provenance without putting a separate entry in either browser.
        part = part.replace("<p>", '<p data-said="' + html.escape(prompt_id, quote=True) + '">', 1)
        archive.update(db, target, {"page": (host["page"] or paragraphs(host["text"])) + part}, "notebook dictation")
        archive.put_inline(db, prompt_id, target)
        db.execute("INSERT INTO notebook_dictations VALUES(?,?,?)", (prompt_id, target, time.time()))
