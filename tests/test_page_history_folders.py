"""Portable edit history survives moves, exports, imports and removed media."""
import base64
import json
import zipfile

import pytest

from pinespeak import archive, board, versions
from pinespeak.page_folders import folder_name
from test_page_folders import attach, notebook, rewrite_bundle


def history(folders, page):
    return json.loads(folders.file(page, "history.json").read_text(encoding="utf-8"))


def test_history_keeps_original_edits_and_noop_without_rewriting_media(notebook):
    store, data, page, folders = notebook
    raw = b"past-pasted-picture" * 80
    image = "data:image/png;base64," + base64.b64encode(raw).decode()
    with store.connection() as db:
        archive.update(db, page, {"page": '<p>First</p><img src="' + image + '">'}, "Author")
    before = history(folders, page)
    image_path = next((data / "pages" / folder_name(page) / "media").glob("inline-*.png"))
    modified = image_path.stat().st_mtime_ns
    with store.connection() as db:
        archive.update(db, page, {"page": "<p>Second</p>"}, "Editor")
    after = history(folders, page)
    assert len(after["versions"]) == len(before["versions"]) + 1
    assert all(r in after["versions"] for r in before["versions"])
    assert set(before["blocks"]) <= set(after["blocks"])
    assert "data:image" not in json.dumps(after)
    assert any(raw.startswith("media/inline-") for raw in after["blocks"].values())
    assert image_path.read_bytes() == raw and image_path.stat().st_mtime_ns == modified
    path = folders.file(page, "history.json")
    written = path.stat().st_mtime_ns
    assert history(folders, page) == after and path.stat().st_mtime_ns == written
    assert after["sections"][0]["last_edited_at"] == after["last_edited_at"]


def test_history_has_no_revision_limit_and_activity_does_not_change_edits(notebook):
    store, data, page, folders = notebook
    with store.connection() as db:
        versions.ensure(db, page)
        for number in range(1005):
            archive.update(db, page, {"page": f"<p>Revision {number}</p>"}, "Author")
    before = history(folders, page)
    assert len(before["versions"]) >= 1006
    with store.connection() as db:
        db.execute("UPDATE prompts SET last_active_at=12345 WHERE id=?", (page,))
    assert folders.sync_changed() == [page]
    after = history(folders, page)
    assert after["last_active_at"] == 12345
    assert after["last_edited_at"] == before["last_edited_at"]
    assert after["versions"] == before["versions"]


