"""Every state a page has had, who made it and out of which one: like Git, for paragraphs, list lines and words.

A page's main line is what everybody sees. Whoever saves on top of an older state has made a side line, which is
merged back three ways: what only one side changed is taken, and where both changed the same words, the page keeps the
newest and the other one is kept beside it as an open conflict. Nothing that anybody wrote is ever dropped silently.
"""
import hashlib
import html as markup
import json
import re
import time
from difflib import SequenceMatcher
from functools import lru_cache

SCHEMA = """
CREATE TABLE IF NOT EXISTS page_blocks (prompt_id TEXT NOT NULL, sha TEXT NOT NULL, html TEXT NOT NULL, PRIMARY KEY(prompt_id,sha)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS page_versions (
 id INTEGER PRIMARY KEY AUTOINCREMENT, prompt_id TEXT NOT NULL, main INTEGER NOT NULL, parent INTEGER, other INTEGER, title TEXT, blocks TEXT NOT NULL,
 by TEXT NOT NULL, kind TEXT NOT NULL, note TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS page_versions_page ON page_versions(prompt_id,main,id);
CREATE TABLE IF NOT EXISTS page_proposals (
 id INTEGER PRIMARY KEY AUTOINCREMENT, prompt_id TEXT NOT NULL, version INTEGER NOT NULL, by TEXT NOT NULL, note TEXT NOT NULL, at REAL NOT NULL,
 state TEXT NOT NULL DEFAULT 'open', closed_at REAL);
CREATE TABLE IF NOT EXISTS page_conflicts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, prompt_id TEXT NOT NULL, version INTEGER NOT NULL, base TEXT NOT NULL, mine TEXT NOT NULL, theirs TEXT NOT NULL,
 mine_by TEXT NOT NULL, theirs_by TEXT NOT NULL, at REAL NOT NULL, state TEXT NOT NULL DEFAULT 'open', closed_at REAL);
CREATE INDEX IF NOT EXISTS page_conflicts_page ON page_conflicts(prompt_id,state);
"""
TABLES = ("page_blocks", "page_versions", "page_proposals", "page_conflicts")
_KINDS = {"casual speak": "spoken", "clean up": "ai", "variant": "ai"}

# ---- a page as lines
_TAG = re.compile(r"<(/?)([a-zA-Z0-9]+)[^>]*>")
_VOID = {"br", "img", "hr", "input", "col", "wbr"}
_BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "table", "pre", "blockquote", "hr", "figure"}
_DATA = re.compile(r'src="(data:[^"]{400,})"')
_FRAME = re.compile(r"\s*<(/?)(ul|ol)\b[^>]*>\s*")
_TOKEN = re.compile(r"<[^>]+>|&[^;\s]+;|\s+|[^<\s&]+|&")


def units(page):
    """The page in pieces that belong together: a paragraph, a heading, one line of a list, a table. Joined, they are the page."""
    out, depth, base, start = [], 0, 0, 0

    def cut(to):
        nonlocal start
        piece, start = page[start:to], to
        if piece and not piece.strip() and out:
            out[-1] += piece
        elif piece:
            out.append(piece)
    for m in _TAG.finditer(page):
        closing, tag = bool(m[1]), m[2].lower()
        if tag in _VOID:
            if depth == base and tag in ("br", "hr"):
                cut(m.end())
        elif not closing:
            if depth == base and tag in _BLOCK:
                cut(m.start())
                if tag in ("ul", "ol") and base == 0:
                    base = 1
                    depth += 1
                    cut(m.end())
                    continue
            depth += 1
        else:
            depth -= 1
            if depth < base:  # the end of the list
                cut(m.start())
                base = 0
                cut(m.end())
            elif depth == base and tag in _BLOCK:
                cut(m.end())
    cut(len(page))
    return out


