"""Notebook folders can be carried to another machine as a whole project."""
import json
import hashlib
import os
import re
import zipfile
from pathlib import Path
from urllib.parse import unquote

import pytest

from pinespeak import archive, board
from pinespeak.page_folders import PageFolders, _named_folder, folder_name, safe_relative
from test_page_folders import notebook, attach, register, rewrite_bundle  # noqa: F401


def book(store, name, pages=(), parent=None):
    with store.connection() as db:
        return archive.save_book(db, name=name, add=pages, parent=parent)["id"]


def page(store, title, parent=None):
    with store.connection() as db:
        pid = archive.create(db, "<p>Project notes.</p>", title=title)["id"]
        if parent:
            db.execute("UPDATE prompts SET parent=? WHERE id=?", (parent, pid))
        return pid


def test_notebooks_pages_and_subpages_are_real_self_contained_folders(notebook):
    store, data, first, folders = notebook
    detail = page(store, "Details", first)
    separate = page(store, "Next design")
    unfiled = page(store, "An unrelated request")
    top = book(store, "Product notes", [first, detail])
    child = book(store, "Experiments", [separate], parent=top)
    attach(store, data, first, "robot.obj", b"mtllib materials/robot.mtl\nv 0 0 0\n", "robot")
    attach(store, data, first, "robot.mtl", b"newmtl coat\n", "robot/materials")
    manifests = folders.sync_notebooks()
    home = data / "notebooks" / manifests[top]["path"]
    child_home = data / "notebooks" / manifests[child]["path"]
    index = json.loads((home / "notebook.json").read_text(encoding="utf-8"))
    entries = {entry["id"]: entry for entry in index["pages"]}
    first_file = home / entries[first]["path"]
    detail_file = home / entries[detail]["path"]
    assert detail_file.is_relative_to(first_file.parent / "subpages") and detail_file.is_file()
    assert "## Subpages" in first_file.read_text(encoding="utf-8")
    assert (first_file.parent / "assets/robot/robot.obj").read_bytes().startswith(b"mtllib")
    assert (first_file.parent / "assets/robot/materials/robot.mtl").is_file()
    assert child_home.is_relative_to(home / "notebooks") and (child_home / "index.md").is_file()
    assert unfiled not in json.dumps(index) and not list((data / "notebooks").rglob("*" + unfiled.replace(":", "_")))
    assert not any(path.is_symlink() for path in (data / "notebooks").rglob("*"))
    # Existing page addresses and PC backup paths keep working.
    assert folders.file(first, "page.md").is_file()
    assert any(item["id"] == first and item["path"].startswith("Pages/") for item in folders.shared()["items"])


def test_notebook_zip_links_work_after_moving_the_whole_project_away(notebook, tmp_path):
    store, data, first, folders = notebook
    top = book(store, "Parent notebook")
    child = book(store, "Export this notebook", [first], parent=top)
    detail = page(store, "Child page", first)
    with store.connection() as db:
        archive.save_book(db, child, add=[detail])
    last = page(store, "Nested notebook page")
    grandchild = book(store, "More", [last], parent=child)
    mesh = attach(store, data, first, "robot.obj", b"mtllib materials/robot.mtl\nv 0 0 0\n", "robot")
    material = attach(store, data, first, "robot.mtl", b"map_Kd ../textures/coat.png\n", "robot/materials")
    texture = attach(store, data, first, "coat.png", b"pixels", "robot/textures")
    register(store, mesh, None, [mesh, material, texture], {"position": [1, 2, 3], "target": [0, 0, 0]})
    portable = tmp_path / "another-computer"
    with folders.notebook_bundle(child) as stream, zipfile.ZipFile(stream) as packed:
        assert all(safe_relative(name) for name in packed.namelist())
        assert len({name.split("/")[0] for name in packed.namelist()}) == 1
        assert all(top not in name for name in packed.namelist())
        packed.extractall(portable)
    data.rename(tmp_path / "offline-original")
    for markdown in portable.rglob("*.md"):
        for href in re.findall(r"\]\(<([^>]+)>\)", markdown.read_text(encoding="utf-8")):
            target = (markdown.parent / unquote(href)).resolve()
            assert target.is_relative_to(portable.resolve()) and target.is_file(), (markdown, href)
    model = next(portable.rglob("robot.obj"))
    assert (model.parent / "materials/robot.mtl").read_bytes().startswith(b"map_Kd")
    assert (model.parent / "textures/coat.png").read_bytes() == b"pixels"
    metadata = json.loads((model.parents[2] / "page.json").read_text(encoding="utf-8"))
    assert metadata["models"][0]["view"]["position"] == [1, 2, 3]
    assert grandchild in " ".join(str(path) for path in portable.rglob("notebook.json"))


