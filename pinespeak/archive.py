"""Everything ever said, kept as pages: one per dictation, never dropped by a library change.

The library (recordings and capture_history) stays the place words arrive. Every write there
calls refresh(), which copies the words here. Trashing or deleting a library entry leaves its
page alone; only the notebook hides a page, and a hidden page can be restored.
"""
import html
import json
import re
import time
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path

from .commands import initialize as initialize_commands, idea_lead

SCHEMA = """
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
"""
ID = r"^(?:recording|capture|note):[A-Za-z0-9_-]{1,80}$"
VIEWS = ("all", "ideas", "projects", "requests", "commands", "removed")
FOLLOW_UP_SECONDS = 300
REVISION_SECONDS = 600
DAY = "date(spoken_at,'unixepoch','localtime')"
_IDEA = re.compile(r"\bideas?\b", re.I)
_NOT_IDEA = re.compile(r"\b(?:no|any|(?:have|has|had|having)n'?t an|not have an)\s+ideas?\b", re.I)


@lru_cache(maxsize=1)
def projects():
    items = json.loads((Path(__file__).parent / "static/projects.json").read_text(encoding="utf-8"))
    for item in items:
        words = item["pattern"]
        item["match"] = words and re.compile(r"(?<![^\W_])(?:" + words + r")(?![^\W_])", re.I)
    return items


def projects_in(text, tags=()):
    text = "\n".join([str(text or ""), *tags])
    plain = {re.sub(r"[\s_-]+", "", tag.lower()) for tag in tags}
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
    db.executescript(SCHEMA)
    initialize_commands(db)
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
        lead = idea_lead(db, said)  # None, or what followed "add to idea board"
        text = lead or said
        awaiting = lead == ""
        idea = not awaiting and (lead is not None or says_idea(text, tags))
        found = json.dumps(projects_in(text, tags))
        if old is None:
            spoken = row["started_at"] or clip_time(row["session_id"]) or row["saved_at"]
            idea = idea or (not awaiting and follows_idea(db, spoken))
            db.execute("INSERT INTO prompts(id,source,original,library_text,text,spoken_at,logged_at,updated_at,tags,projects,idea,awaiting_idea)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (row["id"], row["source"], said, said, text, spoken, now, now,
                                                            json.dumps(tags), found, int(idea), int(awaiting)))
            if awaiting:  # recordings made away from home can arrive in any order
                db.execute("UPDATE prompts SET idea=1 WHERE seq=(SELECT seq FROM prompts WHERE spoken_at>? AND spoken_at<=? "
                           "ORDER BY spoken_at LIMIT 1) AND awaiting_idea=0 AND idea_set=0", (spoken, spoken + FOLLOW_UP_SECONDS))
            continue
        same = old["library_text"] == said
        db.execute("UPDATE prompts SET library_text=?,text=CASE WHEN page IS NULL THEN ? ELSE text END,tags=?,"
                   "projects=CASE WHEN projects_set THEN projects ELSE ? END,idea=CASE WHEN idea_set THEN idea ELSE ? END,"
                   "awaiting_idea=?,updated_at=? WHERE id=?",
                   (said, text, json.dumps(tags), found, int(idea or (same and old["idea"])), int(awaiting), now, row["id"]))


def follows_idea(db, spoken_at):
    """True when the thing said just before this was only "add to idea board"."""
    row = db.execute("SELECT awaiting_idea FROM prompts WHERE spoken_at<? AND spoken_at>=? ORDER BY spoken_at DESC,seq DESC LIMIT 1",
                     (spoken_at, spoken_at - FOLLOW_UP_SECONDS)).fetchone()
    return bool(row and row["awaiting_idea"])


def _where(view="all", q="", project=None, day=None):
    clauses, args = ["removed_at IS NOT NULL" if view == "removed" else "removed_at IS NULL"], []
    clauses += {"ideas": ["idea=1"], "projects": ["projects!='[]'"], "commands": ["run.id IS NOT NULL"],
                "requests": ["idea=0", "projects='[]'", "run.id IS NULL"]}.get(view, [])
    for word in q.split():
        term = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
        clauses.append("(text LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\' OR original LIKE ? ESCAPE '\\')")
        args += [term] * 4
    if project:
        clauses.append("EXISTS(SELECT 1 FROM json_each(prompts.projects) WHERE value=?)")
        args.append(project)
    if day:
        clauses.append(DAY + "=?")
        args.append(day)
    return " FROM prompts LEFT JOIN command_runs run ON run.prompt_id=prompts.id WHERE " + " AND ".join(clauses), args


