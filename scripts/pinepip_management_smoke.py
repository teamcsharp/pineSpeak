"""Synthetic library-management and silence-setting checks; never contacts hardware."""
import asyncio
import json
import re
from pathlib import Path
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[1]
SHELL=Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer')
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'

MOCK=r"""
window.fixture={
 records:[
  {id:'r1',session_id:'00000000000001',text:'A saved first voice note',duration:14,audio_available:true},
  {id:'r2',session_id:'00000000000002',text:'Second saved voice note',duration:8,audio_available:true},
  {id:'r9',session_id:'00000000000009',text:'Outside the current page',audio_available:true,outside:true}
 ],
 sessions:[{id:'00000000000001',state:'synced'}],
 posts:[],exports:[],bytes:[],played:0,revoked:[],downloaded:[],nativeCalls:[],
 copied:null,saveFailure:false,saveGate:null,byteGate:null,exportCancel:false,
 state:{supported:true,button_supported:true,activity_visible:false,quick_supported:true,enabled:false,state:'disabled',silence_seconds:1.5}
};
HTMLMediaElement.prototype.play=async function(){fixture.played++;};
HTMLMediaElement.prototype.pause=function(){};
const originalRevoke=URL.revokeObjectURL.bind(URL);
URL.revokeObjectURL=url=>{fixture.revoked.push(url);originalRevoke(url);};
HTMLAnchorElement.prototype.click=function(){if(this.download)fixture.downloaded.push({name:this.download,url:this.href});};
window.fixtureApi={
 get:async path=>{
   const u=new URL(path,'http://fixture'), route=u.pathname;
   if(route.endsWith('/status'))return {service_connected:true,items:[{id:'Clip_B1FB',connected:true,status:{state:'IDLE',battery:77}}]};
   if(route.endsWith('/entries')){
     const trash=u.searchParams.get('trash')==='only';
     const items=fixture.records.filter(r=>!r.outside&&!!r.trashed===trash);
     const start=Number(u.searchParams.get('offset')||0),count=Number(u.searchParams.get('limit')||100);
     return {items:items.slice(start,start+count),total:items.length};
   }
   if(/\/entries\/[^/]+$/.test(route)){
     const id=decodeURIComponent(route.split('/').pop()),record=fixture.records.find(r=>r.id===id&&!r.trashed);
     if(!record)throw Error('Recording not found');return {...record};
   }
   if(route.endsWith('/sessions'))return {items:fixture.sessions,total:fixture.sessions.length};
   if(route.endsWith('/jobs')||route.endsWith('/destinations'))return {items:[],total:0};
   if(route.endsWith('/content')){fixture.bytes.push({type:'web',path});return {data:btoa('synthetic audio fixture'),mime:'audio/ogg',filename:'fixture.ogg'};}
   throw Error('Unexpected GET '+path);
 },
 post:async(path,body)=>{
   fixture.posts.push({path,body});
   if(path.endsWith('/transcript')){
     if(fixture.saveGate)await new Promise(resolve=>fixture.releaseSave=resolve);
     if(fixture.saveFailure)throw Error('Synthetic save failure');
     const record=fixture.records.find(r=>r.id===path.split('/').at(-2));
     record.edited_text=body.edited_text;return {...record};
   }
   if(/\/(trash|restore)$/.test(path)){
     const record=fixture.records.find(r=>r.id===path.split('/').at(-2));record.trashed=path.endsWith('/trash');
     return {...record};
   }
   if(path.endsWith('/delete')){
     if(body.confirm!==true||body.session_id!==path.split('/').at(-2))throw Error('Invalid confirmation');
     fixture.sessions=fixture.sessions.filter(r=>r.id!==body.session_id);return {deleted:true,local_copy_kept:true};
   }
   return {id:'job-fixture',state:'queued'};
 },
 copyText:async text=>{fixture.copied=text;return true;},
 pinespeakRecordingBytes:async id=>{
   fixture.bytes.push({type:'native',id});
   if(fixture.byteGate)await new Promise(resolve=>fixture.releaseBytes=resolve);
   return {data:btoa('synthetic audio fixture'),mime:'audio/ogg',filename:'fixture.ogg'};
 },
 pinespeakExport:async args=>{fixture.exports.push(args);return fixture.exportCancel?{saved:false,cancelled:true}:{saved:true};},
 pinespeakLiveStatus:async()=>({...fixture.state}),
 pinespeakLiveSetUiBlocked:async()=>({...fixture.state}),
 pinespeakLiveSetSilence:async seconds=>{
   fixture.nativeCalls.push({name:'silence',seconds});
   if(fixture.silenceGate)await new Promise(resolve=>fixture.releaseSilence=resolve);
   if(fixture.silenceFailure)throw Error('Wait until capture has finished starting.');
   fixture.state.silence_seconds=seconds;return {...fixture.state};
 },
 pinespeakLiveSetEnabled:async value=>{fixture.nativeCalls.push({name:'live',value,silence_seconds:fixture.state.silence_seconds});fixture.state.enabled=value;return {...fixture.state};},
 pinespeakQuickCapture:async()=>{fixture.nativeCalls.push({name:'quick',silence_seconds:fixture.state.silence_seconds});return {...fixture.state};},
 onPinespeakLiveState:callback=>{fixture.emit=callback;return ()=>{};}
};
"""

