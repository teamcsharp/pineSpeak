import pytest

from pinespeak import archive, learning, words
from tests.test_notebook import store  # noqa: F401

KNOWN = frozenset("a able an and app are ask be box build button dependent every form from gaming get have here home i in inline into is it item items laptop line "
                  "link list me menu my next now of on open page paste pendant pine player please press put reminder scale scroll see send show some speak tail that "
                  "the then there to turn update use video want wants when wish with words".split())


@pytest.fixture(autouse=True)
def small_dictionary(monkeypatch):
    monkeypatch.setattr(learning, "dictionary", lambda: KNOWN)


def corrected(store, key, heard, typed):
    store.save_capture(key, "nabu", [(key, heard)], complete=True)
    with store.connection() as db:
        archive.update(db, "capture:" + key, {"page": f"<p>{typed}</p>"}, "me")
    return learning.learn(store, "capture:" + key)


@pytest.mark.parametrize("heard, typed, wrong, right", [
    ("I want an M-Line video player", "I want an inline video player", "M-Line", "inline"),
    ("Reminder, get Zaka Gaming Laptop", "Reminder, get Zack a Gaming Laptop", "Zaka", "Zack"),
    ("Open pine speak and see the menu", "Open PineSpeak and see the menu", "pine speak", "PineSpeak"),
    ("Send it to the telskel page now", "Send it to the Tailscale page now", "telskel", "Tailscale")])
def test_a_word_heard_wrong_is_written_right_from_then_on(store, heard, typed, wrong, right):  # noqa: F811
    assert corrected(store, "n1", heard, typed) == {"learned": [{"wrong": wrong, "right": right}], "ask": []}
    assert right in store.apply_saved_vocabulary(f"please turn on {wrong} here")
    assert learning.learn(store, "capture:n1") == {"learned": [], "ask": []}  # once


@pytest.mark.parametrize("heard, typed", [
    ("Put the button on the page", "Put the menu on the page"),              # another word
    ("I want to see the list", "I want to see the whole list here please"),  # more words
    ("Show me the zorblat page", "Get rid of all that and begin again with nothing"),  # written anew
    ("I wants to see it", "I want to see it"),                               # grammar
    ("Get 12M items now", "Get 1200 items now")])                            # numbers
def test_rewriting_is_not_a_correction(store, heard, typed):  # noqa: F811
    assert corrected(store, "n1", heard, typed) == {"learned": [], "ask": []}
    assert store.get_vocabulary() == [] and learning.maybe(store) == []


def test_a_real_word_is_offered_after_two_pages_and_never_replaced_unasked(store):  # noqa: F811
    assert corrected(store, "n1", "Turn on the dependent now", "Turn on the pendant now") == {"learned": [], "ask": []}
    got = corrected(store, "n2", "Update the dependent please", "Update the pendant please")
    assert got == {"learned": [], "ask": [{"wrong": "dependent", "right": "pendant"}]} and store.get_vocabulary() == []
    words.correct(store, "dependent", "pendant", everywhere=False, pid="capture:n2")
    assert learning.maybe(store) == [] and store.apply_saved_vocabulary("my dependent") == "my pendant"


def test_a_word_taken_back_is_not_learned_again(store):  # noqa: F811
    corrected(store, "n1", "I want an M-Line player", "I want an inline player")
    words.forget(store, "M-Line")
    assert corrected(store, "n2", "Show the M-Line player", "Show the inline player")["learned"] == [] and store.get_vocabulary() == []


def test_a_name_used_in_other_places_is_meant(store):  # noqa: F811
    for k in range(3):
        store.save_capture(f"o{k}", "nabu", [(f"o{k}", f"Open the pinebook page {k}")], complete=True)
    assert corrected(store, "n1", "Show the pinebook menu", "Show the pinelink menu")["learned"] == [] and store.get_vocabulary() == []


def test_without_a_dictionary_nothing_is_learned_unasked(store, monkeypatch):  # noqa: F811
    monkeypatch.setattr(learning, "dictionary", lambda: frozenset())
    assert corrected(store, "n1", "I want an M-Line player", "I want an inline player")["learned"] == []


def test_a_word_learned_while_it_was_half_typed_is_put_right(store):  # noqa: F811
    corrected(store, "n1", "I want an M-Line player", "I want an inlin player")
    with store.connection() as db:
        archive.update(db, "capture:n1", {"page": "<p>I want an inline player</p>"}, "me")
    learning.learn(store, "capture:n1")
    assert store.apply_saved_vocabulary("the M-Line list") == "the inline list"
