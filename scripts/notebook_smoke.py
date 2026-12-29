"""Drive the notebook window in a real browser against a temporary library. Usage: notebook_smoke.py [screenshot.png]"""
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pinespeak.api import create_app  # noqa: E402
from pinespeak.config import Config  # noqa: E402

SAID = ["Add to idea board. A lamp that follows you around the room.", "Fix the DocBox menu so it opens faster.",
        "Then make the same change in BoxCutter.", "And add a test for both of them.", "Buy bread on the way home."]


def until(check, what):
    end = time.time() + 8
    while time.time() < end:
        if check():
            return
        time.sleep(.05)
    raise AssertionError("Timed out: " + what)


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, socket.socket() as probe:
        root = Path(folder)
        roots = [root / n for n in ("data", "audio", "legacy")]
        for r in roots:
            r.mkdir()
        (root / "clients.json").write_text(json.dumps({"me": {"token": "t" * 20, "scopes": ["read", "write"]}}))
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        app = create_app(Config(*roots, root / "clients.json", scheduler=False, public_url=f"http://127.0.0.1:{port}"), start_worker=False, mount_mcp=False)
        store, noon = app.state.store, time.mktime((*time.localtime()[:3], 12, 0, 0, 0, 0, -1)) - 86400
        for n, words in enumerate(SAID):
            store.save_capture(f"c{n}", "nabu", [("s", words)], started_at=noon + n * 600)
        store.save_capture("older", "nabu", [("s", "An older request")], started_at=noon - 3 * 86400)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        while not server.started:
            time.sleep(.02)
        problems = []
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge" if sys.platform == "win32" else None)
            context = browser.new_context(viewport={"width": 1400, "height": 860}, permissions=["clipboard-read", "clipboard-write"])
            page = context.new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: problems.append(str(e)))
            page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
            page.goto(f"http://127.0.0.1:{port}/notebook")
            page.fill("#token", "t" * 20)
            page.click("#connect button")
            rows = page.locator("#rows .row")
            rows.nth(4).wait_for()
            assert rows.count() == 5 and page.locator("#days .day").count() == 2
            clip = lambda: page.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n")
            # Shift-select three connected requests into one document, in the order they were said.
            rows.nth(1).click()
            rows.nth(3).click(modifiers=["Shift"])
            assert page.locator("#doc .sec").count() == 3
            page.click("#heads")
            page.click("#copyText")
            until(lambda: "Copied 3" in page.locator("#say").inner_text(), "Copied 3")
            assert clip() == "\n\n".join(SAID[1:4]), clip()
            page.click("#heads")
            # Edit with formatting; it is saved without pressing anything.
            body = page.locator("#doc .body").first
            body.click()
            page.keyboard.press("Control+A")
            page.keyboard.type("Faster menus")
            page.keyboard.press("Control+A")
            page.select_option("#block", "h1")
            page.select_option("#size", "28")
            page.click("[data-cmd=italic]")
            until(lambda: "Saved" in page.locator("#saved").inner_text(), "Saved")
            saved = store.get_history("capture:c1")
            assert saved["text"] == "Faster menus", saved["text"]
            page.reload()
            page.fill("#token", "t" * 20)
            page.click("#connect button")
            rows.nth(3).click()
            assert page.locator("#doc .body h1").inner_text() == "Faster menus"
            assert "28px" in page.locator("#doc .body").inner_html()
            page.click("#copyMd")
            until(lambda: "Copied 1" in page.locator("#say").inner_text(), "Copied 1")
            assert clip().startswith("# *Faster menus*"), clip()
            # Sorting by product, the idea board, search, versions and combining.
            page.select_option("#sort", "product")
            page.locator("#rows .group", has_text="BoxCutter").wait_for()
            assert page.locator("#rows .group").count() >= 3
            page.locator("#views .row", has_text="Idea board").click()
            until(lambda: page.locator("#rows .row").count() == 1, "#rows .row 1")
            assert "lamp" in rows.first.inner_text()
            page.locator("#views .row", has_text="All requests").click()
            page.fill("#search", "older")
            until(lambda: page.locator("#rows .row").count() == 1, "#rows .row 1")
            page.fill("#search", "")
            until(lambda: page.locator("#rows .row").count() == 6, "#rows .row 6")
            page.select_option("#sort", "newest")
            page.locator("#days .open").first.click()
            page.locator("#days .kids .row").nth(4).wait_for()
            kids = page.locator("#days .kids .row")
            kids.first.click()
            kids.nth(2).click(modifiers=["Shift"])
            assert page.locator("#doc .sec").count() == 3
            if len(sys.argv) > 1:
                page.screenshot(path=sys.argv[1])
            page.click("#combine")
            until(lambda: page.locator("#doc .sec").count() == 1, "#doc .sec 1")
            assert "Then make the same change" in page.locator("#doc .body").inner_text()
            page.click("#commands")
            page.locator("#dialog .card").first.wait_for()
            page.fill("#dialog input", "To the radio, exploded")
            page.click("#dialog form button")
            until(lambda: "No command" in page.locator("#dialog").inner_text(), "No command")  # Pine Box is not connected here
            page.click("text=New command")
            page.get_by_label("Name", exact=True).last.fill("Kettle")
            page.get_by_label("Starts with", exact=True).last.fill("boil the kettle")
            page.click("#dialog button.primary")
            page.locator("#dialog .card", has_text="Kettle").wait_for()
            if len(sys.argv) > 1:
                page.screenshot(path=sys.argv[1].replace(".png", "-commands.png"))
            browser.close()
        server.should_exit = True
        thread.join(10)
        assert not problems, problems
        print("notebook smoke passed")


if __name__ == "__main__":
    main()
