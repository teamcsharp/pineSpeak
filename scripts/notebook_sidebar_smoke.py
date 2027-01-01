"""Exercise sidebar reordering and cross-workspace navigation on temporary data."""
import json
import re
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import uvicorn
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pinespeak import archive
from pinespeak.api import create_app
from pinespeak.config import Config


def main():
    report = {"checks": [], "errors": []}
    output = ROOT / "runtime"
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        for name in ("data", "audio", "legacy"):
            (root / name).mkdir()
        token = "sidebar-isolated-check-token"
        clients = root / "clients.json"
        clients.write_text(json.dumps({"test": {"token": token, "scopes": ["read", "write", "device"]}}))
        app = create_app(Config(root / "data", root / "audio", root / "legacy", clients,
                               scheduler=False, font_dirs=(), title_model="", words_model="", plan_model=""),
                         start_worker=False, mount_mcp=False)
        store = app.state.store
        store.save_capture("request", "nabu", [("s", "A dictated request outside a notebook")], complete=True)
        with store.connection() as db:
            main_book = archive.save_book(db, name="Field notes")
            child_book = archive.save_book(db, name="Workshop", parent=main_book["id"])
            archive.create(db, "<p>A portable notebook idea.</p>", "Notebook idea", idea=True, book=child_book["id"])
            archive.create(db, "<p>A general idea.</p>", "Request idea", idea=True)
            gone_note = archive.create(db, "<p>Removed notebook text.</p>", "Removed notebook page", book=main_book["id"])
            gone_request = archive.create(db, "<p>Removed request text.</p>", "Removed request")
            db.execute("UPDATE prompts SET removed_at=? WHERE id IN (?,?)", (time.time(), gone_note["id"], gone_request["id"]))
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
            with sync_playwright() as pw, httpx.Client(base_url=base + "/api/v1/pinespeak", headers={"authorization": "Bearer " + token}) as client:
                browser = pw.chromium.launch(headless=True, channel="msedge" if sys.platform == "win32" else None)
                context = browser.new_context(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce", bypass_csp=True)
                page = context.new_page()
                page.set_default_timeout(15000)
                page.on("pageerror", lambda e: report["errors"].append(str(e)))
                stats_failure = {"remaining": 1, "used": 0}

                def route(r):
                    url = urlparse(r.request.url)
                    if url.hostname != "127.0.0.1":
                        return r.abort()
                    if r.request.url.endswith("/notebook"):
                        response = r.fetch()
                        return r.fulfill(response=response, body=response.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
                    if "/local/" in r.request.url:
                        return r.fulfill(status=404, json={"detail": "not a hardware test"})
                    if stats_failure["remaining"] and url.path.endswith("/notebook/days") and parse_qs(url.query).get("view") == ["ideas"]:
                        stats_failure["remaining"] -= 1
                        stats_failure["used"] += 1
                        return r.fulfill(status=503, json={"detail": "Temporary sidebar statistics failure"})
                    r.continue_(headers={**r.request.headers, "authorization": "Bearer " + token})

                page.route("**/*", route)
                section = lambda key: page.locator(f'#sidebarSections > [data-sidebar-section="{key}"]')
                handle = lambda key: section(key).locator(".section-handle")
                order = lambda: page.locator("#sidebarSections > [data-sidebar-section]").evaluate_all("nodes=>nodes.map(n=>n.dataset.sidebarSection)")
                passed = lambda name: report["checks"].append(name)

                def assert_order(keys):
                    expect(page.locator("#sidebarSections > [data-sidebar-section]")).to_have_count(len(keys))
                    assert order() == keys, order()

                try:
                    page.goto(base + "/notebook")
                    expect(page.locator("#rows .row")).to_have_count(2)
                    assert stats_failure["used"] == 1
                    page.evaluate("catchUp()")
                    expect(page.locator('#ideaViews [data-view="ideas"] .n')).to_have_text("2")
                    passed("Temporary sidebar count failure does not block requests and recovers on the next refresh")
                    default = ["notebooks", "dictation", "ideas", "external", "days"]
                    assert_order(default)
                    expect(section("notebooks").locator("#books .book-row")).to_have_count(2)
                    assert section("dictation").locator("[data-view]").evaluate_all("nodes=>nodes.map(n=>n.dataset.view)") == ["all", "reminders", "projects", "updated", "requests", "commands"]
                    expect(section("dictation").locator("[data-report]")).to_have_count(1)
                    expect(section("ideas").locator('[data-view="ideas"]')).to_be_visible()
                    expect(section("external").locator('[data-view="stagefright"]')).to_be_visible()
                    expect(page.locator('#removedViews [data-view="removed"]')).to_be_visible()
                    assert page.locator("#removedViews").evaluate("n=>!n.closest('#sidebarSections')")
                    page.screenshot(path=str(output / "notebook-sidebar-default.png"))
                    passed("Default groups separate notebooks, dictation, application-wide ideas, external tools, days and trash")

                    handle("notebooks").focus()
                    handle("notebooks").press("Alt+ArrowDown")
                    assert_order(["dictation", "notebooks", "ideas", "external", "days"])
                    handle("notebooks").drag_to(handle("dictation"), target_position={"x": 12, "y": 2})
                    assert_order(default)
                    handle("external").drag_to(handle("notebooks"), target_position={"x": 12, "y": 2})
                    custom = ["external", "notebooks", "dictation", "ideas", "days"]
                    assert_order(custom)
                    passed("Real mouse dragging and Alt+Arrow keyboard moves reorder entire sections")

                    page.reload()
                    expect(page.locator("#rows .row")).to_have_count(2)
                    assert_order(custom)
                    page.locator('#books [data-book="' + child_book["id"] + '"] .row').click()
                    expect(page.locator("body")).to_have_class(re.compile(r"\bnotebooks\b"))
                    expect(page.locator("#rows .row")).to_have_count(1)
                    expect(page.locator("#doc .title")).to_have_value("Notebook idea")
                    expect(section("dictation").locator('[data-view="all"] .n')).to_have_text("2")
                    assert_order(custom)
                    handle("external").focus()
                    page.evaluate("load()")
                    expect(handle("external")).to_be_focused()
                    assert_order(custom)
                    passed("Order survives reload, notebook selection and live redraw without losing handle focus or request counts")

                    page.locator('#ideaViews [data-view="ideas"]').click()
                    expect(page.locator("#rows .row")).to_have_count(2)
                    expect(page.locator("#rows")).to_contain_text("Notebook idea")
                    expect(page.locator("#rows")).to_contain_text("Request idea")
                    page.locator('#removedViews [data-view="removed"]').click()
                    expect(page.locator("#rows .row")).to_have_count(2)
                    expect(page.locator("#rows")).to_contain_text("Removed notebook page")
                    expect(page.locator("#rows")).to_contain_text("Removed request")
                    passed("Application-wide Idea board and Removed include notebook and request pages")

                    page.locator('#books [data-book="' + child_book["id"] + '"] .row').click()
                    page.locator("#days .day .row").first.click()
                    expect(page.locator("body")).not_to_have_class(re.compile(r"\bnotebooks\b"))
                    expect(page.locator("#rows .row")).to_have_count(2)
                    assert_order(custom)
                    passed("Days opens the dictated-request workspace when leaving a notebook")

                    page.locator("#days .day .open").first.click()
                    expect(page.locator("#days .kids .row")).to_have_count(2)
                    day_entry = page.locator("#days .kids .row").first.get_attribute("data-id")
                    page.locator('#books [data-book="' + child_book["id"] + '"] .row').click()
                    page.locator('#days .kids .row[data-id="' + day_entry + '"]').click(button="right")
                    expect(page.locator("#menu")).to_be_visible()
                    expect(page.locator("#menu").get_by_role("menuitem", name=re.compile("^Add to New Notebook"))).to_be_visible()
                    assert page.evaluate("id=>selected.size===1 && selected.has(id)", day_entry)
                    page.keyboard.press("Escape")
                    page.locator('#ideaViews [data-view="ideas"]').click()
                    page.locator('#days .kids .row[data-id="' + day_entry + '"]').click()
                    expect(page.locator("#rows .row")).to_have_count(2)
                    page.wait_for_function("()=>view==='all' && !!day && !notebookMode()")
                    passed("Expanded Days entries and context actions select the correct request from notebooks or global views")

                    before = client.get("/notebook/pages", params={"view": "board"}).json()["items"]
                    handle("notebooks").drag_to(page.locator("#quick"))
                    page.wait_for_timeout(250)
                    assert client.get("/notebook/pages", params={"view": "board"}).json()["items"] == before
                    expect(page.locator("#shareHere")).not_to_be_visible()
                    assert_order(custom)
                    passed("Dropping a section on PineShare does not upload its label or create an entry")

                    transfer = page.evaluate_handle("() => { const d=new DataTransfer();d.items.add(new File(['Sidebar upload fixture'], 'sidebar-check.txt', {type:'text/plain'}));return d; }")
                    handle("notebooks").dispatch_event("dragover", {"dataTransfer": transfer})
                    handle("notebooks").dispatch_event("drop", {"dataTransfer": transfer})
                    expect(page.locator("#quick .n")).to_have_text(str(len(before) + 1))
                    page.locator("#quick").click()
                    expect(page.locator("#listTitle")).to_have_text("PineShare")
                    expect(page.locator("#rows")).to_contain_text("sidebar-check.txt")
                    assert_order(custom)
                    passed("Ordinary files dropped on a section heading still reach PineShare")

                    page.set_viewport_size({"width": 1440, "height": 620})
                    page.locator("#sidebarSections").evaluate("n=>n.scrollTop=n.scrollHeight")
                    expect(page.locator('#removedViews [data-view="removed"]')).to_be_in_viewport()
                    page.screenshot(path=str(output / "notebook-sidebar-reordered.png"))
                    passed("Trash stays visible at the bottom when the sidebar sections scroll")
                    handle("external").click()
                    page.locator("#menu").get_by_role("menuitem", name=re.compile("^Move down")).click()
                    assert_order(["notebooks", "external", "dictation", "ideas", "days"])
                    handle("notebooks").click(button="right")
                    page.locator("#menu").get_by_role("menuitem", name="Reset sidebar order", exact=True).click()
                    assert_order(default)
                    page.reload()
                    expect(page.locator("#quick")).to_be_visible()
                    assert_order(default)
                    passed("Handle menus support mouse-only moves and persist restoring the default order")
                    assert not report["errors"], report["errors"]
                except Exception:
                    page.screenshot(path=str(output / "notebook-sidebar-failure.png"))
                    raise
                finally:
                    (output / "notebook-sidebar-results.json").write_text(json.dumps(report, indent=2))
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=8)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
