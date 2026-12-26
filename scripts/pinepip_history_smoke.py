"""Synthetic PineSpeak History UI checks; no hardware or real clipboard access."""
import asyncio
import json
import re
from pathlib import Path
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
SHELL = Path("/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer")
TABLET = Path("/home/ehm_eckx/pinevoice-stack/spark-agent/app/src/main/assets/pine-views")
BROWSER = "/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell"

MOCK = r"""
window.fixture = {
  records:Array.from({length:137},(_,i)=>({
    id:'history_'+String(i).padStart(3,'0'),
    session_id:String(20261225000000+i),
    title:i===0?'An unfinished thought awaiting transcription':
      'Garden thoughts '+(i%3)+' <img src=x> '+('longunbrokenword'.repeat(12)),
    text:i===0?'':'unique-history-'+i+' '+('A long spoken thought about organizing the backyard and following up with a conversation. '.repeat(8)),
    duration:30+i,
    synced_at:new Date(Date.UTC(2026,11,25,18)-i*3600000).toISOString(),
    audio_available:true,
    session_reference:i%2?{label:'Garden notes for a very long conversation reference '+i}:null
  })),
  reads:[],posts:[],exports:[],copies:[],nativeCalls:[],forbidden:[],connected:false,
  live:{supported:true,quick_supported:true,enabled:false,mode:null,state:'disabled',
    silence_seconds:1.5,live_speak_enabled:false,live_speak_active:false}
};
function forbidden(name) { fixture.forbidden.push(name); throw Error('Forbidden test operation: '+name); }
window.fetch=()=>forbidden('fetch');
HTMLMediaElement.prototype.play=function(){return forbidden('audio playback');};
HTMLAnchorElement.prototype.click=function(){return forbidden('download');};
Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:()=>forbidden('system clipboard')}});
window.fixtureApi = {
 get:async path=>{
  fixture.reads.push(path);
  const url=new URL(path,'http://synthetic.invalid'),route=url.pathname;
  if(route.endsWith('/status'))return {service_connected:true,items:[{
    id:'Clip_B1FB',connected:fixture.connected,status:{state:'IDLE',battery:75}}]};
  if(route.endsWith('/entries')){
    const trash=url.searchParams.get('trash')==='only',q=(url.searchParams.get('q')||'').toLowerCase();
    const items=fixture.records.filter(r=>!!r.trashed===trash&&
      (!q||[r.title,r.edited_text,r.text].filter(Boolean).join(' ').toLowerCase().includes(q)));
    const offset=Number(url.searchParams.get('offset')||0),limit=Number(url.searchParams.get('limit')||100);
    return {items:items.slice(offset,offset+limit).map(r=>({...r})),total:items.length};
  }
  if(/\/entries\/[^/]+$/.test(route)){
    const item=fixture.records.find(r=>r.id===decodeURIComponent(route.split('/').pop()));
    if(!item)throw Error('Synthetic recording not found');return {...item};
  }
  if(route.endsWith('/sessions'))return {items:[],total:0};
  if(route.endsWith('/jobs')||route.endsWith('/destinations'))return {items:[],total:0};
  return forbidden('GET '+path);
 },
 post:async(path,body)=>{
   const match=path.match(/^\/api\/pinespeak\/entries\/(history_\d+)\/(transcript|trash|restore)$/);
   if(!match)return forbidden('POST '+path);
   const record=fixture.records.find(r=>r.id===match[1]);
   if(!record)throw Error('Synthetic recording not found');
   fixture.posts.push({path,body});
   if(match[2]==='transcript')record.edited_text=body.edited_text;
   else record.trashed=match[2]==='trash';
   return {...record};
 },
 copyText:async text=>{fixture.copies.push(text);return true;},
 pinespeakExport:async value=>{fixture.exports.push(value);return {saved:true};},
 pinespeakLiveStatus:async()=>({...fixture.live}),
 pinespeakLiveSetUiBlocked:async value=>{fixture.nativeCalls.push({name:'blocked',value});return {...fixture.live};},
 pinespeakLiveSetEnabled:async()=>forbidden('live start'),
 pinespeakLiveSpeakSetEnabled:async()=>forbidden('button start'),
 pinespeakQuickCapture:async()=>forbidden('quick capture'),
 onPinespeakLiveState:callback=>{fixture.listener=callback;return ()=>{fixture.listener=null;};}
};
window.openHistoryDropdown=async()=>{
  PineSpeak.close();
  document.querySelector('.ppt-settings')?.remove();
  const panel=document.createElement('section');
  panel.className='ppt-settings';
  panel.style.cssText='display:block;pointer-events:auto;position:fixed;transform:none;top:30px;left:8px;right:auto;bottom:auto;width:280px;max-width:calc(100vw - 16px);max-height:calc(100vh - 40px);overflow:auto;z-index:2147483200';
  document.querySelector('#pinePipTabletControls').append(panel);
  await PineSpeakMenu.refresh(fixtureApi);
  const section=PineSpeakMenu.mountSection(panel,fixtureApi);section.open=true;
};
"""