def test_rename_move_remove_and_case_changes_preserve_unmanaged_files(notebook):
    store, data, first, folders = notebook
    top, other = book(store, "First"), book(store, "Other")
    child = book(store, "Topic", [first], parent=top)
    before = folders.sync_notebooks()
    old_path = data / "notebooks" / before[child]["path"]
    (old_path / "my-extra.txt").write_text("keep this", encoding="utf-8")
    with store.connection() as db:
        archive.save_book(db, child, name="TOPIC")
    assert folders.sync_notebooks()[child]["path"] == before[child]["path"]
    with store.connection() as db:
        archive.save_book(db, child, name="New topic", parent=other)
    after = folders.sync_notebooks()
    new_path = data / "notebooks" / after[child]["path"]
    assert new_path != old_path and (new_path / "index.md").is_file()
    assert [path.name for path in old_path.iterdir()] == ["my-extra.txt"]
    with store.connection() as db:
        archive.save_book(db, child, removed=True)
    assert child not in PageFolders(store, data).sync_notebooks()
    assert not new_path.exists() and (old_path / "my-extra.txt").read_text() == "keep this"
    assert folders.file(first, "page.md").is_file()


def test_unsafe_duplicate_names_have_distinct_bounded_paths(notebook):
    store, data, first, folders = notebook
    second = page(store, "CON/../unsafe:*?")
    with store.connection() as db:
        archive.update(db, first, {"title": "CON/../unsafe:*?"}, "test")
    ids = [book(store, "CON", [first, second]), book(store, "con", [first])]
    manifests = folders.sync_notebooks()
    assert manifests[ids[0]]["path"].casefold() != manifests[ids[1]]["path"].casefold()
    paths = [str(path.relative_to(data / "notebooks")).replace("\\", "/") for path in (data / "notebooks").rglob("*")]
    assert all((path == ".pinenote-notebooks.json" or safe_relative(path)) and len(path) <= 1800 for path in paths)
    assert len(paths) == len({path.casefold() for path in paths})


def test_notebook_mirror_does_not_overwrite_an_unmanaged_name(notebook):
    store, data, first, folders = notebook
    bid = book(store, "Manual folder", [first])
    target = data / "notebooks" / _named_folder("Manual folder", bid) / "index.md"
    target.parent.mkdir(parents=True)
    target.write_text("My own index", encoding="utf-8")
    with pytest.raises(OSError, match="unmanaged"):
        folders.sync_notebooks()
    assert target.read_text() == "My own index"
    # Export reads the editor and can still produce an independent portable copy.
    with folders.notebook_bundle(bid) as stream, zipfile.ZipFile(stream) as packed:
        assert b"Manual folder" in packed.read(_named_folder("Manual folder", bid) + "/index.md")


def test_notebook_retry_after_partial_copy_keeps_ownership_and_user_files(notebook, monkeypatch):
    store, data, first, folders = notebook
    bid = book(store, "Retry", [first])
    attach(store, data, first, "model.glb", b"original-model")
    actual = folders._write
    failed = False
    def write(path, *args, **kwargs):
        nonlocal failed
        if path.name == "notebook.json" and not failed:
            failed = True
            raise OSError("temporary write failure")
        return actual(path, *args, **kwargs)
    monkeypatch.setattr(folders, "_write", write)
    with pytest.raises(OSError, match="temporary write failure"):
        folders.sync_notebooks()
    extra = data / "notebooks" / "user-notes.txt"
    extra.write_text("untouched", encoding="utf-8")
    # A new process discovers the partial attempt's ownership from the manifest.
    after = PageFolders(store, data).sync_notebooks()
    assert (data / "notebooks" / after[bid]["path"] / "notebook.json").is_file()
    assert extra.read_text() == "untouched"


