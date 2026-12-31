"""The computer report: it looks, says what stands out, and does only what was chosen."""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from pinespeak import commands
from tests.test_board import app, config, link, pinelink  # noqa: F401

GB = 1 << 30
windows = pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")


def program(key="big.exe", memory=2 * GB, busy=1.0, can=("close", "gentle", "normal"), stuck=False):
    return {"key": key, "name": key[:-4].title(), "memory": memory, "busy": busy, "can": list(can), "stuck": stuck}


def findings(programs=(), used=30, promised=40, drives=(), cards=(), busy=10.0, up=86400):
    return link.ComputerReport.findings(list(programs), {"total": 64 * GB, "used": used * GB, "promised": promised * GB, "limit": 100 * GB}, list(drives), list(cards), busy, up)


def test_a_calm_computer_has_nothing_to_say():
    assert findings([program()], drives=[{"name": "C:", "total": 1000 * GB, "free": 400 * GB}]) == []


def test_each_thing_that_stands_out_has_its_reason_and_choices():
    own = program("dwm.exe", 9 * GB, can=())
    found = findings([own, program("big.exe", 8 * GB), program("stuck.exe", GB, stuck=True)], used=61, busy=96, up=20 * 86400,
                     drives=[{"name": "C:", "total": 1000 * GB, "free": 5 * GB}], cards=[{"name": "Card", "total": 8 * GB, "used": 7.9 * GB, "heat": 90}])
    titles = [f["title"] for f in found]
    assert [f["level"] for f in found] == sorted((f["level"] for f in found), key=("high", "middle", "low").index)
    for words in ("Stuck does not answer", "Memory is 95% full", "The processor is 96% busy", "Drive C: is almost full", "The memory of Card is 99% full", "Card is 90", "on for 20 days"):
        assert any(words in t for t in titles), (words, titles)
    assert not any(o.get("program") == "dwm.exe" for f in found for o in f["options"])  # Windows' own is never offered


@windows
def test_it_measures_this_computer():
    r = link.ComputerReport().look()
    assert r["memory"]["total"] > r["memory"]["used"] > 0 and 0 <= r["busy"] <= 100 and r["drives"] and r["up"] > 0
    names = {p["key"]: p for p in r["programs"]}
    assert names["explorer.exe" if "explorer.exe" in names else "svchost.exe"]["can"] == []
    assert names[Path(sys.executable).name.lower() if Path(sys.executable).name.lower() in names else "python.exe"]["can"] == []  # this very process
    assert sum(p["memory"] for p in r["programs"]) < r["memory"]["total"]
    json.dumps(r)


@windows
def test_only_what_was_chosen_is_done(monkeypatch):
    report, closed, set_to = link.ComputerReport(), [], []
    group = {"key": "big.exe", "name": "Big", "pids": [7, 8], "mine": True}
    monkeypatch.setattr(report, "groups", lambda: ([dict(group), {"key": "explorer.exe", "name": "Explorer", "pids": [9], "mine": True}, {"key": "svc.exe", "name": "Svc", "pids": [10], "mine": False},
                                                   {"key": "pinespeak.exe", "name": "PineSpeak", "pids": [11], "mine": True}, {"key": "self.exe", "name": "Self", "pids": [os.getpid()], "mine": True}], 5.0))
    monkeypatch.setattr(report, "windows", lambda: {7: [(70, False), (71, False)], 9: [(90, False)]})
    monkeypatch.setattr(report, "_close", closed.append)
    monkeypatch.setattr(report, "_priority", lambda pid, to: set_to.append((pid, to)) or True)
    for asked in ({"do": "close", "program": "big.exe"}, {"do": "close", "program": "explorer.exe", "sure": True}, {"do": "gentle", "program": "svc.exe"}, {"do": "close", "program": "pinespeak.exe", "sure": True},
                  {"do": "gentle", "program": "self.exe"}, {"do": "gentle", "program": "gone.exe"}, {"do": "open", "what": "cmd.exe"}, {"do": "kill", "program": "big.exe"}):
        with pytest.raises(ValueError):
            report.do(asked)
    assert closed == [] and set_to == []
    assert "asks you" in report.do({"do": "close", "program": "big.exe", "sure": True})["said"] and closed == [70, 71]
    report.do({"do": "gentle", "program": "big.exe"})
    assert set_to == [(7, 0x4000), (8, 0x4000)]


@windows
def test_a_lower_priority_really_is_one():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], creationflags=0x08000000)
    try:
        assert link.ComputerReport._priority(p.pid, 0x4000)
        k32 = link.ctypes.WinDLL("kernel32")
        assert k32.GetPriorityClass(int(p._handle)) == 0x4000
    finally:
        p.kill()


def test_it_is_a_command_of_this_computer(pinelink, tmp_path, monkeypatch):  # noqa: F811
    report, shown = link.ComputerReport(), []
    monkeypatch.setattr(report, "show", lambda: shown.append(1))
    monkeypatch.setattr(report, "look", lambda: {"computer": "desk", "busy": 12.0, "memory": {"used": GB, "total": 2 * GB}, "findings": [{"title": "Drive C: is almost full"}]})
    p = link.Programs(pinelink.spark, {}, lambda: 1.0, tmp_path / "p", roots=[], report=report)
    about = p.offered()["pinelink"]
    assert [t["name"] for t in p.tools("pinelink", about, 5)["tools"]] == ["computer_report"]
    said = p.call("pinelink", about, {"name": "computer_report", "arguments": {}}, 5)
    assert shown == [1] and "Memory 50%" in said["content"][0]["text"] and "Drive C: is almost full" in said["content"][0]["text"]
    p.rest()


def test_the_words_that_open_it():
    items = [{**commands.REPORT, "triggers": commands.REPORT["triggers"], "enabled": True, "by_name": False}]
    for words in ("bTok, show me a report of what's happening with my computer.", "Show me a report of my computer", "B-Tok show me a report"):
        assert commands.match(items, words), words
    assert not commands.match(items, "I read a computer magazine")
