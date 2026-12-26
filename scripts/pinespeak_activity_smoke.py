"""Render the non-focus activity widget using only mock native status."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[1]
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'

async def run():
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':300,'height':58},reduced_motion='reduce')
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.add_init_script("""
          window.activityState={supported:true,enabled:true,mode:'live',state:'listening',inserted_segments:0};
          window.stopCalls=0;window.stopResolvers=[];
          window.pinespeakActivity={
            getStatus:async()=>activityState,
            onState:callback=>{window.activityCallback=callback;return ()=>{};},
            stop:()=>{stopCalls++;return new Promise(resolve=>{window.finishCapture=resolve;window.stopResolvers.push(resolve);});}
          };
        """)
        await page.goto((ROOT/'integrations/pinespeak-activity.html').as_uri())
        await page.wait_for_function("document.querySelector('#status').textContent==='Listening'")
        assert await page.evaluate("document.activeElement===document.body")
        assert await page.locator('.wave i').first.evaluate("(e)=>getComputedStyle(e).animationName")=='none'
        output=ROOT/'runtime/screenshots'
        output.mkdir(parents=True,exist_ok=True)
        await page.screenshot(path=str(output/'pinespeak-activity-listening.png'),omit_background=True)
        states=[
          ({'enabled':True,'mode':'clipboard','state':'transcribing'},'Transcribing'),
          ({'enabled':False,'mode':'clipboard','state':'copied','copied':True},'Copied to clipboard'),
          ({'enabled':True,'mode':'live','state':'waiting_for_text_field','queued_chars':20},'Choose a text field'),
          ({'enabled':True,'mode':'live','state':'listening','inserted_segments':1},'Text inserted'),
          ({'enabled':False,'mode':None,'state':'error','reason':'Clip disconnected'},'Voice capture issue')
        ]
        for state,label in states:
            await page.evaluate("s=>activityCallback(s)",state)
            assert await page.locator('#status').inner_text()==label
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight")
            assert await page.evaluate("document.activeElement===document.body")
        await page.screenshot(path=str(output/'pinespeak-activity-error.png'),omit_background=True)
        # Actionable reasons/progress must be visible without opening a tooltip.
        for state,field in [('error','reason'),('unavailable','reason'),('reconnecting','progress')]:
            reason='<img src=x onerror=alert(1)> Connection lost.\n'+'Please bring the Clip closer. '*18
            expected=' '.join(reason.split())[:240]
            value={'enabled':True,'mode':'live','state':state,field:reason}
            await page.evaluate("s=>activityCallback(s)",value)
            assert await page.locator('#description').text_content()==expected
            assert await page.locator('#description').is_visible()
            assert await page.locator('.activity img').count()==0
            geometry=await page.evaluate("""()=>{
                const description=document.querySelector('#description'),status=document.querySelector('#status'),stop=document.querySelector('.stop');
                const d=description.getBoundingClientRect(),s=status.getBoundingClientRect(),x=stop.getBoundingClientRect();
                return {titleBottom:s.bottom,detailTop:d.top,detailBottom:d.bottom,detailRight:d.right,stopLeft:x.left,ellipsis:getComputedStyle(description).textOverflow};
            }""")
            assert geometry['titleBottom']<=geometry['detailTop']+1,geometry
            assert geometry['detailBottom']<=54 and geometry['detailRight']<geometry['stopLeft'],geometry
            assert geometry['ellipsis']=='ellipsis'
            assert await page.evaluate("document.activeElement===document.body")
        await page.evaluate("activityCallback({enabled:true,mode:'button',state:'reconnecting',progress:'Clip disconnected; reconnecting automatically',reason:'connection_lost'})")
        assert await page.locator('#status').inner_text()=='Reconnecting to Clip'
        assert await page.locator('#description').inner_text()=='Clip disconnected; reconnecting automatically'
        await page.evaluate("activityCallback({enabled:true,finishing:true,mode:'live',state:'reconnecting',progress:'Reconnecting to finish your phrase'})")
        assert await page.locator('#status').inner_text()=='Reconnecting to Clip'
        assert await page.locator('#description').inner_text()=='Reconnecting to finish your phrase'
        await page.screenshot(path=str(output/'pinespeak-activity-reconnecting.png'),omit_background=True)
        await page.evaluate("activityCallback({enabled:false,mode:null,state:'error',reason:'Clip is busy. Finish the current recording and try again.',history_warning:'internal save error'})")
        assert await page.locator('#description').inner_text()=='Clip is busy. Finish the current recording and try again.'
        assert await page.locator('.activity').get_attribute('data-history-warning')=='true'
        await page.screenshot(path=str(output/'pinespeak-activity-visible-error.png'),omit_background=True)
        focus_states=[
          ('text_editability_unknown','Field not verified','App has not confirmed it is writable'),
          ('readonly_field','Field is read-only','Choose a writable text box'),
          ('unsupported_text_control','Text field not exposed','Click directly inside the editor'),
          ('password_field','Password field blocked','Choose a regular text box'),
          ('pinebox_ui_active','Close PineSpeak popup','Then click the target text box')
        ]
        for code,label,hint in focus_states:
            await page.evaluate("s=>activityCallback(s)",{'enabled':True,'mode':'live','state':'waiting_for_text_field','focus_code':code,'focus_reason':hint,'queued_chars':20})
            assert await page.locator('#status').inner_text()==label
            assert await page.locator('#description').inner_text()==hint
            assert await page.locator('#description').is_visible()
            assert await page.evaluate("document.activeElement===document.body")
            assert 'Copy held words' in await page.locator('.activity').get_attribute('aria-label')
            assert await page.locator('#description').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
        await page.evaluate("activityCallback({enabled:true,mode:'live',state:'waiting_for_text_field',focus_code:'text_editability_unknown',queued_chars:0})")
        await page.screenshot(path=str(output/'pinespeak-activity-field-hint.png'),omit_background=True)
        stop=page.locator('.stop')
        await page.evaluate("activityCallback({enabled:true,mode:'live',state:'listening',inserted_segments:1})")
        assert await stop.get_attribute('title')=='Stop recording and transcribe'
        assert await stop.get_attribute('aria-label')=='Stop recording and transcribe'
        await stop.click()
        assert await page.evaluate('stopCalls')==1
        assert await page.locator('#status').inner_text()=='Transcribing'
        assert await stop.is_disabled()
        assert await stop.get_attribute('title')=='Finishing transcription'
        assert await stop.get_attribute('aria-label')=='Finishing transcription'
        await page.evaluate("document.querySelector('.stop').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        assert await page.evaluate('stopCalls')==1
        await page.evaluate("activityCallback({enabled:true,finishing:true,mode:'live',state:'listening',inserted_segments:1})")
        assert await page.locator('#status').inner_text()=='Transcribing'
        assert not await stop.is_disabled()
        assert await stop.get_attribute('aria-label')=='Stop processing'
        assert await page.evaluate("document.activeElement===document.body")
        await page.screenshot(path=str(output/'pinespeak-activity-finishing.png'),omit_background=True)
        await page.evaluate("activityCallback({enabled:true,finishing:true,mode:'live',state:'unavailable',reason:'Clip disconnected'})")
        assert await page.locator('#status').inner_text()=='Clip unavailable'
        assert not await stop.is_disabled()
        await page.evaluate("finishCapture({enabled:false,finishing:false,mode:'live',state:'delivered',inserted_segments:2})")
        await page.wait_for_function("document.querySelector('#status').textContent==='Text inserted'")
        assert not await stop.is_disabled()
        assert await stop.get_attribute('title')=='Stop operation'
        assert await page.evaluate("document.activeElement===document.body")
        await page.screenshot(path=str(output/'pinespeak-activity-finished.png'),omit_background=True)
        terminal_states=[
          ({'enabled':False,'finishing':False,'mode':'live','state':'finished'},'Recording finished'),
          ({'enabled':False,'finishing':False,'mode':'live','state':'waiting_for_text_field','focus_code':'not_focused','queued_chars':20},'Words ready to copy'),
          ({'enabled':False,'finishing':False,'mode':None,'state':'disabled'},'Stopped')
        ]
        for state,label in terminal_states:
            await page.evaluate("s=>activityCallback(s)",state)
            assert await page.locator('#status').inner_text()==label
            assert not await stop.is_disabled()
            assert await stop.get_attribute('aria-label')==('Stop operation and clear held words' if state.get('queued_chars') else 'Stop operation')
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight")
            assert await page.evaluate("document.activeElement===document.body")
        await page.evaluate("activityCallback({enabled:true,finishing:false,mode:'clipboard',state:'transcribing'})")
        assert not await stop.is_disabled()
        await stop.click()
        assert await stop.is_disabled()
        assert await page.evaluate('stopCalls')==2
        await page.evaluate("finishCapture({enabled:false,finishing:false,mode:null,state:'disabled',copied:false})")
        await page.wait_for_function("document.querySelector('#status').textContent==='Stopped'")
        assert not await stop.is_disabled()
        assert await page.evaluate("document.activeElement===document.body")
        ready={'supported':True,'enabled':True,'finishing':False,'live_speak_enabled':True,'live_speak_active':False,'mode':'button','state':'ready'}
        await page.evaluate("s=>activityCallback(s)",ready)
        assert await page.locator('#status').inner_text()=='Live Link armed'
        assert await page.locator('#description').inner_text()=='Press the Clip button when ready'
        assert await page.locator('#description').is_visible()
        assert await page.locator('#mode').text_content()=='PineSpeak / Live Link'
        assert await page.get_by_role('button').count()==2
        assert await page.locator('.capture').count()==0
        assert await stop.get_attribute('aria-label')=='Turn off Live Link'
        assert 'does not stop a recording on the Clip' in await stop.get_attribute('title')
        assert 'only turns off the computer link' in await stop.get_attribute('aria-description')
        assert await page.locator('#description').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
        assert await page.evaluate("document.activeElement===document.body")
        await page.screenshot(path=str(output/'pinespeak-activity-livespeak-ready.png'),omit_background=True)
        physical_states=[
          ({**ready,'live_speak_active':True,'state':'listening'},'Recording on Clip','Press again or pause to transcribe'),
          ({**ready,'live_speak_active':True,'state':'transcribing'},'Transcribing','Syncing and transcribing your clip'),
          ({**ready,'state':'delivered','inserted_segments':1},'Text inserted','Ready for the next Clip recording'),
          ({**ready,'live_speak_active':True,'state':'listening','inserted_segments':1},'Recording on Clip','Press again or pause to transcribe'),
          (ready,'Live Link armed','Press the Clip button when ready'),
          ({**ready,'state':'waiting_for_text_field','focus_code':'not_focused'},'Choose a text field','Click inside the text box'),
          ({**ready,'state':'waiting_for_text_field','focus_code':'not_focused','queued_chars':20},'Words ready to copy','Use Copy held words in the mic menu'),
          ({**ready,'state':'unavailable','reason':'Clip disconnected'},'Clip unavailable','Clip disconnected'),
        ]
        for value,label,hint in physical_states:
            await page.evaluate("s=>activityCallback(s)",value)
            assert await page.locator('#status').inner_text()==label
            assert await page.locator('#description').inner_text()==hint
            assert await page.locator('#description').is_visible()
            assert await page.locator('#description').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
            assert not await stop.is_disabled()
            assert await stop.get_attribute('aria-label')=='Turn off Live Link'
            assert await page.evaluate("document.activeElement===document.body")
            assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight")
            if value['state'] in ['listening','transcribing','delivered']:
                await page.screenshot(path=str(output/('pinespeak-activity-livespeak-'+value['state']+'.png')),omit_background=True)
        waiting={**ready,'state':'waiting','progress':'Waiting for Clip','reason':'Still armed; reconnects automatically.'}
        await page.evaluate("s=>activityCallback(s)",waiting)
        assert await page.locator('#status').inner_text()=='Waiting for Clip'
        assert await page.locator('#description').inner_text()=='Still armed; reconnects automatically.'
        assert await page.locator('#description').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
        assert await page.locator('.icon .alert').evaluate('(e)=>getComputedStyle(e).display')=='none'
        assert await page.locator('.wave').evaluate('(e)=>getComputedStyle(e).opacity')=='0'
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight")
        await page.screenshot(path=str(output/'pinespeak-activity-roaming-waiting.png'),omit_background=True)
        earlier={**ready,'state':'finished','progress':'Earlier recording saved','reason':'Newer words kept. Open History for this clip.'}
        await page.evaluate("s=>activityCallback(s)",earlier)
        assert await page.locator('#status').inner_text()=='Earlier recording saved'
        assert await page.locator('#description').inner_text()=='Newer words kept. Open History for this clip.'
        assert await page.locator('#description').is_visible()
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth && document.documentElement.scrollHeight<=innerHeight")
        assert await page.locator('#description').evaluate('(e)=>e.scrollWidth<=e.clientWidth')
        await page.screenshot(path=str(output/'pinespeak-activity-earlier-saved.png'),omit_background=True)
        recording={**ready,'live_speak_active':True,'state':'listening'}
        await page.evaluate("s=>activityCallback(s)",recording)
        await stop.click()
        assert await page.evaluate('stopCalls')==3
        assert await page.locator('#status').inner_text()=='Recording on Clip'
        assert await stop.is_disabled()
        assert await stop.get_attribute('aria-label')=='Turn off Live Link'
        await page.evaluate("document.querySelector('.stop').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        assert await page.evaluate('stopCalls')==3
        await page.evaluate("finishCapture({supported:true,enabled:false,mode:null,live_speak_enabled:false,state:'disabled'})")
        await page.wait_for_function("document.querySelector('#status').textContent==='Stopped'")
        assert not await stop.is_disabled()
        assert await stop.get_attribute('aria-description') is None
        assert await page.evaluate("document.activeElement===document.body")
        # A receipt during active RTC still finishes capture; second X can cancel before the first IPC resolves.
        await page.evaluate("activityCallback({enabled:true,mode:'live',state:'delivered',inserted_segments:2})")
        assert await stop.get_attribute('aria-label')=='Stop recording and transcribe'
        await stop.click()
        assert await page.evaluate('stopCalls')==4
        await page.evaluate("activityCallback({enabled:true,finishing:true,mode:'live',state:'transcribing',inserted_segments:2})")
        assert not await stop.is_disabled()
        assert await stop.get_attribute('title')=='Stop processing'
        await stop.click()
        assert await page.evaluate('stopCalls')==5
        assert await stop.is_disabled()
        await page.evaluate("stopResolvers[4]({enabled:false,finishing:false,mode:null,state:'disabled',queued_chars:0})")
        await page.wait_for_function("document.querySelector('#status').textContent==='Stopped'")
        await page.evaluate("stopResolvers[3]({enabled:false,finishing:false,mode:'live',state:'delivered',inserted_segments:3})")
        await page.wait_for_timeout(20)
        assert await page.locator('#status').inner_text()=='Stopped'
        assert await page.evaluate("document.activeElement===document.body")
        # Held words and receipts are explicit end-operation actions, even with a stale enabled flag.
        for enabled,state,queued in [(False,'waiting_for_text_field',20),(True,'waiting_for_text_field',20),(False,'copied',0)]:
            await page.evaluate("s=>activityCallback(s)",{'enabled':enabled,'finishing':False,'mode':'live','state':state,'queued_chars':queued,'focus_code':'not_focused','copied':state=='copied'})
            assert not await stop.is_disabled()
            assert await stop.get_attribute('aria-label')==('Stop operation and clear held words' if queued else 'Stop operation')
            before=await page.evaluate('stopCalls')
            await stop.click()
            assert await page.evaluate('stopCalls')==before+1
            await page.evaluate("finishCapture({enabled:false,finishing:false,mode:null,state:'disabled',queued_chars:0})")
            await page.wait_for_function("document.querySelector('#status').textContent==='Stopped'")
            assert not await stop.is_disabled()
            assert await page.evaluate("document.activeElement===document.body")
        assert not errors,errors
        report={'status':'passed','size':[300,58],'states':['ready','listening','transcribing','copied','waiting_for_text_field','delivered','finished','error','unavailable','disabled'],'reduced_motion':True,'does_not_focus_controls':True,'native_stop_only':True,'live_speak_physical_button_states':True,'live_speak_disarm_does_not_finish_recording':True,'live_speak_no_capture_control':True,'finish_click_processing_receipt':True,'finish_blocks_duplicate_initial_clicks':True,'finishing_can_be_cancelled_while_prior_ipc_pending':True,'late_finish_response_ignored':True,'active_receipt_x_still_finishes_capture':True,'held_and_receipt_x_ends_operation':True,'finish_keeps_errors_visible':True,'visible_error_reason_and_reconnect_progress':True,'long_reason_literal_and_nonoverlapping':True,'stop_tooltip':'Stop recording and transcribe','focus_hints':[item[0] for item in focus_states],'browser_errors':errors}
        (ROOT/'docs/pinespeak-activity-results.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report))
        await browser.close()

if __name__=='__main__':
    asyncio.run(run())
