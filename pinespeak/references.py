"""Which Quick Board entries a page talks about, worked out from the words each entry goes by.

Nothing is stored about a match, so changing an entry's words or the settings corrects every page at once.
Only what a person decided is kept: words added or taken off, and entries put on or taken off a page.
"""
import json
import re

SCHEMA = """
CREATE TABLE IF NOT EXISTS board_words (page TEXT PRIMARY KEY, added TEXT NOT NULL, off TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS board_choices (page TEXT NOT NULL, entry TEXT NOT NULL, shown INTEGER NOT NULL, PRIMARY KEY(page,entry));
CREATE TABLE IF NOT EXISTS board_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
LEVELS = ("exact", "balanced", "loose")
NEAR = 12  # words of a longer name count together when said this close to each other
_PLAIN = set("""about after again also another around back because been before being below both came come could does done down each even every file files
folder final first from gets give goes good have here image images into just know last like list look made make many more most much music need next notes note
only open other over page part photo picture pictures play playlist please recording really right same screenshot sent should show some something song sound
still stuff such sure take than thank that them then there these they thing things this those through time track under untitled update used using version
video videos want week well were what when where which while will with work would year your copy test data item items https http www download downloads
document documents project setup install installer""".split())


def tokens(text):
    """Words in lower case, with fileNames_likeThis2 taken apart and plurals levelled."""
    text = re.sub(r"(?<=[a-z\u00df-\u00ff])(?=[A-Z])|(?<=[^\W\d_])(?=\d)|(?<=\d)(?=[^\W\d_])", " ", text)
    return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in re.findall(r"[^\W_]+", text.lower())]


def _telling(word):
    return len(word) >= 4 and not word.isdigit() and word not in _PLAIN and word + "s" not in _PLAIN


def settings(db):
    kept = {r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM board_settings")}
    return {"level": kept.get("level", "balanced"), "ignore": kept.get("ignore", [])}


def save_settings(db, level, ignore):
    for key, value in (("level", level), ("ignore", _clean(ignore))):
        db.execute("INSERT OR REPLACE INTO board_settings VALUES(?,?)", (key, json.dumps(value)))
    return settings(db)


def _clean(words):
    return list({" ".join(tokens(w)): None for w in words if tokens(w)})


def entries(db):
    """Every Quick Board entry with the names it goes by."""
    own = {r["page"]: r for r in db.execute("SELECT * FROM board_words")}
    files = {}
    for r in db.execute("SELECT page,name,top FROM prompt_files ORDER BY rowid"):
        # A folder goes by its own name; naming every file in it would match almost anything.
        files.setdefault(r["page"], {})[r["top"] or (r["name"].rpartition(".")[0] or r["name"])] = None
    found = []
    for r in db.execute("SELECT id,title,auto_title,text,tags FROM prompts WHERE board=1 AND removed_at IS NULL ORDER BY seq"):
        names = dict(files.get(r["id"], {}))
        title = r["title"] or r["auto_title"] or ""
        if title and not any(title == n or title.rpartition(".")[0] == n for n in names):
            names = {re.sub(r"\.\w{1,5}$", "", title.split("/")[0]) if "/" in title else title: None, **names}
        for tag in json.loads(r["tags"]):
            names[tag] = None
        mine = own.get(r["id"])
        found.append({"id": r["id"], "title": title or r["text"][:60], "names": list(names),
                      "added": json.loads(mine["added"]) if mine else [], "off": json.loads(mine["off"]) if mine else []})
    return found


def _places(said, phrase):
    """Where a phrase was said. "DocBox", "Doc Box" and "docbox" are the same."""
    whole, found = "".join(phrase), []
    for start in range(len(said)):
        so_far, at = "", start
        while at < len(said) and len(so_far) < len(whole) and whole.startswith(so_far):
            so_far, at = so_far + said[at], at + 1
        if so_far == whole:
            found.append(start)
    return found if whole else []


def _near(places):
    """Two different words of the name, close together."""
    spots = sorted((at, word) for word, found in places.items() for at in found)
    return any(a[1] != b[1] and b[0] - a[0] <= NEAR for a, b in zip(spots, spots[1:]))


def match(entry, said, level, ignore, rare):
    """The words that tie this entry to what was said, or an empty list."""
    off, found = set(entry["off"]) | set(ignore), {}
    for phrase in entry["added"]:
        if _places(said, tokens(phrase)):
            found[phrase] = None
    for name in entry["names"]:
        whole = tokens(name)
        single = dict.fromkeys(w for w in whole if _telling(w) and w not in off)
        # A name run together, such as DocBox, says as much as two words do.
        joined = [parts for word in re.findall(r"[^\W_]+", name) if len(parts := [p for p in tokens(word) if not p.isdigit()]) > 1
                  and len("".join(parts)) > 4 and " ".join(parts) not in off and not all(p in _PLAIN for p in parts)]
        if not single and not joined or " ".join(whole) in off:
            continue
        if len(whole) > 1 and _places(said, whole):
            found[" ".join(whole)] = None
            continue
        places = {w: p for w in single if (p := _places(said, [w]))}
        if level == "exact":
            found.update(dict.fromkeys(places if len(whole) == 1 else ()))
            continue
        found.update(dict.fromkeys(" ".join(parts) for parts in joined if _places(said, parts) and rare(" ".join(parts))))
        if level == "balanced" and len(single) > 1:
            found.update(dict.fromkeys(places if _near(places) else ()))
        else:
            found.update(dict.fromkeys(w for w in places if rare(w)))
    typed = {" ".join(tokens(w)): w for w in entry["added"]}
    return list(dict.fromkeys(typed.get(w, w) for w in found))


def _rarity(db):
    """A single word only points at an entry when it is not in everything that is said."""
    total, known = db.execute("SELECT count(*) FROM prompts WHERE board=0").fetchone()[0], {}

    def rare(word):
        if word not in known:
            known[word] = db.execute("SELECT count(*) FROM prompts WHERE board=0 AND (text LIKE ? OR text LIKE ?)", ("%" + word + "%", "%" + word.replace(" ", "") + "%")).fetchone()[0]
        return known[word] <= max(5, total * .04)
    return rare


def _choices(db, column, value):
    other = "entry" if column == "page" else "page"
    return {r[other]: bool(r["shown"]) for r in db.execute(f"SELECT * FROM board_choices WHERE {column}=?", (value,))}


def of_page(db, pid):
    row = db.execute("SELECT text,board FROM prompts WHERE id=?", (pid,)).fetchone()
    if row is None:
        raise KeyError(pid)
    how, rare, said, chosen = settings(db), _rarity(db), tokens(row["text"]), _choices(db, "page", pid)
    everything = entries(db)
    refs = []
    for entry in everything:
        if entry["id"] == pid or chosen.get(entry["id"]) is False:
            continue
        words = match(entry, said, how["level"], how["ignore"], rare)
        if words or chosen.get(entry["id"]):
            refs.append({"id": entry["id"], "title": entry["title"], "words": words, "by_hand": bool(chosen.get(entry["id"]))})
    answer = {"refs": refs, "hidden": [{"id": e["id"], "title": e["title"]} for e in everything if chosen.get(e["id"]) is False]}
    if row["board"]:
        me = next((e for e in everything if e["id"] == pid), None)
        if me:
            auto = {w: None for name in me["names"] for w in (" ".join(tokens(name)), *(" ".join(p for p in tokens(word) if not p.isdigit()) for word in re.findall(r"[^\W_]+", name)), *tokens(name)) if w and any(map(_telling, w.split()))}
            answer["words"] = {"auto": [w for w in auto if w not in me["off"]], "added": me["added"], "off": me["off"]}
            answer["said_in"] = _said_in(db, me, how, rare)
    return answer


def _said_in(db, entry, how, rare, limit=50):
    chosen, found = _choices(db, "entry", entry["id"]), []
    for r in db.execute("SELECT id,title,auto_title,text,spoken_at FROM prompts WHERE removed_at IS NULL AND id!=? ORDER BY spoken_at DESC", (entry["id"],)):
        if chosen.get(r["id"]) is False:
            continue
        words = match(entry, tokens(r["text"]), how["level"], how["ignore"], rare)
        if words or chosen.get(r["id"]):
            found.append({"id": r["id"], "title": r["title"] or r["auto_title"] or r["text"][:60], "at": r["spoken_at"], "words": words})
            if len(found) == limit:
                break
    return found


def choose(db, page, entry, shown):
    """Put an entry on a page or take it off by hand; None goes back to matching by words."""
    if not db.execute("SELECT 1 FROM prompts WHERE id=?", (page,)).fetchone() or not db.execute("SELECT 1 FROM prompts WHERE id=? AND board=1", (entry,)).fetchone():
        raise KeyError(entry)
    db.execute("DELETE FROM board_choices WHERE page=? AND entry=?", (page, entry))
    if shown is not None:
        db.execute("INSERT INTO board_choices VALUES(?,?,?)", (page, entry, int(shown)))


def change_words(db, entry, add=(), drop=(), restore=()):
    """Words this entry goes by: `add` new ones, `drop` any of them, `restore` ones dropped before."""
    if not db.execute("SELECT 1 FROM prompts WHERE id=? AND board=1", (entry,)).fetchone():
        raise KeyError(entry)
    row = db.execute("SELECT * FROM board_words WHERE page=?", (entry,)).fetchone()
    added, off = (json.loads(row["added"]), json.loads(row["off"])) if row else ([], [])
    key = lambda w: " ".join(tokens(w))
    # Added words are kept, and shown, the way they were typed.
    add, drop, restore = {key(w): " ".join(w.split()) for w in add if key(w)}, _clean(drop), _clean(restore)
    had = [key(w) for w in added]
    off = [w for w in off if w not in add and w not in restore] + [w for w in drop if w not in had and w not in off]
    added = [w for w in added if key(w) not in drop] + [w for k, w in add.items() if k not in had]
    db.execute("INSERT OR REPLACE INTO board_words VALUES(?,?,?)", (entry, json.dumps(added), json.dumps(off)))


def forget_page(db, pid):
    db.execute("DELETE FROM board_words WHERE page=?", (pid,))
    db.execute("DELETE FROM board_choices WHERE page=? OR entry=?", (pid, pid))
