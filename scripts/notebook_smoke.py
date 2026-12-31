"""Drive the notebook window in a real browser against a temporary library. Usage: notebook_smoke.py [screenshot.png]"""
import io
import os
import math
import base64
import json
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import uvicorn
from playwright.sync_api import Error as PageGone, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pinespeak.api import create_app  # noqa: E402
from pinespeak.config import Config  # noqa: E402

SAID = ["Add to idea board. A lamp that follows you around the room.", "Fix the DocBox menu so it opens faster.",
        "Then make the same change in BoxCutter.", "And add a test for both of them.", "Buy bread on the way home."]


def until(check, what, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if check():
                return
        except PageGone as exc:  # asked while the page was reloading
            if "context was destroyed" not in str(exc):
                raise
        time.sleep(.05)
    raise AssertionError("Timed out: " + str(what() if callable(what) else what))


def renamed(data):
    """The same font under a name no computer has, so a match can only come from the library."""
    return data.replace("Comic Sans MS".encode("utf-16-be"), "Kitchen 45 XX".encode("utf-16-be"))


def entry_menu(page, clip):
    """Every right-click choice, on the older day and the busy one."""
    rows, menu = page.locator("#rows .row"), page.locator("#menu")
    names = lambda: [t.strip() for t in page.locator("#rows .row .t").all_inner_texts()]
    levels = lambda: [r.get_attribute("data-level") for r in rows.all()]
    said = lambda words: until(lambda: words in page.locator("#say").inner_text(), words)

    def choose(row, item):
        row.click(button="right")
        menu.get_by_role("menuitem", name=item).first.click()
    page.locator("#views .row", has_text="All requests").click()
    page.locator("#days .day .row").last.click()  # the older day, one request
    until(lambda: names() == ["An older request"], "one request")
    for title in ("Bravo", "Charlie"):
        choose(rows.first, "New Page")
        until(lambda: "Untitled page" in names(), "new page")
        choose(rows.filter(has_text="Untitled page"), "Rename")
        page.fill("#dialog input", title)
        page.keyboard.press("Enter")
        until(lambda: title in names(), title)
    assert names() == ["An older request", "Charlie", "Bravo"], names()
    choose(rows.nth(2), "Move Up")
    until(lambda: names() == ["An older request", "Bravo", "Charlie"], "moved up")
    choose(rows.nth(0), "Move Down")
    until(lambda: names() == ["Bravo", "An older request", "Charlie"], "moved down")
    choose(rows.nth(1), "Make Subpage")
    until(lambda: levels() == ["0", "1", "0"], "subpage")
    choose(rows.nth(2), "Make Subpage")
    until(lambda: levels() == ["0", "1", "1"] and names()[2] == "Charlie", "second subpage")
    choose(rows.nth(0), "Collapse Subpages")
    until(lambda: rows.count() == 1, "collapsed")
    choose(rows.nth(0), "Expand Subpages")
    until(lambda: rows.count() == 3, "expanded")
    choose(rows.nth(1), "Promote Subpage")
    until(lambda: sorted(levels()) == ["0", "0", "1"], "promoted")
    choose(rows.first, "Mark as Unread")
    until(lambda: page.locator("#rows .row.unread").count() == 1, "unread")
    page.keyboard.press("Control+Q")
    until(lambda: page.locator("#rows .row.unread").count() == 0, "read again")
    rows.first.click(button="right")
    assert menu.get_by_role("menuitem", name="Show Page Versions").is_visible()
    assert menu.get_by_role("menuitem", name="Move Up").is_disabled()
    page.keyboard.press("Escape")
    width = page.locator("#rows").bounding_box()["width"]
    choose(rows.first, "Increase Navigation Pane Width")
    assert page.locator("#rows").bounding_box()["width"] > width
    # Copy and paste a page, cut and paste it to another day, and paste outside words.
    charlie = rows.filter(has_text="Charlie")
    choose(charlie, "Copy")
    said("Copied 1")
    choose(charlie, "Paste")
    said("Pasted 1 page")
    assert names().count("Charlie") == 2
    choose(rows.filter(has_text="Charlie").first, "Cut")
    until(lambda: page.locator("#rows .row.cut").count() == 1, "cut")
    page.locator("#days .day .row").nth(1).click()
    until(lambda: rows.count() == 5, "busy day")
    rows.first.click()
    page.keyboard.press("Control+V")
    until(lambda: "Charlie" in names(), "pasted across days")
    page.evaluate("navigator.clipboard.writeText('Words from elsewhere')")
    choose(rows.first, "Paste")
    until(lambda: "Words from elsewhere" in names(), "pasted words")
    choose(rows.filter(has_text="Words from elsewhere"), "Delete")
    assert page.locator("#doc .meta button", has_text="Remove").count() == 0
    page.click("#dialog >> text=Move to Removed instead")
    until(lambda: "Words from elsewhere" not in names(), "removed")
    deleting(page)
    choose(rows.filter(has_text="Charlie"), "Copy Link")
    said("Link copied")
    link = clip()
    choose(rows.filter(has_text="Charlie"), "Move or Copy")
    page.get_by_label("File under").select_option("ideas")
    page.click("#dialog >> text=Move >> nth=-1")
    said("Moved 1")
    # A named notebook holds pages without taking them from their day.
    rows.first.click()
    rows.nth(1).click(modifiers=["Shift"])
    choose(rows.nth(1), "Add to New Notebook")
    page.fill("#dialog input", "Kitchen plans")
    page.keyboard.press("Enter")
    book = page.locator("#books .row", has_text="Kitchen plans")
    book.wait_for()
    before = rows.count()
    book.click()
    until(lambda: rows.count() == 2, "notebook pages")
    rows.first.click()
    choose(rows.first, "Take Out")
    until(lambda: rows.count() == 1, "taken out")
    page.locator("#views .row", has_text="All requests").click()
    until(lambda: rows.count() > before, "all")
    # A link opens its page.
    page.goto(link)
    page.reload()
    page.fill("#token", "t" * 20)
    page.click("#connect button")
    until(lambda: page.locator("#doc .title").count() == 1 and page.locator("#doc .title").input_value() == "Charlie", "linked page")


def ribbon(page, context, app):
    menu = page.locator("#menu")
    page.locator("#rows .row").first.click()
    # Ribbon: tags, styles, lists, table, colours, painter, send, sticky note and dictation.
    body = page.locator("#doc .body")
    body.click()
    page.keyboard.press("Control+A")
    page.keyboard.type("Buy milk")
    page.keyboard.press("Control+1")
    assert body.locator("[data-tag=todo]").count() == 1, body.inner_html()
    body.locator("[data-tag=todo]").click(position={"x": 8, "y": 10})
    assert body.locator("[data-done]").count() == 1
    until(lambda: "Saved" in page.locator("#saved").inner_text(), "saved")
    page.click("#ribbon >> text=Find Tags")
    page.locator("#dialog .row", has_text="Buy milk").click()
    until(lambda: not page.locator("#dialog").is_visible(), "tag opened")
    page.wait_for_timeout(600)  # the page is drawn again once its day has loaded
    body.click()
    page.keyboard.press("Control+End")
    page.keyboard.press("Enter")
    page.keyboard.press("Control+1")
    page.keyboard.type("plain")
    page.keyboard.press("Shift+Home")
    page.click("#ribbon [data-cmd=bold]")
    page.click("#ribbon [aria-label='Font colour']")
    page.click("#painter")
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    page.click("#ribbon [data-cmd=removeFormat]")
    page.keyboard.type("target")
    body.locator("text=target").last.dblclick()
    until(lambda: page.locator("#painter").get_attribute("aria-pressed") == "false", "painted")
    look = body.locator("text=target").last.evaluate("n => [getComputedStyle(n).fontWeight, getComputedStyle(n).color]")
    assert look == ["700", "rgb(143, 220, 176)"], (look, body.inner_html())
    page.keyboard.press("End")
    page.keyboard.press("Enter")
    page.click("#ribbon [data-cmd=insertUnorderedList]")
    page.keyboard.type("item")
    assert body.locator("li").count() == 1
    page.click('#tabs >> text="Insert"')
    page.click("#ribbon >> text=Table")
    page.click("#pop [title='2 by 3']")
    assert body.locator("td").count() == 6
    page.click("#ribbon >> text=Drawing")
    pad = page.locator("#dialog canvas").bounding_box()
    page.mouse.move(pad["x"] + 50, pad["y"] + 50)
    page.mouse.down()
    page.mouse.move(pad["x"] + 300, pad["y"] + 200, steps=5)
    page.mouse.up()
    page.click("#dialog >> text=Add to page")
    body.locator("img").wait_for()
    page.click('#tabs >> text="Home"')

    async def heard(pcm):
        return {"text": "spoken words"}
    app.state.worker.whisper.transcribe_pcm = heard
    page.click("#dictate")
    until(lambda: page.locator("#dictate").get_attribute("aria-pressed") == "true", "listening")
    page.wait_for_timeout(1500)
    page.click("#dictate")
    until(lambda: "spoken words" in body.inner_text(), "dictated")
    until(lambda: "Saved" in page.locator("#saved").inner_text(), "saved")
    page.click("#stickies")
    with context.expect_page() as small:
        menu.get_by_role("menuitem", name="Open This Page").click()
    note = small.value
    note.locator(".body").wait_for()
    assert not note.locator("#ribbon").is_visible() and note.title() == "Sticky note"
    note.locator(".body img").wait_for()
    assert note.locator(".body td").count() == 6 and note.locator(".body b").count() >= 1
    note.close()
    # A library font: shown in itself, used by name, kept with the page and inside the saved file.
    body.locator("text=plain").first.dblclick()
    page.click("#font")
    page.fill("#pop input", "spoiled")
    until(lambda: page.locator("#pop .row", has_text="file damaged").count() == 1, "damaged font marked")
    page.fill("#pop input", "kitchen")
    page.locator("#pop .row", has_text="Kitchen 45").first.wait_for()
    until(lambda: page.evaluate("[...document.fonts].some(f => f.family.includes('Kitchen 45') && f.status === 'loaded')"), "font shown")
    page.click("#pop .row")
    until(lambda: "Kitchen 45" in body.inner_html(), "font used")
    assert page.locator("#font span").inner_text().startswith("Kitchen 45")
    until(lambda: any((app.state.config.data_dir / "fonts").glob("*.ttf")), "font packed")
    until(lambda: "Saved" in page.locator("#saved").inner_text(), "saved")
    page.click('#tabs >> text="File"')
    with page.expect_download() as saved:
        page.click("#ribbon >> text=File with fonts")
    alone = context.new_page()
    alone.goto(Path(saved.value.path()).rename(app.state.config.data_dir / "page.html").as_uri())
    assert alone.locator("[data-tag=todo]").first.evaluate("n => getComputedStyle(n, \"::before\").maskImage").startswith("url(")
    assert alone.evaluate("document.fonts.ready.then(() => [...document.fonts].some(f => f.family.includes('Kitchen 45') && f.status === 'loaded'))")
    alone.close()
    for tab in ("File", "Insert", "Draw", "History", "Review", "View", "Help"):
        page.click(f'#tabs >> text="{tab}"')
        assert page.locator("#ribbon button").count() >= 3
    page.click('#tabs >> text="Home"')


def status_bar(page, store, shots):
    """The day in the middle, everything that happens on the left, and the devices on the right."""
    middle = page.locator("#focusDay").bounding_box()
    assert abs(middle["x"] + middle["width"] / 2 - 700) < 2 and page.locator("#status").bounding_box()["y"] > 820
    page.locator("#days .day .row").last.click()
    old = time.localtime(time.mktime((*time.localtime()[:3], 12, 0, 0, 0, 0, -1)) - 4 * 86400)
    until(lambda: time.strftime("%A, %B ", old) + str(old.tm_mday) in page.locator("#focusDay").inner_text(), "older day")
    assert page.locator("#listTitle").inner_text() == "All requests"
    page.locator("#days .day .row").first.click()
    new = time.localtime(time.mktime((*time.localtime()[:3], 12, 0, 0, 0, 0, -1)) - 86400)
    until(lambda: time.strftime("%A, %B ", new) + str(new.tm_mday) in page.locator("#focusDay").inner_text(), "newer day")
    page.click("#logLast")
    lines = page.locator("#logLinesBox div")
    with store.connection() as db:
        store.event(db, "device.connected", {})
        for n in range(400):
            store.event(db, "nabu.mode_changed", {"mode": "dictation" if n % 2 else "assistant"})
        store.event(db, "device.disconnected", {})
    until(lambda: "Pendant disconnected" in lines.last.inner_text(), "event shown", 6)
    assert lines.count() == 300 and "Pendant disconnected" in page.locator("#logLast").inner_text()
    assert page.locator("#logLinesBox").evaluate("n => n.scrollHeight - n.scrollTop - n.clientHeight < 3"), "not at the newest line"
    panel, rest = page.locator("#logPanel").bounding_box(), page.locator("#cols").bounding_box()
    assert panel["height"] <= 301 and rest["height"] > 300 and page.locator("#status").bounding_box()["y"] > 820, (panel, rest)
    page.fill("#logFind", "disconnected")
    until(lambda: lines.count() == 1, "filtered")
    page.fill("#logFind", "")
    icons = page.locator("#gadgets button")
    until(lambda: icons.count() == 7, "device icons")
    assert icons.first.get_attribute("aria-label").startswith("Pendant: ")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-status.png"))
    page.locator("#gadgets [aria-label^=Nabu]").click()
    box = page.locator("#dialog .device")
    until(lambda: "Dictation mode on" in box.inner_text(), "Nabu's own log")
    box.get_by_role("button", name=re.compile("Turn dictation (on|off)")).click()
    until(lambda: "Dictation is" in page.locator("#say").inner_text(), "mode switched")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-device.png"))
    page.click("#dialog >> text=Close")
    # Choose what three presses do, from the pendant's window.
    page.locator("#gadgets [aria-label^=Pendant]").click()
    page.click("#dialog >> text=Button presses")
    what, words = page.get_by_label("Three presses", exact=True), page.get_by_label("Three presses: command")
    what.wait_for()
    assert not words.is_visible() and page.get_by_label("One press", exact=True).input_value() == "notebook"
    what.select_option("command")
    words.fill("to the radio good morning")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-presses.png"))
    page.click("#dialog >> text=Save")
    until(lambda: "Pendant button saved" in page.locator("#say").inner_text(), "presses saved")
    page.evaluate("presses()")
    until(lambda: words.is_visible() and words.input_value() == "to the radio good morning", "kept")
    page.click("#dialog >> text=Cancel")
    page.click("#logShut")
    assert not page.locator("#logPanel").is_visible()


def deleting(page):
    """Delete with the mouse over the list: one entry, then several chosen with Shift."""
    rows, dialog = page.locator("#rows .row"), page.locator("#dialog")
    names = lambda: [t.strip() for t in page.locator("#rows .row .t").all_inner_texts()]
    keep = names()
    for title in ("Gone 1", "Gone 2", "Gone 3"):
        page.evaluate("""async t => {const p = await api('/notebook/pages', {title: t, page: '<p>x</p>'}); await api('/notebook/arrange', {ids: [p.id], day}); await load();}""", title)
    until(lambda: rows.filter(has_text="Gone").count() == 3, "three to delete")
    gone = rows.filter(has_text="Gone")
    # Typing in a page with the mouse elsewhere, Delete stays an ordinary key.
    gone.first.click()
    page.locator("#doc .body").first.click()
    page.keyboard.press("Delete")
    assert not dialog.is_visible()
    gone.first.hover()  # back over the list, though the cursor is still in the page
    page.keyboard.press("Delete")
    until(dialog.is_visible, "asked")
    assert page.locator("#dialogTitle").inner_text() == "Delete this note?"
    page.click("#dialog >> text=Cancel")
    until(lambda: not page.locator("#dialogTitle").is_visible(), "cancelled")
    assert gone.count() == 3
    order = [k for k, t in enumerate(names()) if t.startswith("Gone")]
    assert order == list(range(order[0], order[0] + 3)), names()
    gone.first.click()
    gone.last.click(modifiers=["Shift"])
    page.keyboard.press("Delete")
    until(dialog.is_visible, "asked for all")
    assert page.locator("#dialogTitle").inner_text() == "Delete 3 notes?"
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-delete.png"))
    page.keyboard.press("Enter")
    until(lambda: not dialog.is_visible() and names() == keep, "deleted for good")
    until(lambda: "Deleted 3 notes" in page.locator("#say").inner_text(), "said so")
    assert page.evaluate("async () => (await api('/notebook/pages?q=Gone')).items.length + (await api('/notebook/pages?view=removed&q=Gone')).items.length") == 0


def tag_icons(page, folder, shots):
    """Type a tag, paste a video on it, choose the crop, and see it on what was said."""
    clips = {}
    for name, more in (("wide.mp4", ["-pix_fmt", "yuv420p"]), ("small.gif", [])):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=2", *more, str(folder / name)], check=True)
        clips[name] = base64.b64encode((folder / name).read_bytes()).decode()

    def paste(selector, name, kind, how="paste"):
        page.locator(selector).evaluate("""(n, [b, name, kind, how]) => {const d = new DataTransfer();
          d.items.add(new File([Uint8Array.from(atob(b), c => c.charCodeAt(0))], name, {type: kind}));
          n.dispatchEvent(how === 'drop' ? new DragEvent('drop', {dataTransfer: d, bubbles: true, cancelable: true})
            : new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true}));}""", [clips[name], name, kind, how])
    row = page.locator("#rows .row", has_text="for both of them")
    row.click()
    page.locator("#doc .tags").fill("later, Robot Fight")
    paste("#doc .tags", "small.gif", "image/gif", "drop")  # straight onto the tag box
    page.locator("#dialog .stage canvas").wait_for()
    assert page.locator("#dialogTitle").inner_text() == "Icon for Robot Fight"
    page.keyboard.press("Escape")
    until(lambda: not page.locator("#dialogTitle").count(), "closed")
    paste("#doc .tags", "wide.mp4", "video/mp4")
    page.locator("#dialog .stage video").wait_for()
    assert page.locator("#dialogTitle").inner_text() == "Icon for Robot Fight"
    until(lambda: page.locator("#dialog button.primary").is_enabled(), "video shown")
    box = page.locator("#dialog .stage").bounding_box()
    left = lambda: page.locator("#dialog .stage video").evaluate("n => n.offsetLeft")
    before = left()
    page.mouse.move(box["x"] + 140, box["y"] + 140)
    page.mouse.wheel(0, -300)
    page.mouse.down()
    page.mouse.move(box["x"] + 80, box["y"] + 120, steps=4)
    page.mouse.up()
    assert left() != before

    def trimmed(nudge):
        """Drag both ends of the bar and bounce; the playhead must stay between them and turn round."""
        bar = page.locator("#dialog .trimbar").bounding_box()
        for grip, at in ((0, .25), (1, .6)):
            handle = page.locator("#dialog .trimgrip").nth(grip).bounding_box()
            page.mouse.move(handle["x"] + 7, handle["y"] + 10)
            page.mouse.down()
            page.mouse.move(bar["x"] + bar["width"] * at, handle["y"] + 10, steps=5)
            page.mouse.up()
        page.click("#dialog >> text=Bounce")
        ends = [float(page.locator("#dialog .trimgrip").nth(n).get_attribute("aria-valuenow")) for n in (0, 1)]
        assert abs(ends[0] - .5) < .06 and abs(ends[1] - 1.2) < .06, ends
        page.wait_for_timeout(400)
        seen = page.evaluate("""async () => {const out = [], h = document.querySelector('.trimhead');
          for (let k = 0; k < 40; k++) {out.push(parseFloat(h.style.left) / 100 * 2); await new Promise(r => setTimeout(r, 50));} return out;}""")
        assert min(seen) > ends[0] - .2 and max(seen) < ends[1] + .2, seen
        steps = [y - x for x, y in zip(seen, seen[1:])]
        assert any(s > .01 for s in steps) and any(s < -.01 for s in steps), seen
        if shots:
            page.screenshot(path=shots[0].replace(".png", nudge))
    trimmed("-crop.png")
    paste("#dialog .stage", "small.gif", "image/gif")  # swap it before saving
    page.locator("#dialog .stage canvas").wait_for()
    trimmed("-gif.png")
    paste("#dialog .stage", "wide.mp4", "video/mp4")
    page.locator("#dialog .stage video").wait_for()
    until(lambda: page.locator("#dialog button.primary").is_enabled(), "video back")
    trimmed("-crop2.png")
    page.click("#dialog button.primary")
    until(lambda: not page.locator("#dialog").is_visible(), "icon saved", 20)
    until(lambda: page.locator("#doc .chip img").count() == 1 and page.locator("#doc .chip.none").count() == 1, "chips")
    until(lambda: row.locator("img[title='Robot Fight']").count() == 1, "row icon")
    assert row.locator("img").evaluate("n => n.naturalWidth") == 96
    page.locator("#doc .chip", has_text="Robot Fight").click()  # change it later
    page.locator("#dialog .stage video").wait_for()
    until(lambda: page.locator("#dialog .trimgrip").first.get_attribute("aria-valuenow") not in (None, "0.00"), "in point kept")
    assert page.locator("#dialog >> text=Bounce").get_attribute("aria-pressed") == "true"
    page.keyboard.press("Escape")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-tags.png"))


def pendant_screen(page, folder, shots):
    """Drop a video on a moment: it becomes characters, exactly as the pendant will show them."""
    page.click('#tabs >> text="Pendant"')
    page.click("#screens")
    cards = page.locator("#dialog .screen")
    until(lambda: cards.count() == 10, "ten moments")
    lit = "n => {const d = n.getContext('2d').getImageData(0, 0, 88, 48).data; let k = 0; for (let i = 0; i < d.length; i += 4) k += d[i] > 100; return k;}"
    until(lambda: cards.nth(1).locator("canvas").evaluate(lit) > 200, "the pendant's own animation")
    if shots:
        page.wait_for_timeout(1200)
        page.screenshot(path=shots[0].replace(".png", "-screens.png"))
    cards.nth(3).hover()
    for name, kind, tag in (("wide.mp4", "video/mp4", "video"), ("small.gif", "image/gif", "canvas")):
        page.evaluate("""([b, name, kind]) => {const d = new DataTransfer();
          d.items.add(new File([Uint8Array.from(atob(b), c => c.charCodeAt(0))], name, {type: kind}));
          document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true}));}""",
                      [base64.b64encode((folder / name).read_bytes()).decode(), name, kind])
        page.locator("#dialog .stage.flat " + tag).wait_for()
    assert page.locator("#dialogTitle").inner_text() == "Animation for Typed"
    out = page.locator("#dialog .oled")
    drawn = {}
    for look in ("dots", "large", "small"):
        page.get_by_label("Drawn with").select_option(look)
        page.wait_for_timeout(300)
        drawn[look] = out.evaluate(lit)
        if shots:
            page.screenshot(path=shots[0].replace(".png", f"-anim-{look}.png"))
    assert all(200 < n < 4000 for n in drawn.values()) and len(set(drawn.values())) == 3, drawn
    page.click("#dialog >> text=Bounce")
    page.click("#dialog >> text=Send to pendant")
    until(lambda: cards.count() == 10 and "small" in cards.nth(3).inner_text() or "Waiting" in cards.nth(3).inner_text(), "saved", 20)
    kept = page.evaluate("""async () => {const s = (await api('/notebook/screen')).slots[3].custom, f = bytes((await api('/notebook/screen/typed/frames')).frames); return [s.name, s.count, s.step, f.length];}""")
    assert kept[0] == "small" and kept[3] == kept[1] * 528 and 30 <= kept[1] <= 40 and kept[2] == 100, kept
    cards.nth(3).get_by_role("button", name="Use original").click()
    until(lambda: cards.nth(3).get_by_role("button", name="Change").count() == 1, "original again")
    page.get_by_label("Idle animation").select_option("30")
    until(lambda: page.evaluate("async () => (await api('/notebook/screen')).every") == 30, "interval kept")
    page.click("#dialog >> text=Close")
    page.click("#watch")
    page.get_by_label("Your own words").fill("remind me\n  shopping   list\n")
    page.get_by_label("Voice commands").uncheck()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-watch.png"))
    page.locator("#dialog").get_by_role("button", name="Save", exact=True).click()
    got = lambda: page.evaluate("async () => {const w = await api('/notebook/watch'); return [w.words, w.commands, w.ideas, w.active];}")
    until(lambda: got() == [["remind me", "shopping list"], False, True, False], "watch mode kept")
    page.click('#tabs >> text="Home"')


def words_and_devices(page, app):
    """Correct a word with the right mouse button, dictate through the devices, and delete with the trash can."""
    store, say, rows = app.state.store, page.locator("#say"), page.locator("#rows .row")

    def heard(key, text):
        store.save_capture(key, "nabu", [(key, text)], complete=True, started_at=time.time())
    heard("nabu_w1", "So the TelSkel page shows errors")
    heard("nabu_w2", "And telskel needs a new button")
    page.evaluate("load()")
    rows.filter(has_text="So the TelSkel").click()
    spot = page.evaluate("""() => {const n = document.createTreeWalker($('doc').querySelector('.body'), 4).nextNode(), r = document.createRange();
        r.setStart(n, 9); r.setEnd(n, 11); const b = r.getBoundingClientRect(); return [b.x, b.y + b.height / 2];}""")
    page.mouse.click(*spot, button="right")
    until(lambda: page.locator("#menu").is_visible(), "the page's menu")
    first = page.locator("#menu button").first
    assert "TelSkel" in first.inner_text(), first.inner_text()
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-wordmenu.png"))
    first.click()
    box = page.locator("#dialog")
    until(lambda: "2 pages" in box.inner_text(), "counted")
    box.locator("input").nth(1).fill("Tailscale")
    assert box.locator("select").first.input_value() == "tailscale"
    box.locator("input").nth(2).fill("Private network that links my computers")
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-correct.png"))
    box.locator("button.primary").click()
    until(lambda: "corrected" in say.inner_text(), "corrected")
    assert "Tailscale" in page.locator("#doc .body").inner_text() and page.locator("#doc .meta img[alt=Tailscale]").count() == 1
    assert rows.filter(has_text="And Tailscale needs").count() == 1
    # The line under the title stays one line, however little room there is.
    versions = page.locator("#doc .meta [aria-label=Versions]")
    assert versions.inner_text().strip() == "" and versions.locator("svg").count() == 1
    for wide in (1400, 1150, 950, 800):
        page.set_viewport_size({"width": wide, "height": 860})
        page.wait_for_timeout(150)
        row = page.evaluate("""() => { const m = document.querySelector('#doc .meta'), r = m.getBoundingClientRect(), all = [...m.children].map(n => n.getBoundingClientRect()).filter(b => b.width);
            return {height: r.height, mid: Math.max(...all.map(b => Math.abs((b.top + b.bottom) / 2 - (r.top + r.bottom) / 2))), over: (m.dataset.fit === "3" ? m.querySelector(".past").getBoundingClientRect().right : Math.max(...all.map(b => b.right))) - r.right, fit: m.dataset.fit}; }""")
        assert row["height"] < 32 and row["mid"] < 2 and row["over"] < 1, (wide, row)
    page.set_viewport_size({"width": 1400, "height": 860})
    # Dictate: what a connected device hears lands at the cursor, once.
    page.route("**/notebook/devices", lambda r: r.fulfill(json={"items": [
        {"id": d, "name": n, "state": s, "summary": "", "facts": [], "actions": []} for d, n, s in
        (("pendant", "Pendant", "on"), ("nabu", "Nabu", "on"), ("pinevoice", "PineVoice", "off"))]}))
    asked = []
    page.route("**/notebook/pendant/record/*", lambda r: (asked.append(r.request.url.rsplit("/", 1)[-1]), r.fulfill(json={"ok": True})))
    doing = {"step": "listening"}
    page.route("**/notebook/casual", lambda r: r.fulfill(json={"on": False, "page": None, "title": None, "words": 0, "last": 0, "show": 0, "doing": {
        "pendant": {"step": doing["step"], "age": .5, "left": None}, "nabu": {"step": None, "age": 999}}}))
    page.locator("#micTop").click()  # the microphone in the middle starts the pendant, too
    until(lambda: page.locator(".hearing").is_visible(), "listening")
    until(lambda: asked == ["start"] and "recording" in page.locator(".hearing").inner_text(), "the pendant recording")
    assert page.locator("#micTop").get_attribute("aria-pressed") == "true"
    assert "Nabu" in page.locator(".hearing").inner_text() and "PineVoice" not in page.locator(".hearing").inner_text()
    heard("nabu_w3", "This came from the speaker.")
    body = page.locator("#doc .body")
    until(lambda: "errors This came from the speaker." in body.inner_text(), "the speaker's words")
    assert rows.filter(has_text="This came from the speaker").count() == 0, "words for the page show up in the list"
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-hearing.png"))
    page.wait_for_timeout(2500)
    assert body.inner_text().count("This came from the speaker.") == 1
    # They are part of the page: no entry in the list, but still found by searching.
    page.evaluate("load()")
    page.wait_for_timeout(400)
    assert rows.filter(has_text="This came from the speaker").count() == 0
    found = page.evaluate("async () => [(await api('/notebook/pages?q=came+from+the+speaker')).total, (await api('/notebook/pages')).items.filter(i => i.text.startsWith('This came from')).length]")
    assert found[0] >= 1 and found[1] == 0, found
    page.locator("#doc .tags").focus()  # a field takes the words when the cursor is in it
    heard("nabu_w4", "Shelf plans.")
    until(lambda: page.locator("#doc .tags").input_value().endswith("Shelf plans."), "words in a field")
    page.locator("#doc .tags").fill("")
    page.locator(".hearing button", has_text="Stop").click()
    until(lambda: asked == ["start", "stop"], "the pendant stopped")
    assert page.locator(".hearing").count() == 0 and page.locator("#dictate").get_attribute("aria-pressed") == "false"
    # When the pendant stops by its own button or a pause, the note goes away by itself, and is not sent a stop.
    page.locator("#micTop").click()
    until(lambda: page.locator(".hearing").is_visible() and asked == ["start", "stop", "start"] and "speak now" in page.locator(".hearing").inner_text(), "recording again")
    doing["step"] = "pause"
    until(lambda: "Keep talking" in page.locator(".hearing").inner_text(), "the pause is told")
    doing["step"] = "transcribing"
    until(lambda: page.locator("#micTop").get_attribute("aria-pressed") == "false", "dictation is over at once")
    page.wait_for_timeout(2700)
    assert page.locator(".hearing").count() == 0 and asked == ["start", "stop", "start"]
    page.unroute("**/notebook/casual")
    until(lambda: page.evaluate("!drafts.size"), "saved")
    # The trash can on a row deletes just that entry, after asking.
    page.evaluate("load()")
    row = rows.filter(has_text="And Tailscale needs")
    row.hover()
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-trash.png"))
    row.locator(".do.trash").click()
    until(box.is_visible, "asked first")
    assert "And Tailscale needs" in box.inner_text() and "So the" not in box.inner_text()
    page.keyboard.press("Enter")
    until(lambda: row.count() == 0, "deleted")
    assert rows.filter(has_text="So the Tailscale").count() == 1


def sections(page, shots):
    """The list in sections, every way it can be sorted, with and without headings."""
    def choose(name):
        page.click("#sortBy")
        page.get_by_role("menuitem", name=name, exact=True).click()
    heads = lambda kind="": [" ".join(t.split()) for t in page.locator("#rows .group" + kind).all_inner_texts()]
    names = lambda: page.locator("#rows .row .t").all_inner_texts()
    choose("By hour")
    until(lambda: len(heads(".date")) == 2, "two days")
    assert any("PM" in h and "\u2013" in h for h in heads(".hour")), heads()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-hours.png"))
    newest = names()
    hours = len(heads(".hour"))
    choose("Every 15 minutes")
    until(lambda: len(heads(".hour")) > hours, "finer sections")
    assert names() == newest
    choose("Oldest first")
    until(lambda: names() == newest[::-1], "oldest first")
    choose("Alphabetical")
    until(lambda: names() == sorted(newest, key=str.lower), "A to Z")
    choose("Z to A")
    until(lambda: names() == sorted(newest, key=str.lower)[::-1], "Z to A")
    for name in ("By PC used", "By application", "By command", "By length", "By day"):
        choose(name)
        until(lambda: name in page.locator("#sortBy").get_attribute("title") and heads() and sorted(names()) == sorted(newest), name)
    # A click on a section's name chooses what comes first, and that is remembered.
    choose("By project")
    until(lambda: page.locator("#rows .group.pick").count() >= 1, "sections by project")
    choose("By application")
    until(lambda: "By application" in page.locator("#sortBy").get_attribute("title") and len(heads(".pick")) >= 1 and "No project" not in heads(".pick"), "sections to choose from")
    last = page.locator("#rows .pick .t").last.inner_text()
    page.locator("#rows .pick").first.click()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-first.png"))
    assert page.locator("#menu [role=menuitem]").count() == len(heads(".pick")) + 1
    page.locator("#menu [role=menuitem]").filter(has_text=last).first.click()
    until(lambda: page.locator("#rows .pick .t").first.inner_text() == last, "the chosen one first")
    assert sorted(names()) == sorted(newest)
    choose("By day")
    choose("Section headings")
    until(lambda: heads() == [] and len(names()) == 6, "headings off")
    choose("Section headings")
    choose("By hour")
    # The wheel over the calendar sheet goes from day to day.
    until(lambda: len(heads(".date")) == 2, "two days again")
    top = lambda: page.evaluate("""() => { const r = document.getElementById('rows').getBoundingClientRect();
        return document.elementFromPoint(r.left + 80, r.top + 24).closest('.date')?.dataset.day; }""")
    days = page.evaluate("[...document.querySelectorAll('#rows .date')].map(h => h.dataset.day)")
    page.locator("#rows .leaf").first.hover()
    assert top() == days[0]
    page.mouse.wheel(0, 100)
    until(lambda: top() == days[1], "the next day")
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(150)
    assert top() == days[1], "stays on the last day"
    page.mouse.wheel(0, -100)
    until(lambda: top() == days[0], "back a day")


def rebuild(page, shots):
    """F5: cubes and a terminal with what really happens, then the same place in the new window."""
    lines, box = page.locator("#rebuildLines"), page.locator("#rebuild")
    page.locator("#rows .row").nth(2).click()
    title = page.locator("#doc .title").input_value()
    page.locator("#doc .body").click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" and one more thing")
    polls, steps = [], ["Asked Spark to renew itself", "PineSpeak on Spark was restarted", "PineLink was replaced and is running"]

    def everything(route):
        """PineLink's side: it goes away for a moment, because it is replaced as well."""
        if route.request.method == "GET":
            polls.append(1)
        if len(polls) in (2, 3):
            return route.abort()
        n = min(3, len(polls))
        route.fulfill(json={"at": time.time(), "lines": [{"text": t, "kind": "good"} for t in steps[:n]], "done": n == 3, "ok": n == 3})
    page.route("**/local/rebuild", everything)
    page.evaluate("window.old = true")
    page.keyboard.press("F5")
    until(lambda: "Taking the window apart" in lines.inner_text(), "taken apart into cubes")
    if shots:
        for n in range(3):
            page.screenshot(path=shots[0].replace(".png", f"-fall{n}.png"))
    until(lambda: page.evaluate("!window.old"), "a new window")
    until(lambda: "The new window is running" in lines.inner_text(), "the terminal is still there")
    if shots:
        until(lambda: "cubes together" in lines.inner_text(), "coming together")
        for n in range(6):
            page.wait_for_timeout(150)
            page.screenshot(path=shots[0].replace(".png", f"-rise{n}.png"))
    said = lines.text_content()
    for part in ("Saved what you were writing", *steps, "Fetched the window", "Build ", "Spark answered", "Starting the new window"):
        assert part in said, said
    until(lambda: not box.is_visible(), "all in place")
    assert "cubes together" in lines.text_content() and "Ready in" in lines.text_content(), lines.text_content()
    assert page.locator("#doc .title").input_value()[:20] == title[:20] and "and one more thing" in page.locator("#doc .body").inner_text()
    # Nothing is touched while something is being dictated.
    page.unroute("**/local/rebuild")
    page.route("**/local/rebuild", lambda r: r.fulfill(status=409, json={"detail": "You are still dictating. Press F5 again after that"}))
    page.evaluate("window.old = true")
    page.keyboard.press("F5")
    until(lambda: "still dictating" in (lines.text_content() or ""), "it says why")
    page.keyboard.press("Escape")
    until(lambda: not box.is_visible(), "put back")
    assert page.evaluate("window.old")
    page.unroute("**/local/rebuild")
    # When the window cannot be fetched, the one that is open stays. An older PineLink renews only the window.
    page.route("**/local/rebuild", lambda r: r.fulfill(status=404, json={"detail": "Not found"}))
    page.route("**/notebook", lambda r: r.fulfill(status=502, body="no"))
    page.evaluate("window.old = true")
    page.keyboard.press("F5")
    until(lambda: "answered 502" in (lines.text_content() or ""), "it says why")
    assert "still an older one" in lines.text_content()
    page.keyboard.press("Escape")
    until(lambda: not box.is_visible(), "put back")
    assert page.evaluate("window.old") and page.locator("#doc .title").input_value()[:20] == title[:20]
    page.unroute("**/notebook")


