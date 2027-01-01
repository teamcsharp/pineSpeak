"""Real portable folders, model companions and the PC's shared-folder mirror."""
import base64
import hashlib
import io
import json
import logging
import os
import sqlite3
import zipfile
from urllib.parse import unquote

import pytest

from pinespeak import archive, board
from pinespeak.page_folders import PageFolders, folder_name, safe_relative
from pinespeak.store import Store
from test_library_backup import Spark, mod as backup_module


@pytest.fixture
def notebook(tmp_path):
    data = tmp_path / "data"
    store = Store(data / "test.sqlite")
    with store.connection() as db:
        page = archive.create(db, "<p>A <b>three-dimensional</b> idea.</p>", title="Prototype", idea=True)["id"]
        # The folder module also works for libraries without the new model tables.
    return store, data, page, PageFolders(store, data)


def attach(store, data, page, name, raw, folder=""):
    digest = hashlib.sha256(raw).hexdigest()
    (data / "board").mkdir(exist_ok=True)
    (data / "board" / digest).write_bytes(raw)
    with store.connection() as db:
        return board.add(db, page, name, digest, len(raw), digest, folder)


def register(store, model, preview, resources, view):
    with store.connection() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS notebook_models(file TEXT PRIMARY KEY,preview TEXT,resources TEXT NOT NULL,source TEXT NOT NULL,view TEXT,updated_at REAL);
            CREATE TABLE IF NOT EXISTS notebook_asset_files(file TEXT PRIMARY KEY);
        """)
        db.execute("INSERT INTO notebook_models(file,preview,resources,source,view,updated_at) VALUES(?,?,?,?,?,1)",
                   (model, preview, json.dumps(resources), "blender", json.dumps(view)))


def test_model_folder_is_self_contained_and_view_survives_export(notebook):
    store, data, page, folders = notebook
    mesh = attach(store, data, page, "robot.obj", b"mtllib materials/body.mtl\nv 0 0 0\n", "robot")
    material = attach(store, data, page, "body.mtl", b"map_Kd ../textures/body.png\n", "robot/materials")
    texture = attach(store, data, page, "body.png", b"texture-bytes", "robot/textures")
    original = attach(store, data, page, "copybuffer.blend", b"BLENDER-original", "robot")
    view = {"position": [1, 2, 3], "target": [0, 0, 0], "zoom": 1}
    register(store, original, mesh, [mesh, material, texture], view)
    manifest = folders.sync(page)
    path = data / "pages" / folder_name(page)
    assert (path / "page.md").read_text(encoding="utf-8").startswith("# Prototype\n\nA **three-dimensional** idea.")
    assert (path / "assets/robot/robot.obj").read_bytes() == b"mtllib materials/body.mtl\nv 0 0 0\n"
    assert (path / "assets/robot/materials/body.mtl").read_bytes() == b"map_Kd ../textures/body.png\n"
    assert (path / "assets/robot/textures/body.png").read_bytes() == b"texture-bytes"
    metadata = json.loads((path / "page.json").read_text(encoding="utf-8"))
    assert metadata["models"][0] == {"id": original, "path": "assets/robot/copybuffer.blend", "preview": "assets/robot/robot.obj",
                                      "resources": ["assets/robot/robot.obj", "assets/robot/materials/body.mtl", "assets/robot/textures/body.png"], "source": "blender", "view": view}
    assert not (path / "media").exists()
    assert len(manifest["files"]) == 7
    with folders.bundle(page) as stream, zipfile.ZipFile(stream) as bundle:
        assert len(bundle.namelist()) == 7
        assert bundle.read(folder_name(page) + "/assets/robot/copybuffer.blend") == b"BLENDER-original"
        assert json.loads(bundle.read(folder_name(page) + "/page.json"))["models"][0]["view"] == view


def test_first_materialization_preserves_an_unmanaged_attachment_path(notebook):
    store, data, page, folders = notebook
    attach(store, data, page, "reference.png", b"page-picture")
    target = data / "pages" / folder_name(page) / "media/reference.png"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"external-picture")
    with pytest.raises(OSError, match="unmanaged"):
        folders.sync(page)
    assert target.read_bytes() == b"external-picture"
    assert not (target.parents[1] / "page.md").exists()


def test_partial_materialization_remains_retryable_without_claiming_user_files(notebook, monkeypatch):
    store, data, page, folders = notebook
    attach(store, data, page, "reference.png", b"page-picture")
    home = data / "pages" / folder_name(page)
    write = folders._write
    def fail(path, *args, **kwargs):
        if path.name == "reference.png":
            raise OSError("temporary copy failure")
        return write(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(folders, "_write", fail)
        with pytest.raises(OSError, match="temporary copy failure"):
            folders.sync(page)
    (home / "personal.txt").write_text("keep this", encoding="utf-8")
    PageFolders(store, data).sync(page)
    assert (home / "media/reference.png").read_bytes() == b"page-picture"
    assert (home / "personal.txt").read_text(encoding="utf-8") == "keep this"
    manifest = json.loads((home / ".pinenote.json").read_text(encoding="utf-8"))
    assert "personal.txt" not in {item["path"] for item in manifest["files"]}


def test_inline_images_become_media_without_fetching_external_urls(notebook):
    store, data, page, folders = notebook
    raw = b"a-pasted-png"
    image = "data:image/png;base64," + base64.b64encode(raw).decode()
    with store.connection() as db:
        archive.update(db, page, {"page": '<p>A picture:</p><img src="' + image + '" alt="sketch"><p><a href="https://example.invalid/model.glb">reference</a></p>'}, "test")
    folders.sync(page)
    path = data / "pages" / folder_name(page)
    md = (path / "page.md").read_text(encoding="utf-8")
    assert "data:image" not in md and "![sketch](<media/inline-" in md
    assert "https://example.invalid/model.glb" in md
    assert [f.read_bytes() for f in (path / "media").iterdir()] == [raw]
    assert "data:image" not in (path / "page.json").read_text(encoding="utf-8")


def test_changed_pages_media_removal_and_deletion_keep_untracked_files(notebook):
    store, data, page, folders = notebook
    file = attach(store, data, page, "recording.wav", b"recorded")
    assert folders.sync_changed() == [page]
    path = data / "pages" / folder_name(page)
    (path / "my-extra.txt").write_text("hand-added", encoding="utf-8")
    assert folders.sync_changed() == []
    with store.connection() as db:
        board.remove(db, [board.get(db, file)])
        archive.update(db, page, {"page": "<h2>Revision</h2><p>new content</p>"}, "test")
    assert folders.sync_changed() == [page]
    assert "## Revision" in (path / "page.md").read_text(encoding="utf-8")
    assert not (path / "media").exists()
    with store.connection() as db:
        db.execute("DELETE FROM prompts WHERE id=?", (page,))
    # A fresh instance discovers previously materialized pages for deletion too.
    assert PageFolders(store, data).sync_changed() == [page]
    assert [p.name for p in path.iterdir()] == ["my-extra.txt"]


@pytest.mark.parametrize("relative", ["../outside", "/absolute", "assets/../outside", "assets\\outside", "assets/C:/x", "assets/CON.obj", "assets/foo. /x", "media//x", "assets/file:stream"])
def test_page_file_paths_never_escape(notebook, relative):
    store, data, page, folders = notebook
    assert not safe_relative(relative)
    with pytest.raises((KeyError, ValueError)):
        folders.file(page, relative)
    with pytest.raises(ValueError):
        folders.sync("../../outside")


def test_reserved_names_and_case_collisions_have_distinct_portable_paths(notebook):
    store, data, page, folders = notebook
    attach(store, data, page, "CON.obj", b"reserved")
    attach(store, data, page, "robot.obj", b"a", "PARTS")
    attach(store, data, page, "robot.obj", b"b", "parts")
    manifest = folders.sync(page)
    paths = [f["path"] for f in manifest["files"]]
    assert "assets/_CON.obj" in paths
    assert len(paths) == len(set(p.casefold() for p in paths))
    assert all(safe_relative(path) for path in paths)


def test_missing_attachment_does_not_publish_an_incomplete_new_manifest(notebook):
    store, data, page, folders = notebook
    old = folders.sync(page)
    fid = attach(store, data, page, "model.glb", b"glb")
    with store.connection() as db:
        blob = board.get(db, fid)["blob"]
    (data / "board" / blob).unlink()
    with pytest.raises(OSError, match="missing or incomplete"):
        folders.sync(page)
    path = data / "pages" / folder_name(page)
    assert json.loads((path / ".pinenote.json").read_text(encoding="utf-8")) == old
    assert "model.glb" not in (path / "page.md").read_text(encoding="utf-8")


def test_bundle_roundtrip_restores_inline_media_models_and_default_view(notebook, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    original = attach(store, data, page, "copybuffer.blend", b"BLENDER-original")
    preview = attach(store, data, page, "preview.glb", b"glTF-preview")
    texture = attach(store, data, page, "surface.png", b"model-texture", "textures")
    view = {"position": [2, 3, 4], "target": [0, 0, 0], "up": [0, 1, 0], "rotation": [0, .5, 0], "fov": 45, "zoom": 1}
    register(store, original, preview, [original, preview, texture], view)
    drawing = {"strokes": [{"k": "pen", "c": "#123456", "w": 2, "p": [10, 20, 30, 40]}], "paper": "college", "shade": ""}
    with store.connection() as db:
        archive.update(db, page, {"page": '<p>My prototype</p><img src="data:image/png;base64,cGl4ZWw=" data-file="' + original + '" alt="Model">', "ink": drawing}, "test")
    with folders.bundle(page) as stream:
        made = folders.import_bundle(stream)
    assert made["id"] != page and made["title"] == "Prototype"
    assert made["text"] == "My prototype"
    assert made["ink"] == drawing
    with store.connection() as db:
        from pinespeak import models
        restored = models.listing(db, made["id"])
        assert len(restored) == 1 and restored[0]["source"] == "blender" and restored[0]["view"] == view
        assert restored[0]["file"]["id"] != original and restored[0]["preview_id"] != preview
        assert len(restored[0]["resources"]) == 3
        assert restored[0]["file"]["id"] in made["page"] and original not in made["page"]
        assert "data:image/png;base64,cGl4ZWw=" in made["page"]
        original_copy = board.get(db, restored[0]["file"]["id"])
        assert (data / "board" / original_copy["blob"]).read_bytes() == b"BLENDER-original"
    markdown = folders.file(made["id"], "page.md").read_text(encoding="utf-8")
    assert "[copybuffer.blend](<assets/copybuffer.blend>)" in markdown
    assert "![copybuffer.blend]" not in markdown


def rewrite_bundle(stream, change):
    stream.seek(0)
    with zipfile.ZipFile(stream) as source:
        entries = {name: source.read(name) for name in source.namelist()}
    change(entries)
    changed = io.BytesIO()
    with zipfile.ZipFile(changed, "w") as target:
        for name, raw in entries.items():
            target.writestr(name, raw)
    changed.seek(0)
    return changed


@pytest.mark.parametrize("change", ["traversal", "checksum", "model", "shape"])
def test_invalid_import_is_atomic_and_removes_staged_blobs(notebook, monkeypatch, change):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    fid = attach(store, data, page, "model.glb", b"model-original")
    register(store, fid, None, [fid], {"position": [1, 2, 3], "target": [0, 0, 0]})
    before = sorted(p.name for p in (data / "board").iterdir())
    def corrupt(entries):
        root = folder_name(page) + "/"
        if change == "traversal":
            entries[root + "../../escaped.glb"] = b"bad"
        elif change == "checksum":
            entries[root + "assets/model.glb"] = b"model-corrupt!"
        else:
            meta = json.loads(entries[root + "page.json"])
            if change == "model":
                meta["models"][0]["source"] = "untrusted"
            else:
                meta["files"][0]["path"] = ["wrong type"]
            entries[root + "page.json"] = json.dumps(meta).encode()
    with folders.bundle(page) as stream, rewrite_bundle(stream, corrupt) as changed:
        with pytest.raises(ValueError):
            folders.import_bundle(changed)
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM prompts").fetchone()[0] == 1
    assert sorted(p.name for p in (data / "board").iterdir()) == before


def test_a_missing_attachment_does_not_block_other_pages_materializing(notebook):
    store, data, page, folders = notebook
    fid = attach(store, data, page, "missing.obj", b"missing")
    with store.connection() as db:
        (data / "board" / board.get(db, fid)["blob"]).unlink()
        good = archive.create(db, "<p>Still saved</p>")["id"]
    with pytest.raises(OSError, match="other pages were updated"):
        folders.sync_changed()
    assert (data / "pages" / folder_name(good) / "page.md").is_file()


def test_recording_audio_and_inline_dictations_are_portable_without_leaking_paths(notebook, tmp_path, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    recording = tmp_path / "private-recordings/voice.ogg"
    recording.parent.mkdir()
    recording.write_bytes(b"original-voice")
    store.index({"id": "voice", "device_id": "Clip", "session_id": "1", "path": str(recording),
                 "digest": hashlib.sha256(recording.read_bytes()).hexdigest(), "size": recording.stat().st_size, "duration": 1, "metadata": {}}, {"text": "A dictated thought"})
    store.index({"id": "missing", "device_id": "Clip", "session_id": "2", "path": str(tmp_path / "unavailable.ogg"),
                 "digest": "unknown", "size": 15, "duration": 1, "metadata": {}}, {"text": "An old recording"})
    with store.connection() as db:
        db.execute("UPDATE prompts SET inline_in=? WHERE id IN ('recording:voice','recording:missing')", (page,))
    manifest = folders.sync(page)
    assert folders.file(page, "media/recordings/voice.ogg").read_bytes() == b"original-voice"
    info = json.loads(folders.file(page, "page.json").read_text(encoding="utf-8"))
    assert len(info["recordings"]) == 2 and info["recordings"][1] == {"id": "recording:missing", "available": False}
    assert str(recording.parent) not in json.dumps(info)
    assert len(manifest["files"]) == 4
    assert folders.file("recording:voice", "media/recordings/voice.ogg").read_bytes() == b"original-voice"
    with folders.bundle(page) as stream:
        imported = folders.import_bundle(stream)
    assert folders.file(imported["id"], "media/recordings/voice.ogg").read_bytes() == b"original-voice"
    recording.unlink()  # its already-materialized copy outlives an offline drive
    assert folders.file(page, "media/recordings/voice.ogg").read_bytes() == b"original-voice"
    offline = json.loads(folders.file(page, "page.json").read_text(encoding="utf-8"))["recordings"][0]
    assert offline["available"] and offline["source_available"] is False
    store.delete_history("recording:voice", "test")  # explicit deletion still wins
    folders.sync_changed()
    assert not (data / "pages" / folder_name(page) / "media/recordings/voice.ogg").exists()


@pytest.mark.parametrize("keep", [True, False])
def test_takeout_model_carries_preview_and_shared_texture_without_breaking_source(notebook, keep):
    from pinespeak import models
    store, data, page, folders = notebook
    original = attach(store, data, page, "model.blend", b"BLENDER")
    preview = attach(store, data, page, "preview.glb", b"glTF")
    texture = attach(store, data, page, "surface.png", b"surface", "textures")
    remaining = attach(store, data, page, "other.obj", b"v 0 0 0")
    image = lambda fid: '<img src="data:image/png;base64,cGl4ZWw=" data-file="' + fid + '">'
    view = models.ModelView(position=(2, 3, 4), target=(0, 0, 0))
    with store.connection() as db:
        models.register(db, models.RegisterModel(file=original, preview=preview, resources=[texture], source="blender"))
        models.save_view(db, original, view)
        models.register(db, models.RegisterModel(file=remaining, resources=[texture]))
        archive.update(db, page, {"page": "<p>All models</p>" + image(original) + image(remaining) + image(texture)}, "test")
        made = archive.take_out(db, page, "<p>Chosen model</p>" + image(original) + image(texture), keep=keep)
        files = {r["name"]: r for r in board.of_page(db, made["id"])}
        assert set(files) == {"model.blend", "preview.glb", "surface.png"}
        taken = models.describe(db, files["model.blend"]["id"])
        assert taken["preview_id"] == files["preview.glb"]["id"] and taken["view"] == view.model_dump(mode="json")
        assert {r["id"] for r in taken["resources"]} == {r["id"] for r in files.values()}
        assert files["surface.png"]["id"] != texture and files["preview.glb"]["id"] != preview
        assert (files["model.blend"]["id"] != original) is keep
        assert files["model.blend"]["id"] in made["page"] and files["surface.png"]["id"] in made["page"]
        kept = models.describe(db, remaining)
        assert texture in {r["id"] for r in kept["resources"]}
        assert board.get(db, texture)["page"] == page
        assert board.get(db, preview)["page"] == page
        assert len(list((data / "board").iterdir())) == 4  # references share originals


def test_a_full_disk_defers_only_the_folder_copy(notebook, monkeypatch):
    import types
    store, data, page, folders = notebook
    attach(store, data, page, "model.glb", b"model")
    monkeypatch.setattr("pinespeak.page_folders.shutil.disk_usage", lambda _: types.SimpleNamespace(free=board.KEEP_FREE))
    assert folders.sync_saved(page) is False
    with store.connection() as db:
        assert archive.get(db, page)["title"] == "Prototype"
        assert len(board.of_page(db, page)) == 1
    assert not (data / "pages" / folder_name(page) / "assets/model.glb").exists()


def test_bundle_keeps_notebook_membership_unless_destination_overrides_it(notebook, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    with store.connection() as db:
        original = archive.save_book(db, name="Product ideas", add=[page])["id"]
        override = archive.save_book(db, name="Imported designs")["id"]
    with folders.bundle(page) as stream:
        same = folders.import_bundle(stream)
        assert same["notebooks"] == [original]
        stream.seek(0)
        chosen = folders.import_bundle(stream, book=override)
        assert chosen["notebooks"] == [override]
        with store.connection() as db:
            archive.save_book(db, original, removed=True)
        stream.seek(0)
        recovered = folders.import_bundle(stream)
    with store.connection() as db:
        restored_book = db.execute("SELECT id,name FROM prompt_books WHERE id=?", (recovered["notebooks"][0],)).fetchone()
        assert restored_book["name"] == "Product ideas" and restored_book["id"] != original


def test_notebook_renames_refresh_folder_metadata(notebook):
    store, data, page, folders = notebook
    with store.connection() as db:
        book = archive.save_book(db, name="First name", add=[page])["id"]
    folders.sync_changed()
    with store.connection() as db:
        archive.save_book(db, book, name="Second name")
    assert page in folders.sync_changed()
    metadata = json.loads((data / "pages" / folder_name(page) / "page.json").read_text(encoding="utf-8"))
    assert metadata["notebooks"] == [{"id": book, "name": "Second name"}]


@pytest.mark.parametrize("mutation", [lambda meta: [], lambda meta: {**meta, "files": [False]}, lambda meta: {**meta, "notebooks": [{"id": 11111111111111111111111111111111, "name": "Invalid"}]}, lambda meta: {**meta, "models": [{"path": []}]}])
def test_invalid_metadata_types_fail_cleanly(notebook, monkeypatch, mutation):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    def change(entries):
        path = folder_name(page) + "/page.json"
        entries[path] = json.dumps(mutation(json.loads(entries[path]))).encode()
    with folders.bundle(page) as stream, rewrite_bundle(stream, change) as changed:
        with pytest.raises(ValueError):
            folders.import_bundle(changed)


def test_empty_image_src_in_imported_html_is_cleaned_without_crashing(notebook, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    def change(entries):
        path = folder_name(page) + "/page.json"
        meta = json.loads(entries[path])
        meta["html"] = "<p>Notes</p><img src>"
        entries[path] = json.dumps(meta).encode()
        entries[folder_name(page) + "/"] = b""  # ordinary ZIP tools include directory entries
        entries[folder_name(page) + "/media/"] = b""
    with folders.bundle(page) as stream, rewrite_bundle(stream, change) as changed:
        assert folders.import_bundle(changed)["page"] == "<p>Notes</p>"


def test_export_repairs_modified_mirrors_and_checks_the_bytes_actually_packed(notebook):
    store, data, page, folders = notebook
    attach(store, data, page, "model.glb", b"original")
    folders.sync(page)
    path = data / "pages" / folder_name(page) / "assets/model.glb"
    earlier = path.stat().st_mtime_ns
    path.write_bytes(b"modified")  # same byte count must still be detected
    os.utime(path, ns=(earlier + 1_000_000_000, earlier + 1_000_000_000))
    with folders.bundle(page) as stream, zipfile.ZipFile(stream) as packed:
        assert packed.read(folder_name(page) + "/assets/model.glb") == b"original"
    prior = path.stat()
    path.write_bytes(b"modified")
    os.utime(path, ns=(prior.st_atime_ns, prior.st_mtime_ns))  # even forged mtimes cannot produce an inconsistent ZIP
    with pytest.raises(ValueError, match="checksum no longer matches"):
        folders.bundle(page)


class FolderSpark(Spark):
    def __init__(self, folders):
        super().__init__()
        self.folders, self.bad = folders, False

    def get(self, route, timeout=8):
        if self.up and route == "/notebook/folders/shared?history=true":
            return 200, self.folders.shared()
        return super().get(route, timeout)

    def download(self, route, path):
        prefix = "/notebook/folders/"
        page, relative = route[len(prefix):].split("/files/", 1)
        raw = self.folders.file(unquote(page), unquote(relative)).read_bytes()
        path.write_bytes(b"corrupt" if self.bad else raw)
        return 200


def test_pc_backup_keeps_page_folder_layout_and_retries_corrupt_downloads(notebook, tmp_path):
    store, data, page, folders = notebook
    attach(store, data, page, "model.glb", b"whole-model")
    spark = FolderSpark(folders)
    (tmp_path / "share").mkdir()
    backup = backup_module.LibraryBackup(spark, str(tmp_path / "share/PineSpeak"), tmp_path / "local", logging.getLogger("t"))
    spark.bad = True
    assert backup.run_once()["state"] == "spark_unavailable"
    assert not list((tmp_path / "share").rglob("*.glb"))
    spark.bad = False
    assert backup.run_once()["state"] == "ok"
    root = tmp_path / "share/PineSpeak/Pages" / folder_name(page)
    assert (root / "assets/model.glb").read_bytes() == b"whole-model"
    assert (root / "page.md").is_file() and (root / "page.json").is_file()
    (root / "extra.txt").write_text("keep", encoding="utf-8")
    with store.connection() as db:
        db.execute("DELETE FROM prompts WHERE id=?", (page,))
    assert backup.run_once()["state"] == "ok"
    assert [p.name for p in root.iterdir() if p.is_file()] == ["extra.txt"]


@pytest.mark.parametrize("path", ["Pages/note_x/../outside", "Pages/note_x/assets/CON.obj", "Pages/note_other/page.md", "Pages/note_x/assets/foo:bar", "Pages/note_x/page.exe"])
def test_pc_backup_rejects_unsafe_manifest_paths(path):
    assert not backup_module.safe_page_path(path, "note:x")