def test_modified_owned_files_are_not_overwritten_or_deleted(notebook):
    store, data, first, folders = notebook
    bid = book(store, "A notebook", [first])
    home = data / "notebooks" / folders.sync_notebooks()[bid]["path"]
    note = next(home.rglob("page.md"))
    note.write_text("Locally edited copy", encoding="utf-8")
    with store.connection() as db:
        archive.update(db, first, {"page": "<p>Editor changed too</p>"}, "test")
    with pytest.raises(OSError, match="changed outside PineNote"):
        folders.sync_notebooks()
    assert note.read_text() == "Locally edited copy"
    with store.connection() as db:
        archive.save_book(db, bid, removed=True)
    folders.sync_notebooks()
    assert note.read_text() == "Locally edited copy"


def test_page_thumbnail_roundtrip_uses_new_attachment_id_and_portable_relative_path(notebook, monkeypatch):
    store, data, first, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    image = attach(store, data, first, "cover.png", b"cover-image")
    with store.connection() as db:
        archive.update(db, first, {"thumbnail": image}, "test")
    bid = book(store, "Thumbnails", [first])
    home = data / "notebooks" / folders.sync_notebooks()[bid]["path"]
    metadata = json.loads(next(home.rglob("page.json")).read_text(encoding="utf-8"))
    assert metadata["thumbnail"] == {"id": image, "path": "media/cover.png"}
    with folders.bundle(first) as stream:
        restored = folders.import_bundle(stream)
    assert restored["thumbnail"] and restored["thumbnail"] != image
    with store.connection() as db:
        file = board.get(db, restored["thumbnail"])
        assert file["page"] == restored["id"] and (data / "board" / file["blob"]).read_bytes() == b"cover-image"


def test_invalid_thumbnail_metadata_cannot_reference_another_file(notebook, monkeypatch):
    store, data, first, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    image = attach(store, data, first, "cover.png", b"cover-image")
    def change(entries):
        name = next(name for name in entries if name.endswith("/page.json"))
        metadata = json.loads(entries[name])
        metadata["thumbnail"] = {"id": image, "path": "media/not-that-file.png"}
        entries[name] = json.dumps(metadata).encode()
    with folders.bundle(first) as stream, rewrite_bundle(stream, change) as changed:
        with pytest.raises(ValueError, match="invalid thumbnail"):
            folders.import_bundle(changed)


def test_notebook_root_cannot_be_a_link_to_another_directory(notebook, tmp_path):
    store, data, first, folders = notebook
    book(store, "Linked directory", [first])
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (data / "notebooks").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This Windows account cannot create symbolic links")
    with pytest.raises(ValueError, match="symbolic link"):
        folders.sync_notebooks()
    assert list(outside.iterdir()) == []


def test_notebook_export_checks_parent_markdown_before_adding_subpage_links(notebook):
    store, data, first, folders = notebook
    child = page(store, "Subpage", first)
    bid = book(store, "Checksums", [first, child])
    path = folders.file(first, "page.md")
    before = path.stat()
    original = path.read_bytes()
    path.write_bytes(original.replace(b"Prototype", b"Counterft"))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    with pytest.raises(ValueError, match="checksum no longer matches"):
        folders.notebook_bundle(bid)


def test_invalid_cyclic_notebook_metadata_cannot_make_an_unbounded_path(notebook):
    store, data, first, folders = notebook
    top = book(store, "Top", [first])
    child = book(store, "Child", parent=top)
    with store.connection() as db:
        db.execute("UPDATE prompt_books SET parent=? WHERE id=?", (child, top))
    with pytest.raises(ValueError, match="cyclic or too deep"):
        folders.notebook_bundle(top)
    assert not (data / "notebooks").exists()


