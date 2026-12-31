"""Products' names are always written the way the product is."""
import http.client
import json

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
