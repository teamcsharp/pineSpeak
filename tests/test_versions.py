"""Versions of a page: who wrote what, merging what was written at the same time, and deciding on every change."""
import random
import time

import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, versions as v
from pinespeak.api import BASE, create_app
from test_service import auth, config  # noqa: F401 (config is a fixture)

WRITER, READER = auth("write-test-token"), auth("read-test-token")
P = lambda *lines: "".join(f"<p>{x}</p>" for x in lines)


def merged(base, mine, theirs):
    out, bad = v.merge(v.units(base), v.units(mine), v.units(theirs))
    return "".join(out), [tuple("".join(s) for s in c) for c in bad]


def test_a_page_falls_into_its_lines_and_back():
    page = '<h1>Title</h1><p>One <b>two</b></p><ul><li>a</li>\n<li>b<ul><li>deep</li></ul></li></ul>loose <i>words</i><br><table><tbody><tr><td><p>x</p></td></tr></tbody></table><p><br></p><p>end</p>'
    got = v.units(page)
    assert "".join(got) == page and [v.words(u) for u in got] == ["Title", "One two", "", "a", "b deep", "", "loose words", "x", "", "end"]
    assert v.key('<p style="color: red; font-size:11px">a  b</p>') == v.key('<p style="font-size: 11px;color:red">a b</p>')


def test_what_only_one_side_changed_is_taken():
    base = P("one", "two", "three", "four")
    assert merged(base, P("ONE", "two", "three", "four"), P("one", "two", "three", "FOUR", "five")) == (P("ONE", "two", "three", "FOUR", "five"), [])
    assert merged(base, P("one", "three", "four"), P("one", "two", "three", "more", "four")) == (P("one", "three", "more", "four"), [])
    assert merged(base, base, P("x")) == (P("x"), []) and merged(base, P("x"), P("x")) == (P("x"), [])
    # Both add something at the same place: both are there.
    assert merged(base, base + P("mine"), base + P("theirs")) == (base + P("theirs", "mine"), [])
    assert merged(P("one"), P("one!", "new"), P("zero", "one")) == (P("zero", "one!", "new"), [])
    items = "<ul><li>a</li><li>b</li><li>c</li></ul>"
    assert merged(items, items.replace("a<", "A<"), items.replace("c<", "C<")) == ("<ul><li>A</li><li>b</li><li>C</li></ul>", [])


def test_the_same_line_is_merged_by_its_words_and_otherwise_kept_twice():
    base = P("The red car drives very fast today")
    assert merged(base, P("The blue car drives very fast today"), P("The red car drives very slowly today")) == (P("The blue car drives very slowly today"), [])
    assert merged(base, P("The <b>red</b> car drives very fast today"), P("The red car drives very fast tomorrow"))[0] == P("The <b>red</b> car drives very fast tomorrow")
    mine, theirs = P("The blue car drives very fast today"), P("The green car drives very fast today")
    assert merged(base, mine, theirs) == (mine, [(base, mine, theirs)])
    assert merged(base, "", theirs) == ("", [(base, "", theirs)])  # taken away here, changed there


def test_nothing_anybody_wrote_is_ever_lost():
    """Every word that is new on either side is on the page afterwards, or in a conflict."""
    rnd = random.Random(7)
    for turn in range(3000):
        n, fresh = rnd.randrange(1, 7), iter(range(10 ** 6))
        base = [[f"w{turn}_{i}_{j}" for j in range(rnd.randrange(1, 6))] for i in range(n)]

        def edit(side):
            out = [list(line) for line in base]
            for _ in range(rnd.randrange(1, 5)):
                what, at = rnd.random(), rnd.randrange(len(out)) if out else 0
                word = f"{side}{next(fresh)}"
                if what < .3 or not out:
                    out.insert(at, [word])
                elif what < .45:
                    out.pop(at)
                elif what < .75:
                    out[at][rnd.randrange(len(out[at]))] = word
                else:
                    out[at].insert(rnd.randrange(len(out[at]) + 1), word)
            return out
        mine, theirs = edit("m"), edit("t")
        html = lambda lines: P(*(" ".join(x) for x in lines))
        page, bad = merged(html(base), html(mine), html(theirs))
        kept = set(v.words(page + "".join(s for c in bad for s in c)).split())
        for side in (mine, theirs):
            assert {w for x in side for w in x if w[0] in "mt"} <= kept, (base, mine, theirs, page, bad)