GEOMETRY = r"""()=>{
 const rect=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};
 const popup=document.querySelector('.pinespeak-popup'),list=document.querySelector('.pinespeak-list');
 const rows=[...list.querySelectorAll('.pinespeak-item')].map(e=>({
   id:e.dataset.recordingId,rect:rect(e),
   children:[...e.children].filter(x=>x.getClientRects().length).map(x=>({tag:x.tagName,rect:rect(x)}))
 }));
 const tabs=[...document.querySelectorAll('.pinespeak-tabs button')].map(rect);
 return {viewport:{width:innerWidth,height:innerHeight},popup:rect(popup),
   body:rect(document.querySelector('.pinespeak-body')),list:rect(list),
   listClient:list.clientHeight,listScroll:list.scrollHeight,
   pageWidth:document.documentElement.scrollWidth,popupClient:popup.clientWidth,
   popupScroll:popup.scrollWidth,tabs,rows};
}"""


async def create_page(browser, width, height):
    page = await browser.new_page(viewport={"width": width, "height": height})
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    # Every external request is denied. APIs below are in-memory JavaScript fixtures.
    await page.route("**/*", lambda route: route.abort())
    await page.set_content('<html><head></head><body class="pine-pip"><div id="pinePipWidgets"><div id="fixture-host"></div></div><div id="pinePipTabletControls" style="display:block!important;pointer-events:none;position:static!important;transform:none!important"></div></body></html>')
    shell = (SHELL / "index.html").read_text()
    names = re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>', shell)
    loaded = []
    for name in names:
        if (SHELL / name).is_file():
            await page.add_style_tag(content=(SHELL / name).read_text())
            loaded.append(name)
    if (TABLET / "pine-pip-tablet.css").is_file():
        await page.add_style_tag(content=(TABLET / "pine-pip-tablet.css").read_text())
    await page.add_script_tag(content=MOCK)
    await page.add_script_tag(path=str(ROOT / "integrations/pinespeak-pip.js"))
    await page.add_script_tag(path=str(ROOT / "integrations/pinespeak-menu.cjs"))
    await page.evaluate("PineSpeak.mount({host:document.querySelector('#fixture-host'),api:()=>fixtureApi,isActive:()=>true})")
    return page, errors, loaded


async def history_from_dropdown(page):
    await page.evaluate("openHistoryDropdown()")
    await page.get_by_role("button", name="History...", exact=True).click()
    await page.get_by_role("tab", name="History", exact=True).wait_for()
    await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
    assert await page.get_by_role("tab", name="History", exact=True).get_attribute("aria-selected") == "true"
    assert await page.locator(".ppt-settings").count() == 0


def verify_geometry(value):
    width, height = value["viewport"]["width"], value["viewport"]["height"]
    popup = value["popup"]
    assert popup["left"] >= -1 and popup["right"] <= width + 1, value
    assert popup["top"] >= -1 and popup["bottom"] <= height + 1, value
    assert value["pageWidth"] <= width + 1
    assert value["popupScroll"] <= value["popupClient"] + 1
    assert value["body"]["height"] >= 60
    assert value["listScroll"] > value["listClient"] + 100
    for row in value["rows"]:
        last_bottom = row["rect"]["top"]
        for child in row["children"]:
            r = child["rect"]
            assert r["top"] >= last_bottom - 1, (row["id"], child)
            assert r["bottom"] <= row["rect"]["bottom"] + 1, (row["id"], child)
            assert r["left"] >= row["rect"]["left"] - 1 and r["right"] <= row["rect"]["right"] + 1
            last_bottom = r["bottom"]
    for previous, following in zip(value["rows"], value["rows"][1:]):
        assert previous["rect"]["bottom"] <= following["rect"]["top"] + 1
    for i, first in enumerate(value["tabs"]):
        for second in value["tabs"][i+1:]:
            overlap_x = min(first["right"], second["right"]) - max(first["left"], second["left"])
            overlap_y = min(first["bottom"], second["bottom"]) - max(first["top"], second["top"])
            assert min(overlap_x, overlap_y) <= 1, (first, second)


