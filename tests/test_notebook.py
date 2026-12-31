"""The permanent record, idea board, pages and voice commands. Every outside system here is a stand-in."""
import urllib.parse
import asyncio
import base64
import http.client
import json
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import types
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, commands, fonts
from pinespeak.api import BASE, create_app
from pinespeak.store import Store, StoreConflict
from test_service import auth, config, seed  # noqa: F401 (config is a fixture)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "book.sqlite")


def say(store, words, at=None, key=None, source="nabu"):
    key = key or "c" + str(abs(hash((words, at))))
    store.save_capture(key, source, [("s", words)], started_at=at or time.time())
    return page(store, "capture:" + key)


def page(store, pid):
    with store.connection() as db:
        return archive.get(db, pid)


def listing(store, **where):
    with store.connection() as db:
        return [i["text"] for i in archive.listing(db, order="oldest", **where)["items"]]


def test_everything_said_is_kept_when_the_library_forgets_it(store):
    seed(store)
    say(store, "remember the milk", key="milk")
    store.delete_history("capture:milk", "user")
    store.trash("recording1", "user")
    assert store.list_history()["total"] == 0
    assert set(listing(store)) == {"Original thought", "remember the milk"}
    assert set(listing(Store(store.path))) == {"Original thought", "remember the milk"}


def test_an_existing_library_is_copied_once_on_upgrade(store):
    say(store, "from before the notebook", key="old", at=1_700_000_000)
    with store.connection() as db:
        db.execute("DELETE FROM prompts")
    for _ in range(2):
        store = Store(store.path)
    assert listing(store) == ["from before the notebook"] and page(store, "capture:old")["spoken_at"] == 1_700_000_000


def test_ideas_projects_and_requests_are_separate_lists(store):
    at = time.time() - 90000
    for n, words in enumerate(("I have an idea for a lamp", "I have no idea why", "fix the hops menu", "buy bread", "an idea for doc box")):
        say(store, words, at + n * 1000)
    assert listing(store, view="ideas") == ["I have an idea for a lamp", "an idea for doc box"]
    assert listing(store, view="projects") == ["fix the hops menu", "an idea for doc box"]
    assert listing(store, view="requests") == ["I have no idea why", "buy bread"]
    assert listing(store, project="docbox") == ["an idea for doc box"]
    assert listing(store, q="menu fix") == ["fix the hops menu"] and listing(store, q="100%") == []


def test_idea_board_takes_the_words_after_it_or_the_next_thing_said(store):
    at = time.time() - 90000
    assert say(store, "Add to idea board. A lamp that follows you.", at)["text"] == "A lamp that follows you."
    say(store, "Add to the idea board.", at + 1000)
    say(store, "a chair with wheels", at + 1030)
    say(store, "unrelated words", at + 1060)
    # Recordings from away arrive in any order.
    say(store, "a silent kettle", at + 5030)
    say(store, "Add to idea board", at + 5000)
    assert listing(store, view="ideas") == ["A lamp that follows you.", "a chair with wheels", "a silent kettle"]


def test_editing_a_page_corrects_the_library_and_keeps_earlier_wording(store):
    seed(store)
    with store.connection() as db:
        item = archive.update(db, "recording:recording1", {"page": "<h1>Plan</h1><p>Corrected <b>thought</b></p>", "title": "My plan"}, "me")
    assert (item["title"], item["text"], item["original"]) == ("My plan", "Plan\n\nCorrected thought", "Original thought")
    assert store.get("recording1")["text"] == item["text"] and store.get("recording1")["machine_text"] == "Original thought"
    store.set_history_tags("recording:recording1", ["idea"])
    again = page(store, "recording:recording1")
    assert again["page"].startswith("<h1>") and again["idea"] and again["tags"] == ["idea"]
    with store.connection() as db:
        assert archive.revisions(db, "recording:recording1")[0]["text"] == "Original thought"
        assert archive.update(db, "recording:recording1", {"page": None}, "me")["text"] == "Original thought"
        assert archive.update(db, "recording:recording1", {"idea": False, "projects": ["btok"]}, "me")["projects"] == ["btok"]
    store.edit("recording1", {"tags": ["idea", "docbox"]}, "me")
    kept = page(store, "recording:recording1")
    assert kept["idea"] is False and kept["projects"] == ["btok"]


def test_pages_can_be_ordered_nested_moved_and_copied(store):
    noon = time.mktime((2026, 12, 10, 12, 0, 0, 0, 0, -1))
    a, b, c, d = [say(store, w, at=noon + n, key=w)["id"] for n, w in enumerate(("one", "two", "three", "four"))]

    def move(*ids, **to):
        with store.connection() as db:
            return archive.arrange(db, list(ids), **to)
    assert listing(store) == ["one", "two", "three", "four"]
    for _ in range(40):  # far more often than there is room between two timestamps
        move(d, anchor=a, side="later")
        move(c, anchor=a, side="later")
    assert listing(store) == ["one", "three", "four", "two"]
    assert page(store, d)["spoken_at"] == noon + 3
    move(c, parent=a)
    move(d, parent=c)
    with pytest.raises(ValueError, match="two levels"):
        move(b, parent=d)
    with pytest.raises(ValueError, match="under itself"):
        move(a, parent=d)
    with store.connection() as db:  # what the media beside a page asks for
        assert [i["id"] for i in archive.below(db, a)] == [c, d] and archive.below(db, b) == []
    move(a, day="2026-12-01")  # its subpages go with it, two levels down
    assert [page(store, i)["day"] for i in (a, b, c, d)] == ["2026-12-01", "2026-12-10", "2026-12-01", "2026-12-01"]
    copies = move(a, c, copy=True, day="2026-12-10", anchor=b, side="earlier")
    assert [i["text"] for i in copies] == ["one", "three"] and copies[1]["parent"] == copies[0]["id"] and copies[0]["parent"] is None
    assert "one" in listing(store, day="2026-12-10") and page(store, a)["day"] == "2026-12-01"
    move(c)  # on its own again
    assert page(store, c)["parent"] is None and page(store, d)["parent"] == c
    store = Store(store.path)
    assert page(store, a)["day"] == "2026-12-01"


def test_pages_hold_formatting_only():
    dirty = ('<p onclick="x()" style="color:red;background:url(http://e/x);position:fixed">a &lt;b&gt;</p><script>alert(1)</script>'
             '<img src=x onerror=y><a href="javascript:z">l</a><a href="https://ok/?a=1&amp;b=2">k</a><ul><li>one<li>two</ul><b>open')
    out = archive.clean(dirty)
    assert not re.search(r"onclick|script|url\(|position|<img|onerror|javascript|alert", out)
    assert 'style="color:red"' in out and 'href="https://ok/?a=1&amp;b=2"' in out and "a &lt;b&gt;" in out and out.endswith("</b>")
    assert archive.clean(out) == out
    assert archive.plain("<p>one<br>two</p><ul><li>x</li></ul>") == "one\ntwo\n\n- x"


@pytest.mark.parametrize("words,expected", [
    ("Export the last two minutes of PinePip.", ("export", "the last two minutes of PinePip.")),
    ("To the radio, exploded.", ("radio", "exploded.")),
    ("Prepare a build for the Thor and send it to the Thor.", ("thor", "and send it to the Thor.")),
    ("Pine Box, get the station back up.", ("repair", "")),
    ("PineBox get me the news", ("pinebox", "get me the news")),
    ("Hey Pine Box, weather?", ("pinebox", "weather?")),
    ("G-Box, launch Metal Gear", ("gbox", "launch Metal Gear")),
    ("um, add to idea board: lamps", ("idea-board", "lamps")),
    ("Pine Box needs a new menu", None), ("Pine Box, the menu is broken", None), ("gBox's menu should open", None),
    ("I want to export the last two minutes", None), ("exported files are missing", None), ("the radio is loud", None), ("", None)])
