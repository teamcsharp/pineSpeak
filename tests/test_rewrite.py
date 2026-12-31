"""Pages written again after a template. The model's part is played by a script here."""
import asyncio
import json

import httpx
import pytest

from pinespeak import archive, plans, rewrite
from pinespeak.store import Store

PICTURE = '<img src="data:image/png;base64,iVBORw0KGgo=" data-file="' + "a" * 32 + '">'


def blocks(*texts):
    return {"blocks": [{"kind": "heading", "text": "Menu", "items": []}, *({"kind": "paragraph", "text": t, "items": []} for t in texts)]}


@pytest.fixture
def made(tmp_path, monkeypatch):
    store = Store(tmp_path / "pinespeak.db")
    store.save_capture("nabu_1", "nabu", [("nabu_1", "so um make the menu green")], complete=True, started_at=1_790_000_000)
    asked, left, real = [], [], httpx.AsyncClient

    def model(request):
        asked.append((str(request.url), json.loads(request.content or b"{}")))
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "small"}, {"name": "nomic-embed-text"}]})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "org/Big"}]})
        text = json.dumps(left.pop(0))
        if request.url.path.startswith("/v1"):
            return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})
        return httpx.Response(200, text=json.dumps({"message": {"content": text}}))
    for module in (plans, rewrite):
        monkeypatch.setattr(module.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(model), base_url=k["base_url"]))
    p = plans.Plans(store, "http://model", "small")
    return store, rewrite.Rewriter(p, "http://second:8000/"), asked, left


def go(r, *args):
    async def run():
        job = r.start(*args)
        await asyncio.gather(*r.plans.tasks.values())
        return job
    return asyncio.run(run())


def look(store, pid):
    with store.connection() as db:
        return archive.get(db, pid), rewrite.variants(db, pid)


def test_each_template_works_from_the_spoken_words_and_nothing_is_lost(made):
    store, r, asked, left = made
    with store.connection() as db:
        pid = archive.listing(db)["items"][0]["id"]
        first, second = rewrite.templates(db)[:2]
    assert first["name"] == "Professional"
    left += [blocks("The menu shall be green."), blocks("Make it green."), blocks("Green, please.")]
    assert go(r, pid, first["id"])["state"] == "done"
    page, all_ = look(store, pid)
    assert "make the menu green" in page["title"].lower() and page["page"] == "<h2>Menu</h2><p>The menu shall be green.</p>" and [(v["name"], v["shown"]) for v in all_] == [("", 0), ("Professional", 1)]
    with store.connection() as db:  # typed into the variant
        archive.update(db, pid, {"page": "<p>Mine.</p>"}, "me")
    assert go(r, pid, second["id"])["state"] == "done"
    assert all("um make the menu green" in a[1]["messages"][1]["content"] for a in asked) and "certain sentences" in asked[1][1]["messages"][0]["content"]
    assert go(r, pid, first["id"])["state"] == "done"
    page, all_ = look(store, pid)
    assert [v["name"] for v in all_] == ["", "Professional", "Competent", "Professional 2"]
    with store.connection() as db:
        assert rewrite.show(db, pid, all_[1]["id"])["text"] == "Mine."
        back = rewrite.show(db, pid, all_[0]["id"])
        assert back["page"] is None and "make the menu green" in back["text"]
        with pytest.raises(KeyError):
            rewrite.show(db, pid, 999)
        archive.delete(db, pid)
        assert rewrite.variants(db, pid) == []


def test_pictures_and_tables_stay(made):
    store, r, asked, left = made
    with store.connection() as db:
        pid = archive.create(db, f"<p>before</p><p>{PICTURE}</p><table><tr><td>one</td></tr></table><p>after</p>", "Notes")["id"]
        how = rewrite.templates(db)[0]["id"]
    left.append(blocks("Before.", "[[1]]", "After <b>.", "[[1]] [[7]]"))
    assert go(r, pid, how)["state"] == "done"
    words, page = asked[0][1]["messages"][1]["content"], look(store, pid)[0]["page"]
    assert "[[1]]" in words and "[[2]]" in words and "base64" not in words and "one" not in words
    assert page.count("<img") == 1 and page.index("Before") < page.index("<img") < page.index("After &lt;b&gt;") < page.index("<table>") and "[[" not in page


def test_only_the_selected_words(made):
    store, r, asked, left = made
    with store.connection() as db:
        pid = archive.listing(db)["items"][0]["id"]
        how = rewrite.templates(db)[0]["id"]
    left.append({"blocks": [{"kind": "bullets", "text": "", "items": ["One", " ", "Two"]}]})
    job = go(r, pid, how, "menu green")
    assert job["html"] == "<ul><li>One</li><li>Two</li></ul>" and asked[0][1]["messages"][1]["content"] == "menu green"
    assert look(store, pid)[1] == []  # the window puts it in its place
    left.append({"blocks": []})
    assert "wrote nothing" in go(r, pid, how, "menu")["error"]
    with pytest.raises(ValueError):
        r.start(pid, 999)
    with pytest.raises(ValueError):
        r.start(pid, how, "x" * 30000)


def test_the_table_of_templates_and_the_second_server(made):
    store, r, asked, left = made
    assert asyncio.run(r.models()) == ["small", "vllm:org/Big"]
    with store.connection() as db:
        pid = archive.listing(db)["items"][0]["id"]
        rows = rewrite.templates(db)
        rewrite.put_templates(db, [{"name": "Pirate", "rules": "Arr.", "model": "vllm:org/Big"}, {**rows[2], "rules": "Mine"}])
        now = rewrite.templates(db)
        assert [(t["name"], t["rules"]) for t in now] == [("Pirate", "Arr."), ("Technical", "Mine")] and now[1]["id"] == rows[2]["id"]
        for bad in ([{"name": "A", "rules": " ", "model": ""}], [{"name": "A", "rules": "x", "model": ""}, {"name": "a", "rules": "y", "model": ""}], [{"name": "A", "rules": "x", "model": "http://x y"}]):
            with pytest.raises(ValueError):
                rewrite.put_templates(db, bad)
    left.append(blocks("Arr, green."))
    assert go(r, pid, now[0]["id"])["state"] == "done"
    url, sent = asked[-1]
    assert url == "http://second:8000/v1/chat/completions" and sent["model"] == "org/Big" and sent["messages"][0]["content"].endswith("Arr.")
    r.vllm_url = ""
    assert "No vLLM server" in go(r, pid, now[0]["id"])["error"]


def test_two_wordings_become_one_without_touching_the_page(made):
    store, rewriter, asked, left = made
    with store.connection() as db:
        pid = db.execute("SELECT id FROM prompts LIMIT 1").fetchone()[0]
        before = archive.get(db, pid)

    async def go():
        left.append({"blocks": [{"kind": "paragraph", "text": "The blue car on Sundays.", "items": []}]})
        job = rewriter.reconcile(pid, "The red car.", "The blue car.", "The red car on Sundays.")
        await rewriter.plans.tasks[job["id"]]
        return job
    job = asyncio.run(go())
    assert job["state"] == "done" and "The blue car on Sundays." in job["html"], job
    assert job["lost"] == [] and 'instead of "red" write "blue"' in asked[0][1]["messages"][1]["content"]
    # It is asked once more when a word is missing, and what is still missing is said.
    asked.clear()
    left.append({"blocks": [{"kind": "paragraph", "text": "The red car.", "items": []}]})
    job = asyncio.run(go())
    assert len(asked) == 2 and job["lost"] == [] and "blue, sundays" in asked[1][1]["messages"][0]["content"].replace("on, ", "")
    with store.connection() as db:
        assert archive.get(db, pid) == before
