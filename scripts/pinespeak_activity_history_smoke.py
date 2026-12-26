"""Synthetic capture-history widget coverage; never talks to services or a clipboard."""
import asyncio
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[1]
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'

async def periodic_history_checks(browser):
    """Exercise real renderer timers with a virtual clock and mocked IPC only."""
    page=await browser.new_page(viewport={'width':380,'height':430})
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    start=datetime(2026,12,26,tzinfo=timezone.utc)
    await page.clock.install(time=start)
    await page.clock.pause_at(start+timedelta(seconds=1))
    await page.add_init_script(r"""
      window.refreshFixture={calls:[],reads:0,maxReads:0,pending:[],defer:false,copies:0,inserts:0};
      window.refreshRows=Array.from({length:65},(_,i)=>({id:'capture:refresh-'+i,title:'Saved '+i,
        text:'Saved transcription '+i+' with enough words to wrap into another line.',source:'clip',
        transcript_ready:i!==0,status:i===0?'pending':'ready',saved_at:1798240000-i}));
      refreshRows[0].text='';
      window.pinespeakActivity={
        getStatus:async()=>({enabled:true,mode:'button',state:'armed',activity_visible:false}),
        onState:fn=>{window.refreshState=fn;return()=>{};},
        onHistoryState:fn=>{window.refreshOpen=fn;return()=>{};},
        openHistory:async()=>({open:true}),
        closeHistory:async()=>{
          if(refreshFixture.deferClose)await new Promise(resolve=>window.finishClose=resolve);
          refreshOpen({open:false});return {open:false};
        },
        dismissHistory:async()=>{refreshOpen({open:false});return {open:false,dismissed:true};},
        listHistory:async options=>{
          refreshFixture.calls.push(options);refreshFixture.reads++;refreshFixture.maxReads=Math.max(refreshFixture.maxReads,refreshFixture.reads);
          const reply={items:structuredClone(refreshRows.slice(options.offset,options.offset+options.limit)),total:refreshRows.length,offset:options.offset};
          try{if(refreshFixture.fail)throw Error('Synthetic disconnected History');return refreshFixture.defer?await new Promise(resolve=>refreshFixture.pending.push(value=>resolve(value||reply))):reply;}
          finally{refreshFixture.reads--;}
        },
        copyHistory:async id=>{refreshFixture.copies++;return new Promise(resolve=>window.finishCopy=()=>resolve({copied:true,id}));},
        insertHistory:async id=>{refreshFixture.inserts++;return new Promise(resolve=>window.finishInsert=()=>resolve({inserted:false,id,reason:'focus_changed'}));},
        stop:async()=>{throw Error('Refresh must never stop a capture');}
      };
    """)
    await page.goto((ROOT/'integrations/pinespeak-activity.html').as_uri())
    await page.clock.run_for(15000)
    assert await page.evaluate('refreshFixture.calls.length')==0
    await page.evaluate('refreshOpen({open:true})')
    await page.wait_for_function('refreshFixture.calls.length===1&&document.querySelectorAll(".history-row").length===30')
    await page.evaluate('window.keptRow=document.querySelector(".history-row");document.querySelector(".history-list").scrollTop=240')
    await page.clock.run_for(5001)
    assert await page.evaluate('refreshFixture.calls.length')==2
    assert await page.evaluate('keptRow===document.querySelector(".history-row")')
    assert await page.locator('.history-list').evaluate('(el)=>el.scrollTop')==240
    # A failed quiet read retries and clears only its own load-error notice on recovery.
    await page.evaluate('refreshFixture.fail=true')
    await page.clock.run_for(5001)
    assert 'Could not load capture history' in await page.locator('.history-notice').inner_text()
    await page.evaluate('refreshFixture.fail=false')
    await page.clock.run_for(5001)
    assert await page.locator('.history-notice').is_hidden()
    assert await page.evaluate('keptRow===document.querySelector(".history-row")')
    # An offline import and pending transcription become visible without any live-capture event.
    await page.evaluate("refreshRows[0]={...refreshRows[0],text:'The pending words are now ready.',transcript_ready:true,status:'ready'};refreshRows.unshift({id:'capture:offline-new',title:'Returned recording',text:'Newly imported offline words',source:'clip',transcript_ready:true,status:'ready'})")
    await page.clock.run_for(5001)
    assert await page.locator('.history-row').first.get_attribute('data-id')=='capture:offline-new'
    assert await page.locator('.history-row').nth(1).locator('.history-copy').is_enabled()
    assert await page.locator('.history-list').evaluate('(el)=>el.scrollTop')==240
    assert await page.evaluate('[refreshFixture.copies,refreshFixture.inserts]')==[0,0]
    # Refresh the selected page; unchanged rows retain their nodes even if total changes.
    await page.evaluate('document.querySelector(".history-next").click()')
    await page.wait_for_function('refreshFixture.calls.at(-1).offset===30&&!document.querySelector(".history-refresh").disabled')
    await page.evaluate('window.keptRow=document.querySelector(".history-row");document.querySelector(".history-list").scrollTop=140;refreshRows.push({...refreshRows.at(-1),id:"capture:extra"})')
    await page.clock.run_for(5001)
    assert await page.evaluate('refreshFixture.calls.at(-1).offset')==30
    assert await page.evaluate('keptRow===document.querySelector(".history-row")')
    assert await page.locator('.history-list').evaluate('(el)=>el.scrollTop')==140
    assert await page.locator('.history-range').inner_text()=='31\u201360 of 67'
    # A slow background read stays single-flight even after a completion event.
    await page.evaluate('refreshFixture.defer=true')
    await page.clock.run_for(5001)
    assert await page.evaluate('refreshFixture.reads')==1
    before=await page.evaluate('refreshFixture.calls.length')
    await page.evaluate('refreshState({enabled:true,mode:"button",state:"copied",copied:true})')
    await page.clock.run_for(15000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    assert await page.evaluate('refreshFixture.maxReads')==1
    # Copy can begin during that read; the response must not replace its card.
    await page.evaluate('window.keptRow=document.querySelector(".history-row");document.querySelector(".history-copy").click();refreshFixture.defer=false;refreshRows[30].text="Fresh words after offline processing";refreshFixture.pending.shift()({items:structuredClone(refreshRows.slice(30,60)),total:67,offset:30})')
    await page.wait_for_function('refreshFixture.reads===0')
    assert await page.evaluate('keptRow===document.querySelector(".history-row")')
    assert await page.locator('.history-notice').inner_text()=='Copying transcription\u2026'
    await page.clock.run_for(6000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    await page.evaluate('finishCopy()')
    await page.clock.run_for(1000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    assert await page.locator('.history-copy.is-copied').count()==1
    await page.clock.run_for(6000)
    assert await page.evaluate('refreshFixture.calls.length')>before
    assert 'Fresh words after offline processing' in await page.locator('.history-row').first.inner_text()
    # Insertion and close transitions defer periodic reads too.
    await page.evaluate('document.querySelector(".history-insert").click()')
    before=await page.evaluate('refreshFixture.calls.length')
    await page.clock.run_for(6000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    await page.evaluate('finishInsert();refreshFixture.deferClose=true')
    await page.evaluate('document.querySelector(".history-toggle").click()')
    await page.clock.run_for(6000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    await page.evaluate('finishClose();refreshFixture.deferClose=false')
    await page.clock.run_for(10000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    # Close/reopen while an old page30 read is pending loads page0 without overlap.
    await page.evaluate('refreshOpen({open:true})')
    await page.wait_for_function('!document.querySelector(".history-refresh").disabled')
    await page.evaluate('document.querySelector(".history-next").click()')
    await page.wait_for_function('refreshFixture.calls.at(-1).offset===30&&!document.querySelector(".history-refresh").disabled')
    await page.evaluate('refreshFixture.defer=true')
    await page.clock.run_for(5001)
    before=await page.evaluate('refreshFixture.calls.length')
    await page.evaluate('refreshOpen({open:false});refreshOpen({open:true})')
    await page.clock.run_for(6000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    await page.evaluate('refreshFixture.defer=false;refreshFixture.pending.shift()({items:[{id:"capture:stale",text:"Stale response",transcript_ready:true}],total:1,offset:0})')
    await page.clock.run_for(5001)
    assert await page.locator('[data-id="capture:stale"]').count()==0
    assert await page.evaluate('refreshFixture.calls.at(-1).offset')==0
    assert await page.locator('.history-row').first.get_attribute('data-id')=='capture:offline-new'
    assert await page.evaluate('refreshFixture.maxReads')==1
    # Unload invalidates a pending read and prevents the finally branch scheduling another.
    await page.evaluate('refreshFixture.defer=true')
    await page.clock.run_for(5001)
    before=await page.evaluate('refreshFixture.calls.length')
    await page.evaluate('window.dispatchEvent(new Event("unload"));refreshFixture.pending.shift()({items:[],total:0,offset:0})')
    await page.clock.run_for(15000)
    assert await page.evaluate('refreshFixture.calls.length')==before
    assert await page.locator('.history-row').count()==30
    assert await page.evaluate('[refreshFixture.copies,refreshFixture.inserts]')==[1,1]
    assert not errors,errors
    await page.close()
    return {'quiet_error_recovers':True,'periodic_import_refresh':True,'pending_transcript_refresh':True,'unchanged_nodes_preserved':True,
            'periodic_page_scroll_preserved':True,'single_flight_across_reopen':True,'inflight_action_response_ignored':True,
            'copy_insert_feedback_transition_deferred':True,'closed_and_unloaded_polling_stops':True}

async def copy_enable_checks(browser):
    page=await browser.new_page(viewport={'width':380,'height':430})
    errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    await page.add_init_script(r"""
      window.feedbackFixture={enables:0,stops:0,copies:[],copiedTexts:[],inserts:[],visible:true,dismisses:0};
      window.fullText='An exact synthetic transcript.\n'+('Every complete word remains available for pasting. '.repeat(90))+'\nFinal full sentence.';
      window.pinespeakActivity={
        getStatus:async()=>({enabled:false,mode:null,state:'disabled'}),
        onState:callback=>{window.feedbackState=callback;return()=>{};},
        onHistoryState:callback=>{window.feedbackOpen=callback;return()=>{};},
        openHistory:async()=>({open:true}),
        closeHistory:async()=>{feedbackOpen({open:false});return {open:false};},
        dismissHistory:async()=>{feedbackFixture.dismisses++;feedbackFixture.visible=false;feedbackOpen({open:false});return {open:false,dismissed:true};},
        listHistory:async()=>({items:[{id:'capture:full',title:'Synthetic complete transcript',text:fullText.slice(0,80),source:'live_link',saved_at:1798240000,transcript_ready:true,status:'ready'}],total:1,offset:0}),
        copyHistory:async id=>{feedbackFixture.copies.push(id);feedbackFixture.copiedTexts.push(fullText);return {copied:true,id};},
        insertHistory:async id=>{feedbackFixture.inserts.push(id);return {inserted:false,id,reason:'no_text_field'};},
        enableLiveLink:()=>{feedbackFixture.enables++;return new Promise(resolve=>window.resolveEnable=result=>resolve(result));},
        stop:async()=>{feedbackFixture.stops++;throw Error('History must not stop the watch');}
      };
      Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:()=>{throw Error('Real clipboard is forbidden')}}});
    """)
    await page.goto((ROOT/'integrations/pinespeak-activity.html').as_uri())
    await page.evaluate('feedbackOpen({open:true})')
    await page.wait_for_selector('.history-row')
    enable=page.locator('.history-enable')
    assert await enable.inner_text()=='Enable Live Link'
    assert await enable.is_enabled()
    copy=page.locator('.history-copy')
    await copy.click()
    assert await page.locator('#status').inner_text()=='Copied to clipboard'
    assert await copy.get_attribute('title')=='Copied to clipboard'
    assert await copy.get_attribute('aria-label')=='Copied to clipboard'
    assert await page.evaluate('feedbackFixture.copies')==['capture:full']
    assert await page.evaluate('feedbackFixture.copiedTexts[0]===fullText')
    assert await page.evaluate('feedbackFixture.copiedTexts[0].length')>4000
    assert await page.evaluate('feedbackFixture.inserts')==[]
    assert await page.evaluate('document.activeElement===document.body')
    await page.wait_for_timeout(1900)
    assert await page.locator('#status').inner_text()=='Stopped'
    # Explicit enabling is quiet and cancelable by either close control.
    await enable.click()
    assert await enable.inner_text()=='Enabling Live Link\u2026'
    assert await enable.is_disabled()
    await page.evaluate("document.querySelector('.history-enable').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
    assert await page.evaluate('feedbackFixture.enables')==1
    await page.locator('.history-close').click()
    await page.evaluate("resolveEnable({enabled:true,mode:'button',state:'armed',activity_visible:false})")
    assert await page.locator('.history-panel').is_hidden()
    assert await page.locator('#status').inner_text()=='Stopped'
    assert await page.evaluate('feedbackFixture.stops')==0
    await page.evaluate('feedbackFixture.visible=true;feedbackOpen({open:true})')
    await page.wait_for_selector('.history-row')
    await enable.click()
    await page.evaluate("resolveEnable({enabled:true,mode:'button',state:'armed',activity_visible:false})")
    assert await enable.inner_text()=='Live Link armed'
    assert await enable.is_disabled()
    assert await page.locator('#status').inner_text()=='Live Link armed'
    assert await page.locator('.history-panel').is_visible()
    assert await page.evaluate('feedbackFixture.stops')==0
    assert await page.evaluate('document.activeElement===document.body')
    await copy.click()
    assert await page.locator('#status').inner_text()=='Copied to clipboard'
    await page.evaluate("feedbackState({enabled:true,mode:'button',state:'armed',activity_visible:false})")
    assert await page.locator('#status').inner_text()=='Copied to clipboard'
    await page.evaluate("feedbackState({enabled:true,mode:'button',state:'listening',live_speak_active:true,activity_visible:true})")
    assert await page.locator('#status').inner_text()=='Recording on Clip'
    await page.locator('.stop').click()
    assert await page.locator('.history-panel').is_hidden()
    assert await page.evaluate('feedbackFixture.stops')==0
    assert await page.evaluate('feedbackFixture.dismisses')==2
    assert await page.evaluate('document.activeElement===document.body')
    # Fixed error text remains retryable and does not reveal IPC details.
    await page.evaluate("feedbackState({enabled:false,mode:null,state:'disabled'});feedbackOpen({open:true})")
    await page.wait_for_selector('.history-row')
    await enable.click()
    await page.evaluate("resolveEnable({enabled:false,mode:null,state:'error',reason:'SECRET_TEST_DETAIL'})")
    assert 'Could not enable Live Link' in await page.locator('.history-notice').inner_text()
    assert 'SECRET_TEST_DETAIL' not in await page.locator('body').inner_text()
    assert await enable.is_enabled()
    await page.evaluate("feedbackState({enabled:true,mode:'button',state:'armed',activity_visible:false})")
    await copy.click()
    await page.screenshot(path=str(ROOT/'runtime/screenshots/pinespeak-activity-history-copied.png'),omit_background=True)
    assert not errors,errors
    await page.close()
    return {'history_copy_lower_pill_receipt':True,'history_copy_exact_full_detail_mock':True,
            'new_capture_supersedes_copy_receipt':True,'explicit_quiet_enable_only':True,
            'late_enable_result_ignored_after_close':True,'enable_repeat_guard_and_safe_failure':True}

async def run():
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':300,'height':58},reduced_motion='reduce')
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.add_init_script(r"""
          window.fixture={openCalls:0,closeCalls:0,dismissCalls:0,windowVisible:true,listCalls:[],copyCalls:[],insertCalls:[],stopCalls:0,mode:'defer',copyDefer:true,insertDefer:true};
          window.fixtureRows=Array.from({length:67},(_,i)=>({
            id:(i%3?'capture:':'recording:')+i,
            kind:i%3?'capture':'recording',
            source:['clip','live_link','quick_clipboard'][i%3],
            title:i===3?'These are synthetic spoken words for capture 3.':i===4?'These are synthetic spoken words for capture 4.\u2026':i===1?'<img src=x onerror=alert(1)> Literal title':i===2?'Partial backyard idea':'Saved idea '+(i+1)+' about a longer project note that can wrap safely',
            text:i===0?'':i===1?'<script>literal words, never markup</script>':'These are synthetic spoken words for capture '+i+'. A longer transcription preview stays readable without overlapping the next row. More words remain on the server for exact copying.',
            saved_at:1798189440-i*3600,
            transcript_ready:i!==0,status:i===0?'pending':'ready',completion:i===2?'partial':'complete'
          }));
          window.replyHistory=(options)=>({items:fixtureRows.slice(options.offset,options.offset+options.limit),total:fixtureRows.length,limit:options.limit,offset:options.offset});
          window.pinespeakActivity={
            getStatus:async()=>({enabled:true,mode:'live',state:'listening',inserted_segments:0}),
            enableLiveLink:async()=>({enabled:true,mode:'button',state:'armed',activity_visible:false}),
            onState:callback=>{window.activityCallback=callback;return()=>{};},
            onHistoryState:callback=>{window.historyCallback=callback;return()=>{};},
            stop:async()=>{fixture.stopCalls++;return {enabled:false,state:'finished'};},
            openHistory:()=>{fixture.openCalls++;return new Promise(resolve=>{window.resolveOpen=()=>{historyCallback({open:true});resolve({open:true});};});},
            closeHistory:async()=>{fixture.closeCalls++;historyCallback({open:false});return{open:false};},
            dismissHistory:async()=>{
              fixture.dismissCalls++;
              if(fixture.dismissError)throw Error('Synthetic dismissal failure');
              if(fixture.dismissReplyDefer){fixture.windowVisible=false;historyCallback({open:false});return new Promise(resolve=>{window.resolveDismissReply=()=>resolve({open:false,dismissed:true});});}
              if(fixture.dismissDefer)return new Promise(resolve=>{window.resolveDismiss=()=>{fixture.windowVisible=false;historyCallback({open:false});resolve({open:false,dismissed:true});};});
              fixture.windowVisible=false;historyCallback({open:false});return{open:false,dismissed:true};
            },
            listHistory:async options=>{
              fixture.listCalls.push(options);
              if(fixture.mode==='error')throw Error('Synthetic offline state');
              if(fixture.mode==='empty')return {items:[],total:0,limit:30,offset:0};
              if(fixture.mode==='defer')return new Promise(resolve=>{window.resolveList=()=>resolve(replyHistory(options));});
              return replyHistory(options);
            },
            insertHistory:async id=>{
              fixture.insertCalls.push(id);
              if(fixture.insertError)throw Error('RAW_NATIVE_ERROR_SHOULD_NOT_RENDER');
              if(fixture.insertDefer)return new Promise(resolve=>{window.resolveInsert=result=>resolve({id,...result});});
              return fixture.insertResult||{inserted:true,id};
            },
            copyHistory:async id=>{
              fixture.copyCalls.push(id);
              if(fixture.copyError)throw Error('Synthetic clipboard unavailable');
              if(fixture.copyDefer)return new Promise(resolve=>{window.resolveCopy=()=>resolve({copied:true,id});});
              return {copied:true,id};
            }
          };
        """)
        await page.goto((ROOT/'integrations/pinespeak-activity.html').as_uri())
        await page.wait_for_function("document.querySelector('#status').textContent==='Listening'")
        mic=page.get_by_role('button',name='Capture history',exact=True)
        assert await mic.get_attribute('title')=='Capture history'
        assert not await page.locator('.history-panel').is_visible()
        await mic.click()
        assert await page.evaluate('fixture.openCalls')==1
        assert await mic.is_disabled()
        await page.evaluate("document.querySelector('.history-toggle').dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        assert await page.evaluate('fixture.openCalls')==1
        await page.set_viewport_size({'width':380,'height':430})
        await page.evaluate('resolveOpen()')
        await page.wait_for_function("fixture.listCalls.length===1")
        assert await page.locator('.history-notice').inner_text()=='Loading capture history\u2026'
        assert await page.evaluate('fixture.listCalls[0]')=={'limit':30,'offset':0,'q':''}
        await page.evaluate("fixture.mode='normal';resolveList()")
        await page.wait_for_function("document.querySelectorAll('.history-row').length===30")
        assert await page.locator('.history-title').inner_text()=='Clipboard history'
        assert await page.locator('.history-panel').get_attribute('aria-label')=='PineSpeak clipboard history'
        assert await page.locator('.history-row').nth(3).locator('h2').is_hidden()
        assert await page.locator('.history-row').nth(4).locator('h2').is_hidden()
        assert await page.locator('.history-row').nth(3).locator('.history-preview').is_visible()
        assert 'Clip recording' in await page.locator('.history-row').nth(3).inner_text()
        assert 'Live Link' in await page.locator('.history-row').nth(4).inner_text()
        assert 'Quick clipboard' in await page.locator('.history-row').nth(2).inner_text()
        assert await page.locator('.history-row').nth(3).locator('time').get_attribute('datetime')
        assert await page.locator('.history-range').inner_text()=='1\u201330 of 67'
        assert await page.locator('.history-row').nth(0).locator('.history-copy').is_disabled()
        assert 'Transcript pending' in await page.locator('.history-row').nth(0).inner_text()
        assert 'Partial capture' in await page.locator('.history-row').nth(2).inner_text()
        assert not await page.locator('.history-row').nth(2).locator('.history-copy').is_disabled()
        assert await page.locator('.history-row').nth(1).locator('h2').inner_text()=='<img src=x onerror=alert(1)> Literal title'
        assert await page.locator('.history-row img,.history-row script').count()==0
        assert '<script>literal words' in await page.locator('.history-row').nth(1).inner_text()
        assert await page.evaluate('document.activeElement===document.body')
        copy=page.locator('.history-row').nth(1).locator('.history-copy')
        await copy.click()
        assert await page.evaluate('fixture.copyCalls')==['capture:1']
        assert await copy.is_disabled()
        await page.evaluate("document.querySelectorAll('.history-copy')[1].dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        assert await page.evaluate('fixture.copyCalls')==['capture:1']
        await page.evaluate('resolveCopy()')
        await page.wait_for_function("document.querySelector('.history-notice').textContent==='Copied to clipboard. Paste into any app.'")
        assert await copy.get_attribute('title')=='Copied to clipboard'
        assert await page.locator('#status').inner_text()=='Copied to clipboard'
        assert await page.evaluate('document.activeElement===document.body')
        await page.wait_for_timeout(1850)
        # Card action and the copy icon are separate native buttons; only IDs cross IPC.
        assert await page.evaluate('fixture.insertCalls')==[]
        assert await page.locator('.history-row').nth(0).locator('.history-insert').is_disabled()
        assert not await page.locator('.history-row').nth(2).locator('.history-insert').is_disabled()
        assert await page.locator('button button').count()==0
        insert=page.locator('.history-row').nth(2).locator('.history-insert')
        assert 'stays on your clipboard' in await insert.get_attribute('title')
        assert 'keeps it on your clipboard' in await insert.get_attribute('aria-description')
        copied_before=await page.evaluate('fixture.copyCalls')
        await insert.click()
        assert await page.evaluate('fixture.insertCalls')==['capture:2']
        assert await insert.is_disabled()
        assert await page.locator('.history-copy').nth(1).is_disabled()
        assert await page.locator('.history-notice').inner_text()=='Inserting full transcription\u2026'
        assert await page.evaluate('document.activeElement===document.body')
        await page.evaluate("document.querySelectorAll('.history-insert')[2].dispatchEvent(new MouseEvent('click',{bubbles:true}))")
        assert await page.evaluate('fixture.insertCalls')==['capture:2']
        await page.evaluate("resolveInsert({inserted:false,reason:'focus_changed',message:'RAW_NATIVE_DETAIL_SHOULD_NOT_RENDER'})")
        await page.wait_for_function("document.querySelector('.history-notice').textContent.startsWith('Click a writable text field')")
        assert await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.copyCalls')==copied_before
        assert 'RAW_NATIVE_DETAIL_SHOULD_NOT_RENDER' not in await page.locator('body').inner_text()
        assert not await insert.is_disabled()
        # Standard Enter/Space activation works without a custom key handler.
        await insert.focus()
        await insert.press('Enter')
        assert await page.evaluate('fixture.insertCalls')==['capture:2','capture:2']
        await page.evaluate("resolveInsert({inserted:false,reason:'readonly_field'})")
        await page.wait_for_function("document.querySelector('.history-notice').textContent.startsWith('Choose a writable text field')")
        await insert.press('Space')
        assert await page.evaluate('fixture.insertCalls')==['capture:2','capture:2','capture:2']
        await page.evaluate("resolveInsert({inserted:false,reason:'partial_insert'})")
        await page.wait_for_function("document.querySelector('.history-notice').textContent.startsWith('Some words may already')")
        assert await page.evaluate('fixture.copyCalls')==copied_before
        await page.evaluate('document.activeElement.blur()')
        for code,expected in [('insertion_unconfirmed','Some words may already'),('partial','Some words may already'),('insertion_uncertain','Some words may already'),('transcript_too_long','Use the copy icon for this long transcript'),('transcript_unavailable','This transcript is unavailable'),('no_text_field','Click a writable text field'),('clipboard_changed','The clipboard changed before pasting'),('clipboard_unavailable','The clipboard is unavailable. Nothing was pasted'),('invalid_text','This transcript could not be prepared')]:
            await insert.click()
            await page.evaluate('(reason)=>resolveInsert({inserted:false,reason})',code)
            await page.wait_for_function('(expected)=>document.querySelector(".history-notice").textContent.startsWith(expected)',arg=expected)
            assert await page.locator('.history-panel').is_visible()
            assert await page.evaluate('fixture.copyCalls')==copied_before
        await page.evaluate("fixture.insertError=true")
        await insert.click()
        assert 'Could not insert' in await page.locator('.history-notice').inner_text()
        assert 'RAW_NATIVE_ERROR_SHOULD_NOT_RENDER' not in await page.locator('body').inner_text()
        await page.evaluate("fixture.insertError=false")
        await insert.click()
        await page.evaluate("resolveInsert({inserted:true,id:'capture:wrong'})")
        await page.wait_for_function("document.querySelector('.history-notice').textContent.startsWith('Could not insert')")
        assert await page.locator('.history-panel').is_visible()
        await insert.click()
        await page.evaluate("resolveInsert({inserted:true})")
        await page.wait_for_function("document.querySelector('.history-panel').hidden")
        assert await page.evaluate('fixture.closeCalls')==1
        assert await page.evaluate('fixture.copyCalls')==copied_before
        assert await page.evaluate('document.activeElement===document.body')
        await page.evaluate("historyCallback({open:true})")
        await page.wait_for_function("document.querySelectorAll('.history-row').length===30&&!document.querySelector('.history-insert').closest('.history-panel').hidden")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        output=ROOT/'runtime/screenshots'
        output.mkdir(parents=True,exist_ok=True)
        layouts=[]
        for width,height in [(380,430),(300,350),(240,280)]:
            await page.set_viewport_size({'width':width,'height':height})
            await page.evaluate("document.querySelector('.history-list').scrollTop=0")
            metrics=await page.evaluate(r"""()=>{
              const list=document.querySelector('.history-list'),panel=document.querySelector('.history-panel'),pill=document.querySelector('.activity');
              const r=e=>{const b=e.getBoundingClientRect();return{x:b.x,y:b.y,right:b.right,bottom:b.bottom,width:b.width,height:b.height}};
              const rows=Array.from(document.querySelectorAll('.history-row')).map(e=>({row:r(e),copy:r(e.querySelector('.history-copy')),content:r(e.querySelector('.history-content'))}));
              return{list:r(list),panel:r(panel),pill:r(pill),rows,scrollWidth:document.documentElement.scrollWidth,scrollHeight:document.documentElement.scrollHeight};
            }""")
            assert metrics['scrollWidth']<=width and metrics['scrollHeight']<=height,metrics
            assert metrics['panel']['x']>=0 and metrics['panel']['right']<=width,metrics
            assert metrics['panel']['bottom']<metrics['pill']['y'],metrics
            assert metrics['list']['height']>=75,metrics
            for selector in ['.history-close','.stop']:
                assert await page.locator(selector).evaluate('(e)=>{const r=e.getBoundingClientRect();return e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}'),selector
            for row in metrics['rows']:
                assert row['copy']['right']<=row['row']['right']+1,row
                assert row['content']['right']<row['copy']['x'],row
                assert row['content']['bottom']<=row['row']['bottom']+1,row
            box=metrics['list']
            await page.mouse.move(box['x']+box['width']/2,box['y']+box['height']/2)
            await page.mouse.wheel(0,480)
            await page.wait_for_timeout(120)
            assert await page.locator('.history-list').evaluate('(e)=>e.scrollTop')>0
            assert await page.evaluate('document.activeElement===document.body')
            await page.evaluate("document.querySelector('.history-list').scrollTop=0")
            await page.screenshot(path=str(output/f'pinespeak-activity-history-{width}x{height}.png'),omit_background=True)
            layouts.append({'width':width,'height':height,'list_height':round(box['height'],1),'wheel_scroll':True,'copy_right_aligned':True})
        await page.set_viewport_size({'width':380,'height':430})
        await page.get_by_role('button',name='Next captures',exact=True).click()
        await page.wait_for_function("document.querySelector('.history-range').textContent==='31\u201360 of 67'")
        assert await page.locator('.history-list').evaluate('(e)=>e.scrollTop')==0
        await page.get_by_role('button',name='Next captures',exact=True).click()
        await page.wait_for_function("document.querySelector('.history-row').dataset.id==='recording:60'")
        assert await page.locator('.history-row').count()==7
        assert await page.get_by_role('button',name='Next captures',exact=True).is_disabled()
        await page.get_by_role('button',name='Previous captures',exact=True).click()
        await page.wait_for_function("document.querySelector('.history-row').dataset.id==='recording:30'")
        await page.evaluate("document.querySelector('.history-list').scrollTop=160")
        before=await page.evaluate('fixture.listCalls.length')
        await page.evaluate("activityCallback({enabled:true,mode:'live',state:'delivered',inserted_segments:1})")
        await page.wait_for_function('(n)=>fixture.listCalls.length>n',arg=before)
        assert await page.locator('.history-list').evaluate('(e)=>e.scrollTop')==160
        assert await page.evaluate('fixture.listCalls.at(-1).offset')==30
        await page.evaluate("fixture.copyDefer=false;fixture.copyError=true")
        await page.locator('.history-copy').first.click()
        assert 'Could not copy' in await page.locator('.history-notice').inner_text()
        await page.evaluate("fixture.copyError=false;fixture.mode='error'")
        await page.get_by_role('button',name='Refresh capture history',exact=True).click()
        assert 'Could not load' in await page.locator('.history-notice').inner_text()
        assert await page.locator('.history-row').count()==30
        await page.evaluate("fixture.mode='empty'")
        await page.get_by_role('button',name='Refresh capture history',exact=True).click()
        assert 'No previous captures yet' in await page.locator('.history-empty').inner_text()
        assert await page.locator('.history-range').inner_text()=='No captures'
        await page.evaluate("activityCallback({enabled:false,mode:'live',state:'disabled',inserted_segments:1});activityCallback({enabled:true,mode:'live',state:'listening',inserted_segments:1,history_warning:'RAW_SECRET_ERROR_SHOULD_NOT_RENDER'})")
        assert await page.locator('#status').inner_text()=='Listening'
        assert await page.locator('#description').inner_text()=='History not saved'
        assert await page.locator('#description').is_visible()
        assert await page.locator('.history-save-warning').is_visible()
        assert await page.locator('.stop').get_attribute('aria-label')=='Close PineSpeak window'
        assert not await page.locator('.stop').is_disabled()
        assert 'RAW_SECRET_ERROR_SHOULD_NOT_RENDER' not in await page.locator('body').inner_text()
        assert 'RAW_SECRET_ERROR_SHOULD_NOT_RENDER' not in await page.locator('.activity').get_attribute('title')
        assert await mic.get_attribute('title')=='Capture history. History not saved. Copy the current text to keep it.'
        assert await page.evaluate('document.activeElement===document.body')
        await page.evaluate("activityCallback({enabled:true,mode:'live',state:'transcribing',inserted_segments:1,history_warning:'failure'})")
        assert await page.locator('#status').inner_text()=='Transcribing'
        assert await page.locator('#description').inner_text()=='History not saved'
        assert not await page.locator('.stop').is_disabled()
        await page.evaluate("activityCallback({enabled:false,mode:'clipboard',state:'copied',copied:true,history_warning:'failure'})")
        assert await page.locator('#status').inner_text()=='Copied to clipboard'
        assert await page.locator('.stop').get_attribute('aria-label')=='Close PineSpeak window'
        await page.evaluate("activityCallback({enabled:true,mode:'live',state:'listening',history_warning:null})")
        assert not await page.locator('.history-save-warning').is_visible()
        assert await mic.get_attribute('title')=='Capture history'
        assert await page.locator('#description').inner_text()=='Dictating to the focused text field'
        await page.evaluate("fixture.mode='defer'")
        await page.get_by_role('button',name='Refresh capture history',exact=True).click()
        await page.locator('.history-close').click()
        assert not await page.locator('.history-panel').is_visible()
        await page.evaluate('resolveList()')
        assert not await page.locator('.history-panel').is_visible()
        await page.set_viewport_size({'width':300,'height':58})
        assert await mic.get_attribute('aria-expanded')=='false'
        assert await page.evaluate('document.activeElement===document.body')
        assert await page.evaluate('fixture.stopCalls')==0
        assert await page.evaluate('fixture.closeCalls')==1
        assert await page.evaluate('fixture.dismissCalls')==1
        assert not await page.evaluate('fixture.windowVisible')
        # Hardware/native opens this same panel through its existing state event.
        # It does not invoke renderer open/capture or imply consent to copy.
        before=await page.evaluate('fixture.listCalls.length')
        copied_before=await page.evaluate('fixture.copyCalls')
        opens_before=await page.evaluate('fixture.openCalls')
        await page.set_viewport_size({'width':380,'height':430})
        await page.evaluate("fixture.mode='normal';activityCallback({enabled:true,mode:'button',state:'armed',activity_visible:false});historyCallback({open:true})")
        await page.wait_for_function('(n)=>fixture.listCalls.length===n+1',arg=before)
        assert await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.listCalls.at(-1).offset')==0
        assert await page.evaluate('fixture.copyCalls')==copied_before
        assert await page.evaluate('fixture.openCalls')==opens_before
        assert await page.evaluate('document.activeElement===document.body')
        await page.evaluate('historyCallback({open:true})')
        assert await page.evaluate('fixture.listCalls.length')==before+1
        assert not await page.locator('.stop').is_disabled()
        assert await page.locator('.stop').get_attribute('aria-label')=='Close PineSpeak window'
        await page.locator('.history-close').click()
        assert not await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.stopCalls')==0
        assert await page.evaluate('fixture.copyCalls')==copied_before
        # Both X controls dismiss the entire native widget without calling stop.
        await page.evaluate("fixture.windowVisible=true;historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        assert 'Live Link' in await page.locator('.stop').get_attribute('title')
        stop_box=await page.locator('.stop').bounding_box()
        assert stop_box
        before_dismiss=await page.evaluate('fixture.dismissCalls')
        await page.mouse.click(stop_box['x']+stop_box['width']/2,stop_box['y']+stop_box['height']/2)
        assert await page.evaluate('fixture.dismissCalls')==before_dismiss+1
        assert not await page.evaluate('fixture.windowVisible')
        assert not await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.stopCalls')==0
        assert await page.locator('#status').inner_text()=='Live Link armed'
        assert await page.evaluate('document.activeElement===document.body')
        # Failed dismissal stays retryable and cannot accidentally disarm.
        await page.evaluate("fixture.windowVisible=true;fixture.dismissError=true;historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        await page.locator('.history-close').click()
        assert 'Could not close PineSpeak' in await page.locator('.history-notice').inner_text()
        assert await page.locator('.history-panel').is_visible()
        assert not await page.locator('.history-close').is_disabled()
        assert not await page.locator('.stop').is_disabled()
        assert await page.evaluate('fixture.stopCalls')==0
        await page.evaluate("fixture.dismissError=false;fixture.dismissDefer=true")
        await page.locator('.history-insert').nth(1).click()
        await page.locator('.history-close').click()
        assert await page.locator('.history-close').is_disabled()
        assert await page.locator('.stop').is_disabled()
        normal_closes=await page.evaluate('fixture.closeCalls')
        await page.evaluate("resolveInsert({inserted:true})")
        assert await page.evaluate('fixture.closeCalls')==normal_closes
        await page.evaluate("resolveDismiss();fixture.dismissDefer=false")
        assert not await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.stopCalls')==0
        # A closed panel ignores an insertion receipt that arrives late.
        await page.evaluate("historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        await page.locator('.history-insert').nth(1).click()
        await page.locator('.history-close').click()
        await page.evaluate("fixture.windowVisible=true;historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        normal_closes=await page.evaluate('fixture.closeCalls')
        await page.evaluate("resolveInsert({inserted:true})")
        assert await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.closeCalls')==normal_closes
        assert await page.locator('.history-notice').inner_text()==''
        assert await page.evaluate('fixture.copyCalls')==copied_before
        await page.locator('.history-close').click()
        # The other X also revokes a pending copy receipt before a later reopen.
        await page.evaluate("fixture.copyDefer=true;fixture.windowVisible=true;historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        await page.locator('.history-copy').nth(1).click()
        await page.locator('.stop').click()
        assert not await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.stopCalls')==0
        await page.evaluate("fixture.windowVisible=true;historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        await page.evaluate('resolveCopy()')
        assert await page.locator('.history-panel').is_visible()
        assert await page.locator('.history-notice').inner_text()==''
        assert await page.locator('.history-copy.is-copied').count()==0
        await page.locator('.history-close').click()
        # A newer native/hardware open wins over a delayed earlier dismissal reply.
        await page.evaluate("fixture.windowVisible=true;fixture.dismissReplyDefer=true;historyCallback({open:true})")
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        await page.locator('.history-close').click()
        assert not await page.locator('.history-panel').is_visible()
        before=await page.evaluate('fixture.listCalls.length')
        await page.evaluate("fixture.windowVisible=true;historyCallback({open:true})")
        await page.wait_for_function('(n)=>fixture.listCalls.length===n+1',arg=before)
        await page.wait_for_function("!document.querySelector('.history-refresh').disabled")
        assert await page.locator('.history-panel').is_visible()
        assert not await page.locator('.stop').is_disabled()
        await page.evaluate("resolveDismissReply();fixture.dismissReplyDefer=false")
        assert await page.locator('.history-panel').is_visible()
        assert await page.evaluate('fixture.windowVisible')
        assert await page.evaluate('fixture.stopCalls')==0
        assert not await page.locator('.history-close').is_disabled()
        await page.locator('.history-close').click()
        # An older preload can still copy; it cannot silently fall back to another action.
        legacy=await browser.new_page(viewport={'width':300,'height':350})
        await legacy.add_init_script(r"""
          window.pinespeakActivity={
            getStatus:async()=>({enabled:false,state:'disabled'}),
            onHistoryState:callback=>{window.legacyOpen=callback;return()=>{};},
            openHistory:async()=>({open:true}),closeHistory:async()=>({open:false}),
            listHistory:async()=>({items:[{id:'capture:legacy',title:'Legacy capture',text:'Literal words',source:'live_link',transcript_ready:true}],total:1,offset:0}),
            copyHistory:async()=>{window.legacyCopies=(window.legacyCopies||0)+1;return{copied:true};}
          };
        """)
        await legacy.goto((ROOT/'integrations/pinespeak-activity.html').as_uri())
        await legacy.evaluate("legacyOpen({open:true})")
        await legacy.wait_for_selector('.history-row')
        assert await legacy.locator('.history-insert').is_disabled()
        assert 'Update and rebuild PineBox' in await legacy.locator('.history-insert').get_attribute('title')
        assert not await legacy.locator('.history-copy').is_disabled()
        await legacy.locator('.history-copy').click()
        assert await legacy.evaluate('legacyCopies')==1
        await legacy.close()
        assert not errors,errors
        refresh_results=await periodic_history_checks(browser)
        report={'status':'passed','mock_only':True,'clipboard_by_id_only':True,'insertion_by_id_only':True,'card_and_copy_separate':True,'insert_keyboard_enter_space':True,'insert_errors_stay_open':True,'partial_and_unconfirmed_no_retry':True,'long_transcript_copy_guidance':True,'clipboard_paste_disclosure':True,'clipboard_failure_guidance':True,'insert_success_closes':True,'both_x_dismiss_window':True,'dismiss_preserves_armed_watch':True,'close_hitboxes_clear':True,'dismiss_failure_retryable':True,'pending_receipt_cannot_close_reopened_history':True,'pending_copy_receipt_ignored_after_dismiss':True,'native_reopen_wins_over_late_dismiss':True,'legacy_preload_copy_preserved':True,'no_focus_theft':True,'repeat_guards':True,'pagination':True,'literal_text':True,'pending_and_partial_states':True,'completion_refresh_preserves_scroll':True,'error_and_empty_states':True,'late_response_ignored':True,'existing_stop_untouched':True,'save_warning_nonfatal_and_sanitized':True,'native_open_while_quiet':True,'no_implicit_copy':True,'distinct_cards_and_deduplicated_titles':True,'viewports':layouts,'browser_errors':errors}
        report.update(refresh_results)
        report.update(await copy_enable_checks(browser))
        (ROOT/'docs/pinespeak-activity-history-results.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report))
        await browser.close()

if __name__=='__main__':
    asyncio.run(run())
