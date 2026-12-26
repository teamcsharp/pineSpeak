'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),vm=require('node:vm');
const {pathToFileURL}=require('node:url');
const {install,routeFor,openConfig,safeBounds}=require('../integrations/pinespeak-manager.cjs');
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
function setup(t,{ready=Promise.resolve(),loadError=false}={}){
 const handlers={},windows=[],calls=[],blocks=new Map(),clipboard=[];
 const main=new EventEmitter();main.webContents={mainFrame:{},send:(name,value)=>calls.push({name,value})};
 main.isDestroyed=()=>!!main.dead;main.show=()=>{};main.focus=()=>{};main.isMinimized=()=>false;main.isAlwaysOnTop=()=>!!main.pinned;
 const mainEvent={sender:main.webContents,senderFrame:main.webContents.mainFrame};
 const app=new EventEmitter();app.whenReady=()=>ready;
 let screenCalls=0;
 class Win extends EventEmitter{
  constructor(options){super();this.options=options;this.visible=false;this.focused=false;this.dead=false;this.minimized=false;this.maximized=false;
   this.webContents=new EventEmitter();this.webContents.mainFrame={};this.webContents.url='';
   this.webContents.getURL=()=>this.webContents.url;
   this.webContents.send=(name,value)=>calls.push({name,value,window:this});
   this.webContents.setWindowOpenHandler=fn=>{this.openHandler=fn;};
   windows.push(this);
  }
  async loadFile(file){if(loadError){loadError=false;throw Error('synthetic load failure');}this.webContents.url=pathToFileURL(file).href;}
  isDestroyed(){return this.dead;} isVisible(){return this.visible;} isFocused(){return this.focused;}
  isMinimized(){return this.minimized;} isMaximized(){return this.maximized;}
  show(){if(!this.visible){this.visible=true;this.emit('show');}}
  focus(){this.focused=true;this.emit('focus');}
  blur(){this.focused=false;this.emit('blur');}
  hide(){this.visible=false;this.focused=false;this.emit('hide');}
  restore(){this.minimized=false;this.emit('restore');}
  maximize(){this.maximized=true;}
  destroy(){this.dead=true;this.visible=false;this.focused=false;this.emit('closed');}
  close(){let prevented=false;this.emit('close',{preventDefault(){prevented=true;}});if(!prevented)this.destroy();}
  getNormalBounds(){return {x:this.options.x,y:this.options.y,width:this.options.width,height:this.options.height};}
  setMenuBarVisibility(){} setTitle(value){this.title=value;} setAlwaysOnTop(value){this.pinned=value;}
 }
 const userData=fs.mkdtempSync(path.join(os.tmpdir(),'pinespeak-manager-'));
 const controller={setUiBlocked:(value,key)=>{blocks.set(key,value);return {enabled:true};},status:()=>({enabled:true,mode:'button'}),
   setEnabled:async value=>({enabled:value}),setSilence:async value=>({silence_seconds:value}),
   pendingText:()=>'',quick:async()=>({mode:'clipboard'}),mode:'button'};
 const module=install({ipcMain:{handle:(name,fn)=>{assert.equal(handlers[name],undefined);handlers[name]=fn;}},
   BrowserWindow:Win,app,getScreen:()=>{screenCalls++;return {getPrimaryDisplay:()=>({workArea:{x:0,y:0,width:1400,height:900}}),
     getDisplayMatching:()=>({workArea:{x:0,y:0,width:1400,height:900}})}},
   getWindow:()=>main,userData,controller,clipboard:{writeText:text=>clipboard.push(text)},
   get:async route=>{calls.push({get:route});return {items:[]};},
   post:async(route,body)=>{calls.push({post:route,body});return {ok:true};},
   source:'/fixtures/pinespeak-manager.html',preload:'/fixtures/pinespeak-manager-preload.cjs'});
 t.after(()=>{module.destroy();fs.rmSync(userData,{recursive:true,force:true});});
 function event(win=windows.at(-1)){return {sender:win.webContents,senderFrame:win.webContents.mainFrame};}
 const open=config=>handlers['pinespeak:manager-open'](mainEvent,config);
 async function visible(config={}){
   await open(config);const win=windows.at(-1);win.emit('ready-to-show');
   await handlers['pinespeak:manager-ready'](event(win));return win;
 }
 return {handlers,windows,calls,blocks,clipboard,main,mainEvent,module,app,event,open,visible,userData,screenCalls:()=>screenCalls};
}
test('singleton is framed independent resizable and restored without reloading drafts',async t=>{
 const f=setup(t),win=await f.visible({tab:'away'});
 assert.equal(win.options.frame,true);assert.equal(win.options.resizable,true);assert.equal(win.options.parent,undefined);
 assert.deepEqual([win.options.width,win.options.height,win.options.minWidth,win.options.minHeight],[1000,760,480,400]);
 assert.equal(win.options.webPreferences.contextIsolation,true);assert.equal(win.options.webPreferences.sandbox,true);
 assert.equal(win.options.webPreferences.nodeIntegration,false);
 win.close();assert.equal(win.dead,false);assert.equal(win.visible,false);
 await f.open({});assert.equal(f.windows.length,1);assert.equal(win.visible,true);
 assert.deepEqual(f.calls.filter(c=>c.name==='pinespeak:manager-opened').at(-1).value.config,{});
});
for(const order of ['renderer-first','paint-first'])test('first config is visible after both readiness barriers: '+order,async t=>{
 const f=setup(t);await f.open({tab:'away',action:'copy-entry',recordingId:'abc'});
 const win=f.windows[0];assert.equal(win.visible,false);
 let initial;
 if(order==='renderer-first'){
   const pending=f.handlers['pinespeak:manager-ready'](f.event());await Promise.resolve();assert.equal(win.visible,false);
   win.emit('ready-to-show');initial=await pending;
 }else{win.emit('ready-to-show');assert.equal(win.visible,false);initial=await f.handlers['pinespeak:manager-ready'](f.event());}
 assert.equal(initial.visible,true);assert.equal(initial.config.action,'copy-entry');
 assert.equal(win.visible,true);
 await f.handlers['pinespeak:manager-get'](f.event(),'/api/pinespeak/entries?away=true');
});
test('explicit repeated opens have new revisions; renderer reload does not repeat a side-effect action',async t=>{
 const f=setup(t);const win=await f.visible({action:'export-text',recordingId:'abc'});
 const first=await f.handlers['pinespeak:manager-ready'](f.event());
 assert.equal(first.config.action,undefined);
 await f.open({action:'record-start'});
 assert.equal(f.calls.filter(x=>x.name==='pinespeak:manager-opened').at(-1).value.config.action,'record-start');
 win.webContents.emit('did-start-navigation',{},win.webContents.url,false,true);
 const refreshed=await f.handlers['pinespeak:manager-ready'](f.event());
 assert.equal(refreshed.config.action,undefined);
});
test('no screen or BrowserWindow before Electron ready; main close cancels pending creation',async t=>{
 const ready=deferred(),f=setup(t,{ready:ready.promise});const pending=f.open({tab:'history'});
 assert.equal(f.windows.length,0);assert.equal(f.screenCalls(),0);
 f.main.dead=true;f.main.emit('closed');ready.resolve();
 await assert.rejects(pending,/closing/);assert.equal(f.windows.length,0);
});
test('concurrent opens coalesce creation and preserve latest route',async t=>{
 const ready=deferred(),f=setup(t,{ready:ready.promise});
 const first=f.open({tab:'library'}),last=f.open({tab:'away'});ready.resolve();await Promise.all([first,last]);
 assert.equal(f.windows.length,1);
 f.windows[0].emit('ready-to-show');
 const value=await f.handlers['pinespeak:manager-ready'](f.event());
 assert.equal(value.config.tab,'away');assert.equal(value.revision,2);
});
test('manager focus blocker is distinct and releases on blur hide and minimize',async t=>{
 const f=setup(t);f.blocks.set('activity-history',true);const win=await f.visible();
 assert.equal(f.blocks.get('manager-window'),true);
 win.blur();assert.equal(f.blocks.get('manager-window'),false);assert.equal(f.blocks.get('activity-history'),true);
 await f.handlers['pinespeak:manager-live'](f.event(),'blocked',true);
 assert.equal(f.blocks.get('manager-window'),false);
 win.focus();win.minimized=true;win.emit('minimize');assert.equal(f.blocks.get('manager-window'),false);
 win.restore();win.focus();win.close();assert.equal(f.blocks.get('manager-window'),false);
 assert.equal(f.blocks.get('activity-history'),true);
});
test('strict manager sender/frame/local URL and visibility gate all privileged reads',async t=>{
 const f=setup(t),win=await f.visible();const read=f.handlers['pinespeak:manager-get'];
 for(const event of [f.mainEvent,{sender:win.webContents,senderFrame:{}},{sender:win.webContents}])
   await assert.rejects(read(event,'/api/pinespeak/entries'),/not available/);
 win.webContents.url='https://untrusted.invalid';await assert.rejects(read(f.event(),'/api/pinespeak/entries'),/not available/);
 win.webContents.url=pathToFileURL('/fixtures/pinespeak-manager.html').href;
 win.close();await assert.rejects(read(f.event(),'/api/pinespeak/entries'),/not available/);
});
test('allowed routes accept encoded search characters but reject remote paths and unrelated APIs',()=>{
 assert.equal(routeFor('get','/api/pinespeak/entries?q=path%2Ffolder%5Cname%2Etxt'),'/api/pinespeak/entries?q=path%2Ffolder%5Cname%2Etxt');
 for(const route of ['https://evil.invalid/api/pinespeak/entries','/api/pinespeak/entries/../status',
   '/api/pinespeak/entries/%2e%2e/status','/api/pinespeak/entries/x%2Fy','/api/chat','/v1/chat/completions','/api/pinespeak/entries?url=http://evil'])
   assert.throws(()=>routeFor('get',route),/route|query/);
 assert.equal(routeFor('get','/api/pinespeak/history/recording%3Aabc'),'/api/pinespeak/history/recording%3Aabc');
 assert.throws(()=>routeFor('post','/api/pinespeak/sync?force=true'),/route/);
});
test('all delegated actions are accepted and unrequested config fields do not cross',()=>{
 for(const action of ['library','history','away','while-away','clip','trash','sync','record-start','record-stop','open-entry','copy-entry','transcribe-entry','export-text','export-audio','play-entry'])
   assert.equal(openConfig({action,token:'not forwarded'}).action,action);
 assert.deepEqual(openConfig({url:'https://evil'}),{});
 assert.throws(()=>openConfig({action:'run-script'}),/action/);
});
test('clipboard is exact text and only available to current visible manager',async t=>{
 const f=setup(t);await f.visible();const copy=f.handlers['pinespeak:manager-copy'];
 assert.equal(copy(f.event(),'Line one\\nFull text'),true);
 assert.deepEqual(f.clipboard,['Line one\\nFull text']);
 f.module.hide();assert.throws(()=>copy(f.event(),'late'),/not available/);
});
test('generation revokes a captured library authorization after hide and reopen',async t=>{
 const f=setup(t);await f.visible();const owner=f.module.authorize(f.event());
 f.module.hide();await f.open({});
 assert.throws(()=>owner.check(),/closed/);
 const current=f.module.authorize(f.event());current.check();
});
test('crashed or failed-load renderer can be reopened as a fresh singleton',async t=>{
 const f=setup(t,{loadError:true});await assert.rejects(f.open({}),/load failure/);
 assert.equal(f.windows[0].dead,true);
 const win=await f.visible();win.webContents.emit('render-process-gone');
 assert.equal(win.dead,true);assert.equal(f.blocks.get('manager-window'),false);
 const next=await f.visible({tab:'history'});assert.notEqual(next,win);assert.equal(next.visible,true);
});
test('main close and app quit destroy even hidden manager; manager close does not stop controller',async t=>{
 const f=setup(t),win=await f.visible();win.close();f.main.emit('closed');assert.equal(win.dead,true);
 const g=setup(t),other=await g.visible();g.app.emit('before-quit');assert.equal(other.dead,true);
});
test('bounds are clamped to an available work area and no screen is accessed during install',async t=>{
 const f=setup(t);assert.equal(f.screenCalls(),0);
 const screen={getDisplayMatching:()=>({workArea:{x:100,y:50,width:900,height:700}})};
 assert.deepEqual(safeBounds({x:-9000,y:30000,width:5000,height:4000},screen),{x:100,y:50,width:900,height:700});
 const win=await f.visible();win.close();assert.equal(JSON.parse(fs.readFileSync(path.join(f.userData,'pinespeak-manager-bounds.json'))).width,1000);
});
test('conversation staging requires main acknowledgement and never submits chat',async t=>{
 const f=setup(t);await f.visible();
 const pending=f.handlers['pinespeak:manager-conversation'](f.event(),'Synthetic draft');
 const sent=f.calls.find(c=>c.name==='pinespeak:conversation-draft');assert.equal(sent.value.text,'Synthetic draft');
 assert.throws(()=>f.handlers['pinespeak:conversation-draft-ack'](f.event(),{id:sent.value.id,ok:true}),/Pine Box window/);
 f.handlers['pinespeak:conversation-draft-ack'](f.mainEvent,{id:sent.value.id,ok:true});
 assert.deepEqual(await pending,{staged:true,submitted:false});
 assert.equal(f.calls.some(c=>c.post),false);
});
test('preload exposes only fixed scoped adapter methods and unsubscribable events',()=>{
 const worlds={},calls=[],events=new EventEmitter();
 const ipc={invoke:(...args)=>{calls.push(args);return Promise.resolve({});},on:events.on.bind(events),removeListener:events.removeListener.bind(events)};
 vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../integrations/pinespeak-manager-preload.cjs'),'utf8'),
  {require:name=>{assert.equal(name,'electron');return {contextBridge:{exposeInMainWorld:(key,value)=>worlds[key]=value},ipcRenderer:ipc};}});
 assert.equal(worlds.pineSpeakManager,true);assert.equal(worlds.pineAPI,worlds.pineDesktop);
 assert.equal(worlds.pineAPI.invoke,undefined);assert.equal(worlds.pineAPI.pinespeakManagerOpen,undefined);
 worlds.pineAPI.get('/api/pinespeak/status');assert.equal(calls[0][0],'pinespeak:manager-get');
 let count=0;const off=worlds.pineAPI.onPinespeakManagerVisibility(()=>count++);events.emit('pinespeak:manager-visibility',{},true);off();events.emit('pinespeak:manager-visibility',{},true);assert.equal(count,1);
});

test('explicit manager open matches pinned PiP level and clears topmost when PiP is unpinned',async t=>{
 const f=setup(t);f.main.pinned=true;const win=await f.visible();assert.equal(win.pinned,true);
 f.module.hide();f.main.pinned=false;await f.open({});assert.equal(win.pinned,false);
});
