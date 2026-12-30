"""The changelog of the pendant's firmware and of PineSpeak: every build is recorded by itself, and explained in the project."""
import json
import os
import subprocess
import time
import zipfile

import pytest

from pinespeak import archive, firmware
from pinespeak.store import Store
from test_service import auth, config  # noqa: F401 (config is a fixture)

HERE = firmware.ROOT / "docs/firmware"


def build(root, name, version, code, minutes_ago=5):
    """A folder as a firmware build leaves it."""
    app = root / "runtime/firmware-build" / name / "src/applications/clip"
    (app / "src").mkdir(parents=True)
    a, b, c = version.split(".")
    (app / "VERSION").write_text(f"VERSION_MAJOR = {a}\nVERSION_MINOR = {b}\nPATCHLEVEL = {c}\nVERSION_TWEAK = 0\n")
    (app / "src/button.c").write_text(code)
    out = root / "runtime/firmware-build" / name / "build"
    out.mkdir()
    (out.parent / "build.log").write_text("           FLASH:      923412 B     957952 B     96.39%\n             RAM:      448024 B       440 KB     99.44%\n")
    built = time.time() - minutes_ago * 60
    with zipfile.ZipFile(out / "dfu_application.zip", "w") as z:
        z.writestr("manifest.json", json.dumps({"files": [{"size": 1000, "version_MCUBOOT": version + "+0", "modtime": str(int(built))}, {"size": 5, "modtime": "1"}]}))
    os.utime(out / "dfu_application.zip", (built, built))


@pytest.fixture
def log(tmp_path):
    (tmp_path / "data").mkdir()
    store = Store(tmp_path / "data/pinespeak.sqlite3")
    (tmp_path / "docs/firmware").mkdir(parents=True)
    return firmware.FirmwareLog(store, tmp_path / "data/firmware", "http://127.0.0.1:9", root=tmp_path)


def test_a_new_build_is_recorded_with_its_code_memory_and_what_was_said(log, tmp_path):
    build(tmp_path, "one", "1.1.0", "a\nb\n", 60)
    build(tmp_path, "two", "1.1.1", "a\nc\nd\n", 5)
    log.store.save_capture("c1", "nabu", [("s", "The pendant should buzz twice")], started_at=time.time() - 1800)
    log.store.save_capture("c2", "nabu", [("s", "Buy bread")], started_at=time.time() - 1700)
    assert log.scan() == ["1.1.0", "1.1.1"] and log.scan() == []
    assert [i["version"] for i in log.view()["items"]] == ["1.1.1", "1.1.0"]
    got = log.entry("1.1.1")
    assert got["files"] == [{"path": "applications/clip/VERSION", "new": False, "added": 1, "removed": 1}, {"path": "applications/clip/src/button.c", "new": False, "added": 2, "removed": 1}]
    assert (got["flash"], got["flash_of"], got["ram"], got["ram_of"]) == (923412, 957952, 448024, 450560)
    assert got["base"] == "1.1.0" and not got["described"] and got["matched"] and got["title"] == "Not described yet"
    with log.store.connection() as db:
        archive.listing(db)
    assert [r["text"] for r in log.entry("1.1.1")["requests"]] == ["The pendant should buzz twice"]
    assert "+c" in log.patch("1.1.1") and log.patch("../x") is None and log.entry("9.9.9") is None


def test_a_build_that_is_still_being_made_waits_and_one_made_again_is_recorded_again(log, tmp_path):
    build(tmp_path, "one", "1.1.0", "a\n", 0)
    assert log.scan() == []
    zipped = tmp_path / "runtime/firmware-build/one/build/dfu_application.zip"
    for ago in (300, 200):
        os.utime(zipped, (time.time() - ago,) * 2)
        assert log.scan() == ["1.1.0"]


def test_notes_from_the_project_come_first(log, tmp_path):
    build(tmp_path, "one", "1.1.0", "a\n")
    log.scan()
    log.store.save_capture("c1", "nabu", [("s", "Make it shine")], started_at=time.time() - 1800)
    with log.store.connection() as db:
        pid = archive.listing(db)["items"][0]["id"]
    (tmp_path / "docs/firmware/1.1.0.json").write_text(json.dumps({"version": "1.1.0", "built": "2026-12-30T10:00"}))
    (tmp_path / "docs/firmware/1.1.0.md").write_text(f"---\ntitle: It shines\ninstalled: 2026-12-30T11:00\nrequests: {pid} capture:gone\ntyped: 2026-12-30T09:00 make it so: now\n---\n## What changed\n\nLight.\n")
    got = log.entry("1.1.0")
    assert got["title"] == "It shines" and got["described"] and got["running"] and not got["matched"]
    assert [r["text"] for r in got["requests"]] == ["Make it shine"] and got["typed"] == [{"at": "2026-12-30T09:00", "text": "make it so: now"}]


