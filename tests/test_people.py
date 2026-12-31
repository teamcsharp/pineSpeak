"""Who words were typed to: the name out of the chat window's title, the picture out of the window."""
import base64
import time

import pytest
from fastapi.testclient import TestClient

from pinelink import pinelink_service as pinelink
from pinespeak import archive
from pinespeak.api import create_app
from test_service import auth, config  # noqa: F401 (config is a fixture)

BASE = "/api/v1/pinespeak/notebook"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 60


@pytest.mark.parametrize("title, who", [
    ("@Kim Lee - Discord", ("Discord", "Kim Lee")), ("(3) @Kim - Discord", ("Discord", "Kim")), ("Discord | @kim.lee", ("Discord", "kim.lee")),
    ("Kim Lee (DM) - Pine - Slack", ("Slack", "Kim Lee")), ("Chat | Kim Lee | Microsoft Teams", ("Microsoft Teams", "Kim Lee")),
    ("#general | Pine - Discord", None), ("Friends - Discord", None), ("notes @home - pineSpeak - Visual Studio Code", None), ("", None)])
def test_a_person_is_known_by_the_window_and_the_same_on_both_sides(title, who):
    assert archive.person_in(title) == pinelink.person_in(title) == who


def picture(name, width, top=500):
    return {"name": name, "left": 0, "top": top, "width": width, "height": width}


def best(*a):
    return next(iter(pinelink.portraits_of(*a)), None)


def test_the_picture_is_the_persons_and_never_somebody_elses():
    kim, small, other = picture("Kim, Online", 80), picture("kim, Idle", 24, 40), picture("Kimberly, Online", 50, 600)
    assert best("Kim", [small, other, kim], 0) is kim
    assert best("Kim", [other], 0) is None
    header = picture("kim_lee, Do Not Disturb", 24, 60)  # the title has another name than the picture: the only one in the chat's header
    assert best("Kim Lee", [header, other, picture("Text icon", 22, 60)], 0) is header
    assert best("Kim Lee", [header, picture("sam, Online", 24, 60)], 0) is header
    assert best("Night Owl", [header, picture("sam, Online", 24, 60)], 0) is None


def test_the_account_has_another_name_than_the_title():
    beside, chats, me = picture("kim.lee, Do Not Disturb", 88, 172), picture("kim.lee, Do Not Disturb", 35, 386), picture("ehm, Online", 32, 990)
    assert pinelink.portraits_of("kim", [chats, me, beside], 0) == [beside, chats]
    assert pinelink.portraits_of("Star Pilot", [chats, me, beside], 0) == [beside, chats]
    assert pinelink.portraits_of("Star Pilot", [chats, me], 0) == []  # nobody says whose these are
    assert pinelink.portraits_of("Kim L.", [chats, me], 0) == [chats]
    assert pinelink.portraits_of("Kim L.", [chats, picture("kimlock, Idle", 35, 420)], 0) == []
    assert pinelink.portraits_of("Star", [picture("star.one, Idle", 35, 300), picture("starlet, Idle", 35, 420)], 0) == []


def test_what_lies_over_a_picture_is_not_taken_for_it():
    side, far = 35, lambda x, y: ((x - 17) ** 2 + (y - 17) ** 2) ** .5
    draw = lambda paint: b"".join(bytes(paint(x, y)) + b"\xff" for y in range(side) for x in range(side))
    face = draw(lambda x, y: (0, 0, 255) if (x - 29.5) ** 2 + (y - 29.5) ** 2 < 30 else (x * 7, 90, 90) if far(x, y) < 17.5 else (50, 50, 50))
    clean = pinelink.round_picture(side, side, face, True)
    assert b"\0\0\xff\xff" in face and b"\0\0\xff\xff" not in clean and clean[:side * 4 * 15] == face[:side * 4 * 15]
    assert pinelink.round_picture(side, side, face, False) == face
    letters = draw(lambda x, y: (255, 255, 255) if y in (4, 5, 14, 15) and x % 5 < 3 else (10, 10, 10))
    assert pinelink.round_picture(side, side, letters, True) is None
    assert pinelink.round_picture(side, side, bytes(side * side * 4), True) is None