def test_only_the_start_of_a_request_makes_it_a_command(store, words, expected):
    with store.connection() as db:
        got = commands.match(commands.listing(db), words)
    assert (got and (got[0]["id"], got[1])) == expected


class PineBox:
    """Pine Box's three routes."""
    def __init__(self, monkeypatch):
        self.calls, self.down, self.lost, self.topics = [], False, False, []
        real = httpx.AsyncClient
        monkeypatch.setattr(commands.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(self.answer)))

    def answer(self, request):
        body = json.loads(request.content or b"{}")
        if request.url.port == 8099:
            self.calls.append(("lifeboat", request.headers["x-lifeboat-key"]))
            return httpx.Response(200, json={})
        assert request.headers["authorization"] == "Bearer box-key"
        if self.down == "starting":
            return httpx.Response(503)
        if self.down:
            raise httpx.ConnectError("down")
        if request.url.path.endswith("/topics") and request.method == "GET":
            return httpx.Response(200, json={"topics": self.topics})
        if request.url.path.endswith("/try"):
            return httpx.Response(200, json={"builtin": "parse_export_command" if "minutes" in body["text"] else ""})
        self.calls.append((request.url.path, body.get("text") or body["messages"][0]["content"]))
        if request.url.path.endswith("/topics"):
            self.topics.insert(0, {"text": body["text"], "added": int(time.time())})
        if self.lost:
            self.lost = False
            raise httpx.ReadError("cut off")
        return httpx.Response(200, json={"choices": [{"message": {"content": "Exporting."}}]})


@pytest.fixture
def center(store, tmp_path, monkeypatch):
    (tmp_path / "box.key").write_text("box-key\n")
    (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "pinebox", "kind": "pinebox", "url": "http://127.0.0.1:8096",
        "lifeboat_url": "http://127.0.0.1:8099", "token_file": str(tmp_path / "box.key")}]}))
    center = commands.CommandCenter(store, tmp_path / "targets.json")
    center.box = PineBox(monkeypatch)
    return center


def run(center, words, key="recording:a", age=5):
    async def go():
        got = await center.consider(key, words, None if age is None else time.time() - age)
        center.start(got)
        await asyncio.gather(*center.tasks)
        return got
    got = asyncio.run(go())
    return got, next((r for r in center.runs() if r["prompt_id"] == key), None)


def test_spoken_commands_reach_the_station_once(center):
    got, done = run(center, "Export the last two minutes of PinePip.")
    assert got and (done["state"], done["reply"]) == ("done", "Exporting.")
    run(center, "Export the last two minutes of PinePip.")  # transcribed again
    run(center, "To the radio. Exploded!", "recording:b")
    run(center, "Pine Box, get the station back up", "recording:c")
    assert center.box.calls == [("/v1/chat/completions", "Export the last two minutes of PinePip."), ("/api/dj/topics", "Exploded!"),
                                ("/v1/chat/completions", "fix the show")]
    assert center.held("recording:a") == {"name": "Export from Pine Box", "target": "pinebox"}
    assert not any("key" in str(t) or "http" in str(t) for t in center.describe())


def test_a_station_that_is_down_is_repaired_through_its_lifeboat(center):
    center.box.down = True
    assert "lifeboat" in run(center, "Pine Box, get the station back up")[1]["reply"]
    assert center.box.calls == [("lifeboat", "box-key")]


def state(center, key):
    return next(r for r in center.runs() if r["prompt_id"] == key)


async def reaches(center, key, wanted):
    for _ in range(300):
        if state(center, key)["state"] == wanted:
            return state(center, key)
        await asyncio.sleep(.02)
    raise AssertionError((wanted, state(center, key)))


@pytest.mark.parametrize("down", [True, "starting"])
def test_commands_wait_for_a_system_that_is_down_and_then_run_once_in_order(center, monkeypatch, down):
    monkeypatch.setattr(commands, "RETRY", (.05,))
    center.box.down = down

    async def go():
        said = {"recording:a": "To the radio, exploded.", "recording:b": "Export the last two minutes of PinePip", "recording:c": "Pine Box, play some jazz"}
        for key, words in said.items():
            center.start(await center.consider(key, words, time.time()))
        for key in said:
            assert "tried again" in (await reaches(center, key, "waiting"))["reply"]
        assert center.box.calls == []
        center.box.down = False
        await asyncio.gather(*center.tasks)
        assert {state(center, k)["state"] for k in said} == {"done"}
    asyncio.run(go())
    assert [text for _, text in center.box.calls] == ["exploded.", "Export the last two minutes of PinePip", "play some jazz"]


def test_a_lost_answer_never_does_a_thing_twice(center, monkeypatch):
    monkeypatch.setattr(commands, "RETRY", (.02,))
    center.box.lost = True
    assert run(center, "To the radio, exploded.")[1]["state"] == "done"  # found in the DJs' own list
    assert len(center.box.calls) == 1
    center.box.lost = True
    failed = run(center, "Pine Box, play some jazz", "recording:b")[1]
    assert failed["state"] == "failed" and "run it again" in failed["reply"] and len(center.box.calls) == 2

    async def again():
        await center.again(failed["id"])
        await asyncio.gather(*center.tasks)
    asyncio.run(again())
    assert state(center, "recording:b")["state"] == "done" and len(center.box.calls) == 3
    with pytest.raises(KeyError):
        asyncio.run(center.again(failed["id"]))


def test_words_that_are_no_export_are_typed_even_when_the_station_is_down(center):
    center.box.down = True
    assert run(center, "Export the file menu to a new panel") == (None, None)


def test_it_gives_up_after_a_day_with_a_reason(center, monkeypatch):
    monkeypatch.setattr(commands, "KEEP_TRYING", -1)
    center.box.down = True
    row = run(center, "Pine Box, play jazz", age=-60)[1]
    assert row["state"] == "failed" and "24 hours" in row["reply"]


def test_ordinary_unclaimed_and_old_words_are_never_sent(center):
    assert run(center, "Export the file menu to a new panel") == (None, None)
    for key, age in (("recording:old", 90000), ("recording:clockless", None)):
        got, row = run(center, "Export the last two minutes of PinePip", key, age)
        assert got is None and row["state"] == "late" and center.held(key) is None
    assert run(center, "gBox, launch Metal Gear", "recording:g") == (None, None)  # no such target here
    assert run(center, "To the radio, hello from outside", "recording:r", 7200)[1]["state"] == "done"
    assert center.box.calls == [("/api/dj/topics", "hello from outside")]


def test_ideas_are_held_and_a_restart_never_repeats_a_command(center, store):
    got, row = run(center, "Add to idea board", "capture:x", 5)
    assert got and row["state"] == "done"
    say(store, "Add to idea board", time.time() - 5, key="x")
    got, _ = run(center, "a silent kettle", "capture:y", 0)
    assert got["target"] == "ideas"
    asyncio.run(center.consider("recording:z", "Pine Box, play jazz", time.time()))
    asyncio.run(center.consider("recording:y", "Pine Box, play blues", time.time()))
    asyncio.run(center.consider("recording:t", "To the radio, kettles", time.time()))
    with store.connection() as db:  # these two were cut off while being sent
        db.execute("UPDATE command_runs SET state='running' WHERE prompt_id IN ('recording:z','recording:t')")

    async def go():
        for waiting in center.recover():
            center.start(waiting)
        await asyncio.gather(*center.tasks)
    center.box.topics = [{"text": "kettles", "added": int(time.time())}]  # it had arrived
    asyncio.run(go())
    assert state(center, "recording:z")["state"] == "failed" and state(center, "recording:y")["state"] == state(center, "recording:t")["state"] == "done"
    assert center.box.calls == [("/v1/chat/completions", "play blues")]


