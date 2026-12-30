import asyncio
import base64

import httpx
import pytest
from pydantic import ValidationError

from pinespeak import archive, ink
from tests.test_notebook import say, store  # noqa: F401

LINE = {"k": "pen", "c": "#ff0000", "w": 3, "p": [1, 2, 30.5, 40]}


def test_ink_is_kept_with_the_page_copied_with_it_and_taken_off_again(store):  # noqa: F811
    say(store, "a page to draw on")
    pid = store_id(store)
    with store.connection() as db:
        done = archive.update(db, pid, {"ink": ink.Ink(strokes=[LINE], paper="college").model_dump()}, "me")
        assert done["ink"]["strokes"][0]["p"] == [1, 2, 30.5, 40] and done["ink"]["paper"] == "college" and done["text"] == "a page to draw on"
        copy = archive.arrange(db, [pid], copy=True)[0]
        assert copy["id"] != pid and copy["ink"] == done["ink"]
        assert archive.update(db, pid, {"ink": ink.Ink().model_dump()}, "me")["ink"] is None
        assert archive.get(db, copy["id"])["ink"] == done["ink"]


def store_id(store):  # noqa: F811
    with store.connection() as db:
        return archive.listing(db)["items"][0]["id"]


@pytest.mark.parametrize("bad", [{"p": [1, 2, 3]}, {"p": [float("nan"), 1]}, {"c": "url(x)"}, {"k": "script"}, {"w": 900}, {"more": 1}])
def test_only_plain_strokes_are_kept(bad):
    with pytest.raises(ValidationError):
        ink.Ink(strokes=[{**LINE, **bad}])


def test_too_much_ink_is_refused(monkeypatch):
    monkeypatch.setattr(ink, "LIMIT", 50)
    with pytest.raises(ValueError, match="too much ink"):
        ink.pack(ink.Ink(strokes=[LINE]).model_dump())


def test_handwriting_is_read_by_the_local_model(monkeypatch):
    asked, real = [], httpx.AsyncClient

    def answer(request):
        asked.append(request)
        return httpx.Response(200, json={"message": {"content": "```\n$a^2 + 1$\n```"}})
    monkeypatch.setattr(ink.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(answer), base_url=k["base_url"]))
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes(100)).decode()
    assert asyncio.run(ink.read("http://spark:11434", "small", ink.Handwriting(picture=png, want="math"))) == "a^2 + 1"
    assert asked[0].url.host == "spark"
    with pytest.raises(ValueError):
        asyncio.run(ink.read("http://spark:11434", "small", ink.Handwriting(picture=base64.b64encode(bytes(100)).decode())))
    with pytest.raises(RuntimeError):
        asyncio.run(ink.read("http://spark:11434", "", ink.Handwriting(picture=png)))
