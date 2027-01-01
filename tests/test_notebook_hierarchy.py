"""Notebook trees, subpage membership, and page thumbnails survive ordinary edits."""
import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, board
from pinespeak.api import BASE, create_app
from pinespeak.store import Store
from test_service import auth, config  # noqa: F401


def test_existing_database_migrates_without_moving_pages(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        book = archive.save_book(db, name="Existing")
        page = archive.create(db, "<p>Keep these words</p>", book=book["id"])
        db.execute("DROP INDEX prompt_books_parent")
        db.execute("ALTER TABLE prompt_books DROP COLUMN parent")
        db.execute("ALTER TABLE prompts DROP COLUMN thumbnail")
    for _ in range(2):  # migration is idempotent
        store = Store(store.path)
        with store.connection() as db:
            assert archive.books(db)[0]["parent"] is None
            saved = archive.get(db, page["id"])
            assert saved["thumbnail"] is None and saved["notebooks"] == [book["id"]]
            assert saved["text"] == "Keep these words"


def test_notebook_cycles_depth_and_delete_reparenting(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        root = archive.save_book(db, name="Root")["id"]
        child = archive.save_book(db, name="Child", parent=root)["id"]
        leaf = archive.save_book(db, name="Leaf", parent=child)["id"]
        page = archive.create(db, "<p>Retained</p>", book=child)["id"]
        for parent in (root, child, leaf):
            with pytest.raises(ValueError, match="inside itself"):
                archive.save_book(db, root, parent=parent)
        with pytest.raises(KeyError):
            archive.save_book(db, root, parent="f" * 32)
        assert archive.save_book(db, child, name="Renamed")["parent"] == root
        archive.save_book(db, child, removed=True)
        assert next(b for b in archive.books(db) if b["id"] == leaf)["parent"] == root
        assert archive.get(db, page)["text"] == "Retained"
        assert archive.get(db, page)["notebooks"] == []
        with pytest.raises(KeyError):
            archive.save_book(db, name="No removed parent", parent=child)
        archive.save_book(db, root, removed=True)
        assert next(b for b in archive.books(db) if b["id"] == leaf)["parent"] is None
        at = leaf
        for i in range(archive.BOOK_LEVELS - 1):
            at = archive.save_book(db, name=f"Level {i}", parent=at)["id"]
        count = len(archive.books(db))
        with pytest.raises(ValueError, match="16 levels"):
            archive.save_book(db, name="Too deep", parent=at)
        assert len(archive.books(db)) == count
        other = archive.save_book(db, name="Other")["id"]
        with pytest.raises(ValueError, match="16 levels"):
            archive.save_book(db, leaf, parent=other)
        assert next(b for b in archive.books(db) if b["id"] == leaf)["parent"] is None


def test_subpages_inherit_and_move_notebook_memberships(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        a, b = [archive.save_book(db, name=n)["id"] for n in ("A", "B")]
        parent = archive.create(db, "<p>Parent</p>", book=a)["id"]
        archive.save_book(db, b, add=[parent])
        child = archive.create(db, "<p>Child</p>", parent=parent, book=a)
        assert set(child["notebooks"]) == {a, b} and child["parent"] == parent
        grandchild = archive.create(db, "<p>Grandchild</p>", parent=child["id"])
        with pytest.raises(ValueError, match="two levels"):
            archive.create(db, "<p>Too deep</p>", parent=grandchild["id"])
        c = archive.save_book(db, name="C")["id"]
        with pytest.raises(ValueError, match="not in this notebook"):
            archive.create(db, "<p>Wrong notebook</p>", parent=parent, book=c)
        target = archive.create(db, "<p>Target</p>", book=c)["id"]
        archive.arrange(db, [child["id"]], parent=target)
        assert archive.get(db, child["id"])["notebooks"] == [c]
        assert archive.get(db, grandchild["id"])["notebooks"] == [c]
        archive.arrange(db, [child["id"]], book=b)
        assert archive.get(db, child["id"])["parent"] is None
        assert archive.get(db, grandchild["id"])["notebooks"] == [b]
        clones = archive.arrange(db, [child["id"], grandchild["id"]], copy=True)
        assert all(p["notebooks"] == [b] for p in clones)
        assert clones[1]["parent"] == clones[0]["id"]
        clone = archive.arrange(db, [child["id"]], parent=target, copy=True)[0]
        assert clone["notebooks"] == [c] and clone["parent"] == target


def test_book_membership_add_includes_tree_and_drop_includes_subtree(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        root = archive.create(db, "Root")["id"]
        child = archive.create(db, "Child", parent=root)["id"]
        grandchild = archive.create(db, "Grandchild", parent=child)["id"]
        book = archive.save_book(db, name="Tree", add=[child])
        assert book["count"] == 3
        assert archive.save_book(db, book["id"], drop=[child])["count"] == 1
        assert archive.get(db, grandchild)["notebooks"] == []
        assert archive.save_book(db, book["id"], add=[root])["count"] == 3


def test_thumbnail_validation_copy_and_attachment_removal(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        page, other = [archive.create(db, text)["id"] for text in ("Page", "Other")]
        picture = board.add(db, page, "cover.png", "cover.png", 3, "a" * 64)
        other_picture = board.add(db, other, "other.jpg", "other.jpg", 3, "b" * 64)
        document = board.add(db, page, "words.pdf", "words.pdf", 3, "c" * 64)
        for fid in (other_picture, document, "0" * 32):
            with pytest.raises(ValueError, match="image attached"):
                archive.update(db, page, {"thumbnail": fid}, "test")
        assert archive.update(db, page, {"thumbnail": picture}, "test")["thumbnail"] == picture
        assert archive.update(db, page, {"title": "Same cover"}, "test")["thumbnail"] == picture
        listed = next(p for p in archive.listing(db)["items"] if p["id"] == page)
        assert listed["thumbnail"] == picture
        clone = archive.arrange(db, [page], copy=True)[0]
        assert clone["thumbnail"] != picture
        assert board.get(db, clone["thumbnail"])["page"] == clone["id"]
        board.remove(db, [board.get(db, document)])
        assert archive.get(db, page)["thumbnail"] == picture
        board.remove(db, [board.get(db, picture)])
        assert archive.get(db, page)["thumbnail"] is None
        assert archive.get(db, clone["id"])["thumbnail"] == clone["thumbnail"]
        assert archive.update(db, clone["id"], {"thumbnail": None}, "test")["thumbnail"] is None


def test_extracting_thumbnail_image_preserves_notebook_and_clears_source_thumbnail(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        book = archive.save_book(db, name="Models")["id"]
        page = archive.create(db, "<p>Keep the remaining page</p>", book=book)["id"]
        picture = board.add(db, page, "cover.png", "cover.png", 3, "a" * 64)
        image = '<img src="data:image/png;base64,iVBORw0=" data-file="' + picture + '">'
        archive.update(db, page, {"thumbnail": picture, "page": "<p>Cover</p>" + image}, "test")
        extracted = archive.take_out(db, page, image)
        assert extracted["notebooks"] == [book]
        assert board.get(db, picture)["page"] == extracted["id"]
        assert archive.get(db, page)["thumbnail"] is None


def test_hierarchy_and_thumbnail_api_validation_is_atomic(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        url, writer = BASE + "/notebook", auth("write-test-token")
        post = lambda path, data: client.post(url + path, json=data, headers=writer)
        root = post("/books", {"name": "Root"}).json()["id"]
        child = post("/books", {"name": "Child", "parent": root}).json()["id"]
        assert post("/books/" + child, {"name": "Renamed"}).json()["parent"] == root
        assert post("/books/" + root, {"parent": child}).status_code == 422
        assert post("/books/" + child, {"parent": None}).json()["parent"] is None
        assert {b["id"] for b in client.get(url + "/books", headers=auth()).json()["items"]} == {root, child}
        parent = post("/pages", {"page": "<p>Parent</p>", "book": root}).json()["id"]
        sub = post("/pages", {"page": "<p><br></p>", "book": root, "parent": parent}).json()
        assert sub["parent"] == parent and sub["notebooks"] == [root]
        assert post("/pages", {"page": "<p>Wrong</p>", "book": child, "parent": parent}).status_code == 422
        assert post("/pages", {"page": "<p>Missing</p>", "parent": "note:missing"}).status_code == 404
        assert client.get(url + "/pages", headers=auth()).json()["total"] == 2
        assert post("/pages/" + parent, {"thumbnail": "0" * 32, "title": "Must roll back"}).status_code == 400
        assert client.get(url + "/pages/" + parent, headers=auth()).json()["title"] == "Parent"
        assert post("/pages/" + parent, {"thumbnail": None}).json()["thumbnail"] is None
        moved = post("/arrange", {"ids": [parent], "book": child}).json()["items"][0]
        assert moved["notebooks"] == [child]
        assert client.get(url + "/pages/" + sub["id"], headers=auth()).json()["notebooks"] == [child]
        bundle = client.get(url + "/books/" + child + "/bundle", headers=auth())
        assert bundle.status_code == 200 and bundle.content[:2] == b"PK"
        assert client.get(url + "/books/" + "0" * 32 + "/bundle", headers=auth()).status_code == 404


def test_subtree_ids_are_complete_after_200_children_and_report_overflow(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with app.state.store.connection() as db:
        root = archive.create(db, "Root")["id"]
        child = archive.create(db, "Child", parent=root)["id"]
        grandchild = archive.create(db, "Grandchild", parent=child)["id"]
        deleted = archive.create(db, "Deleted", parent=root)["id"]
        archive.update(db, deleted, {"removed": True}, "test")
    url = BASE + "/notebook/pages/" + root + "/below"
    with TestClient(app) as client:
        old = client.get(url, headers=auth()).json()
        assert [p["id"] for p in old["items"]] == [child, grandchild]
        selected = client.get(url + "?ids=true", headers=auth()).json()
        assert selected == {"ids": [root, child, grandchild], "more": False,
                            "depths": {root: 0, child: 1, grandchild: 2}, "max_depth": 2, "levels": 2}
        with app.state.store.connection() as db:
            def add(start, stop):
                db.executemany("INSERT INTO prompts(id,source,original,text,spoken_at,logged_at,updated_at,parent) "
                               "VALUES(?,'note','child','child',1,1,1,?)", [(f"note:many{i}", root) for i in range(start, stop)])
            add(0, 250)
        selected = client.get(url + "?ids=true", headers=auth()).json()
        assert len(selected["ids"]) == 253 and not selected["more"]
        assert {root, child, grandchild} <= set(selected["ids"]) and deleted not in selected["ids"]
        with app.state.store.connection() as db:
            add(250, 1997)
        selected = client.get(url + "?ids=true", headers=auth()).json()
        assert len(selected["ids"]) == 2000 and not selected["more"]
        with app.state.store.connection() as db:
            add(1997, 1998)
        selected = client.get(url + "?ids=true", headers=auth()).json()
        assert len(selected["ids"]) == 2000 and selected["more"]
        for pid in (deleted, "note:missing"):
            assert client.get(BASE + "/notebook/pages/" + pid + "/below?ids=true", headers=auth()).status_code == 404
