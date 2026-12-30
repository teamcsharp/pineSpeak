import asyncio
import json
import time
from datetime import datetime

import httpx
import pytest

from pinespeak import archive, clips, commands, reminders
from pinespeak.store import Store

NOW = datetime(2026, 12, 29, 10, 0).timestamp()  # a Tuesday


@pytest.mark.parametrize("said,at", [
    ("remind me in 20 minutes to check the oven", (29, 10, 20)),
    ("remind me in half an hour to stretch", (29, 10, 30)),
    ("remind me in two hours", (29, 12, 0)),
    ("remind me in an hour and a half", (29, 11, 30)),
    ("remind me at 5 to call mom", (29, 17, 0)),
    ("reminder, tomorrow at 3 pm call the bank", (30, 15, 0)),
    ("remind me tomorrow to call the bank", (30, 9, 0)),
    ("remind me tomorrow morning at 8:30", (30, 8, 30)),
    ("remind me tonight to lock up", (29, 20, 0)),
    ("remind me on Thursday at noon", (31, 12, 0)),
    ("remind me at 9 am to stretch", (30, 9, 0)),
    ("remind me on December 31st at five thirty pm", (31, 17, 30)),
    ("remind me this evening at 7", (29, 19, 0)),
    ("tell me later in 3 days to look again", (32, 10, 0)),
])
def test_the_time_a_reminder_names(said, at):
    day, hour, minute = at
    want = datetime(2026, 12, 29, hour, minute).timestamp() + (day - 29) * 86400
    assert reminders.when(said, NOW) == want, datetime.fromtimestamp(reminders.when(said, NOW) or 0)


@pytest.mark.parametrize("said", ["reminder the firmware needs 5 items", "for later look at 3 posters", "remind me to fix the station",
                                  "reminder she met by 3 people", "reminder version 1.0.5 is out", ""])
def test_no_time_is_made_up(said):
    assert reminders.when(said, NOW) is None


def test_the_words_without_their_opening():
    assert reminders.words("to call mom at 5", NOW) == "Call mom at 5"
    assert reminders.words("in 20 minutes to check the oven", NOW) == "Check the oven"
    assert reminders.words("tomorrow at 3 pm that the bank is closed", NOW) == "The bank is closed"
    assert reminders.words("tomorrow", NOW) == "Tomorrow"


def log(store, key, text, at=None):
    store.save_capture(key, "nabu", [(key, text)], complete=True, started_at=at or time.time())
    with store.connection() as db:
        return archive.get(db, "capture:" + key)


def test_reminders_are_a_list_of_their_own_and_come_up_once(tmp_path):
    store = Store(tmp_path / "pinespeak.db")
    past = time.time() - 600
    item = log(store, "r1", "Remind me in 5 minutes to check the oven.", past)
    assert item["reminder"] and item["text"] == "Check the oven." and abs(item["due"] - past - 300) < 1 and item["original"].startswith("Remind me")
    idle = log(store, "r2", "For later, look at the shelf")
    assert idle["reminder"] and idle["due"] is None
    with store.connection() as db:
        assert {i["id"] for i in archive.listing(db, view="reminders")["items"]} == {"capture:r1", "capture:r2"}
        assert archive.days(db)["counts"]["reminders"] == 2 and archive.listing(db, view="requests")["total"] == 0
    due = reminders.Due(store)
    assert due.claim(idle_seconds=900) == []  # nobody is at that computer
    assert [d["text"] for d in due.claim(idle_seconds=1)] == ["Check the oven."]
    due._looked = 0
    assert due.claim(1) == []
    with store.connection() as db:
        db.execute("UPDATE prompts SET reminded_at=? WHERE id='capture:r1'", (time.time() - 4000,))
    due._looked = 0
    assert len(due.claim(1)) == 1  # nobody answered it
    with store.connection() as db:
        later = archive.update(db, "capture:r1", {"due": time.time() - 1}, "test")
        assert later["due"] and not later["done"]
    due._looked = 0
    assert len(due.claim(1)) == 1
    with store.connection() as db:
        assert archive.update(db, "capture:r1", {"done": True}, "test")["done"]
        assert archive.days(db)["counts"]["reminders"] == 1
        made = archive.update(db, archive.create(db, "<p>call mom tomorrow at 9 am</p>")["id"], {"reminder": True}, "test")
        assert made["reminder"] and made["due"] > time.time()
        assert archive.update(db, made["id"], {"reminder": False}, "test")["reminder"] is False
    due._looked = 0
    assert due.claim(1) == []


