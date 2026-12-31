"""PineNote as a program for a Mac: made on Spark, installed with one line, typing what the pendant and Nabu hear, and telling how it went."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from pinespeak import apps
from pinespeak.api import create_app
from test_service import auth, config  # noqa: F401 (config is a fixture)

BASE = "/api/v1/pinespeak"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pinelink"))


def wait(check, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if got := check():
            return got
        time.sleep(0.03)
    raise AssertionError("It never came")


def test_the_house_gets_the_program_and_its_reports_come_back(config, monkeypatch):  # noqa: F811
    app = create_app(config, start_worker=False, mount_mcp=False)
    made = app.state.apps

    def build(kind, step):
        step("Packing it")
        made.folder.mkdir(parents=True, exist_ok=True)
        made.file(kind).write_bytes(b"PK " + kind.encode())
    monkeypatch.setattr(made, "build", build)
    with TestClient(app) as c:
        script = c.get("/install")
        assert script.status_code == 200 and f'SPARK="{made.addresses[0]}"' in script.text and "@SPARK@" not in script.text
        assert c.get("/install/mac.zip").status_code == 503  # nobody had asked for it yet
        wait(lambda: made.file("net").is_file())
        got = c.get("/install/mac.zip")
        assert got.content == b"PK net" and c.get("/install/mac.sha256").text == hashlib.sha256(got.content).hexdigest()
        assert c.get("/install/version").text == made.mark("net")
        assert c.get(BASE + "/notebook/apps").status_code == 401 and c.get(BASE + "/notebook/apps/own").status_code == 401

        said = "12:00:01 Installing\n12:00:09 PROBLEM: PineNote runs, but cannot reach Spark\n--- log"
        assert c.post("/install/report?ok=0&step=run&name=Jerrys-Mac-mini", content=said).status_code == 200
        assert c.post("/install/report?step=run", content="x", headers={"Origin": "http://evil"}).status_code == 403
        assert c.post("/install/report?step=run", content=b"x" * 70_000).status_code == 413
        shown = c.get(BASE + "/notebook/apps", headers=auth("read-test-token")).json()
        assert shown["kinds"]["net"]["ready"] and not shown["kinds"]["own"]["ready"]
        assert [(x["name"], x["problem"]) for x in shown["installs"]] == [("Jerrys-Mac-mini", "PineNote runs, but cannot reach Spark")]
        c.post("/install/report?ok=1&step=done&name=Jerrys-Mac-mini", content="fine")
        assert c.get(BASE + "/notebook/apps", headers=auth("read-test-token")).json()["installs"][0]["problem"] == ""
        for _ in range(30):
            last = c.post("/install/report?ok=1&step=app", content="again")
        assert last.status_code == 429

        assert c.post(BASE + "/notebook/apps/own", headers=auth("write-test-token"), json={}).status_code == 200
        wait(lambda: made.file("own").is_file())
        assert c.get(BASE + "/notebook/apps/own", headers=auth("read-test-token")).content == b"PK own"


def test_a_failed_build_is_said(tmp_path, monkeypatch):
    made = apps.Apps(tmp_path, "10.0.0.1")
    monkeypatch.setattr(made, "build", lambda kind, step: (_ for _ in ()).throw(RuntimeError("no room")))
    made.make("net")
    wait(lambda: made.view()["net"]["error"] == "no room" and not made.view()["net"]["busy"])


def test_a_download_with_another_fingerprint_is_refused(tmp_path):
    (tmp_path / "part").write_bytes(b"something else")
    made = apps.Apps(tmp_path / "apps", "10.0.0.1")
    with pytest.raises(RuntimeError, match="not what it should be"):
        made.fetch(((tmp_path / "part").as_uri(), "0" * 64))
    assert not [f for f in (tmp_path / "apps/parts").iterdir()]


def test_the_copy_for_somebody_else_holds_nothing_of_this_house_and_runs(tmp_path):
    apps.ours(tmp_path / "app")
    shutil.copy(ROOT / "mac/serve.py", tmp_path / "app/serve.py")
    for file in (tmp_path / "app").rglob("*"):
        assert not file.is_file() or not apps.PRIVATE.search(file.read_bytes()), file
    assert json.loads((tmp_path / "app/pinespeak/static/projects.json").read_text()) == []
    run = subprocess.Popen([sys.executable, str(tmp_path / "app/serve.py"), str(tmp_path / "home")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tmp_path, env={**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        line = run.stdout.readline()
        assert line, run.stderr.read().decode()[-2000:]
        told = json.loads(line)
        with httpx.Client(base_url=told["at"], cookies={"pinenote": told["key"]}, trust_env=False) as page, httpx.Client(base_url=told["at"], trust_env=False) as stranger:
            assert "PineNote" in page.get("/notebook").text and page.get(BASE + "/notebook/share/join").json() == {"known": True}
            made = page.post(BASE + "/notebook/pages", json={"page": "<p>My first note</p>", "title": "Mine"})
            assert made.status_code == 200 and page.get(BASE + "/notebook/pages").json()["total"] == 1
            assert page.get(BASE + "/notebook/products").status_code == 200
            assert stranger.get(BASE + "/notebook/pages").status_code == 401
    finally:
        run.stdin.close()  # the app is gone, and so is this
        assert run.wait(10) is not None


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_the_mac_types_what_the_pendant_and_nabu_hear(config, tmp_path):  # noqa: F811
    app = create_app(config, start_worker=False, mount_mcp=False)
    share, key = app.state.share, "k" * 40
    share.kept = {"on": True, "devices": [{"id": "abcdefabcdef", "name": "Mac", "added": 1, "used": time.time(), "mark": apps.hashlib.sha256(key.encode()).hexdigest()}]}

    async def shut():
        pass
    share.start = shut
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait(lambda: server.started)
    at = "http://127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]
    (tmp_path / "t.cjs").write_text("""