def test_an_unreachable_mcp_server_is_tried_again(store, tmp_path, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "gbox", "name": "gBox", "kind": "mcp", "url": f"http://127.0.0.1:{port}/mcp", "tool": "ask"}]}))
    center = commands.CommandCenter(store, tmp_path / "targets.json")

    async def go():
        center.start(await center.consider("recording:g", "gBox, launch Metal Gear", time.time()))
        for _ in range(1500):
            if state(center, "recording:g")["state"] not in ("queued", "running"):
                break
            await asyncio.sleep(.02)
        await center.close()
    asyncio.run(go())
    row = state(center, "recording:g")
    assert row["state"] == "waiting" and "gBox is not answering" in row["reply"]
    assert [r["prompt_id"] for r in center.recover()] == ["recording:g"]  # still wanted after a restart


def test_a_command_reaches_a_real_mcp_server(store, tmp_path):
    import uvicorn
    from mcp.server.fastmcp import FastMCP
    server, heard = FastMCP("lab", stateless_http=True, json_response=True), []

    @server.tool()
    def ask_lab(text: str) -> dict:
        heard.append(text)
        return {"answer": "Built.", "errors": []}

    @server.tool()
    def dim(level: int, room: str) -> str:
        heard.append((level, room))
        return "dimmed"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    web = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=web.run, daemon=True)
    thread.start()
    try:
        while not web.started:
            time.sleep(.02)
        (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "gbox", "kind": "mcp", "name": "gBox", "tool": "ask_lab",
            "url": f"http://127.0.0.1:{port}/mcp", "arguments": {"text": "{all}"}, "timeout": 20}]}))
        center = commands.CommandCenter(store, tmp_path / "targets.json")
        assert run(center, "Prepare a build for the Thor")[1]["reply"] == "Built."
        with store.connection() as db:
            commands.save(db, {"name": "Dim", "triggers": ["dim the"], "target": "gbox", "tool": "dim", "arguments": {"level": 3, "room": "{rest}"}})
        assert run(center, "Dim the kitchen", "recording:b")[1]["reply"] == "dimmed"
        assert heard == ["For my AYN Thor handheld: Prepare a build for the Thor", (3, "kitchen")]
        assert {t["name"] for t in asyncio.run(center.tools("gbox"))} == {"ask_lab", "dim"}
    finally:
        web.should_exit = True
        thread.join(10)


def test_named_notebooks_and_tagged_lines(store):
    a, b = say(store, "one", key="a")["id"], say(store, "two", key="b")["id"]
    with store.connection() as db:
        book = archive.save_book(db, None, "  My  plans ", [a, b])
        assert (book["name"], book["count"]) == ("My plans", 2)
        assert archive.save_book(db, book["id"], drop=[a])["count"] == 1
        assert [i["id"] for i in archive.listing(db, book=book["id"])["items"]] == [b]
        assert archive.days(db)["counts"]["all"] == 2 and archive.days(db, book=book["id"])["items"][0]["count"] == 1
        archive.update(db, a, {"page": '<p data-tag="todo" data-done="1" style="color:red">Buy <b>milk</b></p><p data-tag="nope">x</p><p>y</p>'}, "t")
        assert [(m["tag"], m["done"], m["text"]) for m in archive.marked_lines(db)] == [("todo", True, "Buy milk")]
        archive.save_book(db, book["id"], removed=True)
        assert archive.books(db) == [] and archive.get(db, b)["text"] == "two"
        with pytest.raises(KeyError):
            archive.save_book(db, "0" * 32, "x")


def test_pages_keep_tables_and_only_their_own_pictures():
    table = "<table><tbody><tr><td>a</td><td>b</td></tr></tbody></table>"
    assert archive.clean(table) == table and archive.plain(table) == "a b"
    picture = '<img src="data:image/png;base64,iVBORw0=">'
    assert archive.clean(picture) == picture
    for bad in ("https://x.example/a.png", "data:image/svg+xml;base64,AAAA", "data:text/html;base64,AAAA"):
        assert archive.clean(f"<img src='{bad}' onerror=alert(1)>") == ""


def font(family, style="Regular", flags=0):
    """The smallest file that names itself the way a TrueType font does."""
    texts = [(1, family.encode("utf-16-be")), (2, style.encode("utf-16-be"))]
    records, words = b"", b""
    for kind, text in texts:
        records += struct.pack(">6H", 3, 1, 0x409, kind, len(text), len(words))
        words += text
    name, os2 = struct.pack(">HHH", 0, 2, 6 + len(records)) + records + words, bytes(62) + struct.pack(">H", flags)
    head = b"\0\1\0\0" + struct.pack(">HHHH", 2, 0, 0, 0)
    return head + struct.pack(">4sIII", b"name", 0, 44, len(name)) + struct.pack(">4sIII", b"OS/2", 0, 44 + len(name), len(os2)) + name + os2


def test_fonts_are_listed_and_packed_with_the_pages_that_use_them(tmp_path):
    share, keep = tmp_path / "share", tmp_path / "keep"
    (share / "Deep/Neon").mkdir(parents=True)
    (share / "Deep/Neon/neon.ttf").write_bytes(font("Neon & Sign 45"))
    (share / "neon-b.otf").write_bytes(font("Neon & Sign 45", "Bold"))
    (share / "other.ttf").write_bytes(font("Other"))
    (share / "broken.ttf").write_bytes(b"not a font")
    (share / "notes.txt").write_text("x")
    library = fonts.Library([tmp_path / "missing", share], keep)
    listed = library.listing()
    assert [(f["family"], [x["bold"] for x in f["faces"]]) for f in listed] == [("Neon Sign 45", [False, True]), ("Other", [False])]
    page = archive.clean('<p><span style="font-family: &quot;Neon Sign 45&quot;, serif">hi</span></p>')
    assert fonts.used(page) == {"neon sign 45", "serif"}
    library.pack(page)
    for f in sorted(share.rglob("*"), reverse=True):  # the folder goes away
        f.rmdir() if f.is_dir() else f.unlink()
    later = fonts.Library([share], keep)
    assert [f["family"] for f in later.listing()] == ["Neon Sign 45"]
    assert later.file(listed[0]["faces"][0]["id"]) == (font("Neon & Sign 45"), "font/ttf")
    css = later.css(page)
    assert css.count("@font-face") == 2 and base64.b64encode(font("Neon & Sign 45", "Bold")).decode() in css
    assert later.css("<p>plain</p>") == ""
    with pytest.raises(KeyError):
        later.file("0" * 20)


