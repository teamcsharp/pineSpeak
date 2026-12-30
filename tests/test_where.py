"""The window words go to is named in full: its program, project and tab."""
import sqlite3
import types

import pytest

from pinelink import pinelink_service as link


@pytest.fixture
def antigravity(tmp_path, monkeypatch):
    folder = tmp_path / ".gemini" / "antigravity"
    folder.mkdir(parents=True)
    with sqlite3.connect(folder / "conversation_summaries.db") as db:
        db.execute("CREATE TABLE conversation_summaries(title TEXT, workspace_uris TEXT, last_modified_time TEXT)")
        db.executemany("INSERT INTO conversation_summaries VALUES(?,?,?)", [
            ("Pinebox App Performance Old", '["file:///c%3A/_tools/old"]', "2026-01-01"),
            ("Pinebox App Performance Optimization", '["file://10.0.0.1/me/pinevoice-stack"]', "2026-12-30"),
            ("", '["file:///c%3A/_tools/img_grab"]', "2026-12-31"), ("Imageboard", '["file:///c%3A/_tools/img%20grab"]', "2026-12-29"),
            ("No folder", "", "2026-12-28")])
    db.close()
    monkeypatch.setattr(link.Path, "home", classmethod(lambda cls: cls(str(tmp_path))))


@pytest.mark.parametrize("title,exe,name", [
    ("Pinebox App Performance O...", "Antigravity.exe", "Pinebox App Performance Optimization - pinevoice-stack - Antigravity"),
    ("Pinebox App Performance O...", "", "Pinebox App Performance Optimization - pinevoice-stack - Antigravity"),
    ("Imageboard - img grab - A...", "Antigravity.exe", "Imageboard - img grab - Antigravity"),
    ("Imageboard", "Antigravity.exe", "Imageboard - img grab - Antigravity"),
    ("No folder - Antigravity", "Antigravity.exe", "No folder - Antigravity"),
    ("gone - docBox - Antigravi...", "Antigravity.exe", "gone - docBox - Antigravity"),
    ("Something nobody has hear...", "Antigravity.exe", "Something nobody has hear\u2026 - Antigravity"),
    ("Antigravity", "Antigravity.exe", "Antigravity"),
    ("Pinebox App Performance O...", "brave.exe", "Pinebox App Performance O..."),
    ("main.py - pineSpeak - Visual Studio Code", "Code.exe", "main.py - pineSpeak - Visual Studio Code"),
    ("", "", "")])
def test_antigravitys_short_titles_are_completed(antigravity, title, exe, name):
    assert link.window_name({"title": title, "exe": exe}) == name


def test_without_antigravitys_list_the_name_still_says_the_program(tmp_path, monkeypatch):
    monkeypatch.setattr(link.Path, "home", classmethod(lambda cls: cls(str(tmp_path))))
    assert link.window_name({"title": "docbox - docBox - Antigra...", "exe": "Antigravity.exe"}) == "docbox - docBox - Antigravity"


def test_claude_codes_short_tab_names_are_completed(tmp_path, monkeypatch):
    monkeypatch.setattr(link.Path, "home", classmethod(lambda cls: cls(str(tmp_path))))
    monkeypatch.setattr(link, "_whole_tabs", {})
    for folder, name in (("c---tools-pineSpeak", "PineSpeak command logging and routing"), ("c---tools-other", "PineSpeak command logger")):
        d = tmp_path / ".claude" / "projects" / folder
        d.mkdir(parents=True)
        (d / "a.jsonl").write_text('{"type":"user","message":"x"}\n{"type":"ai-title","aiTitle":"' + name + '"}\n', encoding="utf-8")
    ask = lambda title: link.window_name({"title": title, "exe": "Code.exe"})
    assert ask("PineSpeak command loggin\u2026 - pineSpeak - Visual Studio Code") == 'PineSpeak command logging and routing - pineSpeak - Visual Studio Code'
    assert ask("Nothing like it\u2026 - pineSpeak - Visual Studio Code") == "Nothing like it\u2026 - pineSpeak - Visual Studio Code"


def test_a_long_title_keeps_its_project_and_program():
    name = link.window_name({"title": "x" * 400 + " - pineSpeak - Visual Studio Code", "exe": "Code.exe"})
    assert len(name) == 300 and name.endswith("x\u2026 - pineSpeak - Visual Studio Code")
    assert len(link.window_name({"title": "y" * 400})) == 300


def test_a_report_without_a_window_gets_the_one_in_front(antigravity):
    front = {"title": "Pinebox App Performance O...", "exe": "Antigravity.exe"}
    shown = []
    me = types.SimpleNamespace(win32=types.SimpleNamespace(foreground_info=lambda: front), show_program=lambda info, name: shown.append(name))
    def named(**body):
        link.PineLinkService.name_window(me, body)
        return body.get("target_app")
    full = "Pinebox App Performance Optimization - pinevoice-stack - Antigravity"
    assert named(client_name="PineBox@DESK") == full
    assert named(client_name="PineBox@DESK", target_app="Pinebox App Performance O...") == full
    assert named(client_name="PineBox@DESK", target_app="a.py - b - Visual Studio Code") == "a.py - b - Visual Studio Code"
    assert named(delivery_mode="history_inserted") is None
    assert shown == [full, full]  # not for a window that is no longer in front


@pytest.mark.parametrize("exe,name,own", [
    ("Code.exe", "a.py - b - Visual Studio Code", True), ("firefox.exe", "x \u2014 Mozilla Firefox", True), ("brave.exe", "x - Brave", True),
    ("msedge.exe", "PineSpeak Notebook", False), ("chrome.exe", "Some site", False), ("ApplicationFrameHost.exe", "Calculator", False), ("", "x", False)])
