"""Test microphone click arbitration and native Live/quick UI contracts with no real capture."""
import asyncio
import json
import re
import subprocess
from pathlib import Path
from playwright.async_api import async_playwright
from pinepip_popup_smoke import MOCK

ROOT=Path(__file__).resolve().parents[1]
SHELL=Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer')
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'
def native_status_fixture():
    """Obtain real IPC status after native install, stop, and renderer navigation."""
    result=subprocess.run(['node','-e',r"""
const assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {install}=require('./integrations/pinespeak-live-link.cjs');
const handlers=new Map(), calls=[];
const forbidden=kind=>()=>{calls.push(kind);throw Error('Unexpected '+kind+' in status-only fixture');};
const main=new EventEmitter();
main.isDestroyed=()=>false;
main.webContents=new EventEmitter();
main.webContents.mainFrame={};
main.webContents.send=()=>{};
const controller=install({
 ipcMain:{handle:(name,handler)=>handlers.set(name,handler)},
 getWindow:()=>main,
 get:forbidden('GET'),post:forbidden('POST'),
 native:{capability:()=>({supported:true,reason:''}),cancel:()=>{}},
 clipboard:{writeText:forbidden('clipboard')},
 app:new EventEmitter()
});
const event={sender:main.webContents,senderFrame:main.webContents.mainFrame};
const status=()=>handlers.get('pinespeak:live-status')(event);
(async()=>{
 const initial=status();
 await handlers.get('pinespeak:live-set-enabled')(event,false);
 const after_stop=status();
 main.webContents.emit('did-start-navigation',{},'test://renderer-reload',false,true);
 await Promise.resolve();
 const after_navigation_reset=status();
 assert.equal(after_navigation_reset.reason,'Pine Box reloaded; enable again to resume.');
 assert.deepEqual(calls,[]);
 console.log(JSON.stringify({initial,after_stop,after_navigation_reset}));
})().catch(error=>{console.error(error);process.exitCode=1;});
"""],cwd=ROOT,check=True,text=True,capture_output=True)
    states=json.loads(result.stdout)
    for name,status in states.items():
        assert status['mode'] is None and status['enabled'] is False,(name,status)
        assert status['button_supported'] is True,(name,status)
        assert status['activity_visible'] is False,(name,status)
    return states

NATIVE=r"""
window.nativeCalls=[];
window.nativeValue={...nativeStatusFixture.initial};
window.emitNative=value=>{nativeValue={...nativeValue,...value};if(window.nativeListener)nativeListener(nativeValue);};
Object.assign(testApi,{
 pinespeakLiveStatus:async()=>nativeValue,
 pinespeakLiveSetEnabled:async enabled=>{
   nativeCalls.push({method:'live',enabled});
   if(window.speakFailure)throw Error('Another computer is linked to Live Link.');
   emitNative({supported:true,live_speak_enabled:enabled,live_speak_active:false,finishing:false,enabled,mode:enabled?'button':null,state:enabled?'ready':'disabled',reason:'',copied:false});
   return nativeValue;
 },
 pinespeakLiveSpeakSetEnabled:async()=>{throw Error('Legacy duplicate toggle must not be called');},
 pinespeakLiveSetUiBlocked:async blocked=>{nativeCalls.push({method:'blocked',blocked});},
 onPinespeakLiveState:listener=>{window.nativeListener=listener;return ()=>{window.nativeListener=null;};},
 pinespeakQuickCapture:async()=>{
   nativeCalls.push({method:'quick'});
   const ending=nativeValue.mode==='clipboard'&&nativeValue.enabled;
   emitNative({supported:true,enabled:!ending,mode:'clipboard',state:ending?'disabled':'listening',reason:'',copied:ending});
   return nativeValue;
 },
 pinespeakQuickCancel:async()=>{
   nativeCalls.push({method:'cancel'});
   emitNative({supported:true,enabled:false,mode:null,state:'disabled',reason:'',copied:false});
   return nativeValue;
 }
});
"""