def framed(lines):
    """Lists whole again after lines were put together: every list line in a list, every list opened and closed once."""
    out, tag = [], None

    def shut():
        nonlocal tag
        if tag and _FRAME.fullmatch(out[-1]):
            out.pop()  # nothing in it
        elif tag:
            out.append(f"</{tag}>")
        tag = None
    for u in lines:
        frame = _FRAME.fullmatch(u)
        if frame and frame[1]:
            if tag and not _FRAME.fullmatch(out[-1]):
                out.append(re.sub(r"</(ul|ol)>", f"</{tag}>", u))
                tag = None
            else:
                shut()
        elif frame:
            shut()
            tag = frame[2]
            out.append(u)
        else:
            if re.match(r"<li\b", u):
                if not tag:
                    tag = "ul"
                    out.append("<ul>")
            elif tag and re.match(r"<(p|h[1-6]|div|table|pre|blockquote)\b", u):
                shut()
            out.append(u)
    shut()
    return "".join(out)


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@lru_cache(8192)
def key(unit):
    """What makes two lines the same: not how a browser happened to write them down."""
    unit = re.sub(r'<img\b[^>]*data-file="([0-9a-f]{32})"[^>]*>', r"<img \1>", unit)
    unit = _DATA.sub(lambda m: f'src="block:{_sha(m[1])}"', unit)
    unit = re.sub(r'style="([^"]*)"', lambda m: "style=" + ";".join(sorted(re.sub(r"\s+", "", p) for p in m[1].split(";") if p.strip())), unit)
    return re.sub(r"\s+", " ", unit.replace("\u00a0", " ").replace("&nbsp;", " ")).strip()


def words(unit):
    return re.sub(r"\s+", " ", markup.unescape(re.sub(r"<[^>]+>", " ", unit))).strip()


# ---- merging
def _common(a, b):
    at = {}
    for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        at.update((m.a + n, m.b + n) for n in range(m.size))
    return at


def merge(base, mine, theirs, same=key, fine=True):
    """Three-way merge of lists. Returns the merged list and the conflicts as (base, mine, theirs); where they are, `mine` is in the list."""
    kb, km, kt = ([same(u) for u in side] for side in (base, mine, theirs))
    to_mine, to_theirs = _common(kb, km), _common(kb, kt)
    out, conflicts, i, j, k = [], [], 0, 0, 0
    for n in [*(n for n in range(len(base)) if n in to_mine and n in to_theirs), None]:
        a, b = (len(mine), len(theirs)) if n is None else (to_mine[n], to_theirs[n])
        got, bad = _region(base[i:n], mine[j:a], theirs[k:b], same, fine)
        out += got
        conflicts += bad
        if n is not None:
            out.append(theirs[b] if mine[a] == base[n] else mine[a])
            i, j, k = n + 1, a + 1, b + 1
    return out, conflicts


def _region(b, m, t, same, fine):
    kb, km, kt = ([same(u) for u in side] for side in (b, m, t))
    if km == kt or kt == kb:
        return m, []
    if km == kb:
        return t, []
    if not fine:
        return m, [(b, m, t)]
    if not b:  # both added something here: both stay
        return t + [u for u, k in zip(m, km) if k not in kt or not words(u) and "<img" not in u], []
    n = len(b)
    for one, other, k in ((m, t, kt), (t, m, km)):  # one changed it, the other only added before or after it
        if len(k) > n and k[:n] == kb:
            return one + other[n:], []
        if len(k) > n and k[-n:] == kb:
            return other[:-n] + one, []
    if len(b) == len(m) == len(t):
        out, bad = [], []
        for x, y, z in zip(b, m, t):
            if same(y) in (same(x), same(z)):
                out.append(z)
            elif same(z) == same(x):
                out.append(y)
            elif (both := _in_words(x, y, z)) is not None:
                out.append(both)
            else:
                out.append(y)
                bad.append(([x], [y], [z]))
        return out, bad
    return m, [(b, m, t)]


def _in_words(b, m, t):
    """Both changed the same line, but different words of it."""
    from . import archive
    got, bad = merge(*(_TOKEN.findall(u) for u in (b, m, t)), same=str, fine=False)
    if bad:
        return None
    got = "".join(got)
    return got if key(archive.clean(got)) == key(got) else None


# ---- keeping
def written(row):
    """The page of an entry, also when nobody has edited it yet."""
    if row["page"] is not None:
        return row["page"]
    lines = lambda part: "<br>".join(markup.escape(line, quote=False) for line in part.split("\n"))
    return "".join(f"<p>{lines(part)}</p>" for part in re.split(r"\n{2,}", row["text"] or ""))  # as the window shows it


