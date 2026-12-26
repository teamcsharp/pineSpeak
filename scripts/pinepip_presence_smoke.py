"""Synthetic toolbar presence/rapid capture regression; no real hardware or clipboard."""
import asyncio
import json
import re
from pathlib import Path
from playwright.async_api import async_playwright
from pinepip_popup_smoke import MOCK
from pinepip_native_ui_smoke import NATIVE,native_status_fixture
from pinepip_latest_copy_smoke import EXTRA

ROOT=Path(__file__).resolve().parents[1]
SHELL=Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer')
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'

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
        await page.add_script_tag(content=r"""
window.presenceFixture={connected:true,state:'IDLE',busy:false,fail:false,empty:false,postFail:false};
const presenceGet=testApi.get,presencePost=testApi.post;
testApi.get=async path=>{
 if(new URL(path,'http://test').pathname==='/api/pinespeak/status'){
   if(presenceFixture.fail)throw Error('Synthetic status timeout');
   return {service_connected:true,items:presenceFixture.empty?[]:[{id:'Clip_B1FB',connected:presenceFixture.connected,busy:presenceFixture.busy,status:{state:presenceFixture.state,battery:75}}]};
 }
 return presenceGet(path);
};
testApi.post=async(path,body)=>{
 if(presenceFixture.postFail)throw Error('PineSpeak is temporarily unavailable. Try again.');
 return presencePost(path,body);
};
""")
        await page.add_script_tag(path=str(ROOT/'integrations/pinespeak-pip.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#host'),api:()=>testApi,isActive:()=>true})")
        mic=page.locator('.pinespeak-mic')
        await page.wait_for_function("document.querySelector('.pinespeak-mic').dataset.presence==='connected'")
        baseline=await mic.bounding_box()
        async def accessible(expected):
            assert await mic.is_visible()
            assert await mic.get_attribute('aria-hidden')=='false'
            assert await mic.get_attribute('tabindex')=='0'
            assert not await mic.is_disabled()
            assert await mic.get_attribute('data-presence')==expected
            bounds=await mic.bounding_box()
            assert bounds==baseline,(baseline,bounds)
            assert await mic.evaluate("(el)=>{const b=el.getBoundingClientRect();return el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));}")
        for data,expected in [
            ({'state':'RECORDING','busy':True},'recording'),
            ({'state':'IDLE','busy':True},'busy'),
            ({'state':'IDLE','busy':False,'empty':True},'away'),
            ({'empty':False,'fail':True},'reconnecting'),
            ({'fail':False,'connected':False},'away'),
            ({'connected':True},'connected'),
        ]:
            await page.evaluate("async value=>{Object.assign(presenceFixture,value);await PineSpeak.refresh();}",data)
            await accessible(expected)
        checks.append('Device recording, busy sync, empty inventory, timeout, away, and reconnect preserve visible keyboard/pointer access and geometry')

        # A native capture is authoritative during transient device-status failures.
        await page.evaluate("emitNative({enabled:true,mode:'clipboard',state:'listening',copied:false});presenceFixture.fail=true;PineSpeak.refresh()")
        await accessible('recording')
        assert await mic.get_attribute('data-recording')=='true'
        assert 'Listening to your words' in await mic.get_attribute('title')
        await page.evaluate("emitNative({state:'transcribing',finishing:true})")
        await accessible('processing')
        assert await mic.get_attribute('data-recording')=='false'
        await page.evaluate("emitNative({enabled:false,mode:null,state:'disabled',finishing:false,copied:false})")
        await accessible('reconnecting')
        checks.append('Native listening/finishing state survives status failure with accurate recording/processing cues')

        # Every quick capture can be finished and started again despite status timeouts.
        for cycle in range(3):
            await mic.dblclick()
            await accessible('recording')
            assert await mic.get_attribute('data-quick-active')=='true'
            await page.evaluate("PineSpeak.refresh()")
            await accessible('recording')
            await mic.dblclick()
            await accessible('reconnecting')
            assert await mic.get_attribute('data-quick-active')=='false'
        assert await page.evaluate("nativeCalls.filter(x=>x.method==='quick').length")==6
        assert await page.locator('.pinespeak-popup').count()==0
        checks.append('Three rapid start/finish cycles retain the same microphone without accidental popup activation')

        # A status poll may fail while the extraction bridge itself is healthy.
        await mic.click(button='right')
        latest=page.get_by_role('menuitem',name='Copy latest words',exact=True)
        assert not await latest.is_disabled()
        await page.evaluate("latestFixture.state='waiting_for_device'")
        await latest.click()
        assert 'Waiting for your Clip' in await page.locator('.pinespeak-live-state').inner_text()
        assert await mic.is_visible()
        assert await mic.get_attribute('data-presence')=='processing'
        await page.get_by_role('menuitem',name='Cancel latest copy',exact=True).click()
        await page.evaluate("presenceFixture.postFail=true")
        await latest.click()
        assert 'temporarily unavailable' in await page.locator('.pinespeak-live-state').inner_text()
        assert not await latest.is_disabled()
        await page.evaluate("presenceFixture.postFail=false;latestFixture.state='ready'")
        await latest.click()
        assert await page.evaluate('latestFixture.copies.length')==1
        assert await page.evaluate('latestFixture.copies[0]===latestFixture.full')
        checks.append('Latest extraction stays retryable after stale presence failure and reports actual request failure honestly')

        await page.get_by_role('menuitem',name='Capture history',exact=True).click()
        await page.wait_for_function("document.querySelectorAll('.pinespeak-capture-row').length===30")
        assert await page.get_by_role('dialog',name='Capture history',exact=True).is_visible()
        await page.locator('.pinespeak-capture-copy').nth(1).click()
        assert await page.evaluate('latestFixture.copies.length')==2
        await page.get_by_role('button',name='Close capture history',exact=True).click()
        await accessible('reconnecting')
        await mic.focus()
        await page.keyboard.press('Enter')
        await page.get_by_role('button',name='Close PineSpeak',exact=True).wait_for()
        assert await page.get_by_role('button',name='Start recording',exact=True).is_disabled()
        await page.get_by_role('button',name='Close PineSpeak',exact=True).click()
        checks.append('Saved history, explicit full-transcript copy, and keyboard library access stay reachable while status is unavailable')

        await page.evaluate("presenceFixture.fail=false;presenceFixture.connected=false;emitNative({enabled:true,mode:'button',state:'ready',live_speak_enabled:true,live_speak_active:false,copied:false});PineSpeak.refresh()")
        await accessible('away')
        assert await mic.get_attribute('data-recording')=='false'
        assert 'armed quietly' in await mic.get_attribute('title')
        await page.evaluate("presenceFixture.connected=true;emitNative({enabled:false,mode:null,state:'disabled',live_speak_enabled:false});PineSpeak.refresh()")
        await accessible('connected')
        await page.screenshot(path=str(ROOT/'runtime/screenshots/pinepip-mic-persistent.png'))
        await page.evaluate('PineSpeak.dispose()')
        assert not errors,errors
        report={'status':'passed','checks':checks,'quiet_arming_unchanged':True,'mock_only':True,'browser_errors':errors}
        (ROOT/'docs/pinepip-presence-results.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report))
        await browser.close()

if __name__=='__main__':
    asyncio.run(run())
