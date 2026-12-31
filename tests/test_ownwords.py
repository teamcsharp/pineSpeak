"""The documentation in the user's own words: nothing is made up, nothing that belongs there is lost, and it grows."""
import asyncio
import time

import pytest

from pinespeak.api import create_app
from pinespeak.ownwords import sentences, sorted_out
from test_service import auth, config  # noqa: F401 (config is a fixture)

BASE = "/api/v1/pinespeak/notebook"


def test_only_sentences_that_were_said_and_all_of_them_when_it_is_surely_about_pinespeak():
    lines = sentences("So make it blue. And round!\nAlso faster... Yes?")
    assert lines == ["So make it blue.", "And round!", "Also faster...", "Yes?"]
    answer = {"parts": [{"chapter": "widget", "topic": "the blue widget.", "sentences": [1, 9]}, {"chapter": "updates", "topic": "Faster", "sentences": [3, 1]},
                        {"chapter": "nowhere", "topic": "x", "sentences": [2]}]}
    assert sorted_out(answer, lines, False) == [{"chapter": "widget", "topic": "The blue widget", "sentences": [1]}, {"chapter": "updates", "topic": "Faster", "sentences": [3]}]
    assert [p["sentences"] for p in sorted_out(answer, lines, True)] == [[1, 2], [3, 4]]


@pytest.fixture
def app(config):  # noqa: F811
    return create_app(config, start_worker=False, mount_mcp=False)


def fill(app):
    store, words, then = app.state.store, app.state.ownwords, time.time() - 9000
    for n, text in enumerate(("I want the pinespeak widget to be round. Make it blue.", "My password is hunter2 for the pendant. The dependent has to vibrate.", "Buy milk and a new hat today.")):
        store.save_capture(f"w{n}", "nabu", [("s", text)], started_at=then + n)
    with store.connection() as db:
        db.execute("UPDATE prompts SET updated_at=?", (then,))
    asked = []

    async def ask(client, job, rules, text, shape, room, model=None):
        asked.append(text)
        return {"parts": [{"chapter": "widget" if "widget" in text else "pendant", "topic": "How it is", "sentences": [1, 2]}]}
    words.plans.ask = ask
    return store, words, asked


def test_requests_become_pages_and_follow_what_happens_to_them(app):
    store, words, asked = fill(app)

    async def all_read():
        for _ in range(9):
            await words.step(None)
    asyncio.run(all_read())
    assert len(asked) == 2 and not any("milk" in a or "hunter2" in a for a in asked)
    assert [(i["id"], i["title"]) for i in words.pages()["items"]] == [("pendant", "The pendant"), ("widget", "The desktop widget")]
    assert words.page("widget")["topics"][0]["said"][0]["text"] == "I want the PineSpeak widget to be round. Make it blue."
    assert words.page("pendant")["topics"][0]["said"][0]["text"] == "The pendant has to vibrate."
    assert [i["hits"] for i in words.pages("round")["items"]] == [1] and words.page("nothing") is None
    with store.connection() as db:  # changed words are read again, a deleted request is gone
        db.execute("UPDATE prompts SET text='I want the widget to be square.' WHERE text LIKE '%round%'")
        db.execute("UPDATE prompts SET removed_at=1 WHERE text LIKE '%vibrate%'")
        db.execute("UPDATE prompts SET updated_at=updated_at+1")
    asyncio.run(all_read())
    assert len(asked) == 3 and [i["id"] for i in words.pages()["items"]] == ["widget"]
    assert "square" in words.page("widget")["topics"][0]["said"][0]["text"]


def test_nothing_is_read_while_somebody_speaks(app):
    _, words, asked = fill(app)

    async def busy():
        return False
    words.resting = busy
    assert asyncio.run(words.step(None)) == 5 and not asked


def test_a_template_writes_a_topic_once(app):
    import httpx
    _, words, _ = fill(app)
    wrote = []

    async def write(client, job, how, text):
        wrote.append((how["name"], text))
        return {"blocks": [{"kind": "heading", "text": "How it is", "items": []}, {"kind": "paragraph", "text": "It is <round>.", "items": []}, {"kind": "bullets", "text": "", "items": ["Blue", " "]}]}
    words.rewriter.ask_ollama = write

    async def go():
        for _ in range(4):
            await words.step(None)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://computer:8179", headers=auth("write-test-token")) as client:
            style = (await client.get(BASE + "/templates")).json()["items"][0]
            url = f"{BASE}/own-words/page?id=widget&style={style['id']}"
            assert (await client.get(url)).json()["topics"][0]["blocks"] is None
            for _ in range(2):
                job = (await client.post(BASE + "/own-words/write", json={"id": "widget", "style": style["id"]})).json()
                while job["state"] in ("waiting", "writing"):
                    await asyncio.sleep(.02)
                    job = (await client.get(BASE + "/plans/" + job["id"])).json()
                assert job["state"] == "done", job
            page = (await client.get(url)).json()
            assert page["style"]["name"] == style["name"] and [b["kind"] for b in page["topics"][0]["blocks"]] == ["paragraph", "bullets"]
            assert (await client.get(BASE + "/own-words/page?id=nothing")).status_code == 404
            assert (await client.post(BASE + "/own-words/write", json={"id": "widget", "style": 999})).status_code == 400
    asyncio.run(go())
    assert len(wrote) == 1 and "round" in wrote[0][1]


def test_no_address_is_given_twice(app):
    seen = [(m, r.path) for r in app.routes for m in getattr(r, "methods", None) or ()]
    assert len(seen) == len(set(seen)), sorted({s for s in seen if seen.count(s) > 1})