def test_entries_say_who_they_went_to_and_are_found_by_it(config):  # noqa: F811
    app = create_app(config, start_worker=False, mount_mcp=False)
    store = app.state.store
    with TestClient(app, headers=auth("write-test-token")) as client:
        for n, window in enumerate(("@Kim Lee - Discord", "#general | Pine - Discord")):
            sid = f"2026122900000{n}"
            store.save_capture(sid, "clip", [("s", f"Hello number {n} from me")], started_at=time.time() - 600 + n)
            with store.connection() as db:
                pid = db.execute("SELECT id FROM prompts WHERE text LIKE ?", (f"Hello number {n}%",)).fetchone()[0]
            store.save_dictation_trace(pid.split(":", 1)[1], target_app=window, client_name="PineBox@DESK", delivery_mode="inserted") if hasattr(store, "save_dictation_trace") else trace(store, pid, window)
        items = client.get(BASE + "/pages").json()["items"]
        assert {i["where"].get("person") for i in items} == {"Kim Lee", None}
        assert client.get(BASE + "/kinds").json()["people"] == [{"name": "Kim Lee", "count": 1}]
        for query in ({"q": 'person:"Kim Lee"'}, {"project": "*person:kim lee"}):
            assert [i["where"].get("person") for i in client.get(BASE + "/pages", params=query).json()["items"]] == ["Kim Lee"]
        icon = base64.b64encode(PNG).decode()
        assert client.post(BASE + "/people", json={"window": "@Kim Lee - Discord", "icon": icon}).json() == {"name": "Kim Lee"}
        assert client.get(BASE + "/people").json()["items"] == {"Kim Lee": icon}
        assert client.post(BASE + "/people", json={"window": "#general | Pine - Discord", "icon": icon}).status_code == 422


def trace(store, pid, window):
    with store.connection() as db:
        db.execute("INSERT OR REPLACE INTO dictation_traces(session_id,created_at,updated_at,target_app,client_name,delivery_mode,status) VALUES(?,?,?,?,?,?,?)",
                   (pid.split(":", 1)[1], time.time(), time.time(), window, "PineBox@DESK", "inserted", "delivered"))


def test_the_bubble_is_told_once_who_it_is_and_again_when_the_picture_is_there(monkeypatch):
    told, front = [], {"hwnd": 5, "pid": 1, "title": "@Kim - Discord", "exe": "Discord.exe"}
    me = pinelink.PineLinkService.__new__(pinelink.PineLinkService)
    me._people, me._speaking_to = {}, None
    me.events = type("E", (), {"publish": lambda self, name, data: told.append((name, data))})()
    me.win32 = type("W", (), {"foreground_info": lambda self: front})()
    me.spark = type("S", (), {"get": lambda self, *a, **k: (200, {"items": {}}), "post": lambda self, *a, **k: (200, {})})()
    me._portrait = lambda window, title, name: PNG
    me._meet()
    until = time.time() + 5
    while len(told) < 2 and time.time() < until:
        time.sleep(.01)
    me._meet()
    assert [(d["name"], bool(d.get("icon"))) for _, d in told] == [("Kim", False), ("Kim", True)]
    front["title"] = "#general | Pine - Discord"
    me._meet()
    assert told[-1] == ("voice.person", {"name": ""})
    me.win32 = None
    me._meet()  # says nothing, and breaks nothing


def test_a_word_can_stand_for_a_person(config):  # noqa: F811
    """"Proxy" is Kim: written right, tagged with them, and found together with what was said to them."""
    app = create_app(config, start_worker=False)
    store = app.state.store
    with TestClient(app) as client:
        now, write = time.time(), auth("write-test-token")
        for n, text in enumerate(("Tell proxy about the new build", "Nothing about anybody", "This is for them")):
            store.save_capture(f"nabu_p{n}", "nabu", [(f"nabu_p{n}", text)], complete=True, started_at=now - n)
        with store.connection() as db:
            db.execute("UPDATE prompts SET source='nabu'")
        got = client.post(BASE + "/words", headers=write, json={"wrong": "proxy", "right": "Proxe", "product": "pinebox", "meaning": "a friend from Discord", "person": "proxe"})
        assert got.status_code == 200 and got.json()["changed"] >= 1, got.text
        rule = client.get(BASE + "/words", headers=write).json()["items"][0]
        assert rule["person"] == "proxe" and rule["product"] is None
        for ask in ({"project": "*person:proxe"}, {"q": 'person:"Proxe"'}):
            items = client.get(BASE + "/pages", headers=write, params=ask).json()["items"]
            assert [(i["text"], i["people"]) for i in items] == [("Tell Proxe about the new build", ["proxe"])]
        assert client.get(BASE + "/kinds", headers=write).json()["people"] == [{"name": "proxe", "count": 1}]
        assert archive.meanings("ask Proxe") == ["Proxe: a person, a friend from Discord"]
        store.save_capture("nabu_p9", "nabu", [("nabu_p9", "proxy said yes")], complete=True, started_at=now)
        assert client.get(BASE + "/pages", headers=write, params={"project": "*person:proxe"}).json()["total"] == 2
        client.post(BASE + "/words/forget", headers=write, json={"wrong": "proxy"})
        assert client.get(BASE + "/pages", headers=write, params={"project": "*person:proxe"}).json()["total"] == 0