def test_routes_scopes_pages_and_command_editing(config):
    share = config.data_dir.parent / "share"
    share.mkdir()
    (share / "a.ttf").write_bytes(font("Neon"))
    config.font_dirs = (share,)
    app = create_app(config, start_worker=False, mount_mcp=False)
    N, writer = BASE + "/notebook", auth("write-test-token")
    with TestClient(app) as c:
        assert "PineNote" in c.get("/notebook").text and c.get(N + "/days").status_code == 401
        assert c.post(N + "/pages", json={"page": "<p>x</p>"}, headers=auth()).status_code == 403
        made = c.post(N + "/pages", json={"page": "<p>an idea</p><script>1</script>", "title": "Mine"}, headers=writer).json()
        assert made["page"] == "<p>an idea</p>" and made["idea"]
        url = N + "/pages/" + made["id"]
        assert c.post(url, json={"projects": ["nope"]}, headers=writer).status_code == 400
        assert c.post(url, json={"removed": True}, headers=writer).json()["removed"]
        days = c.get(N + "/days", headers=auth()).json()
        assert days["items"] == [] and days["counts"]["removed"] == 1
        c.post(url, json={"removed": False}, headers=writer)
        assert c.get(N + "/pages", params={"day": made["day"], "view": "ideas"}, headers=auth()).json()["total"] == 1
        seed(app.state.store)
        heard_file = config.recordings_dir / "a.ogg"
        heard_file.write_bytes(b"OggS")
        app.state.worker.media.audio = lambda rid: {"recording1": heard_file}[rid]
        spoken = N + "/pages/recording:recording1"
        assert c.get(spoken, headers=auth()).json()["audio"] and not c.get(url, headers=auth()).json()["audio"]
        assert c.get(spoken + "/audio").status_code == 401 and c.get(spoken + "/audio", headers=auth()).content == b"OggS"
        assert c.get(N + "/pages/recording:gone/audio", headers=auth()).status_code == 404
        assert c.get(spoken + "/files", headers=auth()).json()["file"]["key"] == "123_digest"
        assert "## " in c.get(N + "/export", headers=auth()).text and c.get(N + "/pages/note:none", headers=auth()).status_code == 404
        assert c.post(url, json={"unread": True}, headers=writer).json()["unread"]
        move = {"ids": [made["id"]], "day": "2026-01-02"}
        assert c.post(N + "/arrange", json=move, headers=auth()).status_code == 403
        assert c.post(N + "/arrange", json={**move, "day": "2026-02-31"}, headers=writer).status_code == 422
        assert c.post(N + "/arrange", json={"ids": ["note:none"]}, headers=writer).status_code == 404
        assert c.post(N + "/arrange", json=move, headers=writer).json()["items"][0]["day"] == "2026-01-02"
        assert c.post(N + "/arrange", json={**move, "copy": True}, headers=writer).json()["items"][0]["id"] != made["id"]
        book = c.post(N + "/books", json={"name": "Plans", "add": [made["id"]]}, headers=writer).json()
        assert c.get(N + "/pages", params={"book": book["id"]}, headers=auth()).json()["total"] == 1
        assert c.post(N + "/books/" + book["id"], json={"name": " "}, headers=writer).status_code == 422
        assert c.post(N + "/books", json={"name": "x", "add": ["note:none"]}, headers=writer).status_code == 404
        assert c.get(N + "/tags", headers=auth()).json()["items"] == []

        face = c.get(N + "/fonts", headers=auth()).json()["items"][0]["faces"][0]["id"]
        assert c.get(N + "/fonts/" + face).status_code == 401 and c.get(N + "/fonts/" + face, headers=auth()).content == font("Neon")
        assert c.get(N + "/fonts/" + "0" * 20, headers=auth()).status_code == 404
        c.post(url, json={"page": '<p style="font-family:Neon">an idea</p>'}, headers=writer)
        assert (config.data_dir / "fonts" / (face + ".ttf")).read_bytes() == font("Neon")
        whole = c.post(N + "/packed", json={"ids": [made["id"]]}, headers=auth()).text
        assert "@font-face" in whole and "an idea" in whole and base64.b64encode(font("Neon")).decode() in whole

        async def heard(pcm):
            assert len(pcm) == 6400
            return {"text": " hello there "}
        app.state.worker.whisper.transcribe_pcm = heard
        speech = {"audio": base64.b64encode(bytes(6400)).decode()}
        assert c.post(N + "/dictate", json=speech, headers=auth()).status_code == 403
        assert c.post(N + "/dictate", json=speech, headers=writer).json() == {"text": "hello there"}
        assert c.post(N + "/dictate", json={"audio": "!" * 5000}, headers=writer).status_code == 422
        command = {"name": "Kettle", "triggers": ["boil the kettle"], "target": "ideas", "template": "{rest}"}
        assert c.post(BASE + "/commands", json=command, headers=auth()).status_code == 403
        assert c.post(BASE + "/commands", json={**command, "target": "moon"}, headers=writer).status_code == 422
        cid = c.post(BASE + "/commands", json=command, headers=writer).json()["id"]
        assert c.post(BASE + "/commands/preview", json={"text": "Boil the kettle now"}, headers=auth()).json() == {"command": "Kettle", "target": "ideas", "sent": "now"}
        assert c.post(f"{BASE}/commands/{cid}", json={**command, "enabled": False}, headers=writer).json()["enabled"] is False
        assert c.post(f"{BASE}/commands/{cid}/delete", headers=writer).status_code == 200
        assert "Kettle" not in {i["name"] for i in c.get(BASE + "/commands", headers=auth()).json()["items"]}


def test_the_home_screen_icon_needs_no_sign_in_but_the_library_does(config):
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as c:
        icon = c.get("/notebook/icon.png")
        assert icon.status_code == 200 and icon.headers["content-type"] == "image/png" and icon.content[:4] == b"\x89PNG"
        assert c.get(BASE + "/notebook/entries").status_code == 401 and c.get("/notebook/icon.png/x").status_code == 401


def test_nabu_commands_are_not_typed_and_assistant_words_are_not_run_twice(config, monkeypatch):
    key = config.clients_file.parent / "box.key"
    key.write_text("box-key")
    (config.clients_file.parent / "targets.json").write_text(json.dumps({"targets": [{"id": "pinebox", "url": "http://127.0.0.1:8096", "token_file": str(key)}]}))
    app = create_app(config, start_worker=False, mount_mcp=False)
    box, headers = PineBox(monkeypatch), auth("device-test-token")
    with TestClient(app) as c:
        def ingest(text, key, inject=True):
            return c.post(BASE + "/dictations/ingest", json={"text": text, "dictation_id": key, "inject": inject}, headers=headers).json()
        for _ in range(2):  # a retry after a lost confirmation
            assert not ingest("Pine Box, play some jazz", "aaaaaaaa").get("inject")
        ingest("Pine Box, play some blues", "bbbbbbbb", inject=False)
        ingest("just type this", "cccccccc")
        got = c.post(BASE + "/dictations/poll", json={"client_instance": "p" * 20, "idle_seconds": 0}, headers=headers).json()
        assert [i["text"] for i in got["items"]] == ["Just type this"]
        for _ in range(100):
            if box.calls:
                break
            time.sleep(.02)
        assert box.calls == [("/v1/chat/completions", "play some jazz")]


def test_a_pendant_command_is_released_without_its_words(tmp_path):
    import test_button_link as link_tests

    async def scenario():
        link, live, journal, store = await link_tests.fixture(tmp_path)
        link.worker.commands = commands.CommandCenter(store, tmp_path / "none.json")
        try:
            lease = await link.start("pinebox", "computer-one-instance")
            journal.add("recording.started")
            journal.add("recording.stopped")
            await link.poll(link.current)
            assert await link.worker.commands.consider("recording:r" + link_tests.SID, "Add to idea board, lamps", time.time())
            link_tests.complete(store, text="Add to idea board, lamps")
            await link.poll(link.current)
            final = link_tests.finals(link, lease["id"])[0]["payload"]
            assert final["text"] == "" and final["command"] == {"name": "Add to idea board", "target": "ideas"}
            assert listing(store, view="ideas") == ["lamps"]
        finally:
            await link.close()
            await live.close()
    asyncio.run(scenario())


def test_products_match_the_clipboard_history_icons():
    source = (Path(__file__).parents[1] / "integrations/pinespeak-live-link.cjs").read_text(encoding="utf-8")
    listed = re.findall(r"\['([a-z]+)',(null|'(?:[^'\\]|\\.)*')\]", source[source.index("const PROJECTS="):source.index("].map(([id,words])")])
    assert [(p["id"], p["pattern"]) for p in archive.projects()] == [
        (i, None if w == "null" else w[1:-1].replace("\\\\", "\\")) for i, w in listed]


