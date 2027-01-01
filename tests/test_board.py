"""The Quick Board: files kept on Spark, handed on by PineLink, and sorted into the shared folder."""
import base64
import http.client
import importlib.util
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import types
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from pinelink import pinelink_service as link
from pinespeak import board
from pinespeak.api import BASE, create_app
from test_service import auth, config  # noqa: F401 (config is a fixture)

spec = importlib.util.spec_from_file_location("library_backup", Path(__file__).resolve().parents[1] / "pinelink/library_backup.py")
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)
PUT, WRITER, READER = BASE + "/notebook/board", auth("write-test-token"), auth("read-test-token")


@pytest.fixture
def app(config):
    return create_app(config, start_worker=False, mount_mcp=False)


def kept(config):
    return sorted(p.name for p in (config.data_dir / "board").glob("*"))


def test_anything_becomes_an_entry_that_can_grow(app, config):
    with TestClient(app) as web:
        assert web.post(PUT + "?name=a.png", content=b"x", headers=READER).status_code == 403
        page = web.post(PUT, params={"name": "..\\C:\\robot: v2.blend"}, content=b"BLENDER", headers=WRITER).json()
        assert page["board"] and page["text"] == "" and page["title"] == page["files"][0]["name"] == ".._C_robot_ v2.blend".lstrip(".")
        assert page["files"][0]["kind"] == "3D" and page["files"][0]["size"] == 7
        pid, fid = page["id"], page["files"][0]["id"]
        more = web.post(PUT, params={"name": "evil.html", "page": pid}, content=b"<script>1</script>", headers=WRITER).json()
        assert more["id"] == pid and [f["kind"] for f in more["files"]] == ["3D", "Documents"] and more["updated_at"] > page["updated_at"]
        assert web.post(PUT, params={"name": "a", "page": "note:none"}, content=b"x", headers=WRITER).status_code == 404
        assert len(kept(config)) == 2  # nothing left behind by the refused one
        # It is a page like any other: words, tags, and its own view.
        web.post(BASE + "/notebook/pages/" + pid, json={"page": "<h1>Robot</h1><p>second try</p>", "tags": ["models"]}, headers=WRITER)
        got = web.get(BASE + "/notebook/pages", params={"view": "board"}, headers=READER).json()["items"]
        assert [(i["text"], len(i["files"])) for i in got] == [("Robot\nsecond try", 2)] or got[0]["text"].startswith("Robot")
        assert web.get(BASE + "/notebook/pages", params={"view": "requests"}, headers=READER).json()["total"] == 0
        assert web.get(BASE + "/notebook/days", headers=READER).json()["counts"]["board"] == 1
        # A web page is only ever handed out as a file to save.
        answer = web.get(f"{BASE}/notebook/files/{more['files'][1]['id']}", headers=READER)
        assert answer.headers["content-type"] == "application/octet-stream" and answer.headers["content-disposition"].startswith("attachment")
        part = web.get(f"{BASE}/notebook/files/{fid}", headers={**READER, "Range": "bytes=2-4"})
        assert part.status_code == 206 and part.content == b"END"
        # A copied page shares the stored file; it goes when the last page using it does.
        twin = web.post(BASE + "/notebook/arrange", json={"ids": [pid], "copy": True}, headers=WRITER).json()["items"][0]
        assert twin["board"] and len(twin["files"]) == 2 and twin["files"][0]["id"] != fid and len(kept(config)) == 2
        assert len(web.post(f"{BASE}/notebook/files/{fid}/delete", headers=WRITER).json()["files"]) == 1
        assert len(kept(config)) == 2
        web.post(BASE + "/notebook/delete", json={"ids": [twin["id"]]}, headers=WRITER)
        assert len(kept(config)) == 1
        web.post(BASE + "/notebook/delete", json={"ids": [pid]}, headers=WRITER)
        assert kept(config) == []
        gone = [i["id"] for i in web.get(BASE + "/notebook/erased", headers=READER).json()["items"]]
        assert "file:" + fid in gone and pid in gone and twin["id"] in gone


