"""The directory of every connected system's commands, and words of one's own that run them."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from pinespeak import commands
from pinespeak.store import Store

LAB = [sys.executable, str(Path(__file__).with_name("lab_mcp.py"))]


@pytest.fixture
def center(tmp_path):
    (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "lab", "name": "Lab", "kind": "mcp", "command": LAB},
                                                                   {"id": "gone", "name": "Gone", "kind": "mcp", "url": "http://127.0.0.1:9/mcp"}]}))
    return commands.CommandCenter(Store(tmp_path / "pinespeak.db"), tmp_path / "targets.json")


def words(center, tool, triggers, arguments, template="{rest}"):
    with center.store.connection() as db:
        return commands.save(db, {"name": tool, "triggers": triggers, "target": "lab", "template": template, "tool": tool, "arguments": arguments})


def said(center, *texts):
    async def go():
        out = []
        for n, text in enumerate(texts):
            run = await center.consider(f"recording:{time.time_ns()}{n}", text, time.time())
            if run is None:
                out.append(None)
                continue
            center.start(run)
            await asyncio.gather(*center.tasks)
            out.append(next((r["state"], r["reply"]) for r in center.runs() if r["id"] == run["id"]))
        return out
    return asyncio.run(go())


def test_the_directory_and_words_of_ones_own(center):
    asyncio.run(center.refresh())
    d = center.directory()
    assert [t["name"] for t in d["tools"]] == ["launch_game", "export_clip", "status", "show_screen"]
    assert d["tools"][1]["fields"][0] == {"name": "seconds", "type": "integer", "choices": None, "about": "", "needed": True, "default": None}
    assert d["tools"][1]["fields"][1]["choices"] == ["top_left", "bottom right"]
    state = {t["id"]: t for t in d["targets"]}
    assert state["lab"]["error"] is None and state["lab"]["seen_at"] and state["gone"]["error"] == "It does not answer" and state["gone"]["seen_at"] is None
    words(center, "launch_game", ["4926"], {"title": "{rest}", "muted": True})
    words(center, "export_clip", ["save a clip of"], {"seconds": "{rest}", "corner": "bottom right"})
    words(center, "status", ["lab report"], {}, "{all}")
    assert said(center, "4926 Metal Gear", "49-26, Metal Gear", "4,926 Metal Gear") == [("done", "Launched Metal Gear without sound")] * 3
    assert said(center, "Save a clip of the last forty-five seconds.", "Save a clip of the cat.") == [
        ("done", "45/bottom right"), ("failed", "There is no number for seconds in \u201cthe cat\u201d")]
    assert said(center, "Lab report.", "Lab report was late again because nobody wrote it down", "14926 Metal Gear") == [("done", "All is well"), None, None]
    assert [c["tool"] for c in center.directory()["commands"] if c["target"] == "lab"] == ["launch_game", "export_clip", "status"]


def test_run_it_now_and_what_is_missing(center):
    asyncio.run(center.refresh())

    async def go():
        with pytest.raises(commands.CommandError, match="also needs: title"):
            center.run_tool("lab", "launch_game", {})
        with pytest.raises(KeyError):
            center.run_tool("nowhere", "x", {})
        run = center.run_tool("lab", "launch_game", {"title": "Doom", "muted": "no"})
        await asyncio.gather(*center.tasks)
        return next(r for r in center.runs() if r["id"] == run["id"])
    assert (row := asyncio.run(go()))["state"] == "done" and row["reply"] == "Launched Doom"


def test_a_system_that_is_down_keeps_its_commands(center, tmp_path):
    asyncio.run(center.refresh())
    (tmp_path / "targets.json").write_text(json.dumps({"targets": [{"id": "lab", "name": "Lab", "kind": "mcp", "url": "http://127.0.0.1:9/mcp"}]}))
    center._stamp = None
    asyncio.run(center.refresh())
    d = center.directory()
    assert len(d["tools"]) == 4 and d["targets"][0]["error"] and d["targets"][0]["seen_at"]


def test_numbers():
    assert [commands.number_in(t) for t in ("the last two minutes", "forty-five", "one hundred and twenty", "1,500", "2.5", "none")] == [2, 45, 120, 1500, 2.5, None]