async def verify_narrow_wheel_chain(page):
    """A wheel over the end of the recording list must continue into the outer view."""
    state = await page.locator(".pinespeak-list").evaluate("""e=>{
      const r=e.getBoundingClientRect(),p=document.querySelector('.pinespeak-popup').getBoundingClientRect();
      const top=Math.max(r.top,p.top),bottom=Math.min(r.bottom,p.bottom);
      return {point:{x:r.left+r.width/2,y:(top+bottom)/2},visible:bottom-top,
        limit:e.scrollHeight-e.clientHeight};
    }""")
    assert state["visible"] >= 20
    await page.mouse.move(state["point"]["x"], state["point"]["y"])
    await page.mouse.wheel(0, state["limit"] + 500)
    await page.wait_for_timeout(80)
    await page.mouse.wheel(0, 300)
    await page.wait_for_timeout(80)
    result = await page.evaluate("""()=>{
      const list=document.querySelector('.pinespeak-list'),popup=document.querySelector('.pinespeak-popup'),
        body=document.querySelector('.pinespeak-body');
      return {listTop:list.scrollTop,listLimit:list.scrollHeight-list.clientHeight,
        popupTop:popup.scrollTop,bodyTop:body.scrollTop};
    }""")
    assert result["listTop"] >= result["listLimit"] - 1, result
    assert result["popupTop"] + result["bodyTop"] > 0, ("Wheel trapped at History list boundary", result)
    # Reset the starting view for the independent editor/Copy reachability check.
    await page.evaluate("document.querySelectorAll('.pinespeak-popup,.pinespeak-body,.pinespeak-list,.pinespeak-detail').forEach(e=>e.scrollTop=0)")
    return result


async def wheel_reach(page, selector):
    """Reach a control with real mouse-wheel input, never scrollIntoView or a locator click."""
    measurements = []
    for step in range(24):
        state = await page.evaluate(r"""selector=>{
          const e=document.querySelector(selector),popup=document.querySelector('.pinespeak-popup');
          const r=e.getBoundingClientRect();
          let top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom),
              left=Math.max(0,r.left),right=Math.min(innerWidth,r.right);
          for(let parent=e.parentElement;parent;parent=parent.parentElement){
            const style=getComputedStyle(parent),box=parent.getBoundingClientRect();
            if(/auto|scroll|hidden|clip/.test(style.overflowY)){top=Math.max(top,box.top);bottom=Math.min(bottom,box.bottom);}
            if(/auto|scroll|hidden|clip/.test(style.overflowX)){left=Math.max(left,box.left);right=Math.min(right,box.right);}
          }
          const point={x:(left+right)/2,y:(top+bottom)/2};
          const hit=right-left>5&&bottom-top>=20&&e.contains(document.elementFromPoint(point.x,point.y));
          const containers=[popup,document.querySelector('.pinespeak-body'),document.querySelector('.pinespeak-detail')];
          const candidates=containers.map(element=>{
            const box=element.getBoundingClientRect(),style=getComputedStyle(element);
            const top=Math.max(box.top,0),bottom=Math.min(box.bottom,innerHeight);
            return {element,box,top,bottom,scrollable:/auto|scroll/.test(style.overflowY)&&element.scrollHeight>element.clientHeight+1};
          }).filter(item=>item.scrollable&&item.bottom>item.top+10);
          const container=candidates[0];
          // Outer popup header avoids the nested History list, whose scroll is intentionally contained.
          const wheel=container?{
            x:container.box.right-4,
            y:container.element===popup?Math.min(container.bottom-8,container.top+20):(container.top+container.bottom)/2
          }:null;
          return {hit,point,visible:bottom-top,wheel,direction:r.bottom<=top?-1:1,
            containers:containers.map(x=>({name:x.className,top:x.scrollTop,overflow:getComputedStyle(x).overflowY,client:x.clientHeight,scroll:x.scrollHeight}))};
        }""", selector)
        measurements.append(state)
        if state["hit"]:
            return {"point": state["point"], "wheel_steps": step, "visible": state["visible"], "containers": state["containers"]}
        assert state["wheel"], ("No manually scrollable container reaches control", selector, state)
        await page.mouse.move(state["wheel"]["x"], state["wheel"]["y"])
        await page.mouse.wheel(0, 55 * state["direction"])
        await page.wait_for_timeout(60)
    raise AssertionError(("Mouse wheel did not reach control", selector, measurements[-3:]))


