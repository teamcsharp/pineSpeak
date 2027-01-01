"""Exercise notebook UI and dictation against an isolated temporary repository."""
import json
import re
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import uvicorn
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pinespeak import archive
from pinespeak.api import create_app
from pinespeak.config import Config


def main():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for name in ("data", "audio", "legacy"):
            (root / name).mkdir()
        clients = root / "clients.json"
        clients.write_text(json.dumps({"test": {"token": "notebook-test-token", "scopes": ["read", "write", "device"]}}))
        app = create_app(Config(root / "data", root / "audio", root / "legacy", clients, scheduler=False), start_worker=False, mount_mcp=False)
        store = app.state.store
        store.save_capture("request", "nabu", [("s", "This request came from another application")], complete=True)
        with store.connection() as db:
            b = archive.save_book(db, name="Product ideas")
            one = archive.create(db, "<p>Thoughts about a calmer morning routine.</p>", "Morning routine", idea=True)
            two = archive.create(db, "<p>Things to work through over time.</p>", "Longer thoughts")
            archive.save_book(db, b["id"], add=[one["id"], two["id"]])
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 10
        while not server.started and time.time() < deadline:
            time.sleep(.02)
        assert server.started
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True, channel="msedge" if sys.platform == "win32" else None)
                # The harness inspects JS state; production CSP disallows eval.
                context = browser.new_context(viewport={"width": 1440, "height": 960}, bypass_csp=True)
                page = context.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))

                def route(r):
                    if urlparse(r.request.url).hostname != '127.0.0.1':
                        return r.abort()
                    if r.request.url.endswith("/notebook"):
                        response = r.fetch()
                        return r.fulfill(response=response, body=response.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
                    if "/local/" in r.request.url:
                        return r.fulfill(status=404, json={"detail": "not a hardware test"})
                    r.continue_(headers={**r.request.headers, "authorization": "Bearer notebook-test-token"})

                page.route("**/*", route)
                page.goto(f"http://127.0.0.1:{port}/notebook")
                expect(page.locator("#rows .row")).to_have_count(1)
                page.locator("#notebooksMode").click()
                expect(page.locator("#rows .row")).to_have_count(2)
                page.locator("#books .row", has_text="Product ideas").click()
                page.locator("#rows .row", has_text="Longer thoughts").click()
                page.wait_for_function("focusReady && !!notebookTarget()")
                # Focus is on the page list, not in a text field.
                assert not page.evaluate("!!document.activeElement.closest('.body')")
                started = time.time()
                page.wait_for_timeout(40)
                page.locator("#rows .row", has_text="Morning routine").click()
                store.save_capture("late", "nabu", [("s", "An idea arriving after I switched pages")], complete=True, started_at=started)
                page.locator("#rows .row", has_text="Longer thoughts").click()
                expect(page.locator("#doc .body")).to_contain_text("arriving after I switched pages")
                expect(page.locator("#rows .row")).to_have_count(2)
                page.locator("#ideasOnly").click()
                expect(page.locator("#rows .row")).to_have_count(2)
                page.locator("#search").fill("calmer")
                expect(page.locator("#rows .row")).to_have_count(1)
                expect(page.locator("#doc .title")).to_have_value("Morning routine")
                page.locator("#search").fill("")
                expect(page.locator("#rows .row")).to_have_count(2)
                page.locator("#ideasOnly").click()
                page.locator("#add").click()
                expect(page.locator("#rows .row")).to_have_count(3)
                title = page.locator("#doc .title")
                title.fill("A continuous notebook page")
                title.press("Tab")
                page.locator("#doc .body").fill("These are written thoughts.")
                page.evaluate("flush()")
                page.locator("#listTitle").click()
                page.wait_for_function("focusReady && !!notebookTarget()")
                store.save_capture("next", "nabu", [("s", "And these are spoken thoughts on the same page")], complete=True, started_at=time.time())
                expect(page.locator("#doc .body")).to_contain_text("spoken thoughts on the same page", timeout=12000)
                expect(page.locator("#doc .body")).to_contain_text("written thoughts")
                expect(page.locator("#rows .row")).to_have_count(3)
                # Speech arriving during an unsaved edit must merge, not replace it.
                body = page.locator("#doc .body")
                body.click()
                body.press("Control+End")
                body.press("Enter")
                page.keyboard.insert_text("I am also typing while the transcript arrives.")
                store.save_capture("concurrent", "nabu", [("s", "A simultaneous spoken paragraph")], complete=True, started_at=time.time())
                page.evaluate("flush()")
                expect(body).to_contain_text("simultaneous spoken paragraph", timeout=12000)
                expect(body).to_contain_text("also typing while the transcript arrives")
                page.reload()
                expect(page.locator("#notebooksMode")).to_have_attribute("aria-pressed", "true")
                expect(page.locator("#doc .title")).to_have_value("A continuous notebook page")
                page.locator("#requestsMode").click()
                expect(page.locator("#rows .row")).to_have_count(1)
                page.wait_for_function("focusSent === null && focusReady")
                store.save_capture("outside", "nabu", [("s", "A separate request after leaving notebooks")], complete=True, started_at=time.time())
                expect(page.locator("#rows .row")).to_have_count(2, timeout=12000)
                page.locator("#notebooksMode").click()
                expect(page.locator("#rows .row")).to_have_count(3)
                expect(page.locator("#doc .title")).to_have_value("A continuous notebook page")
                page.locator("#booksHead").get_by_role("button", name="New notebook", exact=True).click()
                page.get_by_role("textbox", name="New notebook", exact=True).fill("Personal journal")
                page.get_by_role("button", name="Create notebook", exact=True).click()
                expect(page.locator("#listTitle")).to_have_text("Personal journal")
                expect(page.locator("#rows .row")).to_have_count(0)
                page.locator("#add").click()
                expect(page.locator("#rows .row")).to_have_count(1)
                page.locator("#books .row", has_text="Product ideas").click()
                expect(page.locator("#doc .title")).to_have_count(1)
                page.locator("#rows .row", has_text="A continuous notebook page").click()
                page.wait_for_function("focusReady && !!notebookTarget()")
                # Headless Chromium keeps tabs focused; simulate OS blur/focus.
                page.evaluate("() => { document.hasFocus = () => false; dispatchEvent(new Event('blur')); }")
                page.wait_for_function("!document.hasFocus() && focusSent === null && focusReady")
                store.save_capture("unfocused", "nabu", [("s", "A request while PineNote is in the background")], complete=True, started_at=time.time())
                assert store.page_dictation.delivered("capture:unfocused") is None
                page.evaluate("() => { delete document.hasFocus; dispatchEvent(new Event('focus')); }")
                page.wait_for_function("focusReady && !!notebookTarget()")
                output = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("runtime/notebook-workspace.png")
                output.parent.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(output))
                mobile = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, bypass_csp=True, storage_state=context.storage_state())
                phone = mobile.new_page()
                phone.on("pageerror", lambda e: errors.append(str(e)))
                phone.route("**/*", route)
                phone.goto(f"http://127.0.0.1:{port}/notebook")
                expect(phone.locator("body")).to_have_class(re.compile(r"\bphone\b"))
                expect(phone.locator("#dock").get_by_role("button", name="New page", exact=True)).to_be_visible()
                phone.locator("#dock").get_by_role("button", name="Requests", exact=True).click()
                expect(phone.locator("#rows .row")).to_have_count(3)
                mobile.close()
                assert not errors, errors
                browser.close()
                print("Notebook workspace smoke passed: navigation, search, ideas, persistence, typing + delayed dictation, request isolation.")
        finally:
            server.should_exit = True
            thread.join(timeout=8)


if __name__ == "__main__":
    main()
