"""Learns from pages corrected by hand: a word heard wrong is written right from then on.

Only a word that sounds like its replacement counts; other edits are rewriting. A word that is not in the
dictionary ("M-Line" for "inline") is learned at once. A real word ("form" for "from") is right most of the
time, so it is only offered, after the same correction was made on two pages. Removing a learned word also
keeps it from being learned again.
"""
import json
import re
import time
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from .commands import idea_lead

DICTIONARIES = ("/usr/share/dict/american-english", "/usr/share/dict/british-english")
SETTLED, LOOK_BACK, ASK_AFTER, USED_ELSEWHERE = 20, 7 * 86400, 2, 3
_SMALL = {"a", "an", "the", "to", "of", "is", "and", "in", "it", "i", "on", "at"}
_WORD = re.compile(r"\w+(?:['\u2019\-.]\w+)*")


@lru_cache(maxsize=1)
def dictionary():
    known = set()
    for path in DICTIONARIES:
        if Path(path).is_file():
            known |= {w.strip().lower() for w in Path(path).read_text(encoding="utf-8").splitlines()}
    return frozenset(known)


def ordinary(word):
    """Is this a real word? Without a dictionary every word counts as one, so nothing is learned unasked."""
    known, word = dictionary(), word.lower().replace("\u2019", "'")
    if not known or word in known or word.removesuffix("'s") in known:
        return True
    parts = re.split(r"[-.]", word)
    return len(parts) > 1 and all(len(p) > 1 and p in known for p in parts)


def _letters(words):
    return re.sub(r"[\W_]", "", " ".join(words).lower())


