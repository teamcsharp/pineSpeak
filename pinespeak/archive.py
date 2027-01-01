"""Everything ever said, kept as pages: one per dictation, never dropped by a library change.

The library (recordings and capture_history) stays the place words arrive. Every write there
calls refresh(), which copies the words here. Trashing or deleting a library entry leaves its
page alone; only the notebook hides a page, and a hidden page can be restored.
"""
import base64
import html
import json
import re
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

from . import board, clips, failed, ink, models, news, references, reminders, versions
from .commands import ON_AIR, initialize as initialize_commands, filed, own_words
from .product_icons import product_id, words

SCHEMA = """
CREATE TABLE IF NOT EXISTS mostly_noise (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS prompts (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, source TEXT NOT NULL,
 original TEXT NOT NULL, library_text TEXT, text TEXT NOT NULL, page TEXT, title TEXT,
 spoken_at REAL NOT NULL, logged_at REAL NOT NULL, updated_at REAL NOT NULL,
 tags TEXT NOT NULL DEFAULT '[]', projects TEXT NOT NULL DEFAULT '[]', projects_set INTEGER NOT NULL DEFAULT 0,
 idea INTEGER NOT NULL DEFAULT 0, idea_set INTEGER NOT NULL DEFAULT 0,
 awaiting_idea INTEGER NOT NULL DEFAULT 0, removed_at REAL);
CREATE INDEX IF NOT EXISTS prompts_spoken ON prompts(spoken_at DESC,seq DESC);
CREATE TABLE IF NOT EXISTS prompt_revisions (
 id INTEGER PRIMARY KEY AUTOINCREMENT, prompt_id TEXT NOT NULL, title TEXT, page TEXT,
 text TEXT NOT NULL, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS prompt_revisions_prompt ON prompt_revisions(prompt_id,id DESC);
CREATE TABLE IF NOT EXISTS prompt_books (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL, removed_at REAL, parent TEXT);
CREATE TABLE IF NOT EXISTS prompt_products (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, icon BLOB NOT NULL, source TEXT NOT NULL, crop TEXT NOT NULL,
 updated_at REAL NOT NULL, removed_at REAL);
CREATE TABLE IF NOT EXISTS prompt_erased (
 seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, file TEXT, erased_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS prompt_book_pages (
 book_id TEXT NOT NULL, prompt_id TEXT NOT NULL, added_at REAL NOT NULL, PRIMARY KEY(book_id,prompt_id));
CREATE TABLE IF NOT EXISTS prompt_book_order (
 book_id TEXT NOT NULL, prompt_id TEXT NOT NULL, place REAL NOT NULL, PRIMARY KEY(book_id,prompt_id));
CREATE INDEX IF NOT EXISTS prompt_book_order_page ON prompt_book_order(prompt_id);
"""
ID = r"^(?:recording|capture|note):[A-Za-z0-9_-]{1,80}$"
VIEWS = ("all", "reminders", "ideas", "projects", "requests", "commands", "removed", "board", "failed", "updated", "stagefright", "short")
FOLLOW_UP_SECONDS = 300
REVISION_SECONDS = 600
# Where a page is filed: the day and time it was said, unless it was moved by hand.
DAY = "coalesce(filed_day,date(spoken_at,'unixepoch','localtime'))"
PLACE = "coalesce(place,spoken_at)"
LEVELS = 2  # subpages, and subpages of those
BOOK_LEVELS = 16  # including the root notebook
_UNSET = object()
_ADDED = {"reminder": "INTEGER NOT NULL DEFAULT 0", "reminder_set": "INTEGER NOT NULL DEFAULT 0", "due_at": "REAL", "due_set": "INTEGER NOT NULL DEFAULT 0",
          "last_edited_at": "REAL", "last_active_at": "REAL",
          "reminded_at": "REAL", "done_at": "REAL",  # see reminders.py
          "learned_for": "TEXT",  # the wording whose corrections were already learned from, see learning.py
          "ink": "TEXT",  # what is drawn on the page, see ink.py
          "filed_day": "TEXT", "place": "REAL", "parent": "TEXT", "thumbnail": "TEXT",
          "origin": "TEXT",  # the spoken entry these words were taken out of: program, computer and device are those of it
          "inline_in": "TEXT",  # the page these words were spoken into: they stand there, not in the lists
          "unread": "INTEGER NOT NULL DEFAULT 0",
          "whole": "INTEGER NOT NULL DEFAULT 0",  # short, but meant: never a failed capture
          "board": "INTEGER NOT NULL DEFAULT 0",  # put on the Quick Board
          "steps": "TEXT", "steps_for": "TEXT",  # a reminder as a to-do list, and the words it was made of
          "auto_title": "TEXT", "titled_for": "TEXT"}  # a written title, and the words it was written for
_IDEA = re.compile(r"\bideas?\b", re.I)
_NOT_IDEA = re.compile(r"\b(?:no|any|(?:have|has|had|having)n'?t an|not have an)\s+ideas?\b", re.I)


_known = []  # words people explained: {word, product, meaning, person}
_people = []  # (name, what finds it) for the words that are somebody
_own = []  # products made from tags, kept in step with prompt_products


def projects():
    """The built-in products and those made from tags. A tag's own icon replaces a built-in one of the same name."""
    own = {p["id"]: p for p in _own}
    built_in = [{**p, "icon": own[p["id"]]["icon"], "own": True} if p["id"] in own else p for p in _built_in()]
    every = built_in + [p for i, p in own.items() if i not in {b["id"] for b in built_in}]
    if not any(k["product"] for k in _known):
        return every
    out = []
    for p in every:
        more = [words(k["word"]) for k in _known if k["product"] == p["id"]]
        if more:
            pattern = "|".join([p["pattern"], *more] if p["pattern"] else more)
            p = {**p, "pattern": pattern, "match": _matcher(pattern), "taught": True}
        out.append(p)
    return out


def known_words(db):
    row = db.execute("SELECT value FROM library_metadata WHERE key='known_words'").fetchone()
    return json.loads(row["value"])["items"] if row else []