def test_a_full_disk_is_refused(app, config, monkeypatch):
    with TestClient(app) as web:
        monkeypatch.setattr("pinespeak.notebook.shutil.disk_usage", lambda p: types.SimpleNamespace(free=board.KEEP_FREE))
        assert web.post(PUT + "?name=big.mp4", content=b"12345", headers=WRITER).status_code == 507 and kept(config) == []


@pytest.fixture
def pinelink(app, tmp_path, monkeypatch):
    """A real Spark service, with a real PineLink in front of it."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(.02)
    spark = link.SparkClient(f"http://127.0.0.1:{port}", "device-test-token", BASE)
    monkeypatch.setattr(link, "pinelink_data_dir", lambda: tmp_path / "pc")
    copied, shown = [], []
    service = types.SimpleNamespace(spark=spark, config={"backup_dir": str(tmp_path / "share/PineSpeak")}, copied=copied, shown=shown,
                                    _files_to_clipboard=lambda paths, whole=False, text="": copied.append(paths) or True, _show_in_explorer=shown.append,
                                    _library_file=link.PineLinkService._library_file, _board_file=link.PineLinkService._board_file,
                                    _safe_part=link.PineLinkService._safe_part, _long=link.PineLinkService._long)
    for name in ("copy_board_files", "show_note_files", "_fetch_board_file"):
        setattr(service, name, types.MethodType(getattr(link.PineLinkService, name), service))
    (tmp_path / "share").mkdir()
    service.library_backup = backup.LibraryBackup(spark, service.config["backup_dir"], tmp_path / "local", logging.getLogger("t"))
    front = ThreadingHTTPServer(("127.0.0.1", 0), link.make_handler(service))
    threading.Thread(target=front.serve_forever, daemon=True).start()
    service.port = front.server_address[1]
    yield service
    front.shutdown()
    server.should_exit = True
    thread.join(10)


def ask(service, method, path, body=None, **headers):
    conn = http.client.HTTPConnection("127.0.0.1", service.port, timeout=30)
    conn.request(method, "/notebook/api" + path, body, {k.replace("_", "-"): v for k, v in headers.items()})
    got = conn.getresponse()
    return got.status, got.read(), got.headers


def test_spark_tells_when_it_runs_an_older_program(pinelink, monkeypatch):
    from pinespeak import notebook
    assert json.loads(ask(pinelink, "GET", "/notebook/update")[1]) == {"waiting": False}
    monkeypatch.setattr(notebook, "time", types.SimpleNamespace(monotonic=lambda: time.monotonic() + 60, time=time.time))
    assert json.loads(ask(pinelink, "GET", "/notebook/update")[1]) == {"waiting": False}
    monkeypatch.setattr(notebook, "time", types.SimpleNamespace(monotonic=lambda: time.monotonic() + 120, time=time.time))
    monkeypatch.setattr(notebook, "hashlib", types.SimpleNamespace(sha256=lambda b: types.SimpleNamespace(digest=lambda: b"another")))
    assert json.loads(ask(pinelink, "GET", "/notebook/update")[1]) == {"waiting": True}


def test_from_one_computer_to_another_and_into_the_shared_folder(pinelink, config, tmp_path):
    film = os.urandom(9_000_000)  # more than PineLink holds for other requests
    assert ask(pinelink, "POST", "/notebook/board?name=x.mp4", b"x", Origin="http://elsewhere")[0] == 403
    status, raw, _ = ask(pinelink, "POST", "/notebook/board?name=Fly%20through%20%C3%A9.mp4", film)
    page = json.loads(raw)
    assert status == 200 and page["files"][0]["size"] == len(film) and pinelink.library_backup.wake.wait(5)
    fid = page["files"][0]["id"]
    status, raw, headers = ask(pinelink, "GET", "/notebook/files/" + fid, Range="bytes=8999990-")
    assert status == 206 and raw == film[-10:] and headers["Content-Type"] == "video/mp4" and "Access-Control-Allow-Origin" not in headers
    # Copied on another computer: the file itself is ready to paste.
    assert ask(pinelink, "POST", "/local/copy", json.dumps({"id": page["id"], "files": ["0" * 32]}))[0] == 404 and not pinelink.copied
    assert ask(pinelink, "POST", "/local/copy", json.dumps({"id": page["id"], "files": [fid]}))[0] == 200 and len(pinelink.copied.pop()) == 1
    assert ask(pinelink, "POST", "/local/copy", json.dumps({"id": page["id"]}))[0] == 200
    file = Path(pinelink.copied[0][0])
    assert file.name == "Fly through \u00e9.mp4" and file.read_bytes() == film
    assert ask(pinelink, "POST", "/local/copy", b'{"id":"note:../x"}')[0] == 422
    # A link and a note travel as well, each sorted by kind.
    for words in ('<p><a href="https://a.example/x">https://a.example/x</a></p>', "<p>remember this</p>"):
        assert ask(pinelink, "POST", "/notebook/pages", json.dumps({"page": words, "board": True}))[0] == 200
    assert pinelink.library_backup.run_once()["state"] == "ok"
    share = tmp_path / "share/PineSpeak"
    found = {p.parent.name: p for p in (share / "Quick Board").rglob("*") if p.is_file()}
    assert set(found) == {"Videos", "Links", "Notes"} and found["Videos"].read_bytes() == film and found["Videos"].name.endswith("_Fly through \u00e9.mp4")
    assert b"URL=https://a.example/x" in found["Links"].read_bytes() and found["Notes"].read_bytes() == b"remember this\n"
    assert ask(pinelink, "POST", "/local/folder", json.dumps({"id": page["id"]}))[0] == 200
    assert pinelink.shown[-1] == share / "Pages" / page["id"].replace(":", "_") / "page.md"
    # Nothing is fetched twice; a rewritten note replaces its copy, and what is deleted leaves the folder.
    fetched, real = [], pinelink.spark.download
    pinelink.spark.download = lambda route, path: fetched.append(route) or real(route, path)
    pinelink.library_backup.run_once()
    assert fetched == []
    note = next(i for i in json.loads(ask(pinelink, "GET", "/notebook/pages?view=board")[1])["items"] if i["text"] == "remember this")
    ask(pinelink, "POST", "/notebook/pages/" + note["id"], json.dumps({"page": "<p>remember that</p>"}))
    ask(pinelink, "POST", "/notebook/delete", json.dumps({"ids": [page["id"]]}))
    pinelink.library_backup.run_once()
    left = [p for p in (share / "Quick Board").rglob("*") if p.is_file()]
    assert sorted(p.parent.name for p in left) == ["Links", "Notes"]
    assert next(p for p in left if p.parent.name == "Notes").read_bytes() == b"remember that\n"


def test_a_broken_upload_keeps_nothing(pinelink, config):
    with socket.create_connection(("127.0.0.1", pinelink.port)) as raw:
        raw.sendall(f"POST /notebook/api/notebook/board?name=half.zip HTTP/1.1\r\nHost: 127.0.0.1:{pinelink.port}\r\nContent-Length: 1000\r\n\r\nabc".encode())
        time.sleep(.3)
    end = time.time() + 5
    while time.time() < end and any(n.startswith("new-") for n in kept(config)):
        time.sleep(.05)
    assert kept(config) == [] and json.loads(ask(pinelink, "GET", "/notebook/pages?view=board")[1])["total"] == 0


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_what_is_said_in_a_film_can_be_written_down(app, tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=250", str(tmp_path / "talk.mp3")], check=True)
    heard = []

    async def listen(pcm):
        heard.append(len(pcm) / 32000)
        return {"text": f" part {len(heard)} "}
    app.state.worker.whisper.transcribe_pcm = listen
    with TestClient(app) as web:
        page = web.post(PUT + "?name=talk.mp3", content=(tmp_path / "talk.mp3").read_bytes(), headers=WRITER).json()
        got = web.post(f"{BASE}/notebook/files/{page['files'][0]['id']}/words", headers=WRITER)
        assert got.json() == {"text": "part 1\n\npart 2"} and heard[0] <= 240 and abs(sum(heard) - 250) < 1
        bad = web.post(PUT + "?name=not.mp3", content=b"no sound here", headers=WRITER).json()
        assert web.post(f"{BASE}/notebook/files/{bad['files'][0]['id']}/words", headers=WRITER).status_code == 422
        other = web.post(PUT + "?name=a.zip", content=b"PK", headers=WRITER).json()
        assert web.post(f"{BASE}/notebook/files/{other['files'][0]['id']}/words", headers=WRITER).status_code == 422


@pytest.mark.skipif(os.name != "nt", reason="Windows clipboard")
def test_windows_is_handed_every_file(monkeypatch):
    """The real script, with the clipboard itself left alone."""
    paths, said = ["C:\\a b\\one \u00e9'.png", "C:\\two.blend"], []
    real = subprocess.run

    def stand_in(command, **more):
        command = [*command[:-1], "function Set-Clipboard([string[]]$LiteralPath){[Console]::Out.Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($LiteralPath -join '|')))}; " + command[-1]]
        done = real(command, **more)
        said.append(base64.b64decode(done.stdout).decode())
        return done
    monkeypatch.setattr(link.subprocess, "run", stand_in)
    assert link.PineLinkService._files_to_clipboard(paths) and link.PineLinkService._files_to_clipboard(paths[1:])
    assert said == ["|".join(paths), paths[1]]


@pytest.mark.skipif(os.name != "nt", reason="Windows clipboard")
def test_a_whole_entry_has_a_form_for_every_program(monkeypatch, tmp_path):
    """One picture is there as a file and as a picture, with the words of the entry. The clipboard itself is left alone."""
    import struct
    import zlib
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    one, two = tmp_path / "one \u00e9'.png", tmp_path / "two.txt"
    one.write_bytes(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 3, 2, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(b"\0" + b"\x40\x80\xc0" * 3 + b"\0" + b"\x40\x80\xc0" * 3)) + part(b"IEND", b""))
    two.write_text("two")
    said, real, put = [], subprocess.run, "[System.Windows.Forms.Clipboard]::SetDataObject($put, $true, 10, 50)"
    look = """$i=$put.GetImage(); $o=@{files=@($put.GetFileDropList()); text=$put.GetText(); png=$put.GetDataPresent('PNG'); wide=$(if($i){$i.Width}else{0})}
