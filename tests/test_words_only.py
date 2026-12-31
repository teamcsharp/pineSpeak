"""Only what was said is written down, and words can become an entry of their own."""
import sys
import time
import types
from pathlib import Path

import pytest

from pinespeak import archive
from pinespeak.adapters import format_dialogue
from pinespeak.phantom import words_only
from pinespeak.store import Store

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pinelink"))
import pinelink_service as service  # noqa: E402


@pytest.mark.parametrize("heard,said", [
    ("*Sad music* So I'm seeing this.", "So I'm seeing this."), ("*sad music*", ""), ("[Music]", ""), ("(soft music playing) Hello there.", "Hello there."),
    ("Open the door. *BANG* Then close it.", "Open the door. Then close it."), ("\u266a la la la \u266a Good morning.", "Good morning."), ("Stop it. *Sigh*.", "Stop it."),
    ("Picked up for things like *sad music* and that.", "Picked up for things like sad music and that."), ("[BLANK_AUDIO]", ""), ("**laughs** Yes.", "Yes.")])
def test_sounds_are_not_words(heard, said):
    assert format_dialogue(heard) == said


@pytest.mark.parametrize("said", ["Two * three * four", "Use 2*3*4 here", "The value (in meters) is ten.", "Play sad music on the radio.", "C:\\x*.txt and *.md files", "Keep this as it is"])
def test_words_stay(said):
    assert words_only(said) == said


@pytest.fixture
def db(tmp_path):
    store = Store(tmp_path / "x.sqlite3")
    store.save_capture("s1", "clip", [("s1", "The arms are popping. Convert it into a utility.")], started_at=time.time() - 900)
    store.trace_upsert("s1", target_app="a.py - DocBox - Visual Studio Code", client_name="x@DESK", delivery_mode="inserted")
    with store.connection() as db:
        archive.listing(db)
        yield db


def test_words_taken_out_keep_where_they_came_from(db):
    old = archive.get(db, "capture:s1")
    made = archive.take_out(db, "capture:s1", "<p>I have this idea. Convert it into a utility.</p>")
    assert (made["where"], made["source"], made["spoken_at"], made["day"]) == (old["where"], "clip", old["spoken_at"], old["day"]) and old["where"]["app"] == "Visual Studio Code"
    assert made["idea"] and not made["audio"] and made["id"] in [i["id"] for i in archive.listing(db)["items"]]
    again = archive.take_out(db, made["id"], "<p>A utility</p>")
    assert again["where"] == old["where"]
    with pytest.raises(KeyError):
        archive.take_out(db, "capture:none", "<p>x</p>")
    with pytest.raises(ValueError):
        archive.take_out(db, "capture:s1", "<p> </p>")


def test_what_was_spoken_into_a_page_gets_its_own_entry_back(db):
    db.execute("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at,inline_in) VALUES('capture:s2','clip','Convert it, please.','Convert it, please.',?,?,?,'capture:s1')", (time.time(),) * 3)
    assert archive.take_out(db, "capture:s1", "<p>Convert it, please.</p>", keep=True)["id"].startswith("note:")
    made = archive.take_out(db, "capture:s1", "<p>convert it please</p>")
    assert made["id"] == "capture:s2" and "capture:s2" in [i["id"] for i in archive.listing(db)["items"]]


def test_every_output_goes_quiet_but_the_virtual_cable(monkeypatch):
    made = service.WindowsSpeakers.__new__(service.WindowsSpeakers)
    made.default_id, made._active = lambda: "headset", lambda flow: ["jack", "headset", "CABLE", "mixer"]
    monkeypatch.setattr(service, "sound_devices", lambda kind: [{"id": "cable", "maker": "Steam Streaming Microphone"}, {"id": "jack", "maker": "Realtek(R) Audio"}])
    assert made.ids() == ["headset", "jack", "mixer"]