def test_every_change_can_be_taken_left_or_edited():
    a, b = P("one", "two words here", "three") + "<h2>Part</h2>" + P("four"), P("one", "two other here", "three", "new") + "<h2>Part</h2>"
    rows = [r for r in v.compare(a, b) if "n" in r]
    assert [(v.words(r["a"]), v.words(r["b"]), r["section"]) for r in rows] == [("two words here", "two other here", ""), ("", "new", ""), ("four", "", "Part")]
    assert rows[0]["pieces"] == [["<p>two "], ["words", "other"], [" here</p>"]]
    assert v.apply(a, b, {}) == a and v.apply(a, b, {}, "b") == b
    assert v.apply(a, b, {0: {"take": "b"}, 2: {"take": "a"}}) == P("one", "two other here", "three") + "<h2>Part</h2>" + P("four")
    assert v.apply(a, b, {0: {"take": "both"}, 1: {"html": "<p>edited</p>"}}).startswith(P("one", "two words here", "two other here", "three", "edited"))
    with pytest.raises(ValueError):
        v.apply(a, b, {9: {"take": "a"}})
    pic = '<p><img src="data:image/png;base64,' + "A" * 900 + '" data-file="' + "a" * 32 + '" alt="x"></p>'
    row = next(r for r in v.compare("", pic) if "n" in r)
    assert len(row["b"]) < 200 and v.apply("", pic, {0: {"html": row["b"]}}) == pic  # the picture itself is never sent back and forth


@pytest.fixture
def web(config):  # noqa: F811
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as c:
        yield c


class Book:
    def __init__(self, web):
        self.web = web
        made = web.post(BASE + "/notebook/pages?pc=Desk", json={"page": P("one", "two", "three")}, headers=WRITER).json()
        self.pid, self.first = made["id"], made["updated_at"]

    def url(self, more=""):
        return BASE + "/notebook/pages/" + self.pid + more

    def save(self, page, seen, pc="Desk", status=200):
        time.sleep(.003)
        got = self.web.post(self.url("?pc=" + pc), json={"page": page, "seen": seen}, headers=WRITER)
        assert got.status_code == status, got.text
        return got.json()

    def post(self, more, status=200, **body):
        got = self.web.post(self.url(more), json=body, headers=WRITER)
        assert got.status_code == status, got.text
        return got.json()

    def get(self, more="", **params):
        return self.web.get(self.url(more), params=params, headers=READER).json()


def test_two_computers_at_once_and_the_history_of_it(web):
    book = Book(web)
    desk = book.save(P("one, desk", "two", "three"), book.first)
    assert "merged" not in desk
    mac = book.save(P("one", "two", "three", "four, Mac"), book.first, "Mac")
    assert mac["merged"] and mac["page"] == P("one, desk", "two", "three", "four, Mac") and mac["conflicts"] == 0
    past = book.get("/history")
    assert [(i["by"], i["kind"], i["main"]) for i in past["items"]] == [("Mac", "merge", True), ("Mac", "typed", False), ("Desk", "typed", True), ("", "first", True)]
    assert past["items"][0]["other"] == past["items"][1]["id"] and past["items"][1]["parent"] == past["items"][3]["id"]
    # Who wrote which line.
    rows = book.get("/compare", one=past["items"][3]["id"], two="now")["rows"]
    assert [(r["by"], r["b"]) for r in rows if "n" in r] == [("Desk", "<p>one, desk</p>"), ("Mac", "<p>four, Mac</p>")]
    # The same words: the page has the newest, the other is a conflict.
    book.save(P("one, desk", "two A", "three", "four, Mac"), mac["updated_at"])
    clash = book.save(P("one, desk", "two B", "three", "four, Mac"), mac["updated_at"], "Mac")
    assert clash["conflicts"] == 1 and "two B" in clash["page"]
    c = book.get("/history")["conflicts"][0]
    assert (c["mine"], c["theirs"], c["mine_by"], c["theirs_by"], c["state"]) == (P("two B"), P("two A"), "Mac", "Desk", "open")
    both = book.post("/settle", conflict=c["id"], take="both")
    assert both["conflicts"] == 0 and both["page"] == P("one, desk", "two A", "two B", "three", "four, Mac")
    book.post("/settle", conflict=c["id"], take="mine", status=409)
    # Back to the first state, and only one line of it.
    first, now = past["items"][3]["id"], book.get("/history")["items"][0]["id"]
    book.post("/compose", two=str(first), head=now - 1, rest="b", status=409)
    assert book.post("/compose", two=str(first), head=now, rest="b")["page"] == P("one", "two", "three")
    items = book.get("/history")["items"]
    assert items[0]["kind"] == "restored" and items[1]["id"] == now  # nothing is taken out of the history
    assert book.post("/compose", two=str(now), head=items[0]["id"], picks=[{"n": 0, "take": "b"}])["page"] == P("one, desk", "two", "three")


def test_going_on_typing_before_the_other_changes_were_shown(web):
    book = Book(web)
    book.save(P("one", "two desk", "three"), book.first)
    clash = book.save(P("one", "two mac", "three"), book.first, "Mac")
    assert clash["conflicts"] == 1
    again = web.post(book.url(f"?pc=Mac&on={clash['merged']}"), json={"page": P("one", "two mac typing", "three"), "seen": book.first}, headers=WRITER).json()
    assert again["conflicts"] == 1 and again["page"] == P("one", "two mac typing", "three")  # not in conflict with itself