def test_the_pendant_says_what_it_runs_and_is_left_alone_while_recording(log, tmp_path, monkeypatch):
    import asyncio
    import httpx
    asked, state = [], {"now": "RECORDING"}

    def answer(request):
        asked.append(request.url.path)
        return httpx.Response(200, json={"data": {"state": state["now"]}} if request.url.path == "/api/status" else {"ok": True, "firmware": "1.1.0"})
    real = httpx.AsyncClient
    monkeypatch.setattr(firmware.httpx, "AsyncClient", lambda **k: real(transport=httpx.MockTransport(answer), base_url="http://clip"))
    asyncio.run(log.look())
    assert asked == ["/api/status"] and log.running is None
    state["now"] = "IDLE"
    asyncio.run(log.look())
    asyncio.run(log.look())
    assert asked == ["/api/status", "/api/status", "/api/version"] and log.running == "1.1.0" and "1.1.0" in log._installed()


def test_every_version_in_the_project_is_explained():
    """The hook behind the changelog: a version that is written down without its explanation does not pass."""
    versions = sorted((p.stem for p in HERE.glob("*.json") if firmware.NUMBER.match(p.stem)), key=firmware.key)
    assert versions[0] == "1.0.0" and len(versions) >= 9
    for version in versions:
        facts, (head, body) = json.loads((HERE / f"{version}.json").read_text(encoding="utf-8")), firmware.notes((HERE / f"{version}.md").read_text(encoding="utf-8"))
        assert facts["version"] == version and facts["sha256"] and facts["built"] and facts["flash"] and facts["ram"], version
        assert head.get("title") and "## What changed" in body and "## How it works" in body, version
        patch = HERE / f"{version}.patch"
        assert bool(facts["files"]) == patch.is_file(), version
        for f in facts["files"]:
            assert f["path"] in patch.read_text(encoding="utf-8"), (version, f["path"])
        drawn = HERE / f"{version}.screens.json"
        if drawn.is_file():
            import base64
            import zlib
            for name, film in json.loads(drawn.read_text()).items():
                assert len(zlib.decompress(base64.b64decode(film["z"]))) == film["count"] * 528, (version, name)


def test_pinespeaks_own_changes_by_day(log, tmp_path):
    assert log.changes() == [] and log.day("2026-12-30") is None  # no history here
    git = lambda *a, **e: subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@b", "-C", str(tmp_path), *a], check=True, capture_output=True, env={**os.environ, **e})
    git("init", "-q")
    for n, at in ((1, "2026-12-29T12:00:00"), (2, "2026-12-30T12:00:00")):
        (tmp_path / "f").write_text("x\n" * n)
        git("add", "f")
        git("commit", "-qm", f"Change {n}\n\nWhy it changed.\n\nCo-Authored-By: Someone <a@b>", GIT_AUTHOR_DATE=at, GIT_COMMITTER_DATE=at)
    days = log.changes()
    assert [d["day"] for d in days] == ["2026-12-30", "2026-12-29"]
    one = log.day("2026-12-30")["items"][0]
    assert (one["title"], one["body"], one["files"], one["added"], one["removed"]) == ("Change 2", "Why it changed.", 1, 1, 0)


