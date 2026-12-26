"""Browser smoke test against live service; no recording controls or stored text changes."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
token=(ROOT/"runtime/clients/operator.token").read_text().strip()
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path="/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell",headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":1440,"height":1000})
    errors=[]
    page.on("pageerror",lambda error:errors.append(str(error)))
    page.goto("http://127.0.0.1:8179/",wait_until="networkidle")
    page.locator("#token").fill(token)
    page.locator("#connect button").click()
    page.locator("#connect").wait_for(state="hidden")
    page.locator("#content article").first.wait_for()
    assert page.locator(".transcript").count()>0
    first=page.locator(".transcript").first
    original=first.input_value()
    first.fill(original+"\nUNSAVED UI SMOKE TEST")
    page.wait_for_timeout(5500)
    assert first.input_value().endswith("UNSAVED UI SMOKE TEST")
    page.on("dialog",lambda d:d.accept())
    page.locator('[data-view="recordings"]').click()
    flagged=0
    for card in page.locator("#content article").all():
        if card.locator(".notice.error").count():
            flagged+=1
            assert card.get_by_role("button",name="Load audio",exact=True).count()==0
    page.get_by_role("button",name="Load audio",exact=True).first.click()
    page.locator("audio").wait_for()
    assert page.locator("audio").evaluate("(a)=>a.paused") is True
    page.locator('[data-view="jobs"]').click()
    page.locator("table").wait_for()
    page.locator('[data-view="devices"]').click()
    page.get_by_role("heading",name="Clip_B1FB").wait_for()
    page.locator('[data-view="integrations"]').click()
    page.get_by_role("heading",name="Service health").wait_for()
    screenshots=ROOT/"runtime/screenshots";screenshots.mkdir(exist_ok=True)
    page.screenshot(path=str(screenshots/"desktop.png"),full_page=True)
    page.set_viewport_size({"width":390,"height":844})
    page.screenshot(path=str(screenshots/"mobile.png"),full_page=True)
    assert page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
    page.locator("#disconnect").click()
    assert page.locator("#token").input_value()==""
    assert not errors,errors
    print(json.dumps({"browser_errors":errors,"live_ui":"passed","audio_autoplay":False,"mobile_overflow":False,"flagged_sources":flagged}))
    browser.close()
