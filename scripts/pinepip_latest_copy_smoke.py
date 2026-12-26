"""Synthetic latest-Clip extraction and capture-history browser checks; no hardware or clipboard."""
import asyncio
import json
import re
from pathlib import Path
from playwright.async_api import async_playwright
from pinepip_popup_smoke import MOCK
from pinepip_native_ui_smoke import NATIVE,native_status_fixture

ROOT=Path(__file__).resolve().parents[1]
SHELL=Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer')
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'
EXTRA=r"""
window.latestFixture={
 posts:0,polls:0,copies:[],state:'transcribing',holdPost:false,holdDetail:false,
 full:'The final spoken block.\nKeep every word, including \u201ccurly quotes\u201d and \u2603.\n'+'Untruncated full text. '.repeat(500),
 rows:Array.from({length:65},(_,i)=>({
   id:i%2?'capture:c'+i:'recording:r'+i,source:i%3===0?'clip':i%3===1?'live_link':'quick_clipboard',
   title:i===1?'<img src=x onerror=alert(1)> Literal title':i===2?'Partial useful text':'Spoken block '+i+' '+'Long words '.repeat(12),
   text:i===0?'':'Preview only for '+i+' '+'Readable words '.repeat(28),
   saved_at:1766630000-i*60,transcript_ready:i!==0,status:i===0?'pending':'ready',
   completion:i===2?'partial':'complete'
 }))
};
const originalGet=testApi.get,originalPost=testApi.post;
testApi.get=async path=>{
 const u=new URL(path,'http://test');
 if(u.pathname.startsWith('/api/pinespeak/extract/')){
   latestFixture.polls++;
   if(latestFixture.holdPoll)return new Promise(resolve=>{latestFixture.releasePoll=()=>resolve({id:'extract-1',state:'ready',text:latestFixture.full,history_id:'recording:r64'});});
   return {id:latestFixture.mismatch?'other-extraction':'extract-1',state:latestFixture.state,text:latestFixture.state==='ready'?latestFixture.full:undefined,reason:latestFixture.state==='error'?'ambiguous_latest':undefined,message:latestFixture.state==='error'?'The Clip clock cannot identify the newest recording safely. Choose the recording in History.':undefined};
 }
 if(u.pathname==='/api/pinespeak/history'){
   if(latestFixture.historyError)throw Error('Synthetic unavailable');
   const q=(u.searchParams.get('q')||'').toLowerCase(),offset=Number(u.searchParams.get('offset')||0),limit=Number(u.searchParams.get('limit')||30);
   const rows=latestFixture.rows.filter(x=>(x.title+' '+x.text).toLowerCase().includes(q));
   return {items:rows.slice(offset,offset+limit),total:rows.length,offset,limit};
 }
 if(u.pathname.startsWith('/api/pinespeak/history/')){
   const id=decodeURIComponent(u.pathname.split('/').at(-1));
   if(latestFixture.holdDetail)return new Promise(resolve=>{latestFixture.releaseDetail=()=>resolve({id,text:'Late detail should not be copied'});});
   return {id,text:latestFixture.full+'\nExact selected ID: '+id};
 }
 return originalGet(path);
};
testApi.post=async(path,body)=>{
 if(path==='/api/pinespeak/extract/latest'){
   latestFixture.posts++;
   if(latestFixture.holdPost)return new Promise(resolve=>{latestFixture.releasePost=()=>resolve({id:'extract-1',state:'ready',text:latestFixture.full});});
   return {id:'extract-1',state:latestFixture.state,text:latestFixture.state==='ready'?latestFixture.full:undefined,reason:latestFixture.state==='error'?'ambiguous_latest':undefined,message:latestFixture.state==='error'?'The Clip clock cannot identify the newest recording safely. Choose the recording in History.':undefined};
 }
 return originalPost(path,body);
};
testApi.copyText=async text=>{latestFixture.copies.push(text);return true;};
"""