@pytest.mark.parametrize("said,head,items", [
    ("Check the oven.", None, ["Check the oven"]), ("Buy milk, eggs and bread.", None, ["Buy milk", "Buy eggs", "Buy bread"]),
    ("Call mom and buy milk", None, ["Call mom", "Buy milk"]), ("Groceries: milk, eggs, chicken and rice", "Groceries", ["Milk", "Eggs", "Chicken", "Rice"]),
    ("First, fix the door. Second, wash the car. Then call Tom.", None, ["Fix the door", "Wash the car", "Call Tom"]),
    ("1. Fix the sink 2. Paint the wall", None, ["Fix the sink", "Paint the wall"]),
    ("Order the green filament, and to measure the drawer", None, ["Order the green filament", "Measure the drawer"]),
    ("Email Bob about the U.S. trip", None, ["Email Bob about the U.S. trip"]), ("Pick up the kids and Sarah", None, ["Pick up the kids and Sarah"]),
    ("Go to the store, because we are out of milk", None, ["Go to the store, because we are out of milk"]),
    ("Tell Tom, Bob and Ann that dinner is late", None, ["Tell Tom, Bob and Ann that dinner is late"])])
def test_what_was_said_becomes_a_to_do_list(said, head, items):
    assert reminders.steps(said) == {"head": head, "items": items}


def test_titles_do_not_say_remind_me():
    assert [reminders.titled(t) for t in ("Remind Me to Check Oven", "Reminder: Oven Check", "Reminder System Design", "Reminder")] == ["Check Oven", "Oven Check", "Reminder System Design", "Reminder"]


def test_a_models_list_only_counts_with_the_words_that_were_said():
    said = "get the car washed and also the kitchen needs milk and eggs"
    good = {"head": "", "items": ["Get the car washed", "the kitchen needs milk", "the kitchen needs eggs"]}
    assert reminders.checked(said, good)["items"][1] == "The kitchen needs milk"
    assert reminders.checked(said, {"head": "", "items": ["Get the car washed"]}) is None  # left out the kitchen
    assert reminders.checked(said, {"head": "", "items": good["items"] + ["Buy butter"]}) is None
    assert reminders.checked(said, {**good, "head": "To-do list"})["head"] is None and reminders.checked(said, {**good, "head": "Kitchen"})["head"] is None
    assert reminders.checked("at the hardware store I need screws and paint", {"head": "hardware store", "items": ["screws", "paint"]})["head"] == "Hardware store"
    assert reminders.checked(said, {"items": None}) is None and reminders.checked(said, []) is None


@pytest.mark.parametrize("said,kept", [("Can you remind me to call Tom", True), ("So, remind me to call Tom", True), ("I need you to remind me to call Tom", True),
                                       ("You remind me of my brother", False), ("That will remind me to call", False)])
def test_ways_to_ask_for_a_reminder(tmp_path, said, kept):
    item = log(Store(tmp_path / "pinespeak.db"), "w1", said)
    assert item["reminder"] is kept and (not kept or item["text"] == "Call Tom" and item["steps"]["items"] == ["Call Tom"])


def test_the_newest_reminder_is_reported_until_done(tmp_path):
    store = Store(tmp_path / "pinespeak.db")
    log(store, "n1", "An ordinary note about nothing")
    newest = lambda: archive.days(db)["reminded"]
    with store.connection() as db:
        assert newest() == 0
    item = log(store, "n2", "Remind me to buy milk, eggs and bread")
    with store.connection() as db:
        assert newest() > 0
        ticked = archive.update(db, item["id"], {"page": '<p data-tag="todo" data-done="1">Buy milk</p><p data-tag="todo">Buy eggs</p>'}, "test")
        assert ticked["steps"] is None and 'data-done="1"' in ticked["page"]
        archive.update(db, item["id"], {"done": True}, "test")
        assert newest() == 0


