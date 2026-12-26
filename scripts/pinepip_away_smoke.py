"""Mocked While away filtering, unread persistence and responsive manager checks."""
import asyncio
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright
from pinepip_history_smoke import MOCK, GEOMETRY, verify_geometry, wheel_reach

ROOT = Path(__file__).resolve().parents[1]
SHELL = Path("/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer")
BROWSER = "/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell"
EXTRA = r"""
fixture.records=Array.from({length:140},(_,i)=>({
 id:'away_'+i,session_id:String(20261226000000+i),
 title:'Garden '+(i%2?'walk':'plans')+' '+i+' <literal> '+('thoughts '.repeat(7)),
 text:'Synthetic full transcript '+i+'. '+('Planning the garden and the tools for the weekend. '.repeat(8)),
 duration:30+i,synced_at:1798280000-i,import_sequence:140-i,audio_available:true,
 away:i<120?{batch_id:i<40?'batch_latest':'batch_older',away_started_at:1798240000,returned_at:1798270000,discovered_at:1798270001,basis:'collected_after_reconnect'}:null
}));
fixture.library='library_A';fixture.supported=true;fixture.applied=true;fixture.hold=false;fixture.gates=[];
const originalGet=fixtureApi.get;
fixtureApi.get=async path=>{
 const url=new URL(path,'http://synthetic.invalid'),route=url.pathname;
 if(!route.endsWith('/entries'))return originalGet(path);
 fixture.reads.push(path);
 const trash=url.searchParams.get('trash')==='only',q=(url.searchParams.get('q')||'').toLowerCase();
 const away=url.searchParams.get('away')==='true' && fixture.applied;
 const items=fixture.records.filter(r=>!!r.trashed===trash&&(!away||r.away)&&(!q||[r.title,r.edited_text,r.text].filter(Boolean).join(' ').toLowerCase().includes(q)));
 const offset=Number(url.searchParams.get('offset')||0),limit=Number(url.searchParams.get('limit')||100);
 const result=JSON.parse(JSON.stringify({
   items:items.slice(offset,offset+limit),total:items.length,limit,offset,
   away_filter_supported:fixture.supported,away_filter_applied:away,
   library_id:fixture.library,library_import_sequence:Math.max(...fixture.records.map(r=>r.import_sequence),0),
   latest_away_batch_id:'batch_latest',latest_away_batch:{id:'batch_latest',returned_at:1798270000,count:40},
   away_total:fixture.records.filter(r=>!r.trashed&&r.away).length
 }));
 if(fixture.hold&&limit===100)await new Promise(resolve=>fixture.gates.push(resolve));
 return result;
};
fixtureApi.post=async(path,body)=>{
 const match=path.match(/^\/api\/pinespeak\/entries\/(away_\d+)\/(transcript|trash|restore)$/);
 if(!match)return forbidden('POST '+path);
 const record=fixture.records.find(r=>r.id===match[1]);
 fixture.posts.push({path,body});
 if(match[2]==='transcript')record.edited_text=body.edited_text;
 else record.trashed=match[2]==='trash';
 return {...record};
};
window.lastEntryQuery=()=>new URL(fixture.reads.filter(x=>x.includes('/entries?limit=100')).at(-1),'http://mock').searchParams;
window.savedReadState=()=>JSON.parse(localStorage.getItem('pinespeak.recordings.read.v1:'+fixture.library));
window.setInterval=(fn,ms)=>{fixture.interval=fn;return 901;};
window.clearInterval=()=>{};
"""


async def create(context, width=900, height=700, setup=""):
    page = await context.new_page()
    await page.set_viewport_size({"width":width,"height":height})
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    async def route(request):
        if request.request.url == "https://pinespeak-fixture.test/":
            await request.fulfill(status=200,content_type="text/html",body='<html><head></head><body class="pine-pip"><div id="pinePipWidgets"><div id="fixture-host"></div></div></body></html>')
        else:
            await request.abort()
    await page.route("**/*", route)
    await page.goto("https://pinespeak-fixture.test/")
    names = re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>',(SHELL/"index.html").read_text())
    for name in names:
        if (SHELL/name).is_file():
            await page.evaluate("(css)=>{const style=document.createElement('style');style.textContent=css;document.head.append(style)}",(SHELL/name).read_text())
    await page.add_script_tag(content=MOCK)
    await page.add_script_tag(content=EXTRA)
    if setup: await page.evaluate(setup)
    await page.add_script_tag(path=str(ROOT/"integrations/pinespeak-pip.js"))
    await page.evaluate("PineSpeak.mount({host:document.querySelector('#fixture-host'),api:()=>fixtureApi,isActive:()=>true})")
    return page, errors


