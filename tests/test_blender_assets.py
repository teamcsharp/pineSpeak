"""Blender's file-backed clipboard is isolated from the real desktop in tests."""
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pinelink import blender_assets as models
from pinelink import pinelink_service as link
from tests.test_board import app, config, pinelink, ask  # noqa: F401


class Spark:
    def __init__(self):
        self.files, self.registered, self.count = {}, [], 0

    def stream(self, method, route, data, headers, timeout):
        from urllib.parse import parse_qs, urlsplit
        query = parse_qs(urlsplit(route).query)
        self.count += 1
        fid = f"{self.count:032x}"
        raw = data.read()
        row = {"id": fid, "page": query["page"][0], "name": query["name"][0],
               "folder": query["folder"][0], "size": len(raw)}
        self.files[fid] = row, raw
        reply = io.BytesIO(json.dumps({"uploaded_file": row}).encode())
        reply.status, reply.connection = 200, SimpleNamespace(close=lambda: None)
        return reply

    def post(self, route, body, timeout):
        self.registered.append(body)
        return self.get("/notebook/files/" + body["file"] + "/model")

    def get(self, route, timeout=30):
        fid = route.split("/")[-2]
        row, raw = self.files[fid]
        return 200, {"file": row, "resources": [], "source": self.registered[-1].get("source") if self.registered else "file",
                     "preview_id": self.registered[-1].get("preview") if self.registered else None}

    def download(self, route, path):
        fid = route.split("/")[-1]
        path.write_bytes(self.files[fid][1])
        return 200


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    copied, shared = [], []
    root = tmp_path / "blender-tmp"
    root.mkdir()
    original = b"BLENDER-v400\x00exact original IDs and geometry\x00"
    (root / "copybuffer.blend").write_bytes(original)
    b = models.ModelBridge(Spark(), {"blender_clipboard_dir": str(root)}, tmp_path / "cache",
                           lambda files: copied.append(files) or True, shared.append)
    b.sequence = lambda: 10
    b.copied, b.shared, b.original = copied, shared, original
    monkeypatch.setattr(models, "convert", lambda exe, src, dest, mode="preview": Path(dest).write_bytes(b"glTFpreview") or Path(dest))
    return b


def test_preserves_original_clipboard_bytes_and_returns_to_blender(bridge, tmp_path):
    result = bridge.import_buffer("note:design")
    primary = result["model"]["file"]["id"]
    assert bridge.spark.files[primary][1] == bridge.original
    assert result["original_sha256"] == hashlib.sha256(bridge.original).hexdigest()
    assert bridge.spark.registered == [{"file": primary, "source": "blender", "resources": [], "preview": "0" * 31 + "2"}]
    target = tmp_path / "second-instance" / "copybuffer.blend"
    copied = bridge.copy(primary, "blender", buffer=str(target))
    assert target.read_bytes() == bridge.original
    assert copied["automatic_paste"] is False
    assert bridge.copied == []  # never mistakes the Windows clipboard for Blender's buffer


def test_missing_converter_keeps_original_and_returns_warning(bridge, monkeypatch):
    def fail(*args, **kw):
        raise ValueError("Blender is not installed")
    monkeypatch.setattr(models, "convert", fail)
    result = bridge.import_buffer("note:design")
    assert result["warning"] == "Blender is not installed"
    assert len(bridge.spark.files) == 1
    assert bridge.spark.registered[0]["source"] == "blender"
    assert "preview" not in bridge.spark.registered[0]


def test_model_file_clipboard_export_and_pineshare(bridge, tmp_path):
    saved = bridge.import_buffer("note:design")["model"]["file"]["id"]
    assert bridge.copy(saved, "files")["copied"]
    assert Path(bridge.copied[0][0]).read_bytes() == bridge.original
    assert bridge.copy(saved, "pineshare")["queued"]
    assert Path(bridge.shared[0][0]).read_bytes() == bridge.original
    first = bridge.copy(saved, "folder", destination=str(tmp_path / "exports"))
    second = bridge.copy(saved, "folder", destination=str(tmp_path / "exports"))
    assert first["folder"] != second["folder"]
    assert (Path(first["folder"]) / "Blender objects.blend").read_bytes() == bridge.original


