"""Synthetic return/import and spoken-session-reference UI checks; no hardware."""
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
 connected:false,posts:[],copied:null,
 automation:{enabled:true,background:true,phase:'waiting_for_device',device_phase:'waiting_for_device',transcription_phase:'idle',pending_sync:0,pending_transcriptions:0,failed:0},
 entries:[
  {id:'r1',session_id:'00000000000001',duration:93,text:'Session garden project. We need another planter by the fence.',body_text:'We need another planter by the fence.',audio_available:true,session_reference:{label:'garden project',source:'spoken',match_status:'matched',destination_id:'d-garden',destination_name:'Garden project',kind:'agent'}},
  {id:'r2',session_id:'00000000000002',duration:34,text:'Session coding. Add a better settings screen.',audio_available:true,session_reference:{label:'coding',source:'spoken',match_status:'ambiguous'}}
 ],
 jobs:[],
 destinations:[{id:'d-garden',name:'Garden project',kind:'agent',available:false},{id:'d-code',name:'Coding',kind:'agent',available:true}]
};
window.fixtureApi={
 get:async path=>{
  const u=new URL(path,'http://fixture'),route=u.pathname;
  if(route.endsWith('/status'))return {service_connected:true,items:[{id:'Clip_B1FB',connected:fixture.connected,status:{state:'IDLE',battery:75},automation:fixture.automation}]};
  if(route.endsWith('/entries')){
   const items=u.searchParams.get('trash')==='only'?[]:fixture.entries;
   return {items,total:items.length};
  }
  if(route.endsWith('/sessions'))return {items:[],total:0};
  if(route.endsWith('/jobs'))return {items:fixture.jobs,total:fixture.jobs.length};
  if(route.endsWith('/destinations'))return {items:fixture.destinations,total:fixture.destinations.length};
  throw Error('Unexpected GET '+path);
 },
 post:async(path,body)=>{
  fixture.posts.push({path,body});
  if(path.endsWith('/session-reference')){
   if(fixture.saveGate)await new Promise(resolve=>fixture.releaseSave=resolve);
   if(fixture.saveFailure)throw Error('Synthetic save failure');
   const item=fixture.entries.find(entry=>entry.id===path.split('/').at(-2));
   const label=body.session_reference===null?'garden project':body.session_reference;
   const destination=fixture.destinations.find(target=>target.name.toLowerCase()===String(label).toLowerCase());
   item.session_reference={label,source:body.session_reference===null?'spoken':'manual',match_status:!label?'none':destination?'matched':'unmatched',...(destination?{destination_id:destination.id,destination_name:destination.name}:{})};
   return {...item};
  }
  if(path.endsWith('/deliveries'))return {id:'delivery-test',status:'pending'};
  throw Error('Unexpected mutation '+path);
 },
 copyText:async text=>{fixture.copied=text;return true;}
};
"""

async def run():
    html=(SHELL/'index.html').read_text()
    names=re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>',html)
    checks=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':900,'height':700})
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.set_content('<html><head></head><body class="pine-pip"><div id="pinePipWidgets"><div id="fixture-host"></div></div></body></html>')
        for name in names:
            if (SHELL/name).is_file(): await page.add_style_tag(content=(SHELL/name).read_text())
        await page.add_script_tag(content=MOCK)
        await page.add_script_tag(path=str(ROOT/'integrations/pinespeak-pip.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#fixture-host'),api:()=>fixtureApi,isActive:()=>true});PineSpeak.open()")
        await page.wait_for_function("document.querySelector('.pinespeak-text')?.value.startsWith('Session garden')")
        reference=page.get_by_role('textbox',name='Session reference',exact=True)
        editor=page.get_by_role('textbox',name='Transcript to copy')
        targets=page.get_by_label('Destination session')
        await page.wait_for_function("document.querySelector('.pinespeak-targets select').value==='d-garden'")
        assert await reference.input_value()=='garden project'
        assert 'Heard at the beginning' in await page.locator('.pinespeak-reference-help').inner_text()
        assert 'Session: garden project' in await page.locator('.pinespeak-item[data-recording-id="r1"]').inner_text()
        assert 'Waiting for Clip to return' in await page.locator('.pinespeak-automation').inner_text()
        assert await page.evaluate('fixture.posts.length')==0
        assert not await page.get_by_role('button',name='Send to session',exact=True).is_disabled()
        checks.append('spoken label and offline matching destination suggested without delivery')

        await targets.select_option('d-code')
        await page.evaluate('PineSpeak.refresh()')
        assert await targets.input_value()=='d-code'
        await targets.select_option('')
        await page.evaluate('PineSpeak.refresh()')
        assert await targets.input_value()==''
        await page.locator('.pinespeak-item[data-recording-id="r2"]').click()
        assert await targets.input_value()==''
        assert 'Several sessions match' in await page.locator('.pinespeak-reference-help').inner_text()
        assert await page.get_by_role('button',name='Send to session',exact=True).is_disabled()
        await page.locator('.pinespeak-item[data-recording-id="r1"]').click()
        assert await targets.input_value()==''
        checks.append('explicit destination selection or clearing survives polls; ambiguity remains unselected')

        await reference.fill('Backyard plans')
        await reference.evaluate('(e)=>e.setSelectionRange(3,8)')
        await page.evaluate('PineSpeak.refresh()')
        assert await reference.input_value()=='Backyard plans'
        assert await reference.evaluate('(e)=>[e.selectionStart,e.selectionEnd]')==[3,8]
        await page.evaluate("fixture.entries.unshift({id:'r3',session_id:'00000000000003',text:'New returned recording',audio_available:true});PineSpeak.refresh()")
        assert await reference.input_value()=='Backyard plans'
        assert await page.get_by_role('button',name='New transcript ready',exact=True).is_visible()
        await page.evaluate('fixture.saveFailure=true')
        await page.get_by_role('button',name='Save reference',exact=True).click()
        await page.wait_for_function("document.querySelector('.pinespeak-notice').textContent.includes('local change is preserved')")
        assert await reference.input_value()=='Backyard plans'
        await page.evaluate('fixture.saveFailure=false;fixture.saveGate=true')
        await page.get_by_role('button',name='Save reference',exact=True).click()
        await page.wait_for_function('!!fixture.releaseSave')
        await reference.fill('Newer reference')
        await page.evaluate('fixture.saveGate=false;fixture.releaseSave()')
        await page.wait_for_function("fixture.entries.find(e=>e.id==='r1').session_reference.label==='Backyard plans'")
        assert await reference.input_value()=='Newer reference'
        await page.get_by_role('button',name='Save reference',exact=True).click()
        await page.wait_for_function("fixture.entries.find(e=>e.id==='r1').session_reference.label==='Newer reference'")
        assert 'No connected session matches' in await page.locator('.pinespeak-reference-help').inner_text()
        assert await page.evaluate("fixture.posts.at(-1).body.session_reference")=='Newer reference'
        checks.append('reference drafts preserve caret, selection, new arrivals, failures and edits during save')

        await reference.fill('')
        await page.get_by_role('button',name='Save reference',exact=True).click()
        await page.wait_for_function("fixture.entries.find(e=>e.id==='r1').session_reference.label===''")
        assert 'Session reference cleared' in await page.locator('.pinespeak-reference-help').inner_text()
        await page.get_by_role('button',name='Use spoken reference',exact=True).click()
        await page.wait_for_function("fixture.entries.find(e=>e.id==='r1').session_reference.source==='spoken'")
        assert await targets.input_value()=='d-garden'
        assert await page.evaluate('fixture.posts.at(-1).body.session_reference') is None
        await page.get_by_role('button',name='Copy text',exact=True).click()
        assert await page.evaluate('fixture.copied')=='Session garden project. We need another planter by the fence.'
        assert await page.evaluate("fixture.posts.filter(p=>p.path.endsWith('/deliveries')).length")==0
        checks.append('clear and use-spoken controls are explicit; full words retained for copying')

        await page.evaluate("""()=>{
          fixture.connected=true;
          fixture.automation={...fixture.automation,phase:'synchronizing',device_phase:'synchronizing',transcription_phase:'transcribing',pending_sync:2,pending_transcriptions:1};
          fixture.jobs=[{recording_id:'r1',state:'transcribing'}];
          return PineSpeak.refresh();
        }""")
        text=await page.locator('.pinespeak-automation').inner_text()
        assert 'Saving recordings from Clip' in text and '2 clips to save' in text and 'Transcribing 1 saved clip' in text
        assert 'Transcribing' in await page.locator('.pinespeak-item[data-recording-id="r1"]').inner_text()
        await page.evaluate("fixture.connected=false;fixture.automation.device_phase='waiting_for_device';fixture.automation.phase='transcribing';PineSpeak.refresh()")
        text=await page.locator('.pinespeak-automation').inner_text()
        assert 'Waiting for Clip to return' in text and 'Transcribing 1 saved clip' in text
        await page.evaluate("fixture.automation.failed=1;PineSpeak.refresh()")
        assert '1 clip needs attention' in await page.locator('.pinespeak-automation').inner_text()
        assert await page.locator('.pinespeak-automation').get_attribute('data-state')=='error'
        await page.evaluate("fixture.jobs=[];fixture.automation={...fixture.automation,phase:'idle',device_phase:'idle',transcription_phase:'idle',pending_sync:0,pending_transcriptions:0,failed:0,last_transcribed:1700000000};PineSpeak.refresh()")
        assert 'Latest transcript ready' in await page.locator('.pinespeak-automation').inner_text()
        checks.append('automatic import, offline transcription, failures and ready status visible')

        for width,height in [(490,426),(900,500),(320,400)]:
            await page.set_viewport_size({'width':width,'height':height})
            await page.evaluate("document.querySelector('.pinespeak-body').scrollTop=0;document.querySelector('.pinespeak-detail').scrollTop=0;document.querySelector('.pinespeak-list').scrollTop=0")
            metrics=await page.evaluate("""()=>{
              const box=e=>{const b=e.getBoundingClientRect();return {x:b.x,y:b.y,right:b.right,bottom:b.bottom,height:b.height}};
              const rows=[...document.querySelectorAll('.pinespeak-item')].map(e=>({row:box(e),children:[...e.children].map(box)}));
              return {popup:box(document.querySelector('.pinespeak-popup')),body:box(document.querySelector('.pinespeak-body')),rows,width:document.documentElement.scrollWidth};
            }""")
            assert metrics['popup']['right']<=width+1 and metrics['popup']['bottom']<=height+1,metrics
            assert metrics['width']<=width and metrics['body']['height']>=60,metrics
            for index,item in enumerate(metrics['rows']):
                assert all(child['bottom']<=item['row']['bottom']+1 for child in item['children']),item
                if index+1<len(metrics['rows']):assert item['row']['bottom']<=metrics['rows'][index+1]['row']['y']+1
            await reference.scroll_into_view_if_needed()
            assert await reference.is_visible()
            await page.screenshot(path=str(ROOT/'runtime/screenshots'/f'pinepip-return-sync-{width}x{height}.png'))
        checks.append('reference controls and row labels fit 54 real stylesheets at 320, 490 and 900 pixels')
        assert not errors,errors
        await page.evaluate('PineSpeak.dispose()')
        await browser.close()
    result={'status':'passed','checks':checks,'stylesheets':len(names),'browser_errors':errors,'hardware_actions':0}
    (ROOT/'docs/pinepip-return-sync-results.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))

if __name__=='__main__':asyncio.run(run())
