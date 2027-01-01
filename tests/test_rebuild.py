"""F5: Spark renews itself through its deploy job, then PineLink is replaced by a helper that outlives it."""
import base64
import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pinelink"))
import pinelink_cli as cli  # noqa: E402
import pinelink_service as service  # noqa: E402


def parts(folder: Path, mark: str, flat=False):
    for name in cli.PARTS:
        path = folder / (Path(name).name if flat else name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {mark}\n" + ("$Rebuild\n" if name.endswith(".ps1") else ""), "utf-8")


class Spark:
    """Answers like Spark, which goes away in the middle for its restart."""
    def __init__(self, dead=()):
        self.asked, self.dead = [], dead

    def __call__(self, method, path, body=None, timeout=15.0):
        self.asked.append((method, path))
        if any(d in path for d in self.dead):
            return 0, {}
        if method == "POST":
            return 200, {"id": "a" * 32}
        if "rebuild?id=" in path:
            n = sum("rebuild?id=" in p for _, p in self.asked)
            if n in (2, 3):
                return 502, {}
            lines = [{"step": "pull", "kind": "good", "text": "fetched"}, {"step": "done", "kind": "good", "text": "restarted"}]
            return 200, {"lines": lines[:1 if n < 4 else 2], "done": n >= 4}
        return 200, {}


@pytest.fixture
def made(tmp_path, monkeypatch):
    home, installed, share = tmp_path / "home", tmp_path / "installed", tmp_path / "share"
    home.mkdir()
    parts(installed, "old", flat=True)
    parts(share, "new")
    runs = []

    def make(results=(0,), ask=None, sources=None):
        left = list(results)

        def run(args, **more):
            runs.append((Path(args[args.index("-File") + 1]), args[-1]))
            return subprocess.CompletedProcess(args, left.pop(0), b"", b"")
        monkeypatch.setattr(cli, "subprocess", types.SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL, TimeoutExpired=subprocess.TimeoutExpired))
        r = cli.Rebuild("k" * 32, home, installed, sources or [share], ask=ask or Spark(), wait=lambda s: None)
        ok = r.run()
        kept = json.loads((home / "rebuild.json").read_text("utf-8"))
        assert kept["done"] is True and kept["ok"] is ok
        return ok, [n["text"] for n in kept["lines"]]
    return types.SimpleNamespace(make=make, runs=runs, home=home, share=share, installed=installed)


def test_everything_is_renewed_in_order(made):
    ok, said = made.make()
    assert ok and said[:3] == ["Asked Spark to renew itself", "fetched", "restarted"]
    assert said[3] == f"This computer fetched {len(cli.PARTS)} parts from Spark, {len(cli.PARTS)} of them new"
    assert said[-1] == "PineLink was replaced and is running"
    script, more = made.runs[0]
    assert len(made.runs) == 1 and more == "-Rebuild" and script.read_text("utf-8").startswith("# new")
    assert (script.parents[1] / "pinespeak-local-asr.py").is_file()


def test_a_failed_one_is_put_back(made):
    ok, said = made.make(results=(1, 0))
    assert not ok and said[-2:] == ["The new PineLink did not start", "The one from before was put back"]
    assert made.runs[1][0].read_text("utf-8").startswith("# old")


def test_failed_upgrade_restores_a_bundle_from_before_clipboard_and_model_helpers(made):
    for name in ("pinespeak-clipboard.cjs", "blender_assets.py"):
        (made.installed / name).unlink()
    ok, said = made.make(results=(1, 0))
    assert not ok and said[-1] == "The one from before was put back"
    assert len(made.runs) == 2 and made.runs[1][0].read_text("utf-8").startswith("# old")
    assert not (made.runs[1][0].parent / "pinespeak-clipboard.cjs").exists()


def test_parts_that_are_broken_or_missing_are_not_used(made):
    (made.share / "pinelink/pinelink_service.py").write_text("def broken(:\n", "utf-8")
    ok, said = made.make()
    assert ok and "Spark's folder cannot be reached, so this computer uses the parts it has" in said
    assert made.runs[0][0].read_text("utf-8").startswith("# old")
    (made.installed / "pinelink_service.py").unlink()
    ok, said = made.make()
    assert not ok and len(made.runs) == 1 and "left as it is" in said[-1]


def test_an_older_spark_does_not_stop_the_computer(made):
    def old(method, path, body=None, timeout=15.0):
        return (404, {}) if method == "POST" else (200, {})
    ok, said = made.make(ask=old)
    assert ok and said[0].startswith("Spark cannot renew itself yet")