const {Link} = require(process.argv[2]), out = x => console.log(JSON.stringify(x));
const l = new Link({base: process.argv[3], key: () => process.argv[4], instance: 'i'.repeat(48), name: 'Mac', idle: () => 1, front: async () => 'Pages',
  insert: async text => { out({typed: text}); return 'inserted'; }, told: n => { if (n.reached !== undefined && n.reached !== l.was) out({reached: l.was = n.reached}); if (n.typed) out({how: n.typed}); }});
l.start(); const w = setInterval(() => { if (l.lease && !l.said) { l.said = 1; out({lease: l.lease}); } }, 30);
process.stdin.on('data', async () => { clearInterval(w); await l.stop(); out({over: true}); process.exit(0); });
""")
    run = subprocess.Popen(["node", str(tmp_path / "t.cjs"), str(ROOT / "mac/app/link.cjs"), at, "abcdefabcdef." + key], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    heard = []
    threading.Thread(target=lambda: [heard.append(json.loads(x)) for x in run.stdout], daemon=True).start()
    try:
        lease = wait(lambda: next((x["lease"] for x in heard if "lease" in x), None))
        assert {"reached": True} in heard
        button = app.state.button_link
        button.emit(button.sessions[lease], "transcript.final", {"session_id": "s1", "text": "put the kettle on please"})
        wait(lambda: {"typed": "Put the kettle on please."} in heard and {"how": "inserted"} in heard)
        with httpx.Client(base_url=at, trust_env=False) as c:
            assert c.post(BASE + "/dictations/ingest", headers=auth("device-test-token"), json={"text": "i am in the kitchen now", "source": "nabu"}).status_code == 200
            wait(lambda: {"typed": "I am in the kitchen now."} in heard)
            trace = wait(lambda: next((t for t in c.get(BASE + "/profiler/traces", headers=auth("read-test-token")).json()["traces"] if t["session_id"] == "s1"), None))
            assert trace["target_app"] == "Pages" and trace["delivery_mode"] == "inserted" and trace["client_name"] == "PineNote@Mac"
        assert len([x for x in heard if "typed" in x]) == 2  # each once
        run.stdin.write("stop\n")
        run.stdin.flush()
        wait(lambda: {"over": True} in heard)
        assert button.sessions[lease]["closed"]
    finally:
        run.kill()
        server.should_exit = True
        thread.join(10)


def test_the_words_are_shaped_as_on_windows():
    from pinelink_service import format_dialogue
    if not shutil.which("node"):
        pytest.skip("needs Node.js")
    said = ["hello there my friend", "i'm here , and i think so.yes", "one\ntwo\n\nthree four five six", "www.example.com is it", "wait what?yes!ok", "", "short one", "it is i.", "a ... b c d", "  \u201cquoted words are here now\u201d  "]
    out = subprocess.run(["node", "-e", "const {shape}=require(process.argv[1]);console.log(JSON.stringify(JSON.parse(process.argv[2]).map(shape)))", str(ROOT / "mac/app/link.cjs"), json.dumps(said)], capture_output=True, text=True, encoding="utf-8")
    assert json.loads(out.stdout) == [format_dialogue(x) for x in said]


def test_this_computer_fetches_it_into_downloads(tmp_path):
    from pinelink_service import AppFetcher

    class Spark:
        asked = 0

        def post(self, route, body):
            return 200, {"ready": False, "busy": True, "step": "Signing it", "error": "", "size": 0}

        def get(self, route):
            return 200, {"kinds": {"net": {"ready": True, "busy": False, "step": "", "error": "", "size": 5}}}

        def download(self, route, path):
            path.write_bytes(b"12345")
            return 200
    shown = []
    f = AppFetcher(Spark(), shown.append, tmp_path)
    assert f.start("net")["busy"]
    wait(lambda: not f.now["busy"])
    assert f.now["error"] == "" and shown == [tmp_path / "PineNote for Mac.zip"] and shown[0].read_bytes() == b"12345" and len(list(tmp_path.iterdir())) == 1
    Spark.download = lambda self, route, path: path.write_bytes(b"1") and 200
    f.start("net")
    wait(lambda: not f.now["busy"])
    assert "whole" in f.now["error"]
    with pytest.raises(ValueError):
        f.start("other")


STAND_INS = {
    "uname": 'case "$1" in -s) echo Darwin;; *) echo "Darwin test arm64";; esac', "sw_vers": "echo ${MACOS:-26.1}", "sysctl": "echo ${ARM:-1}",
    "ditto": 'mkdir -p "$3/PineNote.app/Contents/Resources/app" "$3/PineNote.app/Contents/MacOS"; echo \'{"mode": "net"}\' > "$3/PineNote.app/Contents/Resources/app/pine.json"',
    "codesign": "exit ${SIGNED:-0}", "launchctl": 'echo "$1" >> "$HOME/did"; if [ "$1" = bootstrap ]; then echo "{\\"reached\\": ${REACHED:-true}}" > "$HOME/Library/Application Support/PineNote/status.json"; fi',
    "plutil": "exit 0", "pgrep": "exit 0", "pkill": "exit 1", "sleep": "exit 0", "shasum": 'sha256sum "$3"', "hostname": "echo mini", "id": "echo 501"}


@pytest.mark.skipif(sys.platform != "linux", reason="runs the installer with stand-ins for the Mac's own commands")
@pytest.mark.parametrize("env,args,ok,step,word", [({}, ["123456"], 1, "done", "Starting."), ({"REACHED": "false"}, [], 0, "run", "Local Network"), ({"ARM": "0"}, [], 0, "check", "Apple silicon"),
                                                  ({"SIGNED": "1"}, [], 0, "unpack", "signature"), ({}, ["remove"], 1, "remove", "is off this Mac")])
def test_the_installer(tmp_path, env, args, ok, step, word):
    reports, port = [], 0
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Spark(BaseHTTPRequestHandler):
        busy = 1

        def log_message(self, *a):
            pass

        def answer(self, code, body):
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/install/mac.zip" and Spark.busy:
                Spark.busy = 0
                return self.answer(503, b"soon")
            self.answer(200, b"zip" if self.path.endswith("zip") else hashlib.sha256(b"zip").hexdigest().encode())

        def do_POST(self):
            reports.append((self.path, self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.answer(200, b"{}")
    web = HTTPServer(("127.0.0.1", port), Spark)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    home, tools = tmp_path / "home", tmp_path / "bin"
    (home / "Applications").mkdir(parents=True)
    tools.mkdir()
    for name, body in STAND_INS.items():
        (tools / name).write_text("#!/bin/bash\n" + body + "\n")
        (tools / name).chmod(0o755)
    script = (ROOT / "mac/install.sh").read_text().replace("@SPARK@", f"http://127.0.0.1:{web.server_port}").replace("to=/Applications", "to=/nowhere").replace("in /Applications ", "in /nowhere ")
    said = subprocess.run(["bash", "-s", *args], input=script, capture_output=True, text=True, env={"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(home), **env}, timeout=60)
    web.shutdown()
    assert (said.returncode == 0) is bool(ok), said.stdout + said.stderr
    assert word in said.stdout
    path, log = reports[-1]
    assert f"ok={ok}&step={step}&name=mini" in path and str(home) not in log and "123456" not in log
    if step == "done":
        assert (home / "Library/Application Support/PineNote/join").read_text() == "123456"
        assert "PineNote.app/Contents/MacOS/PineNote" in (home / "Library/LaunchAgents/local.pinespeak.pinenote.plist").read_text()
        assert (home / "Applications/PineNote.app/Contents/Resources/app/pine.json").exists()


def test_the_seal_names_everything_macos_looks_at(tmp_path):
    """macOS 26 turned the first one away: "file added: Electron Helper.app"."""
    import plistlib
    app = tmp_path / "PineNote.app"
    helper = app / "Contents/Frameworks/Electron Helper (GPU).app/Contents"
    for folder in (helper / "MacOS", helper / "_CodeSignature", app / "Contents/_CodeSignature", app / "Contents/Resources"):
        folder.mkdir(parents=True)
    (helper / "MacOS/Electron Helper (GPU)").write_bytes(b"program")
    (helper / "Info.plist").write_bytes(plistlib.dumps({"CFBundleName": "Electron Helper (GPU)"}))
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "PineNote"}))
    (app / "Contents/Resources/a.txt").write_bytes(b"a")
    apps.name_programs(app)
    assert plistlib.loads((helper / "Info.plist").read_bytes())["CFBundleExecutable"] == "Electron Helper (GPU)"
    seal = lambda at, **files: (at / "_CodeSignature/CodeResources").write_bytes(plistlib.dumps({"files2": files}))
    seal(helper)
    text = {"hash2": hashlib.sha256(b"a").digest()}
    seal(app / "Contents", **{"Resources/a.txt": text})
    assert apps.unsealed(app) == ["Frameworks/Electron Helper (GPU).app"]
    seal(app / "Contents", **{"Resources/a.txt": text, "Frameworks/Electron Helper (GPU).app": {"cdhash": b"x" * 20}})
    assert apps.unsealed(app) == []
    (app / "Contents/Resources/a.txt").write_bytes(b"changed")
    assert apps.unsealed(app) == ["Resources/a.txt"]
    (app / "Contents/Resources/a.txt").unlink()
    assert apps.unsealed(app) == ["Resources/a.txt"]


def test_a_windows_computer_gets_the_parts_pine_box_installs(config):  # noqa: F811
    import io
    import zipfile

    from pinespeak.notebook import PARTS
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as c:
        script = c.get("/install/windows")
        assert script.status_code == 200 and app.state.apps.addresses[0] in script.text and "@SPARK@" not in script.text
        with zipfile.ZipFile(io.BytesIO(c.get("/install/windows.zip").content)) as z:
            assert set(z.namelist()) == set(PARTS)


@pytest.mark.skipif(sys.platform != "win32", reason="runs the installer in Windows PowerShell")
@pytest.mark.parametrize("signed_in,code,answers,ok,step,word", [(True, 0, True, 1, "done", "PineLink runs"), (False, 0, True, 0, "check", "not signed in"),
                                                              (True, 1, True, 0, "install", "Python is missing here"), (True, 0, False, 0, "spark", "PineNote does not open")])
def test_the_windows_line(tmp_path, signed_in, code, answers, ok, step, word):
    import io
    import os
    import zipfile
    from http.server import BaseHTTPRequestHandler, HTTPServer
    made, reports = io.BytesIO(), []
    with zipfile.ZipFile(made, "w") as z:  # a stand-in: nothing is installed on this computer
        z.writestr("pinelink/install-pinelink.ps1", "param([switch]$SystemService)\n" + ('throw "Python is missing here"' if code else 'Write-Host "Preparing $env:USERPROFILE"'))

    class Spark(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body = made.getvalue() if self.path.endswith(".zip") else b'{"ok":true}'
            self.send_response(200 if answers or self.path != "/notebook" else 500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            reports.append((self.path, self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.do_GET()
    web = HTTPServer(("127.0.0.1", 0), Spark)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    (tmp_path / "pinebox-desktop").mkdir()
    if signed_in:
        (tmp_path / "pinebox-desktop/pinebox-desktop.json").write_text('{"baseUrl":"http://x","apiKey":"private-key"}')
    at = f"http://127.0.0.1:{web.server_port}"
    line = tmp_path / "line.ps1"
    line.write_text((ROOT / "pinelink/windows/get-pinelink.ps1").read_text(encoding="utf-8").replace("@SPARK@", at), encoding="utf-8")
    said = subprocess.run(["powershell.exe", "-NoProfile", "-Command", f"Get-Content -Raw '{line}' | iex"], capture_output=True, text=True, timeout=90,
                          env={**os.environ, "APPDATA": str(tmp_path), "PINELINK_URL": at})
    web.shutdown()
    assert word in said.stdout, said.stdout + said.stderr
    path, log = reports[-1]
    assert f"ok={ok}&step={step}&name=" in path and "private-key" not in log and os.environ["USERPROFILE"] not in log