async def run():
    native_states=native_status_fixture()
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':490,'height':426})
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.set_content('<html><body class="pine-pip"><div id="pinePipWidgets"><div id="host" style="display:flex"><span id="dot">Spark</span></div></div></body></html>')
        html=(SHELL/'index.html').read_text()
        for name in re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>',html):
            if (SHELL/name).is_file(): await page.add_style_tag(content=(SHELL/name).read_text())
        await page.add_script_tag(content=MOCK)
        await page.add_script_tag(content="window.nativeStatusFixture="+json.dumps(native_states)+";")
        await page.add_script_tag(content=NATIVE)
        await page.add_script_tag(path=str(ROOT/'integrations/pinespeak-pip.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#host'),api:()=>testApi,isActive:()=>true})")
        mic=page.locator('.pinespeak-mic')
        await mic.wait_for(state='visible')
        # Real installed-native states must pass the mixed-version guard before any
        # synthetic capture status can accidentally supply missing capabilities.
        for state_name in ('initial','after_stop','after_navigation_reset'):
            if state_name!='initial':
                await page.evaluate("""name=>{
                    PineSpeak.dispose();
                    nativeValue={...nativeStatusFixture[name]};
                    PineSpeak.mount({host:document.querySelector('#host'),api:()=>testApi,isActive:()=>true});
                }""",state_name)
                await mic.wait_for(state='visible')
            await mic.click(button='right')
            toggle=page.get_by_role('menuitemcheckbox',name='Live Link',exact=True)
            await toggle.wait_for(state='visible')
            assert await toggle.get_attribute('aria-checked')=='false',state_name
            assert not await toggle.is_disabled(),state_name
            before_enable=await page.evaluate("nativeCalls.filter(x=>x.method==='live').length")
            await toggle.click()
            assert await page.evaluate("nativeCalls.filter(x=>x.method==='live').length")==before_enable+1,state_name
            assert await page.evaluate("nativeCalls.filter(x=>x.method==='live').at(-1)")=={'method':'live','enabled':True},state_name
            assert await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")==0,state_name
            assert await mic.get_attribute('data-live-enabled')=='true',state_name
            assert await page.get_by_role('menu').count()==0,state_name
            await mic.click(button='right')
            await toggle.click()
            assert await mic.get_attribute('data-live-enabled')=='false',state_name
        await mic.dblclick()
        await page.wait_for_timeout(350)
        assert await page.locator('.pinespeak-popup:not(.pinespeak-live-menu)').count()==0
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")==1
        assert await mic.get_attribute('data-quick-active')=='true'
        assert 'Listening' in await mic.get_attribute('title')
        await mic.dblclick()
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")==2
        assert 'Copied to clipboard' in await mic.get_attribute('title')
        await mic.click()
        await page.get_by_role('dialog').wait_for(state='visible')
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='blocked').at(-1).blocked")
        await page.get_by_role('button',name='Close PineSpeak',exact=True).click()
        assert not await page.evaluate("nativeCalls.filter(x=>x.method==='blocked').at(-1).blocked")
        await mic.click(button='right')
        toggle=page.get_by_role('menuitemcheckbox',name='Live Link',exact=True)
        await toggle.wait_for(state='visible')
        assert await toggle.get_attribute('aria-checked')=='false'
        await toggle.click()
        assert await mic.get_attribute('data-live-enabled')=='true'
        assert 'armed quietly' in await mic.get_attribute('title')
        assert await page.get_by_role('menu').count()==0
        await mic.click(button='right')
        assert await toggle.get_attribute('aria-checked')=='true'
        await toggle.click()
        assert await mic.get_attribute('data-live-enabled')=='false'
        await mic.dblclick()
        await mic.click(button='right')
        await page.get_by_role('menuitem',name='Cancel quick capture',exact=True).click()
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='cancel').length")==1
        assert await mic.get_attribute('data-quick-active')=='false'
        await page.keyboard.press('Escape')
        await mic.dblclick()
        await page.keyboard.press('Escape')
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='cancel').length")==2
        # The sole Live Link toggle arms a quiet physical-button watch; toolbar gestures stay unchanged.
        await mic.click(button='right')
        speak=page.get_by_role('menuitemcheckbox',name='Live Link',exact=True)
        assert await page.get_by_role('menuitemcheckbox').count()==1
        assert await page.get_by_role('menuitemcheckbox',name='liveSpeak',exact=True).count()==0
        assert 'Arms quietly' in await page.locator('.pinespeak-live-explainer').first.inner_text()
        assert 'press again or pause to transcribe' in await page.locator('.pinespeak-live-explainer').first.inner_text()
        assert 'clipboard' in await page.locator('.pinespeak-live-explainer').nth(1).inner_text()
        assert await speak.get_attribute('aria-checked')=='false'
        before_quick=await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")
        before_live=await page.evaluate("nativeCalls.filter(x=>x.method==='live').length")
        await speak.click()
        assert await mic.get_attribute('data-live-speak-enabled')=='true'
        assert 'Press the Clip button' in await mic.get_attribute('title')
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")==before_quick
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='live').length")==before_live+1
        assert await page.get_by_role('menu').count()==0
        await mic.click()
        await page.get_by_role('dialog').wait_for(state='visible')
        await page.get_by_role('button',name='Close PineSpeak',exact=True).click()
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='speak-enable').length")==0
        # Only native events represent physical recording and processing; the renderer sends no record command.
        await page.evaluate("emitNative({live_speak_active:true,state:'listening'})")
        assert 'Live Link: Recording on Clip' in await mic.get_attribute('title')
        assert await mic.get_attribute('data-live-enabled')=='true'
        await page.evaluate("emitNative({state:'transcribing'})")
        assert 'Live Link: Transcribing' in await mic.get_attribute('title')
        await mic.click(button='right')
        assert await speak.get_attribute('aria-checked')=='true'
        assert await toggle.get_attribute('aria-checked')=='true'
        assert await page.get_by_role('menuitemcheckbox').count()==1
        assert await page.get_by_role('menuitem',name='Record to clipboard',exact=True).is_disabled()
        assert await page.get_by_role('menuitem',name='Start liveSpeak',exact=True).count()==0
        await page.evaluate("emitNative({state:'copied',copied:true,live_speak_active:false})")
        assert 'Copied to clipboard' in await mic.get_attribute('title')
        await page.evaluate("emitNative({state:'ready',copied:false,live_speak_active:false})")
        assert 'armed quietly' in await mic.get_attribute('title')
        await speak.click()
        assert await mic.get_attribute('data-live-speak-enabled')=='false'
        await mic.dblclick()
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")==before_quick+1
        await page.keyboard.press('Escape')
        # Native state for this computer is authoritative; no localStorage mode silently starts a watch.
        await page.evaluate("emitNative({live_speak_enabled:true,live_speak_active:false,enabled:true,mode:'button',state:'ready'})")
        assert await mic.get_attribute('data-live-speak-enabled')=='true'
        await page.evaluate("emitNative({live_speak_enabled:false,enabled:false,mode:null,state:'disabled'})")
        assert await mic.get_attribute('data-live-speak-enabled')=='false'
        assert await mic.get_attribute('aria-label')=='Open PineSpeak recordings'
        # Exclusive-link failures remain visible without hiding the recordings library.
        await page.evaluate("window.speakFailure=true")
        await mic.click(button='right')
        await speak.click()
        assert 'Another computer is linked' in await page.locator('.pinespeak-live-state').inner_text()
        await page.keyboard.press('Escape')
        await page.evaluate("window.speakFailure=false;emitNative({supported:false,button_supported:false,live_speak_enabled:false,live_speak_active:false,enabled:false,mode:null,state:'unavailable',reason:'No native text insertion capability',copied:false})")
        await mic.click(button='right')
        assert await toggle.is_disabled()
        assert await speak.is_disabled()
        assert not await page.get_by_role('menuitem',name='Record to clipboard',exact=True).is_disabled()
        assert 'No native text insertion capability' in await page.locator('.pinespeak-live-state').inner_text()
        # Clipboard-only computers can arm physical Live Link without a text-insertion adapter.
        await page.evaluate("emitNative({supported:false,button_supported:true,enabled:false,mode:null,state:'disabled',reason:'',copied:false})")
        assert not await toggle.is_disabled()
        await toggle.click()
        assert await mic.get_attribute('data-live-enabled')=='true'
        await mic.click(button='right')
        assert await toggle.get_attribute('aria-checked')=='true'
        await toggle.click()
        # An active quick capture cannot be replaced by arming the physical watcher.
        await mic.dblclick()
        await mic.click(button='right')
        assert await toggle.is_disabled()
        await page.get_by_role('menuitem',name='Cancel quick capture',exact=True).click()
        await page.keyboard.press('Escape')
        await page.evaluate("emitNative({supported:true,button_supported:true,activity_visible:false,enabled:false,mode:null,state:'disabled'})")
        # A hot renderer on an old desktop must not invoke the old continuous-enable API.
        await page.evaluate("delete nativeValue.button_supported;delete nativeValue.activity_visible;emitNative({supported:true,enabled:false,mode:null,state:'disabled',live_speak_enabled:false})")
        await mic.click(button='right')
        before_legacy=await page.evaluate("nativeCalls.filter(x=>x.method==='live'||x.method==='quick').length")
        await toggle.click()
        assert await page.locator('.pinespeak-live-state').inner_text()=='Update and rebuild Pine to enable quiet physical-button Live Link.'
        assert await page.get_by_role('menu').count()==1
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='live'||x.method==='quick').length")==before_legacy
        await page.evaluate("PineSpeak.runMenuAction('live-toggle')")
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='live'||x.method==='quick').length")==before_legacy
        # One missing capability is still an old/mixed contract.
        await page.evaluate("emitNative({button_supported:true})")
        await toggle.click()
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='live'||x.method==='quick').length")==before_legacy
        # Disarming an existing physical watcher remains available on an older host.
        await page.evaluate("delete nativeValue.button_supported;emitNative({enabled:true,mode:'button',live_speak_enabled:true,state:'ready'})")
        await toggle.click()
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='live').at(-1)")=={'method':'live','enabled':False}
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='live'||x.method==='quick').length")==before_legacy+1
        await page.evaluate("emitNative({supported:true,button_supported:true,activity_visible:false,enabled:false,mode:null,state:'disabled'})")
        await page.set_viewport_size({'width':320,'height':400})
        await page.keyboard.press('Escape')
        await mic.click(button='right')
        box=await page.get_by_role('menu').bounding_box()
        assert box and box['x']>=0 and box['y']>=0 and box['x']+box['width']<=320 and box['y']+box['height']<=400,box
        await page.screenshot(path=str(ROOT/'runtime/screenshots/pinepip-live-menu-320.png'))
        await page.keyboard.press('Escape')
        await page.evaluate('PineSpeak.dispose()')
        assert await page.evaluate('nativeListener===null')
        assert not errors,errors
        report={'status':'passed','native_status_contract':{name:{key:value[key] for key in ('enabled','mode','button_supported','activity_visible')} for name,value in native_states.items()},'checks':['actual native initial, stopped, and navigation-reset IPC status enables the quiet physical watch','double-click never opens library','second double-click finishes quick capture','single-click opens library','native UI blocking','explicit Live checkbox reflects native state','unsupported Live does not disable clipboard mode','Escape and context cancel','native event status','context menu fits 320px','one Live Link toggle arms a quiet physical-button watcher','toolbar gestures unchanged while armed','physical recording status from native events','desktop-native mode isolation and clipboard fallback receipt','exclusive-link failure remains visible','Live Link capability and clipboard-only gates','mixed-version enable blocked before any capture call; old watcher disarm preserved','listener cleanup'],'browser_errors':errors}
        (ROOT/'docs/pinepip-native-ui-results.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report))
        await browser.close()

if __name__=='__main__':
    asyncio.run(run())