def test_pinelink_starts_the_helper_once_and_not_while_dictating(tmp_path, monkeypatch):
    monkeypatch.setenv("PINELINK_DATA_DIR", str(tmp_path))
    started, doing = [], {"doing": {"pendant": {"step": "listening", "age": 300}}}
    monkeypatch.setattr(service, "subprocess", types.SimpleNamespace(Popen=lambda args, **k: started.append(args), DEVNULL=subprocess.DEVNULL))
    me = types.SimpleNamespace(script_dir=ROOT / "pinelink", spark=types.SimpleNamespace(get=lambda *a, **k: (200, doing)))
    ask = lambda method: service.PineLinkService.rebuild_request(me, method)  # noqa: E731
    assert ask("GET") == (200, {"lines": [], "done": True})
    assert ask("POST")[0] == 409 and not started
    doing["doing"] = {"pendant": {"step": "done", "age": 1}, "nabu": {"step": "listening", "age": 900}}  # Nabu never said that it ended
    status, now = ask("POST")
    assert status == 200 and started[0][2:] == ["rebuild", now["id"]] and not now["done"]
    assert ask("POST")[1]["id"] == now["id"] and len(started) == 1 and ask("GET")[1]["id"] == now["id"]
    kept = json.loads((tmp_path / "rebuild.json").read_text("utf-8"))
    (tmp_path / "rebuild.json").write_text(json.dumps({**kept, "at": 1}), "utf-8")  # that one died
    assert ask("POST")[1]["id"] != now["id"] and len(started) == 2


BASH = next((b for b in ("C:/Program Files/Git/bin/bash.exe", "/bin/bash") if Path(b).is_file()), None)


@pytest.mark.skipif(not BASH, reason="needs bash")
@pytest.mark.parametrize("busy,state", [(False, "IDLE"), (True, "LISTENING"), (False, "unknown")])  # unknown: the pendant is away
def test_the_deploy_job_does_what_the_service_asked(tmp_path, busy, state):
    text = (ROOT / "bin/pinespeak_deploy_sync").read_text("utf-8").replace("\r", "")
    body = text[text.index("rebuild_requested() {"):text.index('mode="${1:-')]
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    (repo / "bin").mkdir()
    (repo / "bin/pinespeak_status").write_text(f'#!/bin/bash\necho \'{{"pinespeak":{{"active_jobs":0}},"clip":{{"connected":{str(state != "unknown").lower()},"state":"{state}","physical_recording":false}}}}\'\n', newline="\n")
    (repo / "bin/pinespeak_restart").write_text(f'#!/bin/bash\necho "$@" > "{(tmp_path / "restarted").as_posix()}"\n', newline="\n")
    (repo / "data/rebuild-request").write_text("b" * 32)
    script = tmp_path / "t.sh"
    script.write_text('set -euo pipefail\nREPO="$1"; RESTART_PENDING="$1/pending"; log(){ :; }; sleep(){ :; }; deploy_changed(){ echo "deploy $1 $2 $REBUILDING"; }\n'
                      'timeout(){ :; }\ngit(){ case "$1" in rev-parse) echo 1234567890;; esac; }\n' + body + "\nif rebuild_requested; then echo did; fi\nif rebuild_requested; then echo again; fi\n", newline="\n")
    out = subprocess.run([BASH, script.as_posix(), repo.as_posix()], capture_output=True, text=True, timeout=60)
    assert out.stdout.split("\n")[:2] == ["deploy 1234567890 1234567890 1", "did"] and "again" not in out.stdout, out.stderr
    lines = [n.split("\t") for n in (repo / "data/rebuild-status").read_text("utf-8").splitlines()]
    assert all(n[0] == "b" * 32 and len(n) == 4 for n in lines) and [n[1] for n in lines] == ["pull", "files", "done"]
    assert "newest version, 1234567" in lines[0][3]
    assert (tmp_path / "restarted").is_file() is not busy and ("left running" in lines[2][3]) is busy


def test_the_ring_shows_when_spark_has_newer_parts(tmp_path):
    installed, share = tmp_path / "installed", tmp_path / "share"
    parts(installed, "same", flat=True)
    parts(share, "same")
    w = cli.Waiting(installed, share)
    assert [w.look(), w.look()] == [0, 0]
    (share / "pinelink/pinespeak-widget.html").write_text("# newer", "utf-8")
    assert [w.look(), w.look()] == [0, 1]  # the first time Spark may still be writing
    (share / "pinelink/pinelink_service.py").write_text("def broken(:\n", "utf-8")
    assert [w.look(), w.look()] == [0, 0]  # the rebuild would not take it either
    (share / "pinelink/pinelink_service.py").write_text("# fine", "utf-8")
    assert [w.look(), w.look()] == [0, 2]
    for name in cli.PARTS:  # rebuilt
        (installed / Path(name).name).write_bytes((share / name).read_bytes())
    assert w.look() == 0
    (share / "pinelink/pinelink_service.py").unlink()
    assert [w.look(), w.look()] == [0, 0]