def insertion_lines(page, shots):
    """Drag media over a page: lines show where it can go, and it lands there."""
    said, body = page.locator("#say"), page.locator("#doc .body").first
    page.keyboard.press("Escape")
    page.locator('#side >> text="All requests"').click()
    page.locator("#add").click()
    until(lambda: page.locator("#doc .title").input_value() == "Untitled page", "a new page")
    body.click()
    page.keyboard.press("Control+A")
    words = "First sentence here. " + "Second one goes on for quite a while so that the paragraph is several lines tall, as spoken requests are. " * 5
    page.evaluate("(w) => { const b = document.querySelector('#doc .body'); b.innerHTML = '<p>' + w.trim() + '</p><p>Last words</p>'; b.dispatchEvent(new Event('input')); }", words)
    until(lambda: "Saved" in page.locator("#saved").inner_text(), "Saved")
    page.evaluate("""async () => {
      const c = document.createElement('canvas'); c.width = 320; c.height = 180; const g = c.getContext('2d'); g.fillStyle = '#c33'; g.fillRect(0, 0, 320, 180);
      const png = await new Promise(d => c.toBlob(d, 'image/png'));
      const rec = new MediaRecorder(c.captureStream(20), {mimeType: 'video/webm'}), parts = []; rec.ondataavailable = e => parts.push(e.data);
      const over = new Promise(d => rec.onstop = d); rec.start(); for (let k = 0; k < 12; k++) { g.fillStyle = k % 2 ? '#3c3' : '#33c'; g.fillRect(0, 0, 320, 180); await new Promise(d => setTimeout(d, 50)); } rec.stop(); await over;
      window.kept = {'red.png': png, 'film.webm': new Blob(parts, {type: 'video/webm'}), 'song.zip': new Blob(['zip'])};
      window.drag = (what, x, y, name) => { const d = new DataTransfer(); d.items.add(new File([kept[name]], name, {type: kept[name].type}));
        document.elementFromPoint(x, y).dispatchEvent(new DragEvent(what, {dataTransfer: d, clientX: x, clientY: y, bubbles: true, cancelable: true})); };
    }""")
    place = lambda n: body.locator("> *").nth(n).bounding_box()
    on, lines = page.locator("#slots .slot.on"), page.locator("#slots .slot")
    over = lambda x, y, name="red.png": page.evaluate("([x, y, n]) => drag('dragover', x, y, n)", [x, y, name])

    def drop(x, y, name):
        over(x, y, name)
        page.evaluate("([x, y, n]) => drag('drop', x, y, n)", [x, y, name])
        assert lines.count() == 0
        until(lambda: body.locator(f'img[alt="{name}"][data-file]').count() == 1, name + " in the text and kept")
        until(lambda: "Saved" in page.locator("#saved").inner_text(), "Saved")
    kinds = lambda: body.evaluate("b => [...b.children].map(n => n.querySelector('img')?.alt || n.textContent.trim().slice(0, 14))")
    first, last = place(0), place(1)
    x, view = first["x"] + 200, page.locator("#page").bounding_box()
    over(x, first["y"] - 5)
    assert lines.count() == 4 and on.inner_text() == "Above this entry", (lines.count(), on.inner_text())
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-lines.png"))
    over(x, last["y"] + last["height"] + 6)
    assert on.inner_text() == "Below this entry"
    over(x, (first["y"] + first["height"] + last["y"]) / 2)
    assert on.inner_text() == "Between these paragraphs"
    over(x, view["y"] + view["height"] - 20)
    assert on.inner_text() == "New paragraph further down"
    over(x, first["y"] + first["height"] / 2)
    assert on.inner_text() == "Between these sentences"
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-split.png"))
    until(lambda: lines.count() == 0, "the lines go when the drag leaves")
    # Further down: a line of space first. Above: before the words. No cards for what is in the text.
    drop(x, view["y"] + view["height"] - 20, "song.zip")
    assert kinds() == ["First sentence", "Last words", "", "song.zip", ""], kinds()
    drop(x, place(0)["y"] - 5, "red.png")
    assert kinds()[:2] == ["red.png", "First sentence"], kinds()
    until(lambda: page.locator("#doc .files").count() == 0, "no cards for them")
    whole = body.inner_text().split()
    long = place(1)
    drop(x, long["y"] + long["height"] / 2, "film.webm")
    assert kinds()[1:4] == ["First sentence", "film.webm", "Second one goe"] and body.inner_text().split() == whole, kinds()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-media.png"))
    # It is kept, and the film plays when clicked.
    until(lambda: "Saved" in page.locator("#saved").inner_text(), "Saved")
    page.reload()
    page.locator("#rows .row", has_text="Untitled page").first.click()
    assert kinds()[:4] == ["red.png", "First sentence", "film.webm", "Second one goe"]
    body.locator('img[alt="film.webm"]').click()
    until(lambda: page.locator("#dialog video").evaluate("v => v.videoWidth") == 320, "the film opens")
    page.click('#dialog >> text="Take out of the text"')
    until(lambda: page.locator("#doc .files .file", has_text="film.webm").count() == 1, "its card is back")
    page.click("#undo")
    until(lambda: "film.webm" in kinds() and page.locator("#doc .files").count() == 0, "undone")
    # A picture in the text moves; it is not added again.
    end = body.locator("> *").last.bounding_box()
    page.evaluate("""([x, y]) => { const n = document.querySelector('#doc .body img[alt="red.png"]'), d = new DataTransfer(), o = {dataTransfer: d, clientX: x, clientY: y, bubbles: true, cancelable: true};
      n.dispatchEvent(new DragEvent('dragstart', o)); const at = document.querySelector('#page'); at.dispatchEvent(new DragEvent('dragover', o)); at.dispatchEvent(new DragEvent('drop', o)); n.dispatchEvent(new DragEvent('dragend', o)); }""",
                  [x, min(end["y"] + end["height"] + 6, view["y"] + view["height"] - 60)])
    until(lambda: kinds()[0] == "First sentence" and kinds().count("red.png") == 1, "moved")
    # Deleting the file takes its picture out of the text.
    body.locator('img[alt="song.zip"]').click()
    page.locator("#dialog").get_by_label("Delete this file").click()
    page.click("#dialog >> text=Delete >> nth=-1")
    until(lambda: "song.zip" not in kinds(), "deleted")
    assert not said.is_visible() or "bad" not in (said.get_attribute("class") or ""), said.inner_text()


def transitions(page, app, shots):
    """The widget that shows when a page was made, its tab and the engine that edits it."""
    page.set_viewport_size({"width": 1630, "height": 900})
    page.evaluate("document.querySelector('.sidehead .only').click()")
    page.locator("#rows .row").nth(4).click()  # said at noon
    shown = page.locator("#doc .when")
    until(lambda: shown.count() == 1, "the widget")
    moving = lambda: page.evaluate("document.querySelector('#doc .when').moves.some(a => a.playState === 'running')")
    assert moving()
    if shots:
        for k in range(1, 9):
            page.evaluate("t => { for (const a of document.querySelector('#doc .when').moves) { a.pause(); a.currentTime = t; } }", k * 380)
            page.locator("#page").screenshot(path=shots[0].replace(".png", f"-when{k}.png"))
        page.evaluate("document.querySelector('#doc .when').moves.forEach(a => a.play())")
    until(lambda: not moving(), "at rest")
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-when.png"))
    # In the middle of the space beside the words, which moved over for it and kept their width.
    box = page.evaluate("""() => { const r = s => document.querySelector(s).getBoundingClientRect(), p = r('#page'), w = r('#doc .when .in'), d = r('#doc .sec');
        return {before: w.left - p.left, after: d.left - w.right, wide: w.width, text: d.width, beside: d.left - p.left, usual: (document.querySelector('#page').clientWidth - 900) / 2, top: w.top - d.top}; }""")
    assert abs(box["before"] - box["after"]) < 3 and box["before"] >= 26, box
    assert 254 < box["wide"] < 262 and box["text"] > 895 and box["beside"] > box["usual"] + 20, box
    words = shown.get_attribute("aria-label")
    assert "12:00:00" in words and "PM" in words, words
    # The icons of what it is about come last, one after the other from the left.
    page.evaluate("save([...items.values()].find(i => i.text.startsWith('A lamp') || i.text.includes('A lamp')).id, {projects: products.slice(0, 3).map(p => p.id)}, true)")
    page.locator("#rows .row").nth(3).click()
    page.locator("#rows .row").nth(4).click()
    until(lambda: page.locator("#doc .when .wsigns > span").count() >= 3, "three icons")
    # The program that was spoken into stands first, and PineSpeak's own icon only once.
    first = page.evaluate("() => [['Blender', []], ['On the go', []], ['PineSpeak', ['pinespeak']]].map(([app, projects]) => clockFaces({...[...items.values()][0], app, projects, tags: [], idea: false, reminder: false}).map(n => n.title))")
    assert first[0][0] == "Spoken into Blender" and first[1][0] == "Said on the go" and first[2] == ["PineSpeak"], first
    where = page.evaluate("""() => { const n = document.querySelector('#doc .when'), all = [...n.querySelectorAll('.wsigns > span')], p = n.design.parts.icons, seen = [];
        for (const t of [p.start - 1, p.start + p.length * .4, p.start + p.length]) { for (const a of n.moves) { a.pause(); a.currentTime = t; }
            seen.push(all.map(s => [+getComputedStyle(s).opacity, s.getBoundingClientRect().left])); } return seen; }""")
    assert all(o == 0 for o, _ in where[0]) and where[1][0][0] > where[1][-1][0], where
    ends = [x for _, x in where[2]]
    assert ends == sorted(ends) and all(o == 1 for o, _ in where[2]) and len(set(ends)) == len(ends), where
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-signs.png"))
    # Saving or typing does not play it again, opening another page does.
    page.locator("#doc .body").click()
    page.keyboard.type("more ")
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")
    assert not moving()
    assert "12:00" not in page.evaluate("document.querySelector('#doc .body').innerText")
    page.click('#tabs >> text="Transition"')
    page.click("#ribbon >> text=This page")
    until(lambda: shown.count() == 0 and page.evaluate("document.querySelector('#page').style.paddingLeft") == "", "hidden here")
    page.locator("#rows .row").first.click()
    until(lambda: shown.count() == 1, "still on others")
    page.click("#ribbon >> text=Month")
    until(lambda: page.locator("#doc .when .wword.over").count() == 1, "the month")
    # A double-click on the widget opens the engine. The page's widget follows every change, and Cancel puts it back.
    shown.dblclick()
    page.locator(".engine .wstage .when").wait_for()
    seen = lambda: page.evaluate("getComputedStyle(document.querySelector('#doc .when')).color")
    old = seen()
    page.locator(".engine input[type=color]").evaluate("n => { n.value = '#ff0000'; n.dispatchEvent(new Event('input')); }")
    until(lambda: seen() == "rgb(255, 0, 0)", "changed on the page at once")
    assert page.evaluate("document.querySelector('#doc .when').getBoundingClientRect().right <= document.querySelector('.engine').getBoundingClientRect().left + 1"), "in view beside the engine"
    page.click(".engine >> text=Cancel")
    until(lambda: seen() == old, "put back")
    # The engine: fonts, movement and the timeline.
    page.click("#engine")
    stage = page.locator(".engine .wstage .when")
    stage.wait_for()
    assert page.locator(".engine .wlane").count() == 9
    page.select_option(".engine .sets select >> nth=0", "flip")
    until(lambda: page.locator(".engine .wstage .faces").count() > 5, "cards")
    clip = page.locator(".engine .wclip").nth(3)
    b = clip.bounding_box()
    page.mouse.move(b["x"] + 5, b["y"] + 8)
    page.mouse.down()
    page.mouse.move(b["x"] + 85, b["y"] + 8, steps=4)
    page.mouse.up()
    page.click(".engine .sets button >> nth=0")
    page.fill("dialog #pop input", "kitchen")
    page.locator("dialog #pop .row", has_text="Kitchen").click()
    until(lambda: "Kitchen" in page.locator(".engine .sets button").nth(0).inner_text(), "another font")
    # The widget starts level with the capital letters of the title.
    level = page.evaluate("(() => { const t = document.querySelector('#doc .title'), w = document.querySelector('#doc .when .in'); return w.getBoundingClientRect().top - t.getBoundingClientRect().top; })()")
    assert 5 < level < 20, level
    # Every row has the same space to the next, whatever the fonts: measured on the letters' own boxes.
    gaps = page.evaluate("""() => { const r = [...document.querySelector('.engine .wstage .when .in').children].map(n => n.getBoundingClientRect()); return r.slice(1).map((q, k) => q.top - r[k].bottom); }""")
    assert len(gaps) == 5 and max(gaps) - min(gaps) < .6 and 7 < gaps[0] < 16, gaps
    # Below the icons: how long it was spoken and how many words, each with its name under it.
    counts = page.evaluate("""() => [...document.querySelectorAll('.engine .wstage .wcount')].map(b => { const r = q => b.querySelector(q).getBoundingClientRect(); return {title: b.title, below: r('.wword').top >= r('.wnum').bottom - 1, right: b.getBoundingClientRect().right}; })""")
    edge = page.evaluate("document.querySelector('.engine .wstage .when').getBoundingClientRect().right")
    assert [c["title"] for c in counts] == ["0:17 time spoken", "6 words spoken"] and all(c["below"] and c["right"] <= edge + 1 for c in counts), (counts, edge)
    assert page.locator("#doc .wcount").count() == 1  # typed or silent pages have no time spoken
    # A part of the picture is clicked, then moved with the arrow keys, the arrows around it, or by dragging.
    page.locator(".engine .run input").evaluate("n => { n.value = n.max; n.dispatchEvent(new Event('input')); }")
    month, spot = page.locator(".engine .wstage .wword.over"), lambda: page.evaluate("(() => { const r = q => document.querySelector(q).getBoundingClientRect(); return [r('.engine .wstage .wword.over').top - r('.engine .wstage .clock').top, r('.engine .wstage .wword.over').left - r('.engine .wstage .clock').left]; })()")
    m = month.bounding_box()
    page.mouse.click(m["x"] + m["width"] / 2, m["y"] + m["height"] / 2)
    until(lambda: page.locator(".engine .wpick button").count() == 4, "a frame with arrows")
    start = spot()
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    until(lambda: abs(spot()[0] - start[0] + 2) < .6 and abs(spot()[1] - start[1]) < .6, "up by two")
    page.locator(".engine .wpick button[title*='Move right']").click()
    until(lambda: abs(spot()[1] - start[1] - 1) < .6, "right by one")
    page.keyboard.press("Shift+ArrowLeft")
    until(lambda: abs(spot()[1] - start[1] + 9) < .8, "left by ten")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-pickpart.png"))
    m = month.bounding_box()
    page.mouse.move(m["x"] + m["width"] / 2, m["y"] + m["height"] / 2)
    page.mouse.down()
    page.mouse.move(m["x"] + m["width"] / 2 + 30, m["y"] + m["height"] / 2, steps=5)
    page.mouse.up()
    until(lambda: abs(spot()[1] - start[1] - 21) < 1.5, "dragged")
    moved = page.evaluate("parseFloat(document.querySelector('#doc .when .wword.over').style.translate)")
    assert moved > 5, ("the page's own follows", moved)
    page.click(".engine .wtold >> text=Put back")
    until(lambda: abs(spot()[1] - start[1]) < .6 and abs(spot()[0] - start[0]) < .6, "put back")
    page.keyboard.press("Shift+ArrowUp")
    page.keyboard.press("Escape")
    until(lambda: page.locator(".engine .wpick").count() == 0, "let go")
    assert page.locator("#dialog[open]").count() == 1
    # Shift picks several, an arrow is dragged along its line only, and what is in the way goes above or below.
    page.click(".engine .wtold >> text=Put everything back")
    part = {"month": ".wword.over", "time": ".clock", "line": ".wbar", "day": ".in > .wword:not(.over)", "spoken": ".wcount >> nth=0", "words": ".wcount >> nth=1"}
    where = lambda name: page.locator(".engine .wstage .when " + part[name]).bounding_box()  # noqa: E731
    apart = lambda p, q: p["y"] + p["height"] <= q["y"] + 1 or q["y"] + q["height"] <= p["y"] + 1 or p["x"] + p["width"] <= q["x"] + 1 or q["x"] + q["width"] <= p["x"] + 1  # noqa: E731
    middle = lambda b: (b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)  # noqa: E731

    def press(name, **how):
        page.locator(".engine .wstage .when " + part[name]).click(position={k: v / 2 for k, v in {"x": where(name)["width"], "y": where(name)["height"]}.items()}, force=True, **how)
    page.wait_for_timeout(200)
    rest = {k: where(k) for k in part}
    press("words")
    grip = page.locator(".engine .wpick button[title*='Move left']").bounding_box()
    page.mouse.move(*middle(grip))
    page.mouse.down()
    page.mouse.move(middle(grip)[0] - 40, middle(grip)[1] - 60, steps=4)
    page.wait_for_timeout(220)
    now = {k: where(k) for k in part}
    assert abs(now["words"]["x"] - rest["words"]["x"] + 40) < 2 and abs(now["words"]["y"] - rest["words"]["y"]) < 1, ("stays on its line", rest, now)
    page.mouse.move(middle(rest["spoken"])[0] - middle(rest["words"])[0] + middle(grip)[0], middle(grip)[1], steps=6)  # right on the time spoken
    page.wait_for_timeout(220)
    now = {k: where(k) for k in part}
    assert abs(now["words"]["y"] - rest["words"]["y"]) < 1 and all(apart(now["words"], now[k]) for k in part if k != "words"), now
    assert now["spoken"]["y"] > now["words"]["y"] and all(abs(now[k]["y"] - rest[k]["y"]) < 1 for k in ("month", "time", "line", "day")), ("only the one in the way, to where there is room", now)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-makeway.png"))
    page.mouse.move(*middle(grip), steps=6)  # away again: what made way is back
    page.wait_for_timeout(220)
    assert all(abs(where(k)["y"] - rest[k]["y"]) < 1.5 for k in part), "back in place"
    page.mouse.up()
    # The month taken down through the time and the line: they go above it, in their order.
    press("month")
    down = page.locator(".engine .wpick button[title*='Move down']").bounding_box()
    page.mouse.move(*middle(down))
    page.mouse.down()
    page.mouse.move(middle(down)[0] + 25, middle(down)[1] + middle(rest["day"])[1] - middle(rest["month"])[1] - 4, steps=10)
    page.mouse.up()
    page.wait_for_timeout(250)
    now = {k: where(k) for k in part}
    assert abs(now["month"]["x"] - now["time"]["x"]) < 1.5 and now["time"]["y"] < now["line"]["y"] < now["month"]["y"] < now["day"]["y"], now
    assert all(apart(now[p], now[q]) for p in part for q in part if p < q), now
    page.click(".engine .wtold >> text=Put everything back")
    until(lambda: abs(where("day")["y"] - where("time")["y"] - rest["day"]["y"] + rest["time"]["y"]) < 1.5, "all put back")
    # Lines show what it is level with, and it snaps to them; with Alt it does not.
    press("words")
    page.keyboard.press("Shift+ArrowDown")
    page.wait_for_timeout(100)
    grip = page.locator(".engine .wpick button[title*='Move up']").bounding_box()
    lines, off = page.locator(".engine .wguide"), lambda: where("words")["y"] - where("spoken")["y"]  # noqa: E731
    assert abs(off() - 10) < 1 and lines.count() == 0 or lines.first.bounding_box()["width"] < 2, off()
    page.mouse.move(*middle(grip))
    page.mouse.down()
    page.mouse.move(middle(grip)[0], middle(grip)[1] - 6, steps=3)  # four short of level
    assert abs(off()) < .6, ("snapped", off())
    flat = [b for b in (g.bounding_box() for g in lines.all()) if b["width"] > b["height"]]
    assert len(flat) == 2 and abs(flat[0]["y"] - where("words")["y"]) < 2.5 and all(b["x"] < where("spoken")["x"] and b["x"] + b["width"] > where("words")["x"] + where("words")["width"] for b in flat), flat
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-guides.png"))
    page.keyboard.down("Alt")
    page.mouse.move(middle(grip)[0], middle(grip)[1] - 7)
    assert abs(off() - 3) < 1, ("free with Alt", off())
    page.keyboard.up("Alt")
    page.mouse.move(middle(grip)[0], middle(grip)[1] - 8)
    page.mouse.up()
    until(lambda: abs(off()) < .6 and lines.count() == 0, "level, and the lines are gone")
    # Two at once: with the keys, and by taking hold of either.
    press("spoken")
    press("words", modifiers=["Shift"])
    until(lambda: page.locator(".engine .wpart").count() == 2 and "Time spoken, Words spoken" in page.locator(".engine .wtold").inner_text(), "two picked")
    was = [where("spoken"), where("words"), where("time")]
    page.keyboard.press("Shift+ArrowRight")
    until(lambda: all(abs((where(k)["x"] - where("time")["x"]) - (w["x"] - was[2]["x"]) - 10) < 1.2 for k, w in zip(("spoken", "words"), was)), "both by ten")
    at = middle(where("spoken"))
    page.mouse.move(*at)
    page.mouse.down()
    page.mouse.move(at[0] - 10, at[1], steps=4)
    page.mouse.up()
    until(lambda: all(abs((where(k)["x"] - where("time")["x"]) - (w["x"] - was[2]["x"])) < 1.5 for k, w in zip(("spoken", "words"), was)), "both back by dragging one")
    press("words", modifiers=["Shift"])
    until(lambda: page.locator(".engine .wpart").count() == 0 and page.locator(".engine .wpick").count() == 1, "one let go")
    page.keyboard.press("Escape")
    until(lambda: page.locator(".engine .wpick").count() == 0, "let go of all")
    press("month")
    page.keyboard.press("Shift+ArrowUp")
    page.keyboard.press("Escape")
    # The wheel over a field changes it: the next font, choice or size.
    def wheel(field, by):
        field.hover()
        page.mouse.wheel(0, by)
    face = page.locator(".engine .sets button").nth(1)
    names, seen = page.evaluate("[...BASIC.filter(n => !library.has(n.toLowerCase())), ...[...library.values()].map(f => f.family)]"), set()
    for _ in range(len(names) + 1):
        old = face.inner_text()
        seen.add(old)
        wheel(face, 100)
        until(lambda: face.inner_text() != old, "the next font")
        page.wait_for_timeout(60)
    until(lambda: "Spoiled" not in face.inner_text(), "damaged fonts passed over")
    assert len(seen) >= 6, seen
    now = face.inner_text()
    wheel(face, -100)
    until(lambda: face.inner_text() != now, "and back")
    choice = page.locator(".engine .sets select").nth(1)
    wheel(choice, 100)
    until(lambda: choice.input_value() == "snap", "the next choice")
    wheel(page.locator(".engine .sets input[type=range]").first, -100)
    until(lambda: page.locator(".engine .sets input[type=range]").first.input_value() == "105", "a little larger")
    # Letters of any font fit the clock: nothing is cut off above or below.
    for name in ("Georgia", "Segoe UI", "Consolas", "Kitchen 45"):
        fit = page.evaluate("""n => { const w = whenNode(Date.now() / 1000, {...structuredClone(WHEN), time_font: n, day_font: n}), s = document.querySelector('.engine .wstage'); s.append(w);
            whenFit(w, 300); const g = document.createRange(), h = parseFloat(getComputedStyle(w.row).height) / parseFloat(getComputedStyle(w.row).fontSize); w.remove(); return h; }""", name)
        assert .55 < fit < 1.1, (name, fit)
    page.locator(".engine .run input").evaluate("n => { n.value = 700; n.dispatchEvent(new Event('input')); }")
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-engine.png"))
    box = page.evaluate("[document.querySelector('.engine').scrollHeight - document.querySelector('.engine').clientHeight, innerHeight]")
    assert box[0] <= 0, box  # everything is in view, also the buttons
    page.click(".engine >> text=Save as default")
    until(lambda: page.locator("#dialog[open]").count() == 0, "engine closed")
    kept = page.evaluate("api('/notebook/transition').then(r => r.design)")
    assert kept["motion"] == "flip" and kept["parts"]["line"]["start"] > 1600 and kept["parts"]["month"]["on"] and kept["parts"]["month"]["y"] < -50 and "Kitchen" in kept["time_font"], kept
    assert page.locator("#pop").count() == 1 and page.evaluate("$('pop').parentElement === document.body")
    until(lambda: page.locator("#doc .when .faces").count() > 5, "used on the page")
    page.click("#ribbon >> text=Every page")
    until(lambda: shown.count() == 0, "off everywhere")
    page.click('#tabs >> text="Home"')


