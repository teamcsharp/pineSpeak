"""Synthetic detached-manager lifecycle/layout checks. No device or real clipboard access."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright
from pinepip_away_smoke import MOCK, EXTRA, BROWSER, create
from pinepip_history_smoke import wheel_reach

ROOT = Path(__file__).resolve().parents[1]
PRELOAD = r"""
window.pineSpeakManager=true;
window.pineAPI=window.pineDesktop=fixtureApi;
fixture.manager={opens:[],hides:0,subscriptions:0,unsubscriptions:0,quick:0};
fixture.live.button_supported=true;fixture.live.activity_visible=false;
fixtureApi.pinespeakManagerOpen=async config=>{fixture.manager.opens.push(config);return {opened:true};};
fixtureApi.pinespeakManagerHide=async()=>{
 fixture.manager.hides++;fixture.manager.visibility({visible:false});return {visible:false};
};
fixtureApi.onPinespeakManagerOpen=callback=>{fixture.manager.route=callback;fixture.manager.subscriptions++;return ()=>fixture.manager.unsubscriptions++;};
fixtureApi.onPinespeakManagerVisibility=callback=>{fixture.manager.visibility=callback;fixture.manager.subscriptions++;return ()=>fixture.manager.unsubscriptions++;};
fixtureApi.pinespeakManagerReady=()=>fixture.manager.readyGate?new Promise(resolve=>fixture.manager.readyResolve=resolve):Promise.resolve(fixture.manager.initial||{config:{tab:'away'},visible:true,revision:1});
fixtureApi.pinespeakConversationDraft=async text=>{fixture.manager.conversation=text;return {ok:true};};
fixtureApi.pinespeakQuickCapture=async()=>{fixture.manager.quick++;return {...fixture.live};};
const oldPost=fixtureApi.post;
fixtureApi.post=async(path,body)=>{
 if(path.endsWith('/sync')||path.includes('/record/')){
   fixture.posts.push({path,body});return {id:'mock-job',state:'queued'};
 }
 return oldPost(path,body);
};
"""

async def manager(context, width=1000, height=900, setup=""):
    page=await context.new_page()
    await page.set_viewport_size({"width":width,"height":height})
    page.set_default_timeout(7000)
    errors=[]
    page.on("pageerror",lambda error:errors.append(str(error)))
    await page.add_init_script(MOCK+EXTRA+PRELOAD+setup)
    async def route(req):
        name=req.request.url.split("/")[-1] or "pinespeak-manager.html"
        if name in ("pinespeak-manager.html","pinespeak-manager.js","pinespeak-pip.js"):
            await req.fulfill(status=200,content_type="text/html" if name.endswith(".html") else "text/javascript",
                              body=(ROOT/"integrations"/name).read_text())
        else: await req.abort()
    await page.route("**/*",route)
    await page.goto("https://manager.fixture/")
    return page,errors

async def visible_rows(page):
    return await page.locator(".pinespeak-list").evaluate("""e=>{
      const r=e.getBoundingClientRect();
      return [...e.querySelectorAll('.pinespeak-item')].filter(x=>{
        const a=x.getBoundingClientRect();return a.top>=r.top&&a.bottom<=r.bottom;
      }).length;
    }""")

async def run():
    checks=[];screenshots=[];layouts=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=["--no-sandbox"])
        # Playwright polling compiles predicates; application code still loads from actual files.
        context=await browser.new_context(bypass_csp=True)
        # Desktop single click delegates, right click and double click retain their own gestures.
        host,errors=await create(context,setup="""()=>{
          fixture.manager={opens:[],quick:0};
          fixture.live.button_supported=true;fixture.live.activity_visible=false;
          fixtureApi.pinespeakManagerOpen=async config=>{fixture.manager.opens.push(config);return {opened:true};};
          fixtureApi.pinespeakQuickCapture=async()=>{fixture.manager.quick++;return {...fixture.live};};
        }""")
        await host.locator(".pinespeak-mic").click()
        await host.wait_for_function("fixture.manager.opens.length===1")
        assert await host.locator(".pinespeak-overlay").count()==0
        await host.locator(".pinespeak-mic").click(button="right")
        await host.wait_for_function("!!document.querySelector('.pinespeak-live-menu')")
        assert await host.evaluate("fixture.manager.opens.length")==1
        await host.evaluate("document.querySelector('.pinespeak-live-overlay').click()")
        await host.locator(".pinespeak-mic").dblclick()
        await host.wait_for_function("fixture.manager.quick===1")
        await host.wait_for_timeout(320)
        assert await host.evaluate("fixture.manager.opens.length")==1
        actions=["library","history","away","while-away","clip","trash","sync","record-start","record-stop",
                 "open-entry","copy-entry","transcribe-entry","export-text","export-audio","play-entry"]
        for action in actions:
            await host.evaluate("(action)=>PineSpeak.runMenuAction({action,recordingId:'away_3'})",action)
        assert await host.evaluate("fixture.posts.length+fixture.copies.length+fixture.exports.length")==0
        assert await host.evaluate("fixture.manager.opens.slice(1).map(x=>x.action)")==actions
        checks.append("desktop single click and all manager actions delegate once; right click and double click preserve menu/quick behavior")
        await host.evaluate("delete fixtureApi.pinespeakManagerOpen;PineSpeak.open()")
        await host.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
        editor=host.get_by_role("textbox",name="Transcript to copy",exact=True)
        await editor.fill("Unsaved inline draft")
        await host.evaluate("""()=>{
          fixtureApi.pinespeakManagerOpen=()=>new Promise((resolve,reject)=>{fixture.manager.resolve=resolve;fixture.manager.reject=reject});
          PineSpeak.open();
        }""")
        await host.wait_for_function("typeof fixture.manager.reject==='function'")
        assert await editor.input_value()=="Unsaved inline draft"
        await host.evaluate("fixture.manager.reject(Error('Synthetic launch failed'))")
        await host.wait_for_function("document.querySelector('.pinespeak-notice').textContent.includes('separate window')")
        assert await editor.input_value()=="Unsaved inline draft"
        await host.evaluate("PineSpeak.open()")
        await host.wait_for_timeout(30)
        await host.evaluate("fixture.manager.resolve({opened:true})")
        await host.wait_for_function("!document.querySelector('.pinespeak-overlay')")
        assert not errors,errors
        assert await host.evaluate("fixture.forbidden")==[]
        await host.close()
        checks.append("missing capability preserves embedded fallback; rejected launch preserves drafts and explains fallback; overlay closes only after success")

        page,errors=await manager(context)
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===100")
        assert await page.get_by_role("tab",name="While away",exact=False).get_attribute("aria-selected")=="true"
        assert await page.locator(".pinespeak-new-badge").count()==40
        assert await page.evaluate("fixture.manager.opens")==[]
        for width,height in [(700,400),(1000,900),(480,400)]:
            await page.set_viewport_size({"width":width,"height":height})
            await page.locator(".pinespeak-list").evaluate("e=>e.scrollTop=0")
            await page.locator(".pinespeak-detail").evaluate("e=>e.scrollTop=0")
            geometry=await page.evaluate("""()=>{const p=document.querySelector('.pinespeak-popup'),l=document.querySelector('.pinespeak-list'),d=document.querySelector('.pinespeak-detail'),r=p.getBoundingClientRect();return {width:innerWidth,height:innerHeight,popupWidth:r.width,popupHeight:r.height,pageWidth:document.documentElement.scrollWidth,listHeight:l.clientHeight,listScroll:l.scrollHeight,detailHeight:d.clientHeight,detailScroll:d.scrollHeight}}""")
            assert abs(geometry["popupWidth"]-width)<=1 and abs(geometry["popupHeight"]-height)<=1,geometry
            assert geometry["pageWidth"]<=width+1,geometry
            geometry["rows"]=await visible_rows(page)
            assert geometry["listHeight"]>55,geometry
            layouts.append(geometry)
            for control in [".pinespeak-text",".pinespeak-actions .pinespeak-primary"]:
                await wheel_reach(page,control)
            assert await page.get_by_role("button",name="Close PineSpeak",exact=True).is_visible()
            await page.locator(".pinespeak-detail").evaluate("e=>e.scrollTop=0")
            screenshot=ROOT/f"runtime/screenshots/pinespeak-manager-{width}x{height}.png"
            await page.screenshot(path=str(screenshot))
            screenshots.append(str(screenshot.relative_to(ROOT)))
        assert layouts[1]["listHeight"]>layouts[0]["listHeight"]*2,layouts
        assert layouts[1]["rows"]>layouts[0]["rows"]+2,layouts
        checks.append("actual standalone HTML fills 700x400,1000x900 and480x400; tall resize reveals more rows, list/editor/Copy remain scrollable")
        await page.set_viewport_size({"width":1000,"height":900})
        await page.locator('[data-recording-id="away_5"]').click()
        editor=page.get_by_role("textbox",name="Transcript to copy",exact=True)
        await editor.fill("Detached unsaved words\nwith a second line")
        await page.get_by_label("Search recordings",exact=True).fill("walk")
        await page.wait_for_function("lastEntryQuery().get('q')==='walk'")
        await page.locator(".pinespeak-list").evaluate("e=>e.scrollTop=180")
        state=await page.evaluate("""()=>({selected:document.querySelector('.pinespeak-item[aria-pressed=true]').dataset.recordingId,scroll:document.querySelector('.pinespeak-list').scrollTop,subscriptions:fixture.manager.subscriptions})""")
        await page.get_by_role("button",name="Close PineSpeak",exact=True).click()
        await page.wait_for_function("document.querySelector('.pinespeak-overlay').hidden")
        read_count=await page.evaluate("fixture.reads.length")
        await page.evaluate("fixture.interval()")
        assert await page.evaluate("fixture.reads.length")==read_count
        await page.evaluate("fixture.manager.route({config:{},visible:true,revision:2})")
        await page.wait_for_function("!document.querySelector('.pinespeak-overlay').hidden")
        assert await editor.input_value()=="Detached unsaved words\nwith a second line"
        assert await page.get_by_label("Search recordings",exact=True).input_value()=="walk"
        assert await page.locator(".pinespeak-list").evaluate("e=>e.scrollTop")==state["scroll"]
        assert await page.evaluate("fixture.manager.subscriptions")==state["subscriptions"]
        assert await page.locator(".pinespeak-item[aria-pressed=true]").get_attribute("data-recording-id")==state["selected"]
        checks.append("internal close hides singleton and pauses API polling; empty reopen preserves selection, query, list scroll, unsaved text and subscriptions")

        # Read markers from another view merge on reopen, not transcript content.
        await page.evaluate("""()=>{
          fixture.manager.visibility({visible:false});
          const key='pinespeak.recordings.read.v1:'+fixture.library,s=JSON.parse(localStorage.getItem(key));
          s.read_ranges.push([139,139]);localStorage.setItem(key,JSON.stringify(s));
          fixture.manager.route({config:{tab:'away'},visible:true,revision:3});
        }""")
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===60")
        assert await page.locator('[data-recording-id="away_1"] .pinespeak-new-badge').count()==0
        checks.append("reopen reloads shared library read metadata without resurrecting New badges")

        # Native copy resolves false after hide: no browser fallback write or focus.
        await page.evaluate("""()=>{
          fixtureApi.copyText=()=>new Promise(resolve=>fixture.copyResolve=resolve);
          document.querySelector('.pinespeak-actions .pinespeak-primary').click();
        }""")
        await page.wait_for_function("typeof fixture.copyResolve==='function'")
        await page.evaluate("fixture.manager.visibility({visible:false});fixture.copyResolve(false)")
        await page.wait_for_timeout(40)
        assert await page.evaluate("fixture.forbidden")==[]
        # Old route cannot issue hardware action after hidden/reopened under a newer route.
        await page.evaluate("""()=>{
          fixture.hold=true;
          fixture.manager.route({config:{action:'sync'},visible:true,revision:4});
        }""")
        await page.wait_for_function("fixture.gates.length>=1")
        await page.evaluate("""()=>{
          fixture.manager.visibility({visible:false});fixture.hold=false;
          fixture.manager.route({config:{tab:'history'},visible:true,revision:5});
        }""")
        await page.wait_for_function("document.querySelector('[role=tab][aria-selected=true]').textContent.startsWith('History')")
        await page.evaluate("fixture.gates.splice(0).forEach(resolve=>resolve())")
        await page.wait_for_timeout(50)
        assert await page.evaluate("fixture.posts")==[]
        checks.append("late native-copy failure cannot fall back after hide; superseded slow sync route issues zero hardware POSTs")
        # Audio fetch can complete after hide but playback must remain canceled.
        await page.evaluate("""()=>{
          fixtureApi.pinespeakRecordingBytes=()=>new Promise(resolve=>fixture.audioResolve=resolve);
          fixture.manager.route({config:{action:'play-entry',recordingId:'away_3'},visible:true,revision:6});
        }""")
        await page.wait_for_function("typeof fixture.audioResolve==='function'")
        await page.evaluate("fixture.manager.visibility({visible:false});fixture.audioResolve({data:'T2dnUw==',mime:'audio/ogg'})")
        await page.wait_for_timeout(50)
        assert await page.evaluate("fixture.forbidden")==[]
        assert not errors,errors
        await page.close()
        checks.append("late audio bytes after hide never start playback")

        for ordering in ["ready_before_paint","paint_before_ready"]:
            setup="fixture.manager.initial={config:{action:'sync'},visible:false,revision:1};"
            if ordering=="paint_before_ready":setup+="fixture.manager.readyGate=true;"
            test,errors=await manager(context,setup=setup)
            if ordering=="paint_before_ready":
                await test.wait_for_function("typeof fixture.manager.readyResolve==='function'")
                await test.evaluate("fixture.manager.visibility({visible:true});fixture.manager.readyResolve(fixture.manager.initial)")
            else:
                await test.wait_for_timeout(60)
                assert await test.locator(".pinespeak-overlay").count()==0
                await test.evaluate("fixture.manager.visibility({visible:true})")
            await test.wait_for_function("fixture.posts.length===1")
            await test.evaluate("fixture.manager.route({config:{action:'sync'},visible:true,revision:1})")
            await test.wait_for_timeout(60)
            assert await test.evaluate("fixture.posts.length")==1
            assert not errors,errors
            assert await test.evaluate("fixture.forbidden")==[]
            await test.close()
        checks.append("Ready-before-paint and paint-before-Ready both render and execute initial action once; duplicate revision never repeats it")
        await context.close();await browser.close()
    report={"ok":True,"checks":checks,"layouts":layouts,"screenshots":screenshots}
    (ROOT/"docs/pinespeak-manager-results.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))

if __name__=="__main__":asyncio.run(run())