def test_a_version_built_on_spark_is_brought_into_the_project(log, tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("firmware_notes", firmware.ROOT / "scripts/firmware_notes.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    build(tmp_path, "one", "1.1.0", "a\n", 60)
    build(tmp_path, "two", "1.1.1", "a\nb\n")
    log.scan()
    docs = log.written
    get = lambda path: {"code": log.patch("1.1.1")} if path.endswith("/code") else log.entry(path[1:])
    assert tool.missing(log.view()["items"], docs) == ["1.1.1", "1.1.0"]
    note = tool.bring("1.1.1", docs, get)
    assert not log.entry("1.1.1")["described"] and tool.missing(log.view()["items"], docs) == ["1.1.1", "1.1.0"]
    assert (docs / "1.1.1.patch").read_text() == log.patch("1.1.1") and json.loads((docs / "1.1.1.json").read_text())["base"] == "1.1.0"
    note.write_text(note.read_text().replace("Not described yet", "Better") + "## What changed\n\nMore.\n")
    assert log.entry("1.1.1")["described"] and tool.missing(log.view()["items"], docs) == ["1.1.0"]
    assert tool.bring("1.1.1", docs, get).read_text().endswith("More.\n")  # what was written stays


def test_the_manual_and_the_source_are_read_from_the_pendants_version(log, tmp_path):
    build(tmp_path, "one", "1.1.0", "/* c */\nint press(void)\n{\n}\n")
    source = tmp_path / "runtime/firmware-build/one/src"
    for name, text in {"guide/wifi.md": "---\ndescription: x\n---\n# Wi-Fi `modes`\n\nJoin a router.", "product/overview.md": "# The Clip\n\nTwo microphones.",
                       "release_notes/v0.9.0.md": "# Nine", "release_notes/v0.10.0.md": "# Ten", "firmware/development-log.md": "# Log", "README.md": "# Map", "assets/a.png": "png", "assets/b.html": "no", "secret.svg": "no"}.items():
        (source / "docs" / name).parent.mkdir(parents=True, exist_ok=True)
        (source / "docs" / name).write_text(text)
    assert log.manual() == {"version": None, "items": []} and log.page("guide/wifi") is None and log.sources()["items"] == [] and log.picture("a.png") is None
    log.scan()
    (log.written / "features.md").write_text("# What it does\n\nIt listens.")
    assert [(i["id"], i["title"], i["section"]) for i in log.manual()["items"]] == [
        ("yours/features", "What it does", "Your pendant"), ("product/overview", "The Clip", "The device"), ("guide/wifi", "Wi-Fi modes", "Using it"),
        ("release_notes/v0.10.0", "Ten", "The maker's versions"), ("release_notes/v0.9.0", "Nine", "The maker's versions")]
    assert [(i["id"], i["hits"]) for i in log.manual("ROUTER join")["items"]] == [("guide/wifi", 2)] and log.manual("router bread")["items"] == []
    page = log.page("guide/wifi")
    assert page["text"] == "Join a router." and page["version"] == "1.1.0" and not page["yours"] and log.page("yours/features")["yours"]
    assert log.picture("a.png")[1] == "image/png"
    for name in ("../secret.svg", "b.html", "none.png", "../../applications/clip/VERSION", str(source / "docs/secret.svg")):
        assert log.picture(name) is None, name
    for name in ("../README", "README", "../../VERSION", "firmware/development-log"):
        assert log.page(name) is None, name
    got = log.sources()["items"]
    assert [(i["title"], i["lines"]) for i in got][:1] == [("button.c", 4)] and got[0]["about"].startswith("Tells apart")
    assert [i["title"] for i in log.sources("press")["items"]] == ["button.c"]
    assert "int press" in log.source_file("applications/clip/src/button.c")["text"] and log.source_file("../one/src/docs/README.md") is None and log.source_file("docs/README.md") is None


def test_the_api_shows_the_changelog_and_the_manual(tmp_path, monkeypatch, config):  # noqa: F811
    from fastapi.testclient import TestClient
    from pinespeak.api import create_app
    monkeypatch.setattr(firmware.FirmwareLog, "look", _nothing)
    source = tmp_path / "source"
    (source / "docs/assets").mkdir(parents=True)
    (source / "docs/assets/a.svg").write_text("<svg/>")
    monkeypatch.setattr(firmware.FirmwareLog, "_source", lambda self: ("1.0.8", source))
    client = TestClient(create_app(config, start_worker=False, mount_mcp=False))
    base = "/api/v1/pinespeak/notebook"
    for path in ("/firmware", "/firmware/1.0.8", "/firmware/1.0.8/code", "/changes", "/manual", "/manual?q=glyphy", "/manual/page?id=yours/features", "/manual/picture?name=a.svg", "/source"):
        assert client.get(base + path).status_code in (401, 403), path
        assert client.get(base + path, headers=auth()).status_code == 200, path
    for path in ("/firmware/9.9.9", "/firmware/9.9.9/code", "/manual/page?id=nothing", "/manual/picture?name=../a.svg", "/source/file?id=none", "/changes/2001-01-01"):
        assert client.get(base + path, headers=auth()).status_code == 404, path
    assert client.get(base + "/manual/picture?name=a.svg", headers=auth()).headers["content-security-policy"] == "sandbox"


async def _nothing(self):
    return None