def test_rejects_unrelated_clipboard_paths_and_model_resource_traversal(bridge, tmp_path):
    with pytest.raises(ValueError, match="copybuffer.blend"):
        bridge.import_buffer("note:design", str(tmp_path / "other.blend"))
    with pytest.raises(ValueError, match="page"):
        bridge.import_buffer("../secrets")
    saved = bridge.import_buffer("note:design")["model"]["file"]["id"]
    with pytest.raises(ValueError, match="absolute"):
        bridge.copy(saved, "folder", destination="relative-folder")
    bridge.spark.files[saved][0]["name"] = "../not-a-model.blend"
    with pytest.raises(ValueError, match="invalid resource path"):
        bridge.copy(saved, "files")
    assert not (tmp_path / "not-a-model.blend").exists()


def test_local_routes_use_same_origin_guard(pinelink, bridge):  # noqa: F811
    pinelink.models = bridge
    status, body, headers = ask(pinelink, "GET", "/local/models")
    assert status == 200 and json.loads(body)["clipboard_available"]
    assert ask(pinelink, "GET", "/local/models", Origin="https://foreign.example")[0] == 403
    status, body, _ = ask(pinelink, "POST", "/local/models/import", json.dumps({"page": "note:design"}))
    assert status == 200 and json.loads(body)["model"]["preview_id"]
    assert ask(pinelink, "POST", "/local/models/import", json.dumps({"page": "invalid"}))[0] == 422


def test_program_relay_advertises_and_runs_native_model_commands(bridge, tmp_path):
    programs = link.Programs(bridge.spark, {}, lambda: 0, tmp_path, roots=[], models=bridge)
    offered = programs.offered()["pinenote-models"]
    tools = programs.tools("pinenote-models", offered, 30)["tools"]
    assert {t["name"] for t in tools} == {"blender_clipboard_status", "import_blender_clipboard", "copy_pinenote_model"}
    answer = programs.call("pinenote-models", offered, {"name": "import_blender_clipboard", "arguments": {"page": "note:design"}}, 30)
    assert not answer["isError"] and json.loads(answer["content"][0]["text"])["page"] == "note:design"
    assert programs.call("pinenote-models", offered, {"name": "unknown"}, 30)["isError"]


def test_real_asset_api_preserves_buffer_and_separate_preview(pinelink, bridge, tmp_path):  # noqa: F811
    bridge.spark = pinelink.spark
    status, page = pinelink.spark.post("/notebook/pages", {"title": "Model design", "page": "<p>Model design</p>"})
    assert status == 200
    result = bridge.import_buffer(page["id"])
    original = result["model"]["file"]["id"]
    assert result["model"]["source"] == "blender"
    assert result["model"]["preview_id"] != original
    assert len(result["model"]["resources"]) == 2
    dest = tmp_path / "restored" / "copybuffer.blend"
    bridge.copy(original, "blender", buffer=str(dest))
    assert dest.read_bytes() == bridge.original
    status, listed = pinelink.spark.get("/notebook/pages/" + page["id"] + "/models")
    assert status == 200 and len(listed["items"]) == 1


def test_conversion_runs_without_scripts_and_uses_isolated_buffer(monkeypatch, tmp_path):
    source, target = tmp_path / "original.obj", tmp_path / "converted.blend"
    source.write_text("v 0 0 0\n")
    def run(command, **kw):
        assert command[0] == "blender"
        assert "--disable-autoexec" in command and "--factory-startup" in command
        assert kw["env"]["TMP"] == kw["env"]["TEMP"] == kw["env"]["TMPDIR"]
        assert Path(kw["env"]["TMP"]) != tmp_path
        assert command[-3:] == [str(source.resolve()), str(target.resolve()), "buffer"]
        target.write_bytes(b"BLENDER-v400")
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(models.subprocess, "run", run)
    assert models.convert("blender", source, target, "buffer") == target.resolve()