def draw_tab(page, app, shots):
    """Drawing on the page itself: every tool on the Draw tab, undo, and what is kept."""
    said, sheet = page.locator("#say"), page.locator("#page")
    pen = lambda kind: page.locator(f"#ribbon [data-pen={kind}]").first
    count = lambda: page.locator("#doc .ink > path:not(.picked)").count()
    page.locator("#rows .row").first.click()
    page.click('#tabs >> text="Draw"')
    body = page.locator("#doc .body").bounding_box()
    at = lambda x, y: (body["x"] + x, body["y"] + y)

    def stroke(*points, steps=6):
        page.mouse.move(*at(*points[0]))
        page.mouse.down()
        for p in points[1:]:
            page.mouse.move(*at(*p), steps=steps)
        page.mouse.up()
    kept = lambda: page.evaluate("[...document.querySelectorAll('#doc .sec')].map(s => (items.get(s.dataset.id).ink?.strokes || []).length)[0]")
    for n, kind in enumerate(("pen", "galaxy", "marker", "fountain", "brush")):
        pen(kind).click()
        stroke((20, 120 + 40 * n), (150, 150 + 40 * n), (320, 115 + 40 * n))
        until(lambda: count() == n + 1 == kept(), kind)
    # Saved on Spark, undone and redone one stroke at a time, and still there when the page is opened again.
    until(lambda: page.locator("#saved").inner_text() == "Saved", "ink saved")
    page.keyboard.press("Control+z")
    until(lambda: count() == 4, "one stroke undone")
    page.keyboard.press("Control+y")
    until(lambda: count() == 5, "and drawn again")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-draw.png"))
    pid = page.locator("#doc .sec").get_attribute("data-id")
    stored = page.evaluate("id => api(path(id)).then(i => i.ink.strokes.map(s => s.k))", pid)
    assert stored == ["pen", "galaxy", "marker", "fountain", "brush"], stored
    pen("eraser").click()
    stroke((150, 100), (150, 165))
    until(lambda: count() == 4, "erased")
    # A shape from the menu, and one drawn by hand that is made neat.
    page.click("#ribbon >> text=Shapes >> nth=0")
    page.get_by_role("menuitem", name="Rectangle").click()
    stroke((400, 60), (520, 140))
    until(lambda: count() == 5, "a rectangle")
    page.get_by_label("Make shapes drawn by hand neat").click()
    pen("pen").click()
    stroke((600, 60), (702, 63), (699, 142), (601, 139), (602, 64))
    until(lambda: count() == 6, "a hand-drawn box")
    neat = page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes.at(-1)")
    assert neat["k"] == "shape" and len(neat["p"]) == 10, neat
    page.get_by_label("Make shapes drawn by hand neat").click()
    # Lasso: move, then delete.
    page.get_by_label("Circle ink to move or delete it").click()
    stroke((380, 40), (540, 40), (540, 160), (380, 160), (382, 42))
    until(lambda: page.locator(".ink rect.picked").count() == 1, "chosen")
    stroke((450, 100), (470, 200))
    until(lambda: abs(page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes.at(-2).p[1]") - 160) < 3, "moved")
    page.keyboard.press("Delete")
    until(lambda: count() == 5, "deleted")
    # The Select arrow: click a stroke to move or delete it; the words around it stay as they were.
    page.get_by_label("Select, type, and move or delete ink").click()
    words = page.locator("#doc .body").inner_text()
    first = lambda: page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes[0].p.slice(0, 2)")
    before = first()
    stroke((20, 160), (60, 460), steps=12)
    until(lambda: count() == 5 and abs(first()[0] - before[0] - 40) < 3 and abs(first()[1] - before[1] - 300) < 3, "moved with the arrow")
    assert page.locator(".ink rect.picked").count() == 1 and page.evaluate("getSelection().toString()") == ""
    page.keyboard.press("Control+z")
    until(lambda: first() == before, "the move undone")
    page.mouse.click(*at(20, 160))
    until(lambda: page.locator(".ink rect.picked").count() == 1, "one chosen")
    page.keyboard.press("Delete")
    until(lambda: count() == 4, "deleted with the arrow")
    page.keyboard.press("Control+z")
    until(lambda: count() == 5, "and brought back")
    page.mouse.click(*at(20, 160))
    page.keyboard.down("Shift")
    page.mouse.click(*at(40, 204))
    page.keyboard.up("Shift")
    assert page.evaluate("lasso?.keys.size") == 2, page.evaluate("[lasso && [...lasso.keys], document.querySelector('#page').className]")
    page.mouse.click(*at(700, 330))
    until(lambda: page.locator(".ink rect.picked").count() == 0, "let go")
    pen("pen").click()
    stroke((420, 300), (520, 300))
    stroke((505, 285), (522, 300), (505, 315))
    until(lambda: count() == 7, "an arrow in two strokes")
    page.get_by_label("Select, type, and move or delete ink").click()
    page.wait_for_timeout(500)
    page.mouse.dblclick(*at(450, 300))
    assert page.evaluate("lasso?.keys.size") == 2, page.evaluate("[lasso && [...lasso.keys], document.querySelector('#page').className]")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-pick.png"))
    page.keyboard.press("Delete")
    until(lambda: count() == 5, "the whole arrow deleted")
    assert page.locator("#doc .body").inner_text() == words
    page.locator("#doc .body p").first.click()
    assert page.evaluate("document.activeElement.classList.contains('body')")
    page.evaluate("document.activeElement.blur()")
    # The ruler makes a straight line along its edge.
    page.click("#ribbon >> text=Ruler")
    r = page.locator(".ruler").bounding_box()
    pen("pen").click() if pen("pen").get_attribute("aria-pressed") != "true" else None
    page.mouse.move(r["x"] + 60, r["y"] - 8)
    page.mouse.down()
    page.mouse.move(r["x"] + 200, r["y"] - 30, steps=5)
    page.mouse.up()
    until(lambda: count() == 6, "a ruled line")
    line = page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes.at(-1).p")
    assert len(line) == 4 and abs(line[1] - line[3]) < .5, line
    page.click("#ribbon >> text=Ruler")
    # Room for more: what is below goes down, words and ink, and one undo brings it back.
    low = page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes[0].p[1]")
    page.get_by_label("Drag down on the page to make room").click()
    stroke((200, 2), (200, 90))
    until(lambda: page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes[0].p[1]") > low + 70, "pushed down")
    page.keyboard.press("Control+z")
    until(lambda: page.evaluate("items.get(document.querySelector('#doc .sec').dataset.id).ink.strokes[0].p[1]") == low, "and back")
    # Rule lines.
    page.click("#ribbon >> text=Format Background")
    page.locator("#pop .row", has_text="Medium grid").click()
    until(lambda: "gradient" in sheet.evaluate("n => n.style.backgroundImage"), "a grid")
    # Handwriting: the model's answer is typed in place of the ink; math is worked out.
    asked = []

    async def answer(url, model, req):
        asked.append(req.want)
        return "Buy milk" if req.want == "text" else "(12 + 8) x 3^2 ="
    from pinespeak import ink
    real, ink.read = ink.read, answer
    before = count()
    pen("text").click()
    stroke((30, 300), (60, 330))
    until(lambda: "Buy milk" in page.locator("#doc .body").inner_text() and count() == before, "written as text")
    page.keyboard.press("Escape")
    assert page.get_by_label("Select, type, and move or delete ink").get_attribute("aria-pressed") == "true"
    page.click("#ribbon >> text=Ink to Math")
    page.locator("#dialog input").first.wait_for()
    assert "= 180" in page.locator("#dialog").inner_text(), page.locator("#dialog").inner_text()
    page.click("#dialog >> text=Add to page")
    until(lambda: "= 180" in page.locator("#doc .body").inner_text(), "math on the page")
    ink.read = real
    assert asked == ["text", "math"]
    page.click("#ribbon >> text=Ink Replay")
    until(lambda: count() < before, "replaying")
    until(lambda: count() == before, "all drawn again", 20)
    # Colour of a pen: a second click on it.
    pen("pen").click()
    pen("pen").click()
    page.locator("#pop [title='#2fae5b']").click()
    assert page.evaluate("pens[2].c") == "#2fae5b"
    page.get_by_label("Drag to move the page").click()
    page.click("#ribbon >> text=Full Page View")
    until(lambda: not page.locator("#side").is_visible() and not page.locator("#ribbon").is_visible(), "only the page")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-full.png"))
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    until(lambda: page.locator("#side").is_visible(), "everything back")
    # Words can be typed as before.
    page.locator("#doc .body").click(position={"x": 20, "y": 8})
    page.keyboard.type("typed ")
    assert "typed" in page.locator("#doc .body").inner_text()


def reminders_and_clipboard(page, app, shots):
    """Reminders with their list, the scrolling titles, and the two buttons by the cursor with the rolling clipboard."""
    store, now = app.state.store, time.time()
    long = "Remind me tomorrow at 3 pm to order the long green filament for the shelf brackets, and to measure the drawer before anything is printed"
    for key, said, at in (("nabu_m1", "Remind me in 5 minutes to check the oven", now - 900), ("nabu_m2", long, now - 60), ("nabu_m3", "For later, look at the shelf", now - 30)):
        store.save_capture(key, "nabu", [(key, said)], complete=True, started_at=at)
    page.click('#tabs >> text="Home"')
    page.evaluate("day = null; load()")
    talk = page.locator("#micTop").bounding_box()
    assert abs(talk["x"] + talk["width"] / 2 - 700) < 2, talk
    names = page.locator("#views .t").all_inner_texts()
    assert names[:3] == ["All requests", "Reminders", "Idea board"], names
    until(lambda: page.locator("#views .fresh").count() == 1, "the reminders icon pulses")
    assert page.locator("#views .fresh .t").inner_text() == "Reminders" and page.locator("#views .fresh .sys").evaluate("n => getComputedStyle(n).animationName") == "fresh"
    page.locator("#views .row", has_text="Reminders").click()
    until(lambda: page.locator("#views .fresh").count() == 0, "seen, so it rests")
    heads = lambda: page.locator("#rows .group .t").all_inner_texts()
    until(lambda: heads() == ["Overdue", "Tomorrow", "No time set"], "reminders by time")
    assert page.locator("#rows .row.late").count() == 1 and page.locator("#rows .row .sys[title=Reminder]").count() == 3
    due = page.locator("#rows .row", has_text="filament").locator(".n").inner_text()
    assert "3:00" in due, due
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-remind.png"))
    # A reminder is a to-do list. Ticking a box is kept.
    page.locator("#rows .row", has_text="filament").click()
    boxes = page.locator("#doc .body [data-tag=todo]")
    until(lambda: boxes.count() == 2, "two things to do")
    assert not page.locator("#doc .title").input_value().lower().startswith("remind")
    boxes.nth(1).click(position={"x": 8, "y": 10})
    until(lambda: any('data-done="1"' in (i["page"] or "") for i in page.evaluate("api('/notebook/pages?view=reminders')")["items"]), "the tick is kept")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-list.png"))
    # Under the heading: the program, project and tab the words went to, also when the report comes later.
    page.locator("#rows .row", has_text="oven").click()
    until(lambda: page.locator("#doc .sec").count() == 1 and "oven" in page.locator("#doc .body").inner_text(), "the oven page")
    line = lambda: " ".join(page.locator("#doc .whereto").inner_text().split())
    assert line() == "Spoken to PineSpeak" and page.locator("#doc .whereto svg").count() == 1
    grey = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    page.evaluate("icon => api('/notebook/programs', {window: 'a - b - Antigravity', icon}).then(loadPrograms)", grey)
    store.trace_upsert("nabu_m1", client_name="PineLink-Nabu@DESK", target_app="Pinebox App Performance Optimization - pinevoice-stack - Antigravity",
                       delivery_mode="nabu_inserted", delivered_at=time.time())
    until(lambda: "Antigravity" in line(), "where it was spoken into")
    until(lambda: page.locator("#doc .whereto img.prog").count() == 1, "the program's icon")
    page.evaluate("void Object.assign(items.get(order[0]), {where: {app: 'On the go', how: 'away'}})")
    assert page.evaluate("whereTo(items.get(order[0])).textContent").startswith("SpokenOn the go") and page.evaluate("whereTo(items.get(order[0])).querySelector('svg').innerHTML === svg('car').innerHTML")
    page.evaluate("load().then(show)")
    until(lambda: "Antigravity" in line(), "the real one again")
    assert " ".join(page.locator("#doc .whereto").inner_text().split()) == "Typed into Antigravity \u203a pinevoice-stack \u203a Pinebox App Performance Optimization \u00b7 DESK"
    assert page.locator("#doc .whereto").bounding_box()["y"] > page.locator("#doc .meta").bounding_box()["y"]
    # Clicking the program, project, tab or computer lists everything that went there.
    everything = page.locator("#rows .row").count()
    for part, name in (("project", "pinevoice-stack"), ("app", "Antigravity"), ("tab", "Pinebox App Performance Optimization"), ("pc", "DESK")):
        page.locator(f"#doc .whereto button.{part}").click()
        until(lambda: page.locator("#asked").inner_text() == "In " + name, "the search for " + name)
        until(lambda: page.locator("#rows .row").count() == 1 and "oven" in page.locator("#rows .row").inner_text(), "what went to " + name)
    page.locator("#doc .whereto button.app").click(modifiers=["Control"])
    until(lambda: page.locator("#asked").inner_text() == "In DESK \u203a Antigravity", "both together")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-where.png"))
    page.locator("#unfind").click()
    until(lambda: page.locator("#rows .row").count() == everything and page.locator("#unfind").is_hidden(), "the whole list")
    # The icons do the same: of the program, of the product in the line above, and of ideas, under the clock as well.
    page.locator("#doc .whereto button.face").click()
    until(lambda: page.locator("#asked").inner_text() == "In Antigravity", "what the program's icon lists")
    page.locator("#unfind").click()
    oven = page.evaluate("order[0]")
    was = page.evaluate("view")
    page.evaluate("id => save(id, {projects: ['imageboard'], idea: true}, true)", oven)
    until(lambda: page.locator("#doc .meta .by-icon").count() >= 2, "the icons in the line")
    page.locator("#doc .meta .by-icon[aria-label*=ImageBoard]").click()
    until(lambda: page.locator("#asked").inner_text() == "In ImageBoard" and page.locator("#rows .row").count() == 1, "what belongs to the product")
    page.locator("#unfind").click()
    page.locator("#doc .meta .by-icon[aria-label*=ideas]").click()
    until(lambda: page.evaluate("view") == "ideas", "the ideas")
    page.evaluate("v => listView(v)", was)
    until(lambda: page.locator("#doc .when .opens").count() >= 2, "the icons under the clock")
    page.wait_for_timeout(4500)
    page.locator("#doc .when .opens[title*=ImageBoard]").click()
    until(lambda: page.locator("#asked").inner_text() == "In ImageBoard", "the same under the clock")
    page.locator("#unfind").click()
    # The two F buttons: fonts and sizes of every page, and of this one.
    look = lambda: page.evaluate("[...document.querySelectorAll('#doc .title, #doc .sec>.body')].map(n => [getComputedStyle(n).fontSize, getComputedStyle(n).fontFamily.split(',')[0].replaceAll('\"', '')])")
    assert look() == [["42px", "Segoe UI"], ["15px", "Segoe UI"]], look()
    page.locator("#letters").click()
    page.locator(".letterline").nth(1).locator("input[type=number]").fill("20")
    page.locator(".letterline").nth(0).locator("button").click()
    page.locator("#pop .search").fill("Georgia")
    page.locator("#pop .row[data-font=Georgia]").click()
    until(lambda: look() == [["42px", "Georgia"], ["20px", "Segoe UI"]], "every page")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-fonts.png"))
    page.locator("#dialog .primary").click()
    beside(page, shots)
    page.hover("#doc .title")
    page.locator("#doc .head>.letters").click()
    assert page.locator(".letterline").count() == 1 and page.locator("#dialog h2").inner_text() == "Font of this title"
    page.locator(".letterline input[type=number]").fill("64")
    page.locator("#dialog .primary").click()
    until(lambda: page.evaluate("api('/notebook/lettering')") == {"all": {"title_font": "Georgia", "body_size": 20}, "pages": {oven: {"title_size": 64}}}, "both kept")
    assert look() == [["64px", "Georgia"], ["20px", "Segoe UI"]], look()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-font.png"))
    for button in ("#doc .head>.letters", "#letters"):
        page.hover("#doc .title")
        page.locator(button).click()
        page.locator("#dialog .form button").first.click()
        page.locator("#dialog .primary").click()
    until(lambda: page.evaluate("api('/notebook/lettering')") == {"all": {}, "pages": {}}, "the usual fonts again")
    assert look() == [["42px", "Segoe UI"], ["15px", "Segoe UI"]], look()
    page.evaluate("id => save(id, {projects: null, idea: false}, true)", oven)
    # The same for each part of the date and time, and for the icon of the device.
    page.set_viewport_size({"width": 1630, "height": 900})
    until(lambda: page.locator("#doc .said-at").is_visible(), "the date, which a narrow window folds away")
    told, asked = page.locator("#doc .said-at").text_content().split(), page.evaluate("dayName(items.get(order[0]).day, true) + ' ' + time(items.get(order[0]).spoken_at)").split()
    assert told == asked, (told, asked)
    rows = page.evaluate("[...document.querySelectorAll('#doc .said-at .find')].map(b => Math.round(b.getBoundingClientRect().top))")
    assert len(rows) == 6 and len(set(rows)) == 1, rows  # all of it on one line
    wanted = page.evaluate("""async () => { const o = items.get(order[0]), all = (await api('/notebook/pages?limit=2000')).items, h = i => new Date(i.spoken_at * 1000).getHours(), w = i => new Date(i.day + 'T12:00').getDay();
        return {weekday: all.filter(i => w(i) === w(o)).length, month: all.filter(i => i.day.slice(0, 7) === o.day.slice(0, 7)).length, day: all.filter(i => i.day === o.day).length,
                year: all.filter(i => i.day.slice(0, 4) === o.day.slice(0, 4)).length, hour: all.filter(i => i.day === o.day && h(i) === h(o)).length,
                half: all.filter(i => i.spoken_at > Date.now() / 1000 - 43200).length, device: all.filter(i => i.source === o.source).length}; }""")
    for part, count in wanted.items():
        page.locator(f"#doc .meta .by-{part}").click()
        until(lambda: page.locator("#asked").inner_text() == page.locator(f"#doc .meta .by-{part}").get_attribute("aria-label"), "the list for the " + part)
        until(lambda: page.evaluate("listed.length") == count, f"{count} for the {part}")
    page.locator("#unfind").click()
    until(lambda: page.locator("#rows .row").count() == everything and page.locator("#unfind").is_hidden(), "the whole list")
    page.set_viewport_size({"width": 1400, "height": 860})
    # A title that is cut short scrolls after two seconds, and goes on with the rest.
    row = page.locator("#rows .row", has_text="filament")
    row.hover()
    page.wait_for_timeout(1200)
    assert page.locator("#rows .t.roll").count() == 0
    until(lambda: page.locator("#rows .t.roll").count() == 1, "a scrolling title")
    assert "before anything is printed" in row.locator(".t").inner_text()
    first = page.evaluate("document.querySelector('.t.roll span').getBoundingClientRect().x")
    page.wait_for_timeout(500)
    assert page.evaluate("document.querySelector('.t.roll span').getBoundingClientRect().x") < first
    page.mouse.move(700, 500)
    until(lambda: page.locator("#rows .t.roll").count() == 0, "the title at rest")
    # Done, another time, and no reminder at all.
    page.locator("#rows .row", has_text="oven").click()
    page.locator("#doc .due").click()
    page.locator("#menu button", has_text="Done").click()
    until(lambda: heads() == ["Tomorrow", "No time set", "Done"], "a finished reminder")
    page.locator("#rows .row", has_text="shelf").last.click()
    until(lambda: page.locator("#doc .due").inner_text().strip() == "Reminder, no time", "its page")
    page.locator("#doc .due").click()
    page.locator("#menu button", has_text="In 1 hour").click()
    until(lambda: "No time set" not in heads(), "a time")
    page.locator("#doc .due").click()
    page.locator("#menu button", has_text="Choose a time").click()
    page.locator("#dialog input").fill("2099-05-06T07:08")
    page.locator("#dialog button", has_text="Remind me").click()
    until(lambda: "Later" in heads(), "a chosen time")
    page.locator("#doc .due").click()
    page.locator("#menu button", has_text="Not a reminder").click()
    until(lambda: "Later" not in heads(), "no longer a reminder")
    # The two buttons by the cursor.
    page.locator("#views .row", has_text="All requests").click()
    page.locator("#rows .row", has_text="filament").click()
    body = page.locator("#doc .body")
    body.click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" macro words")
    assert not page.locator("#pill").is_visible()
    b = body.bounding_box()
    page.mouse.move(b["x"] + 30, b["y"] + 6)
    page.mouse.move(b["x"] + 34, b["y"] + 8)
    until(page.locator("#pill").is_visible, "the buttons by the cursor")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-pill.png"))
    page.locator("#pill button").first.click()
    menu = page.locator("#menu").inner_text()
    assert "Pendant" in menu and "Nabu or PineVoice" in menu and "Microphone" in menu, menu
    page.keyboard.press("Escape")
    for _ in range(5):
        page.keyboard.press("Shift+ArrowLeft")
    page.evaluate("""() => { const real = Object.getOwnPropertyDescriptor(window, 'noteCopy'); noteCopy('words', '<b>words</b>'); }""")
    until(lambda: page.evaluate("api('/notebook/clips').then(r => r.items.length)") == 1, "something copied")
    page.evaluate("api('/notebook/clips', {text: 'ssh spark', name: 'Spark', kept: true})")
    page.keyboard.press("Control+End")
    page.mouse.move(b["x"] + 40, b["y"] + 8)
    page.mouse.move(b["x"] + 44, b["y"] + 9)
    until(page.locator("#pill").is_visible, "the buttons again")
    page.locator("#pill button").last.click()
    until(lambda: page.locator(".clip").count() >= 3, "the clipboard")
    assert page.locator(".cliplist .heading").all_inner_texts()[:2] == ["MACROS", "COPIED"], page.locator(".cliplist .heading").all_inner_texts()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-clips.png"))
    page.locator("#pop input").fill("spark")
    page.keyboard.press("Enter")
    until(lambda: body.inner_text().rstrip().endswith("ssh spark"), "the macro on the page")
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")


def timeline(page, app, shots):
    """The timeline of a project, and pages made out of several entries."""
    store, now = app.state.store, time.time()
    said = ("Make the DocBox menu green and the header taller", "System 3 of the PineBox radio needs a louder intro", "The DocBox header needs a clock in system 3",
            "DocBox should open files faster than it does today", "Move the DocBox header down by ten pixels")
    for day in range(6):
        for n, text in enumerate(said[:2 + day % 4]):
            key = f"nabu_t{day}{n}"
            store.save_capture(key, "nabu", [(key, text)], complete=True, started_at=now - day * 86400 - n * 60)
            with store.connection() as db:
                db.execute("INSERT OR REPLACE INTO dictation_traces(session_id,created_at,updated_at,client_name,target_app,delivery_mode) VALUES(?,?,?,?,?,'inserted')",
                           (key, now, now, ("a@MAIN-PC", "a@LAPTOP")[(day + n) % 2], "main.py - docBox - Visual Studio Code"))
    page.evaluate("load()")
    page.wait_for_timeout(500)
    page.locator("#views [data-report]").click()
    box = page.locator("#report")
    until(lambda: box.locator(".tile2").count() == 6, "the numbers")
    assert page.locator("#views .t").all_inner_texts()[4] == "Timeline"
    number = lambda n: box.locator(".tile2 b").nth(n).inner_text()
    assert box.locator(".chip[aria-pressed=true]").first.inner_text().startswith("DocBox"), box.locator(".chip").all_inner_texts()
    everything = int(number(0))
    assert everything == box.locator(".line2").count() and everything > 12 and box.locator(".legend2 span").count() == 3
    assert box.locator(".bar2").count() == len(set(box.locator(".line2").evaluate_all("all => all.map(n => n.dataset.day)")))  # today, too
    order = [n for n in box.locator(".line2").evaluate_all("all => all.map(n => n.dataset.day)")]
    assert order == sorted(order)
    box.locator(".bar2").last.hover()
    assert box.locator(".tip2").is_visible() and "MAIN-PC" in box.locator(".tip2").inner_text()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-timeline.png"))
    box.locator(".seg button", has_text="Words").click()
    assert "Words by day" in box.inner_text()
    box.locator("td button", has_text="LAPTOP").click()
    until(lambda: 0 < int(number(0)) < everything, "one computer only")
    box.locator("td button", has_text="LAPTOP").click()
    box.locator("input[type=search]").fill("system 3")
    until(lambda: 0 < int(number(0)) < everything and box.locator("input[type=search]").evaluate("n => n === document.activeElement"), "one subject only")
    box.locator("button", has_text="Copy them all").click()
    until(lambda: "copied in order" in page.locator("#say").inner_text(), "copied")
    # Out of these: questions, then a plan with the answers.
    asked, state = [], {}
    def plans(route):
        path = route.request.url.split("/notebook/plans")[1]
        if not path:
            asked.append(route.request.post_data_json)
            state.update(id="j", kind=asked[-1]["kind"], state="reading", done=0, of=3, words=0, page=None, questions=None, error=None)
        elif state["state"] == "reading":
            state.update(state="writing", words=40)
        else:
            state.update(state="done", questions=[{"question": "Which clock?", "answers": ["Digital", "Analog"], "many": False}] if state["kind"] == "questions" else None,
                         page=None if state["kind"] == "questions" else made)
        route.fulfill(json=state)
    from pinespeak import archive
    with store.connection() as db:
        made = archive.create(db, "<h2>Goal</h2><p>A clock.</p>", "DocBox plan")["id"]
    page.route("**/notebook/plans**", plans)
    box.locator("button", has_text="Make a plan from them").click()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-ways.png"))
    page.locator(".way", has_text="Questions first").click()
    until(lambda: "Reading what you said, part 1 of 2" in page.locator(".planning").inner_text(), "it tells what it does")
    until(lambda: page.locator(".askq").count() == 1, "the questions")
    page.locator(".askq label", has_text="Digital").click()
    page.locator(".askq input[type=text]").fill("with seconds")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-ask.png"))
    page.locator("#dialog .primary").click()
    until(lambda: page.locator("#doc .title").count() == 1 and page.locator("#doc .title").input_value() == "DocBox plan", "the plan opens")
    assert asked[0]["kind"] == "questions" and asked[1] == {"ids": asked[0]["ids"], "kind": "plan", "answers": [{"question": "Which clock?", "answer": "Digital; with seconds"}]}
    assert page.locator(".planning").count() == 0 and box.is_hidden() and not page.locator("#page").evaluate("n => n.inert")
    # Casual speak can be on for one device only.
    page.click('#tabs >> text="Pendant"')
    until(lambda: page.locator("#casual_nabu").count() == 1 and page.locator("#casualClean").is_disabled(), "the switches")
    page.click("#casual_nabu")
    until(lambda: page.locator("#casual_nabu").get_attribute("aria-pressed") == "true", "Nabu only")
    assert page.locator("#casual_pendant").get_attribute("aria-pressed") == "false" and page.locator("#casual").get_attribute("aria-pressed") == "true"
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-casual.png"))
    page.click("#casual_nabu")
    until(lambda: page.locator("#casual").get_attribute("aria-pressed") == "false", "off again")
    page.click('#tabs >> text="Home"')
    # Escape and any row close the timeline.
    page.locator("#views [data-report]").click()
    until(lambda: box.locator(".tile2").count() == 6, "open again")
    page.keyboard.press("Escape")
    assert box.is_hidden()
    # Something sent to the radio is told.
    page.evaluate("""() => {window.api0 = api; const was = fetch; window.fetch = (u, o) => String(u).includes('/commands/runs') ? Promise.resolve(new Response(JSON.stringify({items: [
        {id: 'r1', target: 'manager', state: 'done', reply: "On the radio: the manager's message", updated_at: Date.now() / 1000 + 5}]}))) : was(u, o); return tellAired();}""")
    assert "On the radio: the manager" in page.locator(".aired").inner_text()


def said_once(page, app):
    """Words typed into PineNote by liveSpeak while a row of its list, or PineShare, has the focus do not become a second page."""
    words = "Only one entry please, said into the pendant."
    app.state.store.save_capture("nabu_o1", "nabu", [("nabu_o1", words)], complete=True, started_at=time.time())
    page.evaluate("day = null; load()")
    rows = page.locator("#rows .row")
    rows.filter(has_text="Only one entry").click()
    paste = """(t => { const d = new DataTransfer(); d.setData('text/plain', t); document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); })"""
    count = lambda: page.evaluate("async () => (await api('/notebook/pages?limit=100&inline=true')).items.length")
    before = count()
    page.evaluate("document.querySelector('#rows .row').focus()")
    page.evaluate(paste, words + " ")
    until(lambda: "is in the list" in page.locator("#say").inner_text(), "told")
    assert count() == before
    page.evaluate("document.querySelector('#rows .row').focus()")
    page.evaluate(paste, "Something else that was copied somewhere")
    until(lambda: count() == before + 1, "other words still make a page")
    page.evaluate("async () => { view = 'board'; book = null; await load(); document.activeElement.blur(); }")
    page.evaluate(paste, words)
    page.wait_for_timeout(700)
    assert count() == before + 1
    page.evaluate("async () => { view = 'all'; await load(); }")


def into_the_document(page, app, shots):
    """With the switch on and the cursor in a document, each thing said is its next paragraph, noted below and nowhere else."""
    store = app.state.store
    paste = """([t, png, html]) => { const d = new DataTransfer(); if (t) d.setData('text/plain', t); if (html) d.setData('text/html', html); if (png) d.items.add(new File([new Uint8Array(9)], 'image.png', {type: 'image/png'}));
        const e = new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true}); getSelection().anchorNode.parentElement.dispatchEvent(e); return e.defaultPrevented; }"""

    def spoken(key, words):
        store.save_capture(key, "nabu", [(key, words)], complete=True, started_at=time.time())
        return page.evaluate(paste, [words + " ", False, None])
    page.evaluate("async () => { mutes = {enabled: false, microphone: true, document: true, screenshot: true, screenshot_then: 'paste', supported: true}; muteNow = async s => mutes; await openNew('<p>My thoughts</p><p><br></p>', 'Stream'); }")
    body = page.locator("#doc .body")
    until(lambda: "My thoughts" in body.inner_text(), "the document")
    pid = page.evaluate("[...selected][0]")
    body.click()
    page.keyboard.press("Control+End")
    lines = lambda: page.evaluate("[...document.querySelector('#doc .body').children].map(p => [p.textContent, !!p.dataset.said, !!p.querySelector('img')])")
    assert spoken("nabu_s1", "The first thing I say while walking around.")
    until(lambda: lines() == [["My thoughts", False, False], ["The first thing I say while walking around.", True, False]], "the first paragraph")
    # Its screenshot is pasted right behind it: not twice, but below the words once it is on the page.
    assert page.evaluate(paste, ["", True, None])
    until(lambda: page.evaluate("async () => (await api('/notebook/pages?limit=100')).items.every(i => i.id !== 'capture:nabu_s1')"), "no entry of its own")
    page.evaluate("""async id => { const c = document.createElement('canvas'); c.width = 320; c.height = 180; c.getContext('2d').fillRect(0, 0, 160, 180); await upload(new File([await new Promise(r => c.toBlob(r))], 'Screenshot 2026-12-30 05.00.00.png'), 'Screenshot 2026-12-30 05.00.00.png', id, '', () => {}); }""", pid)
    until(lambda: [x[2] for x in lines()][:3] == [False, False, True], "the screenshot below its words", 12)
    page.evaluate("() => { const r = document.createRange(), b = document.querySelector('#doc .body'); r.selectNodeContents(b.children[1]); r.collapse(false); getSelection().removeAllRanges(); getSelection().addRange(r); }")
    page.keyboard.press("Enter")  # a new line is not what was said
    page.keyboard.type("typed by hand")
    assert spoken("nabu_s2", "And a second idea, a moment later.")
    until(lambda: [x[:2] for x in lines()] == [["My thoughts", False], ["The first thing I say while walking around.", True], ["typed by hand", False], ["And a second idea, a moment later.", True], ["", False]], lambda: "in order: " + str(lines()))
    note = lambda n: page.evaluate("n => { const p = document.querySelectorAll('#doc .body p[data-said]')[n]; return p ? getComputedStyle(p, '::after').content : ''; }", n)
    until(lambda: "Nabu" in note(0) and "Idea" in note(1) and ("AM" in note(0) or "PM" in note(0)), "the notes")
    assert "Nabu" not in body.inner_text()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-stream.png"))
    page.evaluate("() => { remember('details', false); paintDetails(); }")
    assert note(0) in ("none", "normal"), note(0)
    page.evaluate("() => { remember('details', true); paintDetails(); }")
    # Anything else that is pasted is pasted as always, and so is everything while the switch is off.
    page.evaluate(paste, ["just copied text", False, None])
    until(lambda: any("moment later.just copied text" in x[0] for x in lines()), "ordinary text goes in at the cursor")
    assert not page.evaluate(paste, ["with a look", False, "<b>with a look</b>"]) or True
    page.evaluate("() => { mutes.document = false; }")
    said = len([x for x in lines() if x[1]])
    spoken("nabu_s3", "Not into the document this time.")
    page.wait_for_timeout(500)
    assert len([x for x in lines() if x[1]]) == said
    # It is all there after opening it again.
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")
    page.evaluate("async id => { keep([await api(path(id))]); show(); }", pid)
    until(lambda: "Nabu" in note(0), "the notes again")
    page.evaluate("() => { mutes = null; }")


def what_others_hear(page, shots):
    """The chosen sound, and only that one, has an alarm clock box that adds the tinkling."""
    page.evaluate("""() => { window.wasApi = api; window.voice = {supported: true, ready: true, virtual: 'Virtual', hearing: [], others: [], everywhere: true, status: {live: true, mics: []}, settings: {style: 'chorus', volume: .5, follow: true, everywhere: true, talkback: false, tinkle: false, mic: '', folder: '', file: '', tune: {chorus: {speed: 1}, tinkle: {speed: 1}, violin: {speed: 1, drums: .35, vibrato: .5, tone: .45, room: .55}}}};
        api = async (p, b) => { if (!p.startsWith('/local/voice')) return wasApi(p, b); if (b) Object.assign(voice.settings, b); return structuredClone(voice); }; return standIn(); }""")
    box = page.locator("#dialog .mod input")
    until(lambda: box.count() == 1, "one alarm clock")
    assert "Ambient chorus" in page.locator("#dialog .standpick.mods").inner_text()
    box.check()
    until(lambda: page.evaluate("voice.settings.tinkle") is True and page.locator("#dialog .mod input").is_checked(), "tinkling added")
    if shots:
        page.locator("#dialog").screenshot(path=shots[0].replace(".png", "-tinkle.png"))
    assert page.evaluate("voice.settings.style") == "chorus"
    page.locator("#dialog .standpicks button", has_text="Tinkle").click()
    until(lambda: page.locator("#dialog .mod input").count() == 0 and page.evaluate("voice.settings.style") == "tinkle", "Tinkle has it built in")
    page.locator("#dialog .standpicks button", has_text="HiChord").click()
    until(lambda: "HiChord" in page.locator("#dialog .standpick.mods").inner_text(), "the box moves with the choice")
    assert page.locator("#dialog .mod .tune").count() == 0
    page.locator("#dialog .standpicks button", has_text="Another sound for every").click()
    until(lambda: page.evaluate("voice.settings.style") == "random" and "Random" in page.locator("#dialog .standpicks [aria-checked=true]").inner_text(), "another sound every time")
    assert page.locator("#dialog .standpicks b").all_inner_texts()[:2] == ["Random", "Off"]
    if shots:
        page.locator("#dialog").screenshot(path=shots[0].replace(".png", "-random.png"))
    # The violin's settings are a window of their own. It plays for as long as that is open, and a slider counts at once.
    page.locator("#dialog .standpicks button", has_text="Somber violin").click()
    page.locator("#dialog .mod .tune").click()
    until(lambda: page.locator(".tunes input").count() == 5 and page.evaluate("voice.settings.trying") is True, "it plays while it is adjusted")
    page.locator(".tunes input").nth(1).fill("0.8")
    until(lambda: page.evaluate("voice.settings.tune.violin.drums") == .8 and page.evaluate("voice.settings.tune.violin.speed") == 1, "more drums")
    assert page.locator(".tunes output").nth(1).inner_text() == "80 %"
    if shots:
        page.wait_for_timeout(300)
        page.screenshot(path=shots[0].replace(".png", "-violin.png"))
    a, b = (page.locator("#dialog .mod " + n).bounding_box() for n in ("label svg", ".tune svg"))
    assert abs(a["y"] + a["height"] / 2 - b["y"] - b["height"] / 2) < 1, "the clock and the sliders are level"
    page.mouse.click(5, 5)
    until(lambda: page.locator(".tunes").count() == 0 and page.evaluate("voice.settings.trying") is False, "it ends with its window")
    assert page.evaluate("document.querySelector('#dialog').open")
    if shots:
        page.locator("#dialog").screenshot(path=shots[0].replace(".png", "-sounds.png"))
    page.evaluate("() => { document.querySelector('#dialog').close(); api = wasApi; }")


def beside(page, shots):
    """The F beside the title and the one beside the text: each only while the mouse is there, and the copy icon in its place."""
    title, text, copy = page.locator("#doc .head>.letters"), page.locator("#doc .oftext"), page.locator(".copysel")
    seen = lambda n: float(n.evaluate("n => getComputedStyle(n).opacity"))
    both = lambda a, b: until(lambda: abs(seen(title) - a) < .02 and abs(seen(text) - b) < .02, f"title {a}, text {b}")
    page.evaluate("getSelection().removeAllRanges(); document.activeElement.blur()")
    page.mouse.move(700, 800)
    both(0, 0)
    page.hover("#doc .title")
    both(.5, 0)
    page.hover("#doc .meta", position={"x": 5, "y": 5})
    both(0, 0)
    page.hover("#doc .body", position={"x": 60, "y": 8})
    both(0, .5)
    # Level with the first line, at the same distance from the edge as the one of the title.
    at = page.evaluate("""() => { const r = new Range(), b = document.querySelector('#doc .body'); r.selectNodeContents(b); const l = [...r.getClientRects()].find(q => q.width > 1), f = document.querySelector('#doc .oftext').getBoundingClientRect(), t = document.querySelector('#doc .head>.letters').getBoundingClientRect();
        return [f.top + f.height / 2 - l.top - l.height / 2, f.left - t.left, l.left - f.right]; }""")
    assert abs(at[0]) < 2 and abs(at[1]) < 1 and at[2] >= 2, at
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-beside.png"))
    spot = text.bounding_box()
    page.mouse.move(spot["x"] + 11, spot["y"] + 11)
    both(0, 1)
    # Something selected: the copy icon stands where the F was, and the F comes back afterwards.
    page.locator("#doc .body").dblclick(position={"x": 60, "y": 12})
    until(copy.is_visible, "the copy icon")
    both(0, 0)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-chosen.png"))
    box = copy.bounding_box()
    assert abs(box["x"] - spot["x"]) < 1.5 and abs(box["y"] + box["height"] / 2 - spot["y"] - spot["height"] / 2) < 2, (box, spot)
    page.hover("#doc .title")
    until(copy.is_hidden, "it stays with its own part")
    both(.5, 0)
    page.locator("#doc .title").dblclick(position={"x": 30, "y": 25})
    until(copy.is_visible, "words of the title too")
    page.evaluate("window.wasCopy = copy; window.wordsCopied = null; copy = async t => { wordsCopied = t; }")
    chosen = page.evaluate("document.activeElement.value.slice(document.activeElement.selectionStart, document.activeElement.selectionEnd)")
    copy.click()
    until(lambda: page.evaluate("wordsCopied") == chosen and chosen, "the words chosen in the title")
    page.evaluate("copy = wasCopy; document.activeElement.setSelectionRange(0, 0); document.activeElement.blur()")
    page.mouse.move(700, 800)
    until(copy.is_hidden, "gone")
    both(0, 0)
    page.hover("#doc .body", position={"x": 60, "y": 8})
    text.click()
    assert page.locator(".letterline").count() == 1 and page.locator("#dialog h2").inner_text() == "Font of this text"
    page.locator("#dialog .primary").click()


def copy_icon(page, img, shots):
    """The copy icon in the top left corner of what is selected: a picture, several, words with a picture, and ink."""
    page.evaluate("""() => { window.taken = []; navigator.clipboard.write = async list => { for (const i of list) taken.push(Object.fromEntries(await Promise.all(i.types.map(async t => { const b = await i.getType(t); return [t, t.startsWith('text') ? await b.text() : b.size]; })))); };
        document.addEventListener('copy', e => { if (!e.defaultPrevented) { taken.push({plain: getSelection().toString()}); e.preventDefault(); } }); }""")
    icon = page.locator(".copysel")

    def near(dx=20, dy=20):
        r = img.first.bounding_box()
        page.mouse.move(r["x"] + 300, r["y"] + 90)
        page.wait_for_timeout(60)
        assert icon.is_hidden(), "only near the corner"
        page.mouse.move(r["x"] + dx, r["y"] + dy)
        until(icon.is_visible, "the icon in the corner")
        return r

    r = near()
    b = icon.bounding_box()
    assert abs(b["x"] - r["x"] - 12) < 3 and abs(b["y"] - r["y"] - 12) < 3, (b, r)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-copy.png"))
    icon.click()
    until(lambda: page.evaluate("taken.length") == 1, "one picture is copied")
    assert page.evaluate("taken[0]['image/png']") > 50 and page.locator(".picedges").count() == 1, "as a picture, and it stays selected"
    page.wait_for_timeout(1300)
    # Several: the second one stands in the text for a moment.
    page.evaluate("() => { const n = document.querySelector('#doc .body img[data-file]'), c = n.cloneNode(); c.classList.remove('picked'); c.id = 'twin'; n.after(c); }")
    page.locator("#twin").click(modifiers=["Control"])
    assert page.locator("#doc .body img.picked").count() == 2, "Ctrl with a click adds a picture"
    near()
    icon.click()
    until(lambda: page.evaluate("taken.length") == 2, "both are copied")
    assert page.evaluate("taken[1]['text/html'].split('data:image/').length") == 3, page.evaluate("taken[1]")
    page.locator("#twin").click(modifiers=["Shift"])  # not Ctrl again: pressed twice over a picture, Edge magnifies it and takes the mouse
    assert page.locator("#doc .body img.picked").count() == 0 and page.locator(".picbar").count() == 1, "and takes it away again"
    page.keyboard.press("Escape")
    page.mouse.move(700, 300)  # not over it as it goes
    page.evaluate("document.querySelector('#twin').remove()")
    # Words together with the picture.
    page.evaluate("() => { const b = document.querySelector('#doc .body'); b.focus(); getSelection().selectAllChildren(b); document.querySelector('#page').scrollTop = 0; }")
    page.wait_for_timeout(700)
    q = page.evaluate("() => { const l = [...getSelection().getRangeAt(0).getClientRects()].filter(q => q.width > 1 && q.height > 1); return [Math.min(...l.map(q => q.left)), Math.min(...l.map(q => q.top))]; }")
    page.mouse.move(q[0] + 200, q[1] + 90)
    page.mouse.move(q[0] + 8, q[1] + 8)
    try:
        until(icon.is_visible, "the icon beside the selected words")
    except AssertionError:
        raise AssertionError(str(page.evaluate("(q) => { const c = chosenNow(), p = $('page').getBoundingClientRect(); return [q, !!picked, !!lasso, c?.box, [p.left, p.top, p.bottom], getSelection().toString().slice(0, 60), $('menu').hidden, $('dialog').open, document.body.className, mouseAt && [mouseAt.clientX, mouseAt.clientY, mouseAt.buttons]]; }", q)))
    icon.click()
    until(lambda: page.evaluate("taken.length") == 3, "words and picture are copied")
    got = page.evaluate("taken[2]")
    assert "data:image/" in got["text/html"] and "Look at the button" in got["text/plain"], str(got)[:300]
    page.evaluate("getSelection().removeAllRanges()")
    page.mouse.move(q[0] + 9, q[1] + 9)
    page.wait_for_timeout(80)
    assert icon.is_hidden(), "nothing is selected"
    img.click()
    page.wait_for_timeout(300)


def clock_rows(page, shots):
    """Rows of the page's clock that were given another order never lie on each other, whatever a page has to show."""
    bad = page.evaluate("""async () => {
        const c = structuredClone(WHEN); c.month = 'date'; c.parts.month.on = true; await whenFonts(c); const host = document.createElement('div'); host.id = 'clocks'; host.style = 'position:fixed;inset:0;z-index:99;background:#1b2420;display:flex;flex-wrap:wrap;gap:40px;padding:40px'; document.body.append(host);
        const bad = [], icon = () => svg('idea'), said = {seconds: 36, text: 'one two three'};
        // The icons and the numbers change places, by exactly the room each of them takes with these fonts.
        const plain = whenNode(1798633332, c, [icon()], said); host.append(plain); whenFit(plain, 258); const gap = parseFloat(plain.firstChild.style.rowGap), by = e => Math.round((e.offsetHeight + gap) * 1000 / plain.em);
        c.parts.icons.y = by(plain.counts); c.parts.spoken.y = c.parts.words.y = -by(plain.signs); plain.remove();
        for (const [name, signs, what] of [['all', 1, said], ['no icons', 0, said], ['eight icons', 8, said], ['not spoken', 2, {}], ['nothing', 0, {}]]) {
            const n = whenNode(1798633332, c, Array.from({length: signs}, icon), what); n.style.position = 'relative'; host.append(n); whenFit(n, 258); whenShift(n, c); for (const a of whenMotion(n, c)) a.finish();
            const rows = Object.entries({month: n.month, clock: n.row, line: n.bar, day: n.day, counts: n.spoken, icons: n.signs}).filter(([, e]) => e).map(([k, e]) => [k, e.getBoundingClientRect()]).sort((a, b) => a[1].top - b[1].top);
            const order = rows.map(r => r[0]).join(), want = ['month', 'clock', 'line', 'day', 'counts', 'icons'].filter(k => rows.some(r => r[0] === k)).join();
            if (order !== want) bad.push([name, 'order', order]);
            // The words below the numbers are not seen before their turn, and wholly seen at the end.
            const seen = t => { for (const a of whenMotion(n, c)) a.currentTime = t; return [n.spoken, n.words].filter(Boolean).map(b => +getComputedStyle(b.name.row).opacity); };
            const early = seen(Math.min(c.parts.spoken.start, c.parts.words.start)), late = seen(60000); if (early.some(o => o) || late.some(o => o !== 1)) bad.push([name, 'words too early', early, late]);
            for (let k = 1; k < rows.length; k++) { const gap = rows[k][1].top - rows[k - 1][1].bottom; if (gap < -3 || gap > 40) bad.push([name, rows[k - 1][0], rows[k][0], Math.round(gap)]); }
        }
        return bad; }""")
    if shots:
        page.locator("#clocks").screenshot(path=shots[0].replace(".png", "-clocks.png"))
    page.evaluate("document.querySelector('#clocks').remove()")
    assert bad == [], bad


def repeat_capture(page, shots):
    """The veil on which a window or a region is chosen for every screenshot to come."""
    import json
    import subprocess
    code = """const t = require('fs').readFileSync('pinelink/window/pinespeak-window.cjs', 'utf8'), a = t.indexOf('const AREA = '), b = t.indexOf('</script>`;', a) + 11;
        process.stdout.write(new Function(t.slice(a, b) + ';return AREA')()(JSON.parse(process.argv[1])));"""
    side = [True] * 4
    data = {"scale": 1, "locked": "Blender", "items": [{"hwnd": 7, "name": "Blender <4>", "sides": side, "x": 100, "y": 80, "w": 400, "h": 300}, {"hwnd": 8, "name": "Discord", "sides": side, "x": 300, "y": 200, "w": 600, "h": 400}]}
    html = subprocess.run(["node", "-e", code, json.dumps(data)], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    veil = page.context.new_page()
    veil.set_viewport_size({"width": 1200, "height": 800})
    veil.add_init_script("window.got = []; window.area = {done: a => got.push(a)};")
    veil.goto("about:blank")
    veil.set_content(html)
    box = lambda: veil.evaluate("(() => { const r = b.getBoundingClientRect(); return b.className ? [r.x, r.y, r.width, r.height] : null; })()")
    assert "Esc stops the repeat capture of Blender" in veil.locator("#h").inner_text()
    veil.mouse.move(350, 250)  # where both lie, the front one counts
    assert box() == [100, 80, 400, 300] and "Blender <4>" in veil.locator("#n").inner_text()
    if shots:
        veil.screenshot(path=shots[0].replace(".png", "-veil.png"))
    veil.mouse.click(350, 250)
    veil.mouse.move(600, 500)
    veil.mouse.click(600, 500)
    veil.mouse.move(1000, 700)
    assert box() is None
    veil.mouse.click(1000, 700)
    assert veil.evaluate("got") == [{"hwnd": 7}, {"hwnd": 8}]
    veil.mouse.move(106, 74)  # near a corner of the first window, to near the far corner of the second
    veil.mouse.down()
    veil.mouse.move(500, 400)
    veil.mouse.move(894, 607)
    veil.mouse.up()
    assert veil.evaluate("got.pop()") == {"region": {"x": 100, "y": 80, "w": 800, "h": 520}}
    veil.mouse.move(20 + 30, 30)
    veil.mouse.down()
    veil.mouse.move(250, 150)
    veil.mouse.up()
    assert veil.evaluate("got.pop()") == {"region": {"x": 50, "y": 30, "w": 200, "h": 120}}
    veil.keyboard.press("Escape")
    assert veil.evaluate("got.pop()") is None
    veil.close()



def programs(page, app, shots):
    """A double click on a program in a screenshot crops to it; Ctrl+Z and Ctrl+Y go back and forth. Changes nothing in the end."""
    say = lambda: page.locator("#say").inner_text()
    app.state.store.save_capture("nabu_pr", "nabu", [("nabu_pr", "Two programs on this screen")], complete=True, started_at=time.time())
    page.evaluate("day = null; load()")
    page.locator("#rows .row", has_text="Two programs").click()
    until(lambda: page.locator("#doc .body").count() == 1, "a page")
    before = page.evaluate("document.querySelector('#doc .body').innerHTML")
    # Two windows on a desktop, the second one partly behind the first, with and without their places in the file.
    page.evaluate("""async () => {
        const c = document.createElement('canvas'), g = c.getContext('2d'); c.width = 1000; c.height = 600; g.fillStyle = '#2a7d99'; g.fillRect(0, 0, 1000, 600);
        g.fillStyle = '#eee'; g.fillRect(420, 80, 520, 400); g.fillStyle = '#333'; g.fillRect(60, 100, 440, 420);
        const raw = new Uint8Array(await (await new Promise(r => c.toBlob(r))).arrayBuffer()), text = new TextEncoder().encode('PineSpeak windows\\0[[60,100,500,520,15],[420,80,940,480,14]]'), part = new Uint8Array(12 + text.length), v = new DataView(part.buffer);
        v.setUint32(0, text.length); v.setUint32(4, 0x74455874); part.set(text, 8);
        window.told = new File([raw.slice(0, 33), part, raw.slice(33)], 'Desk.png', {type: 'image/png'}); window.untold = new File([raw], 'Plain.png', {type: 'image/png'});
        const id = [...selected][0]; for (const f of [told, untold]) await toBoard({files: [[f, f.name]], folders: [], text: '', html: ''}, id); await redrawFiles(id);
    }""")
    card = lambda n: page.locator("#doc .files .file.pic", has=page.locator('b[title^="' + n + '"]'))
    names = lambda: page.evaluate("[...document.querySelectorAll('#doc .files .file.pic b')].map(b => b.textContent)")
    until(lambda: card("Desk").count() == 1 and card("Plain").count() == 1, "both pictures above the text: " + str(names()))

    def look(where):
        until(lambda: where.count() == 1 and where.evaluate("n => n.complete && n.naturalWidth > 0"), "the picture is there")
        return where.evaluate("n => [n.naturalWidth, n.naturalHeight]")

    def twice(where, x, y):
        where.scroll_into_view_if_needed()
        page.wait_for_timeout(250)
        w, h = look(where)
        b = where.bounding_box()
        page.mouse.dblclick(b["x"] + b["width"] * x / w, b["y"] + b["height"] * y / h)

    def turns_into(where, size, keys=None):
        if keys:
            page.keyboard.press(keys)
        until(lambda: page.locator(".livecrop").count() == 0 and where().count() == 1 and look(where()) == size, str((size, keys)) + " but it is " + str((names(), say())), 12)
    for n, shot in (("Desk", [440, 420]), ("Plain", [440, 420])):
        face = lambda: card(n).locator(".show img")
        twice(face(), 200, 400)
        turns_into(face, shot)
        page.wait_for_timeout(600)
        if shots and n == "Desk":
            page.screenshot(path=shots[0].replace(".png", "-program.png"))
        turns_into(face, [1000, 600], "Control+z")
        assert any(x == n + ".png" for x in names()) and not any("cropped" in x for x in names()), names()
        turns_into(face, shot, "Control+y")
        turns_into(face, [1000, 600], "Control+z")
    # The window behind, the desktop beside the windows, and quick undo while the crop is still being made.
    face = lambda: card("Desk").locator(".show img")
    twice(face(), 980, 580)
    page.wait_for_timeout(500)
    assert look(face()) == [1000, 600], "the desktop is no program"
    twice(face(), 800, 300)
    turns_into(face, [1000, 600], "Control+z")
    page.wait_for_timeout(900)
    assert look(face()) == [1000, 600] and not any("cropped" in x for x in names()), names()
    # In the text it is the same, and there the page is put back as it was.
    page.evaluate("""async () => { const id = [...selected][0], f = items.get(id).files.find(x => x.name === 'Desk.png'), b = bodyFor(id), n = document.createElement('img');
        n.src = await lookOf(told, f.name); n.alt = f.name; n.dataset.file = f.id; b.append(Object.assign(document.createElement('p'), {})); b.lastChild.append(n); edited(b); settle(); await flush(); await redrawTidy(id); }""")
    inner = lambda: page.locator('#doc .body img[alt^="Desk"]')
    twice(inner(), 800, 300)
    until(lambda: inner().count() == 1 and "cropped" in inner().get_attribute("alt"), "cropped in the text: " + say(), 12)
    assert abs(inner().evaluate("n => n.naturalWidth / n.naturalHeight") - 520 / 400) < .02
    page.keyboard.press("Control+z")
    until(lambda: inner().get_attribute("alt") == "Desk.png", "back in the text: " + say())
    page.keyboard.press("Control+Shift+z")
    until(lambda: "cropped" in inner().get_attribute("alt"), "and again: " + say())
    page.keyboard.press("Control+z")
    until(lambda: inner().get_attribute("alt") == "Desk.png", "back once more")
    page.evaluate("""async was => { const id = [...selected][0], b = bodyFor(id); unselect(); b.innerHTML = was; edited(b); settle(); await flush();
        for (const f of items.get(id).files.filter(f => /^(Desk|Plain)/.test(f.name))) keep([await localJob('/notebook/files/' + f.id + '/delete', {})]); await redrawFiles(id); }""", before)
    page.wait_for_timeout(400)


def touch_up(page, app, shots):
    """A picture and a film of a page: cropped, drawn on, copied and kept beside the original."""
    import base64
    import subprocess
    import tempfile
    from pathlib import Path
    app.state.store.save_capture("nabu_t1", "nabu", [("nabu_t1", "Look at the button in this window")], complete=True, started_at=time.time())
    page.evaluate("day = null; load()")
    page.locator("#rows .row", has_text="Look at the button").click()
    page.evaluate("""async () => { const c = document.createElement('canvas'), g = c.getContext('2d'); c.width = 800; c.height = 400; g.fillStyle = 'rgb(0,0,200)'; g.fillRect(0, 0, 400, 400); g.fillStyle = 'rgb(200,0,0)'; g.fillRect(400, 0, 400, 400);
        const b = await new Promise(r => c.toBlob(r)); await toBoard({files: [[new File([b], 'Screenshot 1.png', {type: 'image/png'}), 'Screenshot 1.png']], folders: [], text: '', html: ''}, [...selected][0]); }""")
    device = page.locator("#doc .meta .by-device")
    assert "Nabu" in device.get_attribute("aria-label") and device.locator("svg").evaluate("n => n.getBBox().width > 4") and "Nabu" not in page.locator("#doc .meta").inner_text()
    marks = page.evaluate("Object.entries(DEVICE).map(([k, v]) => [k, !!ICONS[v] && !!SOURCES[k]])")
    assert all(ok for _, ok in marks), marks
    if shots:
        page.evaluate("""() => { const b = document.querySelector('#doc .meta'), h = document.createElement('div'); h.id = 'try'; for (const k of ['clip', 'nabu', 'pinevoice', 'pinebox']) { const c = b.cloneNode(true); c.querySelector('.by-device').replaceChildren(svg(DEVICE[k])); h.append(c); } b.after(h); }""")
        page.locator("#try").screenshot(path=shots[0].replace(".png", "-device.png"))
        page.evaluate("document.querySelector('#try').remove()")
    card = page.locator("#doc .file", has_text="Screenshot 1.png")
    until(lambda: card.count() == 1, "the picture on the page")
    entries = lambda: page.locator("#menu button .t").all_inner_texts()
    card.click(button="right")
    assert entries()[0] == "Crop and Draw..." and "Copy Picture" in entries(), entries()
    page.locator("#menu button", has_text="Crop and Draw").click()
    cv = page.locator("canvas.touch")
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300, "the editor")
    b = cv.bounding_box()
    k = b["width"] / 800
    def drag(x, y, u, v):
        page.mouse.move(b["x"] + x * k, b["y"] + y * k)
        page.mouse.down()
        page.mouse.move(b["x"] + (x + u) / 2 * k, b["y"] + (y + v) / 2 * k)
        page.mouse.move(b["x"] + u * k, b["y"] + v * k)
        page.mouse.up()
    status = page.locator("#dialog [role=status]")

    def seen():
        """Where the picture lies in the editor now, once it has stopped gliding."""
        page.wait_for_timeout(350)
        return [float(n) for n in cv.get_attribute("data-view").split(",")]

    def inside(x, y):
        v = seen()
        return b["x"] + (x - v[0]) * b["width"] / v[2], b["y"] + (y - v[1]) * b["width"] / v[2]

    def pull(x, y, u, v):
        """A drag in the picture's own measure, however far it is zoomed."""
        (a, c), (d, e) = inside(x, y), inside(u, v)
        page.mouse.move(a, c)
        page.mouse.down()
        page.mouse.move((a + d) / 2, (c + e) / 2)
        page.mouse.move(d, e)
        page.mouse.up()
    drag(200, 100, 600, 300)
    v = seen()
    assert 400 < v[2] < 520 and v[0] < 200 and v[0] + v[2] > 600, "zoomed to the frame, with a little around it: " + str(v)
    # An edge pulled past the side brings more of the picture into view.
    x, y = inside(600, 200)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(b["x"] + b["width"] + 20, y, steps=3)
    until(lambda: float(cv.get_attribute("data-view").split(",")[2]) > 560, "more of the picture")
    page.mouse.up()
    assert int(status.inner_text().split()[0]) > 440, status.inner_text()
    page.keyboard.press("Control+z")
    seen()
    page.mouse.move(*inside(400, 200))
    page.mouse.wheel(0, 400)
    assert seen()[2] > v[2] + 50, "the wheel zooms out"
    page.locator('#dialog button[aria-label^="Show the whole picture"]').click()
    assert seen()[2] == 800
    assert "400 × 200" in status.inner_text(), status.inner_text()
    drag(600, 300, 700, 350)  # by its corner
    assert "500 × 250" in status.inner_text(), status.inner_text()
    tool = lambda name: page.locator(f'#dialog button[aria-label^="{name}"]').click()
    for name in ("Crop", "Pen", "Highlighter", "Arrow", "Line", "Rectangle", "Ellipse", "Text"):
        until(lambda: page.locator(f'#dialog .seg button[aria-label^="{name}"] svg').evaluate("n => n.children.length && n.getBBox().width > 4"), "the icon of " + name)
    page.locator('#dialog .dot[title="Colour #ffee00"]').click()
    for name, at in (("Rectangle", (250, 130, 330, 200)), ("Arrow", (600, 300, 420, 180)), ("Ellipse", (500, 150, 650, 250)), ("Pen", (220, 300, 320, 320)), ("Highlighter", (450, 320, 650, 320))):
        tool(name)
        pull(*at)
    tool("Text")
    page.mouse.click(*inside(230, 220))
    page.keyboard.type("Move this")
    page.keyboard.press("Enter")
    assert page.locator(".touchtext").count() == 0
    if shots:
        page.locator("#dialog").screenshot(path=shots[0].replace(".png", "-touch.png"))
    page.evaluate("""() => { window.copied = null; navigator.clipboard.write = async all => { const m = await createImageBitmap(await all[0].getType('image/png')), c = document.createElement('canvas'), g = c.getContext('2d'); c.width = m.width; c.height = m.height; g.drawImage(m, 0, 0);
        window.copied = {size: [m.width, m.height], at: (x, y) => [...g.getImageData(x, y, 1, 1).data]}; }; }""")
    page.locator("#dialog button", has_text="Copy to Clipboard").click()
    until(lambda: page.evaluate("!!copied && !$('dialog').open"), "copied")
    assert page.evaluate("copied.size") == [500, 250]
    got = lambda x, y: page.evaluate("([x, y]) => copied.at(x, y)", [x, y])
    assert got(5, 5)[2] > 180 and got(495, 5)[0] > 180
    assert got(50, 60)[0] > 240 and got(50, 60)[1] > 220, "the yellow rectangle"
    # Undone once, only the text is gone; kept as a new file, the original stays.
    card.click(button="right")
    page.locator("#menu button", has_text="Crop and Draw").click()
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300, "the editor again")
    b = cv.bounding_box()
    tool("Crop")
    drag(0, 200, 400, 200)
    assert "400 × 400" in status.inner_text(), status.inner_text()
    page.keyboard.press("Control+z")
    seen()
    assert "800 × 400" in status.inner_text(), status.inner_text()
    page.keyboard.press("Control+y")
    page.locator("#dialog button", has_text="Add as a Second").click()
    until(lambda: page.locator("#doc .file", has_text="Screenshot 1, edited.png").count() == 1 and card.count() == 1, "kept beside the original")
    # A picture alone is just the picture: its name and icons come with a click on it, and go with a click elsewhere.
    about = card.locator(".about")
    page.locator("#doc .title").click()
    assert not about.is_visible() and page.locator("#doc .files .more").count() == 0
    card.click()
    until(about.is_visible, "its options")
    assert about.locator('button[aria-label="Add files to this page"]').is_visible() and "Screenshot 1.png" in about.inner_text()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-picked.png"))
    page.locator("#doc .title").click()
    page.wait_for_timeout(300)
    assert not about.is_visible(), page.evaluate("[document.activeElement.outerHTML.slice(0,200), picked?.n?.outerHTML.slice(0,200), [...document.querySelectorAll('.file')].map(n => n.className).join('|')]")
    # In the text: a frame is drawn, a click beside the window makes that the picture of the document.
    page.evaluate("""async () => { const c = document.createElement('canvas'), g = c.getContext('2d'); c.width = 800; c.height = 400; g.fillStyle = 'rgb(0,0,200)'; g.fillRect(0, 0, 400, 400); g.fillStyle = 'rgb(200,0,0)'; g.fillRect(400, 0, 400, 400);
        const b = await new Promise(r => c.toBlob(r)); await dropMedia({files: [[new File([b], 'Shot.png', {type: 'image/png'}), 'Shot.png']], folders: [], text: '', html: ''}, {body: document.querySelector('#doc .body'), before: null}); }""")
    img = page.locator("#doc .body img[data-file]")
    size = lambda: page.evaluate("() => { const n = document.querySelector('#doc .body img[data-file]'); return [n.alt, n.naturalWidth, n.naturalHeight]; }")
    until(lambda: img.count() == 1, "the picture in the text")
    first = img.get_attribute("data-file")
    img.click()
    until(lambda: page.locator(".picbar .about").is_visible(), "the options of a picture in the text")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-pickedtext.png"))
    page.locator('.picbar button[aria-label="Crop and draw"]').click()
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300, "the editor from the icon")
    b = cv.bounding_box()
    k = b["width"] / 800
    tool("Crop")
    drag(500, 100, 700, 200)
    if shots:
        page.wait_for_timeout(350)
        page.screenshot(path=shots[0].replace(".png", "-cropped.png"))
    page.mouse.click(5, 5)
    until(lambda: not page.evaluate("$('dialog').open") and size() == ["Shot, cropped.png", 200, 100], "the crop is the picture: " + str(size()))
    shown = lambda: page.locator("#doc .files .file .about b").all_text_contents()
    until(lambda: not any(n.startswith("Shot") for n in shown()), "the original is not shown a second time: " + str(shown()))
    # Opened again it is the original with that frame, which can be made larger; OK applies it.
    img.click(button="right")
    assert "Back to the Original" in entries(), entries()
    page.locator("#menu button", has_text="Crop and Draw").click()
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300, "the editor a third time")
    b = cv.bounding_box()
    assert "200 × 100" in status.inner_text() and seen()[2] < 300, status.inner_text()
    page.locator('#dialog button[aria-label^="Show the whole picture"]').click()
    pull(500, 150, 300, 150)
    assert "400 × 100" in status.inner_text(), status.inner_text()
    right, edge = page.locator("#dialog .okay").bounding_box(), page.locator("#dialog").bounding_box()
    assert edge["x"] + edge["width"] - right["x"] - right["width"] < 30, "OK is in the right corner"
    page.locator("#dialog .okay").click()
    until(lambda: size()[1:] == [400, 100], "the larger crop: " + str(size()))
    until(lambda: not any(n.startswith("Shot") for n in shown()), "one picture only: " + str(shown()))
    # The lines on its edges trim it where it stands, and bring back what was trimmed.
    page.wait_for_timeout(500)
    img.scroll_into_view_if_needed()
    img.click()
    lines_ = page.locator(".picedges i")
    until(lambda: lines_.count() == 4, "a line on each side")

    def trim(side, dx, dy, name=None):
        g = page.locator(".picedges ." + side).bounding_box()
        x, y = g["x"] + g["width"] / 2, g["y"] + g["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x + dx / 2, y + dy / 2)
        page.mouse.move(x + dx, y + dy)
        try:
            until(lambda: page.locator(".livecrop .cut").count() == 1, "the picture is trimmed as the line moves")
        except AssertionError:
            raise AssertionError(str((side, g, page.evaluate("([x, y]) => [document.elementFromPoint(x, y)?.outerHTML.slice(0, 200), trimming, $('say').textContent]", [x, y]))))
        if shots and name:
            page.screenshot(path=shots[0].replace(".png", name))
        page.mouse.up()
        until(lambda: page.locator(".livecrop").count() == 0 and lines_.count() == 4, "the new picture, still chosen: " + str(size()), 12)
        moved = page.evaluate("""async () => { const out = []; for (let k = 0; k < 45; k++) { const r = document.querySelector('.picedges')?.getBoundingClientRect(); const v = r ? Math.round(r.top) : null; if (!out.length || out.at(-1)[1] !== v) out.push([k, v]); await new Promise(requestAnimationFrame); } return out; }""")
        assert len(moved) == 1, "the page stays where it is after a trim: " + str((side, moved))
    copy_icon(page, img, shots)
    r = img.bounding_box()
    trim("e", -r["width"] / 4, 0, "-trim.png")
    assert size()[1:] == [300, 100], size()
    now = img.bounding_box()
    assert abs(now["width"] - r["width"] * .75) < 3 and abs(now["height"] - r["height"]) < 3, "nothing is scaled: " + str((r, now))
    trim("s", 0, -r["height"] / 2)
    assert size()[1:] == [300, 50], size()
    trim("s", 0, r["height"] / 2)
    trim("e", r["width"] / 4, 0)
    assert size()[1:] == [400, 100] and not page.evaluate("$('dialog').open"), size()
    until(lambda: not any(n.startswith("Shot") for n in shown()), "still one picture: " + str(shown()))
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")
    assert "width=" in page.evaluate("async () => (await api(path([...selected][0]))).page")
    # A click below the picture puts the cursor there, one line and no more, and a double click does too.
    page.locator("#doc .title").click()
    page.wait_for_timeout(700)
    img.scroll_into_view_if_needed()
    r = img.bounding_box()
    count = lambda: page.evaluate("document.querySelector('#doc .body').children.length")
    page.evaluate("() => { const b = document.querySelector('#doc .body'); while (b.lastElementChild.textContent === '' && !b.lastElementChild.querySelector('img')) b.lastElementChild.remove(); }")
    n = count()
    under = page.evaluate("([x, y]) => document.elementFromPoint(x, y).outerHTML.slice(0, 160)", [r["x"] + 20, r["y"] + r["height"] + 25])
    page.mouse.click(r["x"] + 20, r["y"] + r["height"] + 25)
    page.keyboard.type("After the picture")
    assert count() == n + 1 and page.evaluate("document.querySelector('#doc .body').lastElementChild.textContent") == "After the picture", under
    page.mouse.dblclick(r["x"] + r["width"] + 40, r["y"] + 30)
    page.keyboard.type("Between")
    assert count() == n + 2 and page.evaluate("[...document.querySelector('#doc .body').children].slice(-2).map(p => p.textContent)") == ["Between", "After the picture"]
    y = page.evaluate("document.querySelector('#doc .body').lastElementChild.getBoundingClientRect().bottom")
    page.mouse.dblclick(r["x"] + 30, y + 30)
    page.keyboard.type("Last")
    assert page.evaluate("document.querySelector('#doc .body').lastElementChild.textContent") == "Last" and count() == n + 3
    # Near the border of a window in the screenshot, a side of the crop snaps to it: by what the file says, or by what is seen.
    snapped = page.evaluate("""async () => {
        const c = document.createElement('canvas'), g = c.getContext('2d'); c.width = 900; c.height = 600; g.fillStyle = '#2a7d99'; g.fillRect(0, 0, 900, 600); g.fillStyle = '#333'; g.fillRect(203, 101, 400, 300); g.fillStyle = '#eee'; for (let k = 0; k < 9; k++) g.fillText('Some words in a window', 215, 130 + k * 20);
        const blob = await new Promise(r => c.toBlob(r)), seen = await snapsOf(blob, c, 900, 600), raw = new Uint8Array(await blob.arrayBuffer()), text = new TextEncoder().encode('PineSpeak windows\\0[[50,60,700,500,15],[10,10,890,590,3]]'), part = new Uint8Array(12 + text.length), v = new DataView(part.buffer);
        v.setUint32(0, text.length); v.setUint32(4, 0x74455874); part.set(text, 8);
        const told = await snapsOf(new Blob([raw.slice(0, 33), part, raw.slice(33)]), c, 900, 600);
        return {seen: seen.crop([197, 108, 596, 408], 'nesw', 12, 16), far: seen.crop([160, 60, 660, 460], 'nesw', 12, 16), told: told.crop([55, 66, 694, 505], 'nesw', 12, 16), one: told.crop([55, 66, 694, 505], 'n', 12, 16), at: told.windowAt(300, 300), none: seen.windowAt(300, 300)};
    }""")
    assert snapped == {"seen": [203, 101, 603, 401], "far": [160, 60, 660, 460], "told": [50, 60, 700, 500], "one": [55, 60, 694, 505], "at": [50, 60, 700, 500], "none": None}, snapped
    # Esc asks before it throws a crop away, and Cancel changes nothing.
    page.wait_for_timeout(300)
    img.dblclick()
    page.locator('#dialog button[aria-label="Crop and draw"]').click()
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300, "the editor a fourth time")
    b = cv.bounding_box()
    page.locator('#dialog button[aria-label^="Show the whole picture"]').click()
    pull(700, 150, 600, 150)
    page.keyboard.press("Escape")
    assert page.evaluate("$('dialog').open") and "Apply this?" in status.inner_text()
    page.keyboard.press("Escape")
    until(lambda: not page.evaluate("$('dialog').open"), "closed")
    assert size()[1:] == [400, 100]
    img.click(button="right")
    page.locator("#menu button", has_text="Back to the Original").click()
    until(lambda: size() == ["Shot.png", 800, 400] and img.get_attribute("data-file") == first, "the original again")
    with tempfile.TemporaryDirectory() as folder:
        film = Path(folder) / "f.webm"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=15:d=3", "-c:v", "libvpx", "-deadline", "realtime", "-b:v", "1M", str(film)], check=True, stdin=subprocess.DEVNULL)
        raw = base64.b64encode(film.read_bytes()).decode()
    page.evaluate("""async b64 => { const b = Uint8Array.from(atob(b64), c => c.charCodeAt(0)); await toBoard({files: [[new File([b], 'Clip.webm', {type: 'video/webm'}), 'Clip.webm']], folders: [], text: '', html: ''}, [...selected][0]); }""", raw)
    clip = page.locator("#doc .file", has_text="Clip.webm")
    until(lambda: clip.count() == 1, "the film on the page")
    clip.click(button="right")
    assert entries()[0] == "Crop, Cut and Draw...", entries()
    page.locator("#menu button", has_text="Crop, Cut").click()
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300 and page.locator("#dialog .trim").is_visible(), "the film editor")
    b = cv.bounding_box()
    k = b["width"] / 640
    drag(100, 60, 420, 240)
    assert "320 × 180" in status.inner_text(), status.inner_text()
    tool("Arrow")
    drag(150, 200, 350, 100)
    if shots:
        page.locator("#dialog").screenshot(path=shots[0].replace(".png", "-touchfilm.png"))
    page.locator("#dialog button", has_text="Add as a Second Film").click()
    until(lambda: page.locator("#doc .file", has_text="Clip, edited.mp4").count() == 1, "the new film", 60)
    size = page.locator("#doc .file", has_text="Clip, edited.mp4").locator("video").evaluate("async v => { if (!v.videoWidth) await new Promise(r => v.onloadedmetadata = r); return [v.videoWidth, v.videoHeight, v.duration]; }")
    assert size[:2] == [320, 180] and 2.5 < size[2] < 3.4, size
    # OK puts the cropped film where the first one was.
    clip.click(button="right")
    page.locator("#menu button", has_text="Crop, Cut").click()
    until(lambda: cv.count() == 1 and cv.bounding_box()["width"] > 300, "the film editor again")
    b = cv.bounding_box()
    tool("Crop")
    pull(320, 60, 600, 240)
    page.locator("#dialog .okay").click()
    until(lambda: page.locator("#doc .file", has_text="Clip, cropped.mp4").count() == 1 and clip.count() == 0, "the cropped film instead of the first", 60)
    # PineLink leaves an entry and its screenshot to draw on.
    fid = page.evaluate("items.get([...selected][0]).files.find(f => f.name === 'Screenshot 1.png').id")
    page.evaluate("fid => openLeft({id: 'capture:nabu_t1', draw: fid})", fid)
    until(lambda: cv.count() == 1, "the editor opens by itself")
    page.keyboard.press("Escape")
    # The microphone's menu: a switch, and what happens with the picture.
    page.evaluate("""() => { mutes = {enabled: false, microphone: true, screenshot: true, screenshot_then: 'paste', supported: true}; window.told = []; muteNow = async s => { if (s) told.push(s); }; menu(300, 100, hearMenu()); }""")
    until(lambda: "Screenshot With Each Prompt" in entries(), "the switch")
    all_, lines = entries(), page.locator("#menu hr").count()
    assert all_.index("Screenshot With Each Prompt") == 4 and all_[5:9] == ["Paste It Right After the Words", "Leave It on the Clipboard", "Only Keep It on the Page", "Open It to Crop and Draw"] and lines in (2, 3), (lines, all_)
    if shots:
        page.locator("#menu").screenshot(path=shots[0].replace(".png", "-shotmenu.png"))
    page.locator("#menu button", has_text="Only Keep It").click()
    until(lambda: page.evaluate("told") == [{"screenshot_then": "keep"}], "the choice")