def _put(db, pid, page):
    def keep(text):
        sha = _sha(text)
        db.execute("INSERT OR IGNORE INTO page_blocks VALUES(?,?,?)", (pid, sha, text))
        return sha
    # A picture is kept once, however often the line around it is written anew.
    shas = [keep(_DATA.sub(lambda m: f'src="block:{keep(m[1])}"', u)) for u in units(page)]
    return json.dumps(shas, separators=(",", ":"))


def _insert(db, pid, main, parent, other, title, page, by, kind, note, at):
    return db.execute("INSERT INTO page_versions(prompt_id,main,parent,other,title,blocks,by,kind,note,at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (pid, int(main), parent, other, title, _put(db, pid, page), by, kind, note, at)).lastrowid


def get(db, pid, vid):
    row = db.execute("SELECT * FROM page_versions WHERE id=? AND prompt_id=?", (vid, pid)).fetchone()
    if row is None:
        raise KeyError(vid)
    return row


def page_of(db, version):
    shas = json.loads(version["blocks"])
    kept = {}
    for n in range(0, len(shas), 500):
        some = shas[n:n + 500]
        kept.update(db.execute("SELECT sha,html FROM page_blocks WHERE prompt_id=? AND sha IN (" + ",".join("?" * len(some)) + ")", (version["prompt_id"], *some)).fetchall())
    def picture(m):
        return 'src="' + db.execute("SELECT html FROM page_blocks WHERE prompt_id=? AND sha=?", (version["prompt_id"], m[1])).fetchone()[0] + '"'
    return re.sub(r'src="block:([0-9a-f]{16})"', picture, "".join(kept[s] for s in shas))


def head(db, pid):
    return db.execute("SELECT * FROM page_versions WHERE prompt_id=? AND main=1 ORDER BY id DESC LIMIT 1", (pid,)).fetchone()


def _row(db, pid):
    row = db.execute("SELECT id,page,text,original,title,updated_at,last_edited_at,last_active_at FROM prompts WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise KeyError(pid)
    return row


def archive_plain(page):
    from . import archive
    return archive.plain(page).strip()


def ensure(db, pid):
    """The newest version, which is what the page says now, also when something changed it without telling."""
    row, last = _row(db, pid), head(db, pid)
    page = written(row)
    if last is None:
        parent, past = None, db.execute("SELECT title,page,text,created_at FROM prompt_revisions WHERE prompt_id=? ORDER BY id", (pid,)).fetchall()
        if (row["original"] or "").strip() and archive_plain(written(past[0] if past else row)) != row["original"].strip():
            parent = _insert(db, pid, True, None, None, None, written({"page": None, "text": row["original"]}), "", "heard", "", min([row["updated_at"], *(o["created_at"] for o in past)]) - .002)
        for old in past:
            parent = _insert(db, pid, True, parent, None, old["title"], written(old), "", "earlier", "", old["created_at"] - .001)
        if parent and page_of(db, get(db, pid, parent)) == page and get(db, pid, parent)["title"] == row["title"]:
            return get(db, pid, parent)
        return get(db, pid, _insert(db, pid, True, parent, None, row["title"], page, "", "first" if parent is None else "earlier", "", row["last_edited_at"] or row["updated_at"]))
    if (last["title"], page_of(db, last)) != (row["title"], page):
        return get(db, pid, _insert(db, pid, True, last["id"], None, row["title"], page, "PineSpeak", "auto", "", row["last_edited_at"] or row["updated_at"]))
    return last


def record(db, pid, actor, by=None, other=None, note="", kind=None):
    """Called once a page was changed."""
    row, last = _row(db, pid), head(db, pid)
    page = written(row)
    if last is not None and (last["title"], page_of(db, last)) == (row["title"], page) and other is None:
        return last["id"]
    kind = kind or _KINDS.get(actor, "merge" if other else "typed")
    by = by if by is not None else {"spoken": "You, spoken", "ai": "PineSpeak's writer"}.get(kind, actor)
    return _insert(db, pid, True, last and last["id"], other, row["title"], page, by, kind, note, row["updated_at"])


def at_time(db, pid, seen):
    """The version somebody had in front of them who last heard of the page at `seen`."""
    return (db.execute("SELECT * FROM page_versions WHERE prompt_id=? AND main=1 AND at<=? ORDER BY id DESC LIMIT 1", (pid, seen + 1e-4)).fetchone()
            or db.execute("SELECT * FROM page_versions WHERE prompt_id=? AND main=1 ORDER BY id LIMIT 1", (pid,)).fetchone())


def line(db, pid, vid):
    return db.execute("SELECT * FROM page_versions WHERE id=? AND prompt_id=?", (vid, pid)).fetchone() if vid else None


def join(db, pid, base, mine, by):
    """Somebody saves `mine`, written on top of `base`, but the page has moved on. Returns the merged page, the side line and the conflicts."""
    now = ensure(db, pid)
    theirs = page_of(db, now)
    out, conflicts = merge(units(page_of(db, base)), units(mine), units(theirs))
    side = _insert(db, pid, False, base["id"], None, now["title"], mine, by, "typed", "", time.time())
    return framed(out), side, conflicts


def add_conflicts(db, pid, version, conflicts, mine_by, theirs_by):
    now = time.time()
    for b, m, t in conflicts:
        db.execute("INSERT INTO page_conflicts(prompt_id,version,base,mine,theirs,mine_by,theirs_by,at) VALUES(?,?,?,?,?,?,?,?)",
                   (pid, version, "".join(b), "".join(m), "".join(t), mine_by, theirs_by, now))


# ---- looking
def light(unit):
    """Without the pictures' own data, which the window fetches where it shows them."""
    return re.sub(r'src="data:[^"]{400,}"', 'src=""', unit)


def _whole(edited, sources):
    """An edited line with its pictures back."""
    full = {m[1]: m[0] for s in sources for m in re.finditer(r'<img\b[^>]*data-file="([0-9a-f]{32})"[^>]*>', s)}
    return re.sub(r'<img\b[^>]*data-file="([0-9a-f]{32})"[^>]*>', lambda m: full.get(m[1], m[0]), edited)


def _pairs(a, b):
    """Which old line became which new one, where a run of lines was replaced."""
    if len(a) == len(b):
        return list(zip(a, b))
    if not a or not b or len(a) * len(b) > 1600:
        return [(u, "") for u in a] + [("", u) for u in b]
    alike = [[SequenceMatcher(None, words(x), words(y), autojunk=False).ratio() if words(x) or words(y) else .6 for y in b] for x in a]
    best = [[0.0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + alike[i][j] if alike[i][j] >= .45 else 0)
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        if alike[i][j] >= .45 and best[i][j] == best[i + 1][j + 1] + alike[i][j]:
            out.append((a[i], b[j]))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            out.append((a[i], ""))
            i += 1
        else:
            out.append(("", b[j]))
            j += 1
    return out + [(u, "") for u in a[i:]] + [("", u) for u in b[j:]]


def differences(a, b):
    """[(True, line, line)] where nothing changed and [(False, old, new)] where it did, in order; one of them is "" when a line came or went."""
    a, b, out = units(a), units(b), []
    for what, i, j, k, m in SequenceMatcher(None, [key(u) for u in a], [key(u) for u in b], autojunk=False).get_opcodes():
        out += [(True, x, y) for x, y in zip(a[i:j], b[k:m])] if what == "equal" else [(False, x, y) for x, y in _pairs(a[i:j], b[k:m])]
    return out


def _pieces(a, b):
    """The words two lines share, and those that differ, each to be chosen by itself: ["same"] or ["old", "new"]."""
    x, y, out = _TOKEN.findall(light(a)), _TOKEN.findall(light(b)), []
    for what, i, j, k, m in SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        old, new = "".join(x[i:j]), "".join(y[k:m])
        if what == "equal" and out and not old.strip() and len(out[-1]) == 2:  # a blank between two changes belongs to them
            out[-1] = [out[-1][0] + old, out[-1][1] + new]
        elif what != "equal" and out and len(out[-1]) == 2:
            out[-1] = [out[-1][0] + old, out[-1][1] + new]
        else:
            out.append([old] if what == "equal" else [old, new])
    return out


def blame(db, pid):
    """{line: (who, when)}: who brought each line of the page in, or changed it last."""
    known = {}
    versions = db.execute("SELECT * FROM page_versions WHERE prompt_id=? AND main=1 ORDER BY id DESC LIMIT 400", (pid,)).fetchall()
    texts = dict(db.execute("SELECT sha,html FROM page_blocks WHERE prompt_id=? AND substr(html,1,5)!='data:'", (pid,)).fetchall())
    for v in reversed(versions):
        side = db.execute("SELECT blocks,by,at FROM page_versions WHERE id=?", (v["other"],)).fetchone() if v["other"] else None
        theirs = {key(texts[s]) for s in json.loads(side["blocks"])} if side else ()
        now = {}
        for s in json.loads(v["blocks"]):
            k = key(texts[s])
            now[k] = known.get(k) or ((side["by"], side["at"]) if k in theirs else (v["by"], v["at"]))
        known = now
    return known


def edit_info(db, pid):
    """Ordered paragraph attribution, retaining separate occurrences of identical paragraphs.

    Reuse the existing version graph. Only equal occurrences carry their attribution forward;
    copying an existing paragraph introduces a fresh occurrence. Moving a paragraph retains its
    edit time. Pure title changes affect the document date but not its unchanged paragraphs.
    """
    latest = ensure(db, pid)
    row = _row(db, pid)
    kept = dict(db.execute("SELECT sha,html FROM page_blocks WHERE prompt_id=?", (pid,)).fetchall())
    past = db.execute("SELECT * FROM page_versions WHERE prompt_id=? AND main=1 ORDER BY id", (pid,)).fetchall()
    previous, attributed = [], []
    for version in past:
        shas = json.loads(version["blocks"])
        current = [key(kept[sha]) for sha in shas]
        slots = [None] * len(current)
        used = set()
        # When a single repeated paragraph is edited, its equal sibling at the same
        # position is the unchanged one; an unconstrained longest subsequence picks
        # the first identical occurrence and would give that sibling the wrong date.
        if len(previous) == len(current):
            for index, text in enumerate(current):
                if previous[index] == text:
                    slots[index] = attributed[index]
                    used.add(index)
        old_indices = [index for index in range(len(previous)) if index not in used]
        new_indices = [index for index in range(len(current)) if slots[index] is None]
        for match in SequenceMatcher(None, [previous[index] for index in old_indices],
                                     [current[index] for index in new_indices], autojunk=False).get_matching_blocks():
            for offset in range(match.size):
                old_index, new_index = old_indices[match.a + offset], new_indices[match.b + offset]
                slots[new_index] = attributed[old_index]
                used.add(old_index)
        # A moved paragraph need not lie on the longest matching subsequence.
        remaining = {}
        for index, text in enumerate(previous):
            if index not in used:
                remaining.setdefault(text, []).append(attributed[index])
        side = get(db, pid, version["other"]) if version["other"] else None
        side_keys = {key(kept[sha]) for sha in json.loads(side["blocks"])} if side else set()
        for index, text in enumerate(current):
            if slots[index] is not None:
                continue
            if remaining.get(text):
                slots[index] = remaining[text].pop(0)
            else:
                origin = side if side and text in side_keys else version
                slots[index] = {"last_edited_at": origin["at"], "by": origin["by"], "version": origin["id"]}
        previous, attributed = current, slots
    # Expanded HTML for the current page keeps editor indices identical to versions.units().
    sections = [{"index": index, "html": light(unit), "text": words(unit), **attributed[index]}
                for index, unit in enumerate(units(page_of(db, latest)))]
    return {"id": pid, "last_edited_at": row["last_edited_at"] or latest["at"], "last_active_at": row["last_active_at"],
            "by": latest["by"], "version": latest["id"], "history_count": len(past), "sections": sections}


def _hidden(diffs):
    """{number: numbers of the lines beside it} for the bare beginning and end of a list, which goes with its lines instead of being asked about."""
    out, run, n = {}, [], 0
    for same, x, y in [*diffs, (True, "", "")]:
        if same:
            shown = [k for k, bare in run if not bare]
            out.update((k, shown) for k, bare in run if bare and shown)
            run = []
        else:
            run.append((n, not (x and y) and bool(_FRAME.fullmatch(x or y))))
            n += 1
    return out


def compare(a, b, who=None, marked=()):
    """Both side by side. Every change has a number; `apply` takes the same numbers."""
    rows, section, n, diffs = [], "", 0, differences(a, b)
    hidden = _hidden(diffs)
    for same, x, y in diffs:
        if re.match(r"<h[1-6]", y or x):
            section = words(y or x)
        if same:
            rows.append({"same": light(y), "section": section})
            continue
        if n in hidden:
            n += 1
            continue
        by = (who or {}).get(key(y or x))
        rows.append({"n": n, "a": light(x), "b": light(y), "section": section, "pieces": _pieces(x, y) if x and y else None,
                     **({"by": by[0], "at": by[1]} if by else {}), **({"conflict": True} if key(y) in marked or not y and key(x) in marked else {})})
        n += 1
    return rows


def apply(a, b, picks, rest="a"):
    """The page with, for every change, the old line, the new one, both, or an edited one. `rest`: for those without a choice."""
    out, n, diffs = [], 0, differences(a, b)
    hidden, taken = _hidden(diffs), lambda k: "b" if (p := picks.get(k) or {"take": rest}).get("html") is not None or p["take"] != "a" else "a"
    if set(picks) - ({*range(sum(not same for same, _, _ in diffs))} - set(hidden)):
        raise ValueError("The page has changed meanwhile. Look at it again")
    for same, x, y in diffs:
        if same:
            out.append(y)
            continue
        pick = picks.get(n) or {"take": rest}
        if n in hidden:  # a list begins as soon as one of its lines is taken, and goes when all of them go
            beside = [taken(k) == "b" for k in hidden[n]]
            pick = {"take": "b" if (all(beside) if x else any(beside)) else "a"}
        n += 1
        if pick.get("html") is not None:
            out += units(_whole(pick["html"], (x, y)))
        else:
            both = [y] if _FRAME.fullmatch(x) and _FRAME.fullmatch(y) else [x, y]  # one list cannot be of two kinds
            out += [u for u in {"a": [x], "b": [y], "both": both}[pick["take"]] if u]
    return framed(out)


def history(db, pid):
    ensure(db, pid)
    rows = db.execute("SELECT id,main,parent,other,title,by,kind,note,at,blocks FROM page_versions WHERE prompt_id=? ORDER BY id DESC LIMIT 1000", (pid,)).fetchall()
    sizes, out = {r["id"]: json.loads(r["blocks"]) for r in rows}, []
    for r in rows:
        before = set(sizes.get(r["parent"], ())) if r["parent"] else set()
        now = set(sizes[r["id"]])
        out.append({**{k: r[k] for k in r.keys() if k != "blocks"}, "main": bool(r["main"]), "added": len(now - before), "gone": len(before - now)})
    return out


# ---- proposals: what an agent, or anybody, suggests without changing the page
def propose(db, pid, page, by, note="", base=None, title=None):
    from . import archive
    now = ensure(db, pid)
    base = get(db, pid, base) if base else now
    page = archive.clean(page)
    if units(page) == units(page_of(db, base)):
        raise ValueError("That is what the page says already")
    side = _insert(db, pid, False, base["id"], None, base["title"], page, by, "proposal", note, time.time())
    made = db.execute("INSERT INTO page_proposals(prompt_id,version,by,note,at) VALUES(?,?,?,?,?)", (pid, side, by, note, time.time())).lastrowid
    _stir(db, pid)
    return made


def _stir(db, pid):
    db.execute("UPDATE prompts SET updated_at=? WHERE id=?", (time.time(), pid))


def proposal(db, pid, number):
    row = db.execute("SELECT * FROM page_proposals WHERE id=? AND prompt_id=?", (number, pid)).fetchone()
    if row is None:
        raise KeyError(number)
    return row


def review(db, pid, number):
    """(the page now, the page with the whole proposal, the lines on which both disagree)"""
    side = get(db, pid, proposal(db, pid, number)["version"])
    now = page_of(db, ensure(db, pid))
    out, bad = merge(units(page_of(db, get(db, pid, side["parent"]))), units(page_of(db, side)), units(now))
    return now, framed(out), {key(u) for _, m, _ in bad for u in m}


def decide(db, pid, number, picks, by, update):
    """Take over what was chosen. What was not decided on stays open, on top of the page as it is then."""
    row = proposal(db, pid, number)
    if row["state"] != "open":
        raise ValueError("This was decided on already")
    now, full, _ = review(db, pid, number)
    diffs = differences(now, full)
    count = sum(not same for same, _, _ in diffs) - len(_hidden(diffs))
    new = apply(now, full, picks)
    if key(new) != key(now):
        update(new, row)
    left = count - len(picks)
    if left:
        rest = apply(now, full, picks, "b")
        last = ensure(db, pid)
        side = _insert(db, pid, False, last["id"], None, last["title"], rest, row["by"], "proposal", row["note"], time.time())
        db.execute("UPDATE page_proposals SET version=? WHERE id=?", (side, number))
    else:
        takes = {"edited" if p.get("html") is not None else p["take"] for p in picks.values()}
        state = "accepted" if takes <= {"b"} else "rejected" if takes == {"a"} else "partly"
        db.execute("UPDATE page_proposals SET state=?,closed_at=? WHERE id=?", (state, time.time(), number))
    _stir(db, pid)
    return left


def open_ones(db, pid):
    return {"proposals": [dict(r) for r in db.execute("SELECT id,by,note,at,state,closed_at FROM page_proposals WHERE prompt_id=? ORDER BY state!='open',id DESC LIMIT 100", (pid,))],
            "conflicts": [{**dict(r), **{k: light(r[k]) for k in ("base", "mine", "theirs")}, "pieces": _pieces(r["theirs"], r["mine"]) if r["mine"] and r["theirs"] else None}
                          for r in db.execute("SELECT id,base,mine,theirs,mine_by,theirs_by,at,state,closed_at FROM page_conflicts WHERE prompt_id=? ORDER BY state!='open',id DESC LIMIT 100", (pid,))]}


def settle(db, pid, number, take, edited, update):
    """End a conflict. `mine` is what the page says; anything else is put where it is, or beside it if that line has changed since."""
    row = db.execute("SELECT * FROM page_conflicts WHERE id=? AND prompt_id=?", (number, pid)).fetchone()
    if row is None:
        raise KeyError(number)
    if row["state"] != "open":
        raise ValueError("This was decided on already")
    mine, theirs = units(row["mine"]), units(row["theirs"])
    if edited is not None or take != "mine":
        now = units(page_of(db, ensure(db, pid)))
        put = units(_whole(edited, (row["mine"], row["theirs"], row["base"]))) if edited is not None else theirs if take == "theirs" else theirs + mine
        keys, want = [key(u) for u in now], [key(u) for u in mine]
        at = next((n for n in range(len(keys) - len(want) + 1) if keys[n:n + len(want)] == want), None) if want else None
        if at is not None:
            now[at:at + len(want)] = put
        else:
            put = units(edited) if edited is not None else theirs
            near = max(range(len(now)), key=lambda n: SequenceMatcher(None, words(now[n]), words(row["mine"] or row["base"]), autojunk=False).ratio(), default=-1)
            now[near + 1:near + 1] = put
        update(framed(units("".join(now))), row)
    db.execute("UPDATE page_conflicts SET state=?,closed_at=? WHERE id=?", ("edited" if edited is not None else take, time.time(), number))
    _stir(db, pid)


def as_page(text):
    """What an agent sends: a page as it is, or plain words with # headings, - lists and empty lines."""
    if re.search(r"<(p|h[1-6]|ul|ol|table|div)\b", text or ""):
        return text
    out, kind = [], None
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        item, title = re.match(r"\s*(?:([-*\u2022])|\d+[.)])\s+(.*)", line), re.match(r"(#{1,3})\s+(.*)", line)
        now = ("ul" if item[1] else "ol") if item else None
        if kind and now != kind:
            out.append(f"</{kind}>")
        if now and now != kind:
            out.append(f"<{now}>")
        kind, safe = now, lambda t: markup.escape(t.strip(), quote=False)
        if item:
            out.append(f"<li>{safe(item[2])}</li>")
        elif title:
            out.append(f"<h{len(title[1])}>{safe(title[2])}</h{len(title[1])}>")
        elif line.strip():
            out.append(f"<p>{safe(line)}</p>")
    return "".join(out) + (f"</{kind}>" if kind else "")
