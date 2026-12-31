"""What was said in StageFright's recordings, sent by the computer VidBox runs on.

Every recording is an entry of its own list. It stays when the video or its Markdown file is deleted.
"""
import hashlib
import json
import time
import uuid

from . import archive

SOURCE = "stagefright"
_HOME = uuid.UUID("5b0f6d53-9f0e-4c39-9d0c-6d0f7a9a31c4")


def setup(db):
    db.execute("CREATE TABLE IF NOT EXISTS stagefright(key TEXT PRIMARY KEY,prompt TEXT NOT NULL UNIQUE,pc TEXT NOT NULL,video TEXT NOT NULL,seconds REAL,digest TEXT NOT NULL,at REAL NOT NULL)")


def mend(store):
    """Write the products' names right in what was kept before they were known. What was edited by hand stays."""
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rules = store._read_vocab(db)
        for r in db.execute("SELECT id,text,auto_title FROM prompts WHERE source=? AND page IS NULL", (SOURCE,)).fetchall():
            text, title = archive.begin(store.spell(r["text"], rules)), store.spell(r["auto_title"], rules)
            if (text, title) != (r["text"], r["auto_title"]):
                db.execute("UPDATE prompts SET text=?,original=?,auto_title=?,titled_for=CASE WHEN titled_for IS NULL THEN NULL ELSE ? END,projects=CASE WHEN projects_set THEN projects ELSE ? END,updated_at=? WHERE id=?",
                           (text, text, title, text, json.dumps(archive.projects_in(text, [])), time.time(), r["id"]))


def take(db, key, text, *, spell=lambda text: text, video="", pc="", recorded=None, seconds=None):
    """Keep one transcript. Sent again it changes nothing; written anew it changes the words, unless they were edited here."""
    text, now = text.replace("\r\n", "\n").strip(), time.time()
    if not text:
        raise ValueError("Nothing was said in it")
    digest = hashlib.sha256(text.encode()).hexdigest()
    old = db.execute("SELECT prompt,digest FROM stagefright WHERE key=?", (key,)).fetchone()
    pid = old["prompt"] if old else "note:" + uuid.uuid5(_HOME, key).hex
    if old and old["digest"] == digest:
        return archive.get(db, pid)
    text = archive.begin(spell(text))
    found = json.dumps(archive.projects_in(text, []))
    if old:
        db.execute("UPDATE prompts SET original=?,text=CASE WHEN page IS NULL THEN ? ELSE text END,projects=CASE WHEN projects_set THEN projects ELSE ? END,updated_at=? WHERE id=?",
                   (text, text, found, now, pid))
    else:
        at = recorded if recorded and 0 < recorded <= now + 86400 else now
        # Short, but meant: a few words said on camera are no failed capture.
        db.execute("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at,tags,projects,whole) VALUES(?,?,?,?,?,?,?,'[]',?,1)", (pid, SOURCE, text, text, at, now, now, found))
    db.execute("INSERT INTO stagefright VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET pc=excluded.pc,video=excluded.video,seconds=excluded.seconds,digest=excluded.digest,at=excluded.at",
               (key, pid, pc, video, seconds, digest, now))
    return archive.get(db, pid)
