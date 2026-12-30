"""The rolling clipboard: what was copied in the Notebook on any computer, and the texts kept as macros."""
import re
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS clips (
 id TEXT PRIMARY KEY, name TEXT, text TEXT NOT NULL, html TEXT, kept INTEGER NOT NULL DEFAULT 0,
 created_at REAL NOT NULL, used_at REAL NOT NULL);
"""
ROLLING = 200
MAX_HTML = 1_000_000


def _view(row):
    return {**dict(row), "kept": bool(row["kept"])}


def listing(db):
    return [_view(r) for r in db.execute("SELECT * FROM clips ORDER BY kept DESC,CASE kept WHEN 1 THEN lower(coalesce(name,text)) END,used_at DESC,rowid DESC")]


def add(db, text, html=None, name=None, kept=False):
    """Copying the same words again moves them to the top. The oldest go, except macros."""
    from .archive import clean
    text, now = text.strip(), time.time()
    if not text:
        raise ValueError("There is nothing to keep")
    html = clean(html) if html and len(html) <= MAX_HTML else None
    name = re.sub(r"\s+", " ", name or "").strip()[:120] or None
    old = db.execute("SELECT id FROM clips WHERE text=?", (text,)).fetchone()
    cid = old["id"] if old else uuid.uuid4().hex
    if old:
        db.execute("UPDATE clips SET used_at=?,html=coalesce(?,html),name=coalesce(?,name),kept=max(kept,?) WHERE id=?", (now, html, name, int(kept), cid))
    else:
        db.execute("INSERT INTO clips VALUES(?,?,?,?,?,?,?)", (cid, name, text, html, int(kept), now, now))
        db.execute("DELETE FROM clips WHERE kept=0 AND id NOT IN (SELECT id FROM clips WHERE kept=0 ORDER BY used_at DESC,rowid DESC LIMIT ?)", (ROLLING,))
    return _view(db.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone())


def change(db, cid, name=None, kept=None, removed=False):
    if removed:
        done = db.execute("DELETE FROM clips WHERE id=?", (cid,)).rowcount
    else:
        done = db.execute("UPDATE clips SET name=coalesce(?,name),kept=coalesce(?,kept),used_at=? WHERE id=?",
                          (None if name is None else re.sub(r"\s+", " ", name).strip()[:120], None if kept is None else int(kept), time.time(), cid)).rowcount
    if not done:
        raise KeyError(cid)
