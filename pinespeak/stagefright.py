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
    if "joined" not in {r["name"] for r in db.execute("PRAGMA table_info(stagefright)")}:
        db.execute("ALTER TABLE stagefright ADD COLUMN joined TEXT")  # the entry that says all of it, and more
    db.execute("CREATE INDEX IF NOT EXISTS stagefright_joined ON stagefright(joined) WHERE joined IS NOT NULL")


# A part of a longer moment is kept, but listed nowhere: its words are in the moment's entry.
WHOLE = "NOT EXISTS(SELECT 1 FROM stagefright part WHERE part.prompt=prompts.id AND part.joined IS NOT NULL)"
# Nobody has done anything with it.
_UNTOUCHED = ("page IS NULL AND title IS NULL AND tags='[]' AND projects_set=0 AND idea_set=0 AND reminder_set=0 AND parent IS NULL AND filed_day IS NULL AND inline_in IS NULL"
              " AND NOT EXISTS(SELECT 1 FROM prompts c WHERE c.parent=prompts.id OR c.inline_in=prompts.id) AND NOT EXISTS(SELECT 1 FROM prompt_files f WHERE f.page=prompts.id)"
              " AND NOT EXISTS(SELECT 1 FROM prompt_book_pages b WHERE b.prompt_id=prompts.id)")


def _join(db, key, pid, takes):
    """The recordings `takes` of the same session are now part of this entry. What was edited, filed or given a file stays an entry of its own."""
    session = key.rpartition("-")[0]
    db.execute("UPDATE stagefright SET joined=NULL WHERE prompt=?", (pid,))
    if not session or db.execute("SELECT 1 FROM prompts WHERE id=? AND (page IS NOT NULL OR removed_at IS NOT NULL)", (pid,)).fetchone():
        return  # its words were changed here, or it was thrown away: then the parts say what it does not
    for take in takes:
        db.execute("UPDATE stagefright SET joined=? WHERE key=? AND prompt!=? AND prompt IN (SELECT id FROM prompts WHERE " + _UNTOUCHED + ")", (pid, f"{session}-{take:04d}", pid))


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


def join_earlier(store, keep=False, gap=60.0, rest=600.0):
    """Make one entry of the recordings that belong to one moment, by VidBox's rule: the same session, at most `gap` seconds apart.

    The first one gets all the words; the others are kept, but no longer listed. What somebody edited, filed, gave a file or
    removed is left as it is. A moment that ended less than `rest` seconds ago waits. Without `keep` it only counts."""
    out = {"before": 0, "moments": 0, "joined": 0, "left": 0}
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        free = {r["id"] for r in db.execute("SELECT id FROM prompts WHERE source=? AND removed_at IS NULL AND " + _UNTOUCHED, (SOURCE,))}
        sessions = {}
        for r in db.execute("SELECT s.key,s.seconds,p.id,p.text,p.spoken_at FROM stagefright s JOIN prompts p ON p.id=s.prompt WHERE s.joined IS NULL AND p.removed_at IS NULL ORDER BY p.spoken_at,s.key"):
            sessions.setdefault(r["key"].rpartition("-")[0] or r["key"], []).append(r)
        now = time.time()
        for rows in sessions.values():
            moments, end = [], None
            for r in rows:
                if end is None or r["spoken_at"] - end > gap:
                    moments.append([[], 0.0])
                    end = r["spoken_at"]
                end = max(end, r["spoken_at"] + (r["seconds"] or 0))
                moments[-1][0].append(r)
                moments[-1][1] = end
            for found, end in moments:
                out["before"] += len(found)
                mine = [r for r in found if r["id"] in free]
                out["left"] += len(found) - len(mine)
                out["moments"] += 1
                if len(mine) < 2 or now - end < rest:
                    continue
                out["joined"] += len(mine) - 1
                if not keep:
                    continue
                first, text = mine[0], " ".join(r["text"].strip() for r in mine)
                last = max(r["spoken_at"] + (r["seconds"] or 0) for r in mine)
                db.execute("UPDATE prompts SET text=?,original=?,projects=?,auto_title=NULL,titled_for=NULL,updated_at=? WHERE id=?", (text, text, json.dumps(archive.projects_in(text, [])), now, first["id"]))
                db.execute("UPDATE stagefright SET seconds=? WHERE prompt=?", (last - first["spoken_at"], first["id"]))
                db.executemany("UPDATE stagefright SET joined=? WHERE prompt=?", [(first["id"], r["id"]) for r in mine[1:]])
    return out


def take(db, key, text, *, spell=lambda text: text, video="", pc="", recorded=None, seconds=None, takes=(), title=""):
    """Keep one transcript. Sent again it changes nothing; written anew it changes the words, unless they were edited here.

    It can be a whole moment of several recordings (`takes`), with a title of its own."""
    text, now = text.replace("\r\n", "\n").strip(), time.time()
    title = " ".join(title.split())[:200]
    if not text:
        raise ValueError("Nothing was said in it")
    digest = hashlib.sha256((text + (f"\0{title}\0{sorted(takes)}" if title or takes else "")).encode()).hexdigest()
    old = db.execute("SELECT prompt,digest FROM stagefright WHERE key=?", (key,)).fetchone()
    pid = old["prompt"] if old else "note:" + uuid.uuid5(_HOME, key).hex
    if old and (old["digest"] == digest or not takes and db.execute("SELECT 1 FROM stagefright WHERE joined=? OR key=? AND joined IS NOT NULL", (pid, key)).fetchone()):
        # the same again, or one recording of what is a whole moment by now
        return archive.get(db, pid)
    text = archive.begin(spell(text))
    found = json.dumps(archive.projects_in(text, []))
    if old:
        db.execute("UPDATE prompts SET original=?,text=CASE WHEN page IS NULL THEN ? ELSE text END,projects=CASE WHEN projects_set THEN projects ELSE ? END,updated_at=? WHERE id=?",
                   (text, text, found, now, pid))
        if takes and recorded and 0 < recorded <= now + 86400:
            db.execute("UPDATE prompts SET spoken_at=? WHERE id=?", (recorded, pid))  # it can have begun before the recording it is named after
    else:
        at = recorded if recorded and 0 < recorded <= now + 86400 else now
        # Short, but meant: a few words said on camera are no failed capture.
        db.execute("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at,tags,projects,whole) VALUES(?,?,?,?,?,?,?,'[]',?,1)", (pid, SOURCE, text, text, at, now, now, found))
    db.execute("INSERT INTO stagefright(key,prompt,pc,video,seconds,digest,at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET pc=excluded.pc,video=excluded.video,seconds=excluded.seconds,digest=excluded.digest,at=excluded.at",
               (key, pid, pc, video, seconds, digest, now))
    if title:
        db.execute("UPDATE prompts SET auto_title=?,titled_for=text WHERE id=?", (archive.begin(spell(title)), pid))
    if takes:
        _join(db, key, pid, takes)
    return archive.get(db, pid)