[Console]::Out.Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json $o -Compress))))"""

    def stand_in(command, **more):
        assert put in command[-1]
        done = real([*command[:-1], command[-1].replace(put, look)], **more)
        said.append(json.loads(base64.b64decode(done.stdout)))
        return done
    monkeypatch.setattr(link.subprocess, "run", stand_in)
    assert link.PineLinkService._files_to_clipboard([str(one)], True, "Caf\u00e9 \"quoted\"") and link.PineLinkService._files_to_clipboard([str(one), str(two)], True)
    assert said[0] == {"files": [str(one)], "text": "Caf\u00e9 \"quoted\"", "png": True, "wide": 3}
    assert said[1] == {"files": [str(one), str(two)], "text": "", "png": False, "wide": 0}


def test_a_folder_travels_whole(pinelink, config, tmp_path):
    deep = "robot/" + "/".join(["a long folder name " * 3] * 5)  # past the 260 characters of a plain Windows path
    pid = ""
    for folder, name, data in (("robot", "arm.blend", b"arm"), ("robot\\textures", "skin.png", b"skin"), (deep, "deep.txt", b"deep"), ("robot/../../up", "x.exe", b"MZ")):
        status, raw, _ = ask(pinelink, "POST", f"/notebook/board?name={name}&folder={link.urllib.parse.quote(folder)}" + ("&page=" + pid if pid else ""), data)
        assert status == 200
        pid = json.loads(raw)["id"]
    page = json.loads(raw)
    assert page["title"] == "robot" and [(f["name"], f["kind"], f["count"], f["size"]) for f in page["files"]] == [("robot", "Folders", 4, 13)]
    fid = page["files"][0]["id"]
    assert ask(pinelink, "POST", "/local/copy", json.dumps({"id": pid, "file": fid}))[0] == 200
    top = Path(pinelink.copied[-1][0])
    assert len(pinelink.copied[-1]) == 1 and top.name == "robot" and (top / "textures/skin.png").read_bytes() == b"skin" and (top / "up/x.exe").is_file()
    assert sum(len(files) for _, _, files in os.walk("\\\\?\\" + str(top) if os.name == "nt" else top)) == 4
    assert pinelink.library_backup.run_once()["state"] == "ok"
    kept_in = next((tmp_path / "share/PineSpeak/Quick Board/Folders").iterdir())
    assert kept_in.name.endswith("_robot") and (kept_in / "textures/skin.png").read_bytes() == b"skin"
    assert ask(pinelink, "POST", "/local/folder", json.dumps({"id": pid}))[0] == 200
    assert pinelink.shown[-1] == tmp_path / "share/PineSpeak/Pages" / pid.replace(":", "_") / "page.md"
    # The same name twice is kept twice, and the folder goes as one, leaving nothing behind.
    again = json.loads(ask(pinelink, "POST", "/notebook/board?name=arm.blend&folder=robot&page=" + pid, b"other arm")[1])
    assert again["files"][0]["count"] == 5
    names = [i["name"] for i in json.loads(ask(pinelink, "GET", f"/notebook/pages/{pid}/contents")[1])["items"]]
    assert "arm.blend" in names and "arm (2).blend" in names
    assert json.loads(ask(pinelink, "POST", f"/notebook/files/{fid}/delete", b"{}")[1])["files"] == [] and kept(config) == []
    pinelink.library_backup.run_once()
    assert list((tmp_path / "share/PineSpeak/Quick Board/Folders").iterdir()) == []


def test_pages_refer_to_what_they_talk_about_and_can_be_corrected(app):
    store = app.state.store

    def say(key, words):
        store.save_capture(key, "nabu", [("s", words)], started_at=time.time())
        return "capture:" + key
    with TestClient(app) as web:
        def refs(pid, **change):
            url = f"{BASE}/notebook/pages/{pid}/references"
            got = (web.post(url, json=change, headers=WRITER) if change else web.get(url, headers=READER)).json()
            return {r["title"]: r["words"] for r in got["refs"]}
        arm = web.post(PUT + "?name=RobotArm_v2.blend", content=b"x", headers=WRITER).json()["id"]
        web.post(PUT + "?name=final%20video.mp4", content=b"x", headers=WRITER)
        whole, apart, far = say("a", "Make the robot arm move faster"), say("b", "the arms of that robot look odd"), say("c", "a robot is here. " + "word " * 30 + "my arm hurts")
        other = say("d", "watch the final video of the week")
        assert refs(other) == {}, "everyday words point at nothing"
        # "arm" is too short to tell anything by itself, so the name run together and "robot" stand for this one.
        assert refs(whole) == {"RobotArm_v2.blend": ["robot arm", "robot"]} and refs(apart) == refs(far) == {"RobotArm_v2.blend": ["robot"]}
        got = web.get(f"{BASE}/notebook/pages/{arm}/references", headers=READER).json()
        assert {i["id"] for i in got["said_in"]} == {whole, apart, far} and "robot" in got["words"]["auto"]
        # Corrected for the entry: another word is used instead, on every page.
        change = lambda **c: web.post(f"{BASE}/notebook/board/words/{arm}", json=c, headers=WRITER)
        assert change(drop=["Robot"], add=["Robot Arms"]).json()["words"]["added"] == ["Robot Arms"]  # as typed
        assert refs(whole) == {"RobotArm_v2.blend": ["Robot Arms"]} and refs(apart) == refs(far) == {}
        change(restore=["robot"], drop=["robot arm"])
        assert refs(apart)
        # Corrected for one page only, both ways.
        assert refs(apart, entry=arm, shown=False) == {} and refs(whole)
        assert web.get(f"{BASE}/notebook/pages/{apart}/references", headers=READER).json()["hidden"] == [{"id": arm, "title": "RobotArm_v2.blend"}]
        assert refs(other, entry=arm, shown=True) == {"RobotArm_v2.blend": []}
        # Settings for all of them.
        web.post(BASE + "/notebook/board/matching", json={"level": "balanced", "ignore": ["Robots", "RobotArm"]}, headers=WRITER)
        assert refs(whole) == {}
        web.post(BASE + "/notebook/board/matching", json={"level": "exact", "ignore": []}, headers=WRITER)
        assert refs(far) == {}
        web.post(BASE + "/notebook/board/matching", json={"level": "balanced", "ignore": []}, headers=WRITER)
        # A word in everything that is said stops pointing at things.
        for n in range(8):
            say(f"r{n}", f"robot number {n}")
        assert refs(far) == {}
        web.post(BASE + "/notebook/delete", json={"ids": [arm]}, headers=WRITER)
        assert refs(other) == {} and web.post(f"{BASE}/notebook/board/words/{arm}", json={}, headers=WRITER).status_code == 404


def wait_for(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(.03)
    raise AssertionError("timed out")


def test_send_to_pine(pinelink, tmp_path):
    told = []
    pinelink.sender = link.BoardSender(pinelink.spark, lambda name, data: told.append((name, data)))
    done = lambda: [d for n, d in told if n == "send.done"]
    page = lambda n=-1: json.loads(ask(pinelink, "GET", "/notebook/pages/" + done()[n]["id"])[1])

    def send(path, body, **headers):
        conn = http.client.HTTPConnection("127.0.0.1", pinelink.port, timeout=30)
        conn.request("POST", "/send" + path, body if isinstance(body, bytes) else json.dumps(body), {k.replace("_", "-"): v for k, v in headers.items()})
        got = conn.getresponse()
        return got.status, json.loads(got.read())
    # Web pages can neither send nor read files from this PC; the extension may send, but not name files here.
    assert send("", {"text": "x"}, Origin="https://evil.example")[0] == 403 and send("", {"text": "x"}, Origin="null")[0] == 403
    assert send("", {"text": "x"}, Sec_Fetch_Site="cross-site")[0] == 403 and send("", {"text": "x"}, Host="evil.example")[0] == 403
    assert send("", {"paths": ["C:\\x"]}, Origin=link.EXTENSION_ORIGIN)[0] == 403 and told == []
    # Files chosen together in Explorer arrive one program at a time, and become one entry.
    kit = tmp_path / "kit"
    (kit / "inner").mkdir(parents=True)
    (kit / "a.txt").write_text("a")
    (kit / "inner/b.bin").write_bytes(os.urandom(3_000_000))
    (tmp_path / "song.mp3").write_bytes(b"la")
    assert send("", {"paths": [str(kit)]})[0] == 200 and send("", {"paths": [str(tmp_path / "song.mp3")]})[0] == 200
    wait_for(done)
    assert [(f["name"], f["count"], f["size"]) for f in page()["files"]] == [("kit", 2, 3_000_001), ("song.mp3", 1, 2)]
    assert told[0][1]["label"] == "2 items" and any(n == "send.progress" for n, _ in told)
    # What is typed in the small window lands on the entry.
    assert send("/details", {"id": done()[0]["id"], "title": "Kit for Mo", "tags": "kit, spare", "note": "first\n\nsecond <b>", "idea": True})[0] == 200
    assert (page()["title"], page()["tags"], page()["idea"], page()["text"]) == ("Kit for Mo", ["kit", "spare"], True, "first\n\nsecond <b>")
    # From the browser: words with where they came from, a link, and a picture.
    origin = {"Origin": link.EXTENSION_ORIGIN, "Sec_Fetch_Site": "none"}
    assert send("", {"text": "quoted words", "from": "https://a.example/p?x=1&y=2", "from_title": "A <page>"}, **origin)[0] == 200
    wait_for(lambda: len(done()) == 2)
    assert "quoted words" in page()["text"] and "From A <page>" in page()["text"] and 'href="https://a.example/p?x=1&amp;y=2"' in page()["page"]
    assert send("", {"url": "https://a.example/", "title": "A"}, **origin)[0] == 200
    wait_for(lambda: len(done()) == 3)
    assert page()["title"] == "A" and page()["board"]
    assert send("", {"url": "javascript:alert(1)"}, **origin)[0] == 422 and send("", {"text": " "})[0] == 422
    assert send("/file?name=cat.png&from=https%3A%2F%2Fa.example%2F&from_title=Cats", b"PNG", **origin)[0] == 200
    assert page()["files"][0]["name"] == "cat.png" and page()["text"] == "From Cats"
    # A saved web link is sent as a link, and what is not there says so.
    (tmp_path / "Site.url").write_text("[InternetShortcut]\nURL=https://b.example/\n")
    send("", {"paths": [str(tmp_path / "Site.url")]})
    wait_for(lambda: len(done()) == 5)
    assert page()["files"] == [] and page()["text"] == "https://b.example/" and page()["title"] == "Site"
    send("", {"paths": [str(tmp_path / "gone.txt")]})
    wait_for(lambda: any(n == "send.failed" for n, _ in told))
    # "Open" leaves the entry for the notebook window, once.
    ask(pinelink, "POST", "/local/goto", b'{"id":"note:x"}')
    assert json.loads(ask(pinelink, "GET", "/local/goto")[1]) == {"id": "note:x", "draw": None} and json.loads(ask(pinelink, "GET", "/local/goto")[1])["id"] is None


def test_the_browser_extension_has_the_id_pinelink_expects(tmp_path):
    import hashlib
    link.write_extension(tmp_path / "ext")
    manifest = json.loads((tmp_path / "ext/manifest.json").read_text())
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    assert link.EXTENSION_ORIGIN == "chrome-extension://" + "".join(chr(97 + int(c, 16)) for c in digest)


def test_a_picture_in_the_text_keeps_its_file_also_on_a_copy(tmp_path):
    from pinespeak import archive, board
    from pinespeak.store import Store
    look = "data:image/webp;base64,iVBORw0="
    with Store(tmp_path / "book.sqlite").connection() as db:
        page = archive.create(db, "<p>Look</p>")["id"]
        fid = board.add(db, page, "film.mp4", "b" * 32, 3, "0" * 64)
        text = f'<p><img src="{look}" alt="film &amp; more.mp4" data-file="{fid}"></p>'
        assert archive.update(db, page, {"page": text}, "me")["page"] == text
        assert "data-file" not in archive.clean(f'<img src="{look}" data-file="../x">') and archive.clean(f'<img data-file="{fid}">') == ""
        copy = archive.arrange(db, [page], copy=True)[0]
        assert copy["files"][0]["id"] != fid and copy["page"] == text.replace(fid, copy["files"][0]["id"])


def test_one_picture_of_the_screen_for_the_page(pinelink, monkeypatch):
    raw = bytes((1, 2, 3, 0)) * (20 * 16)
    asked = []
    monkeypatch.setattr(link, "grab_region", lambda *box: (asked.append(box), (*box, raw))[1])
    region = {"area": {"kind": "region", "left": -30, "top": 5, "width": 20, "height": 16}}
    assert ask(pinelink, "GET", "/local/snip")[0] == 404
    assert ask(pinelink, "POST", "/local/snip", json.dumps(region).encode())[0] == 200 and asked == [(-30, 5, 20, 16)]
    status, png, _ = ask(pinelink, "GET", "/local/snip")
    assert status == 200 and png == link.screen_png(20, 16, raw)
    assert ask(pinelink, "GET", "/local/snip")[0] == 404  # handed out once
    assert ask(pinelink, "POST", "/local/snip", json.dumps({"area": {"kind": "region", "left": 0, "top": 0, "width": 2, "height": 2}}).encode())[0] == 409

    def fails(*_):
        raise OSError("the screen could not be read")
    monkeypatch.setattr(link, "grab_region", fails)
    status, said, _ = ask(pinelink, "POST", "/local/snip", json.dumps(region).encode())
    assert status == 409 and "could not be read" in said.decode()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_film_has_a_thumbnail_and_the_frame_can_be_chosen(app, tmp_path):
    import io

    from PIL import Image
    film, colours = tmp_path / "f.mp4", ("red", "blue")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *[a for c in colours for a in ("-f", "lavfi", "-i", f"color={c}:size=320x180:rate=24:duration=2")],
                    "-filter_complex", "[0][1]concat=n=2:v=1", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(film)], check=True)

    def seen(answer):
        assert answer.status_code == 200 and answer.headers["content-type"] == "image/jpeg"
        with Image.open(io.BytesIO(answer.content)) as p:
            r, _, b = p.convert("RGB").getpixel((p.width // 2, p.height // 2))
            return p.size, "red" if r > b else "blue"
    with TestClient(app) as web:
        page = web.post(PUT, params={"name": "f.mp4"}, content=film.read_bytes(), headers=WRITER).json()
        fid, look = page["files"][0]["id"], BASE + "/notebook/files/" + page["files"][0]["id"] + "/look"
        assert page["files"][0]["look"] is None
        assert seen(web.get(look, headers=READER)) == ((320, 180), "red")
        assert web.post(look, json={"seconds": 3}, headers=READER).status_code == 403
        after = web.post(look, json={"seconds": 3, "crop": [.5, 0, .25, 1]}, headers=WRITER).json()
        assert after["files"][0]["look"] and after["updated_at"] > page["updated_at"]
        assert seen(web.get(look, headers=READER)) == ((80, 180), "blue")
        assert web.get(look + "/choice", headers=READER).json() == {"seconds": 3.0, "crop": [.5, 0, .25, 1]}
        assert seen(web.post(look, json={"seconds": 99}, headers=WRITER) and web.get(look, headers=READER))[1] == "red"  # past its end: its first frame
        assert web.post(look, json={"crop": [.9, 0, .5, 1]}, headers=WRITER).status_code == 422
        assert web.post(look, json={}, headers=WRITER).json()["files"][0]["look"] is None
        assert seen(web.get(look, headers=READER))[1] == "red"
        web.post(BASE + "/notebook/files/" + fid + "/delete", json={}, headers=WRITER)
        assert web.get(look, headers=READER).status_code == 404
        out = io.BytesIO()
        Image.new("RGB", (1300, 650), "blue").save(out, "PNG")
        page = web.post(PUT, params={"name": "p.png"}, content=out.getvalue(), headers=WRITER).json()
        assert seen(web.get(BASE + "/notebook/files/" + page["files"][0]["id"] + "/look", headers=READER)) == ((640, 320), "blue")
        page = web.post(PUT, params={"name": "a.txt"}, content=b"words", headers=WRITER).json()
        assert web.get(BASE + "/notebook/files/" + page["files"][0]["id"] + "/look", headers=READER).status_code == 415
