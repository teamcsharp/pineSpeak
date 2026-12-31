"""Products' names are always written the way the product is."""
import http.client
import json
import time

import pytest

from tests.test_board import app, config, link, pinelink  # noqa: F401
from tests.test_stagefright import FILE, put
from pinespeak import names


@pytest.mark.parametrize("heard,right", [
    ("restart this pine box dude", "restart this PineBox dude"), ("Pinebox's radio, Pine Box and PINEBOX.", "PineBox's radio, PineBox and PineBox."),
    ("runs B-Toc, Btalk and b tok", "runs bTok, bTok and bTok"), ("the pinecam in dock box", "the PineCam in DocBox"),
    ("G-Box and g box, vid box, end", "gBox and gBox, vidBox, end"), ("hard ops with box cutter", "HardOps with BoxCutter"),
    ("Stage Fried, stagefried and stage fright in Vidavox", "stageFright, stageFright and stageFright in vidBox"),
    ("pine speak and pine notes", "PineSpeak and pine notes"),
    # Ordinary words, and names of files and addresses, stay.
    ("a monk had the power to save a doctor", "a monk had the power to save a doctor"), ("we will be talking about a big box", "we will be talking about a big box"),
    (r"c:\_tools\pineSpeak pinespeak.service http://pinebox.local/pinebox pinebox-desktop", r"c:\_tools\pineSpeak pinespeak.service http://pinebox.local/pinebox pinebox-desktop"),
])
def test_names(heard, right):
    assert names.right(heard) == right and names.right(right) == right


def test_a_spelling_taught_by_hand_goes_first():
    assert names.right("the pinebox", [{"wrong": "x", "right": "Pine Box"}]) == "the Pine Box"


def test_stagefright_and_dictations_are_spelled_alike(pinelink, tmp_path):  # noqa: F811
    spark = pinelink.spark
    assert spark.post("/notebook/words", {"wrong": "stage fright", "right": "stageFright"})[0] == 200
    put(tmp_path / "out", FILE.replace("for Pine Box", "for pine box and b-toc in stage fright"))
    assert link.StageFrightWords(spark, tmp_path / "out").look() == 1
    item = spark.get("/notebook/pages?view=stagefright")[1]["items"][0]
    assert item["text"].startswith("So this is an idea for PineBox and bTok in stageFright,") and {"pinebox", "btok"} <= set(item["projects"])
    assert spark.post("/notebook/names", {"texts": ["Pinebox", "stage fright", ""]})[1] == {"texts": ["PineBox", "stageFright", ""]}
    known = spark.get("/notebook/names")[1]["names"]
    assert known[0] == "stageFright" and "PineBox" in known and len({n.lower() for n in known}) == len(known)


def test_those_kept_before_are_mended_but_not_edited_ones(pinelink, app, tmp_path):  # noqa: F811
    from pinespeak import stagefright
    store = app.state.store
    with store.connection() as db:
        for key, page in (("a", None), ("b", "<p>the pinebox</p>")):
            item = stagefright.take(db, key, "the pinebox " + key)
            db.execute("UPDATE prompts SET page=?,auto_title='Pinebox Notes',titled_for=text WHERE id=?", (page, item["id"]))
    stagefright.mend(store)
    with store.connection() as db:
        got = {r["original"][-1]: tuple(r)[1:] for r in db.execute("SELECT original,text,auto_title,titled_for FROM prompts WHERE source='stagefright'")}
    assert got == {"a": ("the PineBox a", "PineBox Notes", "the PineBox a"), "b": ("the pinebox b", "Pinebox Notes", "the pinebox b")}


def test_programs_on_this_pc_may_ask_and_web_pages_may_not(pinelink):  # noqa: F811
    def ask(body, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", pinelink.port, timeout=30)
        conn.request("POST", "/names", json.dumps(body), {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}})
        got = conn.getresponse()
        return got.status, json.loads(got.read())
    assert ask({"texts": ["the pinebox", "vid box"]}) == (200, {"texts": ["the PineBox", "vidBox"]})
    assert ask({"texts": ["x"]}, Origin="https://example.com")[0] == 403 and ask({"texts": ["x"]}, Sec_Fetch_Site="cross-site")[0] == 403
    assert ask({"texts": ["x"]}, Host="example.com")[0] == 403 and ask({"texts": ["x"] * 501})[0] == 422


def test_earlier_dictations_are_mended_and_keep_everything_else(app):  # noqa: F811
    from pinespeak import learning, words
    store = app.state.store
    now = time.time()
    with store.connection() as db:
        for n, said in enumerate(("fix the pine box today please", "a doc box thing i edited here", "nothing to do")):
            db.execute("INSERT INTO capture_history(id,source,text,segments,started_at,created_at,saved_at,completion,tags) VALUES(?,?,?,?,?,?,?,'complete','[]')",
                       (f"c{n}", "nabu", said, json.dumps({"0": said}), now, now, now))
        store.archive(db)
        db.execute("UPDATE prompts SET idea=1,auto_title='Pinebox Repair',titled_for=text WHERE id='capture:c0'")  # an idea because of the sentence before it
        db.execute("UPDATE prompts SET page='<p>a <b>doc box</b> thing</p>',text='a doc box thing' WHERE id='capture:c1'")
        db.execute("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at,tags,projects) VALUES('note:n','note','','pine box typed',?,?,?,'[]','[]')", (now,) * 3)

    def look():
        with store.connection() as db:
            return {r["id"]: dict(r) for r in db.execute("SELECT * FROM prompts")}
    before = look()
    dry = words.spell_all(store)
    assert (dry["entries"], dry["pages"], dry["titles"]) == (1, 1, 1) and dry["changes"] == {("pine box", "PineBox"): 1, ("doc box", "DocBox"): 1} and look() == before
    words.spell_all(store, keep=True)
    with store.connection() as db:
        store.archive(db)  # the library agrees with the pages: nothing is put back
    after = look()
    first = after["capture:c0"]
    assert first["text"] == "fix the PineBox today please" and first["idea"] == 1 and first["auto_title"] == "PineBox Repair" and first["titled_for"] == first["text"]
    assert first["original"] == "fix the pine box today please" and "pinebox" in json.loads(first["projects"])
    assert after["capture:c1"]["page"] == "<p>a <b>DocBox</b> thing</p>" and after["capture:c1"]["text"] == "a DocBox thing"
    assert after["capture:c2"] == before["capture:c2"] and after["note:n"] == before["note:n"]
    assert store.get_history("capture:c0")["text"] == "fix the PineBox today please"
    again = words.spell_all(store)
    assert again["entries"] == again["pages"] == again["titles"] == 0
    with store.connection() as db:
        db.execute("UPDATE prompts SET updated_at=updated_at-3600")
    learning.learn(store, "capture:c1")
    assert store.get_vocabulary() == []  # nobody corrected a word by hand