def test_lists_stay_whole_whatever_is_taken_and_a_picture_is_kept_once(web):
    rnd, pic = random.Random(3), "data:image/png;base64," + "A" * 5000
    for _ in range(600):
        def side():
            return "".join(rnd.choice(["<p>%s</p>", "<ul><li>%s</li></ul>", "<ol><li>%s</li><li>x</li></ol>", "<h2>%s</h2>"]) % rnd.randrange(6) for _ in range(rnd.randrange(1, 6)))
        a, b = side(), side()
        shown = [r["n"] for r in v.compare(a, b) if "n" in r]
        got = v.apply(a, b, {n: {"take": rnd.choice(["a", "b", "both"])} for n in shown})
        assert archive.clean(got) == got and v.framed(v.units(got)) == got and v.apply(a, b, {}) == a and v.apply(a, b, {}, "b") == b, (a, b, got)
    book = Book(web)
    img = f'<img src="{pic}" alt="x">'
    now = book.save(P("one " + img), book.first)
    now = book.save(P("one two " + img), now["updated_at"])
    assert now["page"] == P("one two " + img)
    with web.app.state.store.connection() as db:
        assert db.execute("SELECT count(*) FROM page_blocks WHERE length(html)>4000").fetchone()[0] == 1
        assert v.page_of(db, v.head(db, book.pid)) == now["page"]


def test_an_agent_proposes_and_nothing_changes_until_it_is_decided(web):
    book = Book(web)
    head = book.get("/history")["items"][0]["id"]
    number = book.post("/propose", page="one better\n\ntwo\n\nthree\n\n- a\n- b", by="Claude", note="Clearer", base=head)["proposal"]
    assert book.get()["proposals"] == 1 and book.get()["page"] == P("one", "two", "three")
    book.save(P("one", "two", "three, meanwhile"), book.get()["updated_at"])
    look = book.get("/compare", two=f"proposal:{number}")
    changes = [r for r in look["rows"] if "n" in r]
    assert [v.words(r["b"]) for r in changes] == ["one better", "a", "b"]  # and not the line that changed meanwhile
    got = book.post("/compose", two=f"proposal:{number}", head=look["head"], picks=[{"n": 0, "take": "b"}])
    assert got["page"] == P("one better", "two", "three, meanwhile") and got["proposals"] == 1  # the list is still open
    look = book.get("/compare", two=f"proposal:{number}")
    picks = [{"n": r["n"], "take": "a"} for r in look["rows"] if "n" in r]
    assert len(picks) == 2
    got = book.post("/compose", two=f"proposal:{number}", head=look["head"], picks=picks)
    assert got["proposals"] == 0 and got["page"] == P("one better", "two", "three, meanwhile")
    past = book.get("/history")
    assert past["proposals"][0]["state"] == "rejected" and any(i["kind"] == "accepted" and i["by"] == "Claude" for i in past["items"])
    book.post("/propose", page=got["page"], by="Claude", status=409)
    assert web.post(book.url("/propose"), json={"page": "x"}, headers=READER).status_code == 403


def test_every_way_of_changing_a_page_is_a_version_and_deleting_it_deletes_them(web):
    book, store = Book(web), web.app.state.store
    with store.connection() as db:
        archive.update(db, book.pid, {"page": P("one", "two", "three", "said")}, "casual speak")
        db.execute("UPDATE prompts SET page=?,updated_at=? WHERE id=?", (P("behind its back"), time.time(), book.pid))
        archive.update(db, book.pid, {"title": "Named"}, "x")
        assert [(i["by"], i["kind"]) for i in v.history(db, book.pid)] == [("x", "typed"), ("PineSpeak", "auto"), ("You, spoken", "spoken"), ("", "first")]
    web.post(BASE + "/notebook/delete", json={"ids": [book.pid]}, headers=WRITER)
    with store.connection() as db:
        assert not any(db.execute(f"SELECT 1 FROM {t}").fetchone() for t in v.TABLES)


def test_a_page_from_before_keeps_its_earlier_wording(web):
    book, store = Book(web), web.app.state.store
    with store.connection() as db:
        # Model an actual legacy page without the version graph now created by
        # automatic portable-history sync on a new page's first save.
        db.execute("DELETE FROM page_versions WHERE prompt_id=?", (book.pid,))
        db.execute("DELETE FROM page_blocks WHERE prompt_id=?", (book.pid,))
        db.execute("INSERT INTO prompt_revisions(prompt_id,title,page,text,created_at) VALUES(?,NULL,?,'old',?)", (book.pid, P("old"), book.first - 50))
    items = book.get("/history")["items"]
    assert [i["kind"] for i in items][:2] == ["earlier", "earlier"] and book.get("/compare", one=items[1]["id"])["rows"][0]["a"] == P("old")


def test_what_was_first_heard_stays_the_first_version(web):
    store = web.app.state.store
    pid = store.save_capture("c", "nabu", [("s", "word for word")], started_at=time.time())
    with store.connection() as db:
        pid = db.execute("SELECT id FROM prompts").fetchone()[0]
        db.execute("UPDATE prompts SET page=? WHERE id=?", (P("reworded"), pid))
        items = v.history(db, pid)
        assert items[-1]["kind"] == "heard" and v.page_of(db, v.get(db, pid, items[-1]["id"])) == P("word for word") and v.page_of(db, v.head(db, pid)) == P("reworded")