def test_pinelink_serves_the_notebook_to_its_own_window_only():
    from pinelink import pinelink_service as link

    class Spark:
        is_direct_pinespeak, asked = True, []

        def fetch(self, method, route, body=None, raw_path=False):
            self.asked.append((method, route, body))
            return 200, b'<meta name="notebook-api" content="">', "text/html"
    service = type("S", (), {"spark": Spark()})()
    server = ThreadingHTTPServer(("127.0.0.1", 0), link.make_handler(service))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def ask(path, method="GET", body=None, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        got = conn.getresponse()
        return got.status, got.read(), got.headers
    try:
        status, raw, headers = ask("/notebook")
        assert status == 200 and b'content="/notebook/api"' in raw and "Access-Control-Allow-Origin" not in headers
        assert ask("/notebook/api/notebook/pages/capture%3Aa?x=1", "POST", b"{}", Origin=f"http://127.0.0.1:{port}")[0] == 200
        assert service.spark.asked[-1] == ("POST", "/notebook/pages/capture%3Aa?x=1&" + urllib.parse.urlencode({"pc": socket.gethostname()}), b"{}")  # who changed it
        # Handled on this PC: opening the window from Clipboard History, and PineLink's own log.
        opened = []
        service.events = type("E", (), {"publish": staticmethod(lambda name, data: opened.append(name))})()
        assert ask("/notebook/api/local/open", "POST", b"{}")[0] == 200 and opened == ["notebook.open"]
        assert ask("/notebook/api/local/open", "POST", b"{}", Origin="http://evil.example")[0] == 403 and len(opened) == 1
        record = __import__("logging").LogRecord("x", 30, "", 0, "PineLink said %s", ("hello",), None)
        link.recent_log.emit(record)
        got = json.loads(ask("/notebook/api/local/log")[1])
        assert got["items"][-1]["text"] == "PineLink said hello" and got["items"][-1]["bad"] is True
        assert json.loads(ask("/notebook/api/local/log?after=" + got["cursor"])[1])["items"] == []
        count = len(service.spark.asked)
        assert ask("/notebook/api/notebook/days", Host="evil.example")[0] == 403
        assert ask("/notebook/api/notebook/days", Origin="https://evil.example")[0] == 403
        assert ask("/notebook/api/notebook/days", Sec_Fetch_Site="cross-site")[0] == 403
        # Going from 127.0.0.1 to localhost is allowed for the empty page, never for what was said.
        assert ask("/notebook/api/notebook/days", Sec_Fetch_Site="cross-site", Sec_Fetch_Dest="document")[0] == 403
        assert ask("/notebook", Sec_Fetch_Site="cross-site", Sec_Fetch_Dest="iframe")[0] == 403
        assert len(service.spark.asked) == count
        assert ask("/notebook", Sec_Fetch_Site="cross-site", Sec_Fetch_Dest="document")[0] == 200
        count += 1
        assert ask("/notebook/api/devices")[0] == 404 and len(service.spark.asked) == count
    finally:
        server.shutdown()
        server.server_close()


def test_folder_button_finds_the_shared_files_or_saves_a_copy(store, tmp_path, monkeypatch):
    from pinelink import pinelink_service as link
    seed(store)
    capture = say(store, "words only", key="nabu_123456789")["id"]
    with store.connection() as db:
        files = {pid: archive.library_file(db, pid) for pid in ("recording:recording1", capture, "note:x")}
    assert files["recording:recording1"]["key"] == "123_digest" and files["note:x"] is None and files[capture]["kind"] == "Captures"
    share, shown = tmp_path / "library", []
    for pid, end in (("recording:recording1", ".ogg"), ("recording:recording1", ".txt"), (capture, ".txt")):
        f = files[pid]
        place = share / f["kind"] / time.strftime("%Y-%m", time.localtime(f["saved"]))
        place.mkdir(parents=True, exist_ok=True)
        (place / (time.strftime("%Y-%m-%d_%H%M%S_", time.localtime(f["saved"])) + f["key"] + end)).write_text("x")

    class Spark:
        def get(self, route, timeout=0):
            pid = route.split("/")[3].replace("%3A", ":")
            return 200, {"folder": str(share), "file": files.get(pid), "title": "My: note?", "day": "2026-12-29", "audio": pid == "recording:late"}

        def fetch(self, method, route, body=None):
            return 200, b"<p>note</p>", "text/html"

        def get_bytes(self, route, timeout=0):
            return 200, b"OggS", "audio/ogg"
    service = types.SimpleNamespace(spark=Spark(), config={}, _show_in_explorer=shown.append, _library_file=link.PineLinkService._library_file,
                                    _board_file=link.PineLinkService._board_file)
    show = lambda pid: link.PineLinkService.show_note_files(service, pid)
    monkeypatch.setattr(link.Path, "home", lambda: tmp_path)
    assert show("recording:recording1")[1]["shared"] and shown[-1].suffix == ".ogg"
    assert show(capture)[1]["shared"] and shown[-1].suffix == ".txt"
    status, answer = show("recording:late")  # not in the library yet
    assert status == 200 and not answer["shared"] and shown[-1].name == "Note.html"
    assert (shown[-1].parent / "Recording.ogg").read_bytes() == b"OggS" and tmp_path in shown[-1].parents
    assert show("../../x")[0] == 422


def clip(folder, name):
    path = folder / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=1"]
                   + (["-pix_fmt", "yuv420p"] if name.endswith("mp4") else ["-frames:v", "1"] if name.endswith(("png", "jpg")) else []) + [str(path)], check=True)
    return path.read_bytes()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_tag_with_an_icon_becomes_a_product(config, tmp_path):
    app = create_app(config, start_worker=False, mount_mcp=False)
    P, writer = BASE + "/notebook/products", auth("write-test-token")
    store = app.state.store
    old = say(store, "They need robot fights with craters")["id"]
    whole = {"name": "Robot Fight", "x": 0.1, "y": 0.2, "size": 0.5}
    try:
        with TestClient(app) as c:
            assert c.post(P, params=whole, content=clip(tmp_path, "a.gif"), headers=auth()).status_code == 403
            assert c.post(P, params=whole, content=b"", headers=writer).status_code == 422  # nothing pasted yet
            for name in ("a.png", "a.jpg", "a.gif", "a.mp4"):
                made = c.post(P, params=whole, content=clip(tmp_path, name), headers=writer)
                assert made.status_code == 200, made.text
                own = c.get(P, headers=auth()).json()
                icon = base64.b64decode(own["items"][0]["icon"].split(",")[1])
                assert icon[8:12] == b"WEBP" and (b"ANIM" in icon) == (name in ("a.gif", "a.mp4")), name
            assert len(list((config.data_dir / "products").iterdir())) == 1  # only the newest original is kept
            assert c.get(P, params={"have": own["version"]}, headers=auth()).json()["items"] is None
            assert page(store, old)["projects"] == ["robotfight"]  # what was already said is marked too
            assert page(store, say(store, "Make the Robot-Fight faster", key="n")["id"])["projects"] == ["robotfight"]
            assert c.post(P, params={**whole, "size": 0.2}, headers=writer).status_code == 200  # cut again from the kept file
            frames = lambda: base64.b64decode(c.get(P, headers=auth()).json()["items"][0]["icon"].split(",")[1]).count(b"ANMF")
            for name in ("a.gif", "a.mp4"):  # in and out points, then there and back
                part = {**whole, "start": 0.4, "end": 0.8}
                assert c.post(P, params=part, content=clip(tmp_path, name), headers=writer).status_code == 200
                once = frames()
                assert c.post(P, params={**part, "bounce": True}, headers=writer).status_code == 200
                assert 3 <= once <= 7 and once < frames() <= 2 * once, (name, once, frames())
            assert c.post(P, params={**whole, "size": 0.2, "end": 0.05, "bounce": True}, headers=writer).status_code == 200  # a single picture
            shown = [p for p in c.get(BASE + "/notebook/projects", headers=auth()).json()["items"] if p["own"]]
            assert shown[0]["crop"]["size"] == 0.2 and c.get(P + "/robotfight/original", headers=auth()).headers["content-type"] == "video/mp4"
            for bad in (b"#EXTM3U\nhttp://x.example/a.ts", b"GIF89a broken", b"\0\0\0\x18ftypmp42" + bytes(50)):
                assert c.post(P, params=whole, content=bad, headers=writer).status_code == 422
            assert c.post(P, params={**whole, "name": "!!"}, content=b"x", headers=writer).status_code == 422
            assert len(list((config.data_dir / "products").iterdir())) == 1
            assert c.post(P + "/robotfight/delete", headers=writer).status_code == 200
            assert page(store, old)["projects"] == [] and c.post(P + "/robotfight/delete", headers=writer).status_code == 404
    finally:
        archive._own = []


