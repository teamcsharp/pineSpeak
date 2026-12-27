'use strict';
const fs=require('node:fs'),path=require('node:path');
const {pathToFileURL}=require('node:url');
const {randomUUID}=require('node:crypto');
const ID='[A-Za-z0-9_-]{1,80}';
const GET=new RegExp('^/api/pinespeak/(?:status|entries|sessions|jobs|destinations|history|tags|entries/'+ID+'|extract/'+ID+'|deliveries/'+ID+'|history/(?:recording|capture):'+ID+')$');
const POST=new RegExp('^/api/pinespeak/(?:sync|tags|extract/latest|jobs/transcribe|jobs/'+ID+'/(?:retry|cancel)|sessions/'+ID+'/sync|entries/'+ID+'/(?:transcript|session-reference|trash|restore)|history/(?:recording|capture):'+ID+'/tags|deliveries|devices/Clip_B1FB/record/(?:start|stop)|devices/Clip_B1FB/sessions/[0-9]{14}/delete)$');
function routeFor(method,value){
  if(typeof value!=='string'||value.length>3000||!value.startsWith('/api/pinespeak/')||
      /[\\#\x00-\x20]/.test(value)||/%(?:2f|5c|2e)/i.test(value.split('?')[0])||value.split('?')[0].includes('/../')||value.split('?')[0].includes('/./'))
    throw Error('Unsupported PineSpeak Manager route.');
  let parsed,decoded;
  try{parsed=new URL(value,'http://pinespeak.invalid');decoded=decodeURIComponent(parsed.pathname);}catch{throw Error('Invalid PineSpeak Manager route.');}
  if(parsed.origin!=='http://pinespeak.invalid'||!(method==='get'?GET:POST).test(decoded)||
      (method==='post'&&parsed.search))throw Error('Unsupported PineSpeak Manager route.');
  const allowed=new Set(['q','limit','offset','trash','away','session_reference','kind']);
  for(const [key,val]of parsed.searchParams)if(!allowed.has(key)||val.length>500)throw Error('Unsupported PineSpeak Manager query.');
  return value;
}
function openConfig(value){
  if(value===undefined||value===null)return {};
  if(typeof value!=='object'||Array.isArray(value))throw Error('Invalid PineSpeak Manager request.');
  const result={};
  if(value.tab!==undefined){
    if(!['library','history','away','clip','trash'].includes(value.tab))throw Error('Invalid PineSpeak Manager tab.');
    result.tab=value.tab;
  }
  if(value.recordingId!==undefined){
    if(typeof value.recordingId!=='string'||!new RegExp('^'+ID+'$').test(value.recordingId))throw Error('Invalid recording.');
    result.recordingId=value.recordingId;
  }
  if(value.action!==undefined){
    if(!['library','history','away','while-away','clip','trash','sync','record-start','record-stop','open-entry','copy-entry','transcribe-entry','export-text','export-audio','play-entry'].includes(value.action))throw Error('Invalid PineSpeak Manager action.');
    result.action=value.action;
  }
  return result;
}
function safeBounds(value,screen){
  const preferred=value&&['x','y','width','height'].every(k=>Number.isFinite(value[k]))?value:null;
  const display=preferred?screen.getDisplayMatching(preferred):screen.getPrimaryDisplay();
  const area=display.workArea, width=Math.min(area.width,Math.max(480,preferred?.width||1000));
  const height=Math.min(area.height,Math.max(400,preferred?.height||760));
  return {x:Math.round(Math.min(area.x+area.width-width,Math.max(area.x,preferred?.x??area.x+(area.width-width)/2))),
    y:Math.round(Math.min(area.y+area.height-height,Math.max(area.y,preferred?.y??area.y+(area.height-height)/2))),
    width:Math.round(width),height:Math.round(height)};
}
function install({ipcMain,BrowserWindow,app,getScreen,getWindow,userData,get,post,clipboard,controller,
  source=path.join(__dirname,'pinespeak-manager.html'),preload=path.join(__dirname,'pinespeak-manager-preload.cjs')}){
  const sourceURL=pathToFileURL(source).href,boundsPath=path.join(userData,'pinespeak-manager-bounds.json');
  let win=null,creating=null,quitting=false,rendererReady=false,paintReady=false,wanted=false;
  let revision=0,generation=0,pending={},saveTimer=null,restoreMaximized=false,deliveredRevision=-1;
  const staged=new Map(),boundMain=new WeakSet(),paintWaiters=new Set();
  function isMain(event){
    const main=getWindow();
    return !!(main&&!main.isDestroyed?.()&&event.sender===main.webContents&&event.senderFrame&&event.senderFrame===main.webContents.mainFrame);
  }
  function ownMain(event){if(!isMain(event))throw Error('PineSpeak Manager belongs to the Pine Box window.');bindMain();}
  function own(event,visible=true){
    const current=win;
    if(!current||current.isDestroyed?.()||event.sender!==current.webContents||
        !event.senderFrame||event.senderFrame!==current.webContents.mainFrame||
        current.webContents.getURL()!==sourceURL||visible&&!current.isVisible())
      throw Error('PineSpeak Manager is not available in this window.');
    const turn=generation;
    return {win:current,check:()=>{
      if(win!==current||generation!==turn||current.isDestroyed?.()||
          current.webContents.getURL()!==sourceURL||visible&&!current.isVisible())
        throw Error('PineSpeak Manager was closed. Try again after reopening it.');
    }};
  }
  function block(){controller?.setUiBlocked(!!(win&&!win.isDestroyed?.()&&win.isVisible()&&win.isFocused()&&!win.isMinimized()),'manager-window');}
  function emitVisibility(){
    block();
    if(rendererReady&&win&&!win.isDestroyed?.())
      win.webContents.send('pinespeak:manager-visibility',{visible:win.isVisible()&&!win.isMinimized()});
  }
  function saveBounds(){
    clearTimeout(saveTimer);saveTimer=null;
    if(!win||win.isDestroyed?.())return;
    try{fs.mkdirSync(userData,{recursive:true});const next=boundsPath+'.tmp';
      fs.writeFileSync(next,JSON.stringify({...win.getNormalBounds(),maximized:win.isMaximized()}),'utf8');fs.renameSync(next,boundsPath);}catch{}
  }
  function hide(){
    wanted=false;generation++;saveBounds();
    if(win&&!win.isDestroyed?.()){win.hide();emitVisibility();}
    else block();
    return {hidden:true};
  }
  function envelope(deliver=false){
    const config={...pending};
    if(deliver){if(deliveredRevision===revision)delete config.action;else deliveredRevision=revision;}
    return {config,visible:!!(win&&!win.isDestroyed?.()&&win.isVisible()),revision};
  }
  function show(){
    if(!wanted||!rendererReady||!paintReady||!win||win.isDestroyed?.()||quitting)return;
    if(win.isMinimized())win.restore();
    win.setAlwaysOnTop?.(getWindow()?.isAlwaysOnTop?.()===true);
    win.show();if(restoreMaximized){restoreMaximized=false;win.maximize();}win.focus();emitVisibility();
  }
  function settlePaint(error){
    for(const item of paintWaiters){clearTimeout(item.timer);error?item.reject(error):item.resolve();}
    paintWaiters.clear();
  }
  function destroy(){
    wanted=false;generation++;clearTimeout(saveTimer);saveTimer=null;
    saveBounds();
    const old=win;win=null;rendererReady=false;paintReady=false;
    old?.destroy();block();settlePaint(Error('PineSpeak Manager was closed before it finished opening.'));
    for(const item of staged.values()){clearTimeout(item.timer);item.reject(Error('Pine Box closed before the draft was staged.'));}
    staged.clear();
  }
  function bindMain(){
    const main=getWindow();
    if(!main||boundMain.has(main))return;
    boundMain.add(main);main.once('closed',destroy);
  }
  async function ensure(){
    if(win&&!win.isDestroyed?.())return win;
    if(creating)return creating;
    creating=(async()=>{
      await app.whenReady();
      if(quitting||!getWindow()||getWindow().isDestroyed?.())throw Error('Pine Box is closing.');
      let saved={};try{saved=JSON.parse(fs.readFileSync(boundsPath,'utf8'));}catch{}
      const bounds=safeBounds(saved,getScreen());
      const created=new BrowserWindow({...bounds,minWidth:480,minHeight:400,title:'PineSpeak Manager',
        show:false,frame:true,resizable:true,minimizable:true,maximizable:true,fullscreenable:false,
        backgroundColor:'#0b1714',autoHideMenuBar:true,
        webPreferences:{preload,contextIsolation:true,nodeIntegration:false,sandbox:true,webSecurity:true}});
      win=created;generation++;rendererReady=false;paintReady=false;restoreMaximized=saved.maximized===true;
      created.setMenuBarVisibility?.(false);
      created.webContents.setWindowOpenHandler?.(()=>({action:'deny'}));
      created.webContents.on?.('before-input-event',(event,input)=>{
        if(input.type==='keyDown'&&input.key==='F5'&&!input.control&&!input.alt&&!input.meta){
          event.preventDefault();
          if(!input.isAutoRepeat&&!created.isDestroyed())created.webContents.reloadIgnoringCache?.();
        }
      });
      created.webContents.on('will-navigate',(event,url)=>{if(url!==sourceURL)event.preventDefault();});
      created.webContents.on('will-redirect',event=>event.preventDefault());
      created.webContents.on('will-attach-webview',event=>event.preventDefault());
      created.webContents.on('did-start-navigation',(_event,_url,inPlace,isMainFrame)=>{
        if(isMainFrame&&!inPlace){rendererReady=false;generation++;}
      });
      created.webContents.on('render-process-gone',()=>{generation++;rendererReady=false;wanted=false;created.destroy();block();settlePaint(Error('PineSpeak Manager stopped. Reopen it to continue.'));});
      created.on('page-title-updated',event=>{event.preventDefault();created.setTitle('PineSpeak Manager');});
      created.once('ready-to-show',()=>{paintReady=true;show();settlePaint();});
      for(const name of ['focus','blur','show','hide','minimize','restore'])created.on(name,()=>{
        if(name==='hide'||name==='minimize')generation++;
        emitVisibility();
      });
      for(const name of ['move','resize'])created.on(name,()=>{clearTimeout(saveTimer);saveTimer=setTimeout(saveBounds,180);saveTimer.unref?.();});
      created.on('close',event=>{if(!quitting){event.preventDefault();hide();}});
      created.once('closed',()=>{if(win===created){win=null;rendererReady=false;paintReady=false;generation++;block();}});
      await created.loadFile(source);
      return created;
    })().catch(error=>{destroy();throw error;}).finally(()=>{creating=null;});
    return creating;
  }
  ipcMain.handle('pinespeak:manager-open',async(event,config)=>{
    ownMain(event);pending=openConfig(config);revision++;wanted=true;
    const current=await ensure();
    if(quitting||current.isDestroyed?.()||!wanted)throw Error('PineSpeak Manager was closed.');
    show();
    if(rendererReady&&paintReady)current.webContents.send('pinespeak:manager-opened',envelope(true));
    return {opened:true,revision};
  });
  ipcMain.handle('pinespeak:manager-ready',async event=>{
    const owner=own(event,false);rendererReady=true;
    if(!paintReady)await new Promise((resolve,reject)=>{
      const item={resolve,reject,timer:setTimeout(()=>{paintWaiters.delete(item);reject(Error('PineSpeak Manager did not finish opening.'));},10000)};
      item.timer.unref?.();paintWaiters.add(item);
    });
    owner.check();show();return envelope(true);
  });
  ipcMain.handle('pinespeak:manager-hide',event=>{own(event,false);return hide();});
  ipcMain.handle('pinespeak:manager-get',async(event,route)=>{
    const owner=own(event);route=routeFor('get',route);const result=await get(route);owner.check();return result;
  });
  ipcMain.handle('pinespeak:manager-post',async(event,route,body)=>{
    const owner=own(event);route=routeFor('post',route);
    if(body!==undefined&&(body===null||typeof body!=='object'||Array.isArray(body)||JSON.stringify(body).length>1000000))
      throw Error('Invalid PineSpeak Manager request body.');
    const result=await post(route,body||{});owner.check();return result;
  });
  ipcMain.handle('pinespeak:manager-copy',(event,text)=>{
    const owner=own(event);
    if(typeof text!=='string'||text.length>2000000||text.includes('\0'))throw Error('Invalid transcript clipboard text.');
    owner.check();clipboard.writeText(text);return true;
  });
  ipcMain.handle('pinespeak:manager-live',async(event,operation,value)=>{
    const owner=own(event);block();
    const handlers={status:()=>controller.status(),blocked:()=>controller.status(),
      enabled:()=>controller.setEnabled(value),silence:()=>controller.setSilence(value),
      pending:()=>controller.pendingText(),quick:()=>controller.quick(),
      cancel:()=>controller.mode==='clipboard'?controller.stop('Quick capture cancelled; clipboard unchanged.'):controller.status()};
    if(!controller||!handlers[operation])throw Error('This PineSpeak control is unavailable.');
    if(operation==='enabled'&&typeof value!=='boolean')throw Error('Choose enabled or disabled.');
    const result=await handlers[operation]();owner.check();return result;
  });
  ipcMain.handle('pinespeak:manager-conversation',async(event,text)=>{
    const owner=own(event);const main=getWindow();
    if(typeof text!=='string'||!text.trim()||text.length>100000)throw Error('Invalid conversation draft.');
    if(!main||main.isDestroyed?.())throw Error('The Pine Box conversation window is unavailable.');
    owner.check();const id=randomUUID();
    const promise=new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{staged.delete(id);reject(Error('Pine Box did not stage this draft. Open its main window and try again.'));},5000);
      timer.unref?.();staged.set(id,{resolve,reject,timer});
    });
    if(main.isMinimized?.())main.restore();main.show();main.focus();
    main.webContents.send('pinespeak:conversation-draft',{id,text});
    return promise;
  });
  ipcMain.handle('pinespeak:conversation-draft-ack',(event,value)=>{
    ownMain(event);const item=staged.get(value?.id);if(!item)return false;
    staged.delete(value.id);clearTimeout(item.timer);
    if(value.ok===true)item.resolve({staged:true,submitted:false});
    else item.reject(Error('Pine Box could not stage the draft. Your text is still in PineSpeak.'));
    return true;
  });
  app.once('before-quit',()=>{quitting=true;destroy();});
  bindMain();
  return {getWindow:()=>win,authorize:own,hide,destroy};
}
module.exports={install,routeFor,openConfig,safeBounds};