async def run():
    checks=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':490,'height':426})
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        await page.set_content('<html><body class="pine-pip"><div id="pinePipWidgets"><div id="host" style="display:flex"><span>Spark</span></div></div></body></html>')
        for name in re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>',(SHELL/'index.html').read_text()):
            if (SHELL/name).is_file():await page.add_style_tag(content=(SHELL/name).read_text())
        await page.add_script_tag(content=MOCK)
        await page.add_script_tag(content='window.nativeStatusFixture='+json.dumps(native_status_fixture())+';')
        await page.add_script_tag(content=NATIVE)
        await page.add_script_tag(content=EXTRA)
        await page.add_script_tag(path=str(ROOT/'integrations/pinespeak-pip.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#host'),api:()=>testApi,isActive:()=>true})")
        mic=page.locator('.pinespeak-mic')
        await mic.wait_for(state='visible')
        await mic.click(button='right')
        latest=page.get_by_role('menuitem',name='Copy latest words',exact=True)
        history=page.get_by_role('menuitem',name='Capture history',exact=True)
        left,right=await latest.bounding_box(),await history.bounding_box()
        assert right['x']>=left['x']+left['width'] and abs(right['y']-left['y'])<4,(left,right)
        assert await page.get_by_role('menuitem',name='Record to clipboard',exact=True).count()==1
        for width,height in ((490,426),(320,400)):
            await page.set_viewport_size({'width':width,'height':height})
            await page.keyboard.press('Escape')
            await mic.click(button='right')
            menu=await page.get_by_role('menu',name='PineSpeak microphone',exact=True).bounding_box()
            assert menu['x']>=0 and menu['y']>=0 and menu['x']+menu['width']<=width+1 and menu['y']+menu['height']<=height+1,(width,height,menu)
            await page.screenshot(path=str(ROOT/'runtime/screenshots'/f'pinepip-copy-latest-menu-{width}x{height}.png'))
        await page.set_viewport_size({'width':490,'height':426})
        await page.keyboard.press('Escape')
        await mic.click(button='right')
        await latest.click()
        assert 'Transcribing' in await page.locator('.pinespeak-live-state').inner_text()
        assert await page.locator('.pinespeak-latest-action').is_disabled()
        await page.evaluate("PineSpeak.runMenuAction('copy-latest')")
        assert await page.evaluate('latestFixture.posts')==1
        assert await page.evaluate('latestFixture.copies.length')==0
        await page.evaluate("latestFixture.state='ready'")
        await page.wait_for_function('latestFixture.copies.length===1')
        assert await page.evaluate('latestFixture.copies[0]===latestFixture.full')
        assert 'Latest words copied' in await page.locator('.pinespeak-live-state').inner_text()
        checks.append('Right-side History icon is separate; latest extraction copies exact full result once after processing')

        # Device absence and an ongoing device recording wait; no old library entry is copied.
        await page.evaluate("latestFixture.state='waiting_for_device';emitNative({enabled:true,mode:'button',state:'listening',live_speak_enabled:true,live_speak_active:true})")
        await latest.click()
        assert 'Waiting for your Clip' in await page.locator('.pinespeak-live-state').inner_text()
        await page.evaluate("latestFixture.state='waiting_for_idle'")
        await page.wait_for_function("document.querySelector('.pinespeak-live-state').textContent.includes('Finish recording')")
        assert await page.evaluate('latestFixture.copies.length')==1
        await page.get_by_role('menuitem',name='Cancel latest copy',exact=True).click()
        await page.evaluate("latestFixture.state='ready'")
        await page.wait_for_timeout(1100)
        assert await page.evaluate('latestFixture.copies.length')==1
        checks.append('Away/recording wait states remain usable and Cancel prevents later clipboard overwrite')

        # Dismiss before POST readiness and before a poll response both revoke local copy intent.
        await page.evaluate("latestFixture.holdPost=true")
        await latest.click()
        await page.keyboard.press('Escape')
        await page.evaluate("latestFixture.releasePost();latestFixture.holdPost=false")
        await page.wait_for_timeout(50)
        assert await page.evaluate('latestFixture.copies.length')==1
        await mic.click(button='right')
        await page.evaluate("latestFixture.state='transcribing';latestFixture.holdPoll=true")
        await latest.click()
        await page.wait_for_function("typeof latestFixture.releasePoll==='function'")
        await page.get_by_role('menuitem',name='Cancel latest copy',exact=True).click()
        await page.evaluate("latestFixture.releasePoll();latestFixture.holdPoll=false")
        await page.wait_for_timeout(50)
        assert await page.evaluate('latestFixture.copies.length')==1
        await page.evaluate("latestFixture.state='error'")
        await latest.click()
        assert await page.locator('.pinespeak-live-state').inner_text()=='The Clip clock cannot identify the newest recording safely. Choose the recording in History.'
        assert await page.evaluate('latestFixture.copies.length')==1
        checks.append('Dismissed in-flight POST/poll and failed latest audio never copy an older or late transcript')

        await page.evaluate("latestFixture.state='transcribing'")
        await latest.click()
        await page.evaluate("latestFixture.state='ready';latestFixture.mismatch=true")
        await page.wait_for_function("document.querySelector('.pinespeak-live-state').textContent.includes('different extraction request')")
        assert await page.evaluate('latestFixture.copies.length')==1
        await page.evaluate("latestFixture.mismatch=false")
        checks.append('Human-readable ambiguous-clock guidance replaces machine reason codes; mismatched extraction IDs never reach clipboard')

        # A late native clipboard refusal must not trigger a browser write after cancellation.
        await page.evaluate("""()=>{
            latestFixture.state='ready';latestFixture.browserCopies=[];
            latestFixture.originalCopy=testApi.copyText;
            Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>latestFixture.browserCopies.push(text)}});
            testApi.copyText=async text=>new Promise(resolve=>{latestFixture.releaseClipboard=()=>resolve(false);});
        }""")
        await latest.click()
        await page.wait_for_function("typeof latestFixture.releaseClipboard==='function'")
        await page.get_by_role('menuitem',name='Cancel latest copy',exact=True).click()
        await page.evaluate("latestFixture.releaseClipboard();testApi.copyText=latestFixture.originalCopy")
        await page.wait_for_timeout(50)
        assert await page.evaluate('latestFixture.browserCopies.length')==0
        checks.append('Cancel during native clipboard refusal blocks any later browser fallback write')

        await history.click()
        panel=page.get_by_role('dialog',name='Capture history',exact=True)
        await panel.wait_for()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===30")
        assert await page.locator('.pinespeak-capture-row').first.locator('button').is_disabled()
        assert '<img src=x' in await page.locator('.pinespeak-capture-title').nth(1).inner_text()
        assert await panel.locator('img').count()==0
        assert 'Partial capture' in await page.locator('.pinespeak-capture-meta').nth(2).inner_text()
        await page.locator('.pinespeak-capture-copy').nth(1).click()
        assert await page.evaluate("latestFixture.copies.at(-1)===latestFixture.full+'\\nExact selected ID: capture:c1'")
        assert 'Copied' in await page.locator('.pinespeak-capture-notice').inner_text()
        await page.get_by_role('button',name='Next captures',exact=True).click()
        await page.wait_for_function("document.querySelector('.pinespeak-capture-row').dataset.id==='recording:r30'")
        assert '31\u201360 of 65' in await panel.inner_text()
        await page.get_by_role('button',name='Next captures',exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===5")
        assert await page.get_by_role('button',name='Next captures',exact=True).is_disabled()
        await page.get_by_role('textbox',name='Search capture history',exact=True).fill('Literal title')
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===1")
        assert '1\u20131 of 1' in await panel.inner_text()
        checks.append('All capture types paginate/search with literal previews; pending disabled and partial text copyable from full authoritative detail')

        # Closing while detail is loading must not deliver it to the clipboard later.
        await page.evaluate("latestFixture.holdDetail=true")
        before=await page.evaluate('latestFixture.copies.length')
        await page.locator('.pinespeak-capture-copy').click()
        await page.get_by_role('button',name='Close capture history',exact=True).click()
        await page.evaluate("latestFixture.releaseDetail();latestFixture.holdDetail=false")
        await page.wait_for_timeout(50)
        assert await page.evaluate('latestFixture.copies.length')==before
        assert not await page.evaluate("nativeCalls.filter(x=>x.method==='blocked').at(-1).blocked")
        checks.append('History dismissal revokes pending detail copy and releases the UI blocker')

        await page.evaluate("""()=>{
            PineSpeak.runMenuAction('capture-history');
            delete latestFixture.releaseClipboard;
            testApi.copyText=async text=>new Promise(resolve=>{latestFixture.releaseClipboard=()=>resolve(false);});
        }""")
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===30")
        await page.locator('.pinespeak-capture-copy').nth(1).click()
        await page.wait_for_function("typeof latestFixture.releaseClipboard==='function'")
        await page.get_by_role('button',name='Close capture history',exact=True).click()
        await page.evaluate("latestFixture.releaseClipboard();testApi.copyText=latestFixture.originalCopy")
        await page.wait_for_timeout(50)
        assert await page.evaluate('latestFixture.browserCopies.length')==0
        checks.append('Closing history during clipboard refusal also blocks browser fallback')

        await page.evaluate("latestFixture.historyError=true;PineSpeak.runMenuAction('capture-history')")
        await page.wait_for_function("document.querySelector('.pinespeak-capture-notice').textContent.includes('Could not load')")
        await page.evaluate("latestFixture.historyError=false")
        await page.get_by_role('button',name='Refresh capture history',exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===30")
        for width,height in ((320,400),(490,426),(900,660)):
            await page.set_viewport_size({'width':width,'height':height})
            bounds=await panel.bounding_box()
            assert bounds['x']>=0 and bounds['y']>=0 and bounds['x']+bounds['width']<=width+1 and bounds['y']+bounds['height']<=height+1,(width,height,bounds)
            viewport=await page.locator('.pinespeak-capture-list').bounding_box()
            assert viewport['height']>80,(width,height,viewport)
            await page.mouse.move(viewport['x']+viewport['width']/2,viewport['y']+viewport['height']/2)
            await page.mouse.wheel(0,450)
            await page.wait_for_timeout(100)
            assert await page.locator('.pinespeak-capture-list').evaluate('(el)=>el.scrollTop')>0
            assert await panel.evaluate('(el)=>el.scrollWidth<=el.clientWidth+1')
            await page.screenshot(path=str(ROOT/'runtime/screenshots'/f'pinepip-capture-history-{width}x{height}.png'))
        checks.append('History error/retry and ordinary wheel scrolling remain usable at 320x400, 490x426, and 900x660')
        await page.evaluate("PineSpeak.runMenuAction('library')")
        await page.get_by_role('button',name='Close PineSpeak',exact=True).wait_for()
        assert await page.get_by_role('dialog',name='Capture history',exact=True).count()==0
        assert await page.get_by_role('dialog').count()==1
        await page.get_by_role('button',name='Close PineSpeak',exact=True).click()
        checks.append('Saved-recording manager navigation closes the compact history panel')
        assert await page.evaluate("nativeCalls.filter(x=>['quick','live'].includes(x.method)).length")==0
        assert await page.evaluate('testState.action.length')==0
        await page.evaluate('PineSpeak.dispose()')
        assert not errors,errors
        report={'status':'passed','checks':checks,'browser_errors':errors,'real_capture_or_clipboard':False}
        (ROOT/'docs/pinepip-latest-copy-results.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report))
        await browser.close()

if __name__=='__main__':
    asyncio.run(run())