def web_videos(page, app, shots, folder):
    """A link to a video of any site: its title, playing it, a right-click, and the video and its sound in the page. The downloader is a stand-in."""
    import shutil as files
    fake = folder / "fake.py"
    fake.write_text(f"""import json, subprocess, sys
from pathlib import Path
a = sys.argv[1:]
if "--version" in a: print("new"); raise SystemExit
if "--dump-single-json" in a: print(json.dumps({{"title": "A film from elsewhere", "duration": 3, "url": "x"}})); raise SystemExit
sound = "-x" in a
out = Path(a[a.index("-o") + 1].replace("%(ext)s", "mp3" if sound else "mp4"))
subprocess.run([{files.which("ffmpeg")!r}, "-loglevel", "error", *([] if sound else ["-f", "lavfi", "-i", "testsrc=s=320x180:d=3:r=10"]), "-f", "lavfi", "-i", "sine=440:duration=3", *([] if sound else ["-pix_fmt", "yuv420p"]), str(out)], check=True)
print("T A film from elsewhere"); print("F " + str(out))
""")
    web = app.state.videos
    web.program, web.inside = [sys.executable, str(fake)], True
    web.site = lambda url: "niconico" if "nicovideo.jp/watch" in url else None

    async def newest(early=False, every=0):
        return False
    web.update = newest
    app.state.store.save_capture("nabu_w1", "nabu", [("nabu_w1", "Look at this film from another site")], complete=True, started_at=time.time())
    page.evaluate("day = null; load()")
    page.locator("#rows .row", has_text="another site").click()
    body, film = page.locator("#doc .body"), page.locator("#films .film")
    body.click()
    page.keyboard.press("Control+End")
    for line in ("https://www.nicovideo.jp/watch/sm533458?utm_source=chatgpt.com", "after the film", "https://example.com/clip/7"):
        page.keyboard.press("Enter")
        page.keyboard.type(line)
    until(lambda: film.count() == 1 and "A film from elsewhere" in film.inner_text(), "its title in the page")
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")
    if shots:
        page.screenshot(path=shots[0])
    names = lambda: page.locator("#menu button").all_inner_texts()  # noqa: E731
    film.click(button="right", position={"x": 60, "y": 60})
    until(lambda: any("Extract the Video" in n for n in names()), names)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-menu.png"))
    page.keyboard.press("Escape")
    film.click(position={"x": 150, "y": 90})
    until(lambda: page.evaluate("[...document.querySelectorAll('#films video')].some(v => v.videoWidth === 320 && v.currentTime > .2)"), "it plays in the page")
    page.locator(".filmbar button").first.click()
    page.locator("#menu button", has_text="Extract the Sound").click()
    until(lambda: page.locator("#doc .file", has_text="A film from elsewhere.mp3").count() == 1, "its sound in the page")
    page.locator(".filmbar button").first.click()
    page.locator("#menu button", has_text="Extract the Video").click()
    until(lambda: page.evaluate("items.get([...selected][0]).files.some(f => f.name.endsWith('.mp4'))"), "the film itself in the page")
    # A site that is not known: the link's own menu asks.
    spot = page.evaluate("""() => { const w = document.createTreeWalker($('doc').querySelector('.body'), 4); let n; while ((n = w.nextNode())) if (n.data.includes('example.com')) { const r = document.createRange(); r.selectNodeContents(n); r.startContainer.parentElement.scrollIntoView({block: 'center'}); const b = r.getBoundingClientRect(); return [b.x + 20, b.y + b.height / 2]; } }""")
    page.mouse.click(*spot, button="right")
    until(lambda: any("Show It as a Video" in n for n in names()), names)
    page.locator("#menu button", has_text="Show It as a Video").click()
    until(lambda: film.count() == 2, "a player for it as well")
    if shots:
        page.wait_for_timeout(400)
        page.screenshot(path=shots[0].replace(".png", "-after.png"))


def films_and_learning(page, app, shots):
    """A player under a video link, out of the way of a selection, and words learned from a correction."""
    from pinespeak import learning
    learning.dictionary = lambda: frozenset("i want an player on the page inline video".split())
    page.route("**/*youtube-nocookie.com/**", lambda r: r.fulfill(body="<body style='background:#345'>player", content_type="text/html"))
    app.state.store.save_capture("nabu_f1", "nabu", [("nabu_f1", "I want an M-Line video player on the page")], complete=True, started_at=time.time())
    page.click('#tabs >> text="Home"')
    page.evaluate("day = null; load()")
    page.locator("#rows .row", has_text="M-Line").click()
    body, film = page.locator("#doc .body"), page.locator("#films .film")
    body.click()
    page.keyboard.press("Control+End")
    for line in ("https://www.youtube.com/watch?v=HZ2VmKjxFn8&t=1m5s", "after the video"):
        page.keyboard.press("Enter")
        page.keyboard.type(line)
    until(lambda: film.count() == 1 and film.is_visible(), "a player")
    assert film.get_attribute("src") == "https://www.youtube-nocookie.com/embed/HZ2VmKjxFn8?rel=0&start=65"
    box = lambda text: page.evaluate("""t => { const w = document.createTreeWalker($('doc').querySelector('.body'), 4); let n;
        while ((n = w.nextNode())) if (n.data.includes(t)) { const r = document.createRange(); r.selectNodeContents(n); const b = r.getBoundingClientRect(); return [b.x, b.y, b.width, b.height]; } }""", text)
    page.evaluate("$('page').scrollTop = 0")
    page.wait_for_timeout(100)
    link, after, at = box("youtube"), box("after the"), film.bounding_box()
    assert link[1] + link[3] <= at["y"] and at["y"] + at["height"] <= after[1], (link, at, after)
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-film.png"))
    # Dragging a selection takes the player away, and only words and links are copied. It is back once nothing is selected.
    first = box("M-Line")
    page.mouse.move(first[0] + 2, first[1] + 8)
    page.mouse.down()
    page.mouse.move(first[0] + 60, first[1] + 10, steps=4)
    until(lambda: not film.is_visible(), "hidden while dragging")
    end = box("after the")
    assert abs(box("M-Line")[1] - first[1]) < 2 and end[1] < after[1] - 200, (first, end)
    page.mouse.move(end[0] + end[2] + 5, end[1] + 10, steps=4)
    page.mouse.up()
    page.wait_for_timeout(150)
    assert not film.is_visible()
    page.keyboard.press("Control+c")
    copied = page.evaluate("navigator.clipboard.readText()")
    assert "watch?v=HZ2VmKjxFn8" in copied and "after the video" in copied and "player\n" not in copied.replace("video player", ""), copied
    page.keyboard.press("ArrowLeft")
    until(lambda: film.is_visible(), "the player is back")
    page.mouse.dblclick(first[0] + 5, first[1] + 8)
    page.wait_for_timeout(150)
    assert film.is_visible(), "a word elsewhere does not hide it"
    # Correct the word by typing, go to another page: it is learned, and can be taken back.
    page.evaluate("""() => { const b = $('doc').querySelector('.body'), n = document.createTreeWalker(b, 4).nextNode(); getSelection().setBaseAndExtent(n, 10, n, 16); }""")
    page.keyboard.type("inline")
    assert "an inline video" in body.inner_text(), body.inner_text()
    page.locator("#rows .row").last.click()
    page.locator("#learned", has_text="inline").wait_for()
    assert app.state.store.apply_saved_vocabulary("a new M-Line list") == "a new inline list"
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-learned.png"))
    page.click("#learned >> text=Undo")
    until(lambda: app.state.store.get_vocabulary() == [], "taken back")
    assert film.count() == 0


def quick_board(browser, port, root, shots, problems):
    """Paste and drop anything in PineShare, through a real PineLink, and take it out again."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from http.server import ThreadingHTTPServer
    from pinelink import pinelink_service as link
    import types
    copied = []
    link.pinelink_data_dir = lambda: root / "pc"
    service = types.SimpleNamespace(spark=link.SparkClient(f"http://127.0.0.1:{port}", "t" * 20, "/api/v1/pinespeak"), config={}, library_backup=None, asr=types.SimpleNamespace(ready=False, loading=False, model="", provider="", execution_providers=[], ms_per_audio_sec=0, error="", snapshot=dict, discover_all=list), voice_request=lambda *a: (200, {"supported": False}), capture_mute_request=lambda body: {"ok": True, "enabled": True, "microphone": True, "supported": True},
                                    _files_to_clipboard=lambda paths: copied.append(paths) or True,
                                    _safe_part=link.PineLinkService._safe_part, _long=link.PineLinkService._long)
    for name in ("copy_board_files", "_fetch_board_file"):
        setattr(service, name, types.MethodType(getattr(link.PineLinkService, name), service))
    front = ThreadingHTTPServer(("127.0.0.1", 0), link.make_handler(service))
    threading.Thread(target=front.serve_forever, daemon=True).start()
    context = browser.new_context(viewport={"width": 1400, "height": 860}, permissions=["clipboard-read", "clipboard-write"], accept_downloads=True)
    page = context.new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" and "/notebook" in str(m.location) else None)
    page.add_init_script("if(location.hostname==='127.0.0.1')try{localStorage.setItem('notebook.moved','done')}catch{}")
    page.goto(f"http://127.0.0.1:{front.server_address[1]}/notebook")
    rows, quick, said = page.locator("#rows .row"), page.locator("#quick"), page.locator("#say")
    until(lambda: rows.count() == 5, "the newest day")
    if "--lines" in sys.argv:
        rebuild(page, shots)
        problems[:] = [p for p in problems if "status of 502" not in p]  # refused on purpose
        insertion_lines(page, shots)
        context.close()
        front.shutdown()
        return
    box, side = quick.bounding_box(), page.locator("#side").bounding_box()
    assert "PineShare" in quick.inner_text() and abs(box["y"] + box["height"] - side["y"] - side["height"]) < 12, (box, side)
    # Only pointing at it: Ctrl+V keeps a link, and the page that was open stays open.
    rows.first.click()
    shown = page.locator("#doc .title").input_value()
    page.evaluate("navigator.clipboard.writeText('https://example.com/a?b=1')")
    quick.hover()
    page.keyboard.press("Control+V")
    until(lambda: "In PineShare: example.com/a?b=1" in said.inner_text(), "link kept")
    assert page.locator("#doc .title").input_value() == shown
    until(lambda: quick.locator(".n").inner_text() == "1", "counted")
    # Selected with a click: its entries are listed, and a copied picture opens as a page.
    quick.click()
    until(lambda: rows.count() == 1 and page.locator("#listTitle").inner_text() == "PineShare", "its list")
    page.mouse.move(900, 500)
    page.evaluate("""async()=>{const c=document.createElement('canvas');c.width=320;c.height=180;const g=c.getContext('2d');g.fillStyle='#2f5a43';g.fillRect(0,0,320,180);g.fillStyle='#fff';g.fillRect(40,40,90,90);
      const b=await new Promise(d=>c.toBlob(d,'image/png'));await navigator.clipboard.write([new ClipboardItem({'image/png':b})]);}""")
    page.keyboard.press("Control+V")
    until(lambda: rows.count() == 2, "picture kept")
    until(lambda: page.locator("#doc .file img").evaluate("n => n.naturalWidth") == 320, "picture shown")
    assert page.locator("#doc .title").input_value().startswith("Picture 20")
    # Files dropped on it, several at once, of any kind and larger than other requests may be.
    drop = """([where, names, big]) => { const d = new DataTransfer(); for (const n of names) d.items.add(new File([n.endsWith('.blend') ? new Uint8Array(big) : 'words in ' + n], n));
      const n = document.querySelector(where); for (const t of ['dragenter', 'dragover', 'drop']) n.dispatchEvent(new DragEvent(t, {dataTransfer: d, bubbles: true, cancelable: true})); }"""
    page.evaluate(drop, ["#quick", ["robot.blend", "robot.fbx", "readme.txt"], 6_000_000])
    until(lambda: "3 files" in said.inner_text(), "three files")
    until(lambda: page.locator("#doc .file").count() == 3 and rows.count() == 3, "one entry with three files")
    named = lambda name: page.locator("#doc .file", has_text=name)
    assert "6.0 MB" in named("robot.blend").inner_text()
    # It is a page: write on it, add to it, take from it.
    page.locator("#doc .body").click()
    page.keyboard.type("Robot parts")
    until(lambda: "Saved" in page.locator("#saved").inner_text(), "Saved")
    page.evaluate(drop, ["#doc .sec", ["late.zip"], 1])
    until(lambda: page.locator("#doc .file").count() == 4, "added to the open page")
    assert page.locator("#doc .body").inner_text().strip() == "Robot parts"
    named("robot.blend").get_by_label("Copy the file, to paste in a folder or program").click()
    until(lambda: copied, "file copied")
    assert Path(copied[0][0]).name == "robot.blend" and Path(copied[0][0]).stat().st_size == 6_000_000
    rows.first.focus()
    page.keyboard.press("Control+C")
    until(lambda: len(copied) == 2 and len(copied[1]) == 4, "all four copied from the list")
    with page.expect_download() as got:
        named("readme.txt").get_by_label("Save to Downloads").click()
    assert Path(got.value.path()).read_text() == "words in readme.txt"
    if shots:
        rows.nth(1).click()
        rows.first.click(modifiers=["Control"])
        page.wait_for_timeout(300)
        page.screenshot(path=shots[0].replace(".png", "-both.png"))
        rows.first.click()
        quick.hover()
        page.screenshot(path=shots[0])
    named("late.zip").get_by_label("Delete this file").click()
    page.click("#dialog >> text=Delete >> nth=-1")
    until(lambda: page.locator("#doc .file").count() == 3, "file deleted")
    # Typing elsewhere is never taken by the board.
    page.evaluate("navigator.clipboard.writeText(' and arms')")
    page.locator("#doc .body").click()
    page.keyboard.press("Control+End")
    page.keyboard.press("Control+V")
    until(lambda: page.locator("#doc .body").inner_text().strip() == "Robot parts and arms", "pasted into the page")
    assert rows.count() == 3
    rows.last.click()
    assert page.locator("#doc >> text=Open link").count() == 1
    # A dropped folder is one entry that keeps its shape.
    page.evaluate("""() => { const file = (name, words) => ({name, isDirectory: false, isFile: true, file: done => done(new File([words], name))});
      const dir = (name, all) => ({name, isDirectory: true, createReader: () => { let given = false; return {readEntries: done => { done(given ? [] : all); given = true; }}; }});
      const top = dir('DocBox kit', [file('setup.exe', 'MZ'), file('mix.m3u', 'song'), dir('songs', [1, 2, 3, 4, 5, 6].map(n => file(n + '.mp3', 'la'.repeat(n))))]);
      void toBoard({files: [], folders: [top], text: '', html: ''}); }""")
    until(lambda: rows.count() == 4 and "8 files" in page.locator("#doc .file").inner_text(), "folder kept as one")
    page.get_by_label("Show what is in DocBox kit").click()
    until(lambda: "songs/6.mp3" in page.locator("#doc .inside").inner_text(), "its files listed")
    # The copy icon marks what came through the board; it lists all of it, and goes back.
    page.locator("#views .row", has_text="All requests").click()
    until(lambda: rows.count() > 4, "everything")
    many, marked = rows.count(), page.locator("#rows .do.copied")
    assert marked.count() == 4 and rows.filter(has_text="DocBox menu").locator(".copied").count() == 0
    if shots:
        page.mouse.move(900, 500)
        page.screenshot(path=shots[0].replace(".png", "-signs.png"))
    marked.last.click()
    until(lambda: rows.count() == 4 and page.locator("#listTitle").inner_text() == "PineShare", "only the board")
    marked.first.click()
    until(lambda: rows.count() == many and page.locator("#listTitle").inner_text() == "All requests", "back again")
    # What was dictated about it shows it at the bottom, with the words that say so.
    page.locator("#views .row", has_text="All requests").click()
    page.locator("#rows .row", has_text="DocBox menu").click()
    ref = page.locator("#doc .refs .ref")
    until(lambda: ref.count() == 1 and "said: doc box" in ref.inner_text(), "referenced")
    page.locator("#doc .refs [aria-label='How references are matched']").click()
    page.locator("#dialog [value=exact]").check()
    page.click("#dialog >> text=Save")
    until(lambda: ref.count() == 0, "the whole name, DocBox kit, was not said")
    page.locator("#doc .refs [aria-label='How references are matched']").click()
    page.locator("#dialog [value=balanced]").check()
    page.click("#dialog >> text=Save")
    until(lambda: ref.count() == 1, "referenced again")
    ref.locator("summary").click()
    until(lambda: "8 files" in ref.inner_text() and ref.locator(".word").count() >= 1, "expanded")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-refs.png"))
    ref.get_by_label("Another word for this, then Enter").fill("opens faster")
    page.keyboard.press("Enter")
    until(lambda: "opens faster" in ref.locator("summary").inner_text(), "matched on the new word")
    ref.get_by_text("Not about this").click()
    until(lambda: ref.count() == 0 and page.locator("#doc .refs >> text=Put back DocBox kit").count() == 1, "taken off")
    page.click("#doc .refs >> text=Put back DocBox kit")
    until(lambda: ref.count() == 1, "back")
    ref.get_by_text("Open entry").click()
    until(lambda: page.locator("#doc .title").input_value() == "DocBox kit" and "Mentioned in" .lower() in page.locator("#doc .refs").inner_text().lower(), "entry says where")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-entry.png"))
    context.close()
    front.shutdown()


def coming_home(page, store, shots):
    """The sign at the top turns while recordings come off the pendant, then offers them."""
    sign, now = page.locator("#sync"), time.time()

    def job(n, kind, state, **more):
        with store.connection() as db:
            db.execute("INSERT OR REPLACE INTO jobs(id,kind,session_id,dedupe,state,created_at,updated_at,available_at) VALUES(?,?,?,?,?,?,?,?)", (f"{kind}{n}", kind, f"s{n}", f"{kind}{n}", state, now, time.time(), now))
    assert not sign.is_visible() and page.title() == "PineNote"
    for n in range(3):
        job(n, "sync", "synchronizing" if n == 0 else "queued")
    until(lambda: "Copying from the pendant, 1 of 3" in sign.inner_text(), "copying", 8)
    assert page.title() == "PineNote: Copying from the pendant, 1 of 3"
    assert page.evaluate("getComputedStyle(document.querySelector('#sync svg')).animationName") == "turn"
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-sync.png"))
    box = sign.bounding_box()
    talk = page.locator("#micTop").bounding_box()
    assert abs(talk["x"] + talk["width"] / 2 - 700) < 2 and talk["x"] + talk["width"] <= box["x"] < 740, (talk, box)  # beside the microphone in the middle
    page.set_viewport_size({"width": 1000, "height": 860})
    assert page.evaluate("[...document.querySelectorAll('#tabs>*')].map(n=>n.getBoundingClientRect()).every((r,i,a)=>!i||r.left>=a[i-1].right-1)"), "nothing covers anything"
    page.set_viewport_size({"width": 1400, "height": 860})
    for n in range(3):
        job(n, "sync", "completed")
    job(2, "transcribe", "transcribing")
    until(lambda: "Writing down what you said, 3 of 3" in sign.inner_text(), "writing")
    job(2, "transcribe", "completed")
    until(lambda: "3 new recordings ready" in sign.inner_text() and "going" not in sign.get_attribute("class"), "ready")
    sign.click()
    until(lambda: not sign.is_visible() and page.title() == "PineNote", "put away")
    if page.locator("#logPanel").is_visible():
        page.click("#logLast")
    with store.connection() as db:
        db.execute("DELETE FROM jobs")


def failed_captures(page, store, shots):
    """The dot lists stray captures by kind, to look over, keep or delete at once."""
    rows, dot, bar, now = page.locator("#rows .row"), page.locator("#failed"), page.locator("#failbar"), time.time()
    for n, words in enumerate(["Thank you.", "Okay.", "*clap*", ".", "Hmm.", "Thank you.", "So in the..."]):
        store.save_capture(f"f{n}", "nabu", [("s", words)], started_at=now - 5 * 86400 + n)
    until(lambda: dot.is_visible() and "Show 7 probably" in dot.get_attribute("title"), "counted")
    title, had = page.locator("#listTitle").inner_text(), rows.count()
    dot.click()
    until(lambda: rows.count() == 7 and page.locator("#listTitle").inner_text() == "Failed captures", "listed")
    assert [t for t in page.locator("#rows .group .t").all_inner_texts()] == ["Silence (1)", "Noises (1)", "One word (2)", "Two words (2)", "Cut off (1)"]
    if shots:
        rows.first.hover()
        page.screenshot(path=shots[0].replace(".png", "-failed.png"))
    # One is meant; it is kept, and one kind is left out.
    rows.filter(has_text="Hmm.").hover()
    rows.filter(has_text="Hmm.").get_by_label("Keep this one").click()
    until(lambda: rows.count() == 6, "kept")
    bar.get_by_text("Two words 2").click()
    until(lambda: rows.count() == 4 and "Delete all 4" in bar.inner_text(), "left out")
    page.get_by_label("Delete these 1: Noises").click()
    page.click("#dialog .danger")
    until(lambda: rows.count() == 3, "noises gone")
    bar.locator(".danger").click()
    assert "Delete 3 notes?" in page.locator("#dialog").inner_text() and "So in the..." in page.locator("#dialog").inner_text()
    page.click("#dialog .danger")
    until(lambda: rows.count() == 0 and "Deleted 3 notes" in page.locator("#say").inner_text(), "gone at once")
    bar.get_by_text("Two words 2").click()
    until(lambda: rows.count() == 2, "listed again")
    dot.click()
    until(lambda: page.locator("#listTitle").inner_text() == title and rows.count() == had and not bar.is_visible(), "back to the list")
    with store.connection() as db:
        assert db.execute("SELECT count(*) FROM prompts WHERE id LIKE 'capture:f%'").fetchone()[0] == 3
    page.evaluate("api('/notebook/delete',{ids:['capture:f0','capture:f4','capture:f5']}).then(load)")
    until(lambda: "No failed" in (dot.get_attribute("title") or ""), "none left")
    page.evaluate("done.length=0;turns()")


def popups(page, shots):
    """Lists open towards the side with room, stay inside the window, and close with a click beside them."""
    pop, dialog = page.locator("#pop"), page.locator("#dialog")
    box = lambda n: n.evaluate("n => { const r = n.getBoundingClientRect(); return [r.top, r.bottom, r.left, r.right, innerHeight, innerWidth]; }")

    def inside(what, n):
        top, bottom, left, right, high, wide = box(n)
        assert top >= 0 and left >= 0 and bottom <= high and right <= wide, (what, top, bottom, left, right, high, wide)
    page.locator("#rows .row").first.click()
    for size in ((1400, 860), (900, 620), (900, 400)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.evaluate("$('ribbon').scrollLeft=0;lettersDialog(null)")
        for k in (0, 1):
            button = dialog.locator("button[aria-haspopup=listbox]").nth(k)
            button.click()
            until(lambda: pop.locator(".row").count() > 5, "the fonts")
            page.wait_for_timeout(150)
            inside(f"fonts {size} {k}", pop)
            p, b = box(pop), box(button)
            assert p[1] <= b[0] + 1 or p[0] >= b[1] - 1 or size[1] == 400, ("covers its button", size, p, b)
            assert p[1] - p[0] > 150, ("too small to read", p)
            if shots and size[1] == 620 and k == 0:
                page.screenshot(path=str(Path(shots[0]).with_name("popup.png")))
            page.keyboard.type("Aptos")
            until(lambda: pop.locator(".row").count() == 1, "one font left")
            page.wait_for_timeout(60)
            inside("one font", pop)
            p, b = box(pop), box(button)
            assert min(abs(p[1] - b[0]), abs(p[0] - b[1])) < 6, ("away from its button", p, b)
            page.mouse.click(*(lambda r: (r[2] + 60, r[0] + 14))(box(dialog)))  # the window's own heading
            until(pop.is_hidden, "a click away closes the list")
            assert dialog.evaluate("d => d.open")
        page.mouse.click(5, size[1] // 2)
        until(lambda: not dialog.evaluate("d => d.open"), "a click beside closes the window")
    page.set_viewport_size({"width": 1400, "height": 860})
    # A menu from a button at the very bottom opens upwards.
    page.evaluate("""() => { const b = document.createElement('button'); b.id = 'low'; b.textContent = 'low'; b.style.cssText = 'position:fixed;left:700px;bottom:4px;z-index:9'; document.body.append(b);
      b.onclick = () => drop(b, Array.from({length: 9}, (_, k) => ['Choice ' + k, 'page', () => {}])); }""")
    page.click("#low")
    inside("menu", page.locator("#menu"))
    assert box(page.locator("#menu"))[1] <= box(page.locator("#low"))[0], "above its button"
    page.mouse.click(700, 300)
    until(page.locator("#menu").is_hidden, "a click away closes the menu")
    page.evaluate("$('low').remove()")
    # Copied words answer with a shockwave, harder with every quick click, and stand exactly as before afterwards.
    look = lambda: page.locator("#doc .sec").first.screenshot()
    page.mouse.move(5, 500)
    before = look()
    page.evaluate("async () => { window.hit = 0; for (let k = 0; k < 4; k++) { shock($('doc').querySelector('.sec'), '.when,textarea,.files'); await new Promise(r => setTimeout(r, 90)); } hit = [...shocks.values()][0].hits; }")
    assert page.evaluate("hit") == 4 and page.locator("canvas.shock").count() == 1 and look() != before
    until(lambda: page.locator("canvas.shock,.shocked").count() == 0, "the letters are back")
    assert look() == before, "something moved for good"
    # Typed words are not thrown away by a stray click.
    page.click('#tabs >> text="Help"')
    page.click("#commands")
    dialog.get_by_role("button", name=re.compile("New|Add")).first.click()
    field = dialog.locator("input:not([type]),input[type=text],textarea").first
    field.fill("")
    field.type("half a command")
    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    page.mouse.click(5, 400)
    until(lambda: asked, "asks first")
    assert dialog.evaluate("d => d.open")
    page.once("dialog", lambda d: d.accept())
    page.mouse.click(5, 400)
    until(lambda: not dialog.evaluate("d => d.open"), "closed after yes")
    page.click('#tabs >> text="Home"')


def changelog(page, shots):
    """The Pendant tab: every firmware version at the side, what changed in it on the page. Help: PineSpeak's own changes."""
    rows, chron, versions = page.locator("#rows .row"), page.locator("#chron"), page.locator("#chronList .vers")
    rows.first.click()
    page.click('#tabs >> text="Pendant"')
    until(lambda: versions.count() >= 9, "the versions")
    names = [t.strip() for t in page.locator("#chronList .vers b").all_inner_texts()]
    assert names == sorted(names, key=lambda v: [int(n) for n in v.split(".")], reverse=True) and names[-1] == "1.0.0", names
    until(lambda: chron.locator("h1").count() == 1, "the newest one")
    assert versions.first.get_attribute("aria-selected") == "true"
    one = lambda v: (page.locator("#chronList .vers", has_text=v).first.click(), until(lambda: v in chron.locator("h1 small").inner_text(), v))
    one("1.0.8")
    until(lambda: chron.locator(".when").count() == 1, "the clock")
    text = chron.inner_text()
    for words in ("Listens from the moment you press", "What changed", "How it works", "What to expect", "The requests behind it", "The code", "Where the firmware comes from", "How it is put together", "not a syllable can be missed", "99.8 %"):
        assert words in text, words
    assert "**" not in text and "`" not in text and "##" not in text
    chron.locator("details", has_text="audio.c").first.locator("summary").click()
    until(lambda: chron.locator("details[open] .add").count() > 200, "the change of the code")
    assert "early_buf" in chron.locator("details[open] pre").inner_text()
    chron.locator("details[open] summary").click()
    if shots:
        page.screenshot(path=shots[0])
    one("1.0.2")
    faces = chron.locator(".glyphs canvas")
    until(lambda: faces.count() == 10, "the faces")
    lit = lambda: page.evaluate("[...document.querySelectorAll('#chron .glyphs canvas')].map(c => { const d = c.getContext('2d').getImageData(0, 0, 88, 48).data; let n = 0; for (let k = 0; k < d.length; k += 4) n += d[k] > 100; return n; })")
    until(lambda: min(lit()) > 60, "every face is drawn")
    first = lit()
    until(lambda: lit() != first, "they move")
    if shots:
        page.wait_for_timeout(1500)
        page.screenshot(path=shots[0].replace(".png", "-faces.png"))
    page.keyboard.press("ArrowDown")
    until(lambda: "1.0.1" in chron.locator("h1 small").inner_text(), "the arrow keys go on")
    for size in ((1400, 860), (1000, 700)):
        page.set_viewport_size({"width": size[0], "height": size[1]})
        until(lambda: page.evaluate("document.querySelector('#chron .when').moves.every(a => a.playState === 'finished')"), "the clock stands")
        assert page.evaluate("$('chron').scrollWidth <= $('chron').clientWidth && $('chronList').scrollWidth <= $('chronList').clientWidth"), (size, page.evaluate("(() => { const b = k => { const p = $(k), r = p.getBoundingClientRect(); return [k, p.scrollWidth, p.clientWidth, ...[...p.querySelectorAll('*')].filter(n => n.getBoundingClientRect().right > r.right - 6).slice(0, 6).map(n => n.tagName + '.' + n.className + ' ' + Math.round(n.getBoundingClientRect().right - r.left))]; }; return [b('chron'), b('chronList')]; })()"))
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-narrow.png"))
    page.set_viewport_size({"width": 1400, "height": 860})
    # The requests come back with any other tab, a list at the side, or a search, and nothing is chosen anew.
    page.click('#tabs >> text="Home"')
    until(chron.is_hidden, "back to the page")
    assert rows.first.get_attribute("aria-selected") == "true" and page.evaluate("!$('page').inert")
    page.click('#tabs >> text="Pendant"')
    until(lambda: versions.count() >= 9, "again")
    page.locator("#views .row", has_text="All requests").click()
    until(chron.is_hidden, "a list at the side")
    page.click("#firmware")
    until(chron.is_visible, "the button")
    page.click('#tabs >> text="Help"')
    until(chron.is_hidden, "another tab")
    page.click("#changelog")
    until(lambda: versions.count() >= 3 and chron.locator("h3").count() > 3, "PineSpeak's own changes")
    assert "Co-Authored-By" not in chron.inner_text()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-changes.png"))
    page.click('#tabs >> text="Home"')


