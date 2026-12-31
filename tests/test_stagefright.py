"""What was said in StageFright's recordings: brought by PineLink, kept by Spark, in a list of its own."""
import types

from tests.test_board import app, config, link, pinelink  # noqa: F401
from pinespeak import titles

FILE = """---
source: stagefright
id: sf-1798661696920-003adf-0304
session: sf-1798661696920-003adf
take: 304
video: seg-0304.mkv
recorded: 2026-12-31T06:00:00.000-06:00
duration: 61.5
---
So this is an idea for Pine Box, and I walk through the new radio page.

Then I show the second part.
"""


def put(box, text=FILE, name="sf-1798661696920-003adf-0304.md"):
    box.mkdir(parents=True, exist_ok=True)
    (box / name).write_text(text, encoding="utf-8")


def test_a_text_begins_with_a_capital_letter():
    from pinespeak import archive
    assert archive.begin("max in the 5 hour 2.\n\nand \u2026 so on") == "Max in the 5 hour 2.\n\nAnd \u2026 so on"
    for same in ("vidBox does it.", "gBox, go", "5 of them", "Already", "", "iPhone"):
        assert archive.begin(same) == same
    assert archive.begin("\u201cwell\u201d, they said") == "\u201cWell\u201d, they said"


def test_a_sound_is_no_word():
    from pinespeak import failed
    for text in ("h-hum", "Hmm.", "Uh, um", "Mm-hmm", "oh", "Ha ha ha ha", "[music]", "Shh!"):
        assert failed.words(text) == 0 and failed.kind(text) in ("sound", "silence") and failed.sure(text), text
    for text in ("him", "mom", "ham", "home", "yes", "no", "Uh, buy bread"):
        assert failed.words(text) and failed.kind(text) != "sound", text
    assert failed.words("\ub9c8ir Jian") == 2 and failed.words("\u8b1d\u8b1d") == 1


def test_recordings_of_a_few_words_are_not_listed(pinelink, tmp_path):  # noqa: F811
    box, listed = tmp_path / "out", lambda view: {i["text"]: i for i in pinelink.spark.get("/notebook/pages?view=" + view)[1]["items"]}  # noqa: E731
    said = ["Never", "Oh shit.", "Music for now.", "[music]", "This one has five words.", "But this one has six words."]
    for n, text in enumerate(said):
        put(box, FILE.split("So this")[0].replace("-0304", f"-{n:04}") + text, f"{n}.md")
    link.StageFrightWords(pinelink.spark, box).look()
    assert list(listed("stagefright")) == said[-1:] and pinelink.spark.get("/notebook/days")[1]["counts"]["stagefright"] == 1
    assert {t: i["short"] for t, i in listed("short").items()} == dict(zip(said, (1, 2, 3, 0, 5)))
    assert pinelink.spark.get("/notebook/days")[1]["counts"]["short"] == 5
    assert not listed("failed") and not listed("all")
    # A sound is no word, even with something put into its page.
    put(box, FILE.split("So this")[0].replace("-0304", "-0077") + "h-hum", "h.md")
    link.StageFrightWords(pinelink.spark, box).look()
    pid = listed("short")["H-hum"]["id"]
    assert listed("short")["H-hum"]["short"] == 0
    assert pinelink.spark.post("/notebook/pages/" + pid, {"page": "<p>H-hum</p><p><b></b></p>"})[0] == 200
    assert "H-hum" in listed("short") and "H-hum" not in listed("stagefright") and "H-hum" not in listed("updated")
    # One that is kept by hand is listed like any other.
    pid = listed("short")["Oh shit."]["id"]
    assert pinelink.spark.post("/notebook/pages/" + pid, {"whole": True})[0] == 200
    assert set(listed("stagefright")) == {"Oh shit.", said[-1]} and len(listed("short")) == 5