def test_a_site_opened_as_an_app_does_not_get_the_browsers_icon(exe, name, own):
    assert link.shows_itself(exe, name) is own


def test_icons_become_one_readable_colour():
    blue, white, clear = bytes((200, 80, 10, 255)), bytes((255, 255, 255, 255)), bytes(4)
    assert link.one_colour(blue * 2 + white * 2 + clear)[::2][:4] == bytes((110, 110, 240, 240))
    assert link.one_colour(blue + clear) == bytes((235, 255, 235, 0))  # a flat dark shape turns light
    assert link.one_colour(bytes(8), bytes(4) + b"\xff" * 4)[1::2] == bytes((255, 0))
    assert link.one_colour(clear, b"\xff" * 4) is None


@pytest.mark.skipif(link.sys.platform != "win32", reason="Windows icons")
def test_a_programs_icon_is_sent_once_and_again_after_a_failure():
    explorer, sent, answer = link.os.path.join(link.os.environ["WINDIR"], "explorer.exe"), [], [503]
    me = types.SimpleNamespace(_programs_shown=set(), win32=types.SimpleNamespace(_program=lambda pid, whole: explorer),
                               spark=types.SimpleNamespace(post=lambda route, body, timeout: (sent.append((route, body)), (answer[0], {}))[1]))
    def show():
        before = set(link.threading.enumerate())
        link.PineLinkService.show_program(me, {"pid": 5, "exe": "explorer.exe"}, "Home - File Explorer")
        for t in set(link.threading.enumerate()) - before:
            t.join(10)
    show()
    answer[0] = 200
    show()
    show()
    assert len(sent) == 2 and sent[0][0] == "/notebook/programs" and sent[0][1]["window"] == "Home - File Explorer"
    assert link.base64.b64decode(sent[0][1]["icon"]).startswith(b"\x89PNG")


def test_a_project_folder_has_its_product():
    from pinespeak import archive
    of = lambda folder: archive.spoken_for({"project": folder})
    assert of("pineSpeak") == ["pinespeak"] and of("pinevoice-stack") == ["pinebox"] and of("img_grab") == ["imageboard"]
    assert of("vidBox") == ["vidbox"] and of("MangaKit_00_2") == ["mangakit"] and of("PIP3") == [] and archive.spoken_for(None) == []
    assert archive.projects_in("Pine's Peak and the pine pendant") == ["pinespeak"]


@pytest.mark.parametrize("title", ["PineNote", "PineSpeak Notebook", "PineSpeak Notebook: Writing down what you said", "PineNote: Copying from the pendant, 1 of 3"])
def test_the_notebook_goes_by_its_new_name(title):
    from pinespeak import archive
    went = archive.where({"app": title, "pc": "PineBox@DESK", "source": "clip", "board": 0, "logged_at": 0, "delivered": "auto_inserted"})
    assert (went["app"], went["tab"], went["project"]) == ("PineNote", None, None) and archive.program_key(title) == "PineNote"


def test_the_list_can_show_every_tag(tmp_path):
    from pinespeak import archive
    from pinespeak.store import Store
    store = Store(tmp_path / "t.db")
    store.save_capture("a", "nabu", [("a", "the lamp is too bright")], complete=True)
    store.save_capture("b", "live_link", [("b", "the lamp is too dark")], complete=True)
    with store.connection() as db:
        found = archive.kinds(db)
        assert {s["name"]: s["count"] for s in found["sources"]} == {"nabu": 1, "live_link": 1} and found["pcs"] == []
        ids = lambda project: {i["id"] for i in archive.listing(db, project=project)["items"]}
        assert ids("*source:nabu") == {"capture:a"} and ids("*source:nabu,live_link") == {"capture:a", "capture:b"}
        assert ids("*pc:DESK") == ids("*program:Discord") == ids("*source:clip") == set()
        for p in found["programs"]:
            assert len(ids("*program:" + p["name"])) == p["count"]


def test_the_list_answers_by_device_date_and_time(tmp_path):
    import time
    from datetime import datetime

    from pinespeak import archive
    from pinespeak.store import Store
    store, now = Store(tmp_path / "db"), time.time()
    at = datetime(2026, 12, 30, 15, 11).timestamp()  # a Wednesday
    for name, source, when in (("a", "clip", at), ("b", "nabu", at + 1800), ("c", "watch", at + 3600), ("d", "nabu", at - 7 * 86400),
                               ("e", "clip", at - 40 * 86400), ("f", "clip", at - 365 * 86400), ("g", "nabu", now - 3600)):
        store.save_capture(name, source, [(name, "words number " + name)], started_at=when)

    def ask(q):
        with store.connection() as db:
            found = {i["id"][-1] for i in archive.listing(db, q=q)["items"]}
            assert sum(d["count"] for d in archive.days(db, q=q)["items"]) == len(found)
        return found - ({"g"} if "last" not in q else set())  # it moves with the clock
    assert ask('time:"2026-12-30 15"') == {"a", "b"} and ask('date:"2026-12-30"') == {"a", "b", "c"}
    assert ask('date:"2026-12"') == {"a", "b", "c", "d"} and ask('date:"2025"') == {"f"}
    assert ask('date:"Wednesday"') >= {"a", "b", "c", "d"} and "e" not in ask('date:"wednesday"')
    assert ask('device:"Pendant"') == {"a", "c", "e", "f"} and ask('device:"Nabu" date:"2026-12-30"') == {"b"}
    assert "g" in ask('time:"last 12 hours"') and "f" not in ask('time:"last 12 hours"')
    assert ask('date:"someday"') == set() and ask('date:"2026-12" number c') == {"c"}