def test_the_parts_come_straight_from_spark(made):
    new = {n: b"# straight\n" + (b"$Rebuild\n" if n.endswith(".ps1") else b"") for n in cli.PARTS}

    def ask(method, path, body=None, timeout=15.0):
        if "parts" in path:
            return 200, {"data": {n: base64.b64encode(d).decode() for n, d in new.items()}}
        return Spark()(method, path) if method == "POST" else (200, {"lines": [], "done": True})
    ok, said = made.make(ask=ask, sources=[lambda: cli.handed_out(ask), made.share])
    assert ok and made.runs[0][0].read_bytes().startswith(b"# straight")
    ok, said = made.make(sources=[lambda: cli.handed_out(lambda *a: (404, {})), made.share])  # an older Spark
    assert ok and made.runs[1][0].read_bytes().startswith(b"# new")


def test_pinelink_is_not_replaced_while_somebody_speaks(made):
    asked = []

    def ask(method, path, body=None, timeout=15.0):
        if path.endswith("/casual"):
            asked.append(len(made.runs))
            return 200, {"doing": {"pendant": {"step": ("listening", "transcribing", "done")[min(len(asked) - 1, 2)], "age": 200}}}
        return Spark()(method, path) if method == "POST" else (200, {"lines": [], "done": True})
    ok, said = made.make(ask=ask)
    assert ok and asked == [0, 0, 0] and said.count("Waiting until you finish speaking") == 1


def test_the_ring_goes_by_sparks_own_sums(tmp_path):
    installed = tmp_path / "installed"
    parts(installed, "same", flat=True)
    sums = {n: hashlib.sha256((installed / Path(n).name).read_bytes()).hexdigest() for n in cli.PARTS}
    now = [200, {"parts": sums}]
    w = cli.Waiting(installed, tmp_path / "nowhere", lambda: tuple(now))
    assert [w.look(), w.look()] == [0, 0]
    sums["pinelink/pinespeak-widget.html"] = "0" * 64
    assert [w.look(), w.look()] == [0, 1]
    now[0] = 503
    assert w.look() == 0


def test_spark_hands_out_every_part():
    from pinespeak import notebook
    assert set(notebook.PARTS) == set(cli.PARTS) and all((ROOT / p).is_file() for p in notebook.PARTS.values())


def test_pinelink_tells_of_an_update_on_either_computer(tmp_path, monkeypatch):
    installed, share = tmp_path / "installed", tmp_path / "root/desktop"
    parts(installed, "old", flat=True)
    parts(share, "new")
    monkeypatch.setenv("PINE_AGENT_ROOT", str(tmp_path / "root"))
    clock, spark = [100.0], {"waiting": False}
    monkeypatch.setattr(service.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(service.threading, "Thread", lambda target, **k: types.SimpleNamespace(start=target))
    me = types.SimpleNamespace(script_dir=installed, spark=types.SimpleNamespace(get=lambda *a, **k: (200, spark)))

    def ask():
        clock[0] += 20
        return service.PineLinkService.update_state(me)
    ask()
    assert ask() == {"waiting": True, "parts": len(cli.PARTS), "spark": False}
    parts(installed, "new", flat=True)
    assert not ask()["waiting"]
    spark["waiting"] = True
    assert ask() == {"waiting": True, "parts": 0, "spark": True}


def test_words_that_nobody_waits_for_do_not_hold_up_the_update():
    from pinespeak.button_link import ButtonLink
    me = ButtonLink.__new__(ButtonLink)
    me.current = {"closed": False, "expires_at": service.time.time() + 60, "pending": {}, "silence_seconds": 1.5}
    at = service.time.time()
    me.step = ("transcribing", at - 1)
    assert me.now("IDLE")["step"] == "transcribing"
    me.current["pending"] = {"20260101120000": {"stopped": True}}
    me.step = ("transcribing", at - 120)
    assert me.now("IDLE")["step"] == "transcribing"  # a long one, still on its way
    me.current["pending"] = {}
    assert me.now("IDLE")["step"] == "off"  # another computer or an older link had it
    me.current, me.step = None, ("transcribing", at - 120)
    assert me.now("IDLE")["step"] == "off"