def test_reminder_alone_takes_the_next_thing_said(tmp_path):
    store = Store(tmp_path / "pinespeak.db")
    now = time.time()
    log(store, "a1", "Reminder.", now - 20)
    item = log(store, "a2", "Buy filament tomorrow at noon", now - 10)
    assert item["reminder"] and item["due"] and not item["idea"]


@pytest.mark.parametrize("said,song", [
    ("Play marsh pipe.", ("marsh pipe", True)), ("play Marsh Pipe by Macroblank next", ("Marsh Pipe by Macroblank", False)),
    ("queue up some night drive please", ("some night drive", False)), ("Play Mr. Blue Sky. And say hello.", ("Mr. Blue Sky", True)),
    ("play some music", ("", True)), ("what do you think of rain", None), ("skip this song", None), ("play the next song", None)])
def test_songs_asked_for(said, song):
    assert commands.song_in(said) == song


class Station:
    """Pine Box as PineSpeak sees it."""
    def __init__(self, upstairs=True):
        self.calls, self.paused, self.upstairs = [], True, upstairs

    def __call__(self, request):
        path, body = request.url.path, json.loads(request.content or b"{}")
        self.calls.append((request.method, path, body))
        if path == "/api/music/search":
            return httpx.Response(200, json={"results": [{"id": "x1", "title": "Marsh Pipe", "artist": "Macroblank"}] if "marsh" in str(request.url) else [{"id": "z", "title": "Other", "artist": "None"}]})
        if path == "/api/radio/pause":
            self.paused = body.get("paused", self.paused)
            return httpx.Response(200, json={"paused": self.paused})
        if path == "/api/radio/music":
            return httpx.Response(200, json={"fm": True, "music_muted": False})
        if path == "/api/dj/upstairs" and not self.upstairs:
            return httpx.Response(502, json={"detail": "nothing to say"})
        return httpx.Response(200, json={"id": "p1", "ok": True})


@pytest.fixture
def center(tmp_path, monkeypatch):
    targets = tmp_path / "targets.json"
    targets.write_text(json.dumps({"targets": [{"id": "pinebox", "url": "http://station"}]}))
    real = httpx.AsyncClient
    def use(station):
        monkeypatch.setattr(commands.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(station), **{a: b for a, b in k.items() if a in ("headers", "timeout")}))
        return commands.CommandCenter(Store(tmp_path / "pinespeak.db"), targets)
    return use


def preview(center, text):
    found = asyncio.run(center.preview(text))
    return found and (found["command"]["target"], found["sent"])


def test_where_launch_words_go(center):
    c = center(Station())
    assert preview(c, "To the DJ's. Play marsh pipe.") == ("djs", "Play marsh pipe.")
    assert preview(c, "to the D.J.s, talk about the rain") == ("radio", "Message from upstairs: talk about the rain")
    assert preview(c, "tell the DJs to be nice")[0] == "radio"
    assert preview(c, "To the DJs, skip this song") == ("pinebox", "skip this song")
    assert preview(c, "Command, to the DJs, play marsh pipe") == ("djs", "play marsh pipe")
    assert preview(c, "Command, turn off the lamp") == ("pinebox", "turn off the lamp")
    assert preview(c, "Command line tools are useful here") is None
    assert preview(c, "Remind me at 5 to call mom")[0] == "reminders"
    assert preview(c, "He reminded me of the DJs") is None


def test_a_song_for_the_djs(center):
    station = Station()
    reply = asyncio.run(center(station).send("djs", "Play marsh pipe."))
    assert reply == "Playing Marsh Pipe by Macroblank. The DJs have the message from upstairs" and station.paused is False
    done = [(p, b) for m, p, b in station.calls if m == "POST"]
    assert [p for p, _ in done] == ["/api/radio/pause", "/api/dj/request", "/api/dj/upstairs", "/api/dj/upstairs", "/api/dj/upstairs/p1/recut"]
    assert done[1][1] == {"q": "marsh pipe", "id": "x1", "now": True}
    assert done[4][1]["air"] and done[4][1]["text"].startswith("Message from upstairs. Play marsh pipe. That is Marsh Pipe by Macroblank")