def manual_folder(root):
    """The firmware's source as it lies on Spark, with a small manual; or the real one, from NOTEBOOK_FIRMWARE."""
    real = os.environ.get("NOTEBOOK_FIRMWARE")
    folder = Path(real) if real else root / "firmware-source"
    if not real:
        for name, text in {
            "docs/product/overview.md": "---\ndescription: x\n---\n# The Clip\n\nIt has **two** microphones. See [Wi-Fi](../guide/wifi.md#the-modes) and [the code](../../applications/clip/src/main.c).\n\n<figure>\n  <img src=\"../assets/one.svg\" alt=\"One\">\n  <figcaption>A drawing.</figcaption>\n</figure>\n",
            "docs/guide/wifi.md": "# Wi-Fi\n\n" + "Words.\n\n" * 60 + "## The modes\n\n| Mode | What |\n|---|---|\n| `on\\|off` | An <img src=x onerror=alert(1)> access point |\n\n1. One\n   - deeper\n2. Two\n\n```c\nint a;\n\nint b;\n```\n\n> A note\n\n## The end\n\nzebra\n",
            "docs/assets/one.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="100"><rect width="300" height="100" fill="#396"/></svg>',
            "applications/clip/VERSION": "VERSION_MAJOR = 1\nVERSION_MINOR = 0\nPATCHLEVEL = 8\n",
            "applications/clip/src/main.c": "/* The start */\n#include <a.h>\n\nstatic int help(int a)\n{\n\treturn a; // yes\n}\n" + "\n" * 300 + "int main(void)\n{\n\tprintk(\"hello\");\n}\n",
            "applications/clip/include/audio.h": "int audio_start(void);\n"}.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(text, encoding="utf-8")
    from pinespeak import firmware
    firmware.FirmwareLog._source = lambda self: ("1.0.8", folder)


def people(page, app, shots):
    """Words typed to a person: their picture and name in the list, on the page, under the clock and among the icons."""
    sid, window = time.strftime("%Y%m%d%H%M%S", time.gmtime(time.time() - 60)), "@Kim Lee-Montgomery - Discord"
    app.state.store.save_capture(sid, "clip", [("s", "See you at the pines tonight, bring the good microphone")], started_at=time.time() - 60)
    with app.state.store.connection() as db:
        pid = db.execute("SELECT id FROM prompts WHERE text LIKE 'See you%'").fetchone()[0]
        db.execute("INSERT INTO dictation_traces(session_id,created_at,updated_at,target_app,client_name,delivery_mode,status) VALUES(?,1,1,?,'PineBox@DESK','inserted','delivered')", (sid, window))
    page.evaluate("day = null; load()")
    row = page.locator('#rows .row[data-id="' + pid + '"]')
    until(lambda: row.locator("span.person").count() == 1 and row.locator(".prog").count() == 1, "the program and a letter in the list")
    assert "Kim Lee" not in row.inner_text()
    page.evaluate("document.querySelector('.list').classList.add('words')")  # with the icons switched off, a chat still says where and with whom
    assert row.locator(".prog").is_visible() and row.locator(".person").is_visible()
    page.evaluate("document.querySelector('.list').classList.remove('words')")
    page.evaluate("""async () => { const c = document.createElement('canvas'), g = c.getContext('2d'); c.width = c.height = 40; g.fillStyle = '#d95926'; g.fillRect(0, 0, 40, 40); g.fillStyle = '#ffe0b0'; g.beginPath(); g.arc(20, 17, 9, 0, 7); g.arc(20, 42, 15, 0, 7); g.fill();
      await api('/notebook/people', {window: '@Kim Lee-Montgomery - Discord', icon: c.toDataURL('image/png').split(',')[1]}); await loadPeople(); }""")
    until(lambda: row.locator("img.person").count() == 1, "the picture takes the letter's place")
    row.click()
    line = page.locator("#doc .whereto")
    until(lambda: line.locator("img.person").count() == 1, "on the page")
    assert " ".join(line.inner_text().split()) == "Typed to Kim Lee-Montgomery on Discord \u00b7 DESK", line.inner_text()
    if shots:
        page.wait_for_timeout(1500)
        page.screenshot(path=shots[0])
    # The outline under the mouse is whole on all four sides, also around the first icon at the edge of the clock.
    signs = page.locator("#doc .when .wsigns > .opens")
    until(lambda: signs.count() >= 2, "the icons under the clock")
    until(lambda: page.evaluate("(n => n.moves?.length && n.moves.every(a => a.playState === 'finished' || a.playState === 'idle'))(document.querySelector('#doc .when'))"), "the clock has settled", 15)
    page.wait_for_timeout(300)
    for n in range(signs.count()):
        b = signs.nth(n).bounding_box()
        page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
        page.wait_for_timeout(150)
        around = {"x": round(b["x"]) - 8, "y": round(b["y"]) - 8, "width": round(b["width"]) + 16, "height": round(b["height"]) + 16}
        shot = page.screenshot(clip=around, **({"path": shots[0].replace(".png", f"-sign{n}.png")} if shots else {}))
        lit = page.evaluate("""async src => { const i = new Image(); i.src = 'data:image/png;base64,' + src; await i.decode(); const c = document.createElement('canvas'), g = c.getContext('2d'), w = c.width = i.width, h = c.height = i.height; g.drawImage(i, 0, 0);
          const d = g.getImageData(0, 0, w, h).data, on = (x, y) => d[(y * w + x) * 4 + 1] > 90, best = (from, to, at) => { let most = 0; for (let k = from; k < to; k++) most = Math.max(most, at(k)); return most; };
          const col = x => { let n = 0; for (let y = 10; y < h - 10; y++) n += on(x, y); return n / (h - 20); }, row = y => { let n = 0; for (let x = 10; x < w - 10; x++) n += on(x, y); return n / (w - 20); };
          return [best(0, 8, col), best(w - 8, w, col), best(0, 8, row), best(h - 8, h, row)]; }""", base64.b64encode(shot).decode())
        assert min(lit) > .9, ("the outline of icon", n, "left, right, top, bottom", lit)
    line.locator("button.person").click()
    until(lambda: page.locator("#rows .row").count() == 1 and page.locator("#search").input_value() == 'person:"Kim Lee-Montgomery"', "everything said to them")
    page.click("#unfind") if page.locator("#unfind").is_visible() else page.fill("#search", "")
    page.click("#productBy")
    page.click("#tags-all")
    tile = page.locator('#pop .tile[title^="Kim Lee-Montgomery"]')
    until(lambda: tile.locator("img.person").count() == 1, "among the icons")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-icons.png"))
    tile.click()
    until(lambda: page.locator("#rows .row").count() == 1 and page.locator("#productBy img.person").count() == 1, "only what was said to them")
    # A word that is no product but this person: the button beside the title, their picture, and everything with them.
    app.state.store.save_capture("nabu_kim", "nabu", [("s", "Ask Kimly about the red lamp")], started_at=time.time() - 30)
    page.evaluate("correctWord('Kimly', null)")
    box = page.locator("#dialog")
    box.locator("input").nth(1).fill("Kim Lee-Montgomery")
    assert box.locator("#isPerson svg path").count() == 2, "the button has no icon"
    box.locator("#isPerson").click()
    until(lambda: box.locator('select[aria-label="Person"]').input_value() == "Kim Lee-Montgomery" and box.locator(".pickLogo img.person").count() == 1, "the person of that name")
    assert box.locator(".pickLogo").locator("xpath=..").locator("span").first.inner_text() == "Person" and box.locator("select").first.is_hidden()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-teach.png"))
    box.locator("button.primary").click()
    until(lambda: not page.evaluate("$('dialog').open"), "saved")
    until(lambda: page.locator("#rows .row").count() == 2 and page.locator("#rows .row", has_text="Ask Kim Lee-Montgomery").locator("img.person").count() == 1, "what names them is among theirs")


def own_words(page, app, shots):
    """Pendant > In my words: the requests as documentation, and the switch that has the robot write it another way."""
    words, wrote = app.state.ownwords, []
    with app.state.store.connection() as db:
        ids = [r["id"] for r in db.execute("SELECT id FROM prompts ORDER BY spoken_at")]
    long = " ".join(f"I want line {n} of this to stay just like I said it." for n in range(14))
    for n, (chapter, topic, said) in enumerate((("widget", "Clicking the widget", ["So when I click it, make it pulse.", "And make it fast."]), ("widget", "Its size", [long]),
                                                ("widget", "Its colors", ["Make it blue."]), ("pendant", "The button", ["Hold the dependent to speak."]))):
        words.keep(ids[n], "x", [(chapter, topic, said)])

    async def write(client, job, how, text):
        wrote.append(how["name"])
        time.sleep(.05)
        return {"blocks": [{"kind": "heading", "text": "Purpose", "items": []}, {"kind": "paragraph", "text": how["name"] + " version " + str(len(wrote)), "items": []}, {"kind": "bullets", "text": "", "items": ["One", "Two"]}]}
    words.rewriter.ask_ollama = write
    chron = page.locator("#chron")
    page.click('#tabs >> text="Pendant"')
    boxes = page.evaluate("['#manual', '#firmware', '#myWords'].map(q => { const r = document.querySelector(q).getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; })")
    assert abs(boxes[0][1] - boxes[1][1]) < 1, ("the big buttons stand level", boxes)
    assert boxes[2][1] >= boxes[0][3] and abs(boxes[2][0] + boxes[2][2] - boxes[0][0] - boxes[0][2]) < 2, ("centred under Documentation", boxes)
    ribbon = page.evaluate("(r => [r.top, r.bottom])(document.querySelector('#myWords').closest('.grp').querySelector('.name').getBoundingClientRect())")
    assert boxes[2][3] <= ribbon[0] + 1, ("clear of the group's name", boxes, ribbon)
    page.click("#myWords")
    until(lambda: chron.locator("h1").count() == 1 and "The pendant" in chron.locator("h1").inner_text(), "the first chapter")
    assert "Hold the pendant to speak." in chron.inner_text() and page.locator("#chronList .vers").count() == 2
    page.locator("#chronList .vers", has_text="The desktop widget").click()
    until(lambda: chron.locator("h2").all_inner_texts() == ["Clicking the widget", "Its size", "Its colors"], "its topics")
    if shots:
        page.screenshot(path=shots[0])
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    seen = lambda: float(page.evaluate("getComputedStyle(document.querySelector('.wswitch > div')).opacity"))
    assert seen() == 0 and not page.locator(".wlist").is_visible()
    box = chron.bounding_box()

    def choose():  # the button makes room for the list as soon as the mouse is on it
        page.mouse.move(box["x"] + 300, box["y"] + 300)
        until(lambda: page.locator(".wtab").is_visible(), "the robot")
        at = page.locator(".wtab").bounding_box()
        page.mouse.move(at["x"] + 17, at["y"] + 17, steps=4)
        until(lambda: page.locator(".wlist").is_visible(), "the list")
    page.mouse.move(box["x"] + 300, box["y"] + 300)
    until(lambda: .3 < seen() < .4, "faint beside the text")
    choose()
    until(lambda: seen() == 1 and page.locator(".wlist").is_visible(), "the list of styles")
    assert page.locator(".wlist [role=radio]").count() == 8 and page.locator(".wlist [aria-checked=true]").inner_text() == "My own words"
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-switch.png"))
    page.evaluate("""() => { window.seenCards = { shaken: 0, turned: 0 }; window.watching = setInterval(() => { const c = window.seenCards;
      c.shaken = Math.max(c.shaken, document.querySelectorAll('.jit').length); c.turned = Math.max(c.turned, [...document.querySelectorAll('.wface > *')].filter(n => n.getAnimations().length).length); }, 15); }""")
    page.locator(".wlist button", has_text="Technical").click()
    if shots:
        until(lambda: page.evaluate("seenCards.turned > 0"), "cards turning")
        page.wait_for_timeout(180)
        page.screenshot(path=shots[0].replace(".png", "-turning.png"))
    until(lambda: chron.locator(".wbody", has_text="Technical version").count() == 3 and page.locator(".wface").count() == 3, "written, topic by topic")
    until(lambda: "Written as Technical" in page.locator(".chronstate").inner_text(), "and said so")
    cards = page.evaluate("clearInterval(watching), seenCards")
    assert cards["shaken"] > 20 and cards["turned"] >= 2, cards
    assert "So when I click it" not in chron.inner_text() and chron.locator("h2").first.inner_text() == "Clicking the widget" and wrote == ["Technical"] * 3
    if shots:
        page.wait_for_timeout(400)
        page.screenshot(path=shots[0].replace(".png", "-technical.png"))
    # Another chapter opens in the same style; back to the own words, and to the style again, at once.
    page.locator("#chronList .vers", has_text="The pendant").click()
    until(lambda: chron.locator(".wbody", has_text="Technical version 4").count() == 1, "the other chapter too")
    page.locator("#chronList .vers", has_text="The desktop widget").click()
    until(lambda: chron.locator(".wbody", has_text="Technical version").count() == 3, "kept")
    for name, there in (("My own words", "So when I click it"), ("Technical", "Technical version")):
        choose()
        page.locator(".wlist button", has_text=name).click()
        page.mouse.move(box["x"] + 300, box["y"] + 300)
        until(lambda: there in chron.inner_text() and page.locator(".wface").count() == 3, name)
    assert len(wrote) == 4
    choose()
    page.locator(".wlist button", has_text="My own words").click()
    until(lambda: "So when I click it" in chron.inner_text() and page.locator(".wface").count() == 3, "own words")
    page.wait_for_timeout(300)
    page.fill("#chronFind", "blue")
    until(lambda: page.locator("#chronList .vers").count() == 1 and page.evaluate("CSS.highlights.get('chron-hit')?.size === 1"), "found")
    page.locator(".wfrom").first.click()
    until(lambda: not chron.is_visible() and page.locator("#doc .sec").count() == 1, "the request itself")


def manual(page, shots):
    """Pendant > Documentation and Help > Pendant: the features, the maker's manual and the source, all to read and search."""
    chron, rows, real = page.locator("#chron"), page.locator("#chronList .vers"), bool(os.environ.get("NOTEBOOK_FIRMWARE"))
    title = lambda t: until(lambda: chron.locator("h1").count() == 1 and t in chron.locator("h1").inner_text(), t)
    shoot = lambda name: shots and (page.wait_for_timeout(500), page.screenshot(path=shots[0].replace(".png", f"-{name}.png")))

    def stays(what):
        """The column beside the text stays whole while the text scrolls: nothing in it overlaps or is cut off."""
        for down in (0, 60, 200, 700):
            page.evaluate("y => { $('chron').scrollTop = y; }", down)
            page.wait_for_timeout(60)
            parts, room = page.evaluate("""[[...document.querySelectorAll('#chron .chronside > *')].map(n => { const r = n.getBoundingClientRect(); return [r.top, r.bottom]; }),
              (r => [r.top, r.bottom])($('chron').getBoundingClientRect())]""")
            assert len(parts) > 1 and all(a[1] <= b[0] + 1 for a, b in zip(parts, parts[1:])), (what, down, parts)
            assert parts[0][0] >= room[0] - 1 and parts[-1][1] <= room[1] + 1, (what, down, parts, room)
        page.evaluate("() => { $('chron').scrollTop = 0; }")
    page.click('#tabs >> text="Pendant"')
    page.click("#manual")
    title("What your pendant can do")
    assert chron.locator("table").count() == 2 and "not a syllable" not in chron.inner_text() and "`" not in chron.inner_text()
    assert [t.upper() for t in page.locator("#chronList h3").all_inner_texts()][:2] == ["YOUR PENDANT", "THE DEVICE"]
    shoot("features")
    if real:
        page.set_viewport_size({"width": 1400, "height": 860})
        for n in range(rows.count()):  # every page of the real manual can be read
            rows.nth(n).click()
            name = rows.nth(n).inner_text().strip()
            until(lambda: page.evaluate("chron.at") == rows.nth(n).get_attribute("data-id") and chron.locator("h1").count() == 1 and name in chron.locator("h1").inner_text(), name)
            wide = page.evaluate("[...document.querySelectorAll('#chron .chronbody > *')].filter(n => n.scrollWidth > n.clientWidth + 1 && !['auto', 'scroll'].includes(getComputedStyle(n).overflowX)).map(n => n.tagName + ' ' + n.textContent.slice(0, 80))")
            left = page.evaluate("(() => { const c = document.querySelector('#chron .chronbody').cloneNode(true); c.querySelectorAll('pre, code').forEach(n => n.remove()); return (c.textContent.match(/(\\*\\*|```|\\]\\(|<\\/?(figure|img|div)|\\|---).{0,40}/g) || []); })()")
            if wide or left:
                print("   ", name, wide, left[:4])
        for name in ("Buttons and Display", "AT Command Reference", "Hardware", "Threads and Memory"):
            page.locator("#chronList .vers", has_text=name).first.click()
            title(name)
            page.evaluate("Promise.all([...document.querySelectorAll('#chron img')].map(i => { i.loading = 'eager'; return i.decode().catch(() => {}); }))")
            assert page.evaluate("[...document.querySelectorAll('#chron img')].every(i => i.naturalWidth > 0)"), name
            stays(name)
            shoot(name.split()[0].lower())
        page.fill("#chronFind", "dereverberation")
        until(lambda: 0 < rows.count() < 20, "found in some")
        shoot("found")
    else:
        rows.filter(has_text="The Clip").click()
        title("The Clip")
        until(lambda: page.evaluate("document.querySelector('#chron figure img')?.naturalWidth === 300"), "the drawing")
        assert chron.locator("figcaption").inner_text() == "A drawing."
        # A link goes to the place on the other page, and back again.
        chron.locator("a", has_text="Wi-Fi").click()
        title("Wi-Fi")
        until(lambda: page.evaluate("$('chron').scrollTop > 500"), "down at the heading")
        stays("Wi-Fi")
        assert chron.locator("td code").inner_text() == "on|off" and chron.locator("td img").count() == 0 and "onerror" in chron.locator("td").nth(1).inner_text()
        assert chron.locator("ol > li").count() == 2 and chron.locator("ol > li > ul > li").inner_text() == "deeper"
        assert chron.locator("pre.sample").inner_text() == "int a;\n\nint b;" and chron.locator("blockquote").inner_text().strip() == "A note"
        page.click(".chronback")
        title("The Clip")
        assert page.locator(".chronback").count() == 0
        page.fill("#chronFind", "ZEBRA")
        until(lambda: rows.count() == 1 and "1 match" in rows.first.inner_text(), "found on one page")
        rows.first.click()
        title("Wi-Fi")
        until(lambda: page.evaluate("CSS.highlights.get('chron-hit')?.size === 1 && $('chron').scrollTop > 500"), "marked and in view")
        page.fill("#chronFind", "nothing like this")
        until(lambda: "Nothing found" in page.locator("#chronList").inner_text(), "says so")
        page.fill("#chronFind", "")
        until(lambda: rows.count() > 3, "all again")
        rows.filter(has_text="The Clip").click()
        title("The Clip")
        chron.locator("a", has_text="the code").click()
        title("main.c")
    page.click('#tabs >> text="Help"')
    until(chron.is_hidden, "closed by another tab")
    page.click("#helpSource")
    title("main.c")
    if not real:
        assert rows.count() == 3 and [b.strip() for b in chron.locator(".chronparts button").all_inner_texts()] == ["help", "main"]
        chron.locator(".chronparts button", has_text="main").click()
        until(lambda: page.evaluate("$('chron').scrollTop > 3000"), "at the function")
        assert chron.locator(".src .note").count() == 2 and chron.locator(".src .str").inner_text() == '"hello"'
        same = page.evaluate("Math.abs(document.querySelector('.src').offsetHeight - document.querySelector('.nums').offsetHeight)")
        assert same < 2, same
    shoot("source")
    page.click("#helpFeatures")
    title("What your pendant can do")
    page.click("#helpVersions")
    until(lambda: rows.count() >= 9 and page.locator("#chronFind").count() == 0, "the versions")
    page.click('#tabs >> text="Home"')
    until(chron.is_hidden, "back to the requests")


def turns_back(page, shots):
    """Undo and redo, by button and key, across pages and for more than words."""
    undo, redo, rows, body = page.locator("#undo"), page.locator("#redo"), page.locator("#rows .row"), page.locator("#doc .body")
    said = lambda what: until(lambda: what in page.locator("#say").inner_text(), what)
    rows.nth(0).click()
    first = body.inner_text()
    assert undo.is_disabled() and redo.is_disabled()
    body.click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" one")
    assert undo.is_enabled()
    page.wait_for_timeout(900)
    page.keyboard.type(" two")
    page.keyboard.press("Control+A")
    page.click("#ribbon >> [aria-label^=Bold]")
    until(lambda: page.evaluate("document.querySelector('#doc .body').querySelectorAll('b,strong,[style*=bold]').length") > 0, "bold")
    undo.click()
    until(lambda: page.evaluate("document.querySelector('#doc .body').querySelectorAll('b,strong,[style*=bold]').length") == 0 and body.inner_text().strip().endswith("one two"), "formatting undone")
    page.keyboard.press("Control+Z")
    until(lambda: body.inner_text().strip().endswith(" one"), "second words undone")
    page.keyboard.type("!")  # the cursor is where the change was
    assert body.inner_text().strip().endswith(" one!") and redo.is_disabled()
    page.keyboard.press("Control+Z")
    page.keyboard.press("Control+Z")
    until(lambda: body.inner_text() == first, "all undone")
    page.keyboard.press("Control+Y")
    until(lambda: body.inner_text().strip().endswith(" one"), "one step forward")
    # The title, and after opening another page.
    title = page.locator("#doc .title")
    low = title.evaluate("n => n.offsetHeight")
    title.fill("A title that is a good deal longer than the page is wide, and so has to go on in a second line")
    assert title.evaluate("n => n.offsetHeight > %d && n.scrollHeight <= n.clientHeight && n.scrollWidth <= n.clientWidth" % (low * 1.7)), "all of a long title is shown"
    title.fill("Two\nlines")
    assert title.input_value() == "Two lines"
    page.locator("#doc .title").fill("Half a title")
    undo.click()
    assert page.locator("#doc .title").input_value() != "Half a title" and body.inner_text().strip().endswith(" one")
    page.locator("#doc .title").fill("Loaves")
    page.keyboard.press("Tab")
    until(lambda: rows.filter(has_text="Loaves").count() == 1, "titled")
    rows.nth(1).click()
    until(lambda: page.locator("#doc .title").input_value() != "Loaves", "another page")
    undo.click()
    until(lambda: rows.filter(has_text="Loaves").count() == 0, "title undone")
    undo.click()
    until(lambda: page.locator("#doc .body").inner_text() == first, "its page came back with the words undone")
    # Removing two entries is one step.
    had = rows.count()
    rows.nth(0).click()
    rows.nth(1).click(modifiers=["Shift"])
    page.evaluate("removePages()")
    until(lambda: rows.count() == had - 2, "removed")
    undo.click()
    until(lambda: rows.count() == had and page.locator("#doc .sec").count() == 2, "both back")
    redo.click()
    until(lambda: rows.count() == had - 2, "removed again")
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("Control+Z")
    until(lambda: rows.count() == had, "back by key")
    assert undo.is_disabled() and redo.is_enabled()
    # Words changed somewhere else since are never overwritten.
    rows.nth(0).click()
    body.click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" mine")
    page.wait_for_timeout(1000)
    page.evaluate("(async()=>{const id=[...selected][0];const i=await api(path(id),{page:'<p>From the other computer</p>'});items.set(id,i);show();})()")
    until(lambda: "From the other" in body.inner_text(), "changed elsewhere")
    undo.click()
    said("changed somewhere else")
    assert "From the other" in body.inner_text() and undo.is_disabled()
    if shots:
        page.keyboard.type("x")
        page.screenshot(path=shots[0].replace(".png", "-undo.png"))


