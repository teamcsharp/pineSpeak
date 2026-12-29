"""Correcting words, what they mean, and deleting for good down to the backup list."""
import time

import pytest

from pinespeak import archive, words
from pinespeak.store import Store


@pytest.fixture
def store(tmp_path):
    made = Store(tmp_path / "t.sqlite3")
    yield made
    with made.connection() as db:
        archive.know_word(db, "x", None, "", 0)
    archive._own, archive._known = [], []


def heard(store, key, text):
    return store.save_capture(key, "nabu", [(key, text)], complete=True, started_at=time.time())["id"]


def page(store, pid):
    with store.connection() as db:
        return archive.get(db, pid)


def test_a_corrected_word_is_right_everywhere_and_from_now_on(store):
    a, b = heard(store, "nabu_1", "So the TelSkel page shows"), heard(store, "nabu_2", "open telskel & go")
    with store.connection() as db:
        archive.update(db, b, {"page": '<p>open <b title="telskel">telskel</b> &amp; go</p>'}, "t")
        db.execute("UPDATE prompts SET auto_title='TelSkel Page Control' WHERE id=?", (a,))
    assert words.count(store, "telskel") == 2
    assert words.correct(store, "TelSkel", "Tailscale", product="tailscale", meaning="private network") == 2
    first, second = page(store, a), page(store, b)
    assert first["text"] == "So the Tailscale page shows" and first["title"] == "Tailscale Page Control"
    assert "<b" in second["page"] and "Tailscale</b> &amp; go" in second["page"]
    assert first["projects"] == second["projects"] == ["tailscale"]
    assert page(store, heard(store, "nabu_3", store.apply_saved_vocabulary("check telskel")))["text"] == "check Tailscale"
    assert archive.meanings("why is tailscale down") == ["Tailscale: private network"] and "Tailscale" in store.vocabulary_prompt()
    assert words.listing(store) == [{"wrong": "TelSkel", "right": "Tailscale", "product": "tailscale", "meaning": "private network"}]
    words.forget(store, "telskel")
    assert words.listing(store) == [] and archive.meanings("tailscale") == [] and page(store, a)["text"] == "So the Tailscale page shows"


def test_only_this_page_and_a_word_that_stands_for_a_product(store):
    a, b = heard(store, "nabu_1", "turn up the wireless"), heard(store, "nabu_2", "the wireless is quiet")
    assert words.correct(store, "wireless", "Station", everywhere=False, pid=a, product="pinebox") == 1
    assert page(store, a)["projects"] == ["pinebox"] and page(store, b)["text"] == "the wireless is quiet"
    taught = next(p for p in archive.projects() if p["id"] == "pinebox")
    assert taught["taught"] and taught["match"].search("my station")
    with pytest.raises(ValueError):
        words.correct(store, "a", "b", product="nothing")


def test_a_word_inside_its_correction_is_not_corrected_twice(store):
    rule = [{"wrong": "Box", "right": "Pine Box"}]
    once = store.apply_vocabulary("the box and the Pine Box", rule)
    assert once == "the Pine Box and the Pine Box" == store.apply_vocabulary(once, rule)


def test_deleting_for_good_is_listed_for_the_backup(store):
    a = heard(store, "nabu_1", "gone")
    store.delete_history(a, "t", page=True)
    with store.connection() as db:
        (row,) = archive.erased(db)
        assert row["id"] == a and row["file"]["kind"] == "Captures" and archive.erased(db, row["seq"]) == []


def test_while_the_page_listens_the_speakers_words_are_not_typed_as_well(store):
    from pinespeak.nabu_dictation import ExternalDictationRouter
    router = ExternalDictationRouter(store)
    router.dictate_to_page(True)
    assert router.page_listens and router.ingest("for the page")["inject"] is False and not router.queue
    router.dictate_to_page(False)
    assert router.ingest("for the text box")["inject"] is True and len(router.queue) == 1
