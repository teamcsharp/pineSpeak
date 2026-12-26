"""Shared tablet-menu DOM checks using synthetic status/library data only."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
ASSETS = Path("/home/ehm_eckx/pinevoice-stack/spark-agent/app/src/main/assets/pine-views")
BROWSER = "/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell"

FIXTURE = """
window.fixture={now:10000,actions:[],reads:[],failLibrary:false,failStatus:false,
  status:{service_connected:true,items:[{id:'Clip_B1FB',connected:true,status:{state:'IDLE'}}]},
  live:{supported:true,quick_supported:true,enabled:false,mode:null,state:'disabled',silence_seconds:1.5},
  library:{items:[
    {id:'long1',title:'A long recording title <img src=x> '+('continuousword'.repeat(15)),text:'Saved words',audio_available:true},
    {id:'empty1',title:'No transcript or audio',text:null,machine_text:null,audio_available:false}
  ]}};
Date.now=()=>fixture.now;
window.api={
  get:async path=>{
    fixture.reads.push(path);
    if(path.endsWith('/status')){if(fixture.failStatus)throw Error('Status unavailable');return fixture.status;}
    if(path.startsWith('/api/pinespeak/entries')){if(fixture.failLibrary)throw Error('Library unavailable');return fixture.library;}
    throw Error('Unexpected route');
  },
  pinespeakLiveStatus:async()=>fixture.live
};
window.PineSpeak={runMenuAction:async value=>{fixture.actions.push(value);return true;}};
window.makePanel=()=>{
  document.querySelector('.ppt-settings')?.remove();
  const panel=document.createElement('section');panel.className='ppt-settings';
  panel.setAttribute('role','dialog');panel.setAttribute('aria-label','PineTab PiP settings');
  const header=document.createElement('header');header.textContent='PineTab PiP';panel.append(header);
  document.querySelector('#pinePipTabletControls').append(panel);
  PineSpeakMenu.mountSection(panel,api);return true;
};
"""

async def run():
    checks=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=["--no-sandbox"])
        page=await browser.new_page(viewport={"width":320,"height":800})
        errors=[]
        page.on("pageerror",lambda error:errors.append(str(error)))
        await page.set_content('<html class="pine-pip"><head></head><body class="pine-pip pine-pip-tablet"><div id="pinePipTabletControls"><button id="settings">Settings</button></div></body></html>')
        for name in ("pine-pip.css","pine-pip-tablet.css"):
            await page.add_style_tag(path=str(ASSETS/name))
        await page.add_style_tag(content="body{margin:0;background:#07120f!important}*{box-sizing:border-box}")
        await page.add_script_tag(path=str(ROOT/"integrations/pinespeak-menu.cjs"))
        await page.evaluate(FIXTURE)
        result=await page.evaluate("PineSpeakMenu.refresh(api)")
        assert result["connected"] and result["available"] and not result["liveEnabled"]
        assert result["entries"][1]["text"] is False and result["entries"][1]["audio"] is False
        assert await page.evaluate("fixture.actions.length")==0
        checks.append("Read-only snapshot does not dispatch actions")

        await page.evaluate("makePanel()")
        section=page.locator(".pinespeak-settings-section")
        assert not await section.evaluate("(el)=>el.open")
        await section.locator(":scope > summary").click()
        await page.get_by_text("Recent recordings",exact=True).click()
        # Select the recording details directly rather than its enclosing Recent group.
        long_section=page.locator(".pinespeak-settings-section details details").first
        await long_section.locator(":scope > summary").click()
        assert await long_section.get_by_role("button",name="Copy transcript",exact=True).is_visible()
        assert await page.locator("img").count()==0
        assert await page.evaluate("fixture.actions.length")==0
        checks.append("Tablet section and recent entries expand without invoking capture or export")

        geometry=await page.evaluate("""()=>{
          const panel=document.querySelector('.ppt-settings');
          const summary=document.querySelector('.pinespeak-settings-section details details > summary');
          const rect=summary.getBoundingClientRect(),parent=panel.getBoundingClientRect();
          return {viewport:innerWidth,panelLeft:parent.left,panelRight:parent.right,
            summaryHeight:rect.height,summaryWidth:rect.width,
            panelClient:panel.clientWidth,panelScroll:panel.scrollWidth,
            pageClient:document.documentElement.clientWidth,pageScroll:document.documentElement.scrollWidth};
        }""")
        assert geometry["panelLeft"]>=0 and geometry["panelRight"]<=320
        assert geometry["panelScroll"]<=geometry["panelClient"]+1
        assert geometry["pageScroll"]<=geometry["pageClient"]+1
        assert geometry["summaryHeight"]>40
        checks.append("Long literal titles wrap within a 320px tablet viewport")
        shot=ROOT/"docs/pinespeak-menu-tablet.png"
        await page.screenshot(path=str(shot),full_page=False)

        await long_section.get_by_role("button",name="Copy transcript",exact=True).click()
        assert await page.evaluate("fixture.actions")==[{"type":"pinespeak","action":"copy-entry","recordingId":"long1"}]
        assert await page.locator(".ppt-settings").count()==0
        checks.append("Explicit recording action carries only its validated ID and closes the tablet panel")

        await page.evaluate("makePanel()")
        await page.locator(".pinespeak-settings-section > summary").click()
        await page.get_by_role("button",name="Trash / restore recordings",exact=False).click()
        assert (await page.evaluate("fixture.actions"))[-1]=={"type":"pinespeak","action":"trash"}
        checks.append("Trash navigation dispatches the supported management action")

        await page.evaluate("makePanel()")
        await page.locator(".pinespeak-settings-section > summary").click()
        await page.get_by_role("button",name="History...",exact=True).click()
        assert (await page.evaluate("fixture.actions"))[-1]=={"type":"pinespeak","action":"history"}
        assert await page.locator(".ppt-settings").count()==0
        checks.append("History navigation closes the Pine dropdown and dispatches its dedicated tab action")

        fallback=await page.evaluate("""async()=>{
          fixture.failLibrary=true;fixture.now+=4000;
          fixture.live={supported:false,quick_supported:true,enabled:true,mode:'clipboard',state:'listening'};
          const snapshot=await PineSpeakMenu.refresh(api);
          const template=PineSpeakMenu.buildTemplate(snapshot,()=>{},false);
          return {snapshot,quick:template.find(x=>x.label==='Quick capture to clipboard'),
            live:template.find(x=>x.label==='Live Link'),record:template.find(x=>x.label==='Start recording')};
        }""")
        assert fallback["snapshot"]["entries"][1]["text"] is False
        assert fallback["snapshot"]["entries"][1]["audio"] is False
        assert fallback["snapshot"]["quickActive"] is True and fallback["snapshot"]["liveEnabled"] is False
        assert fallback["quick"]["enabled"] is True and fallback["live"]["enabled"] is False
        assert fallback["record"]["enabled"] is False
        checks.append("Failed library refresh preserves cached false flags; quick capture stays distinct from Live link")

        unavailable=await page.evaluate("""async()=>{
          fixture.failStatus=true;fixture.now+=4000;
          const snapshot=await PineSpeakMenu.refresh(api);
          return {snapshot,template:PineSpeakMenu.buildTemplate(snapshot,()=>{},false)};
        }""")
        assert unavailable["snapshot"]["available"] is False
        assert len(unavailable["snapshot"]["entries"])==2
        assert not next(x for x in unavailable["template"] if x.get("label")=="Quick capture to clipboard")["enabled"]
        checks.append("Service failure disables capture while retaining saved-library navigation")

        await page.evaluate("makePanel()")
        await page.locator(".pinespeak-settings-section > summary").click()
        await page.get_by_text("Recent recordings",exact=True).click()
        empty=page.locator(".pinespeak-settings-section details details").nth(1)
        await empty.locator(":scope > summary").click()
        assert await empty.get_by_role("button",name="Copy transcript",exact=True).count()==0
        assert await empty.get_by_text("Copy transcript",exact=True).is_visible()
        assert errors==[]
        checks.append("Unavailable actions render as inert text; no browser errors")
        await browser.close()
    report={"checks":checks,"geometry":geometry,"screenshot":str(shot),"hardware_access":False}
    (ROOT/"docs/pinespeak-menu-results.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    asyncio.run(run())
