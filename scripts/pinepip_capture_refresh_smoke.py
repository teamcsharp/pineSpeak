"""Mocked background-import refresh checks; no device, network or system clipboard."""
import asyncio
import json
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parents[1]
BROWSER = "/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell"
MOCK = r"""
window.f = {
  active:true, requests:[], copies:[], posts:[], listActive:0, maxListActive:0,
  holdLists:[], listGates:[], detailGates:[], holdDetail:false, failList:false,
  failStatus:false, nowOffset:0,
  rows:Array.from({length:137},(_,i)=>({
    id:'recording:r'+i,kind:'recording',source:'clip',
    title:(i%2?'Garage':'Garden')+' saved recording '+i,
    text:i===0?'':('Full saved words for recording '+i+'. ').repeat(16),
    saved_at:1798250000-i,transcript_ready:i!==0,status:i===0?'pending':'ready',completion:'complete'
  })),
  entries:[{id:'e1',session_id:'00000000000001',text:'First saved transcript',audio_available:true},
    {id:'e2',session_id:'00000000000002',text:'Second saved transcript',audio_available:true}]
};
const realNow=Date.now;
Date.now=()=>realNow()+f.nowOffset;
window.setInterval=(fn,ms)=>{ if(ms!==5000) throw Error('Unexpected timer '+ms); f.poll=fn; return 121; };
window.clearInterval=()=>{};
window.fetch=()=>{throw Error('Unexpected real network');};
Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:()=>{throw Error('Unexpected browser clipboard');}}});
const clone=x=>JSON.parse(JSON.stringify(x));
window.fixtureApi={
  get:async path=>{
    const u=new URL(path,'http://mock'),route=u.pathname;
    f.requests.push(path);
    if(route.endsWith('/status')){
      if(f.failStatus) throw Error('Synthetic status outage');
      return {service_connected:true,items:[{id:'Clip_B1FB',connected:true,status:{state:'IDLE',battery:80}}]};
    }
    if(route.endsWith('/history')){
      ++f.listActive;f.maxListActive=Math.max(f.maxListActive,f.listActive);
      const q=(u.searchParams.get('q')||'').toLowerCase();
      const offset=Number(u.searchParams.get('offset')||0),limit=Number(u.searchParams.get('limit')||30);
      const all=f.rows.filter(x=>(x.title+' '+x.text).toLowerCase().includes(q));
      const result=clone({items:all.slice(offset,offset+limit),total:all.length,offset,limit});
      try{
        if(f.holdLists.shift()) await new Promise(resolve=>f.listGates.push(resolve));
        if(f.failList) throw Error('Synthetic list failure');
        return result;
      }finally{--f.listActive;}
    }
    if(route.includes('/history/')){
      const id=decodeURIComponent(route.split('/').at(-1));
      const result=clone(f.rows.find(x=>x.id===id));
      if(f.holdDetail)await new Promise(resolve=>f.detailGates.push(resolve));
      return result;
    }
    if(route.endsWith('/entries'))return clone({items:u.searchParams.get('trash')==='only'?[]:f.entries,total:f.entries.length});
    if(route.endsWith('/jobs')||route.endsWith('/sessions')||route.endsWith('/destinations'))return {items:[],total:0};
    throw Error('Unexpected request '+path);
  },
  post:async(path,body)=>{f.posts.push({path,body});throw Error('Unexpected mutation');},
  copyText:async text=>{f.copies.push(text);return true;}
};
window.listCount=()=>f.requests.filter(x=>new URL(x,'http://mock').pathname.endsWith('/history')).length;
window.lastList=()=>new URL(f.requests.filter(x=>new URL(x,'http://mock').pathname.endsWith('/history')).at(-1),'http://mock');
window.releaseList=()=>f.listGates.shift()();
window.releaseDetail=()=>f.detailGates.shift()();
"""