async def run():
    checks, layouts, screenshots = [], [], []
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=BROWSER, headless=True, args=["--no-sandbox"])
        page, errors, styles = await create_page(browser, 900, 700)
        await history_from_dropdown(page)
        editor = page.get_by_role("textbox", name="Transcript to copy")
        assert await page.locator(".pinespeak-pages").inner_text() == "\u2039\n1-100 of 137\n\u203a"
        assert await page.get_by_role("searchbox", name="Search recordings").get_attribute("placeholder") == "Search saved transcripts"
        assert await page.locator(".pinespeak-history-note").is_visible()
        assert await page.locator(".pinespeak-item").first.get_attribute("data-recording-id") == "history_000"
        assert "Transcript pending" in await page.locator(".pinespeak-item").first.inner_text()
        assert await page.locator(".pinespeak-history-date[datetime],.pinespeak-history-date time[datetime]").count() == 100
        assert await page.locator(".pinespeak-item img").count() == 0
        checks.append("Dropdown History opens dedicated tab with truthful totals, newest-first dates, pending entries, and literal titles")

        row = page.locator('.pinespeak-item[data-recording-id="history_003"]')
        await row.click()
        expected = await page.evaluate("fixture.records[3].text")
        assert await editor.input_value() == expected
        await page.get_by_role("button", name="Copy text", exact=True).click()
        assert await page.evaluate("fixture.copies") == [expected]
        await editor.fill("Edited backyard thought for the selected conversation.")
        await page.get_by_role("button", name="Save edits", exact=True).click()
        await page.wait_for_function("fixture.records[3].edited_text==='Edited backyard thought for the selected conversation.'")
        await page.locator(".pinespeak-management").evaluate("(e)=>e.open=true")
        await page.get_by_role("button", name="Export text", exact=True).click()
        export = await page.evaluate("fixture.exports.at(-1)")
        assert export["recordingId"] == "history_003" and export["format"] == "text"
        assert export["text"] == "Edited backyard thought for the selected conversation."
        assert export["filename"].endswith(".txt")
        checks.append("History selection supports mocked clipboard copy, saved edits, and text export")

        # A read-only poll must retain the user's historical selection and scroll.
        await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop=900")
        prior_scroll = await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop")
        await page.evaluate("PineSpeak.refresh()")
        assert await editor.input_value() == export["text"]
        assert abs(await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop") - prior_scroll) <= 1
        checks.append("History polling preserves the selected transcript and scroll position")

        await page.get_by_role("button", name="Move to Trash", exact=True).click()
        assert len(await page.evaluate("fixture.posts")) == 1
        await page.get_by_role("button", name="Cancel", exact=True).click()
        assert len(await page.evaluate("fixture.posts")) == 1
        await page.get_by_role("button", name="Move to Trash", exact=True).click()
        await page.get_by_role("button", name="Confirm move to Trash", exact=True).click()
        await page.wait_for_function("fixture.records[3].trashed===true")
        await page.get_by_role("tab", name=re.compile(r"^Trash")).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===1")
        assert await editor.get_attribute("readonly") is not None
        await page.locator(".pinespeak-management").evaluate("(e)=>e.open=true")
        await page.get_by_role("button", name="Restore recording", exact=True).click()
        await page.wait_for_function("fixture.records[3].trashed===false")
        await page.get_by_role("tab", name="History", exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
        assert await page.locator('.pinespeak-item[data-recording-id="history_003"]').count() == 1
        checks.append("Trash requires explicit confirmation and a mocked restore returns the recording to History")

        await page.get_by_role("button", name="Next recordings", exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===37")
        assert "101-137 of 137" in await page.locator(".pinespeak-pages").inner_text()
        assert await page.get_by_role("button", name="Next recordings", exact=True).is_disabled()
        assert await page.locator(".pinespeak-item").first.get_attribute("data-recording-id") == "history_100"
        await page.get_by_role("button", name="Previous recordings", exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
        search = page.get_by_role("searchbox", name="Search recordings")
        await search.fill("unique-history-126")
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===1")
        await page.locator('.pinespeak-item[data-recording-id="history_126"]').click()
        assert "unique-history-126" in await editor.input_value()
        assert "1-1 of 1" in await page.locator(".pinespeak-pages").inner_text()
        await search.fill("no-matching-synthetic-recording")
        await page.wait_for_function("document.querySelector('.pinespeak-empty')?.textContent.includes('No recordings match')")
        assert "0 recordings" in await page.locator(".pinespeak-pages").inner_text()
        checks.append("Server-backed search, empty results, and both pagination directions work across 137 recordings")

        # Existing tabs and both menu entry points remain usable.
        await page.get_by_role("tab", name=re.compile(r"^Library")).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
        assert not await page.locator(".pinespeak-history-note").is_visible()
        await page.get_by_role("tab", name=re.compile(r"^On Clip")).click()
        await page.wait_for_function("document.querySelector('.pinespeak-empty')?.textContent.includes('No Clip recordings')")
        await page.evaluate("fixture.connected=true; PineSpeak.close(); PineSpeak.refresh()")
        await page.locator(".pinespeak-mic").click(button="right")
        await page.get_by_role("menuitem", name="History", exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
        assert await page.get_by_role("tab", name="History", exact=True).get_attribute("aria-selected") == "true"
        checks.append("Library, On Clip, Trash, and microphone History navigation remain available")
        assert await page.evaluate("fixture.forbidden") == []
        assert [item["path"].rsplit("/", 1)[-1] for item in await page.evaluate("fixture.posts")] == ["transcript", "trash", "restore"]
        assert errors == [], errors
        await page.evaluate("PineSpeak.dispose()")
        await page.close()

        for width, height in [(320, 400), (320, 800), (490, 426), (900, 700)]:
            page, errors, _ = await create_page(browser, width, height)
            await history_from_dropdown(page)
            await page.locator('.pinespeak-item[data-recording-id="history_001"]').click()
            # Return scroll containers to the overview after Playwright brings the row into view.
            await page.evaluate("document.querySelectorAll('.pinespeak-popup,.pinespeak-body,.pinespeak-list,.pinespeak-detail').forEach(e=>e.scrollTop=0)")
            layout = await page.evaluate(GEOMETRY)
            verify_geometry(layout)
            await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop=e.scrollHeight")
            assert await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop") > 100
            await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop=0")
            shot = ROOT / "runtime/screenshots" / f"pinepip-history-{width}x{height}.png"
            shot.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(shot), full_page=False)
            screenshots.append(str(shot))
            wheel_chain = await verify_narrow_wheel_chain(page) if width <= 440 else None
            # Actual wheel input and pointer hit tests must reach both controls.
            reachable = await wheel_reach(page, ".pinespeak-text")
            await page.mouse.click(reachable["point"]["x"], reachable["point"]["y"])
            assert await page.locator(".pinespeak-text").evaluate("(e)=>document.activeElement===e")
            copy_button = page.get_by_role("button", name="Copy text", exact=True)
            await copy_button.evaluate("(e)=>e.dataset.historyCopy='true'")
            copy_reachable = await wheel_reach(page, "[data-history-copy]")
            await page.mouse.click(copy_reachable["point"]["x"], copy_reachable["point"]["y"])
            assert len(await page.evaluate("fixture.copies")) == 1
            if width <= 440:
                scrolled_shot = ROOT / "runtime/screenshots" / f"pinepip-history-{width}x{height}-scrolled.png"
                await page.screenshot(path=str(scrolled_shot), full_page=False)
                screenshots.append(str(scrolled_shot))
            assert await page.evaluate("fixture.forbidden") == []
            assert errors == [], errors
            layouts.append({key: value for key, value in layout.items() if key != "rows"} | {"rows_checked": len(layout["rows"]), "editor_reachable": reachable, "copy_reachable": copy_reachable, "list_boundary_wheel_chain": wheel_chain})
            await page.evaluate("PineSpeak.dispose()")
            await page.close()
        checks.append("320x400, 320x800, 490x426, and 900x700 layouts contain 100 nonoverlapping long rows, wrapped tabs, scrollable history, wheel chaining beyond the narrow list boundary, and reachable copy controls")
        await browser.close()

    report = {"checks": checks, "layouts": layouts, "screenshots": screenshots,
              "renderer_styles_loaded": len(styles), "hardware_access": False,
              "real_clipboard_access": False, "real_recording_mutation": False}
    result = ROOT / "docs/pinepip-history-results.json"
    result.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(run())
