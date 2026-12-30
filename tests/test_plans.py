"""Several entries made into one page. The model's part is played by a script here."""
import asyncio
import json

import httpx
import pytest

from pinespeak import archive, plans
from pinespeak.store import Store


@pytest.fixture
def made(tmp_path, monkeypatch):
    store = Store(tmp_path / "pinespeak.db")
    for n, text in enumerate(("Make the menu green in DocBox", "Add a clock to DocBox", "Buy <b>bread</b>")):
        store.save_capture(f"nabu_{n}", "nabu", [(f"nabu_{n}", text)], complete=True, started_at=1_790_000_000 + n)
    asked, real = [], httpx.AsyncClient

    def build(*answers):
        left = list(answers)

        def model(request):
            asked.append(json.loads(request.content))
            text = left.pop(0)
            text = text if isinstance(text, str) else json.dumps(text)
            lines = [{"message": {"content": text[i:i + 9]}} for i in range(0, len(text), 9)]
            return httpx.Response(200, text="\n".join(map(json.dumps, lines)))
        monkeypatch.setattr(plans.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(model), base_url=k["base_url"]))
        return plans.Plans(store, "http://model", "small")
    with store.connection() as db:
        ids = [i["id"] for i in archive.listing(db)["items"]]
    return store, ids, asked, build


def run(p, *args):
    async def go():
        job = p.start(*args)
        await asyncio.gather(*p.tasks.values())
        return job
    return asyncio.run(go())


PLAN = {"title": "DocBox menu and clock", "goal": "A better DocBox.", "sections": [{"heading": "Menu", "requirements": ["The menu is green."], "points": [1]}],
        "steps": [{"step": "Colour the menu", "done_when": "It is green"}], "open": ["Which green?"]}


def test_a_plan_leaves_nothing_out(made):
    store, ids, asked, build = made
    job = run(build(PLAN), ids, "plan", [{"question": "Which clock?", "answer": "Digital"}])
    assert job["state"] == "done" and job["words"] and "Which clock? Digital" in asked[0]["messages"][1]["content"]
    with store.connection() as db:
        page = archive.get(db, job["page"])
    text = page["text"]
    assert page["title"] == "DocBox menu and clock" and page["projects"] == ["docbox"] and page["source"] == "note"
    assert text.index("Goal") < text.index("The menu is green") < text.index("Also asked for") < text.index("Add a clock to DocBox") < text.index("Steps") < text.index("Taken from")
    assert "Buy <b>bread</b>" in text and "Digital" in text  # shown as said, never as markup


def test_many_entries_are_read_in_parts_first(made, monkeypatch):
    store, ids, asked, build = made
    monkeypatch.setattr(plans, "AT_ONCE", 10)
    monkeypatch.setattr(plans, "PART", 40)
    p = build({"points": [{"group": "Menu", "text": "Green menu", "notes": [1, 9]}]}, {"points": [{"group": "Menu", "text": "A clock", "notes": [2]}]},
              {"questions": [{"question": "Which clock?", "answers": ["Digital", "Analog"], "many": False}]}, PLAN)
    job = run(p, ids, "questions")
    assert job["questions"] == [{"question": "Which clock?", "answers": ["Digital", "Analog"], "many": False}] and job["page"] is None and job["of"] == 3
    job = run(p, ids, "plan")  # read once only
    assert len(asked) == 4
    with store.connection() as db:
        text = archive.get(db, job["page"])["text"]
    assert "Said, but not worked in" in text and "A clock" in text


def test_what_cannot_be_made(made):
    store, ids, asked, build = made
    assert "not usable" in run(build('{"title": "cut o'), ids, "plan")["error"]
    with pytest.raises(ValueError, match="no words"):
        build().start(["note:gone"], "plan")
    with pytest.raises(ValueError, match="No model"):
        plans.Plans(store, "http://model", "").start(ids, "plan")
