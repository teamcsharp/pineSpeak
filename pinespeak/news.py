"""What was added to pages after they were made, and when a page was last changed by hand, so that every open window can show it at once."""
import asyncio
import re
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompt_added (file TEXT PRIMARY KEY, by TEXT NOT NULL, win TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS prompt_touched (page TEXT PRIMARY KEY, at REAL NOT NULL, by TEXT NOT NULL, win TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS prompt_touched_at ON prompt_touched(at);
"""
LATER = 120  # a file that came this many seconds after its entry was added by hand, not with the prompt
ADDED = 200


def initialize(db):
    known = db.execute("SELECT 1 FROM sqlite_master WHERE name='prompt_touched'").fetchone()
    db.executescript(SCHEMA)
    if not known:  # what was added before this was kept
        db.execute("INSERT OR IGNORE INTO prompt_added SELECT f.id,'','' FROM prompt_files f JOIN prompts p ON p.id=f.page WHERE p.board=0 AND f.saved_at>p.logged_at+?", (LATER,))
        db.execute("INSERT OR IGNORE INTO prompt_touched SELECT page,max(at),'','' FROM (SELECT prompt_id AS page,created_at AS at FROM prompt_revisions "
                   "UNION ALL SELECT f.page,f.saved_at FROM prompt_files f JOIN prompt_added a ON a.file=f.id) GROUP BY page")


def touch(db, page, by="", win="", file=None):
    """Somebody changed this page, or gave it a file."""
    if file:
        db.execute("INSERT OR REPLACE INTO prompt_added VALUES(?,?,?)", (file, by, win))
    db.execute("INSERT OR REPLACE INTO prompt_touched VALUES(?,?,?,?)", (page, time.time(), by, win))


def overlooked(db, pid, before, after, seen):
    """Pictures that another computer put on the page while this one was still typing on it: saving here must not take them away."""
    if "data-file" not in (before or ""):
        return ""
    lost = []
    for row in db.execute("SELECT f.id FROM prompt_files f JOIN prompt_added a ON a.file=f.id WHERE f.page=? AND f.saved_at>? ORDER BY f.saved_at", (pid, seen)):
        if row["id"] not in after and (img := re.search(r'<img\b[^>]*data-file="' + row["id"] + r'"[^>]*>', before)):
            lost.append("<p>" + img[0] + "</p>")
    return "".join(lost)


def latest(db):
    """Moves whenever anything a window shows has changed."""
    return db.execute("SELECT max(coalesce((SELECT max(updated_at) FROM prompts),0),coalesce((SELECT max(updated_at) FROM command_runs),0),"
                      "coalesce((SELECT max(updated_at) FROM prompt_books),0),coalesce((SELECT max(updated_at) FROM prompt_products),0),"
                      "coalesce((SELECT max(updated_at) FROM dictation_traces WHERE delivered_at IS NOT NULL),0))").fetchone()[0]


def since(db, at):
    """Which pages were changed last, and the files that were added to pages after `at`."""
    from . import archive
    touched = [dict(r) for r in db.execute("SELECT t.page AS id,t.at,t.win FROM prompt_touched t JOIN prompts p ON p.id=t.page WHERE p.removed_at IS NULL ORDER BY t.at DESC LIMIT ?", (ADDED,))]
    files, titles = [], {}
    if at is not None:
        for r in db.execute("SELECT f.id,f.page,f.name,f.kind,f.saved_at AS at,a.by,a.win FROM prompt_files f JOIN prompt_added a ON a.file=f.id "
                            "JOIN prompts p ON p.id=f.page WHERE f.saved_at>? AND p.removed_at IS NULL ORDER BY f.saved_at DESC LIMIT 20", (at,)).fetchall():
            if r["page"] not in titles:
                titles[r["page"]] = archive.get(db, r["page"])["title"]
            files.append({**dict(r), "title": titles[r["page"]]})
    return {"touched": touched, "files": files}


class News:
    """One look at the library serves every window that waits, however many there are."""
    EVERY, HOLD = 0.3, 20.0

    def __init__(self, store):
        self.store, self.lock, self.at, self.value = store, asyncio.Lock(), 0.0, None

    def _read(self):
        with self.store.connection() as db:
            return latest(db)

    async def now(self):
        async with self.lock:
            if time.monotonic() - self.at >= self.EVERY:
                self.value, self.at = await asyncio.to_thread(self._read), time.monotonic()
            return self.value

    async def wait(self, known):
        """Answers as soon as something is different from `known`, or after a while."""
        until = time.monotonic() + self.HOLD
        while (value := await self.now()) == known and time.monotonic() < until:
            await asyncio.sleep(self.EVERY)

        def read():
            with self.store.connection() as db:
                return {"changed": latest(db), **since(db, known)}
        return {"changed": value, "touched": [], "files": []} if value == known else await asyncio.to_thread(read)
