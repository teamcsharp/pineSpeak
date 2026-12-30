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
    me = types.SimpleNamespace(win32=types.SimpleNamespace(foreground_info=lambda: front))
    def named(**body):
        link.PineLinkService.name_window(me, body)
        return body.get("target_app")
    full = "Pinebox App Performance Optimization - pinevoice-stack - Antigravity"
    assert named(client_name="PineBox@DESK") == full
    assert named(client_name="PineBox@DESK", target_app="Pinebox App Performance O...") == full
    assert named(client_name="PineBox@DESK", target_app="a.py - b - Visual Studio Code") == "a.py - b - Visual Studio Code"
    assert named(delivery_mode="history_inserted") is None