def anxiety_sound(browser, port, shots, problems):
    """A part is cut out of a video and becomes the sound that plays while a silence runs out."""
    import shutil as files
    import subprocess
    import tempfile
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pinelink"))
    from pinelink_service import AnxietySound
    folder = Path(tempfile.mkdtemp())
    real = AnxietySound(folder / "anxiety", {}, lambda: None, lambda *a: None)

    def download(video, to):  # 40 seconds, loud from the twelfth on
        assert video.endswith("watch?v=09FF5_aM9rY"), video
        subprocess.run([files.which("ffmpeg"), "-loglevel", "error", "-f", "lavfi", "-i", "sine=330:duration=40", "-af", "tremolo=f=2:d=0.8,volume='if(lt(t,12),0.05,1)':eval=frame", "-f", "wav", str(to)], check=True)
        return "Think Music with a 30 second timer"
    real._download = download
    page = browser.new_context(viewport={"width": 1400, "height": 860}).new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: problems.append(str(e)))

    def pinelink(route):
        url = route.request.url
        if url.endswith("/notebook"):
            answer = route.fetch()
            return route.fulfill(response=answer, body=answer.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
        if "/local/anxiety/sound" in url:
            path = real.path(re.search(r"id=(\w+)", url)[1], "whole=1" in url)
            return route.fulfill(body=path.read_bytes(), content_type="audio/mpeg") if path else route.fulfill(status=404, json={"detail": "gone"})
        if url.endswith("/local/anxiety"):
            body = route.request.post_data_json if route.request.method == "POST" else {}
            try:
                for what, do in (("fetch", real.fetch), ("cut", real.cut), ("remove", real.remove)):
                    if what in body:
                        do(body[what])
                real.change(body)
            except ValueError as exc:
                return route.fulfill(status=422, json={"detail": str(exc)})
            return route.fulfill(json={"supported": True, **real.state()})
        if url.endswith("/local/mute"):
            return route.fulfill(json={"ok": True, "supported": True, "enabled": True, "microphone": True, "talkback": True})
        if "/local/" in url:
            return route.fulfill(status=404, json={"detail": "no"})
        route.continue_(headers={**route.request.headers, "authorization": "Bearer " + "t" * 20})
    page.route("**/*", pinelink)
    page.add_init_script("window.pineWindow={switchWidget:async()=>({on:true}),widget:async()=>({on:true}),onWidget(){},widgetAtStart:async()=>({}),onOpen:f=>{window.asked=f;}}")
    page.goto(f"http://localhost:{port}/notebook")
    page.locator("#rows .row").first.wait_for()
    until(lambda: page.evaluate("!!nerves"), "the sounds are known")
    page.evaluate("asked({anxiety: 'https://youtu.be/09FF5_aM9rY?t=15'})")  # from the widget's menu, with the link on the clipboard
    page.locator(".cutout .wave").wait_for()
    page.wait_for_timeout(300)
    fields = page.locator(".trimrow input")
    assert [fields.nth(k).input_value() for k in (0, 1)] == ["0:15.00", "0:40.00"] or fields.nth(1).input_value().startswith("0:40"), fields.nth(1).input_value()
    box = page.locator(".wave").bounding_box()
    at = lambda s, long=40.0: box["x"] + s / long * box["width"]
    page.mouse.move(at(15), box["y"] + 60)
    assert page.locator(".wave").evaluate("n => n.style.cursor") == "ew-resize"
    page.mouse.down()
    page.mouse.move(at(20), box["y"] + 60, steps=4)
    page.mouse.up()
    assert abs(page.evaluate("clockValue(document.querySelector('.trimrow input').value)") - 20) < .15
    until(lambda: "Stop" in page.locator(".cutout .act").inner_text(), "the edge is heard where it lands")
    fields.nth(1).fill("0:26,5")
    page.keyboard.press("Tab")
    assert fields.nth(1).input_value() == "0:26.50" and "6.5" in page.locator(".trimrow output").inner_text()
    if shots:
        page.screenshot(path=shots[0])
    page.mouse.move(at(20), box["y"] + 60)
    for _ in range(6):
        page.mouse.wheel(0, -120)
    page.wait_for_timeout(200)
    assert page.locator(".wavemap").is_visible()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-near.png"))
    page.click(".cutout >> text=Use this part")
    page.locator(".cutout").wait_for(state="detached")
    kept = real.sounds[0]
    assert real.settings["sound"] == kept["id"] and abs(kept["start"] - 20) < .15 and kept["end"] == 26.5 and kept["name"] == "Think Music with a 30 second timer"
    long = page.evaluate("async id => (await new OfflineAudioContext(1, 1, 22050).decodeAudioData(await soundData(id))).duration", kept["id"])
    assert abs(long - (kept["end"] - kept["start"])) < .12, long
    page.locator(".nerve [aria-checked=true]", has_text="Think Music").wait_for()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-list.png"))
    over = page.locator("select[aria-label='When the recording stops']")
    assert over.locator("option").all_inner_texts() == ["Drumroll", "Two drum hits", "Buzzer", "Bell", "Nothing", "Think Music with a 30 second timer"] and over.input_value() == "none"
    done = page.locator("select[aria-label='As your words are typed']")
    assert done.input_value() == "roll"
    page.locator("[aria-label='Length of the drumroll']").evaluate("n => { n.value = 1.5; n.dispatchEvent(new Event('input')); n.dispatchEvent(new Event('change')); }")
    until(lambda: (page.wait_for_timeout(50), real.settings["long"] == 1.5)[1], "a longer drumroll")
    done.select_option("bell")
    until(lambda: (page.wait_for_timeout(50), real.settings["done"] == "bell" and not page.locator("[aria-label='Length of the drumroll']").is_visible())[1], "a bell")
    begins = page.locator("select[aria-label='Where the music begins']")
    assert begins.input_value() == "auto" and "5.5 seconds before its end" in page.locator("#dialog").inner_text()
    page.locator(".nerve [title='Choose another part']").click()
    page.locator(".cutout .wave").wait_for()
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-head.png"))
    box = page.locator(".wave").bounding_box()
    assert "begins 5.5 seconds before the end" in page.locator(".trimrow output").inner_text()
    page.mouse.move(at(21), box["y"] + 60)
    page.mouse.down()
    page.mouse.move(at(23.5), box["y"] + 60, steps=4)
    page.mouse.up()
    assert "begins 3.0 seconds" in page.locator(".trimrow output").inner_text(), page.locator(".trimrow output").inner_text()
    page.click(".cutout >> text=Use this part")
    until(lambda: (page.wait_for_timeout(50), real.settings["begin"] == "fixed" and abs(real.settings["back"] - 3) < .11 and begins.input_value() == "fixed")[1], "the line dragged")
    begins.select_option("auto")
    until(lambda: (page.wait_for_timeout(50), real.settings["begin"] == "auto")[1], "timed again")
    page.locator(".nerve [title='Choose another part']").click()
    page.locator(".cutout select").select_option("done")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-use.png"))
    page.click(".cutout >> text=Use this part")
    until(lambda: (page.wait_for_timeout(50), real.settings["done"] == kept["id"] == done.input_value())[1], "a part of a video as the words are typed")
    page.locator(".nerveurl").evaluate("n => n.noValidate = true")
    page.fill(".nerveurl input", "not a link")
    page.click(".nerveurl button")
    until(lambda: "Paste the address" in page.locator("#dialog [role=status]").inner_text() or "Paste the address" in page.locator("#say").inner_text(), "another address is turned away")
    page.click("#dialog >> text=Done")
    until(lambda: page.evaluate("nerves.sounds.length") == 1, "known")
    page.locator("#micTop").click(button="right")
    page.locator("#menu select").first.wait_for()
    pick = page.locator("#menu select[aria-label='Anxiety sound']")
    assert pick.locator("option").all_inner_texts() == ["Off", "Think Music with a 30 second timer", "From a Link..."] and pick.input_value() == kept["id"]
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-menu.png"))
    pick.select_option("")
    until(lambda: (page.wait_for_timeout(50), real.settings["sound"] == "")[1], "switched off in the menu")
    page.evaluate("$('menu').hidden = true; void anxiety()")
    page.click("[aria-label='Delete this sound']")
    until(lambda: (page.wait_for_timeout(50), not real.sounds)[1], "deleted")
    files.rmtree(folder, ignore_errors=True)


def refreshes_itself(browser, port, app):
    """A window opened by PineLink reloads after an update, but not over someone typing."""
    context = browser.new_context(viewport={"width": 1400, "height": 860})
    page = context.new_page()
    page.set_default_timeout(8000)

    def as_pinelink(route):
        if route.request.url.endswith("/notebook"):
            answer = route.fetch()
            return route.fulfill(response=answer, body=answer.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
        route.continue_(headers={**route.request.headers, "authorization": "Bearer " + "t" * 20})
    page.route("**/*", as_pinelink)
    page.goto(f"http://127.0.0.1:{port}/notebook")
    rows = page.locator("#rows .row")
    rows.first.wait_for()
    until(lambda: rows.count() == 5, "busy day")
    rows.nth(0).click()
    rows.nth(1).click(modifiers=["Shift"])
    open_pages = page.locator("#doc .title").evaluate_all("all => all.map(n => n.value)")
    page.evaluate("window.before = true")
    until(lambda: page.evaluate("version") is not None, "version known", 8)
    app.state.notebook_version = "newer"
    page.locator("#doc .body").last.click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" and one more thing")
    assert "and one more thing" in page.locator("#doc .body").last.inner_text(), "typed where it was clicked"
    page.wait_for_timeout(5500)
    assert page.evaluate("window.before") is True  # still being typed in
    page.evaluate("typed = 0")
    # In a browser it is said; PineNote's own window reloads itself.
    until(lambda: page.evaluate("version") == "newer", "told", 25)
    page.evaluate("markPlace(); location.reload()")
    until(lambda: page.evaluate("window.before") is None, "reloaded", 12)
    until(lambda: page.locator("#doc .title").count() == 2, "same pages open")
    assert page.locator("#doc .title").evaluate_all("all => all.map(n => n.value)")[0] == open_pages[0]
    assert "and one more thing" in page.locator("#doc").inner_text()
    page.evaluate("window.before = true")
    page.wait_for_timeout(4500)
    assert page.evaluate("window.before") is True  # once is enough
    # Play and pause a recording, and ask PineLink for its folder.
    tone = app.state.config.recordings_dir / "tone.wav"
    with wave.open(str(tone), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(16000)
        # Harmonics that swell and fade, about where a voice is.
        out.writeframes(b"".join(int(2600 * (1 + math.sin(n / 1600)) * sum(math.sin(n * k * .0589) / k for k in range(1, 22))).to_bytes(2, "little", signed=True)
                                 for n in range(48000)))
    size = tone.stat().st_size
    app.state.store.index({"id": "tone", "device_id": "Clip", "session_id": "20261229125321", "path": str(tone), "digest": "d" * 64, "size": size,
                           "duration": 3, "metadata": {}}, {"text": "A recorded thought"})
    app.state.store.index({"id": "tone2", "device_id": "Clip", "session_id": "20261229125200", "path": str(tone), "digest": "e" * 64, "size": size,
                           "duration": 3, "metadata": {}}, {"text": "Idea for DocBox, a recorded shelf that is long enough to need more room than the player has for one title"})
    asked = []
    page.route("**/local/folder", lambda r: (asked.append(r.request.post_data_json), r.fulfill(json={"path": "x", "shared": True})))
    page.reload()
    row = page.locator("#rows .row", has_text="A recorded thought")
    page.locator("#views .row", has_text="All requests").click()
    row.wait_for()
    # The play buttons in the list are off at first; the button above the list shows them.
    assert row.locator(".do.play").count() == 1 and not row.locator(".do.play").is_visible()
    page.click("#plays")
    assert row.locator(".do.play").is_visible() and page.evaluate("recall('list.plays')") is True
    row.locator(".do.play").click()
    until(lambda: page.evaluate("!player.paused && player.currentTime > 0.2"), "playing")
    assert "on" in row.locator(".do.play").get_attribute("class")
    row.locator(".do.play").click()
    until(lambda: page.evaluate("player.paused"), "paused")
    row.locator(".t").click()
    row.locator(".do.place").click()
    until(lambda: len(asked) == 1, "folder from the list")
    asked.clear()
    # The player slides down over the page, and closing it slides it away.
    deck = page.locator("#deck")
    assert deck.is_visible() and "A recorded thought" in deck.locator(".name").inner_text()
    until(lambda: "Pendant" in deck.locator(".facts").inner_text(), "where it was said")
    page.locator("#doc .do.play").click()
    until(lambda: page.evaluate("!player.paused && meter.level() > 0.05"), "the meter moves")
    until(lambda: deck.locator(".main").get_attribute("aria-label") == "Pause", "shown as playing")
    page.wait_for_timeout(500)
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-deck.png"))
    until(lambda: page.evaluate("player.paused && player.currentTime === 0"), "played to the end", 8)
    assert deck.is_visible() and deck.locator(".main").get_attribute("aria-label") == "Play"
    deck.locator(".main").click()
    until(lambda: page.evaluate("!player.paused"), "played again")
    # Next goes to the recording below, with a picture for each thing it is about.
    ahead = "next" if deck.locator("[aria-label='Next recording']").is_enabled() else "prev"
    deck.locator(f"[aria-label='{'Next' if ahead == 'next' else 'Previous'} recording']").click()
    until(lambda: page.evaluate("playing === 'recording:tone2' && !player.paused"), "the next recording")
    assert "Idea" in deck.locator(".kind").text_content() and "DocBox" in deck.locator(".kind").text_content()
    assert deck.locator(".reel > span").count() == 3
    until(lambda: "translateX" in (deck.locator(".reel").get_attribute("style") or ""), "the pictures take turns")
    page.wait_for_timeout(250)
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-deck2.png"))
    page.set_viewport_size({"width": 900, "height": 700})
    page.wait_for_timeout(200)
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-deck3.png"))
    page.set_viewport_size({"width": 1400, "height": 860})
    deck.locator(".shut").click()
    until(lambda: page.evaluate("playing === null") and not deck.is_visible(), "player closed")
    page.locator("#doc .do.place").click()
    until(lambda: asked == [{"id": "recording:tone"}], "folder asked for")
    if SHOTS:
        page.screenshot(path=SHOTS[0].replace(".png", "-play.png"))
    page.locator("#rows .row", has_text="lamp").click()
    assert page.locator("#doc .do.play").is_disabled()
    words_and_devices(page, app)
    context.close()


def record_a_film(page, context, app, shots):
    """The camera at the cursor: webcam and screen, cut to length, put where the cursor is, and played there."""
    context.grant_permissions(["camera", "microphone", "clipboard-read", "clipboard-write"])
    page.set_default_timeout(20000)
    page.evaluate("remember('film.from', 'webcam')")
    page.locator("#rows .row").nth(1).click()
    body = page.locator("#doc .body")
    body.click()
    page.keyboard.press("Control+End")
    page.keyboard.type(" and here is the film")
    box = body.bounding_box()
    page.mouse.move(box["x"] + 60, box["y"] + 6)
    page.mouse.move(box["x"] + 64, box["y"] + 8)
    page.locator("#pill [aria-label='Record a film for this page']").click()
    dialog = page.locator("#dialog")
    until(lambda: page.evaluate("document.querySelector('.filmstage video')?.videoWidth > 0"), "the webcam's picture", 15)
    dialog.locator("text=Microphone").click()
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-film1.png"))
    dialog.locator(".act >> text=Record").click()
    dialog.locator(".act >> text=Stop").wait_for()
    page.wait_for_timeout(3000)
    dialog.locator(".act >> text=Stop").click()
    dialog.locator("text=Put it in the page").wait_for()
    assert dialog.locator("[aria-label=Volume]").count() == 1
    page.wait_for_timeout(300)
    for name, key in (("Start", "ArrowRight"), ("End", "ArrowLeft")):
        dialog.locator(f".cutbar [aria-label={name}]").focus()
        for _ in range(10):
            page.keyboard.press(key)
    assert dialog.locator(".cutline .n").first.inner_text().startswith("0.5 s to"), dialog.locator(".cutline .n").first.inner_text()
    dialog.locator("[aria-label='Play the chosen part']").click()
    until(lambda: page.evaluate("(v => v.currentTime > .6)(document.querySelector('.filmstage video'))"), "the part plays")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-film2.png"))
    dialog.locator("text=Put it in the page").click()
    until(lambda: body.locator("img[data-file]").count() == 1, "the film in the page", 30)
    until(lambda: "in the page" in page.locator("#say").inner_text(), "told so")
    until(lambda: page.locator("#saved").inner_text() == "Saved", "saved")
    with app.state.store.connection() as db:
        name, size = db.execute("SELECT name,size FROM prompt_files").fetchone()
    assert name.startswith("Webcam ") and name.endswith(".mp4") and 1000 < size < 20_000_000, (name, size)
    # A click plays it where it stands.
    body.locator("img[data-file]").click()
    until(lambda: page.evaluate("(v => v && v.currentTime > .2 && v.videoWidth > 0)(document.querySelector('.film.here'))"), "it plays in the page", 15)
    a, b = (page.locator(s).bounding_box() for s in ("#doc .body img[data-file]", ".film.here"))
    assert all(abs(a[k] - b[k]) < 3 for k in a), (a, b)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-film3.png"))
    until(lambda: page.locator(".film.here").count() == 0, "over", 15)
    # Closing the window lets go of the camera.
    page.evaluate("filmDialog(document.querySelector('#doc .body'))")
    until(lambda: page.evaluate("document.querySelector('.filmstage video')?.videoWidth > 0"), "the picture again", 15)
    page.evaluate("window.seen = document.querySelector('.filmstage video').srcObject.getTracks()")
    dialog.locator("text=Cancel").click()
    until(lambda: page.evaluate("seen.every(t => t.readyState === 'ended')"), "the camera is off")


def written_again(page, app, shots):
    """The robot that writes a page or a selection again, the variants, the eye in the ribbon and the clock that plays."""
    from pinespeak.plans import Plans
    asked, answers = [], []

    async def ask(self, client, job, rules, text, shape, room, model=None):
        import asyncio
        asked.append({"rules": rules, "text": text, "model": model})
        await asyncio.sleep(2.2)
        return {"blocks": answers.pop(0)}
    Plans.ask = ask
    page.set_viewport_size({"width": 1630, "height": 900})
    page.locator("#rows .row", has_text="DocBox").first.click()
    body, robot, choose = page.locator("#doc .body"), page.locator("#remake button").first, page.locator("#remake button").nth(1)
    until(lambda: "faster" in body.inner_text(), "the page")
    spoken, faint = body.inner_text().strip(), lambda: float(page.locator("#remake").evaluate("n => getComputedStyle(n).opacity"))
    box = page.locator("#page").bounding_box()
    page.mouse.move(box["x"] + 300, box["y"] + 400)
    until(lambda: faint() == 0, "not there")
    page.mouse.move(box["x"] + box["width"] - 90, box["y"] + 40)
    until(lambda: .55 < faint() < .65, "faint near the corner")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-robot.png"))
    # The whole page, with the first template.
    answers.append([{"kind": "heading", "text": "DocBox menu", "items": []}, {"kind": "paragraph", "text": "The menu shall open without delay.", "items": []}])
    robot.click()
    until(lambda: "this page as Professional" in page.locator(".planning").inner_text() and body.get_attribute("contenteditable") == "false", "it tells what it does")
    idle = lambda: page.locator(".planning").count() == 0 and body.get_attribute("contenteditable") == "true"
    until(lambda: "without delay" in body.inner_text() and idle(), "written again")
    assert asked[0]["text"] == spoken and "business English" in asked[0]["rules"] and body.get_attribute("contenteditable") == "true" and page.locator(".planning").count() == 0
    # Another one from the list, then back and forth between them.
    answers.append([{"kind": "bullets", "text": "", "items": ["Opens at once", "No waiting"]}])
    choose.click()
    if shots:
        page.wait_for_timeout(200)
        page.screenshot(path=shots[0].replace(".png", "-choose.png"))
    page.locator("#menu button", has_text="Presentation").click()
    until(lambda: body.locator("li").count() == 2 and idle(), "as a presentation")
    assert asked[1]["text"] == spoken
    past = page.locator("#doc .do.past")
    past.click()
    names = page.locator("#dialog .pastlist button[aria-pressed]")
    until(lambda: names.count() == 3, "the variants")
    assert [n.strip() for n in names.locator(".who").all_inner_texts()] == ["As spoken", "Professional", "Presentation"] and names.nth(2).get_attribute("aria-pressed") == "true"
    edge = page.locator("#dialog").bounding_box()
    assert edge["x"] + edge["width"] < 1630 and page.locator("#doc .wcount").first.get_attribute("title").startswith("8 words spoken") and page.locator("#doc .title").input_value().startswith("Fix the DocBox"), edge
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-variants.png"))
    names.nth(0).click()
    until(lambda: body.inner_text().strip() == spoken, "as spoken")
    page.keyboard.press("Escape")
    # The same versions are at the top of the robot's list, which stays open to go back and forth.
    box = page.locator("#page").bounding_box()
    page.mouse.move(box["x"] + box["width"] - 90, box["y"] + 40)
    choose.click()
    entry = lambda n: page.locator("#menu button").nth(n)
    until(lambda: page.locator("#menu .mhead").count() == 2, "the versions at the top")
    assert [entry(n).locator(".t").inner_text() for n in range(3)] == ["Original, as spoken", "Professional", "Presentation"]
    entry(1).click()
    until(lambda: "without delay" in body.inner_text() and page.locator("#menu").is_visible(), "the professional version, the list still open")
    if shots:
        page.wait_for_timeout(200)
        page.screenshot(path=shots[0].replace(".png", "-versions.png"))
    entry(0).click()
    until(lambda: body.inner_text().strip() == spoken and page.locator("#menu").is_visible(), "and back to the original")
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    # Only the selected words, in the middle of a sentence.
    answers.append([{"kind": "paragraph", "text": "the DocBox menu <quickly>", "items": []}])
    page.evaluate("""() => { const w = document.createTreeWalker(document.querySelector('#doc .body'), 4), n = w.nextNode(), at = n.data.indexOf('the DocBox menu'); getSelection().setBaseAndExtent(n, at, n, at + 15); }""")
    page.mouse.move(box["x"] + box["width"] - 60, box["y"] + 20)
    robot.click()
    until(lambda: "the DocBox menu <quickly> so it opens" in body.inner_text() and idle(), "the part")
    assert asked[2]["text"] == "the DocBox menu" and "bullet" in asked[2]["rules"]
    # Several paragraphs take the place of the words between what stays.
    answers.append([{"kind": "heading", "text": "New", "items": []}, {"kind": "paragraph", "text": "Middle.", "items": []}])
    page.evaluate("""() => { const w = document.createTreeWalker(document.querySelector('#doc .body'), 4), n = w.nextNode(), at = n.data.indexOf(' so it'); getSelection().setBaseAndExtent(n, at, n, at + 6); }""")
    robot.click()
    until(lambda: body.locator("h2").count() == 1 and idle(), "several")
    lines = [x.strip() for x in body.inner_text().split("\n") if x.strip()]
    assert lines == ["Fix the DocBox menu <quickly>", "New", "Middle.", "opens faster."], lines
    # The table of templates.
    choose.click()
    page.locator("#menu button", has_text="Edit Templates").click()
    lines = page.locator(".temps tbody tr")
    until(lambda: lines.count() == 7, "the table")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-table.png"))
    page.locator("#dialog button", has_text="Add a template").click()
    lines.nth(7).locator("input").fill("Pirate")
    page.locator("#dialog .primary").click()
    until(lambda: "needs a name and its instructions" in page.locator("#say").inner_text(), "both are needed")
    lines.nth(7).locator("textarea").fill("Arr.")
    lines.nth(7).locator("button[title='Move up']").click()
    lines.nth(0).locator("button[title='Delete this template']").click()
    page.locator("#dialog .primary").click()
    until(lambda: page.locator("#dialog").is_hidden(), "saved")
    choose.click()
    until(lambda: page.locator("#menu button", has_text="Pirate").count() == 1, "in the list")
    listed = page.locator("#menu .t, #menu .mhead").all_inner_texts()
    assert "Professional" not in listed[listed.index("Write it again as"):], listed
    page.keyboard.press("Escape")
    # The eye: on every tab at the same place, above the arrow, and for every page.
    places = set()
    for name in page.locator("#tabs .tab").all_inner_texts():
        if name.strip() == "File":
            continue
        page.locator("#tabs .tab", has_text=name.strip()).first.click()
        eye, arrow = page.locator("#ribbon .eye").bounding_box(), page.locator("#ribbon .fold:not(.eye)").bounding_box()
        assert abs(eye["x"] + eye["width"] / 2 - arrow["x"] - arrow["width"] / 2) < 1 and eye["y"] + eye["height"] < arrow["y"], (name, eye, arrow)
        places.add((round(eye["x"]), round(eye["y"])))
    assert len(places) == 1, places
    page.locator("#tabs .tab", has_text="Home").click()
    for row in (0, 2):
        page.locator("#ribbon .eye").click()
        page.locator("#rows .row").nth(row).click()
        page.wait_for_timeout(200)
        seen = page.evaluate("() => ['meta', 'refs'].map(c => { const s = document.querySelector('#doc .sec'), n = s.querySelector('.' + c) || (c === 'refs' && s.appendChild(Object.assign(document.createElement('div'), {className: c}))); return getComputedStyle(n).display !== 'none'; })")
        assert not any(seen) if not row else seen[0], seen
        if shots and not row:
            page.wait_for_timeout(2500)
            page.screenshot(path=shots[0].replace(".png", "-bare.png"))
    # The number of words plays the recording, and the clock moves with it.
    sound = io.BytesIO()
    with wave.open(sound, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes(b"".join(int(14000 * math.sin(n * n / 90000)).to_bytes(2, "little", signed=True) for n in range(16000 * 6)))
    page.route("**/audio", lambda r: r.fulfill(body=sound.getvalue(), content_type="audio/wav"))
    page.evaluate("() => { const i = items.get(order[0]); i.audio = true; i.seconds = 6; redrawPage(i); }")
    number = page.locator("#doc .when .plays")
    until(lambda: number.count() == 1, "the number of words")
    page.wait_for_timeout(300)
    number.click()
    until(lambda: page.locator(".cols.playing").count() == 1 and page.evaluate("!player.paused"), "it plays")
    until(lambda: page.evaluate("[...document.querySelectorAll('#doc .when .clock .dg')].some(n => parseFloat((n.style.scale || '1 1').split(' ')[1]) > 1.08)"), "the clock moves")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-beat.png"))
    number.click()
    until(lambda: page.locator(".cols.playing").count() == 0 and page.evaluate("[...document.querySelectorAll('#doc .when *')].every(n => !n.style.scale)"), "closed and at rest")


SHOTS = [a for a in sys.argv[1:] if a.endswith(".png")]


def words_taken_out(page, app, shots):
    """Words dragged from a page to the list are an entry of their own, with the time, device and program of the first."""
    rows = page.locator("#rows .row")
    rows.nth(0).click()
    body = page.locator("#doc .body")
    body.click()
    page.keyboard.press("Control+End")
    page.keyboard.press("Enter")
    page.keyboard.type("I have this idea. Paint the shed green.")
    before = page.evaluate("[...selected][0]")
    page.evaluate("""() => { const p = $('doc').querySelector('.body').lastElementChild, r = document.createRange(); r.selectNodeContents(p); getSelection().removeAllRanges(); getSelection().addRange(r); }""")
    box = page.evaluate("(() => { const r = getSelection().getRangeAt(0).getBoundingClientRect(); return [r.x + 30, r.y + r.height / 2]; })()")
    add, count = page.locator("#add").bounding_box(), rows.count()
    page.mouse.move(*box)
    page.mouse.down()
    page.mouse.move(box[0] - 40, box[1] - 10, steps=4)
    for k in range(1, 13):  # at the speed of a hand
        page.mouse.move(box[0] - 40 + (add["x"] + 48 - box[0]) * k / 12, box[1] - 10 + (add["y"] + 18 - box[1]) * k / 12)
        page.wait_for_timeout(50)
    until(lambda: page.locator(".list.taking").count() == 1, "the list takes them")
    if shots:
        page.screenshot(path=shots[0])
    page.mouse.up()
    until(lambda: rows.count() == count + 1, "one more entry")
    made = page.evaluate("(() => { const i = items.get([...selected][0]); return [i.id, i.text, i.source, i.idea, i.spoken_at]; })()")
    first = page.evaluate("id => api(path(id))", before)
    assert made[0] != before and made[1] == "I have this idea. Paint the shed green." and made[2] == first["source"] == "nabu" and made[3], made
    assert made[4] == first["spoken_at"] and "shed" not in first["text"] and page.locator(".list.taking").count() == 0
    until(lambda: "shed green" in page.locator("#doc .body").inner_text(), "it is open")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-after.png"))
    # The sound others hear is chosen in the microphone's menu itself.
    page.evaluate("""() => { stand = {supported: true, ready: true, settings: {style: 'lofi', file: ''}}; mutes = {supported: true, enabled: true, microphone: true, talkback: false, document: true, sound_name: false};
      window.asked = []; const real = api; api = async (p, b) => p === '/local/voice' ? (asked.push(b), {...stand, settings: {...stand.settings, ...b}}) : real(p, b); menu(500, 60, hearMenu()); }""")
    pick = page.locator("#menu .mchoose select")
    assert pick.input_value() == "lofi" and pick.locator("option").count() > 10
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-menu.png"))
    pick.select_option("chorus")
    until(lambda: page.evaluate("asked") == [{"style": "chorus"}], "the choice is sent")
    assert page.locator("#menu").is_visible()
    # Every name in PineNote is told to the window, which then never underlines it.
    page.evaluate("() => { window.told = []; window.pineWindow = {knownWords: w => told.push(...w)}; items.set('x', {tags: ['bTok, Hops-Cutter'], where: null}); teachNames(); }")
    until(lambda: {"bTok", "BoxCutter", "Hops-Cutter"} <= set(page.evaluate("told")), "the names are told")


def other_devices(browser, playwright, app, port, shots, problems):
    """The computer symbol in the title bar, then a tablet that types the code and a phone that scans it."""
    share = app.state.share
    share.port, share.announce, share.address = 0, False, "127.0.0.1"
    pc = browser.new_context(viewport={"width": 1400, "height": 860}).new_page()
    pc.set_default_timeout(8000)
    pc.on("pageerror", lambda e: problems.append(str(e)))
    pc.add_init_script("window.pineWindow={switchWidget:async()=>({on:true}),widget:async()=>({on:true}),onWidget(){},widgetAtStart:async()=>({})}")
    pc.goto(f"http://127.0.0.1:{port}/notebook")
    pc.fill("#token", "t" * 20)
    pc.click("#connect button")
    pc.locator("#rows .row").first.wait_for()
    centres = pc.evaluate("['net','micTop'].map(n=>{const r=document.getElementById(n).getBoundingClientRect();return r.left+r.width/2})")
    assert centres[0] == centres[1], centres
    assert pc.locator("#net").get_attribute("aria-pressed") == "false" and not share.open
    # The wheel over the symbol goes through the list, one entry a notch, and stops at its ends.
    ids = pc.evaluate("[...new Set(listed)]")
    assert len(ids) > 2 and "Wheel down" in pc.locator("#net").get_attribute("title")
    pc.locator("#rows .row[data-id]").first.click()
    chosen = lambda: pc.evaluate("[...selected]")
    pc.hover("#net")
    for turn, at in ((100, 1), (100, 2), (-100, 1), (-100, 0), (-100, 0), (20, 0)):
        pc.mouse.wheel(0, turn)
        until(lambda: chosen() == [ids[at]], f"entry {at}")
        pc.wait_for_timeout(350)
        assert chosen() == [ids[at]]
    assert not share.open
    pc.click("#net")
    pc.locator(".netqr svg").wait_for()
    assert share.open and pc.locator("#net").get_attribute("aria-pressed") == "true"
    code, at = pc.locator(".netcode").inner_text(), f"http://pine.local:{share.port_now}/"
    pc.locator(".macs .macline").first.wait_for()
    assert pc.locator(".macs .macline code").nth(1).inner_text().endswith("/install/windows | iex")
    assert pc.locator(".macs code").first.inner_text().endswith("/install | bash -s " + code.replace(" ", ""))
    app.state.reports.add("10.0.0.9", "mini", "run", False, "PROBLEM: It could not reach Spark")
    pc.keyboard.press("Escape")
    pc.click("#net")
    until(lambda: "It could not reach Spark" in pc.locator(".macs .bad").inner_text(), "an install's problem is shown")
    code = pc.locator(".netcode").inner_text()
    was = chosen()
    pc.locator("#net").dispatch_event("wheel", {"deltaY": 100})
    assert chosen() == was  # a window is open
    if shots:
        pc.screenshot(path=shots[0])
    mac = browser.new_context(viewport={"width": 1100, "height": 800}, user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15").new_page()
    mac.goto(at)
    mac.locator("#connectMac code").wait_for()
    assert mac.locator("#connectMac code").inner_text() == "curl " + at[7:-1] + "/install | bash"
    if shots:
        mac.screenshot(path=shots[0].replace(".png", "-mac.png"))
    mac.context.close()
    for name, device in (("iPad", "iPad Pro 11"), ("iPhone", "iPhone 13")):
        how = {k: v for k, v in playwright.devices[device].items() if k != "default_browser_type"}
        context = browser.new_context(**how)
        page = context.new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: problems.append(str(e)))
        rows = page.locator("#rows .row")
        if name == "iPad":
            page.goto(at)
            assert not page.evaluate("isSecureContext")
            page.fill("#token", "000 000")
            page.tap("#connect button")
            until(lambda: "not right" in page.locator("#connectWrong").inner_text(), "a wrong code is said")
            page.fill("#token", code)
            page.tap("#connect button")
        else:
            page.goto(at + "#" + pc.evaluate("api('/notebook/share/code',{})")["link"].split("#")[1])
        rows.first.wait_for()
        assert page.url == at, page.url
        assert page.evaluate("[innerWidth,document.documentElement.scrollWidth]") == [how["viewport"]["width"]] * 2
        rows.nth(1).tap()
        page.locator("#doc .sec .title").wait_for()
        page.wait_for_timeout(400)
        assert page.locator("#doc .sec").bounding_box()["height"] < 1500
        if shots:
            page.screenshot(path=shots[0].replace(".png", f"-{name}.png"))
        if name == "iPhone":
            assert not rows.first.is_visible()
            page.tap("#toList")
        box, finger = rows.nth(2).bounding_box(), context.new_cdp_session(page)
        finger.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": box["x"] + 40, "y": box["y"] + 12}]})
        page.locator("#menu").wait_for()
        finger.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        page.wait_for_timeout(300)
        assert page.locator("#menu").is_visible(), "Letting go closed the menu"
        page.reload()
        rows.first.wait_for()
        until(lambda n=name: pc.locator(".netdevs .netline", has_text=n).count() == 1, name + " in the list")
    pc.locator(".netdevs .netline", has_text="iPhone").locator("button").click()
    until(lambda: pc.locator(".netdevs .netline").count() == 1, "one device left")
    page.reload()
    page.locator("#connect").wait_for()
    pc.click("#dialog >> text=Switch off")
    until(lambda: not share.open, "the door is closed")
    assert pc.locator("#net").get_attribute("aria-pressed") == "false"


def mcp(browser, playwright, port, shots, problems):
    """The MCP tab: every command of the connected systems, and giving one words of your own. Uses tests/lab_mcp.py."""
    page = browser.new_page(viewport={"width": 1400, "height": 860})
    page.set_default_timeout(15000)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.goto(f"http://127.0.0.1:{port}/notebook")
    page.fill("#token", "t" * 20)
    page.click("#connect button")
    page.locator("#rows .row").first.wait_for()
    page.locator("#tabs .tab", has_text="MCP").click()
    rows = page.locator("#mcp .cmd")
    until(lambda: rows.count() == 4, "the commands of the lab")
    assert "Gone: It does not answer" in page.locator("#mcp").inner_text()
    # A command's icon runs it, and a terminal below shows what happened.
    at = lambda name: page.locator(f'#mcp .cmd[data-tool="lab/{name}"]')  # noqa: E731
    at("status").locator(".go").click()
    until(lambda: "All is well" in at("status").locator(".mterm").inner_text(), "what it answered")
    at("show_screen").locator(".go").click()
    # One that may change something waits for Run.
    assert page.evaluate("['storage_purge', 'delete_list', 'capture_screen', 'job_launch_game', 'set_status'].filter(name => onlyLooks({name, reads: null})).length") == 0
    assert page.evaluate("onlyLooks({name: 'get_status', reads: null}) && !onlyLooks({name: 'get_status', reads: false}) && onlyLooks({name: 'capture', reads: true})")
    until(lambda: at("show_screen").locator(".mterm img").evaluate_all("l => l.length === 1 && l[0].naturalWidth === 1"), "the picture")
    at("launch_game").locator(".go").click()
    until(lambda: "What it takes" in at("launch_game").inner_text(), "what it does")
    at("launch_game").locator(".mbar button", has_text="Run").click()
    page.wait_for_timeout(200)
    assert "Launched" not in at("launch_game").inner_text()
    at("launch_game").locator(".mvals input").first.fill("Halo")
    at("launch_game").locator(".mbar button", has_text="Run").click()
    until(lambda: "Launched Halo" in at("launch_game").locator(".mterm").inner_text(), "it ran")
    page.locator("#mcp").evaluate("n => n.scrollTop = 0")
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-tray.png"))
    at("status").locator(".go").click()
    assert at("status").locator(".mterm").count() == 0
    at("status").locator(".go").click()
    assert at("status").locator(".mterm > div").count() == 1, "it kept its answer and did not run again"
    for name in ("status", "show_screen", "launch_game"):
        at(name).locator(".mbar button", has_text="Collapse").click()
    row = page.locator('#mcp .cmd[data-tool="lab/launch_game"]')
    page.fill("#mcp input[type=search]", "launch full")
    until(lambda: rows.count() == 1, "the search")
    row.locator("button", has_text="Give it words").click()
    page.fill("#mcp form textarea", "4926\nlaunch the game")
    page.select_option("#mcp form select >> nth=1", "fixed")
    page.locator("#mcp form select").nth(2).select_option("true")
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-form.png"))
    page.fill('#mcp form input[aria-label="What you would say after it"]', "Metal Gear")
    page.locator("#mcp form button", has_text="Run it now").click()
    until(lambda: "Launched Metal Gear without sound" in row.inner_text(), "the answer")
    page.locator("#mcp form button", has_text="Save").click()
    until(lambda: "4926" in row.locator(".mine").inner_text(), "the words beside the command")
    # The words can be tried at once, by the same road as when they are spoken.
    assert row.locator(".msay input").input_value() == "4926 " and "Halo" not in row.locator(".msay").inner_text()
    page.keyboard.type("Sonic")
    page.keyboard.press("Enter")
    until(lambda: "Launched Sonic without sound" in row.locator(".mterm").inner_text(), "the words ran")
    page.fill("#mcp input[type=search]", "status")
    until(lambda: rows.count() == 1, "the other one")
    at("status").locator("button", has_text="Give it words").click()
    page.fill("#mcp form textarea", "lab check")
    page.locator("#mcp form button", has_text="Save").click()
    until(lambda: "\u201clab check\u201d" in at("status").locator(".mterm").inner_text() and at("status").locator(".mterm > div").count() == 2, "one that only looks runs by itself")
    at("status").locator(".try").click()
    until(lambda: at("status").locator(".mterm > div.done").count() == 3, "and again")
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-try.png"))
    at("status").locator(".mbar button", has_text="Collapse").click()
    at("status").locator(".mine .words").click()
    page.once("dialog", lambda d: d.accept())
    page.locator("#mcp form button", has_text="Delete").click()
    until(lambda: at("status").locator(".mine").count() == 0, "its words are gone")
    page.fill("#mcp input[type=search]", "")
    page.locator("#mcp .chip", has_text="With your words").click()
    until(lambda: rows.count() == 1, "only those with words")
    page.locator("#mcp .chip", has_text="All").click()
    until(lambda: rows.count() == 4, "all again")
    row.locator(".mine .words").click()
    assert page.input_value("#mcp form textarea") == "4926\nlaunch the game" and page.locator("#mcp form select").nth(2).input_value() == "true"
    row.locator("button", has_text="Close").click()
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0])
    page.locator("#rows .row").first.click()
    until(lambda: page.locator("#mcp").is_hidden() and not page.evaluate("document.querySelector('#page').inert"), "an entry closes the tab")
    page.set_viewport_size({"width": 420, "height": 860})
    page.locator("#tabs .tab", has_text="MCP").click()
    until(lambda: rows.count() == 4, "narrow")
    page.wait_for_timeout(400)
    assert page.evaluate("document.querySelector('#mcp').scrollWidth <= document.querySelector('#mcp').clientWidth + 1"), "too wide"
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-narrow.png"))


def stagefright(browser, playwright, port, shots, problems):
    """The list of what was said in StageFright's recordings, behind VidBox's icon: on a computer and on a phone."""
    how = {k: v for k, v in playwright.devices["iPhone 13"].items() if k != "default_browser_type"}
    for name, page in (("desk", browser.new_page(viewport={"width": 1400, "height": 860})), ("phone", browser.new_context(**how).new_page())):
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(f"http://127.0.0.1:{port}/notebook")
        if name == "desk":
            for key, day, text in (("sf-a-1", 1798718400, "Today I am walking through the radio page of Pine Box and how a caller gets on air."),
                                   ("sf-a-2", 1798718460, "And this part shows the camera moving around the avatar."),
                                   ("sf-a-3", 1798718470, "never"), ("sf-a-4", 1798718480, "Oh shit."), ("sf-a-5", 1798718490, "Music for now."),
                                   ("sf-b-1", 1798459200, "An older take about the new border of the recorder.")):
                assert page.evaluate("""async ([key, day, text]) => (await fetch('/api/v1/pinespeak/notebook/stagefright', {method: 'POST', headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + 't'.repeat(20)},
                    body: JSON.stringify({key, text, video: 'seg-0304.mkv', pc: 'DESK', recorded: day, seconds: 8.2})})).status""", [key, day, text]) == 200
        page.fill("#token", "t" * 20)
        page.locator("#connect button").first.click()
        page.locator("#rows .row").first.wait_for()
        assert "caller gets on air" not in page.locator("#rows").inner_text()
        if name == "phone":
            page.locator("#dock button").last.tap()
            page.wait_for_timeout(500)
        button = page.locator("#views button", has_text="StageFright")
        if name == "desk":
            order = page.evaluate("[...document.querySelectorAll('#views button')].map(b => b.innerText.split('\\n')[0].trim())")
            assert order.index("StageFright") == order.index("Removed") + 1, order
        button.click()
        until(lambda: page.locator("#listTitle").inner_text() == "StageFright", "StageFright's list")
        until(lambda: "radio page" in page.locator("#rows").inner_text(), "its entries")
        page.wait_for_timeout(700)
        if shots:
            page.screenshot(path=shots[0].replace(".png", f"-{name}.png"))
        page.locator("#rows .row", has_text="radio page").first.click()
        until(lambda: "caller gets on air" in page.locator("#page").inner_text(), "the whole transcript")
        page.wait_for_timeout(700)
        if shots:
            page.screenshot(path=shots[0].replace(".png", f"-{name}-page.png"))
        if name == "desk":
            few_words(page, shots)
    film_drag(browser, port, shots, problems)


def few_words(page, shots):
    """The dot isolates recordings of a few words, which are not in the list, and they are deleted as a set."""
    rows = lambda: page.locator("#rows").inner_text()  # noqa: E731
    page.wait_for_timeout(300)
    assert "Never" not in rows() and "Music for now" not in rows(), rows()
    page.click("#failed")
    until(lambda: page.locator("#rows .row").count() == 3, rows)
    assert [t.split(" (")[0] for t in page.locator("#rows .group .t").all_inner_texts()] == ["One word", "Two words", "Three words"], rows()
    page.locator("#failbar .kinds button", has_text="Three words").click()
    until(lambda: page.locator("#rows .row").count() == 2, rows)
    page.locator("#failbar .kinds button", has_text="Three words").click()
    if shots:
        page.wait_for_timeout(300)
        page.screenshot(path=shots[0].replace(".png", "-few.png"))
    row = page.locator("#rows .row", has_text="Oh shit")
    row.hover()
    row.locator(".whole").click()
    until(lambda: page.locator("#rows .row").count() == 2, rows)
    page.locator("#failbar .danger").click()
    page.locator("#dialog .danger, #dialog .primary").first.click()
    until(lambda: page.locator("#rows .row").count() == 0, rows)
    page.click("#failed")
    until(lambda: page.locator("#listTitle").inner_text() == "StageFright" and "Oh shit" in rows() and "radio page" in rows(), rows)


def film_drag(browser, port, shots, problems):
    """The recording's name dragged into the page becomes an MP4 there, kept by Spark, that plays."""
    import subprocess
    import tempfile
    film = Path(tempfile.mkdtemp()) / "a.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=2", "-pix_fmt", "yuv420p", str(film)], check=True)
    page = browser.new_context(viewport={"width": 1400, "height": 860}).new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: problems.append(str(e)))
    answers = [dict(status=409, json={"detail": "vidBox no longer has this recording"}), dict(body=film.read_bytes(), content_type="video/mp4")]

    def pinelink(route):
        url = route.request.url
        if url.endswith("/notebook"):
            answer = route.fetch()
            return route.fulfill(response=answer, body=answer.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
        if "/local/film?id=note" in url:
            return route.fulfill(**answers.pop(0))
        if "/local/" in url:
            return route.fulfill(status=404, json={"detail": "no"})
        route.continue_(headers={**route.request.headers, "authorization": "Bearer " + "t" * 20})
    page.route("**/*", pinelink)
    page.goto(f"http://localhost:{port}/notebook")
    page.locator("#rows .row").first.wait_for()
    page.locator("#views button", has_text="StageFright").click()
    page.locator("#rows .row", has_text="radio page").first.click()
    name, body = page.locator(".whereto .fromcam"), page.locator("#doc .body").first
    name.wait_for()
    assert page.evaluate("(() => { const all = [...document.querySelectorAll('.whereto > *')].map(n => n.getBoundingClientRect()); return all.every((r, k) => !k || r.left >= all[k - 1].right || r.top >= all[k - 1].bottom); })()"), "its line overlaps"
    said = body.inner_text().strip()
    page.wait_for_timeout(500)
    box = body.bounding_box()
    drop = {"target_position": {"x": 60, "y": box["height"] - 3}}
    name.drag_to(body, **drop)
    until(lambda: "no longer has" in page.locator("#say").inner_text(), "it says why it did not work")
    assert body.locator("img").count() == 0
    name.drag_to(body, **drop)
    until(lambda: body.locator("img[data-file]").count() == 1, "the film is in the page")
    assert body.locator("img").get_attribute("alt") == "seg-0304.mp4" and body.inner_text().strip() == said
    until(lambda: "is in the page" in page.locator("#say").inner_text(), "it says so")
    page.wait_for_timeout(600)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-film.png"))
    body.locator("img").click()
    until(lambda: page.evaluate("[...document.querySelectorAll('video')].some(v => v.currentTime > 0.2)"), "it plays")
    page.reload()
    page.locator("#rows .row").first.wait_for()
    page.locator("#views button", has_text="StageFright").click()
    page.locator("#rows .row", has_text="radio page").first.click()
    until(lambda: page.locator("#doc .body img[data-file]").count() == 1, "it is still there")
    page.locator(".whereto .fromcam").click()  # what was said in that recording
    until(lambda: page.locator("#rows .row").count() >= 1 and "seg-0304.mkv" in page.locator(".list").inner_text() and "radio page" in page.locator("#rows").inner_text(), "the list of that recording")


def card(browser, port, shots, problems):
    """The entry shown beside the widget: dragging marks words and copies them at once, Shift adds more, a click copies all."""
    page = browser.new_page(viewport={"width": 480, "height": 900})
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.add_init_script("""window.told = []; window.pineCard = {on: f => { window.show = f; }, ready: () => told.push(['ready']), size: () => {}, now: (id, text, files) => told.push(['now', id, text, files]), turn: (by, key) => told.push(['turn', by, key]), hold: on => told.push(['hold', on]),
        copy: () => told.push(['all']), part: (text, html, n) => { told.push(['part', text, html, n]); show({part: true}); }}""")
    page.goto(f"http://127.0.0.1:{port}/notebook")
    page.evaluate("""async key => { const r = await fetch('/api/v1/pinespeak/notebook/pages', {method: 'POST', headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + key}, body: JSON.stringify({title: 'Marked words',
        page: '<p>First line with <b>bold words</b> in it.</p><p>Second paragraph.</p><ol><li>Apples</li><li>Pears and <i>plums</i></li><li>Cherries</li></ol><p>The end.</p>'})}); if (!r.ok) throw Error(await r.text()); }""", "t" * 20)
    page.fill("#token", "t" * 20)
    page.click("#connect button")
    until(lambda: page.evaluate("told.some(x => x[0] === 'ready')"), "the card is ready")
    page.evaluate("show({by: 0, clock: false, left: false, high: 880})")
    until(lambda: "Marked words" in page.locator("#card").inner_text(), "the entry")
    page.wait_for_timeout(300)
    where = lambda word, end=False: page.evaluate("""([word, end]) => { const w = document.createTreeWalker(document.querySelector('#card .ctext'), NodeFilter.SHOW_TEXT); for (let n; n = w.nextNode();) { const k = n.data.indexOf(word); if (k < 0) continue;
        const r = document.createRange(); r.setStart(n, k); r.setEnd(n, k + word.length); const b = r.getBoundingClientRect(); return [end ? b.right - .5 : b.left + .5, b.top + b.height / 2]; } }""", [word, end])
    marked = lambda: page.evaluate("[...CSS.highlights.get('picked')].map(r => r.toString())")
    last = lambda: page.evaluate("told.filter(x => x[0] === 'part').at(-1)")

    def drag(a, b):
        page.mouse.move(*where(a))
        page.mouse.down()
        page.mouse.move(*[(x + y) / 2 for x, y in zip(where(a), where(b, True))], steps=4)
        page.mouse.move(*where(b, True), steps=4)
        page.mouse.up()
    drag("line", "bold")
    assert last()[1:] == ["line with bold", "<p>line with <b>bold</b></p>", 1], last()
    until(lambda: "Copied to the clipboard" in page.locator(".ccount").inner_text() and page.locator("canvas.shock").count() == 1, "said, and the letters shake")
    page.screenshot(path=shots[0]) if shots else None
    assert marked() == ["line with bold"] and not page.evaluate("told.some(x => x[0] === 'all')"), "marking is no click"
    page.keyboard.down("Shift")
    drag("Pears", "Cherries")
    page.keyboard.up("Shift")
    assert last()[1] == "line with bold\n2. Pears and plums\n3. Cherries" and last()[3] == 2, last()
    assert last()[2] == '<p>line with <b>bold</b></p><ol start="2"><li>Pears and <i>plums</i></li><li>Cherries</li></ol>', last()
    until(lambda: "2 pieces copied" in page.locator(".ccount").inner_text(), "how many")
    page.wait_for_timeout(1200)
    page.screenshot(path=shots[0].replace(".png", "-two.png")) if shots else None
    drag("end", "Second")  # backwards, over several paragraphs, in place of the pieces before
    assert last()[1] == "paragraph.\n1. Apples\n2. Pears and plums\n3. Cherries\nThe" and last()[3] == 1, last()
    x, y = where("Apples")
    page.mouse.click(x, y)
    until(lambda: page.evaluate("told.at(-1)[0]") == "all" and marked() == [], "a click still copies all of it")
    holds = page.evaluate("told.filter(x => x[0] === 'hold').map(x => x[1])")
    assert holds == [True, False] * 3, holds
    # Shift and the wheel: PineShare, with the pictures themselves. Every list begins at its newest entry.
    page.evaluate("""async key => { const c = document.createElement('canvas'); c.width = 300; c.height = 200; const g = c.getContext('2d'); g.fillStyle = '#c84'; g.fillRect(0, 0, 300, 200);
        const send = async (name, body) => { const r = await fetch('/api/v1/pinespeak/notebook/board?name=' + name, {method: 'POST', headers: {'Content-Type': 'application/octet-stream', Authorization: 'Bearer ' + key}, body}); if (!r.ok) throw Error(await r.text()); };
        await send('model.blend', new Blob(['abc'])); await send('orange.png', await new Promise(f => c.toBlob(f))); }""", "t" * 20)
    show = lambda by, view: page.evaluate("([by, view]) => show({by, view, clock: false, left: false, high: 880})", [by, view])
    shown = lambda: page.locator("#card").inner_text()
    show(3, "board")
    until(lambda: "PineShare: 1 of " in shown() and "orange" in shown(), lambda: shown())
    until(lambda: page.evaluate("document.querySelector('#card .cfiles img')?.naturalWidth") == 300, "the picture itself")
    now = page.evaluate("told.filter(x => x[0] === 'now').at(-1)")
    assert now[3] is True, now
    page.wait_for_timeout(300)
    page.screenshot(path=shots[0].replace(".png", "-shared.png")) if shots else None
    show(1, "board")
    until(lambda: "PineShare: 2 of " in shown() and "model.blend" in page.locator("#card .cfile").inner_text(), lambda: shown())
    show(1, "all")
    until(lambda: "PineShare" not in shown().split("Click to copy")[-1] and "1 of " in shown(), lambda: shown())
    assert page.evaluate("told.filter(x => x[0] === 'now').at(-1)")[3] is False
    page.route("**/notebook/pages?*view=reminders*", lambda r: r.fulfill(json={"items": [], "total": 0}))
    show(1, "reminders")
    until(lambda: "Nothing in Reminders yet" in shown(), lambda: shown())
    show(1, "all")
    until(lambda: "1 of " in shown(), lambda: shown())
    page.keyboard.down("Shift")
    page.mouse.wheel(0, 100)
    page.keyboard.up("Shift")
    until(lambda: page.evaluate("told.at(-1)") == ["turn", 1, "shift"], "the key goes along")
    page.close()


def past(browser, port, shots, problems):
    """Versions: two computers and an agent write the same page, and every change is taken, left, edited or brought back."""
    import urllib.parse

    base = f"http://127.0.0.1:{port}"
    pages = []
    for _ in range(2):
        page = browser.new_context(viewport={"width": 1400, "height": 900}).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(f"{base}/notebook")
        page.fill("#token", "t" * 20)
        page.click("#connect button")
        page.locator("#rows .row").first.wait_for()
        pages.append(page)
    mac, pc = pages
    wait = lambda check, what, seconds=8: until(lambda: (mac.wait_for_timeout(30), pc.wait_for_timeout(30), check())[2], what, seconds)
    wait(lambda: pc.evaluate("hearing") and mac.evaluate("hearing"), "both listen")
    target = mac.locator("#rows .row").nth(1)
    pid = target.get_attribute("data-id")
    row, url = f'#rows .row[data-id="{pid}"]', "/notebook/pages/" + urllib.parse.quote(pid, safe="")
    words = lambda p: p.evaluate("[...document.querySelectorAll('#doc .body > *')].map(n => n.textContent.trim())")
    kept = lambda: mac.evaluate("async u => { const d = document.createElement('div'); d.innerHTML = (await api(u)).page; return [...d.children].map(n => n.textContent.trim()); }", url)
    start = "<h2>Plan</h2><p>The red car drives fast.</p><p>Second line.</p><h2>Shopping</h2><ul><li>milk</li><li>bread</li></ul><p>End.</p>"
    mac.evaluate("([u, page]) => api(u, {page})", [url, start])
    target.click()
    pc.locator(row).click()
    wait(lambda: len(words(mac)) == len(words(pc)) == 6, lambda: f"open on both: {words(mac)} {words(pc)} {[p.evaluate('[[...stale.keys()].length, behind, drafts.size, hearing]') for p in pages]}")

    def typed(p, line, text, key="End"):
        p.evaluate("""([line, key]) => { const n = [...document.querySelectorAll('#doc .body > *')].find(x => x.textContent.startsWith(line)), r = document.createRange();
            document.querySelector('#doc .body').focus(); r.selectNodeContents(n); r.collapse(key !== 'End'); getSelection().removeAllRanges(); getSelection().addRange(r); }""", [line, key])
        p.keyboard.type(text)
    # Different lines at the same time: both are there, on both computers, and nobody is asked.
    typed(mac, "Second", " From the Mac.")
    typed(pc, "End", " From the PC.")
    both = lambda p: "Second line. From the Mac." in words(p) and "End. From the PC." in words(p)
    wait(lambda: both(mac) and both(pc), lambda: f"merged: {words(mac)} {words(pc)}")
    assert mac.locator(".openends").count() == 0 and kept() == words(pc)
    # The same place in the same line: a conflict, shown on both; going on typing makes no second one.
    for p in pages:
        p.wait_for_timeout(950)
    typed(mac, "The red", " Said the Mac.")
    typed(pc, "The red", " Said the PC.")
    wait(lambda: kept()[1] in ("The red car drives fast. Said the Mac.", "The red car drives fast. Said the PC."), "one of both on the page")
    pc.keyboard.type(" More.")
    wait(lambda: mac.locator(".openends.clash").count() == 1 and pc.locator(".openends.clash").count() == 1 and pc.locator(row + " .ends.clash").count() == 1, "the conflict is shown")
    pc.locator(".openends").click()
    dialog = pc.locator("#dialog")
    dialog.locator(".pastrow.on").wait_for()
    said = lambda: dialog.locator(".pastrows").inner_text()
    wait(lambda: "Said the Mac." in said() and "Said the PC." in said(), lambda: said())
    if shots:
        pc.screenshot(path=shots[0])
    dialog.get_by_role("button", name="Both").click()
    wait(lambda: pc.locator(".openends").count() == 0 and mac.locator(".openends").count() == 0, "settled on both")
    assert sum("Said the" in x for x in kept()) == 2, kept()
    # Everybody is named, and what was decided can still be read.
    wait(lambda: "Decided" in dialog.locator(".pastlist").inner_text() and "Merged" in dialog.locator(".pastlist").inner_text(), "in the list")
    pc.keyboard.press("Escape")
    # An agent suggests: line by line, word by word, by section.
    now = pc.evaluate("async u => (await api(u)).page", url)
    better = now.replace("Second line. From the Mac.", "Second row, from the big Mac.").replace("<li>bread</li>", "<li>bread</li><li>butter</li>").replace("End.", "The end.")
    pc.evaluate("([u, page]) => api(u + '/propose', {page, by: 'Claude', note: 'Clearer words'})", [url, better])
    wait(lambda: mac.locator(".openends").count() == 1, "suggested")
    assert kept() == words(pc)
    pc.locator(".openends").click()
    changes = dialog.locator(".pastchange")
    wait(lambda: changes.count() == 3, lambda: f"three changes, not {changes.count()}")
    changes.nth(0).locator("button.w.new", has_text="row").click()  # not this word
    assert dialog.locator(".act .primary").inner_text() == "Apply 1 of 3 changes"
    changes.nth(1).get_by_role("button", name="Accept").click()
    if shots:
        pc.screenshot(path=shots[1])
    dialog.locator(".act .primary").click()
    wait(lambda: changes.count() == 1, "one is left")
    got = kept()
    assert any("Second line" in x and "big Mac" in x for x in got) and "milkbreadbutter" in got and any(x.startswith("End.") for x in got), got
    changes.nth(0).get_by_role("button", name="Edit").click()
    dialog.locator(".edit").click()
    pc.keyboard.press("Control+a")
    pc.keyboard.type("Finished.")
    dialog.locator(".act .primary").click()
    wait(lambda: "Finished." in kept() and pc.locator(".openends").count() == 0, lambda: f"edited: {kept()}")
    # Back to an earlier state, of one section and of all.
    before = kept()
    while dialog.locator(".pastlist .pastmore").count():
        dialog.locator(".pastlist .pastmore").first.click()
    dialog.locator(".pastrow.knot").nth(-2).click()  # the plan as it was first typed
    dialog.locator(".pastsection", has_text="Shopping").wait_for()
    dialog.locator(".pastsection", has_text="Shopping").get_by_role("button", name="Take section back").click()
    if shots:
        pc.screenshot(path=shots[2])
    dialog.locator(".act .primary").click()
    wait(lambda: "milkbread" in kept() and "End." in kept() and any("big Mac" in x for x in kept()), lambda: f"one section: {kept()}")
    dialog.locator(".pastlist .pastrow.knot").nth(1).click()
    dialog.get_by_role("button", name="Bring back this whole version").click()
    wait(lambda: kept() == before, lambda: f"as it was: {kept()} {before}")
    mac.evaluate("document.activeElement.blur()")
    wait(lambda: words(mac) == words(pc), lambda: f"shown on both: {words(mac)} {words(pc)}")
    # What one version changed.
    dialog.locator(".pasthead select").select_option("before")
    wait(lambda: dialog.locator(".pastdo").count() == 0 and changes.count() > 0, "only to look at")
    pc.keyboard.press("Escape")
    # Going back in formatting alone, while the cursor stands elsewhere on the page.
    typed(pc, "Plan", "", "Home")
    pc.wait_for_timeout(1000)
    mac.evaluate("async u => { const i = await api(u); await api(u, {page: i.page.replace('Finished.', '<b>Finished.</b>') + '<p>And one more.</p>'}); }", url)
    wait(lambda: pc.locator("#doc .body b", has_text="Finished.").count() == 1 and "And one more." in words(pc), "formatting comes too")


def copying(browser, port, share, problems):
    """Pictures and words copied where a browser gives no clipboard: over plain http, as on a phone. Never on somebody's own screen, since it uses the real clipboard."""
    assert os.environ.get("DISPLAY") and sys.platform != "win32", "run this under xvfb-run"
    page = browser.new_context(viewport={"width": 1300, "height": 860}).new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.goto(f"http://{share.address}:{share.port_now}/")
    until(lambda: (page.wait_for_timeout(50), share.asking())[1], "asks")
    share.answer(share.asking()[0]["id"], True)
    page.locator("#rows .row").first.wait_for()
    assert page.evaluate("isSecureContext") is False
    page.locator("#rows .row").first.click()
    body = page.locator("#doc .body").first
    body.click()
    page.evaluate("""async () => { const c = document.createElement('canvas'); c.width = 320; c.height = 200; const g = c.getContext('2d'); g.fillStyle = 'teal'; g.fillRect(0, 0, 320, 200);
        const d = new DataTransfer(); d.items.add(new File([await new Promise(f => c.toBlob(f, 'image/png'))], 'shot.png', {type: 'image/png'}));
        document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); }""")
    img = page.locator("#doc .body img[data-file]")
    img.wait_for()
    page.evaluate("""() => { const t = document.createElement('div'); t.id = 'into'; t.contentEditable = true; t.style = 'position:fixed;right:0;bottom:40px;width:90px;height:40px;z-index:99;background:#333';
        t.addEventListener('paste', async e => { e.preventDefault(); e.stopImmediatePropagation(); const f = [...e.clipboardData.items].find(i => i.type === 'image/png')?.getAsFile();
            const b = f && await createImageBitmap(f); window.got = b ? [b.width, b.height] : e.clipboardData.getData('text/plain'); }); document.body.append(t); }""")

    def pasted():
        page.evaluate("window.got = undefined")
        page.locator("#into").click()
        page.keyboard.press("Control+v")
        until(lambda: (page.wait_for_timeout(50), page.evaluate("window.got !== undefined"))[1], "pasted")
        return page.evaluate("window.got")

    def words(text):
        page.evaluate("t => { const b = document.createElement('button'); b.id = 'w'; b.style = 'position:fixed;left:0;bottom:0;z-index:99'; b.textContent = 'w'; b.onclick = () => copy(t); document.body.append(b); }", text)
        page.click("#w")
        page.evaluate("document.getElementById('w').remove()")
        assert pasted() == text
    said = lambda: page.locator("#say").inner_text()
    words("words between")
    # From the menu of the picture.
    img.click(button="right")
    until(lambda: (page.wait_for_timeout(50), page.evaluate("!!heldPicture?.ready"))[1], "held")
    page.locator("#menu button", has_text="Copy Picture").click()
    until(lambda: (page.wait_for_timeout(50), said() == "Picture copied")[1], said)
    assert page.locator(".byhand").count() == 0 and pasted() == [320, 200]
    # From its bar, before it could be made ready: one more press.
    words("words again")
    page.evaluate("$('say').textContent = ''; heldPicture.f.remove(); heldPicture = null")
    page.evaluate("() => { const f = [...items.values()].flatMap(i => i.files || []).find(f => f.name.endsWith('.png')), b = document.createElement('button'); b.id = 'late'; b.textContent = 'late'; b.style = 'position:fixed;left:0;bottom:0;z-index:99'; b.onclick = () => setTimeout(() => guard(copyPicture)(f), 5500); document.body.append(b); }")
    page.click("#late")
    page.locator(".byhand img").wait_for(timeout=12000)
    page.locator(".byhand").get_by_role("button", name="Copy").click()
    until(lambda: (page.wait_for_timeout(50), said() == "Picture copied")[1], said)
    assert page.locator(".byhand").count() == 0 and pasted() == [320, 200]


def reel(browser, port, shots, problems):
    """The media gizmo below the clock: pictures, films and sounds of a page and its sub pages, with their controls."""
    import base64
    import io
    import subprocess
    import urllib.parse

    from PIL import Image
    folder = Path(tempfile.mkdtemp())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=24:duration=6", "-f", "lavfi", "-i", "sine=440:duration=6", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                    "-c:a", "aac", "-movflags", "+faststart", str(folder / "film.mp4")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=300:duration=4", str(folder / "tune.mp3")], check=True)

    def picture(colour, size=(400, 260)):
        out = io.BytesIO()
        Image.new("RGB", size, colour).save(out, "PNG")
        return base64.b64encode(out.getvalue()).decode()
    page = browser.new_context(viewport={"width": 1400, "height": 860}).new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.goto(f"http://127.0.0.1:{port}/notebook")
    page.fill("#token", "t" * 20)
    page.click("#connect button")
    page.locator("#rows .row").first.wait_for()
    wait = lambda check, what, seconds=8: until(lambda: (page.wait_for_timeout(50), check())[1], what, seconds)
    first, second = (page.locator("#rows .row").nth(n).get_attribute("data-id") for n in (1, 2))
    row = lambda pid: page.locator(f'#rows .row[data-id="{pid}"]')
    paste = """files => { const d = new DataTransfer(); for (const [n, t, b] of files) d.items.add(new File([Uint8Array.from(atob(b), c => c.charCodeAt(0))], n, {type: t}));
        const b = document.querySelector('#doc .body'); b.focus(); getSelection().selectAllChildren(b); getSelection().collapseToEnd(); b.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); }"""
    data = lambda name: base64.b64encode((folder / name).read_bytes()).decode()
    tiles = page.locator("#reel .mtile")
    names = lambda: page.evaluate("[...document.querySelectorAll('#reel .mtile')].map(n => n.title)")
    row(second).click()
    wait(lambda: page.locator("#doc .when").count() == 1, "the clock")
    assert page.locator("#reel .mbox").count() == 0  # nothing to show, so nothing is there
    page.evaluate(paste, [["below.png", "image/png", picture("purple", (200, 500))]])
    wait(lambda: names() == ["below.png"], names)
    row(first).click()
    page.evaluate(paste, [[f"shot {n}.png", "image/png", picture(c)] for n, c in enumerate(("red", "teal", "orange", "navy"))])
    wait(lambda: len(names()) == 4, names)
    page.evaluate(paste, [["film.mp4", "video/mp4", data("film.mp4")]])
    wait(lambda: len(names()) == 5, names, 15)
    page.evaluate("([id, b]) => toBoard({files: [[new File([Uint8Array.from(atob(b), c => c.charCodeAt(0))], 'tune.mp3', {type: 'audio/mpeg'}), 'tune.mp3']], folders: [], text: '', html: ''}, id)", [first, data("tune.mp3")])
    wait(lambda: len(names()) == 6 and names()[-1] == "tune.mp3", names, 15)
    # A page below it: its media come after, under its name.
    page.evaluate("async ([a, b]) => { await place([b], {parent: a}); }", [first, second])
    wait(lambda: names()[-1] == "below.png" and page.locator("#reel .msub").count() == 1, names)
    page.wait_for_timeout(700)
    boxes = page.evaluate("[...document.querySelectorAll('#reel .mpic')].map(n => { const r = n.getBoundingClientRect(); return [r.width, r.height]; })")
    # Each has the shape of its picture or film, without borders.
    assert all(abs(w / h - r) < .02 for (w, h), r in zip(boxes, [400 / 260] * 4 + [16 / 9, 4 / 3, 200 / 500])), boxes
    page.evaluate("""async id => { const img = document.querySelector('#doc .body img'), f = items.get(id).files.find(x => x.id === img.dataset.file), s = await trimSource(id, f);
        await setCrop(s, [20, 10, 100, 240], id, f, img, 1); }""", first)
    wait(lambda: "cropped" in names()[0] and len(names()) == 7, names, 1)
    w, h = page.evaluate("(() => { const r = document.querySelector('#reel .mpic').getBoundingClientRect(); return [r.width, r.height]; })()")
    assert abs(w / h - 100 / 240) < .01, (w, h)
    page.wait_for_timeout(400)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-crop.png"))
    clock, box, text = (page.locator(x).first.bounding_box() for x in ("#doc .when", "#reel .mbox", "#doc .body"))
    assert abs(clock["x"] - box["x"]) < 1.5 and abs(clock["width"] - box["width"]) < 1.5 and abs(tiles.first.bounding_box()["width"] - clock["width"]) < 1.5 and box["y"] > clock["y"] + clock["height"] and box["x"] + box["width"] < text["x"], (clock, box, text)
    assert box["y"] + box["height"] <= page.evaluate("$('page').getBoundingClientRect().bottom") + 1, box
    if shots:
        page.screenshot(path=shots[0])
    # It scrolls by itself, not the page.
    page.mouse.move(box["x"] + 100, box["y"] + 100)
    page.mouse.wheel(0, 500)
    wait(lambda: page.evaluate("document.querySelector('.mlist').scrollTop") > 300, "scrolled")
    assert page.evaluate("$('page').scrollTop") == 0
    # The film: play, speeds, volume, start over, position.
    film = page.locator("#reel .mtile.video")
    film.scroll_into_view_if_needed()
    state = lambda: film.locator("video").evaluate("v => ({on: !v.paused, at: v.currentTime, rate: v.playbackRate, volume: v.volume, muted: v.muted, long: v.duration})")
    wait(lambda: state()["long"] > 5, "read")
    shown = lambda: page.evaluate("[...document.querySelectorAll('#reel .mctl')].filter(n => n.offsetHeight).length")
    assert shown() == 0, "only the pictures"
    film.locator(".mpic").click()
    wait(lambda: state()["on"] and state()["at"] > .3 and shown() == 1, state)
    for label, rate in (("Slow motion, a quarter of the speed", .25), ("Half the speed", .5), ("One and a half times the speed", 1.5), ("Twice the speed", 2), ("Normal speed", 1)):
        film.get_by_role("button", name=label).click()
        wait(lambda: state()["rate"] == rate, state)
        assert film.locator(".speeds [aria-pressed=true]").count() == 1
    slide = lambda name, value: film.get_by_role("slider", name=name).evaluate("(n, v) => { n.value = v; n.dispatchEvent(new Event('input', {bubbles: true})); n.dispatchEvent(new Event('change', {bubbles: true})); }", value)
    slide("Volume", 30)
    wait(lambda: abs(state()["volume"] - .3) < .01, state)
    film.get_by_role("button", name="Mute").click()
    wait(lambda: state()["muted"], state)
    film.get_by_role("button", name="Sound on").click()
    slide("Position in film.mp4", 500)
    wait(lambda: 2.8 < state()["at"] < 4.2 and not state()["muted"], state)
    if shots:
        page.wait_for_timeout(250)
        page.screenshot(path=shots[1])
    # Typing, and a change from elsewhere, leave it playing.
    page.evaluate("async id => { const i = await api(path(id)); await api(path(id), {page: i.page + '<p>From elsewhere</p>'}); }", first)
    wait(lambda: "From elsewhere" in page.locator("#doc .body").first.inner_text(), "changed")
    film.get_by_role("button", name="Start over").click()
    wait(lambda: state()["on"] and state()["at"] < 1.5, state)
    page.evaluate("async id => { const i = await api(path(id)); await api(path(id), {page: i.page + '<p>Once more</p>'}); }", first)
    wait(lambda: "Once more" in page.locator("#doc .body").first.inner_text(), "changed")
    assert state()["on"], "it went on"
    # One at a time.
    page.locator("#reel .mtile.audio .mpic").click()
    wait(lambda: not state()["on"] and page.locator("#reel audio").evaluate("a => !a.paused"), "the other one stops")
    assert shown() == 1 and page.locator("#reel .mtile.chosen.audio").count() == 1, "its controls are the ones shown"
    # The button in the left corner.
    page.evaluate("""() => { window.taken = []; navigator.clipboard.write = async list => { for (const i of list) taken.push(i.types.join()); }; }""")
    page.evaluate("document.querySelector('.mlist').scrollTop = 0")
    shot, copy = tiles.first, tiles.first.locator(".mcopy button")
    at = shot.bounding_box()
    page.mouse.move(at["x"] + at["width"] - 20, at["y"] + at["height"] - 20)
    wait(lambda: copy.evaluate("n => getComputedStyle(n).opacity") == "0", "only in the corner")
    page.mouse.move(at["x"] + 20, at["y"] + 20)
    wait(lambda: copy.evaluate("n => getComputedStyle(n).opacity") == "1", "in the corner")
    copy.click()
    wait(lambda: page.evaluate("taken") == ["image/png"], lambda: page.evaluate("taken"))
    # A click goes there; a double click on the heading folds it into a line, and a click brings it back.
    tiles.nth(3).locator(".mpic").click()
    wait(lambda: page.locator("#doc .body img.found").count() == 1, "found on the page")
    page.evaluate("$('page').scrollTop = 0")
    media_bar_and_thumbnails(page, first, tiles, wait, shots)
    page.locator("#reel .mhead2").dblclick()
    wait(lambda: page.locator("#reel .folded").count() == 1 and page.locator("#reel .mbox").bounding_box()["height"] < 32, "a line")
    page.wait_for_timeout(600)
    assert page.locator("#reel .folded").count() == 1
    if shots:
        page.screenshot(path=shots[2])
    page.locator("#reel .mhead2").click()
    wait(lambda: page.locator("#reel .folded").count() == 0 and tiles.count() == 7, "open again")
    page.locator("#reel .mhead2").dblclick()
    wait(lambda: page.locator("#reel .folded").count() == 1, "a line again")
    page.locator("#reel .mhead2").dblclick()
    page.wait_for_timeout(500)
    assert page.locator("#reel .folded").count() == 0, "a double click opens it too"
    # Scrolled down, it stays beside the text and gets the whole height.
    page.evaluate("$('page').scrollTop = 500")
    wait(lambda: abs(page.locator("#reel .mbox").bounding_box()["y"] - page.evaluate("$('page').getBoundingClientRect().top") - 12) < 2, lambda: page.locator("#reel .mbox").bounding_box())
    # Several pages at once: each has its own, none on top of the next clock.
    row(first).click()
    page.locator("#rows .row").nth(0).click(modifiers=["Control"])
    wait(lambda: page.locator("#doc .sec").count() == 2, "two pages")
    page.wait_for_timeout(500)
    over = page.evaluate("(() => { const a = [...document.querySelectorAll('#reel .mbox,#doc .when')].map(n => n.getBoundingClientRect()).sort((x, y) => x.top - y.top); return a.some((r, k) => k && a[k - 1].bottom > r.top + 1); })()")
    assert not over, "one on top of another"
    # A narrow window: a row above the text.
    row(first).click()
    page.set_viewport_size({"width": 900, "height": 800})
    wait(lambda: page.locator("#reel .across").count() == 1, "across")
    page.wait_for_timeout(400)
    b, body = page.locator("#reel .mbox").bounding_box(), page.locator("#doc .body").first.bounding_box()
    assert b["y"] + b["height"] <= body["y"] + 1, (b, body)
    if shots:
        page.screenshot(path=shots[3])