def test_a_song_when_upstairs_is_silent_or_unknown(center):
    station = Station(upstairs=False)
    c = center(station)
    assert "The DJs have the message" in asyncio.run(c.send("djs", "Play marsh pipe"))
    assert station.calls[-1][1] == "/api/dj/topics"
    station.calls.clear()
    with pytest.raises(commands.CommandError, match="no song like"):
        asyncio.run(c.send("djs", "Play qwerty"))
    assert not any(p == "/api/dj/request" for _, p, _ in station.calls)


def test_launch_words_reach_a_library_made_before_them(tmp_path):
    store = Store(tmp_path / "pinespeak.db")
    with store.connection() as db:
        db.execute("DELETE FROM voice_commands WHERE id IN ('djs','reminder','command')")
        db.execute("UPDATE voice_commands SET triggers=? WHERE id='radio'", (json.dumps(["to the radio", "to the DJs"]),))
        db.execute("DELETE FROM library_metadata WHERE key='voice_commands_launch_words'")
        commands.initialize(db)
        have = {c["id"]: c for c in commands.listing(db)}
    assert {"djs", "reminder", "command"} <= set(have) and have["radio"]["triggers"] == ["to the radio"]


def test_the_rolling_clipboard(tmp_path):
    store = Store(tmp_path / "pinespeak.db")
    with store.connection() as db:
        macro = clips.add(db, "ssh spark", name="Spark", kept=True)
        for n in range(clips.ROLLING + 5):
            clips.add(db, f"copy {n}", html=f"<b onclick=x()>copy {n}</b>")
        assert clips.add(db, "ssh spark")["id"] == macro["id"]
        items = clips.listing(db)
        assert items[0]["name"] == "Spark" and items[0]["kept"] and len(items) == clips.ROLLING + 1
        assert items[1]["text"] == f"copy {clips.ROLLING + 4}" and "onclick" not in items[1]["html"]
        clips.change(db, macro["id"], removed=True)
        with pytest.raises(KeyError):
            clips.change(db, macro["id"], removed=True)


def test_the_manager_and_topics(center):
    station = Station()
    c = center(station)
    assert preview(c, "From the manager. I want to rip out all the water pipes") == ("manager", "I want to rip out all the water pipes")
    assert preview(c, "From the manager's office, put copper in")[0] == "manager"
    assert preview(c, "From the managers I know, few would") is None
    assert preview(c, "Topic, why do cats purr?") == ("radio", "why do cats purr?") and preview(c, "Add topic: rain")[0] == "radio"
    assert preview(c, "Topics like this are hard") is None
    reply = asyncio.run(c.send("manager", "rip out the pipes"))
    assert reply.startswith("On the radio: the manager") and station.paused is False
    done = [(p, b) for m, p, b in station.calls if m == "POST"]
    assert [p for p, _ in done] == ["/api/radio/pause", "/api/dj/upstairs", "/api/dj/upstairs", "/api/dj/upstairs/p1/recut"]
    assert done[3][1] == {"text": "Rip out the pipes", "air": True}
    assert "next topic" in asyncio.run(center(Station(upstairs=False)).send("manager", "rip out the pipes"))


def test_radio_messages_stay_out_of_the_prompts(tmp_path):
    store = Store(tmp_path / "pinespeak.db")
    with store.connection() as db:
        for n, (text, target, state) in enumerate((("fix the menu", None, None), ("rip out the pipes", "manager", "done"), ("why cats purr", "radio", "late"))):
            pid = archive.create(db, "<p>" + text + "</p>")["id"]
            if target:
                db.execute("INSERT INTO command_runs VALUES(?,?,'x','x',?,?,?,NULL,1,1)", (str(n), pid, target, text, state))
        texts = lambda **k: {i["text"] for i in archive.listing(db, **k)["items"]}
        assert texts() == {"fix the menu", "why cats purr"} and "rip out the pipes" in texts(view="commands") and texts(q="pipes") == {"rip out the pipes"}