def know_word(db, word, product, meaning, now, person=None):
    """Keep what a word stands for, or forget it when neither is given, and mark every page again."""
    items = [k for k in known_words(db) if k["word"].lower() != word.lower()]
    if product or meaning or person:
        items.insert(0, {"word": word, "product": None if person else product or None, "meaning": meaning, **({"person": person} if person else {})})
    db.execute("INSERT INTO library_metadata(key,value) VALUES('known_words',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps({"at": now, "items": items[:200]}),))
    load_products(db)
    _mark_again(db, now)


def meanings(text):
    """What the words in this text mean, for the model that writes titles."""
    return [k["word"] + ": " + ("a person" + (", " if k["meaning"] else "") if k.get("person") else "") + k["meaning"]
            for k in _known if (k["meaning"] or k.get("person")) and k["word"].lower() in text.lower()]


def people_in(text):
    """The people these words name, as Discord and the others call them."""
    return list(dict.fromkeys(name for name, find in _people if find.search(text or "")))


def load_products(db):
    global _own, _known, _people
    _known = known_words(db)
    _people = [(k["person"], _matcher(words(k["word"]))) for k in _known if k.get("person")]
    _own = [{"id": r["id"], "name": r["name"], "pattern": words(r["name"]), "own": True, "source": r["source"], "crop": json.loads(r["crop"]),
             "icon": "data:image/webp;base64," + base64.b64encode(r["icon"]).decode(), "match": _matcher(words(r["name"]))}
            for r in db.execute("SELECT * FROM prompt_products WHERE removed_at IS NULL ORDER BY name COLLATE NOCASE")]


def products_changed(db):
    taught = db.execute("SELECT value FROM library_metadata WHERE key='known_words'").fetchone()
    return max(db.execute("SELECT coalesce(max(updated_at),0) FROM prompt_products").fetchone()[0], json.loads(taught["value"])["at"] if taught else 0)


def save_product(db, name, icon, source, crop):
    """Give a tag its icon, and mark everything already said about it."""
    pid = product_id(name)
    if not pid:
        raise ValueError("Type the tag's name first")
    now = time.time()
    db.execute("INSERT INTO prompt_products(id,name,icon,source,crop,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
               "name=excluded.name,icon=excluded.icon,source=excluded.source,crop=excluded.crop,updated_at=excluded.updated_at,removed_at=NULL",
               (pid, name, icon, source, json.dumps(crop), now))
    load_products(db)
    _mark_again(db, now)
    return pid


def remove_product(db, pid):
    now = time.time()
    if not db.execute("UPDATE prompt_products SET removed_at=?,updated_at=? WHERE id=? AND removed_at IS NULL", (now, now, pid)).rowcount:
        raise KeyError(pid)
    load_products(db)
    _mark_again(db, now)


def _mark_again(db, now):
    known = {p["id"] for p in projects()}
    for row in db.execute("SELECT id,text,tags,projects,projects_set FROM prompts").fetchall():
        old = json.loads(row["projects"])
        new = [p for p in old if p in known] if row["projects_set"] else projects_in(row["text"], json.loads(row["tags"]))
        if new != old:
            db.execute("UPDATE prompts SET projects=?,updated_at=? WHERE id=?", (json.dumps(new), now, row["id"]))


def _matcher(pattern):
    return pattern and re.compile(r"(?<![^\W_])(?:" + pattern + r")(?![^\W_])", re.I)


@lru_cache(maxsize=1)
def _built_in():
    items = json.loads((Path(__file__).parent / "static/projects.json").read_text(encoding="utf-8"))
    for item in items:
        item["match"] = _matcher(item["pattern"])
    return items


def projects_in(text, tags=()):
    text = "\n".join([str(text or ""), *tags])
    plain = {product_id(tag) for tag in tags}
    return [p["id"] for p in projects() if p["id"] in plain or (p["match"] and p["match"].search(text))]


def says_idea(text, tags=()):
    return any(t.lower() in ("idea", "ideas") for t in tags) or bool(_IDEA.search(_NOT_IDEA.sub(" ", str(text or ""))))


def clip_time(session_id):
    """Start of a Clip recording from its ID (UTC), or None when the Clip's clock was not set."""
    try:
        stamp = datetime.strptime(str(session_id), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        return stamp.timestamp() if len(str(session_id)) == 14 and stamp.year >= 2000 else None
    except ValueError:
        return None


def initialize(db, history_query):
    db.executescript(SCHEMA + board.SCHEMA + models.SCHEMA + references.SCHEMA)
    from . import rewrite
    db.executescript(rewrite.SCHEMA)
    from . import ownwords
    db.executescript(ownwords.SCHEMA)
    have = {r["name"] for r in db.execute("PRAGMA table_info(prompts)")}
    for name, kind in _ADDED.items():
        if name not in have:
            db.execute(f"ALTER TABLE prompts ADD COLUMN {name} {kind}")
    if "parent" not in {r["name"] for r in db.execute("PRAGMA table_info(prompt_books)")}:
        db.execute("ALTER TABLE prompt_books ADD COLUMN parent TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS prompt_books_parent ON prompt_books(parent)")
    if "inline_in" not in have:  # casual speak used to keep them as subpages
        row = db.execute("SELECT value FROM library_metadata WHERE key='casual_speak'").fetchone()
        for a in json.loads(row["value"]).get("added", []) if row else []:
            db.execute("UPDATE prompts SET inline_in=parent,parent=NULL WHERE id=? AND parent=?", (a["id"], a["page"]))
    db.execute("CREATE INDEX IF NOT EXISTS prompts_parent ON prompts(parent) WHERE parent IS NOT NULL")
    news.initialize(db)
    from . import stagefright
    stagefright.setup(db)
    db.executescript(versions.SCHEMA)
    if "last_edited_at" not in have:
        db.execute("UPDATE prompts SET last_edited_at=coalesce((SELECT max(at) FROM page_versions v WHERE v.prompt_id=prompts.id AND v.main=1),updated_at)")
    # Content dates are independent of filing, tags, sync and explicitly reported viewing activity.
    # Triggers also cover content written by the capture pipeline, rather than only editor saves.
    db.executescript("""
        CREATE TRIGGER IF NOT EXISTS prompt_content_created AFTER INSERT ON prompts
        WHEN NEW.last_edited_at IS NULL BEGIN
          UPDATE prompts SET last_edited_at=NEW.updated_at WHERE id=NEW.id;
        END;
        CREATE TRIGGER IF NOT EXISTS prompt_content_edited AFTER UPDATE OF page,text,title ON prompts
        WHEN OLD.page IS NOT NEW.page OR OLD.text IS NOT NEW.text OR OLD.title IS NOT NEW.title BEGIN
          UPDATE prompts SET last_edited_at=NEW.updated_at WHERE id=NEW.id;
        END;
    """)
    db.executescript(clips.SCHEMA)
    db.execute("CREATE INDEX IF NOT EXISTS prompts_due ON prompts(due_at) WHERE reminder=1 AND done_at IS NULL")
    initialize_commands(db)
    load_products(db)
    # A product that is new here, or known by other words, marks what was already said.
    known = json.dumps([[p["id"], p["pattern"]] for p in _built_in()])
    kept = db.execute("SELECT value FROM library_metadata WHERE key='built_in_products'").fetchone()
    if not kept or kept["value"] != known:
        db.execute("INSERT OR REPLACE INTO library_metadata(key,value) VALUES('built_in_products',?)", (known,))
        _mark_again(db, time.time())
    refresh(db, history_query)


def refresh(db, history_query, history_id=None):
    """Copy new or changed library words here. A page edited in the notebook keeps its own words."""
    where, args = (" WHERE id=?", (history_id,)) if history_id else ("", ())
    rows = db.execute("WITH history AS (" + history_query + ") SELECT id,source,text,tags,saved_at,started_at,session_id "
                      "FROM history" + where + " ORDER BY saved_at", args).fetchall()
    known = {r["id"]: r for r in db.execute("SELECT id,library_text,tags,page,projects_set,idea_set,awaiting_idea,idea FROM prompts" + where, args)}
    now = time.time()
    for row in rows:
        said = (row["text"] or "").strip()
        if not said:
            continue
        old = known.get(row["id"])
        tags = json.loads(row["tags"] or "[]")
        if old and old["library_text"] == said and json.loads(old["tags"]) == tags:
            continue
        lead = filed(db, said)  # None, or what followed "add to idea board" or "remind me"
        text = own_words(db, said)
        awaiting = 0 if not lead or lead[1] else 1 + (lead[0] == "reminders")
        idea = not awaiting and (lead is not None and lead[0] == "ideas" or says_idea(text, tags))
        remind = not awaiting and lead is not None and lead[0] == "reminders"
        found = json.dumps(projects_in(text, tags))
        if old is None:
            spoken = row["started_at"] or clip_time(row["session_id"]) or row["saved_at"]
            after = None if awaiting else follows(db, spoken)
            idea, remind = idea or after == "ideas", remind or after == "reminders"
            db.execute("INSERT INTO prompts(id,source,original,library_text,text,spoken_at,logged_at,updated_at,tags,projects,idea,awaiting_idea,reminder,due_at)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (row["id"], row["source"], said, said, text, spoken, now, now,
                                                            json.dumps(tags), found, int(idea), awaiting, int(remind), reminders.when(said, spoken) if remind else None))
            if awaiting:  # recordings made away from home can arrive in any order
                late = db.execute("SELECT id,text,spoken_at FROM prompts WHERE spoken_at>? AND spoken_at<=? ORDER BY spoken_at LIMIT 1",
                                  (spoken, spoken + FOLLOW_UP_SECONDS)).fetchone()
                if late and awaiting == 1:
                    db.execute("UPDATE prompts SET idea=1 WHERE id=? AND awaiting_idea=0 AND idea_set=0", (late["id"],))
                elif late:
                    db.execute("UPDATE prompts SET reminder=1,due_at=CASE WHEN due_set THEN due_at ELSE ? END WHERE id=? AND awaiting_idea=0 AND reminder_set=0",
                               (reminders.when(late["text"], late["spoken_at"]), late["id"]))
            continue
        same = old["library_text"] == said
        if remind and not same:
            at = db.execute("SELECT spoken_at FROM prompts WHERE id=?", (row["id"],)).fetchone()[0]
            db.execute("UPDATE prompts SET reminder=CASE WHEN reminder_set THEN reminder ELSE 1 END,due_at=CASE WHEN due_set THEN due_at ELSE ? END WHERE id=? AND page IS NULL",
                       (reminders.when(said, at), row["id"]))
        db.execute("UPDATE prompts SET library_text=?,text=CASE WHEN page IS NULL THEN ? ELSE text END,tags=?,"
                   "projects=CASE WHEN projects_set THEN projects ELSE ? END,idea=CASE WHEN idea_set THEN idea ELSE ? END,"
                   "awaiting_idea=?,updated_at=? WHERE id=?",
                   (said, text, json.dumps(tags), found, int(idea or (same and old["idea"])), awaiting, now, row["id"]))


def follows(db, spoken_at):
    """"ideas" or "reminders" when the thing said just before this was only "add to idea board" or "reminder"."""
    row = db.execute("SELECT awaiting_idea FROM prompts WHERE spoken_at<? AND spoken_at>=? AND source!='stagefright' ORDER BY spoken_at DESC,seq DESC LIMIT 1",
                     (spoken_at, spoken_at - FOLLOW_UP_SECONDS)).fetchone()
    return {1: "ideas", 2: "reminders"}.get(row["awaiting_idea"]) if row else None


# Part of a search: program:"Visual Studio Code" project:"vidBox" tab:"main.py" pc:"DESK". A quote inside has a \\ before it.
_WENT = re.compile(r'(?<!\S)(program|project|tab|pc|person):"((?:[^"\\]|\\.)*)"', re.I)


# When and into what it was said: device:"Pendant" date:"Wednesday" date:"2026-12" time:"2026-12-30 15" time:"last 12 hours"
_WHEN = re.compile(r'(?<!\S)(device|date|time):"([^"\\]*)"', re.I)
_EDITED = re.compile(r'(?<!\S)(edited|active):(?:"([^"\\]*)"|([^\s"]+))', re.I)
_HEARD = {"pendant": ("clip", "watch"), "watch mode": ("watch",), "nabu": ("nabu",), "live link": ("live_link",), "quick clipboard": ("quick_clipboard",),
          "pinevoice": ("pinevoice",), "pine box": ("pinebox",)}
_WEEK = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


def _when(part, said):
    """(clause, arguments) for one of these; something it does not know finds nothing."""
    said = " ".join(said.casefold().split())
    if part == "device" and said in _HEARD:
        return "prompts.source IN (" + ",".join("?" * len(_HEARD[said])) + ")", list(_HEARD[said])
    if part == "date" and said in _WEEK:
        return f"CAST(strftime('%w',{DAY}) AS INTEGER)=?", [_WEEK.index(said)]
    if part == "date" and re.fullmatch(r"\d{4}(-\d\d){0,2}", said):
        return f"substr({DAY},1,?)=?", [len(said), said]
    if part == "time" and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d", said):
        return f"{DAY}||strftime(' %H',spoken_at,'unixepoch','localtime')=?", [said]
    if part == "time" and (hours := re.fullmatch(r"last (\d{1,4}) hours?", said)):
        return "spoken_at>=?", [time.time() - int(hours[1]) * 3600]
    return "0", []


def _edit_when(part, value):
    """Date prefixes and relative windows for document edits or explicit foreground activity."""
    column = "prompts.last_edited_at" if part == "edited" else "prompts.last_active_at"
    value = " ".join(value.casefold().split())
    if re.fullmatch(r"\d{4}(-\d\d){0,2}", value):
        return f"substr(date({column},'unixepoch','localtime'),1,?)=?", [len(value), value]
    if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d", value):
        return f"strftime('%Y-%m-%d %H',{column},'unixepoch','localtime')=?", [value]
    if hours := re.fullmatch(r"last (\d{1,4}) (hours?|days?)", value):
        seconds = int(hours[1]) * (86400 if hours[2].startswith("day") else 3600)
        return f"{column}>=?", [time.time() - seconds]
    return "0", []


def _went(part, app, pc, source, logged_at, board, delivered, video=None):
    if part in ("project", "product") and not app:
        return None
    item = {"app": app, "pc": pc, "source": source, "logged_at": logged_at, "board": board, "delivered": delivered, "video": video}
    if part == "pc":
        return (pc or "").rsplit("@", 1)[-1].strip().casefold() or None
    went = where(item) or {}
    if part == "product":
        return json.dumps(spoken_for(went))
    if part == "program":
        return (went.get("app") or app_name(app) or "").casefold() or None
    return (went.get(part) or "").casefold() or None


def spoken_for(went):
    """The products whose project the words were spoken into, as words typed into a project are about it."""
    if not went or not went.get("project"):
        return []
    here = product_id(went["project"])
    named = [p["id"] for p in projects() if here == p["id"] or here in map(product_id, p.get("folders", ()))]
    return named or projects_in(re.sub(r"[_.-]+", " ", went["project"]))


def _ready(db):
    failed.use(db)
    db.create_function("went", 8, _went)
    db.create_function("names_person", 2, lambda text, name: any(p.casefold() == name for p in people_in(text)))


AWAY = "*away"  # in place of a product: what the pendant heard while no computer took it
# The same for everything else entries are tagged with: *program:Discord, *project:vidBox, *pc:DESK, *source:clip,watch
_TAGGED = re.compile(r"\*(program|project|pc|source|person):(.+)", re.S)


def _where(view="all", q="", project=None, day=None, book=None, failures=False, inline=False, parts=False, workspace=None):
    went = lambda part: f"went('{part}',{_APP},{_PC},prompts.source,prompts.logged_at,prompts.board,{_HOW},(SELECT video FROM stagefright s WHERE s.prompt=prompts.id))"
    whole, q = q, _EDITED.sub(" ", _WHEN.sub(" ", q))  # dates/devices are filters; remaining words are a search
    in_project = f"(projects!='[]' OR {went('project')} IS NOT NULL)"
    clauses, args = ["removed_at IS NOT NULL" if view == "removed" else "removed_at IS NULL"], []
    clauses += {"ideas": ["idea=1"], "reminders": ["reminder=1"], "projects": [in_project], "commands": ["run.id IS NOT NULL"],
                "requests": ["idea=0", "reminder=0", "NOT " + in_project, "run.id IS NULL", "board=0"], "board": ["board=1"], "updated": ["prompts.id IN (SELECT page FROM prompt_touched)"], "failed": failed.WHERE, "stagefright": ["prompts.source='stagefright'"], "short": ["prompts.source='stagefright'", failed.SHORT]}.get(view, [])
    if workspace:
        member = ("EXISTS(SELECT 1 FROM prompt_book_pages bp JOIN prompt_books b ON b.id=bp.book_id "
                  "WHERE bp.prompt_id=prompts.id AND b.removed_at IS NULL)")
        clauses.append(member if workspace == "notebooks" else "NOT " + member)
        if not inline:
            clauses.append("NOT EXISTS(SELECT 1 FROM prompts host WHERE host.id=prompts.inline_in AND host.removed_at IS NULL)")
        if workspace == "notebooks" and view == "ideas":
            clauses.remove("idea=1")
            clauses.append("(idea=1 OR EXISTS(SELECT 1 FROM prompts child WHERE child.inline_in=prompts.id AND child.idea=1 AND child.removed_at IS NULL))")
    if view != "removed" and not parts:
        from .stagefright import WHOLE
        clauses.append(WHOLE)
    # A few words said on camera are nothing to read later: they are listed behind the dot only.
    if view in ("stagefright", "updated") and not q.strip() and not book:
        clauses.append("NOT (prompts.source='stagefright' AND " + failed.SHORT + ")")
    # What was said on camera is no request: it has its own list. A search finds it as well.
    if not failures and not q.strip() and not book and view not in ("stagefright", "short", "removed", "updated"):
        clauses.append("prompts.source!='stagefright'")
    # Clear noises have a list of their own. Searching still finds them everywhere.
    if not failures and not q.strip() and view not in ("failed", "removed", "board", "updated", "stagefright", "short"):
        clauses.append("NOT (" + " AND ".join(["(failed_sure(text) OR " + failed.NOISE + ")", *failed.WHERE]) + ")")
    # Words spoken into a page are part of it. Should the page go, they are listed again.
    if not failures and not inline and not q.strip() and not book and view in ("all", "requests", "projects"):
        clauses.append("NOT EXISTS(SELECT 1 FROM prompts host WHERE host.id=prompts.inline_in AND host.removed_at IS NULL)")
    # What was sent to the radio station is no prompt: it has its place under Commands.
    if not failures and not q.strip() and not book and view in ("all", "projects"):
        clauses.append("(run.id IS NULL OR run.state='late' OR run.target NOT IN (" + ",".join(f"'{t}'" for t in ON_AIR) + "))")
    for m in _WHEN.finditer(whole):
        clause, more = _when(m[1].lower(), m[2])
        clauses.append(clause)
        args += more
    for m in _EDITED.finditer(whole):
        clause, more = _edit_when(m[1].lower(), m[2] if m[2] is not None else m[3])
        clauses.append(clause)
        args += more
    for m in _WENT.finditer(q):
        part, name = m[1].lower(), re.sub(r"\\(.)", r"\1", m[2]).strip()
        clause = went(part) + "=?"
        args.append(name.casefold())
        if part == "person":  # said to them, or about them
            clause = "(" + clause + " OR names_person(text,?))"
            args.append(name.casefold())
        if part == "project":  # and what was said about it elsewhere
            for pid in [p["id"] for p in projects() if name and p["id"] == product_id(name)]:
                clause = ("(" + clause + " OR EXISTS(SELECT 1 FROM json_each(prompts.projects) WHERE value=?) OR (projects_set=0 AND "
                          f"EXISTS(SELECT 1 FROM json_each(coalesce({went('product')},'[]')) WHERE value=?)))")
                args += [pid, pid]
        clauses.append(clause)
    for word in _WENT.sub(" ", q).split():
        term = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
        clauses.append("(text LIKE ? ESCAPE '\\' OR coalesce(title,auto_title) LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' OR original LIKE ? ESCAPE '\\')")
        args += [term] * 4
    if project == AWAY:
        clauses.append(went("program") + "='on the go'")
    elif tagged := _TAGGED.fullmatch(project or ""):
        part, name = tagged[1], tagged[2].strip()
        if part == "source":
            names = name.split(",")
            clauses.append("prompts.source IN (" + ",".join("?" * len(names)) + ")")
            args += names
        else:
            clauses.append(f"({went(part)}=? OR names_person(text,?))" if part == "person" else went(part) + "=?")
            args += [name.casefold()] * (1 + (part == "person"))
    elif project:
        clauses.append("(EXISTS(SELECT 1 FROM json_each(prompts.projects) WHERE value=?) OR (projects_set=0 AND "
                       f"EXISTS(SELECT 1 FROM json_each(coalesce({went('product')},'[]')) WHERE value=?)))")
        args += [project, project]
    if book:
        clauses.append("prompts.id IN (SELECT prompt_id FROM prompt_book_pages WHERE book_id=?)")
        args.append(book)
    if day:
        clauses.append(DAY + "=?")
        args.append(day)
    return " FROM prompts LEFT JOIN command_runs run ON run.prompt_id=prompts.id WHERE " + " AND ".join(clauses), args


# What the delivery of an entry was recorded under.
_SPOKEN = "coalesce(prompts.origin,prompts.id)"
_SESSION = ("CASE WHEN prompts.source='note' THEN NULL WHEN @ LIKE 'recording:%' THEN (SELECT session_id FROM recordings WHERE id=substr(@,11)) "
            "WHEN @ GLOB 'capture:??????????????-part*' THEN substr(@,9,14) ELSE substr(@,9) END").replace("@", _SPOKEN)
_TRACE = "(SELECT t.@ FROM dictation_traces t WHERE t.session_id=" + _SESSION + ")"
_PC, _APP, _HOW = (_TRACE.replace("@", name) for name in ("client_name", "target_app", "delivery_mode"))
_PC = "coalesce((SELECT pc FROM stagefright s WHERE s.prompt=prompts.id)," + _PC + ")"
_COLUMNS = ("SELECT prompts.*,coalesce((SELECT json_group_array(bp.book_id) FROM prompt_book_pages bp JOIN prompt_books b ON b.id=bp.book_id WHERE bp.prompt_id=prompts.id AND b.removed_at IS NULL),'[]') AS notebooks," + DAY + " AS day," + PLACE + " AS sort_place,"
            "(SELECT json_group_array(json_object('id',id,'name',name,'kind',kind,'size',size,'count',n,'look',(SELECT chosen_at FROM file_looks l WHERE l.file=id))) FROM (SELECT min(id) AS id,CASE top WHEN '' THEN name ELSE top END AS name,"
            "CASE top WHEN '' THEN kind ELSE 'Folders' END AS kind,sum(size) AS size,count(*) AS n,top='' AS loose "
            "FROM prompt_files f WHERE f.page=prompts.id GROUP BY top,CASE top WHEN '' THEN id END ORDER BY loose,2 COLLATE NOCASE)) AS files,"
            "(SELECT json_group_array(json_object('id',id,'name',name,'kind',kind,'size',size,'at',saved_at,'by',by,'look',(SELECT chosen_at FROM file_looks l WHERE l.file=id))) FROM (SELECT f.*,a.by FROM prompt_files f JOIN prompt_added a ON a.file=f.id "
            "WHERE f.page=prompts.id AND prompts.board=0 ORDER BY f.saved_at DESC LIMIT 100)) AS added,"
            "(SELECT video FROM stagefright s WHERE s.prompt=prompts.id) AS video,(SELECT seconds FROM stagefright s WHERE s.prompt=prompts.id) AS video_seconds,"
            "(SELECT at FROM prompt_touched WHERE page=prompts.id) AS touched_at," + failed.NOISE + " AS noise,"
            "(SELECT count(*) FROM page_conflicts WHERE prompt_id=prompts.id AND state='open') AS conflicts,"
            "(SELECT count(*) FROM page_proposals WHERE prompt_id=prompts.id AND state='open') AS proposals,"
            "(SELECT count(*) FROM prompt_revisions WHERE prompt_id=prompts.id) AS versions,"
            "coalesce((SELECT seconds FROM watch_clips w WHERE prompts.id='capture:'||w.id),(SELECT duration FROM recordings r WHERE prompts.id='recording:'||r.id AND r.id=substr(prompts.id,11) AND r.trashed_at IS NULL)) AS audio_seconds,"
            "(EXISTS(SELECT 1 FROM watch_clips w WHERE prompts.source!='note' AND prompts.id='capture:'||w.id) OR EXISTS(SELECT 1 FROM recordings r WHERE prompts.source!='note' AND r.id=substr(prompts.id,11) AND prompts.id LIKE 'recording:%' AND r.trashed_at IS NULL)) AS has_audio,run.id AS command_run,run.command_name,run.target AS command_target,run.state AS command_state,"
            "run.reply AS command_reply," + _PC + " AS pc,"
            + _APP + " AS app,"
            + _HOW + " AS delivered")


_OURS = re.compile(r"(?:PineNote|PineSpeak Notebook)(?:: .*)?$", re.S)  # its title also says what it is doing
_APPS = ("Antigravity", "Visual Studio Code", "PineNote", "Pine Box", "File Explorer", "Discord", "Notepad", "Mozilla Firefox", "Google Chrome",
         "Microsoft Edge", "Microsoft\u200b Edge", "Brave", "Claude", "ChatGPT", "Cursor", "Slack", "Terminal")


def app_name(window):
    """The program behind a window's title, which usually ends in its name and may have been cut short."""
    window = (window or "").strip()
    if not window:
        return None
    if _OURS.match(window):
        return "PineNote"
    if len(window) == 28 and window.endswith("..."):  # only Antigravity cuts its own title, always here
        return "Antigravity"
    parts = re.split(r" [-\u2013\u2014] ", window)
    last = parts[-1].strip()
    cut = re.sub(r"\s*(?:\.\.\.|\u2026)$", "", last)
    if cut != last:
        full = [a for a in _APPS if cut and a.lower().startswith(cut.lower())] if len(parts) > 1 else []
        return full[0] if len(full) == 1 else "Other windows"
    if len(parts) == 1 and last not in _APPS:
        return "Other windows"
    return re.sub(r"\s+v?\d+(?:\.\d+)+.*$", "", last).replace("\u200b", "") or last


def program_key(window):
    """What a program's icon is kept under: its name, or the whole title of a window that does not say its program."""
    name = app_name(window)
    return (window or "").strip() if name == "Other windows" else name


# A conversation with one person, by the title of its window. PineLink has the same list (pinelink_service.py).
PEOPLE = (("Discord", re.compile(r"(?:\(\d+\+?\) )?(?:\u2022 )?@(.+) - Discord")), ("Discord", re.compile(r"(?:\(\d+\+?\) )?(?:\u2022 )?Discord \| @(.+?)(?: [-\u2013\u2014] .+)?")),
          ("Slack", re.compile(r"(?:[!*] )?(.+?) \(DM\) - .+ - Slack")), ("Microsoft Teams", re.compile(r"(?:\(\d+\) )?Chat \| (.+?) \| (?:.+ \| )?Microsoft Teams")))


def person_in(window):
    """(program, name) of the person a chat window is about, or None. A channel is no person."""
    for app, title in PEOPLE:
        if found := title.fullmatch((window or "").strip()):
            return app, found[1].strip()
    return None


def where(item):
    """Where the words went: the program, its project when it works in one, the tab or window, and how they got there."""
    window, app = (item["app"] or "").strip(), app_name(item["app"])
    pc = (item["pc"] or "").rsplit("@", 1)[-1].strip() or None
    if "source" in item.keys() and item["source"] == "stagefright":
        return {"app": "vidBox", "project": None, "tab": ("video" in item.keys() and item["video"]) or "StageFright", "pc": pc, "how": "said"}
    if not app and not pc:
        if item["source"] == "clip":  # the pendant alone: no computer took these words
            if time.time() - item["logged_at"] < 20:
                return None  # the computer that takes them reports it a moment later
            return {"app": "On the go", "project": None, "tab": None, "pc": None, "how": "away"}
        return {"app": "PineSpeak", "project": None, "tab": "PineShare" if item["board"] else None, "pc": None,
                "how": "written" if item["source"] == "note" else "said"}
    tab, project = window, None
    split = re.split(r"( [-\u2013\u2014] )", window)
    if app == "PineNote":
        tab = None
    elif app == "Other windows":
        app = None
    elif window == app:
        tab = None
    elif len(split) > 1:
        cut = re.sub(r"\s*(?:\.\.\.|\u2026)$", "", split[-1])
        if app != "Antigravity" or "Antigravity".startswith(cut):
            split = split[:-2]
        if app in ("Antigravity", "Cursor") or (app or "").startswith("Visual Studio Code"):
            if len(split) > 1:
                project, split = split[-1], split[:-2]
        tab = "".join(split)
    how, person = item["delivered"] or "", person_in(window)
    return {"app": app or person and person[0], "project": project, "tab": tab or None, "pc": pc, **({"person": person[1]} if person else {}),
            "how": "typed" if how.endswith("inserted") else "copied" if "clipboard" in how else None}


def begin(text):
    """Every paragraph begins with a capital letter, except with a name that is written small, such as vidBox."""
    return re.sub(r"^([\s\"'\u201c\u2018(]*)([^\W\d_][^\s]*)", lambda m: m[1] + (m[2][0].upper() + m[2][1:] if m[2] == m[2].lower() else m[2]), text, flags=re.M)


def _view(row):
    if row is None:
        return None
    item = dict(row)
    from .store import Store
    title = Store.recording_title(item["text"], "x", "x").rsplit(" \u00b7 ", 1)[0]
    steps = None
    if item["reminder"] and item["page"] is None:
        steps = json.loads(item["steps"]) if item["steps"] and item["steps_for"] == item["text"] else reminders.steps(item["text"])
    names, went = json.loads(item["projects"]), where(item)
    if not item["projects_set"]:
        names = list(dict.fromkeys([*spoken_for(went), *names]))
    return {"id": item["id"], "source": item["source"], "title": item["title"] or begin(reminders.titled(item["auto_title"] or title) if item["reminder"] else item["auto_title"] or title), "steps": steps, "own_title": item["title"],
            "text": item["text"], "page": item["page"], "ink": json.loads(item["ink"]) if item["ink"] else None, "original": item["original"], "spoken_at": item["spoken_at"],
            "day": item["day"], "updated_at": item["updated_at"], "tags": json.loads(item["tags"]), "projects": names, "notebooks": json.loads(item["notebooks"]),
            "last_edited_at": item["last_edited_at"], "last_active_at": item["last_active_at"],
            "people": [n for n in people_in(item["text"]) if n.casefold() != ((went or {}).get("person") or "").casefold()],
            "idea": bool(item["idea"]), "reminder": bool(item["reminder"]), "due": item["due_at"], "done": item["done_at"] is not None, "removed": item["removed_at"] is not None, "edited": item["page"] is not None,
            "place": item["sort_place"], "parent": item["parent"], "thumbnail": item["thumbnail"], "unread": bool(item["unread"]), "versions": item["versions"],
            "whole": bool(item["whole"]), "failed": "noise" if item["noise"] else failed.kind(item["text"]), "short": failed.words(item["text"]), "board": bool(item["board"]), "files": json.loads(item["files"]), "added": json.loads(item["added"]), "touched": item["touched_at"], "conflicts": item["conflicts"], "proposals": item["proposals"],
            "audio": bool(item["has_audio"]), "seconds": item["audio_seconds"] if item["source"] != "stagefright" else item["video_seconds"], "video": item["video"], "pc": (item["pc"] or "").rsplit("@", 1)[-1].strip() or None, "app": app_name(item["app"]) or (went or {}).get("app"), "where": went,
            "command": None if not item["command_name"] else {"run": item["command_run"], "name": item["command_name"], "target": item["command_target"],
                                                             "state": item["command_state"], "reply": item["command_reply"]}}


def listing(db, limit=500, offset=0, order="newest", **where):
    _ready(db)
    sql, args = _where(**where)
    way = "ASC" if order == "oldest" else "DESC"
    total = db.execute("SELECT count(*)" + sql, args).fetchone()[0]
    columns = _COLUMNS
    if order in ("edited", "active"):
        order_by = ("last_edited_at" if order == "edited" else "last_active_at") + " DESC,seq DESC"
    elif order == "notebook":
        position = notebook_place_sql(where.get("book"))
        columns = columns.replace(PLACE + " AS sort_place", position + " AS sort_place")
        order_by = "sort_place ASC,seq ASC"
    else:
        order_by = f"touched_at {way},seq {way}" if where.get("view") == "updated" else f"{DAY} {way},{PLACE} {way},seq {way}"
    rows = db.execute(columns + sql + f" ORDER BY {order_by} LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    return {"items": [_view(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def days(db, **where):
    _ready(db)
    sql, args = _where(**where)
    rows = db.execute("SELECT " + DAY + " AS day,count(*) AS count,sum(idea) AS ideas" + sql + " GROUP BY day ORDER BY day DESC", args)
    items = [dict(r) for r in rows]
    counts = {view: db.execute("SELECT count(*)" + _where(view, workspace=where.get("workspace"))[0]).fetchone()[0] for view in VIEWS}
    counts["reminders"] = db.execute("SELECT count(*)" + _where("reminders", workspace=where.get("workspace"))[0] + " AND done_at IS NULL").fetchone()[0]
    changed = news.latest(db)
    newest = db.execute("SELECT max(logged_at)" + _where("reminders")[0] + " AND done_at IS NULL").fetchone()[0]
    return {"items": items, "counts": counts, "reminded": newest or 0, "changed": changed, "books": books(db), "products": products_changed(db)}


def kinds(db):
    """Which programs, projects, products, computers and devices have entries, the most used first: what a list can be narrowed to."""
    _ready(db)
    sql, args = _where()
    programs, folders, products, pcs, sources, people = {}, {}, {}, {}, {}, {}

    def count(into, name):
        if name:
            into.setdefault(name.casefold(), [name, 0])[1] += 1

    for row in db.execute(f"SELECT text,projects,projects_set,prompts.source,prompts.logged_at,prompts.board,{_PC} AS pc,{_APP} AS app,{_HOW} AS delivered" + sql, args):
        went = where(row) or {}
        count(programs, went.get("app") or app_name(row["app"]))
        count(pcs, went.get("pc"))
        for name in {n.casefold(): n for n in [*people_in(row["text"]), went.get("person")] if n}.values():
            count(people, name)
        count(sources, row["source"])
        about = spoken_for(went)
        if not about:  # a project that is a product is found under the product
            count(folders, went.get("project"))
        for pid in dict.fromkeys([*([] if row["projects_set"] else about), *json.loads(row["projects"])]):
            count(products, pid)
    most = lambda found: [{"name": name, "count": n} for name, n in sorted(found.values(), key=lambda x: (-x[1], x[0].casefold()))]
    return {"programs": most(programs), "projects": most(folders), "products": most(products), "pcs": most(pcs), "sources": most(sources), "people": most(people),
            "views": {v: db.execute("SELECT count(*)" + _where(v)[0]).fetchone()[0] for v in ("all", "ideas", "reminders", "requests", "commands", "board", "stagefright")}}


def books(db):
    """Notebooks made by hand. A page can be in several, and stays under its day as well."""
    return [dict(r) for r in db.execute(
        "SELECT b.id,b.name,b.parent,(SELECT count(*) FROM prompt_book_pages bp JOIN prompts p ON p.id=bp.prompt_id "
        "WHERE bp.book_id=b.id AND p.removed_at IS NULL) AS count FROM prompt_books b WHERE b.removed_at IS NULL ORDER BY b.name COLLATE NOCASE")]


def _book_parent(db, bid, parent):
    """Validate the complete moved subtree before changing any rows."""
    parents = {r["id"]: r["parent"] for r in db.execute("SELECT id,parent FROM prompt_books WHERE removed_at IS NULL")}
    if parent is not None and parent not in parents:
        raise KeyError(parent)
    parents[bid] = parent
    for start in parents:
        seen, at = set(), start
        while at is not None:
            if at in seen:
                raise ValueError("A notebook cannot go inside itself or its descendants")
            seen.add(at)
            if len(seen) > BOOK_LEVELS:
                raise ValueError(f"Notebooks can go {BOOK_LEVELS} levels deep")
            at = parents.get(at)


def _memberships(db, pid):
    return [r[0] for r in db.execute("SELECT bp.book_id FROM prompt_book_pages bp JOIN prompt_books b ON b.id=bp.book_id "
                                   "WHERE bp.prompt_id=? AND b.removed_at IS NULL ORDER BY bp.book_id", (pid,))]


def notebook_place_sql(book_id=None, alias="prompts"):
    """An effective notebook position, also used by the portable folder index."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", alias):
        raise ValueError("Invalid page table alias")
    if book_id is not None and not re.fullmatch(r"[0-9a-f]{32}", book_id):
        raise ValueError("Invalid notebook id")
    if book_id is not None:
        position = f"SELECT o.place FROM prompt_book_order o WHERE o.book_id='{book_id}' AND o.prompt_id={alias}.id"
    else:
        position = ("SELECT min(o.place) FROM prompt_book_order o JOIN prompt_book_pages bp "
                    "ON bp.book_id=o.book_id AND bp.prompt_id=o.prompt_id JOIN prompt_books b ON b.id=o.book_id "
                    f"WHERE o.prompt_id={alias}.id AND b.removed_at IS NULL")
    return f"coalesce(({position}),{alias}.place,{alias}.spoken_at)"


def notebook_order(db, book_id):
    """All active page IDs in the same stable order as the notebook page list."""
    return [row[0] for row in db.execute(
        "SELECT p.id FROM prompts p JOIN prompt_book_pages bp ON bp.prompt_id=p.id "
        "JOIN prompt_books b ON b.id=bp.book_id WHERE bp.book_id=? AND b.removed_at IS NULL "
        "AND p.removed_at IS NULL AND p.inline_in IS NULL ORDER BY " + notebook_place_sql(book_id, "p") + ",p.seq", (book_id,))]


def _set_memberships(db, ids, books, now):
    for pid in ids:
        old = [row[0] for row in db.execute("SELECT book_id FROM prompt_book_order WHERE prompt_id=?", (pid,))]
        for bid in set(old) - set(books):
            db.execute("DELETE FROM prompt_book_order WHERE book_id=? AND prompt_id=?", (bid, pid))
        db.execute("DELETE FROM prompt_book_pages WHERE prompt_id=?", (pid,))
        db.executemany("INSERT INTO prompt_book_pages VALUES(?,?,?)", [(bid, pid, now) for bid in books])
        db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, pid))


def save_book(db, bid=None, name=None, add=(), drop=(), removed=None, parent=_UNSET):
    now = time.time()
    if name is not None:
        name = re.sub(r"\s+", " ", name).strip()
        if not name:
            raise ValueError("Give the notebook a name")
    old = db.execute("SELECT * FROM prompt_books WHERE id=?", (bid,)).fetchone() if bid else None
    if bid and old is None:
        raise KeyError(bid)
    if old is None and name is None:
        raise ValueError("Give the notebook a name")
    if old is not None and old["removed_at"] is not None and removed is not False:
        raise KeyError(bid)
    bid = bid or uuid.uuid4().hex
    home = (old["parent"] if old else None) if parent is _UNSET else parent
    _book_parent(db, bid, home)
    adding, dropping = set(), set()
    for pid in add:
        row = db.execute("SELECT parent FROM prompts WHERE id=? AND removed_at IS NULL", (pid,)).fetchone()
        if row is None:
            raise KeyError(pid)
        adding.update([pid, *(r["id"] for r in _below(db, pid))])
        # A child must remain reachable when filtering the notebook to its pages.
        up, seen = row["parent"], set()
        while up and up not in seen:
            seen.add(up)
            adding.add(up)
            row = db.execute("SELECT parent FROM prompts WHERE id=?", (up,)).fetchone()
            up = row and row["parent"]
    for pid in drop:
        dropping.update([pid, *(r["id"] for r in _below(db, pid))])
    if old is None:
        db.execute("INSERT INTO prompt_books(id,name,created_at,updated_at,parent) VALUES(?,?,?,?,?)", (bid, name, now, now, home))
    else:
        db.execute("UPDATE prompt_books SET name=coalesce(?,name),updated_at=?,parent=? WHERE id=?", (name, now, home, bid))
    if removed is not None:
        db.execute("UPDATE prompt_books SET removed_at=? WHERE id=?", (now if removed else None, bid))
        if removed:
            db.execute("UPDATE prompt_books SET parent=?,updated_at=? WHERE parent=?", (home, now, bid))
    for pid in adding:
        db.execute("INSERT OR IGNORE INTO prompt_book_pages VALUES(?,?,?)", (bid, pid, now))
    for pid in dropping:
        db.execute("DELETE FROM prompt_book_pages WHERE book_id=? AND prompt_id=?", (bid, pid))
        db.execute("DELETE FROM prompt_book_order WHERE book_id=? AND prompt_id=?", (bid, pid))
    for pid in adding | dropping:
        db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, pid))
    return next((b for b in books(db) if b["id"] == bid), {"id": bid})


def marked_lines(db):
    """Every line carrying a To Do, Important or other tag, newest first."""
    found = []
    for row in db.execute(_COLUMNS + _where(failures=True)[0] + f" AND page LIKE '%data-tag=%' ORDER BY {DAY} DESC,{PLACE} DESC", ()):
        item = _view(row)
        for m in _MARKED.finditer(item["page"]):
            text = plain(m[4])
            if text:
                found.append({"id": item["id"], "title": item["title"], "day": item["day"], "tag": m[2], "done": bool(m[3]), "text": text[:300]})
    return found


def get(db, pid, book=None):
    columns = _COLUMNS.replace(PLACE + " AS sort_place", notebook_place_sql(book) + " AS sort_place") if book else _COLUMNS
    return _view(db.execute(columns + _where("all", failures=True, parts=True)[0].replace("removed_at IS NULL", "prompts.id=?"), (pid,)).fetchone())


def create(db, page, title=None, tags=(), idea=False, board=False, empty=False, parent=None, book=None):
    page = clean(page)
    text = plain(page)
    if not text and not empty:
        raise ValueError("The page is empty")
    if book and not db.execute("SELECT 1 FROM prompt_books WHERE id=? AND removed_at IS NULL", (book,)).fetchone():
        raise KeyError(book)
    home = None
    books = [book] if book else []
    if parent:
        home = db.execute("SELECT " + DAY + " AS day FROM prompts WHERE id=? AND removed_at IS NULL", (parent,)).fetchone()
        if home is None:
            raise KeyError(parent)
        if _depth(db, parent) > LEVELS:
            raise ValueError("Subpages can go two levels deep")
        books = _memberships(db, parent)
        if book and book not in books:
            raise ValueError("The parent page is not in this notebook")
    now, pid = time.time(), "note:" + uuid.uuid4().hex
    db.execute("INSERT INTO prompts(id,source,original,text,page,title,spoken_at,logged_at,updated_at,tags,projects,idea,idea_set,board)"
               " VALUES(?,'note',?,?,?,?,?,?,?,?,?,?,?,?)", (pid, text, text, page, title or None, now, now, now, json.dumps(list(tags)),
                                                       json.dumps(projects_in(text, tags)), int(idea or says_idea(text, tags)), int(idea), int(board)))
    if home:
        db.execute("UPDATE prompts SET parent=?,filed_day=? WHERE id=?", (parent, home["day"], pid))
    _set_memberships(db, [pid], books, now)
    return get(db, pid)


def take_out(db, pid, page, keep=False):
    """Words of an entry as one of their own, said at the same time, to the same device and into the same program. The
    caller takes them off the old page. Words that were spoken into it already have an entry, which comes back then."""
    old = db.execute("SELECT * FROM prompts WHERE id=? AND removed_at IS NULL", (pid,)).fetchone()
    if old is None:
        raise KeyError(pid)
    page = clean(page)
    text, flat, now = plain(page), lambda t: re.sub(r"[^\w]+", " ", t or "").strip().casefold(), time.time()
    files = re.findall(r'data-file="([0-9a-f]{32})"', page)
    if not text and not files:
        raise ValueError("Select some words first")
    said = [r for r in db.execute("SELECT id,text,original FROM prompts WHERE inline_in=? AND removed_at IS NULL", (pid,)).fetchall()
            if flat(r["text"]) and f" {flat(r['text'])} " in f" {flat(text)} "]
    same = next((r["id"] for r in said if flat(r["text"]) == flat(text)), None)
    if same and not keep:
        db.execute("UPDATE prompts SET inline_in=NULL,filed_day=?,updated_at=? WHERE id=?", (old["filed_day"], now, same))
        new = same
    else:
        new, source = "note:" + uuid.uuid4().hex, old["source"]
        origin = None if source == "note" else old["origin"] or pid
        db.execute("INSERT INTO prompts(id,source,origin,original,text,page,spoken_at,filed_day,logged_at,updated_at,tags,projects,idea,whole)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,'[]',?,?,1)", (new, source, origin, text, text, page, old["spoken_at"], old["filed_day"], now, now,
                                                            json.dumps(projects_in(text, [])), int(says_idea(text, []))))
        if not keep:
            db.executemany("UPDATE prompts SET inline_in=? WHERE id=?", [(new, r["id"]) for r in said])
    _set_memberships(db, [new], _memberships(db, pid), now)
    if files:
        attachments = {r["id"]: r for r in board.of_page(db, pid)}
        selected = set(files) & attachments.keys()
        moving = set(selected)
        registered = {r["file"]: dict(r) for r in db.execute("SELECT m.* FROM notebook_models m JOIN prompt_files f ON f.id=m.file WHERE f.page=?", (pid,))}
        protected = set()
        for fid, model in registered.items():
            resources = set(json.loads(model["resources"])) | {model["preview"]}
            if fid in selected:
                moving.update(resources & attachments.keys())
            else:
                protected.update(resources)
        for fid in selected:
            if models.is_model(attachments[fid]["name"]) and fid not in registered:
                # An older OBJ/FBX may have been pasted before resources were
                # explicitly grouped. Keep its possible textures/materials.
                moving.update(f for f, r in attachments.items() if not models.is_model(r["name"]))
        expanded = set()
        while pending := (moving & registered.keys()) - expanded:
            for fid in pending:
                saved = registered[fid]
                moving.update((set(json.loads(saved["resources"])) | {saved["preview"]}) & attachments.keys())
            expanded.update(pending)
        # A repeated inline picture on the source page remains usable too.
        original_refs = re.findall(r'data-file="([0-9a-f]{32})"', old["page"] or "")
        protected.update(fid for fid in selected if original_refs.count(fid) > files.count(fid))
        mapping = {}
        for fid in sorted(moving):
            row = attachments[fid]
            if keep or fid not in selected or fid in protected:
                mapping[fid] = board.add(db, new, row["name"], row["blob"], row["size"], row["sha256"], row["folder"])
            else:
                mapping[fid] = fid
                db.execute("UPDATE prompt_files SET page=? WHERE id=?", (new, fid))
                db.execute("UPDATE prompts SET thumbnail=NULL WHERE id=? AND thumbnail=?", (pid, fid))
        for fid, mapped in mapping.items():
            if db.execute("SELECT 1 FROM notebook_asset_files WHERE file=?", (fid,)).fetchone():
                db.execute("INSERT OR IGNORE INTO notebook_asset_files VALUES(?)", (mapped,))
            saved = registered.get(fid)
            if saved:
                preview = mapping.get(saved["preview"])
                resources = json.dumps([mapping[i] for i in json.loads(saved["resources"]) if i in mapping])
                db.execute("INSERT INTO notebook_models(file,preview,resources,source,view,updated_at) VALUES(?,?,?,?,?,?) "
                           "ON CONFLICT(file) DO UPDATE SET preview=excluded.preview,resources=excluded.resources,source=excluded.source,view=excluded.view,updated_at=excluded.updated_at",
                           (mapped, preview, resources, saved["source"], saved["view"], now))
        if mapping:
            remapped = re.sub(r'data-file="([0-9a-f]{32})"', lambda match: 'data-file="' + mapping.get(match[1], match[1]) + '"', page)
            db.execute("UPDATE prompts SET page=?,updated_at=? WHERE id=?", (remapped, now, new))
            if not keep:
                db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, pid))
    return get(db, new)


def to_notebook(db, pid, name, selection=None):
    """Add a page, or a copied selection and its resources, to a new notebook in one transaction."""
    source = db.execute("SELECT id,page FROM prompts WHERE id=? AND removed_at IS NULL", (pid,)).fetchone()
    if source is None:
        raise KeyError(pid)
    # Validate before making the notebook, so even callers without a transaction cannot leave an empty one.
    page = None
    if selection is not None:
        owned = {row["id"] for row in board.of_page(db, pid)}
        supplied = selection.get("html") or "<p>" + html.escape(selection.get("text") or "").replace("\n", "<br>") + "</p>"
        # Rendered attachments may use blob URLs, deliberately stripped by the editor
        # before sending. Restore their persisted picture or a neutral preview before
        # the regular sanitizer; the data-file identity is what retains the real asset.
        original_images = {}
        class Images(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                fid = attrs.get("data-file")
                if tag == "img" and fid in owned:
                    original_images[fid] = self.get_starttag_text()
        Images().feed(source["page"] or "")
        class SelectionImages(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=False)
                self.parts = []
            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                raw, fid = self.get_starttag_text(), attrs.get("data-file")
                if fid and fid not in owned:
                    raise ValueError("The selection contains an attachment from another page")
                if tag == "img" and fid and not _PICTURE.fullmatch(attrs.get("src") or ""):
                    raw = original_images.get(fid) or '<img data-file="' + fid + '" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=">'
                self.parts.append(raw)
            def handle_startendtag(self, tag, attrs):
                self.handle_starttag(tag, attrs)
            def handle_endtag(self, tag):
                self.parts.append("</" + tag + ">")
            def handle_data(self, data):
                self.parts.append(data)
            def handle_entityref(self, name):
                self.parts.append("&" + name + ";")
            def handle_charref(self, name):
                self.parts.append("&#" + name + ";")
        prepared = SelectionImages()
        prepared.feed(supplied)
        page = clean("".join(prepared.parts))
        refs = set(re.findall(r'data-file="([0-9a-f]{32})"', page))
        if refs - owned:
            raise ValueError("The selection contains an attachment from another page")
        if not plain(page).strip() and not refs:
            raise ValueError("Select some text or an attached asset first")
    book = save_book(db, name=name)
    if page is None:
        book = save_book(db, book["id"], add=[pid])
        made = get(db, pid)
    else:
        made = take_out(db, pid, page, keep=True)
        _set_memberships(db, [made["id"]], [book["id"]], time.time())
        versions.ensure(db, made["id"])
        made = get(db, made["id"])
        book = next(b for b in books(db) if b["id"] == book["id"])
    return {"book": book, "page": made}


def active(db, pid, now=None):
    """Explicit visible foreground activity; polling/read/export does not count as activity."""
    row = db.execute("SELECT last_active_at FROM prompts WHERE id=? AND removed_at IS NULL", (pid,)).fetchone()
    if row is None:
        raise KeyError(pid)
    now = time.time() if now is None else now
    changed = row[0] is None or now - row[0] >= 30
    if changed:
        db.execute("UPDATE prompts SET last_active_at=? WHERE id=?", (now, pid))
    return {"id": pid, "last_active_at": now if changed else row[0], "changed": changed}


def put_inline(db, pid, page):
    """These words were spoken into a page: they are shown there and found by searching, but are no entry in the lists."""
    if pid == page or not db.execute("SELECT 1 FROM prompts WHERE id=? AND removed_at IS NULL", (page,)).fetchone():
        raise KeyError(page)
    if not db.execute("UPDATE prompts SET inline_in=?,updated_at=? WHERE id=? AND source!='note'", (page, time.time(), pid)).rowcount:
        raise KeyError(pid)
    db.execute("UPDATE prompt_files SET page=? WHERE page=?", (page, pid))  # its screenshot is shown where the words are
    db.execute("UPDATE prompts SET thumbnail=NULL WHERE id=?", (pid,))


def said_in(db, page):
    """What was spoken into a page, for the small notes below its paragraphs."""
    flat = lambda t: re.sub(r"[^\w]+", " ", t or "").strip().casefold()
    return [{**{k: i[k] for k in ("id", "source", "spoken_at", "day", "idea", "reminder", "command")},
             "title": "" if flat(i["text"]).startswith(flat(i["title"])) else i["title"]}  # a title that only repeats the words says nothing
            for i in (get(db, r["id"]) for r in db.execute("SELECT id FROM prompts WHERE inline_in=? AND removed_at IS NULL ORDER BY spoken_at", (page,)).fetchall())]


def update(db, pid, changes, actor, by=None, other=None, kind=None, note=""):
    """Edit a page. Its earlier wording is kept, and library entries follow the corrected words."""
    row = db.execute("SELECT * FROM prompts WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise KeyError(pid)
    if "page" in changes or "title" in changes:
        versions.ensure(db, pid)
    now, sets, how = time.time(), {}, kind
    kind, raw = pid.split(":", 1)
    if "title" in changes:
        sets["title"] = re.sub(r"\s+", " ", changes["title"] or "").strip()[:200] or None
    if "thumbnail" in changes:
        thumbnail = changes["thumbnail"]
        if thumbnail is not None and not db.execute("SELECT 1 FROM prompt_files WHERE id=? AND page=? AND kind='Pictures'", (thumbnail, pid)).fetchone():
            raise ValueError("Choose an image attached to this page for its thumbnail")
        sets["thumbnail"] = thumbnail
    if "page" in changes:
        if changes["page"] is None:  # back to the words as first heard
            sets["page"], text = None, own_words(db, row["original"])
        else:
            sets["page"] = clean(changes["page"])
            text = plain(sets["page"])
        if text != row["text"]:
            sets["text"] = text
    if "page" in sets or "title" in sets:
        last = db.execute("SELECT max(created_at) FROM prompt_revisions WHERE prompt_id=?", (pid,)).fetchone()[0]
        if (row["page"], row["title"]) != (sets.get("page", row["page"]), sets.get("title", row["title"])) and (
                not last or now - last > REVISION_SECONDS or changes.get("page", "") is None):
            db.execute("INSERT INTO prompt_revisions(prompt_id,title,page,text,created_at) VALUES(?,?,?,?,?)",
                       (pid, row["title"], row["page"], row["text"], now))
    if "tags" in changes:
        from .store import Store
        sets["tags"] = json.dumps(Store.clean_tags(changes["tags"]))
    tags = json.loads(sets.get("tags", row["tags"]))
    if "projects" in changes:
        wanted = changes["projects"]
        if wanted is not None and set(wanted) - {p["id"] for p in projects()}:
            raise ValueError("Unknown product")
        sets["projects_set"] = int(wanted is not None)
        sets["projects"] = json.dumps(wanted if wanted is not None else projects_in(sets.get("text", row["text"]), tags))
    elif not row["projects_set"] and ("text" in sets or "tags" in sets):
        sets["projects"] = json.dumps(projects_in(sets.get("text", row["text"]), tags))
    if "idea" in changes:
        sets["idea"], sets["idea_set"] = int(bool(changes["idea"])), 1
    elif not row["idea_set"] and says_idea("", tags):
        sets["idea"] = 1
    if "due" in changes:  # a new time makes it a reminder again, also one that was done
        sets.update(due_at=changes["due"], due_set=1, reminded_at=None, done_at=None, reminder=1, reminder_set=1)
    if "reminder" in changes:
        sets["reminder"], sets["reminder_set"] = int(bool(changes["reminder"])), 1
        if changes["reminder"] and not row["due_at"] and "due" not in changes:
            sets["due_at"] = due if (due := reminders.when(sets.get("text", row["text"]), now)) and due > now else None
    if "done" in changes:
        sets["done_at"] = now if changes["done"] else None
        if not changes["done"]:
            sets["reminded_at"] = now  # not shown again at once
    if "unread" in changes:
        sets["unread"] = int(bool(changes["unread"]))
    if "ink" in changes:
        sets["ink"] = ink.pack(changes["ink"])
    if "whole" in changes:
        sets["whole"] = 2 if changes["whole"] else 0  # 2: said by hand. A recording of StageFright starts with 1
    if "removed" in changes:
        sets["removed_at"] = now if changes["removed"] else None
    table = {"recording": "recordings", "capture": "capture_history"}.get(kind)
    if table and "tags" in sets:
        db.execute(f"UPDATE {table} SET tags=? WHERE id=?", (sets["tags"], raw))
    if "text" in sets and sets["text"] and table:
        sets["library_text"] = sets["text"]
        if kind == "capture":
            db.execute("UPDATE capture_history SET text=? WHERE id=?", (sets["text"], raw))
        else:
            old = db.execute("SELECT machine_text,edited_text FROM recordings WHERE id=? AND trashed_at IS NULL", (raw,)).fetchone()
            if old:
                if old["edited_text"] is None:
                    db.execute("INSERT INTO revisions(recording_id,machine_text,edited_text,actor,created_at) VALUES(?,?,?,?,?)",
                               (raw, old["machine_text"], old["edited_text"], actor, now))
                db.execute("UPDATE recordings SET edited_text=?,version=version+1 WHERE id=?", (sets["text"], raw))
    if sets:
        sets["updated_at"] = now
        db.execute("UPDATE prompts SET " + ",".join(k + "=?" for k in sets) + " WHERE id=?", [*sets.values(), pid])
    if "page" in sets or "title" in sets:
        versions.record(db, pid, actor, by, other, note, how)
    return get(db, pid)


def delete(db, pid):
    """Forget a page and everything kept about it. Its subpages move up to the page above it."""
    row = db.execute("SELECT parent FROM prompts WHERE id=?", (pid,)).fetchone()
    if row is None:
        return False
    now = time.time()
    db.execute("UPDATE prompts SET parent=?,updated_at=? WHERE parent=?", (row["parent"], now, pid))
    for table in ("prompt_revisions", "prompt_variants", "prompt_book_pages", "prompt_book_order", "command_runs", *versions.TABLES):
        db.execute(f"DELETE FROM {table} WHERE prompt_id=?", (pid,))
    db.execute("DELETE FROM mostly_noise WHERE id=?", (pid,))
    references.forget_page(db, pid)
    db.execute("DELETE FROM prompts WHERE id=?", (pid,))
    return True


def below(db, pid):
    """The sub pages of a page, and theirs, in the order of the list."""
    out = []
    for row in db.execute(f"SELECT id FROM prompts WHERE parent=? AND removed_at IS NULL ORDER BY {PLACE},seq", (pid,)).fetchall():
        if len(out) < 200:
            out += [get(db, row["id"]), *below(db, row["id"])]
    return out


def tree_ids(db, pid, limit=2000):
    """Active root and descendants for a whole-tree action, with explicit overflow."""
    if not db.execute("SELECT 1 FROM prompts WHERE id=? AND removed_at IS NULL", (pid,)).fetchone():
        raise KeyError(pid)
    rows = _page_tree(db, pid, active=True, limit=limit + 1)
    return {"ids": [r["id"] for r in rows[:limit]], "more": len(rows) > limit,
            "depths": {r["id"]: r["depth"] for r in rows[:limit]}, "max_depth": max(r["depth"] for r in rows), "levels": LEVELS}


def _page_tree(db, pid, active=False, limit=50001):
    rows = db.execute("WITH RECURSIVE tree(id,depth,path,cycle) AS (SELECT id,0,','||id||',',0 FROM prompts WHERE id=? UNION ALL "
                      "SELECT p.id,t.depth+1,t.path||p.id||',',instr(t.path,','||p.id||',')>0 FROM prompts p JOIN tree t ON p.parent=t.id "
                      "WHERE t.cycle=0 AND t.depth<10" + (" AND p.removed_at IS NULL" if active else "") + ") "
                      "SELECT id,depth,cycle FROM tree LIMIT ?", (pid, limit)).fetchall()
    if any(row["cycle"] or row["depth"] >= 10 for row in rows):
        raise ValueError("The page hierarchy is cyclic or too deep")
    return rows


def _below(db, pid):
    """Every page under this one, with how deep it is."""
    rows = _page_tree(db, pid)
    if len(rows) > 50000:
        raise ValueError("This page has too many subpages to move at once")
    return rows[1:]


def _depth(db, pid):
    depth, seen = 0, set()
    while pid:
        if pid in seen or depth >= 10:
            raise ValueError("The page hierarchy is cyclic or too deep")
        seen.add(pid)
        row = db.execute("SELECT parent FROM prompts WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise KeyError(pid)
        pid, depth = row and row["parent"], depth + 1
    return depth


def _room(db, day, parent, anchor, side, moving, count):
    """`count` places next to the anchor, or at the end, between its neighbours."""
    def siblings():
        rows = db.execute(f"SELECT id,{PLACE} AS place FROM prompts WHERE {DAY}=? AND parent IS ? ORDER BY 2,seq", (day, parent))
        return [(r["id"], r["place"]) for r in rows if r["id"] not in moving]
    for _ in range(2):
        near = siblings()
        ids = [i for i, _ in near]
        at = len(near) if anchor not in ids else ids.index(anchor) + (side == "later")
        low = near[at - 1][1] if at else None
        high = near[at][1] if at < len(near) else None
        if low is None and high is None:
            return None
        if low is None or high is None:
            return [low + n + 1 for n in range(count)] if high is None else [high - count + n for n in range(count)]
        step = (high - low) / (count + 1)
        if step > 1e-4:
            return [low + step * (n + 1) for n in range(count)]
        # No room left between these two: spread the whole row out, then try again.
        for n, (pid, _) in enumerate(near):
            db.execute("UPDATE prompts SET place=? WHERE id=?", (near[0][1] + n, pid))
    raise ValueError("These pages could not be put in order")


def _book_room(db, book, parent, anchor, side, moving, count, now):
    """Free positions between active siblings, without changing their recorded days."""
    position = notebook_place_sql(book, "p")
    for _ in range(2):
        near = [(row["id"], row["position"]) for row in db.execute(
            "SELECT p.id," + position + " AS position FROM prompts p JOIN prompt_book_pages bp ON bp.prompt_id=p.id "
            "WHERE bp.book_id=? AND p.parent IS ? AND p.removed_at IS NULL AND p.inline_in IS NULL ORDER BY position,p.seq",
            (book, parent)) if row["id"] not in moving]
        ids = [pid for pid, _ in near]
        at = len(near) if anchor is None else ids.index(anchor) + (side == "later")
        low = near[at - 1][1] if at else None
        high = near[at][1] if at < len(near) else None
        if low is None and high is None:
            return list(range(count))
        if low is None:
            return [high - count + n for n in range(count)]
        if high is None:
            return [low + n + 1 for n in range(count)]
        step = (high - low) / (count + 1)
        if step > 1e-4:
            return [low + step * (n + 1) for n in range(count)]
        for n, (pid, _) in enumerate(near):
            db.execute("INSERT OR REPLACE INTO prompt_book_order VALUES(?,?,?)", (book, pid, n))
            db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, pid))
    raise ValueError("These notebook pages could not be put in order")


def arrange(db, ids, day=None, parent=None, anchor=None, side="later", copy=False, book=_UNSET):
    """Move or copy pages to a day, under a page, or next to one. `ids` are in reading order.

    Subpages travel with a page that moves. A copy is a new page: the record of what was said stays put."""
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise ValueError("Choose at least one page")
    if side not in ("earlier", "later"):
        raise ValueError("Choose before or after the target page")
    rows = {i: db.execute("SELECT *," + DAY + " AS day FROM prompts WHERE id=?", (i,)).fetchone() for i in ids}
    if None in rows.values():
        raise KeyError(ids)
    if any(row["removed_at"] is not None for row in rows.values()):
        raise ValueError("Restore removed pages before moving them")
    if any(row["inline_in"] is not None for row in rows.values()):
        raise ValueError("Words inside a page must be taken out before moving them")
    books = None
    if book is not _UNSET:
        if book is not None and not db.execute("SELECT 1 FROM prompt_books WHERE id=? AND removed_at IS NULL", (book,)).fetchone():
            raise KeyError(book)
        books = [book] if book else []
    home = None
    if parent:
        home = db.execute("SELECT *," + DAY + " AS day FROM prompts WHERE id=? AND removed_at IS NULL AND inline_in IS NULL", (parent,)).fetchone()
        if home is None:
            raise KeyError(parent)
        parent_books = _memberships(db, parent)
        if book is not _UNSET and book is not None and book not in parent_books:
            raise ValueError("The parent page is not in this notebook")
        if book is None and parent_books:
            raise ValueError("A notebook subpage must stay in its parent's notebook")
        if book is _UNSET:
            books = parent_books
    order_books = books or []
    keep_days = bool(order_books) and day is None
    day = (home["day"] if home else day) or rows[ids[0]]["day"]
    top = []  # pages whose own parent is not travelling with them
    for i in ids:
        up, seen = rows[i]["parent"], {i}
        while up and up not in rows:
            if up in seen or len(seen) >= 10:
                raise ValueError("The page hierarchy is cyclic or too deep")
            seen.add(up)
            row = db.execute("SELECT parent FROM prompts WHERE id=?", (up,)).fetchone()
            up = row and row["parent"]
        if not up:
            top.append(i)
    if not top:
        raise ValueError("The page hierarchy is cyclic")
    below = {i: _below(db, i) for i in ids}
    travelling = {i for i in ids} | {r["id"] for i in top for r in below[i]}
    if parent and not copy and parent in travelling:
        raise ValueError("A page cannot go under itself")
    target = None
    if anchor:
        target = db.execute("SELECT *," + DAY + " AS day FROM prompts WHERE id=? AND removed_at IS NULL AND inline_in IS NULL", (anchor,)).fetchone()
        if target is None:
            raise KeyError(anchor)
        if not copy and anchor in travelling:
            raise ValueError("A page cannot be positioned relative to itself or its subpages")
        if target["parent"] != parent:
            raise ValueError("The target page is not at this parent level")
        if order_books:
            if any(bid not in _memberships(db, anchor) for bid in order_books):
                raise ValueError("The target page is not in this notebook")
        elif target["day"] != day:
            raise ValueError("The target page is not on this day")
    tall = max((r["depth"] for i in top for r in below[i] if not copy or r["id"] in rows), default=0)
    if (_depth(db, parent) if parent else 0) + tall > LEVELS:
        raise ValueError("Subpages can go two levels deep")
    now = time.time()
    moving = set() if copy else set(top)
    # Remember sibling order before replacing a moved subtree's memberships.
    carried_order = {}
    if order_books:
        for pid in (ids if copy else travelling):
            memberships = _memberships(db, pid)
            source_book = book if book in memberships else (memberships[0] if memberships else None)
            carried_order[pid] = db.execute("SELECT " + notebook_place_sql(source_book) + " FROM prompts WHERE id=?", (pid,)).fetchone()[0]
        book_spots = {bid: dict(zip(top, _book_room(db, bid, parent, anchor, side, moving, len(top), now))) for bid in order_books}
        places = [rows[i]["place"] if rows[i]["place"] is not None else rows[i]["spoken_at"] for i in top]
    else:
        book_spots = {}
        places = _room(db, day, parent, anchor, side, moving, len(top)) or [rows[i]["place"] if rows[i]["place"] is not None else rows[i]["spoken_at"] for i in top]
    spot, made = dict(zip(top, places)), {}
    if not copy:
        for i in top:
            db.execute("UPDATE prompts SET filed_day=?,place=?,parent=?,updated_at=? WHERE id=?",
                       (rows[i]["filed_day"] if keep_days else day, spot[i], parent, now, i))
            for r in below[i]:
                if keep_days:
                    db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (now, r["id"]))
                else:
                    db.execute("UPDATE prompts SET filed_day=?,updated_at=? WHERE id=?", (day, now, r["id"]))
            if books is not None:
                _set_memberships(db, [i, *(r["id"] for r in below[i])], books, now)
        for bid, positions in book_spots.items():
            for pid in travelling:
                db.execute("INSERT OR REPLACE INTO prompt_book_order VALUES(?,?,?)", (bid, pid, positions.get(pid, carried_order[pid])))
        return [get(db, i, book=order_books[0] if order_books else None) for i in ids]
    for i in ids:
        made[i] = "note:" + uuid.uuid4().hex
    for i in ids:
        row = rows[i]
        db.execute("INSERT INTO prompts(id,source,original,text,page,title,spoken_at,logged_at,updated_at,tags,projects,projects_set,idea,idea_set,"
                   "filed_day,place,parent,board,ink) VALUES(?,'note',?,?,?,?,?,?,?,?,?,1,?,1,?,?,?,?,?)",
                   (made[i], row["text"], row["text"], row["page"], row["title"], row["spoken_at"], now, now, row["tags"], row["projects"], row["idea"],
                    row["filed_day"] if keep_days else day, spot.get(i, row["place"] if row["place"] is not None else row["spoken_at"]),
                    parent if i in spot else made.get(row["parent"], parent), row["board"], row["ink"]))
        page = row["page"]
        files = board.copy(db, i, made[i])
        for old, new in files.items():
            page = page and page.replace(f'data-file="{old}"', f'data-file="{new}"')
        db.execute("UPDATE prompts SET page=?,thumbnail=? WHERE id=?", (page, files.get(row["thumbnail"]), made[i]))
        _set_memberships(db, [made[i]], books if books is not None else _memberships(db, i), now)
        for bid, positions in book_spots.items():
            db.execute("INSERT OR REPLACE INTO prompt_book_order VALUES(?,?,?)", (bid, made[i], positions.get(i, carried_order[i])))
    return [get(db, i, book=order_books[0] if order_books else None) for i in made.values()]


def erased(db, after=0):
    """Entries deleted for good, so that each PC can take them out of the shared backup too."""
    return [{"seq": r["seq"], "id": r["id"], "file": json.loads(r["file"]) if r["file"] else None}
            for r in db.execute("SELECT * FROM prompt_erased WHERE seq>? ORDER BY seq LIMIT 500", (after,))]


def clip(db, pid):
    """{near: the PC in use, by: the computer that transcribed it, model}. Unknown ones are None."""
    kind, raw = pid.split(":", 1)
    session = db.execute("SELECT session_id,model FROM recordings WHERE id=?", (raw,)).fetchone() if kind == "recording" else None
    trace = db.execute("SELECT client_name,asr_winner FROM dictation_traces WHERE session_id=?", (session["session_id"] if session else raw,)).fetchone()
    near = (trace["client_name"] or "").rsplit("@", 1)[-1].strip() or None if trace else None
    model = (trace and trace["asr_winner"]) or (session and session["model"]) or None
    # PCs race Spark with their own model; the one in use is asked first.
    local = bool(model) and model.startswith("handy/")
    return {"near": near, "by": (near or "a PC") if local else "Spark" if model or kind == "capture" else None, "model": model}


def library_file(db, pid):
    """What the library backup calls this entry's files, or None for a page made by hand."""
    kind, raw = pid.split(":", 1)
    if kind == "recording":
        row = db.execute("SELECT session_id,digest,synced_at AS saved FROM recordings WHERE id=?", (raw,)).fetchone()
        return row and {"kind": "Recordings", "saved": row["saved"], "key": (row["session_id"] or raw[:14]) + "_" + row["digest"][:8]}
    if kind == "capture":
        row = db.execute("SELECT saved_at AS saved FROM capture_history WHERE id=?", (raw,)).fetchone()
        return row and {"kind": "Captures", "saved": row["saved"], "key": raw[:12]}
    return None


def revisions(db, pid):
    return [dict(r) for r in db.execute("SELECT id,title,page,text,created_at FROM prompt_revisions WHERE prompt_id=? ORDER BY id DESC LIMIT 100", (pid,))]


def markdown(items):
    out, day = [], None
    for item in items:
        if item["day"] != day:
            day = item["day"]
            out.append("# " + day)
        stamp = time.strftime("%H:%M", time.localtime(item["spoken_at"]))
        labels = " ".join(filter(None, ["idea" if item["idea"] else "", *item["projects"]]))
        out.append(f"## {stamp} {item['title']}" + (f"  ({labels})" if labels else ""))
        out.append(item["text"])
    return "\n\n".join(out) + "\n"


# --- page formatting -------------------------------------------------------

_TAGS = {"h1", "h2", "h3", "p", "div", "br", "b", "strong", "i", "em", "u", "s", "strike", "ul", "ol", "li", "blockquote",
         "code", "pre", "hr", "a", "span", "mark", "sub", "sup", "table", "thead", "tbody", "tr", "td", "th", "img"}
_VOID = {"br", "hr", "img"}
_BLOCK = {"h1", "h2", "h3", "p", "div", "li", "blockquote", "pre", "ul", "ol", "br", "hr", "table", "tr"}
_MARKABLE = {"h1", "h2", "h3", "p", "div", "li", "blockquote", "pre"}
_MARKS = {"todo", "important", "question", "remember", "idea", "contact"}
_MARKED = re.compile(r'<(h1|h2|h3|p|div|li|blockquote|pre)(?: style="[^"]*")? data-tag="(\w+)"( data-done="1")?>(.*?)</\1>', re.S)
_PICTURE = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/]+=*")
_SKIP = {"script", "style", "iframe", "object", "template", "svg", "math", "head", "title", "noscript", "textarea"}
_STYLES = {"color", "background-color", "font-size", "font-family", "font-weight", "font-style", "text-align",
           "text-decoration", "text-decoration-line", "margin-left", "list-style-type"}
_STYLE_VALUE = re.compile(r"[#\w\s.,%'\"-]{1,120}|(?:rgb|rgba|hsl|hsla)\([\d\s.,%/]{1,60}\)")


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.words, self.stack, self.skipping = [], [], [], 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skipping += 1
        if self.skipping or tag not in _TAGS:
            return
        kept, given = "", dict(attrs)
        if tag == "img":  # only pictures kept inside the page itself
            if not _PICTURE.fullmatch(given.get("src") or ""):
                return
            kept = ' src="' + given["src"] + '"'
            if given.get("alt"):
                kept += ' alt="' + html.escape(given["alt"][:200]) + '"'
            if re.fullmatch(r"[0-9a-f]{32}", given.get("data-file") or ""):  # the file on the page that this picture stands for
                kept += ' data-file="' + given["data-file"] + '"'
            if re.fullmatch(r"[1-9][0-9]{0,3}", given.get("width") or ""):  # as large as it was before its edges were trimmed
                kept += ' width="' + given["width"] + '"'
        for name, value in attrs:
            if name == "style":
                rules = []
                for rule in (value or "").split(";"):
                    prop, _, val = rule.partition(":")
                    prop, val = prop.strip().lower(), val.strip()
                    if prop in _STYLES and _STYLE_VALUE.fullmatch(val):
                        rules.append(prop + ":" + val)
                if rules:
                    kept += ' style="' + html.escape(";".join(rules)) + '"'
            elif name == "href" and tag == "a" and re.match(r"(?:https?|mailto):", value or "", re.I):
                kept += ' href="' + html.escape(value) + '" rel="noreferrer noopener" target="_blank"'
        if tag in _MARKABLE and given.get("data-tag") in _MARKS:
            kept += ' data-tag="' + given["data-tag"] + '"' + (' data-done="1"' if given.get("data-done") == "1" else "")
        if tag == "p" and re.fullmatch(ID, given.get("data-said") or ""):  # the entry this paragraph was spoken as
            kept += ' data-said="' + given["data-said"] + '"'
        if tag in ("td", "th"):
            self.words.append(" ")
        self.out.append("<" + tag + kept + ">")
        if tag in _BLOCK:
            self.words.append("\n")
        if tag == "li":
            self.words.append("- ")
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skipping = max(0, self.skipping - 1)
            return
        if self.skipping or tag not in self.stack:
            return
        while True:
            top = self.stack.pop()
            self.out.append("</" + top + ">")
            if top in _BLOCK:
                self.words.append("\n")
            if top == tag:
                return

    def handle_data(self, data):
        if not self.skipping:
            self.out.append(html.escape(data, quote=False))
            self.words.append(data)

    def finish(self):
        self.close()
        while self.stack:
            self.out.append("</" + self.stack.pop() + ">")
        return self


def _parse(page):
    parser = _Cleaner()
    parser.feed(str(page or ""))
    return parser.finish()


def clean(page):
    """Formatting only: no scripts, handlers, remote images or unknown styles."""
    return "".join(_parse(page).out)


def plain(page):
    text = "".join(_parse(page).words).replace("\u00a0", " ")
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()
