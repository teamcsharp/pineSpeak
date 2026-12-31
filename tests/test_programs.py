"""Programs on a computer (DocBox, vidBox, fBox) that take commands: offered by PineLink, run by Spark."""
import sys
import threading
import time
from pathlib import Path

import pytest

from tests.test_board import app, config, link, pinelink  # noqa: F401
from tests.test_mcp_directory import LAB


@pytest.fixture
def pc(pinelink, tmp_path):  # noqa: F811
    """A computer with one program, working for Spark."""
    made, stop = [], threading.Event()

    def make(name="desk", idle=5.0, programs=({"id": "lab", "name": "Lab", "command": LAB},)):
        p = link.Programs(pinelink.spark, {"programs": list(programs)}, lambda: idle, tmp_path / name, roots=[])
        p.pc = name
        made.append(p)
        return p

    def go(p):
        def run():
            while not stop.is_set():
                stop.wait(min(p.step(), .2))
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return p
    make.go = go
    yield make
    stop.set()
    for p in made:
        for _, server in p._servers.values():
            server.close()


def until(look, wait=20):
    end = time.time() + wait
    while time.time() < end:
        found = look()
        if found:
            return found
        time.sleep(.05)
    raise AssertionError("it did not happen in time")


def run(spark, tool, arguments, target="lab"):
    status, made = spark.post("/commands/tools/run", {"target": target, "tool": tool, "arguments": arguments})
    assert status == 200, made
    ended = until(lambda: next((r for r in spark.get("/commands/runs")[1]["items"] if r["id"] == made["id"] and r["state"] != "running"), None))
    return ended["state"], ended["reply"]


def directory(spark):
    return spark.get("/commands/directory")[1]


def test_a_program_of_a_computer_is_in_the_directory_and_can_be_run(pc, pinelink):  # noqa: F811
    spark = pinelink.spark
    desk = pc.go(pc())
    tools = until(lambda: directory(spark)["tools"])  # asked for by itself
    assert [t["name"] for t in tools if t["target"] == "lab"] == ["launch_game", "export_clip", "status", "show_screen"]
    assert [(t["id"], t["error"]) for t in directory(spark)["targets"] if t["id"] == "lab"] == [("lab", None)]
    assert run(spark, "launch_game", {"title": "Metal Gear", "muted": True}) == ("done", "Launched Metal Gear without sound")
    first = desk._servers["lab"][1]
    assert run(spark, "status", {}) == ("done", "All is well") and desk._servers["lab"][1] is first  # one server for all of them
    first.close()  # it crashed, or was closed: the next command starts it again
    assert run(spark, "status", {}) == ("done", "All is well")


def test_a_computer_that_is_off_says_so(pc, pinelink, monkeypatch):  # noqa: F811
    spark = pinelink.spark
    desk = pc()
    threading.Thread(target=desk.step, daemon=True).start()
    until(lambda: directory(spark)["targets"])
    monkeypatch.setattr("pinespeak.relay.GONE", 0.0)
    error = next(t["error"] for t in directory(spark)["targets"] if t["id"] == "lab")
    assert error.endswith(" is not connected")
    state, reply = run(spark, "status", {})
    assert state == "failed" and "Lab cannot be reached" in reply and "not connected" in reply


def test_the_computer_used_last_gets_the_command(app, monkeypatch):  # noqa: F811
    from pinespeak.relay import Relay
    from pinespeak.store import Store
    import tempfile
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        relay = Relay(Store(Path(d) / "a.db"), ValueError)
        relay.offers("desk", "Desk", "1", 900.0, {"docbox": "DocBox"})
        assert relay.where("docbox") == "desk" and relay.where("vidbox") is None
        relay.offers("nuc", "Nuc", "2", 3.0, {"docbox": "DocBox", "vidbox": "vidBox"})
        assert relay.where("docbox") == "nuc" and set(relay.targets()) == {"docbox", "vidbox"}
        relay.offers("nuc", "Nuc", "2", 3.0, {})  # taken off that computer
        assert relay.where("docbox") == "desk" and set(relay.targets()) == {"docbox"}
        # Known after a restart as well, so that words of one's own keep their place.
        assert set(Relay(Store(Path(d) / "a.db"), ValueError).targets()) == {"docbox"}


def test_what_goes_wrong_on_the_computer_is_told(pc, pinelink, tmp_path):  # noqa: F811
    broken = tmp_path / "broken.py"
    broken.write_text("raise SystemExit(3)")
    pc.go(pc(programs=[{"id": "broken", "name": "Broken", "command": [sys.executable, str(broken)]}, {"id": "Bad id", "command": ["x"]}, {"id": "half"}]))
    spark = pinelink.spark
    until(lambda: any(t["asked_at"] for t in directory(spark)["targets"]))
    assert [t["id"] for t in directory(spark)["targets"]] == ["broken"]
    state, reply = run(spark, "anything", {}, "broken")
    assert state == "failed" and reply.startswith("Broken: It ")


def test_a_program_with_a_window_is_not_started_for_its_list_twice(pc, tmp_path, monkeypatch):
    p = pc(programs=[{"id": "lab", "name": "Lab", "command": LAB, "window": True}])
    about, starts, real = p.offered()["lab"], [], link.ProgramServer
    monkeypatch.setattr(link, "ProgramServer", lambda *a: starts.append(a) or real(*a))
    assert len(p.tools("lab", about, 20)["tools"]) == 4 and len(p.tools("lab", about, 20)["tools"]) == 4 and len(starts) == 1
    monkeypatch.setattr(p, "_version", lambda command: 1.0)  # another version was installed
    p.tools("lab", about, 20)
    assert len(starts) == 2


def test_a_recording_keeps_its_server_and_an_idle_one_ends(pc):
    p = pc()
    about = p.offered()["lab"]
    p.call("lab", about, {"name": "status", "arguments": {}}, 20)
    server = p._servers["lab"][1]
    server.used -= p.IDLE + 1
    server.recording = True
    p.rest()
    assert server.alive
    server.recording = False
    p.rest()
    assert not server.alive and "lab" not in p._servers


def test_only_a_client_that_may_write_can_offer(app):  # noqa: F811
    from fastapi.testclient import TestClient
    from tests.test_board import BASE, READER
    with TestClient(app) as web:
        assert web.post(BASE + "/commands/programs/poll", json={"pc": "x", "pc_name": "x", "boot": "1"}, headers=READER).status_code == 403


def test_a_picture_comes_along(pc, pinelink, tmp_path):  # noqa: F811
    spark, desk = pinelink.spark, pc.go(pc())
    until(lambda: directory(spark)["tools"])
    made = spark.post("/commands/tools/run", {"target": "lab", "tool": "show_screen", "arguments": {}})[1]
    ended = until(lambda: (r := spark.get("/commands/runs/" + made["id"])[1])["state"] != "running" and r)
    assert ended["pictures"] == ["image/png"] and spark.get("/commands/runs/" + "0" * 32)[0] == 404
    # Where a program only tells the path of its picture, the picture is brought; anything else stays where it is.
    (tmp_path / "a b.png").write_bytes(b"\x89PNG\r\n\x1a\nx")
    (tmp_path / "secret.txt").write_text("no")
    words = f'{{"path": {__import__("json").dumps(str(tmp_path / "a b.png"))}, "log": "{tmp_path / "secret.txt"}"}}'
    assert len(desk._pictures({}, words)) == (1 if tmp_path.drive else 0)
