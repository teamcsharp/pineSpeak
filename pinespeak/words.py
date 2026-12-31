"""Words that were heard wrong: what they should be, what they mean, and the product they stand for.

The replacing itself is the library's (store.add_vocabulary_correction), shared with Clipboard History.
This adds pages edited in the notebook, titles, and the product and meaning of a word.
"""
import html
import json
import re
import time

from . import archive, learning, names


def _term(word):
    return re.compile((r"(?<!\w)" if re.match(r"\w", word[0]) else "") + re.escape(word) + (r"(?!\w)" if re.match(r"\w", word[-1]) else ""), re.I)


def in_page(page, fix):
    """Correct a page's words, never its tags or the pictures in them."""
    return "".join(part if part.startswith("<") else html.escape(fix(html.unescape(part)), quote=False) if fix(html.unescape(part)) != html.unescape(part) else part
                   for part in re.split(r"(<[^>]*>)", page))


def listing(store):
    with store.connection() as db:
        rules, known = store._read_vocab(db), {k["word"].lower(): k for k in archive.known_words(db)}
    return [{**rule, "product": known.get(rule["right"].lower(), {}).get("product"),
             "person": known.get(rule["right"].lower(), {}).get("person"), "meaning": known.get(rule["right"].lower(), {}).get("meaning", "")} for rule in rules]


def count(store, word):
    """How many pages have this word."""
    word = store._clean_vocab_term(word)
    if not word:
        return 0
    find = _term(word)
    with store.connection() as db:
        return sum(any(value and find.search(value) for value in row) for row in db.execute("SELECT text,coalesce(title,auto_title) FROM prompts"))


def _shown(db):
    return {r["id"]: tuple(r)[1:] for r in db.execute("SELECT id,text,title,auto_title,projects FROM prompts")}


def correct(store, wrong, right, everywhere=True, pid=None, product=None, meaning="", actor="user", person=None):
    """Correct a word here or everywhere, and from now on. Returns how many pages changed."""
    wrong, right = store._clean_vocab_term(wrong), store._clean_vocab_term(right)
    if not wrong or not right:
        raise ValueError("Type the word as it was heard, and as it should be")
    if product and product not in {p["id"] for p in archive.projects()}:
        raise ValueError("Unknown product")
    with store.connection() as db:
        before = _shown(db)
    if wrong != right:
        entry = pid if pid and not everywhere and not pid.startswith("note:") else None
        try:
            store.add_vocabulary_correction(wrong, right, history_id=entry, update_history=everywhere, actor=actor)
            learning.settle(store, wrong, right, False)
        except KeyError:
            pass  # the library entry is in the trash; its page is corrected below
    fix = lambda text: store.apply_vocabulary(text, [{"wrong": wrong, "right": right}])
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        for row in db.execute("SELECT id,text,page,title,auto_title FROM prompts" + ("" if everywhere else " WHERE id=?"), () if everywhere else (pid,)).fetchall():
            if row["page"] is not None:
                page = in_page(row["page"], fix)
                if page != row["page"]:
                    archive.update(db, row["id"], {"page": page}, actor)
            elif fix(row["text"]) != row["text"]:  # its library entry is gone
                db.execute("UPDATE prompts SET text=?,updated_at=? WHERE id=?", (fix(row["text"]), now, row["id"]))
            titles = [fix(row[k]) for k in ("title", "auto_title")]
            if titles != [row["title"], row["auto_title"]]:
                db.execute("UPDATE prompts SET title=?,auto_title=?,updated_at=? WHERE id=?", (*titles, now, row["id"]))
        archive.know_word(db, right, product, store._clean_vocab_term(meaning)[:80], now, person)
    with store.connection() as db:
        after = _shown(db)
    return sum(before.get(i) != value for i, value in after.items())


def forget(store, wrong):
    """Stop correcting a word. Pages already corrected keep the right one."""
    right = next((r["right"] for r in store.get_vocabulary() if r["wrong"].lower() == store._clean_vocab_term(wrong).lower()), None)
    rules = store.delete_vocabulary_correction(wrong)["rules"]
    if right:
        learning.settle(store, wrong, right, True)
    if right and right.lower() not in {r["right"].lower() for r in rules}:
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            archive.know_word(db, right, None, "", time.time())


def spell_all(store, keep=False, actor="names"):
    """Write the products' names right in every earlier dictation; notes typed by hand and PineShare are left alone.

    Everything known about an entry stays: idea, reminder, project, place, and its words as first heard. Returns
    {"entries", "pages", "titles", "changes": {(before, after): times}}; without `keep` nothing is written.
    """
    entries = pages = titles = 0
    changes, now = {}, time.time()
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        rules = store._read_vocab(db)

        fix = lambda text: names.right(text, rules)

        for row in db.execute("SELECT * FROM prompts WHERE source NOT IN ('note','stagefright') AND board=0").fetchall():
            pid, (kind, raw) = row["id"], row["id"].split(":", 1)
            sets, page = {}, row["page"] and in_page(row["page"], fix)
            for pair in names.changes(row["text"], rules):
                changes[pair] = changes.get(pair, 0) + 1
            for name in ("title", "auto_title"):
                if fix(row[name]) != row[name]:
                    sets[name] = fix(row[name])
            titles += bool(sets)
            if page != row["page"]:
                pages += 1
                if keep:
                    archive.update(db, pid, {"page": page}, actor)
            elif row["page"] is None and fix(row["text"]) != row["text"]:
                entries += 1
                sets.update(text=fix(row["text"]), library_text=fix(row["library_text"]))
                if row["titled_for"] == row["text"]:  # it has its title already
                    sets["titled_for"] = sets["text"]
                if not row["projects_set"]:
                    sets["projects"] = json.dumps(archive.projects_in(sets["text"], json.loads(row["tags"])))
                if keep and kind == "capture":
                    old = db.execute("SELECT text,segments FROM capture_history WHERE id=?", (raw,)).fetchone()
                    if old:
                        parts = json.loads(old["segments"] or "{}")
                        db.execute("UPDATE capture_history SET text=?,segments=? WHERE id=?",
                                   (fix(old["text"]), json.dumps({k: fix(v) for k, v in parts.items()}), raw))
                elif keep and kind == "recording":
                    old = db.execute("SELECT machine_text,edited_text FROM recordings WHERE id=? AND trashed_at IS NULL", (raw,)).fetchone()
                    heard = old and (old["edited_text"] if old["edited_text"] is not None else old["machine_text"])
                    if heard and fix(heard) != heard:
                        db.execute("INSERT INTO revisions(recording_id,machine_text,edited_text,actor,created_at) VALUES(?,?,?,?,?)", (raw, old["machine_text"], old["edited_text"], actor, now))
                        db.execute("UPDATE recordings SET edited_text=?,version=version+1 WHERE id=?", (fix(heard), raw))
            if keep and row["learned_for"] is not None and row["learned_for"] == row["text"]:  # these are no corrections by hand
                db.execute("UPDATE prompts SET learned_for=? WHERE id=?", (fix(row["text"]), pid))
            if keep and sets:
                sets["updated_at"] = now
                db.execute("UPDATE prompts SET " + ",".join(k + "=?" for k in sets) + " WHERE id=?", [*sets.values(), pid])
    return {"entries": entries, "pages": pages, "titles": titles, "changes": changes}