def test_request_subtree_transfer_keeps_originals_history_and_portable_assets(notebook, tmp_path):
    store, data, child, folders = notebook
    voice = tmp_path / "original-recording.ogg"
    voice.write_bytes(b"the-original-recording")
    store.index({"id": "design", "device_id": "Clip", "session_id": "design", "path": str(voice),
                 "digest": hashlib.sha256(voice.read_bytes()).hexdigest(), "size": voice.stat().st_size,
                 "duration": 1, "metadata": {}}, {"text": "A dictated prototype"})
    root = "recording:design"
    with store.connection() as db:
        archive.update(db, root, {"title": "Recorded design", "page": "<p>Edited design notes.</p>"}, "test")
        archive.arrange(db, [child], parent=root)
        history = archive.revisions(db, root)
        source = archive.get(db, root)["source"]
    grandchild = page(store, "Measurements", child)
    picture = attach(store, data, root, "reference.png", b"reference-picture")
    mesh = attach(store, data, root, "robot.obj", b"mtllib materials/robot.mtl\nv 0 0 0\n", "robot")
    material = attach(store, data, root, "robot.mtl", b"map_Kd ../textures/coat.png\n", "robot/materials")
    texture = attach(store, data, root, "coat.png", b"texture-image", "robot/textures")
    original = attach(store, data, root, "copybuffer.blend", b"BLENDER-original", "robot")
    register(store, original, mesh, [mesh, material, texture], {"position": [1, 2, 3], "target": [0, 0, 0]})
    attach(store, data, child, "child.glb", b"child-model")
    attach(store, data, grandchild, "dimensions.txt", b"12 by 18")
    with store.connection() as db:
        archive.update(db, root, {"thumbnail": picture}, "test")
        originals = {row["id"]: row["blob"] for row in db.execute("SELECT id,blob FROM prompt_files")}
        assert archive.get(db, root)["notebooks"] == []
    first, second = book(store, "First destination"), book(store, "Final destination")
    with store.connection() as db:
        archive.arrange(db, [root], book=first)
    folders.sync_changed()
    before = folders.sync_notebooks()
    first_home = data / "notebooks" / before[first]["path"]
    old_info = json.loads((first_home / "notebook.json").read_text(encoding="utf-8"))
    old_root = first_home / next(item["path"] for item in old_info["pages"] if item["id"] == root)
    assert old_root.is_file()
    with store.connection() as db:
        archive.arrange(db, [root], book=second)
    folders.sync_changed()
    after = folders.sync_notebooks()
    final_home = data / "notebooks" / after[second]["path"]
    info = json.loads((final_home / "notebook.json").read_text(encoding="utf-8"))
    entries = {item["id"]: final_home / item["path"] for item in info["pages"]}
    assert set(entries) == {root, child, grandchild}
    assert entries[child].is_relative_to(entries[root].parent / "subpages")
    assert entries[grandchild].is_relative_to(entries[child].parent / "subpages")
    assert not old_root.parent.exists()
    assert json.loads((first_home / "notebook.json").read_text(encoding="utf-8"))["pages"] == []
    home = entries[root].parent
    assert (home / "assets/robot/copybuffer.blend").read_bytes() == b"BLENDER-original"
    assert (home / "assets/robot/materials/robot.mtl").read_bytes() == b"map_Kd ../textures/coat.png\n"
    assert (home / "assets/robot/textures/coat.png").read_bytes() == b"texture-image"
    assert (home / "media/reference.png").read_bytes() == b"reference-picture"
    assert (home / "media/recordings/design.ogg").read_bytes() == voice.read_bytes()
    metadata = json.loads((home / "page.json").read_text(encoding="utf-8"))
    assert metadata["models"][0]["view"]["position"] == [1, 2, 3]
    assert metadata["thumbnail"] == {"id": picture, "path": "media/reference.png"}
    with store.connection() as db:
        assert archive.revisions(db, root) == history
        assert archive.get(db, root)["source"] == source
        assert all(archive.get(db, pid)["notebooks"] == [second] for pid in entries)
        assert {row["id"]: row["blob"] for row in db.execute("SELECT id,blob FROM prompt_files")} == originals
    assert all((data / "board" / blob).is_file() for blob in originals.values())
    assert all((data / "pages" / folder_name(pid) / "page.md").is_file() for pid in entries)
    portable = tmp_path / "portable"
    with folders.notebook_bundle(second) as stream, zipfile.ZipFile(stream) as packed:
        packed.extractall(portable)
    for markdown in portable.rglob("*.md"):
        for link in re.findall(r"\]\(<([^>]+)>\)", markdown.read_text(encoding="utf-8")):
            target = (markdown.parent / unquote(link)).resolve()
            assert target.is_relative_to(portable.resolve()) and target.is_file()