def _sound(letters):
    s = letters
    for a, b in (("ph", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("z", "s"), ("x", "ks"), ("y", "i")):
        s = s.replace(a, b)
    s = re.sub(r"(.)\1", r"\1", s)
    return s[:1] + re.sub(r"[aeiou]", "", s[1:])


def alike(a, b):
    a, b = _letters(a), _letters(b)
    if min(len(a), len(b)) < 3:
        return 0
    return max(SequenceMatcher(None, a, b, autojunk=False).ratio(),
               SequenceMatcher(None, _sound(a), _sound(b), autojunk=False).ratio() * .85 if min(len(_sound(a)), len(_sound(b))) > 2 else 0)


def heard_wrong(before, after):
    """[(wrong, right)] for the words in `after` that replace ones that sound like them in `before`."""
    a, b, found = _WORD.findall(before), _WORD.findall(after), []
    match = SequenceMatcher(None, [w.lower() for w in a], [w.lower() for w in b], autojunk=False)
    blocks = match.get_opcodes()
    if not a or sum(j - i for op, i, j, _, _ in blocks if op == "equal") < len(a) * .4:
        return []  # written anew
    for op, i, j, k, m in blocks:
        if op == "equal":  # "pine speak" is not equal to "PineSpeak", but "tailscale" to "TailScale" only differs in capitals
            found += [(x, y) for x, y in zip(a[i:j], b[k:m]) if x != y and re.search(r"\w[A-Z]", y) and not y.isupper()]
        if op != "replace" or j - i > 3 or m - k > 3:
            continue
        wrong, right = a[i:j], b[k:m]
        while len(right) > 1 and right[-1].lower() in _SMALL and right[-1].lower() not in [w.lower() for w in wrong] and alike(wrong, right[:-1]) >= .6:
            right = right[:-1]
        while len(right) > 1 and right[0].lower() in _SMALL and right[0].lower() not in [w.lower() for w in wrong] and alike(wrong, right[1:]) >= .6:
            right = right[1:]
        while len(wrong) > 1 and wrong[0] == right[0]:
            wrong, right = wrong[1:], right[1:] or right
        if not re.search(r"\d", " ".join(wrong + right)) and alike(wrong, right) >= .6:
            found.append((" ".join(wrong), " ".join(right)))
    return [(w, r) for w, r in dict.fromkeys(found) if len(w) <= 80 and len(r) <= 80]


def _state(db):
    row = db.execute("SELECT value FROM library_metadata WHERE key='learned_words'").fetchone()
    return json.loads(row["value"]) if row else {"refused": [], "maybe": [], "auto": []}


def _keep(db, state):
    for key, most in (("refused", 1000), ("maybe", 300), ("auto", 1000)):
        state[key] = state[key][-most:]
    db.execute("INSERT INTO library_metadata(key,value) VALUES('learned_words',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(state),))


def _same(item, wrong, right):
    return item["wrong"].lower() == wrong.lower() and item["right"].lower() == right.lower()


def settle(store, wrong, right, refused):
    """Someone said yes or no to a correction: do not offer it again, and learn or never learn it."""
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        state = _state(db)
        for key in ("maybe", "refused"):
            state[key] = [x for x in state[key] if not _same(x, wrong, right)]
        if refused:
            state["refused"].append({"wrong": wrong, "right": right})
        _keep(db, state)


def maybe(store):
    with store.connection() as db:
        return [{"wrong": x["wrong"], "right": x["right"], "pages": len(x["pages"])} for x in reversed(_state(db)["maybe"])]


def _sure(db, wrong, right, rules):
    if any(r["right"].lower() == wrong.lower() for r in rules):
        return False  # a word already corrected to this: it is a real one here
    words = wrong.split()
    joined = _letters([wrong]) == _letters([right])
    if all(ordinary(w) for w in words) and not (joined and len(words) > 1 and not all(ordinary(w) for w in right.split())):
        return False
    find = re.compile(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", 0 if joined else re.I)
    # A name used in several other places is meant, not misheard.
    return joined or sum(bool(find.search(r["text"])) for r in db.execute("SELECT text FROM prompts WHERE removed_at IS NULL")) < USED_ELSEWHERE


def learn(store, pid=None):
    """Look at pages corrected since the last time. `pid` is done with now; others once they have been left alone."""
    learned, now = [], time.time()
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        state, rules = _state(db), store._read_vocab(db)
        rows = db.execute("SELECT id,original,text FROM prompts WHERE source!='note' AND board=0 AND removed_at IS NULL AND text!=original "
                          "AND learned_for IS NOT text AND (id=? OR updated_at BETWEEN ? AND ?)", (pid, now - LOOK_BACK, now - SETTLED)).fetchall()
        asked = []
        for row in rows:
            db.execute("UPDATE prompts SET learned_for=text WHERE id=?", (row["id"],))
            before = store.apply_vocabulary(idea_lead(db, row["original"]) or row["original"], rules + learned)
            for wrong, right in heard_wrong(before, row["text"]):
                if any(_same(x, wrong, right) for x in state["refused"] + learned):
                    continue
                half = next((x for x in state["auto"] if x["page"] == row["id"] and x["right"].lower() == wrong.lower()), None)
                if half:  # the page was still being typed when it was learned
                    wrong, half["right"] = half["wrong"], right
                    learned.append({"wrong": wrong, "right": right})
                    continue
                if _sure(db, wrong, right, rules):
                    learned.append({"wrong": wrong, "right": right})
                    state["auto"].append({"wrong": wrong, "right": right, "page": row["id"]})
                    continue
                if wrong.lower() == right.lower() or (all(ordinary(w) for w in wrong.split()) and (
                        wrong.lower().startswith(right.lower()) or right.lower().startswith(wrong.lower()))):
                    continue  # "wants" to "want" is grammar
                item = next((x for x in state["maybe"] if _same(x, wrong, right)), None)
                if item is None:
                    item = {"wrong": wrong, "right": right, "pages": []}
                    state["maybe"].append(item)
                if row["id"] not in item["pages"]:
                    item["pages"].append(row["id"])
                    if len(item["pages"]) == ASK_AFTER:
                        asked.append({"wrong": wrong, "right": right})
        if rows:
            _keep(db, state)
    for item in learned:
        store.add_vocabulary_correction(item["wrong"], item["right"], update_history=False, actor="learned")
    return {"learned": learned, "ask": asked}
