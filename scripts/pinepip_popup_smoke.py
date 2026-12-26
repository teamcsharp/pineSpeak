"""Behavior checks for the PinePiP voice popup against an in-memory bridge."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[1]
BROWSER=Path('/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell')

MOCK=r"""
window.testState = {
 connected:true, service:true, copied:null, manual:false, action:[],
 entries:[
  {id:'r1',session_id:'000000000001',text:'First transcript',duration:65,audio_available:true},
  {id:'r2',session_id:'000000000002',text:'Preserved legacy text',duration:25,verification_error:'Source mismatch',audio_available:false}
 ],
 jobs:[], deliveryStatus:'pending', active:true, localDraft:null
};
window.PineSpeakConversationDraft={setDraft:async text=>{testState.localDraft=text;}};
window.testApi={
 get:async path=>{
   const p=new URL(path,'http://test');
   if(p.pathname.endsWith('/status'))return {service_connected:testState.service,items:[{id:'Clip_B1FB',connected:testState.connected,status:{state:testState.recordState||'IDLE',battery:75}}]};
   if(p.pathname.endsWith('/entries')){
     const q=(p.searchParams.get('q')||'').toLowerCase();
     const items=testState.entries.filter(e=>e.text.toLowerCase().includes(q));
     return {items,total:items.length};
   }
   if(p.pathname.endsWith('/sessions'))return {items:[{id:'000000000003',state:'discovered'}],total:1};
   if(p.pathname.endsWith('/jobs'))return {items:testState.jobs,total:testState.jobs.length};
   if(p.pathname.endsWith('/destinations')){
     const offset=Number(p.searchParams.get('offset')||0);
     return {items:Array.from({length:Math.min(500,501-offset)},(_,i)=>({id:'agent-'+(offset+i+1),name:offset+i===0?'Coding session':'Session '+(offset+i+1),kind:'agent',available:false})),total:501};
   }
   if(p.pathname.endsWith('/deliveries/delivery-1'))return {id:'delivery-1',status:testState.deliveryStatus};
   throw new Error('Unexpected GET '+path);
 },
 post:async(path,body)=>{
   testState.action.push({path,body});
   if(path.endsWith('/deliveries'))return {id:'delivery-1',status:'pending'};
   return {id:'job-1',state:'queued'};
 },
 copyText:async text=>{
   if(testState.manual)return false;
   testState.copied=text;return true;
 }
};
"""

async def run():
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=str(BROWSER),headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':900,'height':660})
        errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        await page.set_content('<html><head></head><body style="margin:0"><div id="host" style="display:flex"><span id="dot">●</span><span>SPARK</span></div></body></html>')
        await page.add_script_tag(content=MOCK)
        await page.add_script_tag(path=str(ROOT/'integrations/pinespeak-pip.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#host'),api:()=>testApi,isActive:()=>testState.active})")
        await page.wait_for_function("getComputedStyle(document.querySelector('.pinespeak-mic')).visibility === 'visible'")
        assert await page.evaluate("document.querySelector('#host').firstElementChild.className")=='pinespeak-mic-slot'
        await page.get_by_role('button',name='Open PineSpeak recordings').click()
        editor=page.get_by_role('textbox',name='Transcript to copy')
        await page.wait_for_function("document.querySelector('.pinespeak-text')?.value==='First transcript'")
        await editor.fill('My edited words')
        await page.evaluate("testState.entries[0].text='New machine transcript'; PineSpeak.refresh()")
        assert await editor.input_value()=='My edited words'
        await page.get_by_role('button',name='Copy text',exact=True).click()
        assert await page.evaluate('testState.copied')=='My edited words'
        await page.get_by_role('button',name='Transcribe',exact=True).click()
        assert await page.evaluate("testState.action.at(-1).path")=='/api/pinespeak/jobs/transcribe'
        assert await page.evaluate("testState.action.at(-1).body.recording_id")=='r1'
        await page.get_by_role('button',name='Start recording',exact=True).click()
        assert await page.evaluate("testState.action.at(-1).path")=='/api/pinespeak/devices/Clip_B1FB/record/start'
        await page.evaluate("testState.recordState='RECORDING'; PineSpeak.refresh()")
        await page.get_by_role('button',name='Stop recording',exact=True).click()
        assert await page.evaluate("testState.action.slice(-2).map(x=>x.path)") == ['/api/pinespeak/devices/Clip_B1FB/record/stop','/api/pinespeak/sync']
        await page.evaluate("testState.recordState='IDLE'; PineSpeak.refresh()")
        await page.locator('.pinespeak-item[data-recording-id="r2"]').click()
        assert await page.get_by_role('button',name='Transcribe',exact=True).is_disabled()
        assert await page.locator('.pinespeak-warning').is_visible()
        await page.get_by_role('button',name='Copy text',exact=True).click()
        assert await page.evaluate('testState.copied')=='Preserved legacy text'
        await page.locator('.pinespeak-item[data-recording-id="r1"]').click()
        assert await editor.input_value()=='My edited words'
        assert await page.get_by_label('Destination session').locator('option').count()==503
        await page.get_by_label('Destination session').select_option('agent-1')
        await page.get_by_role('button',name='Send to session',exact=True).click()
        assert await page.evaluate("testState.action.at(-1).body.text")=='My edited words'
        assert await page.evaluate("testState.action.at(-1).body.destination_id")=='agent-1'
        assert 'waiting' in await page.locator('.pinespeak-detail > .pinespeak-job').nth(1).inner_text()
        await page.evaluate("testState.deliveryStatus='acknowledged'; PineSpeak.refresh()")
        assert 'acknowledged' in await page.locator('.pinespeak-detail > .pinespeak-job').nth(1).inner_text()
        await page.evaluate("testState.connected=false; PineSpeak.refresh()")
        assert await page.locator('.pinespeak-mic').evaluate("(e)=>getComputedStyle(e).visibility")=='visible'
        assert await page.get_by_role('button',name='Start recording',exact=True).is_disabled()
        assert await editor.input_value()=='My edited words'
        assert await page.locator('.pinespeak-presence').inner_text()=='Clip is away. Saved transcripts still work. PineSpeak reconnects and syncs when it returns.'
        await page.evaluate("testState.manual=true; Object.defineProperty(navigator,'clipboard',{configurable:true,value:undefined})")
        await page.get_by_role('button',name='Copy text',exact=True).click()
        assert await editor.evaluate('(e)=>e.selectionEnd-e.selectionStart')==len('My edited words')
        await page.get_by_role('tab',name='On Clip',exact=False).click()
        await page.get_by_role('button',name='Recording 3',exact=False).click()
        await page.get_by_role('button',name='Sync this recording',exact=True).click()
        assert await page.evaluate("testState.action.at(-1).path")=='/api/pinespeak/sessions/000000000003/sync'
        await page.get_by_role('tab',name='Library',exact=False).click()
        await page.locator('.pinespeak-item[data-recording-id="r1"]').click()
        await page.get_by_label('Destination session').select_option('local:pinebox-conversation')
        await page.get_by_role('button',name='Send to session',exact=True).click()
        assert await page.evaluate('testState.localDraft')=='My edited words'
        assert await page.locator('.pinespeak-popup').count()==0
        await page.evaluate('PineSpeak.open()')
        await page.wait_for_selector('.pinespeak-popup')
        assert await editor.input_value()=='My edited words'
        # A clean draft must follow the latest server transcript after switching.
        await editor.fill('New machine transcript')
        await page.locator('.pinespeak-item[data-recording-id="r2"]').click()
        await page.evaluate("testState.entries[0].text='Latest machine transcript'; PineSpeak.refresh()")
        await page.locator('.pinespeak-item[data-recording-id="r1"]').click()
        assert await editor.input_value()=='Latest machine transcript'
        # Closing and keyboard navigation stay in the dialog.
        await page.get_by_role('button',name='Close PineSpeak',exact=True).focus()
        await page.keyboard.press('Shift+Tab')
        assert await page.evaluate("document.querySelector('.pinespeak-popup').contains(document.activeElement)")
        await page.keyboard.press('Escape')
        assert await page.locator('.pinespeak-popup').count()==0
        await page.evaluate('PineSpeak.open()')
        await page.wait_for_selector('.pinespeak-popup')
        await page.set_viewport_size({'width':320,'height':640})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        box=await page.locator('.pinespeak-popup').bounding_box()
        assert box and box['x']>=0 and box['x']+box['width']<=320
        await page.get_by_role('button',name='Copy text',exact=True).click()
        assert await editor.evaluate('(e)=>e.selectionEnd-e.selectionStart')==len('Latest machine transcript')
        await page.screenshot(path=str(ROOT/'runtime/pinepip-popup-mobile.png'))
        await page.set_viewport_size({'width':900,'height':660})
        await page.screenshot(path=str(ROOT/'runtime/pinepip-popup-desktop.png'))
        await page.evaluate("testState.entries.unshift({id:'r3',session_id:'0003',text:'Newest completed words',title:'Newest completed words - 3',audio_available:true}); PineSpeak.refresh()")
        assert await editor.input_value()=='Newest completed words'
        await editor.fill('Keep this edit')
        await page.evaluate("testState.entries.unshift({id:'r4',session_id:'0004',text:'Another finished phrase',title:'Another finished phrase - 4',audio_available:true}); PineSpeak.refresh()")
        assert await editor.input_value()=='Keep this edit'
        await page.get_by_role('button',name='New transcript ready',exact=True).click()
        assert await editor.input_value()=='Another finished phrase'
        await page.evaluate('PineSpeak.dispose()')
        assert await page.locator('.pinespeak-mic-slot').count()==0
        assert not errors,errors
        result={'status':'passed','checks':[
          'reserved microphone slot','persistent microphone and offline library',
          'draft and caret-safe refresh','flagged audio warning and transcription block',
          'native clipboard and manual fallback','explicit recording, immediate stop-sync, and transcription requests','explicit remote session sync',
          'local conversation draft without submission','agent inbox and acknowledged receipt','all destination pages selectable',
          'clean draft refresh','newest transcript auto-selection and dirty-draft notice','keyboard close/focus containment','320px and 900px layouts','dispose cleanup'],
          'browser_errors':errors}
        (ROOT/'docs/pinepip-popup-results.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result))
        await browser.close()

if __name__=='__main__':
    asyncio.run(run())
