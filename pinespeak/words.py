"""Words that were heard wrong: what they should be, what they mean, and the product they stand for.

The replacing itself is the library's (store.add_vocabulary_correction), shared with Clipboard History.
This adds pages edited in the notebook, titles, and the product and meaning of a word.
"""
import html
import json
import re
import time

from . import archive, learning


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
             "meaning": known.get(rule["right"].lower(), {}).get("meaning", "")} for rule in rules]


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


def correct(store, wrong, right, everywhere=True, pid=None, product=None, meaning="", actor="user"):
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
        archive.know_word(db, right, product, store._clean_vocab_term(meaning)[:80], now)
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
