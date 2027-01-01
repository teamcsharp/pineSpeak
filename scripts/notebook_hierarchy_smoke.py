"""Verify notebook hierarchy, media thumbnails, transfer and dictation using temporary data."""
import json, re, socket, struct, sys, tempfile, threading, time, zlib
from pathlib import Path
from urllib.parse import urlparse
import httpx, uvicorn
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1]
(ROOT/'runtime').mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT))
from pinespeak.api import create_app
from pinespeak.config import Config

def png():
    def chunk(k,d):return struct.pack('>I',len(d))+k+d+struct.pack('>I',zlib.crc32(k+d))
    w,h=320,180
    data=b''.join(b'\0'+b''.join(bytes((40+x*100//w,70+y*130//h,110+x*70//w)) for x in range(w)) for y in range(h))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(data))+chunk(b'IEND',b'')

report={'checks':[],'errors':[]}
with tempfile.TemporaryDirectory() as folder:
    root=Path(folder)
    for n in ('data','audio','legacy'):(root/n).mkdir()
    clients=root/'clients.json';clients.write_text(json.dumps({'check':{'token':'notebook-hierarchy-check-token','scopes':['read','write','device']}}))
    app=create_app(Config(root/'data',root/'audio',root/'legacy',clients,scheduler=False,font_dirs=(),title_model='',words_model='',plan_model=''),start_worker=False,mount_mcp=False)
    store=app.state.store
    store.save_capture('outside','nabu',[('s','A normal request captured outside the notebook')],complete=True)
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='error'))
    thread=threading.Thread(target=server.run,daemon=True);thread.start()
    deadline=time.time()+10
    while not server.started and time.time()<deadline:time.sleep(.02)
    assert server.started, 'Temporary notebook server did not start'
    try:
        client=httpx.Client(base_url=base+'/api/v1/pinespeak',headers={'authorization':'Bearer notebook-hierarchy-check-token'},timeout=20)
        def post(path,body):
            r=client.post('/notebook'+path,json=body);r.raise_for_status();return r.json()
        def books():
            r=client.get('/notebook/days');r.raise_for_status();return r.json()['books']
        other=post('/books',{'name':'Design archive'})
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,channel='msedge' if sys.platform=='win32' else None)
            context=browser.new_context(viewport={'width':1600,'height':1000},reduced_motion='reduce',bypass_csp=True)
            page=context.new_page();page.set_default_timeout(15000)
            page.on('pageerror',lambda e:report['errors'].append(str(e)))
            def route(r):
                if urlparse(r.request.url).hostname!='127.0.0.1':return r.abort()
                if r.request.url.endswith('/notebook'):
                    response=r.fetch();return r.fulfill(response=response,body=response.text().replace('name="notebook-api" content=""','name="notebook-api" content="/api/v1/pinespeak"'))
                if '/local/' in r.request.url:return r.fulfill(status=404,json={'detail':'not a hardware test'})
                r.continue_(headers={**r.request.headers,'authorization':'Bearer notebook-hierarchy-check-token'})
            page.route('**/*',route)
            def passed(name):report['checks'].append(name)
            def menu(name):page.locator('#menu').get_by_role('menuitem',name=re.compile('^'+re.escape(name)+r'(?:\s|$)')).click()
            def bookrow(name):return page.locator('#books .book-row').filter(has=page.locator('.t',has_text=re.compile('^'+re.escape(name)+'$')))
            def pagerow(name):return page.locator('#rows .row').filter(has=page.locator('.t',has_text=re.compile('^'+re.escape(name)+'$')))
            def rename_page(name):
                page.locator('#doc .title').fill(name);page.locator('#doc .title').press('Tab');page.evaluate('flush()')
                expect(pagerow(name)).to_be_visible()
            try:
                page.goto(base+'/notebook')
                expect(page.locator('#rows .row')).to_have_count(1)
                assert page.locator('#sidebarSections > [data-sidebar-section]').first.get_attribute('data-sidebar-section')=='notebooks'
                assert page.locator('#notebooksMode').inner_text().strip()=='Notebooks'
                assert 'All requests' in page.locator('#views > button').first.inner_text()
                expect(page.locator('.workspace-switch')).to_have_count(0)
                page.screenshot(path=str(ROOT/'runtime/notebook-hierarchy-requests.png'))
                passed('Notebooks navigation is above All requests with no segmented switch')
                page.locator('#notebooksMode').click()
                page.locator('#booksHead').get_by_role('button', name='New notebook', exact=True).click()
                page.get_by_role('textbox',name='New notebook',exact=True).fill('Field notebook')
                page.get_by_role('button',name='Create notebook',exact=True).click()
                expect(page.locator('#listTitle')).to_have_text('Field notebook')
                main=next(b for b in books() if b['name']=='Field notebook')
                bookrow('Field notebook').locator('.book-menu').click();menu('New Subnotebook')
                page.get_by_role('textbox',name='New subnotebook',exact=True).fill('Workshop')
                page.get_by_role('button',name='Create notebook',exact=True).click()
                expect(bookrow('Workshop')).to_be_visible()
                child=next(b for b in books() if b['name']=='Workshop');assert child['parent']==main['id']
                expect(bookrow('Workshop')).to_have_css('padding-left','14px')
                bookrow('Field notebook').locator('.book-toggle').click();expect(bookrow('Workshop')).to_have_count(0)
                bookrow('Field notebook').locator('.book-toggle').click();expect(bookrow('Workshop')).to_be_visible()
                passed('Create nested notebooks and collapse/expand tree')
                bookrow('Workshop').locator('.book-menu').click();menu('Rename Notebook')
                page.get_by_role('textbox',name='Rename Notebook',exact=True).fill('Workshop ideas')
                page.get_by_role('button',name='Rename',exact=True).click();expect(bookrow('Workshop ideas')).to_be_visible()
                bookrow('Workshop ideas').locator('.book-menu').click();menu('Move Notebook...')
                expect(page.get_by_label('Parent notebook').locator('option',has_text='Workshop ideas')).to_have_count(0)
                page.get_by_label('Parent notebook').select_option(other['id']);page.get_by_role('button',name='Move',exact=True).click()
                expect(page.locator('#dialog')).not_to_be_visible()
                assert next(b for b in books() if b['id']==child['id'])['parent']==other['id']
                bookrow('Design archive').locator('.book-toggle').click();expect(bookrow('Workshop ideas')).to_have_count(0)
                bookrow('Design archive').locator('.book-toggle').click();expect(bookrow('Workshop ideas')).to_be_visible()
                bookrow('Workshop ideas').locator('.book-menu').click();menu('Move Notebook...')
                page.get_by_label('Parent notebook').select_option(main['id']);page.get_by_role('button',name='Move',exact=True).click()
                expect(page.locator('#dialog')).not_to_be_visible()
                passed('Notebook rename and move reparent correctly; cycle destinations excluded')
                bookrow('Workshop ideas').locator('.row').click();page.locator('#add').click();rename_page('Model workshop')
                page.locator('#doc .body').fill('A continuous page for model sketches and spoken ideas.');page.evaluate('flush()')
                parent_id=pagerow('Model workshop').get_attribute('data-id')
                sync_page=app.state.page_folders.sync_saved;entered=threading.Event();release=threading.Event();slow={'used':False}
                def slow_sync(pid):
                    result=sync_page(pid)
                    if pid!=parent_id and not slow['used']:
                        slow['used']=True;entered.set();release.wait(10)
                    return result
                app.state.page_folders.sync_saved=slow_sync
                try:
                    pagerow('Model workshop').click(button='right');menu('Add Subpage');deadline=time.time()+5
                    while not entered.is_set() and time.time()<deadline:page.wait_for_timeout(25)
                    assert entered.is_set(),'Page creation did not reach delayed folder sync'
                    expect(page.locator('#cols')).to_have_attribute('aria-busy','true');expect(page.locator('#doc .title')).to_be_disabled()
                    assert page.evaluate('()=>notebookTarget()') is None
                    page.evaluate('load()');expect(page.locator('#rows .row')).to_have_count(2)
                    expect(page.locator('#doc .title')).to_have_value('Model workshop');expect(page.locator('#doc .body')).to_have_attribute('contenteditable','false')
                    creating=next(x for x in client.get('/notebook/pages',params={'book':child['id'],'workspace':'notebooks'}).json()['items'] if x['id']!=parent_id)
                    post('/pages/'+creating['id'],{'page':'<p>Words arriving while the page is being created.</p>'})
                finally:
                    release.set();app.state.page_folders.sync_saved=sync_page
                expect(page.locator('#doc .title')).to_be_enabled();expect(page.locator('#doc .title')).to_have_value('Untitled page')
                expect(page.locator('#doc .body')).to_contain_text('Words arriving while the page is being created')
                assert client.get('/notebook/pages/'+parent_id).json()['title']=='Model workshop'
                passed('Delayed page creation locks old editor/dictation target and opens the newest committed content after list refresh')
                rename_page('Materials')
                child_id=pagerow('Materials').get_attribute('data-id')
                detail=client.get('/notebook/pages/'+child_id).json();assert detail['parent']==parent_id and child['id'] in detail['notebooks'],{'id':child_id,'parent':detail['parent'],'expected_parent':parent_id,'notebooks':detail['notebooks'],'book':child['id']}
                pagerow('Materials').click(button='right');menu('Add Subpage');expect(page.locator('#rows .row')).to_have_count(3);expect(page.locator('#doc .title')).to_have_value('Untitled page');rename_page('Surface experiments')
                grandchild_id=pagerow('Surface experiments').get_attribute('data-id')
                expect(pagerow('Surface experiments')).to_have_attribute('data-level','2')
                pagerow('Model workshop').locator('.tw').click();expect(pagerow('Materials')).to_have_count(0)
                expect(pagerow('Surface experiments')).to_have_count(0)
                pagerow('Model workshop').locator('.tw').click();expect(pagerow('Surface experiments')).to_be_visible()
                passed('Nested subpages inherit notebook, indent and collapse together')
                pagerow('Materials').click(button='right');menu('Rename Page')
                page.get_by_role('textbox',name='Rename',exact=True).fill('Material studies');page.get_by_role('button',name='Rename',exact=True).click()
                pagerow('Material studies').click(button='right');menu('Edit Page')
                page.wait_for_function("()=>document.activeElement?.classList.contains('body')")
                page.locator('#doc .body').fill('Comparing surface texture and color.');page.evaluate('flush()')
                passed('Page rename and explicit Edit focus editor')
                pagerow('Model workshop').click(button='right');menu('Choose Page Thumbnail...')
                page.locator('#dialog input[type=file]').set_input_files({'name':'Workshop cover.png','mimeType':'image/png','buffer':png()})
                expect(page.locator('#dialog')).not_to_be_visible();expect(pagerow('Model workshop').locator('.thumb img')).to_be_visible()
                detail=client.get('/notebook/pages/'+parent_id).json();assert detail['thumbnail'] and any(f['id']==detail['thumbnail'] for f in detail['files'])
                expect(page.locator('#rows .row')).to_have_count(3)
                passed('Custom thumbnail uploads into existing page and creates no extra entry')
                nested=client.post('/notebook/board',params={'page':parent_id,'name':'Nested cover.png','folder':'Covers/Studies'},content=png());nested.raise_for_status();nested_id=nested.json()['uploaded_file']['id']
                pagerow('Model workshop').click(button='right');menu('Choose Page Thumbnail...')
                page.locator('#dialog .page-choice-list button',has_text='Covers/Studies/Nested cover.png').click()
                expect(page.locator('#dialog')).not_to_be_visible();expect(pagerow('Model workshop').locator('.thumb img')).to_be_visible()
                assert client.get('/notebook/pages/'+parent_id).json()['thumbnail']==nested_id
                passed('Thumbnail chooser includes images inside attached folders and renders grouped image by file ID')
                pagerow('Material studies').click(button='right');menu('Mark as Idea');page.locator('#ideasOnly').click()
                expect(page.locator('#rows .row')).to_have_count(1);expect(pagerow('Material studies')).to_be_visible()
                page.locator('#search').fill('texture');expect(pagerow('Material studies')).to_be_visible()
                page.locator('#search').fill('');page.locator('#ideasOnly').click();expect(page.locator('#rows .row')).to_have_count(3)
                passed('Ideas and text filters preserve nested page selection')
                pagerow('Model workshop').click();page.locator('#listTitle').click()
                page.evaluate('focusNotebook()');page.wait_for_function('()=>focusReady && !!notebookTarget() && focusSent===notebookTarget()')
                page.screenshot(path=str(ROOT/'runtime/notebook-hierarchy-pages.png'))
                store.save_capture('inpage','nabu',[('s','These dictated thoughts stay on the workshop page')],complete=True,started_at=time.time())
                report['dictation_delivery']=store.page_dictation.delivered('capture:inpage')
                page.evaluate('load()')
                expect(page.locator('#doc .body')).to_contain_text('dictated thoughts stay',timeout=15000)
                expect(page.locator('#rows .row')).to_have_count(3)
                page.screenshot(path=str(ROOT/'runtime/notebook-hierarchy-pages.png'))
                page.locator('#requestsMode').click();expect(page.locator('#rows .row')).to_have_count(1)
                page.locator('#notebooksMode').click();expect(page.locator('#rows .row')).to_have_count(3)
                passed('Focused dictation appends to page without page/request duplication and direct Requests navigation works')
                pagerow('Model workshop').locator('.tw').click();page.reload()
                expect(pagerow('Model workshop')).to_be_visible();expect(pagerow('Material studies')).to_have_count(0)
                expect(pagerow('Model workshop').locator('.thumb img')).to_be_visible();pagerow('Model workshop').locator('.tw').click()
                passed('Page collapse, workspace selection and thumbnail persist across reload')
                with page.expect_download() as download:
                    bookrow('Field notebook').locator('.book-menu').click();menu('Export Notebook Folder')
                bundle=download.value;assert bundle.suggested_filename=='Field notebook.zip';bundle.save_as(str(ROOT/'runtime/notebook-hierarchy-export.zip'))
                passed('Notebook export downloads a self-contained ZIP')
                pagerow('Model workshop').click(button='right');menu('Move or Copy...');page.get_by_label('Notebook',exact=True).select_option(other['id']);page.locator('#dialog').get_by_role('button',name='Copy',exact=True).click()
                expect(page.locator('#dialog')).not_to_be_visible();expect(page.locator('#listTitle')).to_have_text('Design archive');expect(page.locator('#rows .row')).to_have_count(3)
                copied=client.get('/notebook/pages',params={'book':other['id'],'workspace':'notebooks'}).json()['items'];copied_parent=next(x for x in copied if x['title']=='Model workshop');copied_child=next(x for x in copied if x['title']=='Material studies');copied_grand=next(x for x in copied if x['title']=='Surface experiments')
                assert copied_child['parent']==copied_parent['id'] and copied_grand['parent']==copied_child['id']
                assert all(x['notebooks']==[other['id']] for x in copied) and not {parent_id,child_id,grandchild_id}&{x['id'] for x in copied}
                assert copied_parent['thumbnail'] and copied_parent['thumbnail']!=nested_id
                assert len(client.get('/notebook/pages',params={'book':child['id'],'workspace':'notebooks'}).json()['items'])==3
                pagerow('Model workshop').click(button='right');menu('Rename Page');page.get_by_role('textbox',name='Rename',exact=True).fill('Workshop copy');page.get_by_role('button',name='Rename',exact=True).click();expect(pagerow('Workshop copy')).to_be_visible()
                bookrow('Workshop ideas').locator('.row').click();pagerow('Model workshop').click(button='right');menu('Move or Copy...');page.get_by_label('Notebook',exact=True).select_option(other['id']);page.locator('#dialog').get_by_role('button',name='Move',exact=True).click()
                expect(page.locator('#dialog')).not_to_be_visible();expect(page.locator('#listTitle')).to_have_text('Design archive');expect(page.locator('#rows .row')).to_have_count(6)
                assert client.get('/notebook/pages',params={'book':child['id'],'workspace':'notebooks'}).json()['items']==[]
                for pid in (parent_id,child_id,grandchild_id):assert client.get('/notebook/pages/'+pid).json()['notebooks']==[other['id']]
                assert client.get('/notebook/pages/'+grandchild_id).json()['parent']==child_id
                passed('Copy duplicates full subpage tree and thumbnail into destination only; Move replaces source membership for whole tree')
                sync_notebooks=app.state.page_folders.sync_notebooks_saved
                app.state.page_folders.sync_notebooks_saved=lambda:False
                try:
                    bookrow('Design archive').locator('.book-menu').click();menu('Rename Notebook');page.get_by_role('textbox',name='Rename Notebook',exact=True).fill('Design archive');page.get_by_role('button',name='Rename',exact=True).click()
                    expect(page.locator('#folderNotice')).to_be_visible();expect(page.locator('#folderNotice')).to_contain_text('Saved in PineNote')
                finally:app.state.page_folders.sync_notebooks_saved=sync_notebooks
                with page.expect_download() as retry:
                    bookrow('Design archive').locator('.book-menu').click();menu('Export Notebook Folder')
                assert retry.value.suggested_filename=='Design archive.zip';expect(page.locator('#folderNotice')).not_to_be_visible()
                passed('Folder write failure is reported as saved with retry pending and successful export clears notice')
                page.locator('#rows .row[data-id="'+grandchild_id+'"]').click(button='right');menu('Delete Page...');page.locator('#dialog').get_by_role('button',name='Delete',exact=True).click()
                expect(page.locator('#rows .row')).to_have_count(5)
                page.locator('#booksHead').get_by_role('button',name='New notebook',exact=True).click();page.get_by_role('textbox',name='New notebook',exact=True).fill('Temporary notebook');page.get_by_role('button',name='Create notebook',exact=True).click()
                bookrow('Temporary notebook').locator('.book-menu').click();menu('Delete Notebook...');page.get_by_role('button',name='Delete notebook',exact=True).click()
                expect(bookrow('Temporary notebook')).to_have_count(0)
                passed('Page and notebook deletion use confirmation dialogs and update navigation')
                bookrow('Design archive').locator('.row').click();pagerow('Model workshop').click()
                page.screenshot(path=str(ROOT/'runtime/notebook-hierarchy-final.png'))
                assert not report['errors'],report['errors']
            except Exception:
                report['failure_state']=page.evaluate("""() => ({active:document.activeElement?.outerHTML?.slice(0,500),selected:[...selected],
                    editors:[...document.querySelectorAll('#doc .body')].map(n=>({page:n.closest('.sec')?.dataset.id,editable:n.contentEditable,connected:n.isConnected})),
                    creatingPage,menuHidden:document.querySelector('#menu').hidden,dialogOpen:document.querySelector('#dialog').open})""")
                page.screenshot(path=str(ROOT/'runtime/notebook-hierarchy-failure.png'))
                raise
            finally:
                browser.close()
    except Exception as e:
        report['failure']=str(e)
        try:page.screenshot(path=str(ROOT/'runtime/notebook-hierarchy-failure.png'))
        except Exception:pass
        raise
    finally:
        client.close()
        server.should_exit=True;thread.join(5)
        (ROOT/'runtime/notebook-hierarchy-results.json').write_text(json.dumps(report,indent=2))
        print(json.dumps(report,indent=2))