async def run():
    checks, screenshots = [], []
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=BROWSER,headless=True,args=["--no-sandbox"])
        context = await browser.new_context()
        page, errors = await create(context)
        await page.evaluate("PineSpeak.runMenuAction('library')")
        badges = page.locator(".pinespeak-new-badge")
        assert await badges.count() == 40
        assert await page.evaluate("savedReadState().baseline") == 140
        assert await page.evaluate("savedReadState().seedBatch") == "batch_latest"
        assert await page.locator('[data-recording-id="away_0"] .pinespeak-new-badge').count() == 1
        assert await page.locator('[data-recording-id="away_40"] .pinespeak-new-badge').count() == 0
        await page.locator('[data-recording-id="away_3"]').click()
        assert await badges.count() == 39
        await page.evaluate("PineSpeak.runMenuAction('history')")
        assert await page.locator('[data-recording-id="away_3"] .pinespeak-new-badge').count() == 0
        checks.append("first visit seeds only latest away batch; automatic previews stay New, explicit selection clears across saved tabs")

        await page.get_by_role("tab",name="While away",exact=False).click()
        await page.wait_for_function("lastEntryQuery().get('away')==='true' && document.querySelectorAll('.pinespeak-item').length===100")
        assert "120" in await page.get_by_role("tab",name="While away",exact=False).inner_text()
        assert "1-100 of 120" == await page.locator(".pinespeak-pages span").inner_text()
        assert "Collected after reconnecting" in await page.locator(".pinespeak-history-note").inner_text()
        await page.get_by_role("button",name="Next recordings",exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===20")
        assert await page.locator('[data-recording-id="away_139"]').count() == 0
        assert "101-120 of 120" == await page.locator(".pinespeak-pages span").inner_text()
        search = page.get_by_label("Search recordings",exact=True)
        await search.fill("walk")
        await page.wait_for_function("lastEntryQuery().get('q')==='walk' && document.querySelectorAll('.pinespeak-item').length===60")
        assert "1-60 of 60" == await page.locator(".pinespeak-pages span").inner_text()
        assert "120" in await page.get_by_role("tab",name="While away",exact=False).inner_text()
        assert await page.locator(".pinespeak-history-date").count() == 60
        await page.locator('[data-recording-id="away_5"]').click()
        editor = page.get_by_role("textbox",name="Transcript to copy",exact=True)
        await editor.fill("Local edited words remain here")
        await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop=140")
        before_scroll = await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop")
        await page.evaluate("PineSpeak.refresh()")
        assert await editor.input_value() == "Local edited words remain here"
        assert await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop") == before_scroll
        await page.get_by_role("button",name="Copy text",exact=True).click()
        assert await page.evaluate("fixture.copies.at(-1)") == "Local edited words remain here"
        await page.get_by_role("button",name="Save edits",exact=True).click()
        await page.wait_for_function("fixture.records[5].edited_text==='Local edited words remain here'")
        checks.append("server-filtered away pagination/search and truthful totals reuse dates, drafts, copy and save actions")

        await page.evaluate("""async()=>{
          fixture.records.unshift({id:'future_1',session_id:'20261226999999',title:'Future imported thought',text:'New useful words',
             import_sequence:141,synced_at:1798289999,audio_available:true,away:null});
          await PineSpeak.runMenuAction('library');
        }""")
        assert await page.locator('[data-recording-id="future_1"] .pinespeak-new-badge').count() == 1
        assert await page.locator('[data-recording-id="away_5"] .pinespeak-new-badge').count() == 0
        await page.locator('[data-recording-id="future_1"]').click()
        assert await page.locator('[data-recording-id="future_1"] .pinespeak-new-badge').count() == 0
        persisted = await page.evaluate("savedReadState()")
        assert "text" not in json.dumps(persisted) and "transcript" not in json.dumps(persisted)
        second, second_errors = await create(context)
        await second.evaluate("PineSpeak.runMenuAction('away')")
        assert await second.locator('[data-recording-id="away_3"] .pinespeak-new-badge').count() == 0
        assert await second.locator('[data-recording-id="away_5"] .pinespeak-new-badge').count() == 0
        await second.evaluate("fixture.library='library_B';PineSpeak.refresh()")
        assert await second.locator('[data-recording-id="away_3"] .pinespeak-new-badge').count() == 1
        await second.evaluate("fixture.library=null;PineSpeak.refresh()")
        assert await second.locator(".pinespeak-new-badge").count() == 0
        assert await second.evaluate("!!localStorage.getItem('pinespeak.recordings.read.v1:library_A')")
        await second.evaluate("fixture.library='library_A';PineSpeak.refresh()")
        assert await second.locator('[data-recording-id="away_3"] .pinespeak-new-badge').count() == 0
        await second.close()
        assert not second_errors, second_errors
        checks.append("future imports become New; read sequences persist across reloads and remain isolated by library identity without transcript content")

        await page.evaluate("fixture.hold=true;void PineSpeak.runMenuAction('away')")
        await page.wait_for_function("fixture.gates.length===1")
        await page.evaluate("fixture.hold=false;PineSpeak.runMenuAction('library')")
        await page.evaluate("fixture.gates.shift()()")
        assert await page.get_by_role("tab",name="Library",exact=False).get_attribute("aria-selected") == "true"
        assert await page.locator('[data-recording-id="future_1"]').count() == 1
        await page.evaluate("fixture.applied=false;PineSpeak.runMenuAction('away')")
        assert await page.locator(".pinespeak-item").count() == 0
        assert "not available through this connection" in await page.locator(".pinespeak-notice").inner_text()
        await page.evaluate("fixture.supported=false;PineSpeak.runMenuAction('library')")
        assert await page.get_by_role("tab",name="While away",exact=False).is_disabled()
        assert await page.locator(".pinespeak-item").count() == 100
        await page.evaluate("fixture.supported=true;fixture.applied=true;PineSpeak.refresh()")
        assert await page.locator('.pinespeak-notice').is_hidden()
        checks.append("late filtered responses cannot replace another tab; unsupported API or dropped away flag never displays ordinary library as While away; recovery clears its warning")

        for width,height in [(320,400),(390,650),(700,600)]:
            await page.set_viewport_size({"width":width,"height":height})
            await page.evaluate("PineSpeak.runMenuAction('away')")
            await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
            geometry = await page.evaluate(GEOMETRY)
            verify_geometry(geometry)
            title_boxes = await page.locator(".pinespeak-item-heading").evaluate_all("""items=>items.map(e=>{
              const title=e.querySelector('strong').getBoundingClientRect(),badge=e.querySelector('.pinespeak-new-badge')?.getBoundingClientRect();
              return {right:title.right,badgeLeft:badge?.left,headingRight:e.getBoundingClientRect().right,badgeRight:badge?.right};
            })""")
            assert all(x.get("badgeLeft") is None or x["right"]<=x["badgeLeft"]+1 for x in title_boxes)
            # At the intermediate width, wheel over the visible detail edge,
            # not over the separate hundred-entry list above it.
            if 440 >= width > 320:
                edge = await page.locator(".pinespeak-body").evaluate("(e)=>{const r=e.getBoundingClientRect();return {x:r.left+r.width/2,y:Math.min(r.bottom,innerHeight)-12}}")
                await page.mouse.move(edge["x"],edge["y"])
                await page.mouse.wheel(0,250)
                await page.wait_for_timeout(100)
                assert await page.locator(".pinespeak-body").evaluate("(e)=>e.scrollTop") > 0
            for control in [".pinespeak-text", ".pinespeak-actions .pinespeak-primary"]:
                await wheel_reach(page, control)
            screenshot = ROOT/f"runtime/screenshots/pinepip-away-{width}x{height}.png"
            await page.locator(".pinespeak-popup").evaluate("(e)=>e.scrollTop=0")
            await page.locator(".pinespeak-body").evaluate("(e)=>e.scrollTop=0")
            await page.locator(".pinespeak-list").evaluate("(e)=>e.scrollTop=0")
            await page.screenshot(path=str(screenshot))
            screenshots.append(str(screenshot.relative_to(ROOT)))
        checks.append("five tabs and inline New badges fit 320, 390 and 700 pixels with wheel-reachable editor and Copy")

        await page.close()
        broken, broken_errors = await create(context,setup="""()=>{
          fixture.library='library_no_storage';
          Object.defineProperty(window,'localStorage',{get(){throw Error('Storage disabled')}});
        }""")
        await broken.evaluate("PineSpeak.runMenuAction('away')")
        assert await broken.locator(".pinespeak-new-badge").count() == 40
        await broken.locator('[data-recording-id="away_2"]').click()
        await broken.evaluate("PineSpeak.refresh()")
        assert await broken.locator('[data-recording-id="away_2"] .pinespeak-new-badge').count() == 0
        assert not broken_errors, broken_errors
        await broken.close()
        checks.append("unavailable browser storage degrades to working in-window read state")
        bounded, bounded_errors = await create(context,setup="""()=>{
          fixture.library='library_bound';fixture.records[0].import_sequence=1000;
          localStorage.setItem('pinespeak.recordings.read.v1:library_bound',JSON.stringify({
            version:1,baseline:5000,seedBatch:'batch_latest',
            read_ranges:Array.from({length:2001},(_,i)=>[i+1000,i+1000])
          }));
        }""")
        await bounded.evaluate("PineSpeak.runMenuAction('away')")
        assert await bounded.evaluate("savedReadState().read_ranges") == [[1000,3000]]
        assert await bounded.locator('[data-recording-id="away_0"] .pinespeak-new-badge').count() == 0
        assert await bounded.locator('[data-recording-id="away_1"] .pinespeak-new-badge').count() == 1
        assert not bounded_errors, bounded_errors
        await bounded.close()
        checks.append("exact sequence ranges compact over 2,000 reads while preserving every older unread entry")
        assert not errors, errors
        report={"status":"passed","checks":checks,"screenshots":screenshots,"browser_errors":errors,
                "hardware_access":False,"real_clipboard_access":False}
        (ROOT/"docs/pinepip-away-results.json").write_text(json.dumps(report,indent=2)+"\n")
        print(json.dumps(report))
        await context.close()
        await browser.close()


if __name__=="__main__":
    asyncio.run(run())
