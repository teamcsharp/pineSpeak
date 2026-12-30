"""Written titles, with a pretend Ollama."""
import asyncio
import json
import time

import httpx
import pytest

from pinespeak import archive
from pinespeak.store import Store
from pinespeak.titles import Titles, tidy


@pytest.fixture
def titles(tmp_path):
    store = Store(tmp_path / "t.sqlite3")
    made = Titles(store, "http://ollama", "small")
    made.asked, made.answer = [], lambda note: "  \"Garden Pond Plan.\" "

    def respond(request):
        body = json.loads(request.content)
        note = body["messages"][1]["content"]
        made.asked.append(note)
        said = made.answer(note)
        return said if isinstance(said, httpx.Response) else httpx.Response(200, json={"message": {"content": json.dumps({"title": said})}})
    made.transport = httpx.MockTransport(respond)
    return made


def go(titles, steps=1):
    async def run():
        async with httpx.AsyncClient(base_url="http://ollama", transport=titles.transport) as client:
            return [await titles.step(client) for _ in range(steps)]
    return asyncio.run(run())


def page(titles, pid):
    with titles.store.connection() as db:
        return archive.get(db, pid)


def change(titles, pid, **what):
    with titles.store.connection() as db:
        archive.update(db, pid, what, "me")


def later(titles):
    with titles.store.connection() as db:
        db.execute("UPDATE prompts SET updated_at=updated_at-100")


def test_a_request_gets_a_title_and_a_typed_one_wins(titles):
    titles.store.save_capture("a", "nabu", [("a", "I want a pond in the garden behind the house please")])
    pid = "capture:a"
    assert page(titles, pid)["title"].startswith("I want a pond")
    before = page(titles, pid)["updated_at"]
    assert go(titles, 2) == [titles.BETWEEN, titles.IDLE] and len(titles.asked) == 1
    got = page(titles, pid)
    assert got["title"] == "Garden Pond Plan" and got["own_title"] is None and got["updated_at"] > before
    with titles.store.connection() as db:
        assert [r["id"] for r in archive.listing(db, q="plan")["items"]] == [pid]
    change(titles, pid, title="Mine")
    later(titles)
    change(titles, pid, page="<p>Something else entirely, about four boats</p>")
    later(titles)
    assert go(titles) == [titles.IDLE] and page(titles, pid)["title"] == "Mine"
    change(titles, pid, title="")
    assert page(titles, pid)["title"] == "Garden Pond Plan"
    assert go(titles) == [titles.IDLE]  # still being edited
    later(titles)
    titles.answer = lambda note: "Four Boats" if "boats" in note else "Wrong"
    go(titles)
    assert page(titles, pid)["title"] == "Four Boats"


def test_short_notes_and_poor_answers_keep_the_first_words(titles):
    titles.store.save_capture("a", "nabu", [("a", "After...")])
    titles.store.save_capture("b", "nabu", [("b", "One two three four five six")])
    titles.answer = lambda note: "word " * 40
    go(titles, 3)
    assert len(titles.asked) == 1 and page(titles, "capture:a")["title"] == "After..."
    assert page(titles, "capture:b")["title"].startswith("One two") and go(titles) == [titles.IDLE]
    assert tidy("**Camera Fix**") == "Camera Fix" and tidy("Fix") is None and tidy(None) is None


def test_words_changed_meanwhile_are_not_given_the_old_title(titles):
    titles.store.save_capture("a", "nabu", [("a", "One two three four five six")])

    def slow(note):
        change(titles, "capture:a", page="<p>Seven eight nine ten eleven</p>")
        return "Old Title Here"
    titles.answer = slow
    go(titles)
    assert page(titles, "capture:a")["title"].startswith("Seven")


def test_it_waits_quietly_when_ollama_is_away(titles, caplog, monkeypatch):
    titles.store.save_capture("a", "nabu", [("a", "One two three four five six")])
    titles.answer = lambda note: httpx.Response(503)
    titles.AWAY = .01
    real = httpx.AsyncClient
    monkeypatch.setattr("pinespeak.titles.httpx.AsyncClient", lambda **k: real(base_url="http://ollama", transport=titles.transport))

    async def run():
        titles.start()
        await asyncio.sleep(.3)
        titles.answer = lambda note: "Counting To Six"
        end = time.monotonic() + 5
        while page(titles, "capture:a")["title"] != "Counting To Six" and time.monotonic() < end:
            await asyncio.sleep(.02)
        await titles.close()
    asyncio.run(run())
    assert page(titles, "capture:a")["title"] == "Counting To Six"
    assert sum("Titles wait" in r.message for r in caplog.records) == 1


@pytest.mark.parametrize("items,used", [(["Get the car washed", "The kitchen needs milk"], True), (["Get the car washed", "Buy a boat"], False)])
def test_a_reminder_is_sorted_into_a_list_once(titles, items, used):
    calls = []

    def respond(request):
        body = json.loads(request.content)
        calls.append("items" in body["format"]["properties"])
        answer = {"head": "", "items": items} if calls[-1] else {"title": "Reminder to Wash Car and Buy Milk"}
        return httpx.Response(200, json={"message": {"content": json.dumps(answer)}})
    titles.transport = httpx.MockTransport(respond)
    titles.store.save_capture("a", "nabu", [("a", "Remind me to get the car washed and also the kitchen needs milk")])
    go(titles, 3)
    got = page(titles, "capture:a")
    assert calls == [True, False] and got["title"] == "Wash Car and Buy Milk"
    assert got["steps"]["items"] == (items if used else ["Get the car washed and also the kitchen needs milk"])