def test_connecting_targets_keeps_others_and_hides_keys(tmp_path):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("setup_targets", Path(__file__).parents[1] / "scripts/setup_command_targets.py")
    setup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup)
    gbox = tmp_path / "gbox"
    gbox.write_text("g-key")
    (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "lamps", "kind": "mcp", "url": "http://x/mcp"}]}))
    assert setup.write(tmp_path, "p-key", gbox) == ["pinebox", "gbox", "lamps"] == setup.write(tmp_path, "p-key", gbox)
    assert "p-key" not in (tmp_path / "targets.json").read_text()
    center = commands.CommandCenter(None, tmp_path / "targets.json")
    assert all(t["ready"] for t in center.describe())
    assert center._headers(center.targets()["pinebox"]) == {"Authorization": "Bearer p-key"}


def test_deleting_for_good_takes_the_note_and_its_recording(tmp_path, store, monkeypatch):
    home, data = tmp_path / "recordings", tmp_path / "data"
    folder = home / "Clip_B1FB" / "20261229115000"
    folder.mkdir(parents=True)
    for name in ("20261229115000.ogg", "0001.opus", "session.json"):
        (folder / name).write_bytes(b"x")
    neighbour = home / "Clip_B1FB" / "20261229120000"
    neighbour.mkdir()
    (data / "transcripts" / "clip1").mkdir(parents=True)
    row = {"id": "clip1", "device_id": "Clip_B1FB", "session_id": folder.name, "path": str(folder / "20261229115000.ogg"),
           "digest": "d", "size": 1, "duration": 1, "metadata": {}}
    store.index(row, {"text": "Why is Stage Fright not recording"})
    say(store, "keep this one", key="other")
    pid = "recording:clip1"
    with store.connection() as db:
        archive.update(db, pid, {"page": "<p>Edited</p>"}, "user")
        db.execute("UPDATE prompts SET parent=? WHERE id='capture:other'", (pid,))
        db.execute("INSERT INTO jobs VALUES('j','transcribe','clip1',NULL,'j','{}','transcribing',0,0,NULL,1,1,1)")
    with pytest.raises(StoreConflict):
        store.delete_history(pid, "user", data, home, page=True)
    assert page(store, pid)
    with store.connection() as db:
        db.execute("UPDATE jobs SET state='complete'")
    # Files that may not be removed are reported and tried again, never called gone.
    with monkeypatch.context() as m:
        m.setattr("pinespeak.store.shutil.rmtree", lambda *_: (_ for _ in ()).throw(PermissionError("read-only")))
        assert store.delete_history(pid, "user", data, home, page=True)["files_left"] is True
    assert folder.is_dir() and page(store, pid) is None and page(store, "capture:other")["parent"] is None
    assert store.clean_deleted(data, home) == []
    assert not folder.exists() and neighbour.is_dir() and not (data / "transcripts" / "clip1").exists()
    # It stays gone: after a restart, a new sync of the same recording, and in Trash.
    store = Store(store.path)
    assert store.index(row, {"text": "Why is Stage Fright not recording"}) is False
    assert listing(store) == ["keep this one"] and store.list_entries(trash="only")["items"] == []
    with pytest.raises(StoreConflict):
        store.trash("clip1", "user", restore=True)
    with store.connection() as db:
        held = " ".join(str(tuple(r)) for t in ("recordings", "revisions", "prompts", "prompt_revisions") for r in db.execute("SELECT * FROM " + t))
    assert "Stage Fright" not in held and "Edited" not in held
    # A path outside the recordings folder is never touched.
    outside = tmp_path / "outside" / "s9"
    outside.mkdir(parents=True)
    store.index({**row, "id": "odd", "session_id": "s9", "path": str(outside / "a.ogg")}, {"text": "odd"})
    store.delete_history("recording:odd", "user", data, home, page=True)
    assert outside.is_dir()


