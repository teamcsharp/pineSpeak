"""Exercise the actual PinePiP toolbar builder with the installed extension candidate."""
import json
from pathlib import Path
import sys
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from install_pinepip import candidates, BEGIN, END
staged=candidates()
source=staged[Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer/pine-pip.js')].decode()
bundle=source.split(END,1)[0][len(BEGIN):]
start=source.index('  function buildWeightBar() {')
end=source.index('\n  function ',start+10)
builder=source[start:end]
fixture=r"""
var root=window, state={active:true}, overlay=document.createElement('div'), weightBarMode='stats';
overlay.id='pinePipWidgets';document.body.append(overlay);
var weightWrap,weightClip,weightModeBtn,weightScore,weightTag,weightText,weightDialogueWrap,weightDialogueWho,weightDialogueKind,weightDialogueTrack,weightTray,weightDots,weightTickerIdx;
window.weightOpened=0; window.online=true; window.copies=[]; window.calls=[];
function node(tag,cls,text){const el=document.createElement(tag);if(cls)el.className=cls;if(text)el.textContent=text;return el}
function setWeightBarMode(mode){weightBarMode=mode}
function renderWeightTicker(){}
function openWeightPopup(){window.weightOpened++}
function applyWeightDialogueMode(){}
var api=()=>({
 get:async route=>{
   calls.push(route);
   if(route.startsWith('/api/pinespeak/status'))return {service_connected:true,connected:online,items:[{id:'Clip_B1FB',connected:online,availability:online?'online':'offline',last_seen:Date.now()/1000,status:{state:'IDLE',recording:false}}]};
   if(route.includes('/entries'))return {items:[],total:0};
   if(route.includes('/destinations'))return {items:[]};
   if(route.includes('/sessions'))return {items:[],total:0};
   if(route.includes('/jobs'))return {items:[],total:0};
   throw Error('Unexpected route '+route);
 },
 post:async()=>{throw Error('No mutation authorized in toolbar smoke test')},
 copyText:text=>{copies.push(text);return true}
});
window.pineDesktop=api();
"""
report={}
with sync_playwright() as p:
 browser=p.chromium.launch(executable_path='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell',headless=True,args=['--no-sandbox'])
 page=browser.new_page(viewport={'width':900,'height':500})
 page.set_default_timeout(10000)
 errors=[]
 page.on('pageerror',lambda e:errors.append(str(e)))
 page.set_content('<html><body class="pine-pip"></body></html>')
 page.add_style_tag(content=staged[Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer/pine-pip.css')].decode())
 page.add_script_tag(content=fixture)
 page.add_script_tag(content=bundle)
 page.add_script_tag(content=builder+'\nbuildWeightBar();weightWrap.hidden=false;')
 page.wait_for_function("document.querySelector('.pip-weight-line').firstElementChild !== document.querySelector('.pip-weight-mode-btn')")
 mic=page.locator('.pip-weight-line').locator('button').first
 mic.wait_for(state='visible')
 mic.focus()
 page.keyboard.press('Enter')
 page.get_by_role('dialog').wait_for(state='visible')
 assert page.evaluate('weightOpened')==0,'Mic must not activate telemetry popup'
 assert page.evaluate("document.querySelector('.pip-weight-line').firstElementChild.getBoundingClientRect().right<=document.querySelector('.pip-weight-mode-btn').getBoundingClientRect().left+1"),'Mic occupies former left slot; dot moved right'
 page.screenshot(path=str(ROOT/'runtime/screenshots/pinepip-toolbar-online.png'))
 page.keyboard.press('Escape')
 page.get_by_role('dialog').wait_for(state='hidden')
 page.evaluate('online=false')
 page.wait_for_timeout(5500)
 assert mic.is_visible(),'Mic remains accessible when Clip disappears'
 assert mic.get_attribute('aria-hidden')=='false'
 assert mic.get_attribute('tabindex')=='0'
 assert mic.get_attribute('data-presence')=='away'
 mic.focus()
 page.keyboard.press('Enter')
 page.get_by_role('dialog').wait_for(state='visible')
 assert page.evaluate('weightOpened')==0
 for width,height in [(900,500),(320,400)]:
  page.set_viewport_size({'width':width,'height':height})
  page.wait_for_timeout(100)
  box=page.get_by_role('dialog').bounding_box()
  assert box['x']>=0 and box['y']>=0 and box['x']+box['width']<=width+1 and box['y']+box['height']<=height+1,box
  output=ROOT/'runtime/screenshots'/f'pinepip-toolbar-{width}.png'
  output.parent.mkdir(parents=True,exist_ok=True)
  page.screenshot(path=str(output))
 page.evaluate("PineSpeak.close();window.conversationCalls=[];window.PineTalkDot={act:async text=>conversationCalls.push(text)};PineSpeakConversationDraft.setDraft('Synthetic conversation draft')")
 page.get_by_role('dialog').wait_for(state='visible')
 assert page.evaluate('conversationCalls.length')==0
 page.get_by_role('button',name='Send to Pine Box',exact=True).click()
 assert page.evaluate('conversationCalls.length')==1
 page.get_by_role('button',name='Keep draft and close',exact=True).click()
 page.evaluate('PineSpeak.dispose()')
 assert not errors,errors
 report={'actual_toolbar':'passed','mic_before_dot':True,'keyboard_isolation':True,'persistent_mic_when_away':True,'offline_library':True,'widths':[900,320],'conversation_draft':True,'browser_errors':errors}
 print(json.dumps(report))
 browser.close()
(ROOT/'docs/pinepip-toolbar-results.json').write_text(json.dumps(report,indent=2)+'\n')