_COLUMNS = ("SELECT prompts.*," + DAY + " AS day,run.command_name,run.target AS command_target,run.state AS command_state,"
            "run.reply AS command_reply")


def _view(row):
    if row is None:
        return None
    item = dict(row)
    from .store import Store
    title = Store.recording_title(item["text"], "x", "x").rsplit(" \u00b7 ", 1)[0]
    names = json.loads(item["projects"])
    return {"id": item["id"], "source": item["source"], "title": item["title"] or title, "own_title": item["title"],
            "text": item["text"], "page": item["page"], "original": item["original"], "spoken_at": item["spoken_at"],
            "day": item["day"], "updated_at": item["updated_at"], "tags": json.loads(item["tags"]), "projects": names,
            "idea": bool(item["idea"]), "removed": item["removed_at"] is not None, "edited": item["page"] is not None,
            "command": None if not item["command_name"] else {"name": item["command_name"], "target": item["command_target"],
                                                             "state": item["command_state"], "reply": item["command_reply"]}}


def listing(db, limit=500, offset=0, order="newest", **where):
    sql, args = _where(**where)
    way = "ASC" if order == "oldest" else "DESC"
    total = db.execute("SELECT count(*)" + sql, args).fetchone()[0]
    rows = db.execute(_COLUMNS + sql + f" ORDER BY spoken_at {way},seq {way} LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    return {"items": [_view(r) for r in rows], "total": total, "limit": limit, "offset": offset}


def days(db, **where):
    sql, args = _where(**where)
    rows = db.execute("SELECT " + DAY + " AS day,count(*) AS count,sum(idea) AS ideas" + sql + " GROUP BY day ORDER BY day DESC", args)
    items = [dict(r) for r in rows]
    counts = {view: db.execute("SELECT count(*)" + _where(view)[0]).fetchone()[0] for view in VIEWS}
    changed = db.execute("SELECT max(coalesce((SELECT max(updated_at) FROM prompts),0),coalesce((SELECT max(updated_at) FROM command_runs),0))").fetchone()[0]
    return {"items": items, "counts": counts, "changed": changed}


def get(db, pid):
    return _view(db.execute(_COLUMNS + _where("all")[0].replace("removed_at IS NULL", "prompts.id=?"), (pid,)).fetchone())


def create(db, page, title=None, tags=(), idea=False):
    page = clean(page)
    text = plain(page)
    if not text:
        raise ValueError("The page is empty")
    now, pid = time.time(), "note:" + uuid.uuid4().hex
    db.execute("INSERT INTO prompts(id,source,original,text,page,title,spoken_at,logged_at,updated_at,tags,projects,idea,idea_set)"
               " VALUES(?,'note',?,?,?,?,?,?,?,?,?,?,?)", (pid, text, text, page, title or None, now, now, now, json.dumps(list(tags)),
                                                       json.dumps(projects_in(text, tags)), int(idea or says_idea(text, tags)), int(idea)))
    return get(db, pid)


def update(db, pid, changes, actor):
    """Edit a page. Its earlier wording is kept, and library entries follow the corrected words."""
    row = db.execute("SELECT * FROM prompts WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise KeyError(pid)
    now, sets = time.time(), {}
    kind, raw = pid.split(":", 1)
    if "title" in changes:
        sets["title"] = re.sub(r"\s+", " ", changes["title"] or "").strip()[:200] or None
    if "page" in changes:
        if changes["page"] is None:  # back to the words as first heard
            sets["page"], text = None, idea_lead(db, row["original"]) or row["original"]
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
    return get(db, pid)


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
         "code", "pre", "hr", "a", "span", "mark", "sub", "sup"}
_VOID = {"br", "hr"}
_BLOCK = {"h1", "h2", "h3", "p", "div", "li", "blockquote", "pre", "ul", "ol", "br", "hr"}
_SKIP = {"script", "style", "iframe", "object", "template", "svg", "math", "head", "title", "noscript", "textarea"}
_STYLES = {"color", "background-color", "font-size", "font-family", "font-weight", "font-style", "text-align",
           "text-decoration", "text-decoration-line", "margin-left"}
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
        kept = ""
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