def test_package_keeps_sibling_resources_and_checks_downloads(bridge, monkeypatch, tmp_path):
    saved = bridge.import_buffer("note:design")["model"]["file"]["id"]
    original = bridge.spark.files[saved][0]
    other = "a" * 32
    bridge.spark.files[other] = ({"id": other, "name": "color.png"}, b"texture")
    model = {"file": original, "resources": [
        {"id": saved, "name": original["name"], "path": "models/mesh.blend", "size": len(bridge.original)},
        {"id": other, "name": "color.png", "path": "textures/color.png", "sha256": hashlib.sha256(b"texture").hexdigest()}]}
    monkeypatch.setattr(bridge.spark, "get", lambda *a, **kw: (200, model))
    read = []
    download = bridge.spark.download
    monkeypatch.setattr(bridge.spark, "download", lambda route, path: read.append(route) or download(route, path))
    copied = bridge.copy(saved, "files")
    package = Path(copied["files"][0])
    assert len(read) == 2  # primary listed in resources is downloaded just once
    assert (package / "models/mesh.blend").read_bytes() == bridge.original
    assert (package / "textures/color.png").read_bytes() == b"texture"
    exported = Path(bridge.copy(saved, "folder", destination=str(tmp_path / "out"))["folder"])
    assert (exported / "models/mesh.blend").exists() and (exported / "textures/color.png").exists()
    model["resources"][1]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="saved content"):
        bridge.copy(saved, "files")


def test_large_page_bundle_streams_through_native_proxy(pinelink, bridge, tmp_path):  # noqa: F811
    bridge.spark = pinelink.spark
    status, page = pinelink.spark.post("/notebook/pages", {"page": "<p>Portable page</p>"})
    assert status == 200
    source = tmp_path / "companion.bin"
    source.write_bytes(os.urandom((4 << 20) + 10000))
    bridge._upload(source, page["id"], "model")
    status, packed, headers = ask(pinelink, "GET", "/notebook/pages/" + page["id"] + "/bundle")
    assert status == 200 and len(packed) > (4 << 20) and headers["Content-Type"] == "application/zip"
    status, raw, _ = ask(pinelink, "POST", "/notebook/pages/import", packed)
    assert status == 200, raw
    restored = json.loads(raw)
    assert restored["id"] != page["id"]
    status, markdown, _ = ask(pinelink, "GET", "/notebook/folders/" + restored["id"] + "/files/page.md")
    assert status == 200 and b"Portable page" in markdown
    assert pinelink.library_backup.run_once()["state"] == "ok"
    status, raw, _ = ask(pinelink, "POST", "/local/folder", json.dumps({"id": restored["id"]}))
    answer = json.loads(raw)
    assert status == 200 and answer["shared"] and Path(answer["path"]).name == "page.md"
    assert (Path(answer["folder"]) / "page.json").is_file()


def test_new_blender_copy_beats_stale_text_but_never_a_newer_windows_copy(bridge):
    sequence = [10]
    bridge.sequence = lambda: sequence[0]
    assert not bridge.status()["prefer_blender"]  # pre-existing clipboard order is unknown
    buffer = bridge.buffer()
    buffer.write_bytes(bridge.original + b"new copy")
    ready = bridge.status()
    assert ready["prefer_blender"] and ready["prefer_token"]
    assert bridge.status()["prefer_token"] == ready["prefer_token"]
    sequence[0] += 1  # normal Ctrl+C is newer, even if UI has an old cached status
    assert not bridge.status()["prefer_blender"]
    with pytest.raises(ValueError, match="clipboard changed"):
        bridge.import_buffer("note:design", prefer_token=ready["prefer_token"])
    sequence[0] += 1
    buffer.write_bytes(bridge.original + b"ambiguous simultaneous copy")
    assert not bridge.status()["prefer_blender"]
    buffer.write_bytes(bridge.original + b"clearly later Blender copy")
    ready = bridge.status()
    assert ready["prefer_blender"]
    assert bridge.import_buffer("note:design", prefer_token=ready["prefer_token"])["model"]