def media_bar_and_thumbnails(page, first, tiles, wait, shots):
    """The bar at the bottom while something plays, the pictures in the list, and which frame stands for a film."""
    bar, film = page.locator("#airbar"), page.locator("#reel .mtile.video")
    on = lambda kind: page.locator(f"#reel {kind}").evaluate("m => !m.paused")
    button = lambda name: bar.get_by_role("button", name=name, exact=True)
    assert bar.is_visible() and on("audio")  # the sound still plays
    button("Pause").click()
    wait(lambda: not on("audio") and button("Play").count() == 1, "paused from the bar")
    page.wait_for_timeout(1200)
    assert bar.is_visible(), "it stays while it can go on"
    button("Previous").click()
    wait(lambda: on("video") and not on("audio"), "the film before it")
    button("Next").click()
    wait(lambda: on("audio") and not on("video"), "the sound after it")
    b, days, gadgets = bar.bounding_box(), page.locator("#focusDay").bounding_box(), page.locator("#gadgets").bounding_box()
    assert days["x"] + days["width"] < b["x"] and b["x"] + b["width"] <= gadgets["x"] + 1, (days, b, gadgets)
    button("Media on this page").click()
    items = page.locator("#pop.airlist button")
    wait(lambda: items.count() == 7 and page.locator("#pop.airlist .thumb img").count() == 6, "all of it, with pictures")
    assert page.locator("#pop.airlist [aria-current=true]").inner_text() == "tune.mp3"
    if shots:
        page.wait_for_timeout(200)
        page.screenshot(path=shots[0].replace(".png", "-bar.png"))
    items.filter(has_text="film.mp4").click()
    wait(lambda: on("video") and page.locator("#pop").is_hidden(), "played from the list")
    button("Pause").click()
    # The list shows them. The words stay where those of other files are.
    rows = page.locator("#rows .extra.seen")
    if page.get_by_text("that were added").count():
        page.get_by_text("that were added").first.click()
    wait(lambda: rows.filter(has_text="film.mp4").locator(".thumb img").count() == 1, "a thumbnail in the list")
    pic, words = rows.filter(has_text="film.mp4").locator(".thumb").bounding_box(), rows.filter(has_text="film.mp4").locator(".t").bounding_box()
    assert pic["width"] == 44 and pic["x"] + pic["width"] < words["x"], (pic, words)
    src = lambda: rows.filter(has_text="film.mp4").locator(".thumb img").get_attribute("src")
    before, poster = src(), page.locator('#doc .body img[alt="film.mp4"]').get_attribute("src")
    # Two clicks in the list open the editor; the thumbnail is its second side.
    rows.filter(has_text="film.mp4").locator(".thumb").dblclick()
    page.locator("#dialog .modes").wait_for()
    assert page.locator("#dialog .touchstage").count() == 1 and page.get_by_role("button", name="Crop and Edit").get_attribute("aria-pressed") == "true"
    page.get_by_role("button", name="Thumbnail", exact=True).click()
    page.locator("#dialog .momentline").wait_for()
    page.locator("#dialog .momentline input").evaluate("n => { n.value = 4; n.dispatchEvent(new Event('input', {bubbles: true})); }")
    wait(lambda: "0:04.0 / 0:06" in page.locator("#dialog .told").inner_text(), "the moment")
    assert page.locator("#dialog .momentline svg *").count() == 2
    page.locator("#dialog canvas.touch").focus()
    page.keyboard.press("Shift+ArrowLeft")
    wait(lambda: "0:03.0" in page.locator("#dialog .told").inner_text(), "a second back")
    c = page.locator("#dialog canvas.touch").bounding_box()
    page.mouse.move(c["x"] + c["width"] * .25, c["y"] + c["height"] * .25)
    page.mouse.down()
    page.mouse.move(c["x"] + c["width"] * .75, c["y"] + c["height"] * .75, steps=5)
    page.mouse.up()
    page.wait_for_timeout(300)
    if shots:
        page.screenshot(path=shots[0].replace(".png", "-thumb.png"))
    page.get_by_role("button", name="Use as Thumbnail").click()
    wait(lambda: page.locator("#dialog").is_hidden() and rows.filter(has_text="film.mp4").locator(".thumb img").count() == 1 and src() != before, "the new one in the list")
    choice = page.evaluate("async () => { const f = [...items.values()].flatMap(i => i.files || []).find(f => f.name === 'film.mp4'); return [await api('/notebook/files/' + f.id + '/look/choice'), !!f.look]; }")
    assert abs(choice[0]["seconds"] - 3) < .05 and abs(choice[0]["crop"][0] - .25) < .02 and abs(choice[0]["crop"][2] - .5) < .02 and choice[1], choice
    wait(lambda: page.locator('#doc .body img[alt="film.mp4"]').get_attribute("src") != poster, "the film in the text too")
    wait(lambda: (film.locator("video").get_attribute("poster") or "").startswith("blob:"), "and beside the page")
    # Two clicks beside the page, and back to what is chosen by itself. A picture has the same two sides.
    film.locator(".mpic").dblclick()
    page.get_by_role("button", name="Thumbnail", exact=True).click()
    wait(lambda: "0:03.0" in page.locator("#dialog .told").inner_text(), "it remembers")
    page.get_by_role("button", name="As It Was").click()
    wait(lambda: page.locator("#dialog").is_hidden() and not film.locator("video").get_attribute("poster"), "chosen by itself again")
    tiles.nth(2).locator(".mpic").dblclick()
    page.get_by_role("button", name="Thumbnail", exact=True).click()
    page.locator("#dialog .thumbtry").wait_for()
    assert page.locator("#dialog .momentline").count() == 0
    page.keyboard.press("Escape")
    wait(lambda: page.locator("#dialog").is_hidden(), "closed")
    if shots:
        page.wait_for_timeout(400)
        page.screenshot(path=shots[0].replace(".png", "-list.png"))
    # Another page: nothing plays there, so the bar goes.
    page.locator("#rows .row").nth(0).click()
    wait(lambda: bar.is_hidden(), "gone with the page")
    page.locator(f'#rows .row[data-id="{first}"]').click()
    wait(lambda: tiles.count() == 7, "back")
    page.evaluate("$('page').scrollTop = 0")


