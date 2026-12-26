"""Browser check of staging versus explicit conversation submission."""
import asyncio
import re
from pathlib import Path

from playwright.async_api import async_playwright


async def main():
    root = Path(__file__).parents[1]
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            executable_path="/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell",
            headless=True, args=["--no-sandbox"])
        page = await browser.new_page(viewport={"width": 320, "height": 640})
        await page.set_content("<button id='open'>Open</button>")
        await page.evaluate("window.sent=[];window.PineTalkDot={act:async text=>{window.sent.push(text)}}")
        await page.evaluate("window.backgroundKeys=0;window.backgroundClicks=0;document.addEventListener('keydown',()=>window.backgroundKeys++);document.addEventListener('click',()=>window.backgroundClicks++)")
        await page.add_script_tag(path=str(root / "integrations/pinebox-conversation-draft.js"))
        staged = await page.evaluate("PineSpeakConversationDraft.setDraft('A thought <img src=x onerror=alert(1)>')")
        assert staged == {"staged": True, "submitted": False}
        assert await page.evaluate("window.sent.length") == 0
        assert await page.locator("#pineSpeakConversationDraft img").count() == 0
        field = page.get_by_role("textbox", name="Conversation draft")
        await field.fill("Unsent words")
        await page.evaluate("PineSpeakConversationDraft.setDraft('Another unsent thought')")
        assert await field.input_value() == "Unsent words\n\nAnother unsent thought"
        await field.fill("Reviewed words")
        await field.press("Space")
        assert await page.evaluate("window.backgroundKeys") == 0
        await page.get_by_role("button", name="Send to Pine Box", exact=True).click()
        assert await page.evaluate("window.sent") == ["Reviewed words"]
        await page.get_by_role("button", name="Keep draft and close").click()
        await page.evaluate("PineSpeakConversationDraft.setDraft('Another thought')")
        assert await field.input_value() == "Another thought"
        assert await page.evaluate("window.sent.length") == 1
        await page.evaluate("delete window.PineTalkDot")
        await page.get_by_role("button", name="Send to Pine Box", exact=True).click()
        assert "unavailable" in await page.get_by_role("status").inner_text()
        assert await page.evaluate("window.sent.length") == 1
        assert await page.evaluate("window.backgroundClicks") == 0
        box = await page.locator("#pineSpeakConversationDraft").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 320
        assert not await page.evaluate("document.documentElement.scrollWidth>innerWidth")

        native = await browser.new_page(viewport={"width": 320, "height": 640})
        await native.set_content('<body class="pine-pip"><main></main></body>')
        renderer = Path("/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer")
        index = (renderer / "index.html").read_text()
        preload = (renderer.parent / "preload.js").read_text()
        assert 'exposeInMainWorld("pineDesktop"' in preload
        assert 'ipcRenderer.invoke("agent:post", route, body)' in preload
        for name in re.findall(r'<link[^>]*href="\./([^"]+\.css)"', index):
            path = renderer / name
            if path.exists():
                await native.add_style_tag(path=str(path))
        await native.evaluate("""window.nativeCalls=[];window.pineDesktop={post:async(route,body)=>{
            window.nativeCalls.push({route,body});
            return {choices:[{message:{content:'Pine reply <img src=x onerror=alert(1)>'}}]};
        }}""")
        await native.add_script_tag(path=str(root / "integrations/pinebox-conversation-draft.js"))
        await native.evaluate("PineSpeakConversationDraft.setDraft('Native desktop thought')")
        assert await native.evaluate("window.nativeCalls.length") == 0
        await native.get_by_role("button", name="Send to Pine Box", exact=True).click()
        calls = await native.evaluate("window.nativeCalls")
        assert calls[0]["route"] == "/v1/chat/completions"
        assert calls[0]["body"]["messages"] == [{"role":"user","content":"Native desktop thought"}]
        assert calls[0]["body"]["conversation_id"].startswith("pinespeak-pip-")
        assert "Pine reply" in await native.get_by_role("log", name="Pine response").inner_text()
        assert await native.locator("#pineSpeakConversationDraft img").count() == 0
        await native.evaluate("PineSpeakConversationDraft.setDraft('Native follow-up')")
        assert await native.get_by_role("textbox", name="Conversation draft").input_value() == "Native follow-up"
        assert await native.evaluate("window.nativeCalls.length") == 1
        await native.get_by_role("button", name="Send to Pine Box", exact=True).click()
        calls = await native.evaluate("window.nativeCalls")
        assert len(calls) == 2 and len(calls[1]["body"]["messages"]) == 3
        assert calls[1]["body"]["conversation_id"] == calls[0]["body"]["conversation_id"]
        await native.evaluate("()=>{window.pineDesktop.post=async()=>{throw Error('Unavailable')};return true;}")
        await native.evaluate("PineSpeakConversationDraft.setDraft('Preserve me on failure')")
        await native.get_by_role("button", name="Send to Pine Box", exact=True).click()
        assert "could not receive" in await native.locator("#pineSpeakConversationDraft [role=status]").inner_text()
        assert await native.get_by_role("textbox", name="Conversation draft").input_value() == "Preserve me on failure"
        box = await native.locator("#pineSpeakConversationDraft").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 320
        assert not await native.evaluate("document.documentElement.scrollWidth>innerWidth")
        await browser.close()
    print("Conversation staging, review, explicit send, preserved text, and missing-provider checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