async def run():
    checks = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=BROWSER, headless=True, args=["--no-sandbox"])
        page = await browser.new_page(viewport={"width":490,"height":426})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.route("**/*", lambda route: route.abort())
        await page.set_content('<html><head></head><body style="margin:0"><div id="host"></div></body></html>')
        await page.add_script_tag(content=MOCK)
        await page.add_script_tag(path=str(ROOT / "integrations/pinespeak-pip.js"))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#host'),api:()=>fixtureApi,isActive:()=>f.active})")
        await page.wait_for_timeout(30)
        await page.evaluate("PineSpeak.runMenuAction('capture-history')")
        rows = page.locator(".pinespeak-capture-row")
        notice = page.locator(".pinespeak-capture-notice")
        search = page.get_by_role("textbox", name="Search capture history")
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===30")
        assert await rows.first.locator("button").is_disabled()
        await page.evaluate("""async()=>{
          f.active=false;
          f.rows[0].text='Returned recording has finished transcription';f.rows[0].transcript_ready=true;f.rows[0].status='ready';
          f.rows.unshift({id:'capture:new',kind:'capture',source:'live_link',title:'Garden newest returned words',text:'New words',saved_at:1798259999,transcript_ready:true,status:'ready'});
          await f.poll();
        }""")
        assert await rows.first.get_attribute("data-id") == "capture:new"
        assert not await page.locator('[data-id="recording:r0"] button').is_disabled()
        assert "138" in await page.locator(".pinespeak-capture-panel .pinespeak-pages").inner_text()
        assert await page.evaluate("f.copies.length") == 0
        checks.append("five-second poll updates new imports and pending transcripts while only Capture history is active")

        await search.fill("garden")
        await page.wait_for_function("lastList().searchParams.get('q')==='garden' && f.listActive===0")
        await page.get_by_role("button",name="Next captures",exact=True).click()
        await page.wait_for_function("lastList().searchParams.get('offset')==='30' && f.listActive===0")
        await rows.nth(3).locator("button").focus()
        await page.locator(".pinespeak-capture-list").evaluate("(e)=>e.scrollTop=370")
        scroll = await page.locator(".pinespeak-capture-list").evaluate("(e)=>e.scrollTop")
        assert scroll > 0
        focused_id = await page.evaluate("document.activeElement.closest('.pinespeak-capture-row').dataset.id")
        await page.evaluate("""async()=>{
          const id=document.querySelector('.pinespeak-capture-row').dataset.id;
          f.rows.find(x=>x.id===id).title+=' updated';
          await f.poll();
        }""")
        assert await search.input_value() == "garden"
        assert await page.evaluate("lastList().searchParams.get('offset')") == "30"
        assert await page.locator(".pinespeak-capture-list").evaluate("(e)=>e.scrollTop") == scroll
        assert await page.evaluate("document.activeElement.closest('.pinespeak-capture-row').dataset.id") == focused_id
        await page.evaluate("window.sameRow=document.querySelector('.pinespeak-capture-row');f.poll()")
        assert await page.evaluate("sameRow===document.querySelector('.pinespeak-capture-row')")
        await search.focus()
        await search.evaluate("(e)=>e.setSelectionRange(1,4)")
        await page.evaluate("f.poll()")
        assert await search.evaluate("(e)=>[document.activeElement===e,e.selectionStart,e.selectionEnd]") == [True,1,4]
        checks.append("query, page, list scroll, focused copy control and search caret survive refresh; unchanged rows are retained")

        count = await page.evaluate("listCount()")
        await page.evaluate("f.holdLists.push(true);void f.poll()")
        await page.wait_for_function("f.listGates.length===1")
        await page.evaluate("Promise.all([f.poll(),f.poll(),f.poll()])")
        assert await page.evaluate("listCount()") == count+1
        assert await page.evaluate("f.maxListActive") == 1
        await search.fill("garage")
        await page.evaluate("releaseList()")
        await page.wait_for_timeout(40)
        assert await rows.first.get_attribute("data-id") != "recording:r1"
        await page.wait_for_function("lastList().searchParams.get('q')==='garage' && f.listActive===0")
        assert "Garage" in await rows.first.inner_text()
        assert await page.evaluate("lastList().searchParams.get('offset')") == "0"
        checks.append("one poll request in flight; a changed search invalidates the older response before its debounce")

        await page.evaluate("f.holdLists.push(true);void f.poll()")
        await page.wait_for_function("f.listGates.length===1")
        await page.get_by_role("button",name="Close capture history",exact=True).click()
        await page.evaluate("PineSpeak.runMenuAction('capture-history')")
        await page.wait_for_function("document.querySelector('.pinespeak-capture-row')?.dataset.id==='capture:new'")
        await page.evaluate("releaseList()")
        await page.wait_for_timeout(30)
        assert await search.input_value() == ""
        assert await rows.first.get_attribute("data-id") == "capture:new"
        checks.append("late responses from a closed panel cannot replace a reopened history")

        await page.evaluate("f.holdDetail=true")
        await rows.first.locator("button").click()
        await page.wait_for_function("f.detailGates.length===1")
        count = await page.evaluate("listCount()")
        await page.evaluate("f.poll()")
        assert await page.evaluate("listCount()") == count
        assert "Copying transcript" in await notice.inner_text()
        await page.evaluate("f.holdDetail=false;releaseDetail()")
        await page.wait_for_function("f.copies.length===1")
        await page.evaluate("f.poll()")
        assert await page.evaluate("listCount()") == count
        await page.evaluate("f.nowOffset+=2000;f.poll()")
        assert await page.evaluate("listCount()") == count+1
        assert "Copied. Paste into any app." == await notice.inner_text()
        checks.append("copy detail requests and recent copy feedback pause background refresh; polling never copies words")

        await page.evaluate("f.holdLists.push(true);void f.poll()")
        await page.wait_for_function("f.listGates.length===1")
        await page.evaluate("f.holdDetail=true")
        await rows.nth(1).locator("button").click()
        await page.wait_for_function("f.detailGates.length===1")
        await page.evaluate("releaseList()")
        await page.wait_for_timeout(25)
        assert "Copying transcript" in await notice.inner_text()
        await page.evaluate("f.holdDetail=false;releaseDetail()")
        await page.wait_for_function("f.copies.length===2")
        await page.evaluate("f.nowOffset+=2000;f.poll()")
        assert "Copied. Paste into any app." == await notice.inner_text()
        checks.append("copy started during an in-flight refresh retains its progress and completion feedback")

        first_id = await rows.first.get_attribute("data-id")
        await page.evaluate("f.failList=true;f.poll()")
        assert await rows.first.get_attribute("data-id") == first_id
        assert "Could not load capture history" in await notice.inner_text()
        await page.evaluate("f.failList=false;f.failStatus=true;f.poll()")
        assert await notice.is_hidden()
        assert await rows.first.get_attribute("data-id") == first_id
        await page.evaluate("f.failStatus=false")
        checks.append("transient history failures retain rows and recover; independent status errors do not block history reads")

        await page.evaluate("PineSpeak.runMenuAction('library')")
        await page.locator('[data-recording-id="e2"]').click()
        editor = page.get_by_role("textbox",name="Transcript to copy",exact=True)
        await editor.fill("Keep my unsaved edit")
        await page.evaluate("PineSpeak.runMenuAction('capture-history')")
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===30")
        await page.evaluate("""async()=>{
          f.entries.unshift({id:'e3',text:'New imported words',audio_available:true});
          await f.poll();
          await PineSpeak.runMenuAction('library');
        }""")
        assert await editor.input_value() == "Keep my unsaved edit"
        assert await page.locator('[data-recording-id="e2"]').get_attribute("aria-pressed") == "true"
        assert await page.evaluate("f.posts.length") == 0
        assert await page.evaluate("f.copies.length") == 2
        checks.append("existing saved-manager selection and unsaved transcript edits survive Capture history polling")

        await page.evaluate("PineSpeak.dispose()")
        assert not errors, errors
        result = {"status":"passed","checks":checks,"browser_errors":errors,
                  "mode":"Synthetic bridge and clipboard only; no device or external requests"}
        report = ROOT / "docs/pinepip-capture-refresh-results.json"
        report.write_text(json.dumps(result,indent=2)+"\n")
        print(json.dumps(result))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(run())
