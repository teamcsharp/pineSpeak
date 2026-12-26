"""Regression for popup geometry under every stylesheet linked by the real desktop shell."""
import asyncio
import json
import re
from pathlib import Path
from playwright.async_api import async_playwright

ROOT=Path(__file__).resolve().parents[1]
SHELL=Path('/home/ehm_eckx/pinevoice-stack/spark-agent/desktop/renderer')
BROWSER='/home/ehm_eckx/.cache/ms-playwright/chromium_headless_shell-1217/chrome-linux/headless_shell'

async def run():
    html=(SHELL/'index.html').read_text()
    names=re.findall(r'<link\b[^>]*href=["\']\./([^"\']+\.css)["\'][^>]*>',html)
    styles=[(SHELL/name).read_text() for name in names if (SHELL/name).is_file()]
    results=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(executable_path=BROWSER,headless=True,args=['--no-sandbox'])
        page=await browser.new_page(viewport={'width':490,'height':426})
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.set_content('<html><head></head><body class="pine-pip"><div id="pinePipWidgets"><div id="popup-test-host"></div></div></body></html>')
        for css in styles:
            await page.add_style_tag(content=css)
        await page.add_script_tag(content=r"""
        window.fixtureEntries=Array.from({length:12},(_,i)=>({
          id:'record-'+i,session_id:String(i+1).padStart(14,'0'),duration:82+i,
          text:'Synthetic spoken note number '+(i+1)+'. This longer preview exercises wrapped text inside each recording row without overlapping the following recording.',
          audio_available:true
        }));
        window.fixtureApi={
          get:async path=>{
            const route=new URL(path,'http://test').pathname;
            if(route.endsWith('/status'))return {service_connected:true,items:[{id:'Clip_B1FB',connected:true,status:{state:'IDLE',battery:75}}]};
            if(route.endsWith('/entries'))return {items:fixtureEntries,total:12};
            if(route.endsWith('/jobs'))return {items:[],total:0};
            if(route.endsWith('/sessions'))return {items:[],total:0};
            if(route.endsWith('/destinations'))return {items:[],total:0};
            throw Error(path);
          },
          post:async()=>{throw Error('No hardware action in layout test');},
          copyText:async text=>{window.fixtureCopied=text;return true}
        };
        """)
        await page.add_script_tag(path=str(ROOT/'runtime/pinepip-old-runtime-fixture.js'))
        await page.evaluate("PineSpeak.mount({host:document.querySelector('#popup-test-host'),api:()=>fixtureApi,isActive:()=>true});PineSpeak.open()")
        await page.wait_for_function("document.querySelectorAll('.pinespeak-item').length===12")
        for width,height in [(490,426),(900,500),(320,400)]:
            await page.set_viewport_size({'width':width,'height':height})
            await page.evaluate("document.querySelector('.pinespeak-body').scrollTop=0;document.querySelector('.pinespeak-detail').scrollTop=0;document.querySelector('.pinespeak-list').scrollTop=0")
            metrics=await page.evaluate(r"""()=>{
              const rect=e=>{const b=e.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width,h:b.height,bottom:b.bottom,right:b.right}};
              const rows=Array.from(document.querySelectorAll('.pinespeak-item')).map(e=>({
                row:rect(e),children:Array.from(e.children).map(rect),height:getComputedStyle(e).height
              }));
              return {popup:rect(document.querySelector('.pinespeak-popup')),head:rect(document.querySelector('.pinespeak-head')),
                title:rect(document.querySelector('.pinespeak-title')),body:rect(document.querySelector('.pinespeak-body')),library:rect(document.querySelector('.pinespeak-library')),detail:rect(document.querySelector('.pinespeak-detail')),
                rows,documentWidth:document.documentElement.scrollWidth};
            }""")
            box=metrics['popup']
            assert box['y']>=0 and box['bottom']<=height+1,metrics
            assert box['x']>=0 and box['right']<=width+1,metrics
            assert metrics['documentWidth']<=width,metrics
            assert metrics['title']['y']>=metrics['head']['y'],metrics
            assert metrics['title']['bottom']<=metrics['head']['bottom'],metrics
            assert metrics['body']['h']>=80,metrics
            if width<=440:
                assert metrics['library']['bottom']<=metrics['detail']['y']+1,metrics
            for i,item in enumerate(metrics['rows']):
                assert item['row']['h']>60,(width,i,item)
                for child in item['children']:
                    assert child['bottom']<=item['row']['bottom']+1,(width,i,item)
                if i+1<len(metrics['rows']):
                    assert item['row']['bottom']<=metrics['rows'][i+1]['row']['y']+1,(width,i,item)
            output=ROOT/'runtime/screenshots'/f'pinepip-hot-css-{width}x{height}.png'
            output.parent.mkdir(parents=True,exist_ok=True)
            await page.screenshot(path=str(output))
            await page.get_by_role('button',name='Copy text',exact=True).click()
            assert await page.evaluate('fixtureCopied')==await page.get_by_role('textbox',name='Transcript to copy').input_value()
            results.append({'width':width,'height':height,'row_height':metrics['rows'][0]['row']['h'],'body_height':metrics['body']['h'],'title_unclipped':True,'rows_overlap':False,'copy_usable':True})
        assert not errors,errors
        await browser.close()
    report={'status':'passed','old_runtime_with_hot_css':True,'stylesheets':len(styles),'viewports':results,'browser_errors':errors}
    (ROOT/'docs/pinepip-hot-css-results.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report))

if __name__=='__main__':
    asyncio.run(run())