def test_page_move_cleanup_retries_after_a_locked_stale_asset(notebook, monkeypatch):
    store, data, first, folders = notebook
    attach(store, data, first, "model.glb", b"original-model")
    old_book, new_book = book(store, "Old", [first]), book(store, "New")
    before = folders.sync_notebooks()
    old_home = data / "notebooks" / before[old_book]["path"]
    old_model = next(old_home.rglob("model.glb"))
    with store.connection() as db:
        archive.arrange(db, [first], book=new_book)
    unlink = Path.unlink
    def locked(path, *args, **kwargs):
        if path == old_model:
            raise PermissionError("file temporarily locked")
        return unlink(path, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", locked)
        with pytest.raises(PermissionError, match="temporarily locked"):
            folders.sync_notebooks()
    pending = json.loads((data / "notebooks/.pinenote-notebooks.json").read_text(encoding="utf-8"))
    relative = old_model.relative_to(data / "notebooks").as_posix()
    assert relative in {item["path"] for item in pending["files"]}
    new_home = data / "notebooks" / pending["books"][new_book]["path"]
    assert next(new_home.rglob("model.glb")).read_bytes() == b"original-model"
    PageFolders(store, data).sync_notebooks()
    assert not old_model.exists()
    finished = json.loads((data / "notebooks/.pinenote-notebooks.json").read_text(encoding="utf-8"))
    assert relative not in {item["path"] for item in finished["files"]}


def test_page_move_keeps_user_files_and_edited_old_copies(notebook):
    store, data, first, folders = notebook
    attach(store, data, first, "model.glb", b"original-model")
    old_book, new_book = book(store, "Old", [first]), book(store, "New")
    before = folders.sync_notebooks()
    old_model = next((data / "notebooks" / before[old_book]["path"]).rglob("model.glb"))
    extra = old_model.parent / "personal.txt"
    extra.write_text("keep this external note", encoding="utf-8")
    old_model.write_bytes(b"edited outside PineNote")
    with store.connection() as db:
        archive.arrange(db, [first], book=new_book)
    after = folders.sync_notebooks()
    new_model = next((data / "notebooks" / after[new_book]["path"]).rglob("model.glb"))
    assert new_model.read_bytes() == b"original-model"
    assert old_model.read_bytes() == b"edited outside PineNote"
    assert extra.read_text(encoding="utf-8") == "keep this external note"
    assert not (old_model.parents[1] / "page.md").exists()


def test_notebook_export_follows_visual_page_and_subpage_order(notebook):
    store, data, first, folders = notebook
    with store.connection() as db:
        archive.update(db, first, {"title": "Zulu root"}, "test")
    other = page(store, "Alpha root")
    child_z = page(store, "Zulu child", first)
    child_a = page(store, "Alpha child", first)
    bid = book(store, "Ordered", [first, other, child_z, child_a])
    with store.connection() as db:
        db.executemany("INSERT INTO prompt_book_order(book_id,prompt_id,place) VALUES(?,?,?)",
                       [(bid, pid, n) for n, pid in enumerate([first, child_z, child_a, other])])
    home = data / "notebooks" / folders.sync_notebooks()[bid]["path"]
    info = json.loads((home / "notebook.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in info["pages"]] == [first, child_z, child_a, other]
    index = (home / "index.md").read_text(encoding="utf-8")
    assert index.index("Zulu root") < index.index("Alpha root")
    root = home / next(entry["path"] for entry in info["pages"] if entry["id"] == first)
    words = root.read_text(encoding="utf-8")
    assert words.index("Zulu child") < words.index("Alpha child")
    with store.connection() as db:
        db.execute("UPDATE prompt_book_order SET place=-1 WHERE book_id=? AND prompt_id=?", (bid, other))
        db.execute("UPDATE prompt_book_order SET place=0.5 WHERE book_id=? AND prompt_id=?", (bid, child_a))
    folders.sync_notebooks()
    index = (home / "index.md").read_text(encoding="utf-8")
    words = root.read_text(encoding="utf-8")
    assert index.index("Alpha root") < index.index("Zulu root")
    assert words.index("Alpha child") < words.index("Zulu child")
    with folders.notebook_bundle(bid) as stream, zipfile.ZipFile(stream) as packed:
        words = packed.read(root.relative_to(data / "notebooks").as_posix()).decode()
        assert words.index("Alpha child") < words.index("Zulu child")
