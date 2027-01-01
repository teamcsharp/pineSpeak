"""Real mouse drags into notebook folders, ordered pages and nested subpages."""
import base64
import hashlib
import io
import json
import re
import socket
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import urlparse

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pinespeak import archive, board
from pinespeak.api import create_app
from pinespeak.config import Config


def main():
    report = {"checks": [], "errors": [], "moves": []}
    output = ROOT / "runtime"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("data", "audio", "legacy"):
            (root / name).mkdir()
        token = "notebook-drag-isolated-token"
        clients = root / "clients.json"
        clients.write_text(json.dumps({"test": {"token": token, "scopes": ["read", "write", "device"]}}))
        app = create_app(Config(root / "data", root / "audio", root / "legacy", clients,
                               scheduler=False, font_dirs=(), title_model="", words_model="", plan_model=""),
                         start_worker=False, mount_mcp=False)
        store = app.state.store
        store.save_capture("drag-request", "nabu", [("s", "A model idea spoken away from the notebook")], complete=True)
        source = "capture:drag-request"
        picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        model = b"o Triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"

        def attach(pid, name, raw, folder=""):
            digest = hashlib.sha256(raw).hexdigest()
            (root / "data/board").mkdir(exist_ok=True)
            (root / "data/board" / digest).write_bytes(raw)
            with store.connection() as db:
                return board.add(db, pid, name, digest, len(raw), digest, folder)

        with store.connection() as db:
            group = archive.save_book(db, name="Designs")["id"]
            target = archive.save_book(db, name="Workshop", parent=group)["id"]
            other = archive.save_book(db, name="Archive")["id"]
            first = archive.create(db, "<p>First destination page.</p>", title="Planning", book=target)["id"]
            second = archive.create(db, "<p>Another destination page.</p>", title="Reference", book=target)["id"]
            child = archive.create(db, "<p>Dimensions travel with the model.</p>", title="Dimensions", parent=source)["id"]
            spare = archive.create(db, "<p>A request left outside.</p>", title="Other request")["id"]
            archive.update(db, source, {"title": "Model idea", "page": "<p>Edited model documentation.</p>"}, "fixture")
            # Notebook order must work across dates without rewriting provenance.
            db.execute("UPDATE prompts SET filed_day='2026-05-01' WHERE id=?", (first,))
            db.execute("UPDATE prompts SET filed_day='2026-01-01' WHERE id=?", (second,))
        image_id = attach(source, "sketch.png", picture)
        mesh_id = attach(source, "triangle.obj", model)
        attach(child, "dimensions.txt", b"10 by 20 by 30")
        with store.connection() as db:
            archive.update(db, source, {"thumbnail": image_id, "page": '<p>Edited model documentation.</p><img data-file="' + image_id + '" alt="sketch">'}, "fixture")
            original = archive.get(db, source)
            original_revisions = len(archive.revisions(db, source))
        app.state.page_folders.sync_changed()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(.02)
        assert server.started
        try:
            with sync_playwright() as pw, httpx.Client(base_url=base + "/api/v1/pinespeak/notebook", headers={"authorization": "Bearer " + token}, timeout=30) as client:
                browser = pw.chromium.launch(headless=True, channel="msedge" if sys.platform == "win32" else None)
                context = browser.new_context(viewport={"width": 1600, "height": 1080}, reduced_motion="reduce", bypass_csp=True)
                page = context.new_page()
                page.add_init_script("""window.dragEvents=[];for(const type of ['dragstart','dragend','drop'])document.addEventListener(type,e=>dragEvents.push({type,id:e.target.closest?.('[data-page-drag]')?.dataset.pageDrag,x:e.clientX,y:e.clientY}),true);""")
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: report["errors"].append(str(e)))

                def route(r):
                    if urlparse(r.request.url).hostname != "127.0.0.1":
                        return r.abort()
                    if r.request.url.endswith("/notebook"):
                        response = r.fetch()
                        return r.fulfill(response=response, body=response.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
                    if "/local/" in r.request.url:
                        return r.fulfill(status=404, json={"detail": "not a hardware test"})
                    r.continue_(headers={**r.request.headers, "authorization": "Bearer " + token})

                page.route("**/*", route)
                page.on("request", lambda r: report["moves"].append(r.post_data_json) if r.method == "POST" and r.url.endswith("/notebook/arrange") else None)
                row = lambda pid: page.locator('#rows .row[data-id="' + pid + '"]')
                bookrow = lambda bid: page.locator('#books .book-row[data-book="' + bid + '"]')
                detail = lambda pid: client.get("/pages/" + pid).json()
                passed = lambda label: report["checks"].append(label)

                def ids():
                    return page.locator("#rows .row[data-id]").evaluate_all("nodes=>nodes.map(n=>n.dataset.id)")

                def wait_member(pid, bid, parent=None):
                    expect(page.locator("body")).not_to_have_class(re.compile(r"\bdragging-pages\b"))
                    page.wait_for_function("([id,book,parent])=>items.get(id)?.notebooks?.includes(book)&&items.get(id)?.parent===parent", arg=[pid, bid, parent])
                    saved = detail(pid)
                    assert saved["notebooks"] == [bid] and saved["parent"] == parent, saved

                def point(locator, fraction=.5):
                    locator.scroll_into_view_if_needed()
                    box = locator.bounding_box()
                    assert box, "Drag target must be visible"
                    return box["x"] + max(12, box["width"] * .55), box["y"] + max(2, min(box["height"] - 2, box["height"] * fraction))

                def begin(locator):
                    x, y = point(locator)
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x + 16, y + 2, steps=6)
                    expect(page.locator("body")).to_have_class(re.compile(r"\bdragging-pages\b"))

                def over(locator, fraction=.5):
                    x, y = point(locator, fraction)
                    page.mouse.move(x, y, steps=12)

                def finish(locator, kind, fraction=.5):
                    over(locator, fraction)
                    expect(locator).to_have_attribute("data-page-drop", kind)
                    page.mouse.up()
                    expect(page.locator("#pageDropHint")).not_to_be_visible()

                def page_home(bid, pid):
                    manifest = json.loads((root / "data/notebooks/.pinenote-notebooks.json").read_text())
                    directory = root / "data/notebooks" / manifest["books"][bid]["path"]
                    notebook = json.loads((directory / "notebook.json").read_text())
                    info = next(p for p in notebook["pages"] if p["id"] == pid)
                    return (directory / info["path"]).parent

                try:
                    page.goto(base + "/notebook")
                    expect(row(source)).to_be_visible()
                    bookrow(group).locator(".book-toggle").click()
                    expect(bookrow(target)).to_have_count(0)
                    begin(row(source))
                    over(bookrow(group))
                    expect(bookrow(target)).to_be_visible()
                    over(bookrow(target))
                    expect(page.locator("#listTitle")).to_have_text("Workshop")
                    expect(row(first)).to_be_visible()
                    assert page.evaluate("()=>notebookTarget()") is None
                    over(row(first))
                    expect(row(first)).to_have_attribute("data-page-drop", "inside")
                    page.screenshot(path=str(output / "notebook-drag-preview.png"))
                    page.mouse.up()
                    wait_member(source, target, first)
                    wait_member(child, target, source)
                    expect(row(source)).to_have_attribute("data-level", "1")
                    expect(row(child)).to_have_attribute("data-level", "2")
                    passed("A real request drag survives notebook hover expansion and list navigation, then becomes a nested notebook page with its subtree")

                    saved = detail(source)
                    assert saved["day"] == original["day"] and saved["spoken_at"] == original["spoken_at"]
                    assert saved["original"] == original["original"] and saved["page"] == original["page"]
                    assert saved["thumbnail"] == image_id and {f["id"] for f in saved["files"]} == {image_id, mesh_id}
                    with store.connection() as db:
                        assert len(archive.revisions(db, source)) == original_revisions
                    home = page_home(target, source)
                    assert (home / "page.md").is_file()
                    assert (home / "media/sketch.png").read_bytes() == picture
                    assert (home / "assets/triangle.obj").read_bytes() == model
                    assert (page_home(target, child) / "media/dimensions.txt").read_bytes() == b"10 by 20 by 30"
                    passed("Notebook placement preserves provenance, revisions, thumbnail and attachment identities; Markdown/media/assets are physically present")

                    begin(row(source))
                    finish(row(second), "before", .08)
                    wait_member(source, target)
                    wait_member(child, target, source)
                    assert ids().index(source) < ids().index(second)
                    assert ids().index(child) == ids().index(source) + 1
                    begin(row(source))
                    finish(row(second), "after", .92)
                    wait_member(source, target)
                    page.wait_for_function("([a,b])=>listed.indexOf(a)>listed.indexOf(b)", arg=[source, second])
                    expected = ids()
                    page.reload()
                    expect(row(source)).to_be_visible()
                    assert ids() == expected
                    assert detail(source)["day"] == original["day"]
                    passed("Before/after drops move the whole subtree, and manual order survives reload across original dates")

                    # Hovering a folded page reveals its children without a write.
                    row(source).locator(".tw").click()
                    expect(row(child)).to_have_count(0)
                    count = len(report["moves"])
                    begin(row(second))
                    over(row(source))
                    expect(row(child)).to_be_visible()
                    page.keyboard.press("Escape")
                    page.mouse.up()
                    assert len(report["moves"]) == count
                    passed("Hovering a collapsed page exposes subpages; cancelling the drag makes no move")

                    count = len(report["moves"])
                    begin(row(source))
                    finish(row(child), "invalid")
                    assert len(report["moves"]) == count
                    assert detail(source)["parent"] is None
                    passed("Dropping a page under its own descendant is rejected without mutation")

                    old_home = page_home(target, source)
                    row(source).click()
                    handle = page.locator('.page-drag-handle[data-page-drag="' + source + '"]')
                    begin(handle)
                    over(bookrow(other))
                    expect(page.locator("#listTitle")).to_have_text("Archive")
                    finish(bookrow(other), "notebook")
                    wait_member(source, other)
                    wait_member(child, other, source)
                    assert not old_home.exists()
                    home = page_home(other, source)
                    assert (home / "assets/triangle.obj").read_bytes() == model
                    assert (home / "media/sketch.png").read_bytes() == picture
                    packed = client.get("/books/" + other + "/bundle")
                    packed.raise_for_status()
                    with zipfile.ZipFile(io.BytesIO(packed.content)) as bundle:
                        assert bundle.testzip() is None
                        assert any(n.endswith("/assets/triangle.obj") for n in bundle.namelist())
                        assert any(n.endswith("/media/sketch.png") for n in bundle.namelist())
                    passed("Dragging the open page handle moves it and its descendants to another notebook, cleans the old folder, and exports a complete ZIP")

                    page.locator('#views [data-view="all"]').click()
                    expect(row(spare)).to_be_visible()
                    expect(row(source)).to_have_count(0)
                    expect(row(child)).to_have_count(0)
                    assert detail(source)["notebooks"] == [other]
                    page.screenshot(path=str(output / "notebook-drag-final.png"))
                    assert not report["errors"], report["errors"]
                    passed("Moved pages leave Requests without duplicates and retain stable IDs")
                except Exception:
                    report["drag_state"] = page.evaluate("""()=>({events:dragEvents,state:draggingPages&&{ids:draggingPages.ids,ready:draggingPages.ready,ending:draggingPages.ending,dropping:draggingPages.dropping,error:draggingPages.error,x:draggingPages.x,y:draggingPages.y,sourceConnected:draggingPages.source.isConnected},hint:document.querySelector('#pageDropHint')?.textContent,cues:[...document.querySelectorAll('[data-page-drop]')].map(n=>({id:n.dataset.id,book:n.dataset.book,cue:n.dataset.pageDrop}))})""")
                    page.mouse.up()
                    page.screenshot(path=str(output / "notebook-drag-failure.png"))
                    raise
                finally:
                    (output / "notebook-drag-results.json").write_text(json.dumps(report, indent=2))
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=8)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