async def run():
    html=(SHELL/'index.html').read_text()
    names=re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>',html)
    checks=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':900,'height':620})
        await page.route('http://pinespeak-fixture.test/**',lambda route:route.fulfill(status=200,content_type='text/html',body='<html></html>'))
        await page.goto('http://pinespeak-fixture.test/')
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.set_content('<html><head></head><body class="pine-pip"><div id="pinePipWidgets"><div id="fixture-host"></div></div></body></html>')
        for name in names:
            if (SHELL/name).is_file(): await page.add_style_tag(content=(SHELL/name).read_text())
        await page.add_script_tag(content=MOCK)
        await page.add_script_tag(path=str(ROOT/'integrations/pinespeak-pip.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#fixture-host'),api:()=>fixtureApi,isActive:()=>true})")
        await page.evaluate("PineSpeak.runMenuAction({action:'copy-entry',recordingId:'r9'})")
        editor=page.get_by_role('textbox',name='Transcript to copy')
        assert await page.evaluate('fixture.copied')=='Outside the current page'
        assert await editor.input_value()=='Outside the current page'
        await page.evaluate("fixture.copied=null; PineSpeak.open({tab:'library',recordingId:'r1',action:'copy-entry'})")
        await page.wait_for_function("fixture.copied==='A saved first voice note'")
        assert await page.evaluate('fixture.bytes.length')==0
        checks.append('public menu router selects off-page entry; opening never loads audio')

        await editor.fill('Edited words to save')
        await page.get_by_role('button',name='Save edits',exact=True).click()
        await page.wait_for_function("fixture.records[0].edited_text==='Edited words to save'")
        assert await page.get_by_role('button',name='Save edits',exact=True).is_disabled()
        assert await page.evaluate('fixture.posts.at(-1).path')=='/api/pinespeak/entries/r1/transcript'
        await page.evaluate('fixture.saveGate=true')
        await editor.fill('First pending save')
        await page.get_by_role('button',name='Save edits',exact=True).click()
        await page.wait_for_function('!!fixture.releaseSave')
        await editor.fill('New edit while saving')
        await page.evaluate('fixture.saveGate=false;fixture.releaseSave()')
        await page.wait_for_function("fixture.records[0].edited_text==='First pending save'")
        assert await editor.input_value()=='New edit while saving'
        await page.evaluate('fixture.saveFailure=true')
        await page.get_by_role('button',name='Save edits',exact=True).click()
        await page.wait_for_function("document.querySelector('.pinespeak-notice').textContent.includes('local draft is preserved')")
        assert await editor.input_value()=='New edit while saving'
        await page.evaluate('fixture.saveFailure=false')
        checks.append('portable Save edits preserves new input and failed-save drafts')

        await page.locator('.pinespeak-management summary').click()
        await page.get_by_role('button',name='Play audio',exact=True).click()
        await page.wait_for_function('fixture.played===1')
        url=await page.locator('.pinespeak-audio').get_attribute('src')
        assert url.startswith('blob:')
        await page.locator('.pinespeak-item[data-recording-id="r2"]').click()
        assert url in await page.evaluate('fixture.revoked')
        await page.evaluate('fixture.byteGate=true')
        await page.get_by_role('button',name='Play audio',exact=True).click()
        await page.wait_for_function('!!fixture.releaseBytes')
        await page.locator('.pinespeak-item[data-recording-id="r1"]').click()
        await page.evaluate('fixture.byteGate=false;fixture.releaseBytes()')
        await page.wait_for_timeout(40)
        assert await page.locator('.pinespeak-audio').is_hidden()
        assert await page.evaluate('fixture.played')==1
        checks.append('audio is explicit, revokes on selection, ignores stale async loads')

        await page.get_by_role('button',name='Export text',exact=True).click()
        export=await page.evaluate('fixture.exports.at(-1)')
        assert export['format']=='text' and export['text']=='New edit while saving' and export['filename'].endswith('.txt')
        await page.get_by_role('button',name='Export audio',exact=True).click()
        assert await page.evaluate('fixture.exports.at(-1).format')=='audio'
        await page.evaluate('fixture.exportCancel=true')
        await page.get_by_role('button',name='Export audio',exact=True).click()
        assert await page.evaluate('fixture.downloaded.length')==0
        await page.evaluate('fixture.exportCancel=false')
        checks.append('native export uses displayed text; save cancellation never falls back')

        before=await page.evaluate('fixture.posts.length')
        await page.get_by_role('button',name='Move to Trash',exact=True).click()
        assert await page.evaluate('fixture.posts.length')==before
        assert 'Clip copy is unchanged' in await page.locator('.pinespeak-confirm').inner_text()
        await page.get_by_role('button',name='Cancel',exact=True).click()
        assert await page.evaluate('fixture.posts.length')==before
        await page.get_by_role('button',name='Move to Trash',exact=True).click()
        await page.get_by_role('button',name='Confirm move to Trash',exact=True).click()
        await page.wait_for_function('fixture.records[0].trashed===true')
        await page.wait_for_function("!document.querySelector('.pinespeak-item[data-recording-id=\"r1\"]')")
        await page.get_by_role('tab',name='Trash',exact=False).click()
        await page.wait_for_function("document.querySelector('.pinespeak-item[data-recording-id=\"r1\"]')")
        await page.locator('.pinespeak-item[data-recording-id="r1"]').click()
        assert await editor.evaluate('(e)=>e.readOnly')
        assert await page.get_by_role('button',name='Export audio',exact=True).count()==0
        await page.locator('.pinespeak-management').evaluate('(e)=>e.open=true')
        await page.get_by_role('button',name='Restore recording',exact=True).click()
        await page.wait_for_function('fixture.records[0].trashed===false')
        checks.append('Trash confirmation is scoped and cancellable; restore retains drafts')

        await page.evaluate("PineSpeak.runMenuAction({action:'clip'})")
        await page.wait_for_selector('.pinespeak-item[data-recording-id="00000000000001"]')
        await page.locator('.pinespeak-management').evaluate('(e)=>e.open=true')
        await page.get_by_role('button',name='Delete from Clip',exact=True).click()
        assert 'Library are kept' in await page.locator('.pinespeak-confirm').inner_text()
        before=await page.evaluate('fixture.posts.length')
        await page.get_by_role('button',name='Cancel',exact=True).click()
        assert await page.evaluate('fixture.posts.length')==before
        await page.get_by_role('button',name='Delete from Clip',exact=True).click()
        await page.get_by_role('button',name='Delete Clip copy',exact=True).click()
        await page.wait_for_function('fixture.sessions.length===0')
        request=await page.evaluate('fixture.posts.at(-1)')
        assert request['path']=='/api/pinespeak/devices/Clip_B1FB/sessions/00000000000001/delete'
        assert request['body']=={'confirm':True,'session_id':'00000000000001'}
        assert await page.evaluate('fixture.records[0].trashed') is False
        checks.append('explicit Clip delete confirms device scope and keeps saved Library copy')

        await page.evaluate("""()=>{
          delete fixtureApi.pinespeakExport;
          fixtureApi.keepClip=async value=>{fixture.androidAudio=value;return JSON.stringify({ok:true,where:'downloads'});};
          fixtureApi.saveText=async value=>{fixture.androidText=value;return {ok:true,where:'downloads'};};
        }""")
        await page.evaluate("PineSpeak.runMenuAction({action:'export-audio',recordingId:'r1'})")
        assert await page.evaluate('fixture.androidAudio.route')=='/api/pinespeak/recordings/r1/audio'
        assert await page.evaluate('fixture.androidAudio.id')=='r1'
        await page.evaluate("PineSpeak.runMenuAction({action:'export-text',recordingId:'r1'})")
        assert await page.evaluate('fixture.androidText.text')=='New edit while saving'
        assert await page.evaluate("fixture.androidText.name.endsWith('.txt')")
        await page.evaluate('delete fixtureApi.keepClip;delete fixtureApi.saveText;delete fixtureApi.pinespeakRecordingBytes')
        await page.evaluate("PineSpeak.runMenuAction({action:'export-audio',recordingId:'r1'})")
        assert await page.evaluate('fixture.bytes.at(-1).type')=='web'
        assert await page.evaluate("fixture.downloaded.at(-1).name.endsWith('.ogg')")
        await page.evaluate("PineSpeak.runMenuAction({action:'export-text',recordingId:'r1'})")
        assert await page.evaluate("fixture.downloaded.at(-1).name.endsWith('.txt')")
        checks.append('Android authenticated Downloads adapters and browser Blob fallback')

        for width,height in [(490,426),(320,400)]:
            await page.set_viewport_size({'width':width,'height':height})
            await page.locator('.pinespeak-management').evaluate('(e)=>e.open=true')
            await page.get_by_role('button',name='Move to Trash',exact=True).click()
            await page.get_by_role('button',name='Cancel',exact=True).click()
            assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            box=await page.locator('.pinespeak-popup').bounding_box()
            assert box['y']>=0 and box['y']+box['height']<=height+1
            await page.evaluate("document.querySelector('.pinespeak-detail').scrollTop=0;document.querySelector('.pinespeak-body').scrollTop=0")
            await page.screenshot(path=str(ROOT/'runtime/screenshots'/f'pinepip-management-{width}x{height}.png'))
        checks.append('expanded tools and scoped confirmation usable at490px and320px')
        # A narrow, short window must scroll its popup/body to the editor and tools.
        # A screenshot of the first library row alone is not proof of reachability.
        await editor.click()
        reachable=await editor.evaluate('''(e)=>{
          const b=e.getBoundingClientRect(),pane=document.querySelector('.pinespeak-popup').getBoundingClientRect();
          const top=Math.max(b.top,pane.top),bottom=Math.min(b.bottom,pane.bottom);
          const x=b.left+b.width/2,y=(top+bottom)/2;
          return {visible:bottom-top,hit:document.elementFromPoint(x,y)===e,
            scrolled:[...document.querySelectorAll('.pinespeak-popup,.pinespeak-body,.pinespeak-detail')].reduce((total,node)=>total+node.scrollTop,0)};
        }''')
        assert reachable['visible']>=30 and reachable['hit'] and reachable['scrolled']>0,reachable
        assert await editor.input_value()=='New edit while saving'
        await page.screenshot(path=str(ROOT/'runtime/screenshots/pinepip-management-editor-320x400.png'))
        await page.get_by_role('button',name='Export text',exact=True).click()
        assert await page.evaluate("fixture.downloaded.at(-1).name.endsWith('.txt')")
        checks.append('320x400 popup/body scroll reaches editable transcript and export tools')

        await page.evaluate('PineSpeak.close()')
        await page.locator('.pinespeak-mic').click(button='right')
        slider=page.get_by_role('slider',name='Silence delay in seconds')
        assert await slider.input_value()=='1.5'
        silence_help=await page.locator('.pinespeak-silence').inner_text()
        assert 'Silence before transcription' in silence_help
        assert 'Live Link and quick capture' in silence_help
        assert 'approximate (about 0.2 s updates)' in silence_help
        assert await slider.get_attribute('min')=='0.02' and await slider.get_attribute('max')=='4'
        await slider.evaluate("(e)=>{e.value='0.02';e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));}")
        await page.wait_for_function('fixture.state.silence_seconds===0.02')
        await page.evaluate('fixture.silenceGate=true')
        await slider.evaluate("(e)=>{e.value='4';e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));}")
        await page.wait_for_function('!!fixture.releaseSilence')
        assert await slider.input_value()=='4'
        await page.evaluate('fixture.silenceGate=false;fixture.releaseSilence()')
        await page.wait_for_function('fixture.state.silence_seconds===4')
        await slider.focus()
        await page.keyboard.press('ArrowLeft')
        await page.wait_for_function('fixture.state.silence_seconds===3.98')
        assert all(call['name']=='silence' for call in await page.evaluate('fixture.nativeCalls'))
        await page.evaluate('fixture.silenceFailure=true')
        await slider.evaluate("(e)=>{e.value='2';e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}));}")
        await page.wait_for_function("document.querySelector('.pinespeak-live-state').textContent.includes('Wait until')")
        assert await slider.input_value()=='3.98'
        assert await page.evaluate('fixture.state.enabled') is False
        assert await page.evaluate("localStorage.getItem('pinespeak.silence_seconds')")=='3.98'
        await page.screenshot(path=str(ROOT/'runtime/screenshots/pinepip-silence-menu-320.png'))
        checks.append('silence slider covers inclusive bounds, keyboard, debounce and errors without capture')
        await page.evaluate('fixture.silenceFailure=false')
        await slider.evaluate("(e)=>{e.value='1.5';e.dispatchEvent(new Event('input',{bubbles:true}));}")
        await page.get_by_role('menuitem',name='Record to clipboard',exact=True).click()
        await page.wait_for_function("fixture.nativeCalls.at(-1).name==='quick'")
        assert await page.evaluate('fixture.nativeCalls.at(-1).silence_seconds')==1.5
        assert await page.evaluate('fixture.nativeCalls.at(-2)')=={'name':'silence','seconds':1.5}
        await page.locator('.pinespeak-mic').click(button='right')
        await slider.evaluate("(e)=>{e.value='2.22';e.dispatchEvent(new Event('input',{bubbles:true}));}")
        await page.get_by_role('menuitemcheckbox',name='Live Link',exact=True).click()
        await page.wait_for_function("fixture.nativeCalls.at(-1).name==='live'")
        assert await page.evaluate('fixture.nativeCalls.at(-1).silence_seconds')==2.22
        assert await page.evaluate('fixture.nativeCalls.at(-2)')=={'name':'silence','seconds':2.22}
        checks.append('Quick capture and quiet Live Link arming preserve the shared pending silence delay')
        await page.evaluate('PineSpeak.dispose()')
        assert not errors,errors
        await browser.close()
    result={'status':'passed','checks':checks,'browser_errors':errors}
    (ROOT/'docs/pinepip-management-results.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))

if __name__=='__main__':
    asyncio.run(run())
