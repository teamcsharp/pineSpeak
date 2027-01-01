"""Notebook drag placement changes organization without rewriting captured history."""
import pytest
from fastapi.testclient import TestClient

from pinespeak import archive, board, news
from pinespeak.api import BASE, create_app
from pinespeak.store import Store
from test_service import auth, config  # noqa: F401


def page(db, title, at, book=None, parent=None):
    pid = archive.create(db, "<p>" + title + "</p>", title=title, book=book, parent=parent)["id"]
    db.execute("UPDATE prompts SET spoken_at=?,filed_day=NULL WHERE id=?", (at, pid))
    return pid


def ordered(db, book):
    return [row["id"] for row in archive.listing(db, order="notebook", workspace="notebooks", book=book)["items"]]


def state(db):
    return {table: [tuple(row) for row in db.execute("SELECT * FROM " + table + " ORDER BY rowid")]
            for table in ("prompts", "prompt_book_pages", "prompt_book_order", "prompt_files")}


def test_notebook_order_crosses_dates_survives_restart_and_keeps_recorded_days(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        book = archive.save_book(db, name="Work")["id"]
        a, b, c = [page(db, title, 1700000000 + n * 86400, book) for n, title in enumerate(("A", "B", "C"))]
        dates = {pid: archive.get(db, pid)["day"] for pid in (a, b, c)}
        assert ordered(db, book) == [a, b, c]
        before = news.latest(db)
        moved = archive.arrange(db, [c], book=book, anchor=a, side="earlier")
        assert moved[0]["id"] == c and moved[0]["place"] < archive.get(db, a, book=book)["place"]
        assert ordered(db, book) == [c, a, b] == archive.notebook_order(db, book)
        assert news.latest(db) > before
        assert {pid: archive.get(db, pid)["day"] for pid in dates} == dates
        assert [i["id"] for i in archive.listing(db, order="oldest")["items"]] == [a, b, c]
        # Repeated narrow-gap insertions eventually renumber this notebook's siblings.
        for _ in range(45):
            archive.arrange(db, [a], book=book, anchor=c, side="later")
            archive.arrange(db, [b], book=book, anchor=c, side="later")
        assert ordered(db, book) == [c, b, a]
    with Store(store.path).connection() as db:
        assert ordered(db, book) == [c, b, a]
        assert {pid: archive.get(db, pid)["day"] for pid in dates} == dates


def test_move_subtree_replaces_membership_retains_assets_and_source_metadata(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        old, extra, dest = [archive.save_book(db, name=name)["id"] for name in ("Old", "Shared", "Destination")]
        root = page(db, "Parent", 1700000000, old)
        child = page(db, "Child", 1700086400, old, root)
        leaf = page(db, "Leaf", 1700172800, old, child)
        archive.save_book(db, extra, add=[root])
        anchor = page(db, "Destination page", 1700259200, dest)
        # Blob identities and metadata must not change when organizational folders move.
        fid = board.add(db, child, "mesh.obj", "existing-blob", 12, "a" * 64, "model")
        original = {pid: tuple(db.execute("SELECT source,original,spoken_at,filed_day,page FROM prompts WHERE id=?", (pid,)).fetchone())
                    for pid in (root, child, leaf)}
        file_before = dict(board.get(db, fid))
        archive.arrange(db, [root], book=dest, anchor=anchor, side="earlier")
        assert ordered(db, dest).index(root) < ordered(db, dest).index(anchor)
        assert archive.get(db, child)["parent"] == root and archive.get(db, leaf)["parent"] == child
        assert all(archive.get(db, pid)["notebooks"] == [dest] for pid in (root, child, leaf))
        assert not archive.notebook_order(db, old) and not archive.notebook_order(db, extra)
        assert dict(board.get(db, fid)) == file_before
        assert {pid: tuple(db.execute("SELECT source,original,spoken_at,filed_day,page FROM prompts WHERE id=?", (pid,)).fetchone())
                for pid in original} == original


def test_notebook_sibling_positions_are_independent_of_other_notebooks(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        a, b = [archive.save_book(db, name=name)["id"] for name in ("A", "B")]
        first, second, incoming = [page(db, name, 1700000000 + n, a) for n, name in enumerate(("First", "Second", "Incoming"))]
        archive.save_book(db, b, add=[first, second])
        archive.arrange(db, [incoming], book=a, anchor=first, side="earlier")
        assert ordered(db, a) == [incoming, first, second]
        assert ordered(db, b) == [first, second]
        assert set(archive.get(db, first)["notebooks"]) == {a, b}
        assert not db.execute("SELECT 1 FROM prompt_book_order WHERE book_id=?", (b,)).fetchone()


def test_subpage_placement_has_independent_order_and_preserves_days(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        book = archive.save_book(db, name="Notes")["id"]
        root = page(db, "Parent", 1700000000, book)
        a = page(db, "A", 1700086400, book, root)
        b = page(db, "B", 1700172800, book, root)
        incoming = page(db, "Incoming request", 1600000000)
        old_day = archive.get(db, incoming)["day"]
        archive.arrange(db, [incoming], book=book, parent=root, anchor=b, side="earlier")
        assert [pid for pid in ordered(db, book) if archive.get(db, pid)["parent"] == root] == [a, incoming, b]
        assert archive.get(db, incoming)["day"] == old_day
        assert archive.get(db, incoming)["notebooks"] == [book]
        archive.arrange(db, [incoming], book=book, anchor=root, side="earlier")
        assert archive.get(db, incoming)["parent"] is None and ordered(db, book)[0] == incoming


@pytest.mark.parametrize("bad", ["self", "descendant", "self-anchor", "descendant-anchor", "wrong-book", "wrong-parent",
                                 "missing-anchor", "removed-anchor", "removed-source", "removed-parent", "too-deep", "cycle"])
def test_invalid_notebook_drop_changes_nothing_even_when_caller_catches_error(tmp_path, bad):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        source, dest = [archive.save_book(db, name=name)["id"] for name in ("Source", "Destination")]
        root = page(db, "Root", 1700000000, source)
        child = page(db, "Child", 1700000001, source, root)
        target = page(db, "Target", 1700000002, dest)
        nested = page(db, "Nested target", 1700000003, dest, target)
        options = {"book": dest}
        if bad == "self":
            options = {"book": source, "parent": root}
        elif bad == "descendant":
            options = {"book": source, "parent": child}
        elif bad == "self-anchor":
            options = {"book": source, "anchor": root}
        elif bad == "descendant-anchor":
            options = {"book": source, "anchor": child, "parent": root}
        elif bad == "wrong-book":
            options["anchor"] = child
        elif bad == "wrong-parent":
            options["anchor"] = nested
        elif bad == "missing-anchor":
            options["anchor"] = "note:missing"
        elif bad == "removed-anchor":
            archive.update(db, target, {"removed": True}, "test")
            options["anchor"] = target
        elif bad == "removed-source":
            archive.update(db, root, {"removed": True}, "test")
        elif bad == "removed-parent":
            archive.update(db, target, {"removed": True}, "test")
            options["parent"] = target
        elif bad == "too-deep":
            options["parent"] = nested
        elif bad == "cycle":
            db.execute("UPDATE prompts SET parent=? WHERE id=?", (child, root))
        before = state(db)
        with pytest.raises((ValueError, KeyError)):
            archive.arrange(db, [root], **options)
        assert state(db) == before


def test_notebook_order_table_migration_and_cleanup_are_idempotent(tmp_path):
    store = Store(tmp_path / "book.db")
    with store.connection() as db:
        book = archive.save_book(db, name="Existing")["id"]
        first, second = [page(db, title, 1700000000 + n, book) for n, title in enumerate(("A", "B"))]
        db.execute("DROP TABLE prompt_book_order")
    for _ in range(2):
        store = Store(store.path)
        with store.connection() as db:
            assert ordered(db, book) == [first, second]
    with store.connection() as db:
        archive.arrange(db, [second], book=book, anchor=first, side="earlier")
        archive.save_book(db, book, drop=[second])
        assert not db.execute("SELECT 1 FROM prompt_book_order WHERE prompt_id=?", (second,)).fetchone()
        archive.arrange(db, [second], book=book)
        archive.delete(db, second)
        assert not db.execute("SELECT 1 FROM prompt_book_order WHERE prompt_id=?", (second,)).fetchone()


def test_notebook_drag_api_order_depth_and_atomic_rejection(config):
    app = create_app(config, start_worker=False, mount_mcp=False)
    with TestClient(app) as client:
        url, writer = BASE + "/notebook", auth("write-test-token")
        post = lambda path, body: client.post(url + path, json=body, headers=writer)
        book = post("/books", {"name": "Notebook"}).json()["id"]
        a, b, incoming = [post("/pages", {"page": "<p>" + name + "</p>", **({"book": book} if name != "Request" else {})}).json()["id"]
                          for name in ("A", "B", "Request")]
        result = post("/arrange", {"ids": [incoming], "book": book, "anchor": b, "side": "earlier"})
        assert result.status_code == 200 and result.json()["items"][0]["notebooks"] == [book]
        response = client.get(url + "/pages", params={"workspace": "notebooks", "book": book, "order": "notebook"}, headers=auth())
        assert response.status_code == 200
        assert [p["id"] for p in response.json()["items"]] == [a, incoming, b]
        with app.state.store.connection() as db:
            before = state(db)
        assert post("/arrange", {"ids": [incoming], "book": book, "anchor": incoming}).status_code == 422
        assert post("/arrange", {"ids": [incoming], "book": book, "anchor": "note:missing"}).status_code == 404
        with app.state.store.connection() as db:
            assert state(db) == before
        assert post("/arrange", {"ids": [incoming], "book": book, "parent": a}).status_code == 200
        tree = client.get(url + "/pages/" + a + "/below?ids=true", headers=auth()).json()
        assert tree["depths"] == {a: 0, incoming: 1} and tree["max_depth"] == 1 and tree["levels"] == 2