def past_asks(browser, port, shots, problems, share):
    """A device without the digits asks, and the computer allows it or turns it away."""
    pc = browser.new_context(viewport={"width": 1300, "height": 860}).new_page()
    phone = browser.new_context(viewport={"width": 390, "height": 800}, user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605 Mobile", has_touch=True, is_mobile=True).new_page()
    for p in (pc, phone):
        p.set_default_timeout(8000)
        p.on("pageerror", lambda e: problems.append(str(e)))
    pc.goto(f"http://127.0.0.1:{port}/notebook")
    pc.fill("#token", "t" * 20)
    pc.click("#connect button")
    pc.locator("#rows .row").first.wait_for()
    until(lambda: (pc.wait_for_timeout(50), pc.evaluate("askedMark !== null"))[1], "listens")
    share.asks.clear()  # this browser asked too, before it signed in
    until(lambda: (pc.wait_for_timeout(50), pc.locator("#asks").is_hidden())[1], "nobody asks")
    phone.goto(f"http://127.0.0.1:{share.port_now}/")
    pc.locator("#asks .askin").wait_for()
    number = phone.locator("#askBox .asknumber").inner_text()
    assert pc.locator("#asks .asknumber").inner_text() == number and "iPhone wants to open PineNote" in pc.locator("#asks").inner_text()
    if shots:
        pc.screenshot(path=shots[0])
        phone.screenshot(path=shots[1])
    pc.locator("#asks").get_by_role("button", name="Turn away").click()
    phone.locator("#askBox", has_text="did not let").wait_for()
    assert pc.locator("#asks").is_hidden() and phone.locator("#app").is_hidden()
    phone.get_by_role("button", name="Ask again").click()
    phone.locator("#askBox", has_text="turned away").wait_for()
    share.turned.clear()
    phone.reload()
    pc.evaluate("void lettersDialog(null)")  # a window of PineNote is open: it is asked above it
    pc.locator("#dialog[open]").wait_for()
    pc.locator("#asks").get_by_role("button", name="Allow").click()
    phone.locator("#app").wait_for()
    assert phone.evaluate("(async () => (await api('/notebook/share/join')).known)()") and pc.locator("#asks").is_hidden()


def together(browser, port, shots, problems):
    """Two computers: what is pasted on one is on the other at once, listed below its page, and nobody's typing takes it away."""
    import base64
    import io

    from PIL import Image

    def picture(colour):
        out = io.BytesIO()
        Image.new("RGB", (300, 160), colour).save(out, "PNG")
        return base64.b64encode(out.getvalue()).decode()
    paste = """([name, b64]) => { const d = new DataTransfer(); d.items.add(new File([Uint8Array.from(atob(b64), c => c.charCodeAt(0))], name, {type: 'image/png'}));
        document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); }"""
    pages = []
    for _ in range(2):
        page = browser.new_context(viewport={"width": 1300, "height": 860}).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(f"http://127.0.0.1:{port}/notebook")
        page.fill("#token", "t" * 20)
        page.click("#connect button")
        page.locator("#rows .row").first.wait_for()
        pages.append(page)
    mac, pc = pages
    wait = lambda check, what, seconds=8: until(lambda: (mac.wait_for_timeout(30), pc.wait_for_timeout(30), check())[2], what, seconds)
    wait(lambda: pc.evaluate("hearing") and mac.evaluate("hearing"), "both listen")
    target = mac.locator("#rows .row").nth(2)
    pid, title = target.get_attribute("data-id"), target.locator(".t").inner_text()
    row = f'#rows .row[data-id="{pid}"]'
    kept = "[...document.querySelectorAll('#doc .body img[data-file]')].map(n => n.alt)"

    def write(page, words):
        page.locator("#doc .body").first.click()
        page.keyboard.press("Control+End")
        page.keyboard.type(words)
    # The page is not open on the other computer.
    target.click()
    write(mac, " x")
    mac.keyboard.press("Enter")
    mac.evaluate(paste, ["error 1.png", picture("red")])
    wait(lambda: mac.evaluate(kept) == ["error 1.png"], "kept")
    done = time.time()
    pc.locator(row + ".news").wait_for()
    pc.locator("#rows .extra", has_text="error 1.png").wait_for()
    pc.locator("#added").wait_for()
    print("on the other computer after", round(time.time() - done, 2), "s;", pc.locator("#added").inner_text())
    assert title.split(" x")[0][:12] in pc.locator("#added").inner_text() and pc.locator("#views [data-view=updated]").inner_text().split() == ["Recently", "updated", "1", "new"]
    assert not mac.locator("#added").is_visible() and mac.locator(row + ".news").count() == 0 and mac.locator("#rows .extra").count() == 1
    if shots:
        pc.screenshot(path=shots[0])
    pc.locator("#added").click()
    pc.locator("#doc .body img[data-file].found").wait_for()
    wait(lambda: pc.locator(row + ".news").count() == 0 and "new" not in pc.locator("#views [data-view=updated]").inner_text(), "seen")
    # It is open there, and the cursor stands in it.
    pc.locator("#doc .body").first.click()
    pc.evaluate("""() => { const b = document.querySelector('#doc .body'), r = document.createRange(), n = document.createTreeWalker(b, NodeFilter.SHOW_TEXT).nextNode(); r.setStart(n, 3); r.collapse(true); getSelection().removeAllRanges(); getSelection().addRange(r); window.spot = n; }""")
    pc.wait_for_timeout(1000)
    mac.evaluate(paste, ["error 2.png", picture("blue")])
    wait(lambda: pc.evaluate(kept) == ["error 1.png", "error 2.png"], lambda: f"in the open page: {pc.evaluate(kept)}")
    assert pc.evaluate("getSelection().anchorNode === spot && spot.isConnected && getSelection().anchorOffset === 3 && document.activeElement.matches('.body')")
    # Both at once: what is typed here is saved after a picture came there.
    pc.evaluate("window.keepFresh = freshen; freshen = () => {}; window.keepUp = catchUp; catchUp = () => {}")
    mac.evaluate(paste, ["error 3.png", picture("green")])
    wait(lambda: mac.evaluate(kept) == ["error 1.png", "error 2.png", "error 3.png"], "the third")
    pc.keyboard.type("typed")
    pc.evaluate("flush()")
    wait(lambda: sorted(pc.evaluate(kept)) == ["error 1.png", "error 2.png", "error 3.png"], lambda: f"not lost: {pc.evaluate(kept)}")
    pc.evaluate("freshen = keepFresh; catchUp = keepUp")
    mac.locator("#search").click()
    wait(lambda: "typed" in mac.locator("#doc .body").first.inner_text() and len(mac.evaluate(kept)) == 3, "back on the first")
    # The list of what changed last.
    pc.click("#views [data-view=updated]")
    wait(lambda: pc.locator("#rows .row").first.get_attribute("data-id") == pid and pc.locator("#rows .extra").count() == 3, "the list")
    assert pc.locator("#rows .extra .t").all_inner_texts() == ["error 3.png", "error 2.png", "error 1.png"]
    if shots:
        pc.screenshot(path=shots[0].replace(".png", "-list.png"))
    # Hidden meanwhile: it is there on coming back.
    pc.evaluate("Object.defineProperty(document, 'hidden', {value: true, configurable: true})")
    mac.locator("#doc .body").first.click()
    mac.keyboard.press("Control+End")
    mac.evaluate(paste, ["error 4.png", picture("white")])
    wait(lambda: len(mac.evaluate(kept)) == 4, "the fourth")
    pc.wait_for_timeout(800)
    pc.evaluate("Object.defineProperty(document, 'hidden', {value: false, configurable: true}); document.dispatchEvent(new Event('visibilitychange'))")
    pc.locator("#rows .extra", has_text="error 4.png").wait_for()
    # A file let go outside a page is a new entry in PineShare; on the page it stays the page's.
    drag = """([where, name, kinds]) => { const n = document.querySelector(where), r = n.getBoundingClientRect(), d = new DataTransfer(); d.items.add(new File(['x'], name));
        for (const k of kinds) n.dispatchEvent(new DragEvent(k, {dataTransfer: d, bubbles: true, cancelable: true, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2})); }"""
    shared = lambda: int(pc.evaluate("boardCount") or 0)
    for where, name in (("#ribbon", "one.zip"), ("#tabs", "two.zip"), ("#bar", "three.zip"), ("#days", "four.zip"), ("#views", "five.zip"), ("#rows", "six.zip")):
        had = shared()
        pc.evaluate("$('bar').hidden = false")
        pc.evaluate(drag, [where, name, ["dragover"]])
        assert pc.locator("#shareHere").is_visible(), where
        if shots and where in ("#ribbon", "#days"):
            pc.screenshot(path=shots[0].replace(".png", f"-drop-{where[1:]}.png"))
        pc.evaluate(drag, [where, name, ["drop"]])
        wait(lambda: shared() == had + 1 and not pc.locator("#shareHere").is_visible(), f"{name} on {where}: {had}")
    mac.wait_for_timeout(300)
    wait(lambda: mac.evaluate("boardCount") == pc.evaluate("boardCount"), "the other computer has them as well")
    for page in pages:
        page.close()


def media(browser, playwright, port, shots, problems):
    """Pictures and files on the line one is writing on: pasted, from the camera, and cut out of the screen."""
    import io
    import random

    from PIL import Image
    picture = io.BytesIO()
    Image.frombytes("RGB", (400, 260), random.Random(1).randbytes(400 * 260 * 3)).save(picture, "PNG")
    picture = picture.getvalue()
    paste = """([files, html]) => { const d = new DataTransfer(); for (const [n, t, b] of files) d.items.add(new File([Uint8Array.from(atob(b), c => c.charCodeAt(0))], n, {type: t})); if (html) d.setData('text/html', html);
        document.activeElement.dispatchEvent(new ClipboardEvent('paste', {clipboardData: d, bubbles: true, cancelable: true})); }"""
    import base64
    b64 = base64.b64encode(picture).decode()
    order = "[...document.querySelector('#doc .body').children].map(n => n.querySelector('img') ? 'img:' + (n.querySelector('img').dataset.file ? 'kept' : 'new') : n.textContent.trim())"
    for phone in (False, True):
        how = {k: v for k, v in playwright.devices["iPhone 13"].items() if k != "default_browser_type"} if phone else {"viewport": {"width": 1300, "height": 860}}
        page = browser.new_context(**how).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(f"http://127.0.0.1:{port}/notebook")
        page.fill("#token", "t" * 20)
        page.click("#connect button")
        page.locator("#rows .row").first.wait_for()
        page.locator("#rows .row").nth(2 if phone else 1).click()
        body = page.locator("#doc .body").first
        body.click()
        is_so = lambda want: until(lambda: (page.wait_for_timeout(60), page.evaluate(order) == want)[1], lambda: f"{want}, not {page.evaluate(order)}")
        page.evaluate("""() => { const b = document.querySelector('#doc .body'); b.focus(); b.innerHTML = '<p>One</p><p>Two</p>'; const r = document.createRange(); r.setStart(b.firstChild.firstChild, 3); r.collapse(true); const s = getSelection(); s.removeAllRanges(); s.addRange(r); b.dispatchEvent(new Event('input')); }""")
        page.wait_for_timeout(200)
        page.evaluate(paste, [[["image.png", "image/png", b64]], '<img src="https://elsewhere.example/a.png">'])
        is_so(["One", "img:kept", "", "Two"])
        page.keyboard.type("after")
        is_so(["One", "img:kept", "after", "Two"])
        page.evaluate(paste, [[["notes.pdf", "application/pdf", b64], ["b.png", "image/png", b64]], ""])
        is_so(["One", "img:kept", "after", "img:kept", "img:kept", "", "Two"])
        if phone:
            until(lambda: page.locator("#touchbar").is_visible(), "the bar for writing")
            with page.expect_file_chooser() as chosen:
                page.locator('#touchbar [title="Take a picture"]').tap()
            assert page.evaluate("document.querySelector('input[capture]').accept") == "image/*"
            chosen.value.set_files({"name": "image.jpg", "mimeType": "image/jpeg", "buffer": picture})
            is_so(["One", "img:kept", "after", "img:kept", "img:kept", "img:kept", "", "Two"])
            assert page.evaluate("[...document.querySelectorAll('#doc .body img')].at(-1).alt").startswith("Photo 2")
        elif shots:
            page.screenshot(path=shots[0])
        if phone and shots:
            page.screenshot(path=shots[0].replace(".png", "-phone.png"))
        page.wait_for_timeout(1500)
        kept = page.evaluate("api('/notebook/pages/' + encodeURIComponent(document.querySelector('#doc .sec').dataset.id)).then(p => [p.page, p.files.length])")
        assert kept[0].count("data-file=") == kept[1] == (4 if phone else 3), kept[1]
        page.context.close()
    if "--safari" in sys.argv:
        return
    page = browser.new_context(viewport={"width": 1300, "height": 860}).new_page()  # the PineSpeak window, with a stand-in for its program
    page.on("pageerror", lambda e: problems.append(str(e)))

    def pinelink(route):
        url = route.request.url
        if url.endswith("/notebook"):
            answer = route.fetch()
            return route.fulfill(response=answer, body=answer.text().replace('name="notebook-api" content=""', 'name="notebook-api" content="/api/v1/pinespeak"'))
        if "/local/" in url:
            return route.fulfill(status=404, json={"detail": "not here"})
        route.continue_(headers={**route.request.headers, "authorization": "Bearer " + "t" * 20})
    page.route("**/*", pinelink)
    page.add_init_script("""window.snips = 0; window.pineWindow = {switchWidget: async () => ({on: true}), widget: async () => ({on: true}), onWidget() {}, widgetAtStart: async () => ({}), snip: async () => { snips++; if (snips === 2) return {png: null}; if (snips === 3) return {wrong: 'No picture was taken'}; return {png: Uint8Array.from(atob('%s'), c => c.charCodeAt(0)).buffer}; }};""" % b64)
    page.goto(f"http://localhost:{port}/notebook")
    page.locator("#rows .row").nth(3).click()
    body = page.locator("#doc .body").first
    body.click()
    page.keyboard.press("Control+End")
    b = body.bounding_box()

    def pill():
        page.mouse.move(b["x"] + 60, b["y"] + 6)
        page.mouse.move(b["x"] + 66, b["y"] + 9)
        until(page.locator("#pill").is_visible, "the buttons by the line")
    pill()
    names = page.evaluate("[...document.querySelectorAll('#pill button')].map(b => b.getAttribute('aria-label'))")
    assert names[1:3] == ["Capture the screen", "Record a film for this page"], names
    if shots:
        page.locator("#pill").screenshot(path=shots[0].replace(".png", "-pill.png"))
    page.locator("#pill button").nth(1).click()
    count = lambda: page.locator("#doc .body img[data-file]").count()
    until(lambda: (page.wait_for_timeout(60), count() == 1)[1], "the picture of the screen")
    pill()
    page.locator("#pill button").nth(1).click()
    page.wait_for_timeout(300)
    assert count() == 1 and page.evaluate("document.activeElement.matches('.body')"), "Esc leaves the page as it was"
    pill()
    page.locator("#pill button").nth(1).click()
    until(lambda: (page.wait_for_timeout(60), "No picture was taken" in page.locator("#say").inner_text())[1], "what went wrong")


def pocket(browser, playwright, port, shots, problems):
    """PineNote on an iPhone and an iPad, upright and on its side."""
    for name, device, turned in (("iPhone", "iPhone 13", False), ("iPhone-side", "iPhone 13 landscape", True), ("iPad", "iPad Pro 11", False), ("iPad-side", "iPad Pro 11 landscape", True)):
        if os.environ.get("POCKET", name) != name:  # one device at a time, to run them side by side
            continue
        how = {k: v for k, v in playwright.devices[device].items() if k != "default_browser_type"}
        page = browser.new_context(**how).new_page()
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.goto(f"http://127.0.0.1:{port}/notebook")
        page.fill("#token", "t" * 20)
        page.tap("#connect button")
        page.locator("#rows .row").first.wait_for()
        shot = lambda what: (page.wait_for_timeout(700), page.screenshot(path=shots[0].replace(".png", f"-{name}-{what}.png"))) if shots else None
        shot("list")
        phone = name.startswith("iPhone")
        shown = lambda q: page.locator(q).is_visible()
        fits = lambda: page.evaluate("[document.documentElement.scrollWidth <= innerWidth, document.querySelector('#page').scrollWidth <= document.querySelector('#page').clientWidth]") == [True, True]
        state = page.evaluate("""() => ({body: document.body.className, status: document.querySelector('.status').checkVisibility(), wide: [document.documentElement.scrollWidth, innerWidth, document.querySelector('#page').scrollWidth, document.querySelector('#page').clientWidth], screen: [screen.width, screen.height], over: [...document.querySelectorAll('body *')].filter(n => n.checkVisibility() && n.getBoundingClientRect().right > innerWidth + 1).slice(0, 6).map(n => n.tagName + '#' + n.id + '.' + n.className)})""")
        assert ("phone" in state["body"].split()) is phone and not state["status"] and fits(), state
        assert page.evaluate("[...document.querySelectorAll('#rows .row .t')].every(n => n.scrollWidth <= n.clientWidth + 1)"), "a title is cut off"
        small = page.evaluate("""() => [...document.querySelectorAll('button')].filter(b => { const r = b.getBoundingClientRect(); return r.width && b.checkVisibility({visibilityProperty: true}) && r.height < 36 && b.closest('#dock,#appbar,.listhead,#rows,.side,.meta'); }).map(b => b.id || b.title || b.textContent)""")
        assert not small, ("too small for a finger", small)
        if phone:
            page.locator("#dock button", has_text="Ideas").tap()
            until(lambda: page.locator("#listTitle").inner_text() == "Idea board" and page.locator("#rows .row").count() == 1, "ideas")
            page.locator("#dock button", has_text="More").tap()
            until(lambda: shown("#side"), "everything else")
            shot("more")
            page.locator("#side .row", has_text="All requests").tap()
            until(lambda: not shown("#side") and page.locator("#rows .row").count() > 3, "all of them again")
        page.locator("#rows .row").nth(2 if phone else 1).tap()
        page.locator("#doc .sec .title").wait_for()
        page.wait_for_timeout(3000)
        shot("page")
        assert fits()
        body = page.locator("#doc .body").first
        body.tap()
        until(lambda: shown("#touchbar"), "the bar for formatting")
        page.keyboard.press("Control+A")
        was = page.evaluate("document.queryCommandState('bold')")  # the page is the same one on the phone and then on the tablet
        page.locator('#touchbar [title="Bold"]').tap()
        until(lambda: page.evaluate("document.activeElement.matches('.body') && document.queryCommandState('bold')") is not was and page.evaluate("document.activeElement.matches('.body')"), "bold, and still writing")
        shot("writing")
        page.locator("#touchbar .done").tap()
        until(lambda: not shown("#touchbar"), "done writing")
        if phone:
            assert not shown("#tabs") and not page.locator("#rows").is_visible()
            page.locator('#appbar [title="Tools"]').tap()
            until(lambda: shown("#ribbon") and shown("#tabs"), "the tools")
            page.locator("#tabs .tab", has_text="Insert").tap()
            shot("tools")
            page.locator("#veil").tap(position={"x": 60, "y": 20})
            until(lambda: not shown("#ribbon"), "away with a tap")
            page.locator('#appbar [title="Share"]').tap()
            until(lambda: shown("#menu"), "a sheet")
            page.wait_for_timeout(400)
            b = page.locator("#menu").bounding_box()
            assert b["x"] == 8 and abs(b["y"] + b["height"] - page.evaluate("innerHeight") + 8) < 2, b
            shot("menu")
            page.keyboard.press("Escape")
            page.go_back()
            until(lambda: page.locator("#rows").is_visible() and shown("#dock"), "back to the list")
            page.locator("#rows .row").first.tap()
            until(lambda: shown("#toList"), "a page")
            page.tap("#toList")
            until(lambda: shown("#dock"), "back with the arrow")
        else:
            assert shown("#rows") and shown("#doc") and not shown("#ribbon")
            page.locator("#tabs .tab", has_text="Home").tap()
            until(lambda: shown("#ribbon"), "the ribbon opens")
            shot("ribbon")
        over = page.evaluate("(() => { const all = [...document.querySelectorAll('#tabs>button')].filter(b => b.checkVisibility()).map(b => [b.id || b.textContent, b.getBoundingClientRect()]).sort((a, b) => a[1].left - b[1].left); return all.filter((x, k) => k && x[1].left < all[k - 1][1].right - 1).map(x => x[0]); })()")
        assert not over, ("on top of one another", over)
        assert page.evaluate("[...document.querySelectorAll('#tabs>button')].every(b => !b.checkVisibility() || b.getBoundingClientRect().right <= innerWidth)"), "a button is off the bar"
        page.evaluate("void lettersDialog(null)")
        until(lambda: shown("#dialog"), "a window")
        b = page.locator("#dialog").bounding_box()
        assert b["x"] >= 0 and b["x"] + b["width"] <= page.evaluate("innerWidth") and b["y"] >= 0 and b["y"] + b["height"] <= page.evaluate("innerHeight") + 1, b
        shot("window")
        page.context.close()


def main():
    shots = [a for a in sys.argv[1:] if a.endswith(".png")]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, socket.socket() as probe:
        root = Path(folder)
        roots = [root / n for n in ("data", "audio", "legacy")]
        for r in roots:
            r.mkdir()
        if "--mcp" in sys.argv:
            (root / "targets.json").write_text(json.dumps({"targets": [{"id": "lab", "name": "Lab", "kind": "mcp", "command": [sys.executable, str(Path(__file__).parents[1] / "tests/lab_mcp.py")]},
                {"id": "gone", "name": "Gone", "kind": "mcp", "url": "http://127.0.0.1:9/mcp"}]}))
        (root / "clients.json").write_text(json.dumps({"me": {"token": "t" * 20, "scopes": ["read", "write", "device"]}}))
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        fonts = root / "share"
        fonts.mkdir()
        (fonts / "kitchen.ttf").write_bytes(renamed(Path("C:/Windows/Fonts/comic.ttf").read_bytes()))
        spoiled = renamed(Path("C:/Windows/Fonts/comic.ttf").read_bytes()).replace("Kitchen 45 XX".encode("utf-16-be"), "Spoiled 45 XX".encode("utf-16-be"))
        (fonts / "spoiled.ttf").write_bytes(spoiled.replace(b"cmap", b"xmap", 1))
        for extra in Path(os.environ["NOTEBOOK_FONTS"]).glob("*.ttf") if os.environ.get("NOTEBOOK_FONTS") else ():
            (fonts / extra.name).write_bytes(extra.read_bytes())
        if "--manual" in sys.argv:
            manual_folder(root)
        app = create_app(Config(*roots, root / "clients.json", scheduler=False, font_dirs=(fonts,), public_url=f"http://127.0.0.1:{port}"), start_worker=False, mount_mcp=False)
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
            browser = p.webkit.launch(headless="--copying" not in sys.argv) if "--safari" in sys.argv else p.chromium.launch(headless="--copying" not in sys.argv, channel="msedge" if sys.platform == "win32" else None, args=["--host-resolver-rules=MAP pine.local 127.0.0.1", "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"])
            if {"--asks", "--copying"} & set(sys.argv):
                import asyncio

                share = app.state.share
                share.port, share.announce, share.address, share.kept["on"] = 0, False, os.environ.get("PINE_TEST_ADDRESS", "127.0.0.1"), True
                loop = asyncio.new_event_loop()
                threading.Thread(target=loop.run_forever, daemon=True).start()
                asyncio.run_coroutine_threadsafe(share.start(), loop).result(20)
                copying(browser, port, share, problems) if "--copying" in sys.argv else past_asks(browser, port, shots, problems, share)
                assert not problems, problems
                print("notebook", "copying" if "--copying" in sys.argv else "asks", "passed")
                asyncio.run_coroutine_threadsafe(share.close(), loop).result(20)
                return
            if "--reel" in sys.argv:
                reel(browser, port, shots, problems)
                assert not problems, problems
                print("notebook reel passed")
                return
            if "--past" in sys.argv:
                past(browser, port, shots, problems)
                assert not problems, problems
                print("notebook past passed")
                return
            if "--together" in sys.argv:
                together(browser, port, shots, problems)
                assert not problems, problems
                print("notebook together passed")
                browser.close()
                server.should_exit = True
                thread.join(10)
                return
            if "--media" in sys.argv:
                media(browser, p, port, shots, problems)
                assert not problems, problems
                print("notebook media passed")
                browser.close()
                server.should_exit = True
                thread.join(10)
                return
            if "--stagefright" in sys.argv or "--mcp" in sys.argv:
                (mcp if "--mcp" in sys.argv else stagefright)(browser, p, port, shots, problems)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook mcp passed" if "--mcp" in sys.argv else "notebook stagefright passed")
                return
            if "--pocket" in sys.argv or "--card" in sys.argv:
                card(browser, port, shots, problems) if "--card" in sys.argv else pocket(browser, p, port, shots, problems)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook card passed" if "--card" in sys.argv else "notebook pocket passed")
                return
            context = browser.new_context(viewport={"width": 1400, "height": 860}, permissions=["clipboard-read", "clipboard-write", "microphone"])
            page = context.new_page()
            page.set_default_timeout(8000)
            page.on("pageerror", lambda e: problems.append(str(e)))
            page.on("console", lambda m: problems.append(m.text) if m.type == "error" and "OTS" not in m.text else None)
            page.goto(f"http://127.0.0.1:{port}/notebook")
            page.fill("#token", "t" * 20)
            page.click("#connect button")
            rows = page.locator("#rows .row")
            rows.nth(4).wait_for()
            until(lambda: rows.count() == 5 and page.locator("#days .day").count() == 2, "the newest day")
            clip = lambda: page.evaluate("navigator.clipboard.readText()").replace("\r\n", "\n")

            def titles():
                page.click('#tabs >> text="View"')
                page.click("#heads")
                page.click('#tabs >> text="Home"')
            if "--board" in sys.argv or "--lines" in sys.argv:
                quick_board(browser, port, root, shots, problems)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook quick board passed")
                return
            if "--devices" in sys.argv:
                other_devices(browser, p, app, port, shots, problems)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook on other devices passed")
                return
            if "--takeout" in sys.argv:
                words_taken_out(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook words taken out passed")
                return
            if "--anxiety" in sys.argv:
                anxiety_sound(browser, port, shots, problems)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook anxiety sound passed")
                return
            if "--remind" in sys.argv:
                reminders_and_clipboard(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook reminders passed")
                return
            if "--popups" in sys.argv:
                popups(page, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook pop-ups passed")
                return
            if "--people" in sys.argv:
                people(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook people passed")
                return
            if "--words" in sys.argv:
                own_words(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook own words passed")
                return
            if "--manual" in sys.argv:
                manual(page, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook documentation passed")
                return
            if "--changelog" in sys.argv:
                changelog(page, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook changelog passed")
                return
            if "--programs" in sys.argv:
                programs(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook programs passed")
                return
            if "--touch" in sys.argv:
                said_once(page, app)
                clock_rows(page, shots)
                repeat_capture(page, shots)
                into_the_document(page, app, shots)
                what_others_hear(page, shots)
                touch_up(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook touch-up passed")
                return
            if "--web" in sys.argv:
                web_videos(page, app, shots, root)
                problems[:] = [x for x in problems if "404" not in x]  # the stand-in has no picture
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook web passed")
                return
            if "--film" in sys.argv:
                record_a_film(page, context, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook film passed")
                return
            if "--timeline" in sys.argv:
                timeline(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook timeline passed")
                return
            if "--rewrite" in sys.argv:
                written_again(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook rewriting passed")
                return
            if "--transition" in sys.argv:
                transitions(page, app, shots)
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook transitions passed")
                return
            if "--draw" in sys.argv:
                page.evaluate("saveWhen({...structuredClone(WHEN), on: false})")  # the words keep their full width
                films_and_learning(page, app, shots)
                page.set_viewport_size({"width": 1700, "height": 860})  # room to draw beside the clock
                draw_tab(page, app, shots)
                page.set_viewport_size({"width": 1400, "height": 860})
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook draw tab passed")
                return
            if "--ribbon" in sys.argv:
                coming_home(page, store, shots)
                if "--undo" in sys.argv:
                    failed_captures(page, store, shots)
                    turns_back(page, shots)
                    browser.close()
                    server.should_exit = True
                    thread.join(10)
                    assert not problems, problems
                    print("notebook undo passed")
                    return
                tag_icons(page, root, shots)
                pendant_screen(page, root, shots)
                page.locator("#rows .row").first.click()
                ribbon(page, context, app)
                refreshes_itself(browser, port, app)
                if shots:
                    page.screenshot(path=shots[0].replace(".png", "-ribbon.png"))
                browser.close()
                server.should_exit = True
                thread.join(10)
                assert not problems, problems
                print("notebook ribbon passed")
                return

            # Shift-select three connected requests into one document, in the order they were said.
            rows.nth(1).click()
            rows.nth(3).click(modifiers=["Shift"])
            assert page.locator("#doc .sec").count() == 3
            # They run on without headings, one blank line apart, and are copied that way.
            run = "\n\n".join(SAID[1:4])
            assert page.locator("#doc .head:visible").count() == 0
            boxes = page.locator("#doc .body").evaluate_all("all => all.map(n => n.getBoundingClientRect()).map(r => [r.top, r.bottom])")
            assert all(20 < b[0] - a[1] < 28 for a, b in zip(boxes, boxes[1:])), boxes
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-run.png"))
            page.click("#copyText")
            until(lambda: "Copied 3" in page.locator("#say").inner_text(), "Copied 3")
            assert clip() == run, clip()
            page.evaluate("navigator.clipboard.writeText('')")
            page.locator("#doc .body").nth(1).click()
            page.keyboard.press("Control+A")
            page.keyboard.press("Control+C")
            until(lambda: clip() == run, "all copied with the keyboard")
            page.evaluate("navigator.clipboard.writeText('')")
            # Dragging runs across pages, and the button in the corner copies what is shown.
            first, last = (page.locator("#doc .body").nth(n).bounding_box() for n in (0, 2))
            corner = page.locator("#copyShown").bounding_box()
            assert corner["x"] + corner["width"] < first["x"], "the corner button covers the text"
            page.mouse.move(first["x"] + 1, first["y"] + 8)
            page.mouse.down()
            assert page.evaluate("getSelection().isCollapsed"), "the old selection is let go"
            page.mouse.move(first["x"] + 60, last["y"] - 20, steps=4)
            page.mouse.move(last["x"] + last["width"] - 2, last["y"] + last["height"] - 4, steps=4)
            page.mouse.up()
            page.keyboard.press("Control+C")
            until(lambda: clip() == run, "copied across pages by dragging")
            page.wait_for_timeout(700)  # not a double-click
            page.mouse.move(first["x"] + 1, first["y"] + 8)
            page.mouse.down()
            page.mouse.move(last["x"] + 30, last["y"] + 8, steps=5)
            page.mouse.up()
            page.keyboard.press("Control+C")
            until(lambda: clip().startswith(SAID[1] + "\n\n" + SAID[2] + "\n\n") and len(clip()) < len(run), "part of the last page")
            assert page.locator("#doc .body[contenteditable=true]").count() == 3  # and can still be typed in
            page.evaluate("navigator.clipboard.writeText('')")
            page.click("#copyShown")
            until(lambda: clip() == run, "copied with the corner button")
            page.locator("#doc .body").nth(1).click()  # one page can still be typed in
            assert page.evaluate("document.activeElement.classList.contains('body')")
            page.evaluate("navigator.clipboard.writeText('')")
            rows.nth(3).focus()
            page.keyboard.press("Control+C")
            until(lambda: clip() == run, "all copied from the list")
            page.click("#copyRich")
            rich = "navigator.clipboard.read().then(i => i[0].getType('text/html')).then(b => b.text()).catch(() => '')"
            until(lambda: page.evaluate(rich).count("margin-bottom") >= 3, "formatted copy is single-spaced")
            assert "<h2" not in page.evaluate(rich) and page.evaluate(rich).count("<br") == 2
            titles()
            assert page.locator("#doc .head:visible").count() == 3
            page.click("#copyText")
            until(lambda: clip() not in ("", run) and SAID[1] in clip(), "with titles")
            titles()
            rows.nth(3).click()
            assert page.locator("#doc .head:visible").count() == 1  # one page keeps its heading
            # With one page the corner button is only there near the mouse, and copies the text without its title.
            shown = lambda: float(page.locator("#copyShown").evaluate("n => getComputedStyle(n).opacity"))
            paper = page.locator("#page").bounding_box()
            page.mouse.move(paper["x"] + 400, paper["y"] + 300)
            until(lambda: shown() == 0, "no corner button away from the corner")
            page.mouse.move(paper["x"] + 60, paper["y"] + 45)
            until(lambda: .5 < shown() < .7, "a faint corner button")
            page.evaluate("navigator.clipboard.writeText('')")
            page.click("#copyShown")
            until(lambda: clip() == page.locator("#doc .body").inner_text().strip() != "", "the page's text copied")
            until(lambda: shown() == 1, "a clear button under the mouse")
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-corner.png"))
            # Edit with formatting; it is saved without pressing anything.
            body = page.locator("#doc .body").first
            body.click()
            page.keyboard.press("Control+A")
            page.keyboard.type("Faster menus")
            page.keyboard.press("Control+A")
            page.click("#ribbon .gallery .h1")
            page.select_option("#size", "28")
            # Ctrl and the wheel over marked text: a pixel for each notch, also for a part of it, and all of it is one step to undo.
            px = lambda q: page.locator("#doc .body " + q).first.evaluate("n => getComputedStyle(n).fontSize")
            spot = body.bounding_box()
            page.mouse.move(spot["x"] + 30, spot["y"] + 15)
            page.keyboard.down("Control")
            for step in (100, 100, 100, -100):
                page.mouse.wheel(0, step)
            page.keyboard.up("Control")
            until(lambda: page.locator("#size").input_value() == "26", "two pixels smaller")
            assert page.evaluate("getSelection().toString()").strip() == "Faster menus" and body.locator("h1").evaluate("n => n.scrollHeight") < 60
            page.evaluate("() => { const h = document.querySelector('#doc .body'); h.innerHTML = '<p>one <b>two</b> three</p><ol><li>first<ul><li>inner</li></ul></li><li><span style=\"font-size:20px\">big</span></li></ol><p>rest</p>'; const s = getSelection(), r = document.createRange(), p = h.querySelector('p'); r.setStart(p.firstChild, 1); r.setEnd(p.querySelector('b').firstChild, 3); s.removeAllRanges(); s.addRange(r); window.was0 = parseFloat(getComputedStyle(p).fontSize); sizeBy(1); sizeBy(1); }")
            assert page.evaluate("getSelection().toString()") == "ne two" and page.evaluate("document.querySelectorAll('#doc .body p span').length") == 2
            assert page.evaluate("[...document.querySelectorAll('#doc .body p span')].every(n => parseFloat(getComputedStyle(n).fontSize) === Math.round(window.was0) + 2) && parseFloat(getComputedStyle(document.querySelector('#doc .body p')).fontSize) === window.was0")
            page.evaluate("() => { const h = document.querySelector('#doc .body'), s = getSelection(), r = document.createRange(); r.setStart(h.querySelector('li').firstChild, 0); r.setEnd(h.querySelector('li span').firstChild, 3); s.removeAllRanges(); s.addRange(r); sizeBy(-1); sizeBy(-1); }")
            assert page.evaluate("[...document.querySelectorAll('#doc .body li')].map(n => Math.round(window.was0) - parseFloat(getComputedStyle(n).fontSize))") == [2, 2, 2] and px("li span") == "18px" and px("p:last-child") == px("p:first-child")
            page.evaluate("() => { const h = document.querySelector('#doc .body'); h.innerHTML = '<h1><span style=\"font-size:28px\">Faster menus</span></h1>'; const s = getSelection(); s.selectAllChildren(h); edited(h); }")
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
            status_bar(page, store, shots)
            # The ribbon never shows a scroll bar: arrows and the wheel reach what a narrow window hides.
            ribbon_is = lambda js: page.locator("#ribbon").evaluate("n => " + js)
            tall = ribbon_is("n.offsetHeight")
            arrows = page.locator("#ribbon .slide:visible")
            assert ribbon_is("n.scrollWidth <= n.clientWidth") and arrows.count() == 0
            page.set_viewport_size({"width": 760, "height": 860})
            until(lambda: arrows.count() == 1, "arrow at the right")
            assert ribbon_is("n.offsetHeight") == tall and ribbon_is("n.offsetHeight - n.clientHeight") <= 2 and ribbon_is("n.scrollHeight <= n.clientHeight")
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-narrow.png"))
            arrows.click()
            until(lambda: arrows.count() == 2, "arrows at both ends")
            page.locator("#ribbon").hover()
            page.mouse.wheel(0, 2000)
            until(lambda: arrows.count() == 1 and page.locator("#copyMd").evaluate("n => n.getBoundingClientRect().right <= innerWidth"), "last button in view")
            page.click("#copyMd")
            page.set_viewport_size({"width": 1400, "height": 860})
            until(lambda: arrows.count() == 0, "everything fits again")
            # The list as words only.
            page.click("#faces")
            shown = page.locator("#rows .row").evaluate_all("all => all.flatMap(r => [...r.children].filter(n => n.offsetWidth).map(n => n.className))")
            assert set(shown) == {"t", "n"}, set(shown)
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-words.png"))
            page.click("#faces")
            assert page.locator("#rows .row .ico:visible").count()
            # The sidebar as icons only: everything in it still works, and that is remembered.
            side = page.locator("#side")
            wide = side.evaluate("n => n.offsetWidth")
            names = side.locator(".row.view, .day .row").count()
            page.click("#slim")
            until(lambda: side.evaluate("n => n.offsetWidth") <= 48, "narrow sidebar")
            assert not page.locator("#side .t:visible, #side .n:visible").count() and side.evaluate("n => n.scrollWidth <= n.clientWidth")
            assert page.locator("#side .row:visible").count() == names and page.locator("#side .row:visible:not([title])").count() == 0
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-slim.png"))
            page.locator("#views .row").nth(2).click()
            until(lambda: "Idea" in page.locator("#listTitle").inner_text(), "a view by its icon")
            page.locator("#views .row").first.click()
            page.reload()
            page.fill("#token", "t" * 20)
            page.click("#connect button")
            until(lambda: page.locator("#rows .row").count() > 1 and side.evaluate("n => n.offsetWidth") <= 48, "still narrow")
            page.click("#findAll")
            until(lambda: side.evaluate("n => n.offsetWidth") == wide and page.evaluate("document.activeElement.id") == "search", "search opens it")
            edge = page.locator("[data-grip=a]").bounding_box()
            for to in (30, edge["x"] + 2):
                page.mouse.move(page.locator("[data-grip=a]").bounding_box()["x"] + 2, 500)
                page.mouse.down()
                page.mouse.move(to, 500, steps=4)
                page.mouse.up()
                until(lambda: (side.evaluate("n => n.offsetWidth") <= 48) == (to == 30), "dragging the edge")
            tops = page.locator(".listhead > :visible").evaluate_all("all => all.map(n => n.getBoundingClientRect()).map(r => (r.top + r.bottom) / 2)")
            assert len(tops) == 7 and max(tops) - min(tops) < 3, tops  # one row
            page.click("#productBy")
            tiles = page.locator("#pop.tiles .tile")
            assert tiles.count() == page.locator("#product option").count() and tiles.locator("img").count() == tiles.count() - 2
            assert tiles.nth(1).get_attribute("aria-label").startswith("On the go")
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-products.png"))
            tiles.and_(page.get_by_label("BoxCutter", exact=True)).click()
            until(lambda: page.locator("#rows .row").count() == 1, "one product")
            assert page.locator("#productBy img").get_attribute("alt") == "BoxCutter" and not page.locator("#pop").is_visible()
            page.click("#productBy")
            tiles.nth(1).click()  # the car: only what the pendant heard while no computer took it
            until(lambda: page.locator("#listTitle").inner_text().endswith("On the go"), "on the go")
            away = page.evaluate("async () => (await api('/notebook/pages?limit=500')).items.filter(i => i.where && i.where.app === 'On the go').length")
            until(lambda: page.locator("#rows .row").count() == away, "only what was said on the go")
            page.click("#productBy")
            page.get_by_label("Every product", exact=True).click()
            until(lambda: page.locator("#rows .row").count() > 1, "every product")
            # The second tab: everything entries are tagged with, each with as many entries as it says.
            page.click("#productBy")
            page.get_by_role("tab", name="All", exact=True).click()
            until(lambda: page.locator("#pop.tiles .sub").count() >= 3, "the sections")
            assert page.locator("#pop.tiles .sub").first.inner_text() == "Programs"
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-tags.png"))
            for name in tiles.evaluate_all("all => all.slice(1).map(n => n.getAttribute('aria-label'))"):
                if not page.locator("#pop").is_visible():
                    page.click("#productBy")
                before, many = page.locator("#productBy").get_attribute("title"), int(name.rsplit(", ", 1)[1].split()[0].replace(",", ""))
                page.get_by_label(name, exact=True).click()
                until(lambda: page.locator("#productBy").get_attribute("title") != before, name)
                until(lambda: page.evaluate("fetched.length") == many, name + " lists as many")
            page.click("#productBy")
            page.get_by_label("Everything", exact=True).click()
            page.click("#productBy")
            assert page.get_by_role("tab", name="All", exact=True).get_attribute("aria-selected") == "true"  # remembered
            page.keyboard.press("ArrowUp")
            page.keyboard.press("ArrowLeft")
            assert tiles.first.get_attribute("aria-label") == "Every product"
            page.keyboard.press("Escape")
            page.click("#sortBy")
            page.get_by_role("menuitem", name="By product").click()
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
            sections(page, shots)
            page.click("#sortBy")
            page.get_by_role("menuitem", name="Newest first").click()
            page.locator("#days .open").first.click()
            page.locator("#days .kids .row").nth(4).wait_for()
            kids = page.locator("#days .kids .row")
            kids.first.click()
            kids.nth(2).click(modifiers=["Shift"])
            assert page.locator("#doc .sec").count() == 3
            if shots:
                page.screenshot(path=shots[0])
            page.click('#tabs >> text="File"')
            page.click("#combine")
            until(lambda: page.locator("#doc .sec").count() == 1, "#doc .sec 1")
            assert "Then make the same change" in page.locator("#doc .body").inner_text()
            page.click('#tabs >> text="Help"')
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
            if shots:
                page.screenshot(path=shots[0].replace(".png", "-commands.png"))
            page.click("#dialog >> text=Close")
            entry_menu(page, clip)
            if shots:
                rows.nth(2).click()
                rows.nth(2).click(button="right")
                page.screenshot(path=shots[0].replace(".png", "-menu.png"))
            browser.close()
        server.should_exit = True
        thread.join(10)
        assert not problems, problems
        print("notebook smoke passed")


if __name__ == "__main__":
    main()