def test_every_transcript_is_kept_in_a_list_of_its_own(pinelink, tmp_path):  # noqa: F811
    box = tmp_path / "out"
    r = link.StageFrightWords(pinelink.spark, box)
    assert r.look() == 0  # no outbox yet
    put(box)
    put(box, "half", "x.tmp")
    assert r.look() == 1 and r.look() == 0 and [p.name for p in box.iterdir()] == ["x.tmp"]
    listed = lambda view: pinelink.spark.get("/notebook/pages?view=" + view)[1]  # noqa: E731
    assert listed("stagefright")["total"] == 1
    item = listed("stagefright")["items"][0]
    assert item["source"] == "stagefright" and item["text"].startswith("So this is an idea") and item["text"].endswith("second part.")
    assert item["seconds"] == 61.5 and item["spoken_at"] == 1798718400 and not item["failed"] and not item["idea"]
    assert item["where"]["app"] == "vidBox" and item["where"]["tab"] == "seg-0304.mkv" and item["where"]["pc"]
    # Not among the requests, but a search finds it.
    assert not any(i["id"] == item["id"] for v in ("all", "ideas", "projects", "requests", "commands", "failed") for i in listed(v)["items"])
    assert [i["id"] for i in pinelink.spark.get("/notebook/pages?q=radio%20page")[1]["items"]] == [item["id"]]
    assert pinelink.spark.get("/notebook/days")[1]["counts"]["stagefright"] == 1
    assert pinelink.spark.get("/notebook/kinds")[0] == 200
    # Sent again it is the same entry; written anew it has the new words.
    put(box)
    r.look()
    put(box, FILE.replace("second", "third"))
    r.look()
    assert listed("stagefright")["total"] == 1 and "third part" in listed("stagefright")["items"][0]["text"]
    # The same video name in another session is another recording, and older ones that come later stand below.
    put(box, FILE.replace("003adf", "00aaaa").replace("12-31T06", "12-28T06"), "sf-1798661696920-00aaaa-0304.md")
    r.look()
    assert [i["day"] for i in listed("stagefright")["items"]] == ["2026-12-31", "2026-12-28"]


def test_what_was_edited_or_removed_in_pinenote_stays_so(pinelink, tmp_path):  # noqa: F811
    r = link.StageFrightWords(pinelink.spark, tmp_path / "out")
    put(tmp_path / "out")
    r.look()
    pid = pinelink.spark.get("/notebook/pages?view=stagefright")[1]["items"][0]["id"]
    assert pinelink.spark.post("/notebook/pages/" + pid, {"page": "<p>My own words</p>"})[0] == 200
    put(tmp_path / "out", FILE.replace("second", "fourth"))
    r.look()
    assert pinelink.spark.get("/notebook/pages/" + pid)[1]["text"] == "My own words"
    assert pinelink.spark.post("/notebook/pages/" + pid, {"removed": True})[0] == 200
    put(tmp_path / "out", FILE.replace("second", "fifth"))
    r.look()
    assert pinelink.spark.get("/notebook/pages?view=stagefright")[1]["total"] == 0


def test_nothing_is_lost_while_spark_is_away_or_refuses(tmp_path):
    answers, box = [(0, {}), (503, {}), (200, {}), (422, {})], tmp_path / "out"
    r = link.StageFrightWords(types.SimpleNamespace(post=lambda *a, **k: answers.pop(0)), box)
    put(box)
    assert [r.look(), r.look()] == [0, 0] and len(list(box.iterdir())) == 1
    assert r.look() == 1 and not list(box.iterdir())
    put(box)
    assert [r.look(), r.look()] == [0, 0] and len(list(box.iterdir())) == 1  # asked about once
    put(box, "---\nid: empty\n---\n", "empty.md")
    r.look()
    assert not (box / "empty.md").exists()


def test_a_long_one_is_named_by_all_of_it():
    text = "a" * 9000 + "MIDDLE" + "b" * 9000 + "THE END"
    short = titles.excerpt(text)
    assert len(short) < titles.MAX_NOTE + 20 and "MIDDLE" in short and short.endswith("THE END") and titles.excerpt("short") == "short"
