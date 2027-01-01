"""Exercise page context menus and date searches in an isolated headless browser."""
import base64
import hashlib
import json
import re
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pinespeak import archive, board
from pinespeak.api import create_app
from pinespeak.config import Config


def main():
    report = {"checks": [], "errors": [], "activity": [], "copies": []}
    output = ROOT / "runtime"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        for name in ("data", "audio", "legacy"):
            (root / name).mkdir()
        token = "isolated-edit-history-test"
        clients = root / "clients.json"
        clients.write_text(json.dumps({"test": {"token": token, "scopes": ["read", "write", "device"]}}))
        app = create_app(Config(root / "data", root / "audio", root / "legacy", clients,
                               scheduler=False, font_dirs=(), title_model="", words_model="", plan_model=""),
                         start_worker=False, mount_mcp=False)
        store = app.state.store
        with store.connection() as db:
            original_book = archive.save_book(db, name="Original notebook")["id"]
            source = archive.create(db, "<p>Repeated paragraph.</p><p>Earlier paragraph.</p>", title="History source", book=original_book)["id"]
            other = archive.create(db, "<p>An unrelated page stays outside.</p>", title="Other page")["id"]
        picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        digest = hashlib.sha256(picture).hexdigest()
        (root / "data/board").mkdir(exist_ok=True)
        (root / "data/board" / digest).write_bytes(picture)
        with store.connection() as db:
            image_id = board.add(db, source, "selected.png", digest, len(picture), digest)
            html = '<p>Repeated paragraph.</p><p>Repeated paragraph.</p><p><b>Selected formatted words</b> stay here. <img src="data:image/png;base64,' + base64.b64encode(picture).decode() + '" data-file="' + image_id + '" alt="selected.png"></p>'
            archive.update(db, source, {"page": html}, "Second editor")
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
                context = browser.new_context(viewport={"width": 1500, "height": 1000}, reduced_motion="reduce", bypass_csp=True)
                page = context.new_page()
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: report["errors"].append(str(e)))
                fail_info = [False]

                def route(r):
                    url = urlparse(r.request.url)
                    if url.hostname != "127.0.0.1":
                        return r.abort()
                    if url.path.endswith("/edit-info") and fail_info[0]:
                        return r.fulfill(status=503, json={"detail": "fixture unavailable"})
                    if url.path.endswith("/activity") and "/pages/" in url.path and r.request.method == "POST":
                        report["activity"].append(unquote(url.path))
                    if url.path.endswith("/to-notebook") and r.request.method == "POST":
                        report["copies"].append({"path": unquote(url.path), "body": r.request.post_data_json})
                    if url.path.endswith("/notebook"):
                        response = r.fetch()
                        return r.fulfill(response=response, body=response.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
                    if "/local/" in url.path:
                        return r.fulfill(status=404, json={"detail": "not a hardware test"})
                    r.continue_(headers={**r.request.headers, "authorization": "Bearer " + token})

                page.route("**/*", route)
                section = lambda pid: page.locator('#doc .sec[data-id="' + pid + '"]')
                passed = report["checks"].append
                try:
                    page.goto(base + "/notebook#page=" + source)
                    expect(section(source)).to_be_visible()
                    assert page.locator('#pageTools').count() == 0
                    expect(page.locator('.listhead #ideasOnly')).to_be_visible()
                    expect(page.locator('.listhead #notebookManage')).to_be_visible()
                    assert page.get_by_text('Back to requests', exact=True).count() == 0
                    page.locator('#notebooksMode').click()
                    expect(page.locator('#books')).to_be_hidden()
                    expect(page.locator('#notebooksMode')).to_have_attribute('aria-expanded', 'false')
                    page.locator('#notebooksMode').click()
                    expect(page.locator('#books')).to_be_visible()
                    page.locator('#requestsMode').click()
                    expect(page.locator('#requestsMode')).to_have_attribute('aria-pressed', 'true')
                    page.locator('#requestsMode').click()
                    expect(page.locator('#views')).to_be_hidden()
                    page.locator('#requestsMode').click()
                    expect(page.locator('#views')).to_be_visible()
                    page.locator('#notebooksMode').click()
                    expect(section(source)).to_be_visible()
                    passed('One toolbar row, no back button, and direct expandable Notebook/Requests sections')
                    page.bring_to_front()
                    body = section(source).locator(".body")
                    body.click()
                    page.wait_for_function("id=>pageActivitySent.has(id)&&!pageActivityPending.has(id)", arg=source)
                    assert any(source in x for x in report["activity"])
                    before = len(report["activity"])
                    page.evaluate("async()=>{for(let n=0;n<5;n++)await recordPageActivity();}")
                    assert len(report["activity"]) == before
                    assert client.get("/pages/" + other + "/edit-info").json()["last_active_at"] is None
                    passed("Only the focused visible page records activity; repeated events are throttled")

                    # Identical paragraphs must lead to different, correct origins.
                    info = client.get("/pages/" + source + "/edit-info").json()
                    expected = [x for x in info["sections"] if x["text"] == "Repeated paragraph."]
                    assert len(expected) == 2 and expected[0]["version"] != expected[1]["version"]
                    page.evaluate("getSelection().removeAllRanges()")
                    body.locator("p").nth(1).click(button="right")
                    footer = page.locator("#menu .edit-info")
                    expect(footer).to_contain_text("Section last edited:")
                    expect(footer).to_contain_text("Second editor")
                    footer.get_by_role("menuitem", name=re.compile("Section last edited:")).click()
                    expect(page.locator("#dialog")).to_be_visible()
                    expect(page.locator("#dialog .pastrow.on .who")).to_contain_text("Second editor")
                    page.keyboard.press("Escape")
                    passed("Repeated paragraph occurrence opens its own edit version")

                    # Capture a styled selection and its media before menu/dialog focus.
                    body.locator("p").nth(2).evaluate("n=>{const r=document.createRange();r.selectNodeContents(n);const s=getSelection();s.removeAllRanges();s.addRange(r);}")
                    body.locator("p").nth(2).click(button="right", position={"x": 30, "y": 10})
                    page.get_by_role("menuitem", name="Add to New Notebook", exact=True).click()
                    page.locator("#dialog input").fill("Selected notebook")
                    page.get_by_role("button", name="Add selected text", exact=True).click()
                    expect(page.locator("#listTitle")).to_have_text("Selected notebook")
                    sent = report["copies"][-1]
                    assert source in sent["path"] and "<b>Selected formatted words</b>" in sent["body"]["selection"]["html"]
                    assert 'data-file="' + image_id + '"' in sent["body"]["selection"]["html"]
                    assert "blob:" not in sent["body"]["selection"]["html"]
                    result = client.get("/books").json()["items"]
                    newbook = next(x for x in result if x["name"] == "Selected notebook")
                    copied = client.get("/pages", params={"book": newbook["id"]}).json()["items"]
                    assert len(copied) == 1 and copied[0]["id"] != source
                    saved = client.get("/pages/" + copied[0]["id"]).json()
                    assert "Selected formatted words" in saved["text"] and "Repeated paragraph" not in saved["text"]
                    assert saved["files"] and client.get("/pages/" + source).json()["notebooks"] == [original_book]
                    passed("Selected rich text and attached image copy into a new notebook without changing the source")

                    # A general page click acts on that page, independent of list selection.
                    page.evaluate("async ids=>{await switchWorkspace('requests');await goTo(ids);}", [source, other])
                    page.evaluate("getSelection().removeAllRanges()")
                    section(source).locator(".head").click(button="right", position={"x": 2, "y": 2})
                    page.get_by_role("menuitem", name="Add to New Notebook", exact=True).click()
                    page.locator("#dialog input").fill("Whole page notebook")
                    page.get_by_role("button", name="Add page", exact=True).click()
                    expect(page.locator("#listTitle")).to_have_text("Whole page notebook")
                    sent = report["copies"][-1]
                    assert source in sent["path"] and "selection" not in sent["body"]
                    assert original_book in client.get("/pages/" + source).json()["notebooks"]
                    assert client.get("/pages/" + other).json()["notebooks"] == []
                    passed("Blank page context adds only the clicked page and preserves existing notebooks")

                    section(source).locator(".body p").first.click(button="right")
                    expect(page.locator("#menu .edit-info")).to_contain_text("Page last edited:")
                    page.wait_for_timeout(100)
                    bounds = page.locator("#menu").bounding_box()
                    assert bounds["y"] >= 0 and bounds["y"] + bounds["height"] <= 1000
                    page.screenshot(path=str(output / "notebook-edit-history.png"))
                    page.keyboard.press("Escape")
                    fail_info[0] = True
                    section(source).locator(".body p").first.click(button="right")
                    expect(page.locator("#menu .edit-info")).to_contain_text("Edit times unavailable")
                    expect(page.get_by_role("menuitem", name="Add to New Notebook", exact=True)).to_be_enabled()
                    page.keyboard.press("Escape")
                    fail_info[0] = False
                    passed("History footer remains in the viewport and failure leaves menu actions usable")

                    page.locator("#sortBy").click()
                    page.get_by_role("menuitem", name=re.compile(r"^Find by edit or activity date")).click()
                    page.locator('#dialog [aria-label="Date or time range"]').fill("last 24 hours")
                    page.get_by_role("button", name="Find pages", exact=True).click()
                    expect(page.locator("#search")).to_have_value('edited:"last 24 hours"')
                    expect(page.locator("#sort")).to_have_value("edited")
                    expect(page.locator('#rows .row[data-id="' + source + '"]')).to_be_visible()
                    page.locator("#sortBy").click()
                    page.get_by_role("menuitem", name="Last active", exact=True).click()
                    expect(page.locator("#sort")).to_have_value("active")
                    passed("Date search controls issue edited filters and expose last-active ordering in notebooks")
                    assert not report["errors"], report["errors"]
                except Exception:
                    page.screenshot(path=str(output / "notebook-edit-history-failure.png"))
                    raise
                finally:
                    (output / "notebook-edit-history-results.json").write_text(json.dumps(report, indent=2))
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=8)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
