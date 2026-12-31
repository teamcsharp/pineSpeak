"""Which captures count as failed, and that nothing anyone cared about is among them."""
import time

import pytest

from pinespeak import archive, failed
from pinespeak.store import Store


@pytest.mark.parametrize("text,kind", [
    (".", "silence"), ("-", "silence"), ("", "silence"), ("*clap*", "sound"), ("*Click* *Click* *Click* *Click*", "sound"), ("[music]", "sound"),
    ("Okay.", "one"), ("Hmm...", "sound"), ("*cough* Okay.", "one"), ("Thank you.", "two"), ("For the", "two"), ("don't go", "two"),
    ("So in the...", "cut"), ("Allow me to\u2026", "cut"), ("Test, test, test.", "repeat"), ("Man, man, man, man, man, man.", "repeat"),
    ("Reminder, call Blake back.", None), ("I have a request.", None), ("To the radio exploded.", None), ("Hey, can you hear me?", None),
    ("*BANG* So the page shows my go to it", None), ("Testing the automatic recording just to see if it's got...", None),
    ("https://example.com/a", None), ("\u4eca\u65e5\u306f\u826f\u3044\u5929\u6c17\u3067\u3059", None)])
def test_kinds(text, kind):
    assert failed.kind(text) == kind


def test_only_untouched_captures_are_listed(tmp_path):
    store = Store(tmp_path / "book.sqlite")
    texts = ["Thank you.", "Okay.", "*clap*", "Milk", "Bread", "Eggs", "Kept", "Filed", "Buy milk on the way home"]
    for n, words in enumerate(texts):
        store.save_capture(f"c{n}", "nabu", [("s", words)], started_at=time.time() - 900 + n)
    with store.connection() as db:
        change = lambda n, **c: archive.update(db, f"capture:c{n}", c, "user")
        change(3, tags=["shopping"])
        change(4, title="Bread to buy")
        change(5, page="<p>Eggs</p>")
        change(6, whole=True)
        archive.save_book(db, name="Kitchen", add=["capture:c7"])
        archive.create(db, "<p>Note</p>")
        archive.create(db, "<p>Link</p>", board=True)
        listed = lambda: {i["text"]: i["failed"] for i in archive.listing(db, view="failed")["items"]}
        assert listed() == {"Thank you.": "two", "Okay.": "one", "*clap*": "sound"}
        days = archive.days(db, view="failed")
        assert days["counts"]["failed"] == 3 and sum(d["count"] for d in days["items"]) == 3 and days["counts"]["all"] == 9
        # Only clear noises are kept out of the other lists; searching finds them, and an export has everything.
        everything = [i["text"] for i in archive.listing(db)["items"]]
        assert "Kept" in everything and not {"Thank you.", "*clap*"} & set(everything) and "Okay." in everything
        assert [i["text"] for i in archive.listing(db, q="okay")["items"]] == ["Okay."] and len(archive.listing(db, failures=True)["items"]) == 11
        change(6, whole=False)
        assert "Kept" in listed()
        change(1, removed=True)
        assert "Okay." not in listed()
