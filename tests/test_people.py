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


def test_the_picture_is_the_persons_and_never_somebody_elses():
    kim, small, other = picture("Kim, Online", 80), picture("kim, Idle", 24, 40), picture("Kimberly, Online", 120)
    assert pinelink.portrait_of("Kim", [small, other, kim], 0) is kim
    assert pinelink.portrait_of("Kim", [other], 0) is None
    header = picture("kim_lee, Do Not Disturb", 24, 60)  # the title has another name than the picture: the only one in the chat's header
    assert pinelink.portrait_of("Kim Lee", [header, other, picture("Text icon", 22, 60)], 0) is header
    assert pinelink.portrait_of("Kim Lee", [header, picture("sam, Online", 24, 60)], 0) is None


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