def test_history_roundtrip_keeps_deduplicated_picture_and_side_version_graph(notebook, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    image = "data:image/png;base64," + base64.b64encode(b"unchanged-picture" * 90).decode()
    with store.connection() as db:
        archive.update(db, page, {"page": '<p>One</p><img src="' + image + '">'}, "Author")
        base = versions.ensure(db, page)
        side = versions._insert(db, page, False, base["id"], None, "Prototype", "<p>A proposal</p>", "Reviewer", "proposal", "Review me", base["at"] + .01)
        archive.update(db, page, {"page": '<p>Two</p><img src="' + image + '">'}, "Editor", other=side)
        expected = [versions.page_of(db, r) for r in db.execute("SELECT * FROM page_versions WHERE prompt_id=? ORDER BY id", (page,))]
    before = history(folders, page)
    assert len([raw for raw in before["blocks"].values() if raw.startswith("media/inline-")]) == 1
    with folders.bundle(page) as stream:
        made = folders.import_bundle(stream)
    with store.connection() as db:
        records = list(db.execute("SELECT * FROM page_versions WHERE prompt_id=? ORDER BY id", (made["id"],)))
        assert [versions.page_of(db, record) for record in records] == expected
        assert records[-1]["other"] == records[-2]["id"]
        assert not records[-2]["main"] and records[-2]["note"] == "Review me"


def test_history_moves_with_notebook_and_roundtrips_all_revisions(notebook, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    with store.connection() as db:
        first = archive.save_book(db, name="First", add=[page])["id"]
        second = archive.save_book(db, name="Second")["id"]
        archive.update(db, page, {"page": "<p>Changed paragraph</p>"}, "Editor")
        expected = [versions.page_of(db, r) for r in db.execute("SELECT * FROM page_versions WHERE prompt_id=? ORDER BY id", (page,))]
    before = history(folders, page)
    folders.sync_notebooks()
    with store.connection() as db:
        archive.save_book(db, first, drop=[page])
        archive.save_book(db, second, add=[page])
    folders.sync_notebooks()
    locations = list((data / "notebooks").rglob("history.json"))
    assert len(locations) == 1 and locations[0].read_bytes() == folders.file(page, "history.json").read_bytes()
    with folders.notebook_bundle(second) as stream, zipfile.ZipFile(stream) as packed:
        assert len([name for name in packed.namelist() if name.endswith("/history.json")]) == 1
    with folders.bundle(page) as stream:
        made = folders.import_bundle(stream)
    with store.connection() as db:
        restored = [versions.page_of(db, r) for r in db.execute("SELECT * FROM page_versions WHERE prompt_id=? ORDER BY id", (made["id"],))]
    assert restored == expected
    after = history(folders, made["id"])
    assert [v["at"] for v in after["versions"]] == [v["at"] for v in before["versions"]]
    assert [v["by"] for v in after["versions"]] == [v["by"] for v in before["versions"]]


def test_deleted_attachment_is_retained_for_history_and_same_name_cannot_replace_it(notebook, monkeypatch):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    fid = attach(store, data, page, "diagram.png", b"original-diagram")
    with store.connection() as db:
        archive.update(db, page, {"page": f'<p>Before</p><img src="data:image/png;base64,cHJldmlldw==" data-file="{fid}">'}, "Author")
    before = history(folders, page)
    assert before["files"][0]["path"] == "media/diagram.png"
    with store.connection() as db:
        old_blobs = board.remove(db, [board.get(db, fid)])
        archive.update(db, page, {"page": "<p>After</p>"}, "Editor")
    board.discard(data / "board", old_blobs)
    replacement = attach(store, data, page, "diagram.png", b"replacement-diagram")
    after = history(folders, page)
    assert folders.file(page, "media/diagram.png").read_bytes() == b"original-diagram"
    metadata = json.loads(folders.file(page, "page.json").read_text(encoding="utf-8"))
    new_path = next(f["path"] for f in metadata["files"] if f["id"] == replacement)
    assert new_path != "media/diagram.png"
    assert folders.file(page, new_path).read_bytes() == b"replacement-diagram"
    assert "/notebook/files/" not in json.dumps(after["blocks"])
    with folders.bundle(page) as stream:
        made = folders.import_bundle(stream)
    restored = history(folders, made["id"])
    assert len(restored["versions"]) == len(after["versions"])
    with store.connection() as db:
        recovered = [r for r in board.of_page(db, made["id"]) if r["sha256"] == after["files"][0]["sha256"]]
        assert len(recovered) == 1
        assert (data / "board" / recovered[0]["blob"]).read_bytes() == b"original-diagram"


@pytest.mark.parametrize("damage", ["missing_block", "cycle", "invalid_time", "bad_file", "bad_parent"])
def test_invalid_import_history_never_creates_a_page(notebook, monkeypatch, damage):
    store, data, page, folders = notebook
    monkeypatch.setattr(board, "KEEP_FREE", 0)
    def corrupt(entries):
        path = folder_name(page) + "/history.json"
        value = json.loads(entries[path])
        if damage == "missing_block":
            value["blocks"] = {}
        elif damage == "cycle":
            value["versions"][0]["parent"] = value["versions"][0]["id"]
        elif damage == "invalid_time":
            value["versions"][0]["at"] = float("nan")
        elif damage == "bad_parent":
            value["versions"][0]["parent"] = []
        else:
            value["files"] = [False]
        entries[path] = json.dumps(value).encode()
    with folders.bundle(page) as stream, rewrite_bundle(stream, corrupt) as changed:
        with pytest.raises(ValueError):
            folders.import_bundle(changed)
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM prompts").fetchone()[0] == 1