def test_deleting_several_pages_at_once(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as c:
        writer = auth("write-test-token")
        ids = [c.post(BASE + "/notebook/pages", json={"title": t, "page": "<p>x</p>"}, headers=writer).json()["id"] for t in "abc"]
        say(app.state.store, "spoken through Nabu", key="nabu")
        assert c.post(BASE + "/notebook/delete", json={"ids": ids[:1]}, headers=auth()).status_code == 403
        got = c.post(BASE + "/notebook/delete", json={"ids": [*ids[:2], "capture:nabu", "note:never"]}, headers=writer).json()
        assert got == {"deleted": [*ids[:2], "capture:nabu", "note:never"], "kept": [], "files_left": 0}
        assert [i["id"] for i in c.get(BASE + "/notebook/pages", headers=auth()).json()["items"]] == [ids[2]]
        assert c.get(BASE + "/notebook/pages?view=removed", headers=auth()).json()["items"] == []


def test_status_bar_reports_devices_activity_and_controls(config, tmp_path, monkeypatch):
    from pinespeak import devices
    table = tmp_path / "tcp"
    table.write_text("  sl  local_address rem_address   st tx_queue\n"
                     "   0: F601590A:C95A CD01590A:29CC 01 0:0\n   1: F601590A:C08E A101590A:17A5 06 0:0\n")
    assert devices.held_open("10.89.1.205", 10700, table) is True
    assert devices.held_open("10.89.1.161", 6053, table) is False  # closing, not open
    assert devices.held_open("10.89.1.161", 6053, tmp_path / "missing") is None

    asked, down = [], set()

    def answer(request):
        asked.append((request.method, str(request.url), dict(request.headers)))
        if request.url.port in down:
            raise httpx.ConnectError("down")
        if request.url.path == "/status":
            return httpx.Response(200, json={"ports": {"spark-agent": True, "comfyui": False}, "mem_avail_gb": 11})
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"data": {"state": "IDLE", "battery": 93}})
        return httpx.Response(200, json={})
    real = httpx.AsyncClient
    monkeypatch.setattr(devices.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(devices, "held_open", lambda host, port: port == 10700)
    key = tmp_path / "key"
    key.write_text("pine-secret")
    config.pinecam_status_dir = str(tmp_path)
    (tmp_path / "pinelink_battery.json").write_text(json.dumps({"live_seen_at": time.time() - 5}))
    app = create_app(config, start_worker=False, mount_mcp=False)
    app.state.worker.commands.targets = lambda: {
        "pinebox": {"id": "pinebox", "url": "http://127.0.0.1:8096", "lifeboat_url": "http://127.0.0.1:8099", "token_file": str(key)},
        "gbox": {"id": "gbox", "url": "http://127.0.0.1:8766/mcp", "token_file": str(key)}}
    with TestClient(app) as c:
        D, writer = BASE + "/notebook/devices", auth("write-test-token")
        got = {i["id"]: i for i in c.get(D, headers=auth()).json()["items"]}
        assert {k: v["state"] for k, v in got.items() if k not in ("pendant", "speech")} == {
            "nabu": "off", "pinevoice": "on", "pinebox": "part", "pinecam": "on", "gbox": "on"}
        assert "comfyui" in got["pinebox"]["summary"] and "pine-secret" not in json.dumps(got)
        assert not any("authorization" in h or "x-lifeboat-key" in h for _, _, h in asked)  # looking never sends a key
        assert c.post(D + "/pinebox/reconnect", json={}, headers=auth()).status_code == 403
        assert c.post(D + "/pinecam/reconnect", json={}, headers=writer).status_code in (403, 404)
        gadgets = devices.Devices(app.state.store, app.state.worker, types.SimpleNamespace(status=lambda: {"mode": "assistant", "active_pc_name": None, "last_dictation_at": None}),
                                  app.state.worker.commands, config)

        async def restart():
            said = await gadgets.act("nabu", "reconnect")
            with pytest.raises(commands.CommandError):
                gadgets._restart = asyncio.create_task(asyncio.sleep(5))
                await gadgets.act("nabu", "reconnect")
            gadgets._restart.cancel()
            await gadgets._restarting("http://127.0.0.1:8099/restart/homeassistant", "pine-secret", "Nabu")
            return said
        assert asyncio.run(restart()) == "Home Assistant is restarting"
        method, url, headers = asked[-1]
        assert (method, url, headers["x-lifeboat-key"]) == ("POST", "http://127.0.0.1:8099/restart/homeassistant", "pine-secret")

        # The rolling record: newest lines, then only what is new, without keys or polling.
        devices.listen()
        first = c.get(BASE + "/notebook/activity", headers=auth()).json()
        say(app.state.store, "remember the milk", key="milk2")
        log = __import__("logging").getLogger("pinespeak.test")
        log.warning('Pine Box said token="abcd1234efgh" is wrong')
        log.warning('HTTP Request: GET http://127.0.0.1:5000/x "HTTP/1.1 200 OK"')
        new = c.get(BASE + "/notebook/activity", params={"after": first["cursor"]}, headers=auth()).json()
        words = "\n".join(i["text"] for i in new["items"])
        assert 'Heard: "remember the milk"' in words and "abcd1234" not in words and "***" in words and "127.0.0.1:5000/x" not in words
        assert c.get(BASE + "/notebook/activity", params={"after": new["cursor"]}, headers=auth()).json()["items"] == []
        assert c.get(BASE + "/notebook/activity", headers={}).status_code == 401
        assert c.get(D + "/pendant/log", headers=auth()).status_code == 200 and c.get(D + "/nothing/log", headers=auth()).status_code == 404


def test_the_player_is_told_which_computers_heard_and_transcribed_a_clip(tmp_path, store):
    from pinespeak import archive
    for rid, session in (("clip1", "s1"), ("clip2", "s2"), ("clip3", "s3")):
        store.index({"id": rid, "device_id": "Clip", "session_id": session, "path": str(tmp_path / rid), "digest": rid, "size": 1,
                     "duration": 1, "metadata": {}}, {"text": "words " + rid})
    with store.connection() as db:
        for session, winner in (("s1", "handy/parakeet-tdt-0.6b-v3-int8"), ("s2", "gpu-large-v3-turbo")):
            db.execute("DELETE FROM dictation_traces WHERE session_id=?", (session,))
            need = {r["name"]: 0 if "INT" in r["type"].upper() or "REAL" in r["type"].upper() else "x"
                    for r in db.execute("PRAGMA table_info(dictation_traces)") if r["notnull"] and r["dflt_value"] is None and not r["pk"]}
            row = {**need, "session_id": session, "client_name": "PineBox@DESK", "asr_winner": winner}
            db.execute(f"INSERT INTO dictation_traces({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
        assert archive.clip(db, "recording:clip1") == {"near": "DESK", "by": "DESK", "model": "handy/parakeet-tdt-0.6b-v3-int8"}
        assert archive.clip(db, "recording:clip2")["by"] == "Spark"
        assert archive.clip(db, "recording:clip3")["near"] is None
        assert archive.clip(db, "capture:none")["by"] == "Spark"


def test_entries_say_which_pc_and_program_they_went_to(store):
    say(store, "for the editor please", key="one")
    say(store, "nowhere in particular here", key="two")
    store.trace_upsert("one", client_name="PineBox@DESK", target_app="main.py - pineSpeak - Visual Studio Code")
    assert (page(store, "capture:one")["pc"], page(store, "capture:one")["app"]) == ("DESK", "Visual Studio Code")
    assert page(store, "capture:two")["pc"] is None and page(store, "capture:two")["app"] == "PineSpeak"
    for window, name in (("docbox - docBox - Antigra...", "Antigravity"), ("Pinespeak - pineSpeak - A...", "Antigravity"), ("Analyzing Gbox Spark Task...", "Antigravity"), ("Something else that was cut o...", "Other windows"),
                         ("pink", "Other windows"), ("Antigravity", "Antigravity"), ("(Unsaved) - Blender 4.5.18 LTS", "Blender"), ("ChatGPT \u2014 Mozilla Firefox", "Mozilla Firefox"),
                         ("Alex & x - YouTube - Brave", "Brave"), ("New folder - File Explorer", "File Explorer"), ("", None)):
        assert archive.app_name(window) == name, window
    assert page(store, "capture:one")["where"] == {"app": "Visual Studio Code", "project": "pineSpeak", "tab": "main.py", "pc": "DESK", "how": None}
    assert page(store, "capture:two")["where"] == {"app": "PineSpeak", "project": None, "tab": None, "pc": None, "how": "said"}
    # The project a window is open on is what the words are about, and each part can be searched for.
    say(store, "make the timeline longer", key="three")
    store.trace_upsert("three", client_name="PineBox@NUC", target_app='A "new" tab - vidBox - Visual Studio Code')
    say(store, "the vidbox timeline again", key="four")
    three = page(store, "capture:three")
    assert three["projects"] == ["vidbox"] and three["where"]["tab"] == 'A "new" tab'
    with store.connection() as db:
        find = lambda q="", **more: sorted(i["id"][8:] for i in archive.listing(db, q=q, **more)["items"])
        assert find('program:"visual studio code"') == ["one", "three"] and find('project:"pineSpeak"') == ["one"]
        assert find('project:"vidBox"') == ["four", "three"] == find(project="vidbox")
        assert find('tab:"A \\"new\\" tab"') == ["three"] and find('pc:"DESK"') == ["one"] and find('pc:"DESK" timeline') == []
        assert find('program:"Visual Studio Code" longer') == ["three"] and find('program:"Visual') == []
        assert find(view="projects") == ["four", "one", "three"] and find(view="requests") == ["two"]
        assert archive.days(db, view="projects")["counts"]["projects"] == 3
        # What the widget's list offers as icons, and each finds as many as it says.
        got = archive.kinds(db)
        assert got["programs"] == [{"name": "PineSpeak", "count": 2}, {"name": "Visual Studio Code", "count": 2}]
        assert {"name": "vidbox", "count": 2} in got["products"] and "vidBox" not in [p["name"] for p in got["projects"]]
        assert got["views"]["all"] == 4 and got["views"]["requests"] == 1
        assert all(len(find(f'program:"{p["name"]}"')) == p["count"] for p in got["programs"])
        assert all(len(find(project=p["name"])) == p["count"] for p in got["products"])
        archive.update(db, "capture:three", {"projects": []}, "test")
        assert archive.get(db, "capture:three")["projects"] == [] and find(project="vidbox") == ["four"]
    with store.connection() as db:  # the pendant alone, with no computer to take the words
        assert find(project=archive.AWAY) == []
        db.execute("UPDATE prompts SET source='clip',logged_at=logged_at-60 WHERE id='capture:two'")
        assert find(project=archive.AWAY) == ["two"] and archive.days(db, project=archive.AWAY)["items"][0]["count"] == 1
    alone = {"app": None, "pc": None, "delivered": None, "board": 0, "source": "clip", "logged_at": time.time() - 60}
    assert archive.where(alone) == {"app": "On the go", "project": None, "tab": None, "pc": None, "how": "away"}
    assert archive.where({**alone, "logged_at": time.time()}) is None  # still being handed to a computer
    assert archive.where({**alone, "source": "note", "board": 1})["how"] == "written"
    for window, app, project, tab in (("Pinebox App Performance Optimization - pinevoice-stack - Antigravity", "Antigravity", "pinevoice-stack", "Pinebox App Performance Optimization"),
                                      ("docbox - docBox - Antigra...", "Antigravity", "docBox", "docbox"), ("Analyzing Gbox Spark Task...", "Antigravity", None, "Analyzing Gbox Spark Task..."),
                                      ("Antigravity", "Antigravity", None, None), ("a - b.py - my-app - Visual Studio Code", "Visual Studio Code", "my-app", "a - b.py"),
                                      ("Song \u2014 live - YouTube - Brave", "Brave", None, "Song \u2014 live - YouTube"), ("gboxAvatar", None, None, "gboxAvatar")):
        got = archive.where({"app": window, "pc": "PineLink-Nabu@DESK", "delivered": "nabu_inserted"})
        assert got == {"app": app, "project": project, "tab": tab, "pc": "DESK", "how": "typed"}, window
    assert archive.where({"app": None, "pc": "PineBox@DESK", "delivered": "clipboard_fallback"}) == {"app": None, "project": None, "tab": None, "pc": "DESK", "how": "copied"}


def test_the_transition_design_is_shared_and_pages_can_differ(config):
    share = config.data_dir.parent / "share"
    share.mkdir()
    (share / "a.ttf").write_bytes(font("Neon"))
    config.font_dirs = (share,)
    app, url, writer = create_app(config, start_worker=False, mount_mcp=False), BASE + "/notebook/transition", auth("write-test-token")
    part = {"on": True, "start": 100, "length": 600, "x": 0, "y": -40}
    design = {"on": True, "place": "left", "size": 100, "colour": "#a3a5a6", "time_font": "Neon", "day_font": "Bfont", "seconds": True, "hour24": False,
              "month": "month", "motion": "roll", "landing": "soft", "speed": 100, "parts": {k: part for k in ("month", "digits", "ampm", "line", "day", "spread", "icons", "spoken", "words")}}
    with TestClient(app) as c:
        assert c.get(url, headers=auth()).json() == {"design": None, "pages": {}}
        assert c.post(url, json=design, headers=auth()).status_code == 403
        assert c.post(url, json=design, headers=writer).json()["design"] == design
        assert any((config.data_dir / "fonts").glob("*.ttf"))  # kept, for when the font folder is away
        older = {**design, "parts": {k: v for k, v in design["parts"].items() if k != "icons"}}  # a window from before the icons
        assert c.post(url, json=older, headers=writer).json()["design"]["parts"]["icons"] == {"on": True, "start": 2900, "length": 900, "x": 0, "y": 0}
        c.post(url, json=design, headers=writer)
        for bad in ({"colour": "red;}"}, {"time_font": 'x"; color:red'}, {"speed": 0}, {"parts": {}}, {"extra": 1}):
            assert c.post(url, json={**design, **bad}, headers=writer).status_code == 422, bad
        assert c.post(url + "/page", json={"id": "capture:one", "on": False}, headers=writer).json()["pages"] == {"capture:one": False}
        assert c.get(url, headers=auth()).json() == {"design": design, "pages": {"capture:one": False}}
        assert c.post(url + "/page", json={"id": "capture:one", "on": None}, headers=writer).json()["pages"] == {}


def test_the_fonts_of_titles_and_text_are_shared_and_pages_can_differ(config):
    share = config.data_dir.parent / "share"
    share.mkdir()
    (share / "a.ttf").write_bytes(font("Neon"))
    config.font_dirs = (share,)
    app, url, writer = create_app(config, start_worker=False, mount_mcp=False), BASE + "/notebook/lettering", auth("write-test-token")
    with TestClient(app) as c:
        assert c.get(url, headers=auth()).json() == {"all": {}, "pages": {}}
        assert c.post(url, json={"title_font": "Neon"}, headers=auth()).status_code == 403
        assert c.post(url, json={"title_font": "Neon", "body_size": 18}, headers=writer).json()["all"] == {"title_font": "Neon", "body_size": 18}
        assert any((config.data_dir / "fonts").glob("*.ttf"))  # kept, for when the font folder is away
        assert c.post(url, json={"id": "capture:one", "title_size": 60}, headers=writer).json() == {
            "all": {"title_font": "Neon", "body_size": 18}, "pages": {"capture:one": {"title_size": 60}}}
        for bad in ({"title_font": 'x"; color:red'}, {"title_size": 5}, {"body_size": 400}, {"extra": 1}, {"id": "../x"}):
            assert c.post(url, json=bad, headers=writer).status_code == 422, bad
        assert c.post(url, json={"id": "capture:one"}, headers=writer).json()["pages"] == {}
        assert c.post(url, json={}, headers=writer).json() == {"all": {}, "pages": {}}


def test_the_pendant_can_speak_into_the_open_page(config):
    with TestClient(create_app(config, start_worker=False, mount_mcp=False)) as c:
        for on in (True, False):
            r = c.post(BASE + "/notebook/dictating", json={"on": on, "speakers": False, "pendant": True}, headers=auth("write-test-token"))
            assert r.status_code == 200 and r.json() == {"on": on}


def test_programs_keep_their_icon_under_the_name_entries_show(config):
    app, url = create_app(config, start_worker=False, mount_mcp=False), BASE + "/notebook/programs"
    icon = base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes(40)).decode()
    with TestClient(app) as c:
        add = lambda window, icon=icon, token="write-test-token": c.post(url, headers=auth(token), json={"window": window, "icon": icon})
        assert add("a.py - b - Visual Studio Code").json() == {"name": "Visual Studio Code"}
        assert add("x - Blender 4.5.18 LTS").status_code == add("pink").status_code == 200
        assert add("y", base64.b64encode(bytes(60)).decode()).status_code == 422
        items = c.get(url, headers=auth("write-test-token")).json()["items"]
        assert items["Visual Studio Code"] == items["pink"] == icon and len(items) == 3


def test_no_function_of_the_window_replaces_another():
    """The browser takes the last of two functions with one name and says nothing."""
    import re
    from collections import Counter
    from pathlib import Path
    page = (Path(__file__).parents[1] / "pinespeak/static/notebook.html").read_text(encoding="utf-8")
    names = Counter(re.findall(r"^(?:async )?function (\w+)", page, re.M))
    assert len(names) > 100 and [n for n, many in names.items() if many > 1] == []


def test_a_trimmed_picture_keeps_its_width(store):
    img = '<img src="data:image/png;base64,AAAA" data-file="' + "a" * 32 + '" width="%s">'
    with store.connection() as db:
        assert 'width="640"' in archive.create(db, "<p>Look" + img % 640 + "</p>", "A")["page"]
        assert "width" not in archive.create(db, "<p>Look" + img % "100%" + "</p>", "B")["page"]


def test_a_paragraph_knows_what_it_was_spoken_as(store):
    say(store, "First thought", key="one")
    say(store, "Second thought is an idea", key="two")
    with store.connection() as db:
        page = archive.create(db, "<p>Mine</p>", "Thoughts")["id"]
        said = [r["id"] for r in db.execute("SELECT id FROM prompts WHERE source!='note' ORDER BY seq")]
        db.execute("INSERT INTO prompt_files VALUES('" + "a" * 32 + "',?,'b','','','Screenshot 1.png','Pictures',1,'c',1)", (said[0],))
        archive.update(db, page, {"page": f'<p>Mine</p><p data-said="{said[0]}">First thought</p><p data-said="x:1" data-evil="1">Second</p><div data-said="{said[1]}">x</div>'}, "me")
        for pid in said:
            archive.put_inline(db, pid, page)
        kept = archive.get(db, page)
        assert kept["page"].count("data-said") == 1 and f'<p data-said="{said[0]}">' in kept["page"] and "data-evil" not in kept["page"]
        assert kept["text"].split() == ["Mine", "First", "thought", "Second", "x"]  # no note among the words
        assert [f["name"] for f in kept["files"]] == ["Screenshot 1.png"]  # its screenshot came along
        notes = archive.said_in(db, page)
        assert [n["id"] for n in notes] == said and [n["idea"] for n in notes] == [False, True] and archive.said_in(db, said[0]) == []
        assert notes[0]["title"] == ""
        archive.update(db, said[0], {"title": "Walking around"}, "me")
        assert archive.said_in(db, page)[0]["title"] == "Walking around"
