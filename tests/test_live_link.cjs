'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),{EventEmitter}=require('node:events');
// Never reach the PineLink that is really running on this computer.
process.env.PINELINK_URL='http://127.0.0.1:9';
const {LiveLink,install,createWidget,plainText,formatDialogue,focusFailure}=require('../integrations/pinespeak-live-link.cjs');
const BASE='/api/pinespeak/live-link';
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};}
function fixture(){
  let now=10000,focus='fieldA',prepareCount=0,probeCount=0,cancelCount=0;
  const posts=[],gets=[],insertions=[],pastes=[],clipboard=[],states=[],responses=[],timers=new Map();let seq=0;
  const native={
    capability:()=>({supported:true,reason:''}),
    prepare:async()=>{prepareCount++;},
    probe:async()=>{probeCount++;return focus?{ok:true,editable:true,target:focus,point:{x:400,y:300}}:{ok:false};},
    insert:async(target,text)=>{if(target!==focus)return {ok:false,reason:'Focus changed'};insertions.push({target,text});return {ok:true};},
    paste:async(target,text)=>{if(target!==focus)return {ok:false,code:'focus_changed'};clipboard.push(text);pastes.push({target,text});return {ok:true,copied:true,inputs_sent:4};},
    cancel:()=>{cancelCount++;}
  };
  const get=async route=>{gets.push(route);return responses.shift()||{items:[],next_cursor:0,state:'listening',closed:false};};
  const post=async(route,body)=>{posts.push({route,body});return route.endsWith('/start')?{id:'lease1',state:'listening'}:{state:'finishing'};};
  const link=new LiveLink({get,post,native,clipboard:{writeText:text=>clipboard.push(text)},
    notify:state=>states.push(state),clock:()=>now,
    schedule:cb=>{timers.set(++seq,cb);return seq;},cancel:id=>timers.delete(id)});
  return {link,native,posts,gets,insertions,pastes,clipboard,states,responses,timers,
    focus:value=>{focus=value;},advance:ms=>{now+=ms;},prepared:()=>prepareCount,probed:()=>probeCount,cancelled:()=>cancelCount};
}
const event=(id,type,sid,text)=>({id,event:type,payload:{segment_id:sid,text}});
const batch=(items,state='listening',closed=false)=>({items,next_cursor:items.at(-1)?.id||0,state,closed});

test('disabled by default; no service, UIA or clipboard action until explicitly enabled',()=>{
  const f=fixture();assert.equal(f.link.status().enabled,false);assert.equal(f.posts.length,0);
  assert.equal(f.probed(),0);assert.equal(f.prepared(),0);assert.deepEqual(f.clipboard,[]);
  assert.equal(plainText('a\r\nb\tc\u0000\u202ed'),'a b cd');
});
test('live mode binds stable field, emits processing, sanitizes and inserts each phrase once',async()=>{
  const f=fixture();await f.link.start('live');assert.equal(f.posts[0].body.mode,'dictation');assert.equal(f.prepared(),1);
  f.responses.push(batch([event(1,'segment.started','s1')]));await f.link.tick();
  f.responses.push(batch([event(2,'segment.processing','s1')]));await f.link.tick();
  assert.equal(f.link.status().state,'transcribing');
  f.responses.push(batch([event(3,'segment.final','s1','Hello\nworld\t!')]));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'Hello world ! '}]);
  assert.equal(f.link.status().state,'delivered');assert.equal(f.link.status().inserted_segments,1);
  f.responses.push(batch([event(3,'segment.final','s1','Hello\nworld\t!')]));await f.link.tick();
  assert.equal(f.insertions.length,1);assert.equal(f.clipboard.length,0);
  assert.equal(f.gets.at(-1),BASE+'/lease1/events?after=3');
});
test('changed focus holds original phrase, never flushes it; a later stable phrase reaches its own field',async()=>{
  const f=fixture();await f.link.start('live');
  f.responses.push(batch([event(1,'segment.started','s1')]));await f.link.tick();
  f.focus('fieldB');f.responses.push(batch([event(2,'segment.final','s1','Original words')]));await f.link.tick();
  assert.equal(f.insertions.length,0);assert.equal(f.link.pendingText(),'Original words');
  await f.link.tick();assert.equal(f.insertions.length,0);
  f.responses.push(batch([event(3,'segment.started','s2'),event(4,'segment.final','s2','New words')]));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldB',text:'New words '}]);assert.equal(f.link.pendingText(),'Original words');
  f.advance(30001);assert.equal(f.link.pendingText(),'');assert.equal(f.link.status().queued_chars,0);
});
test('late event response or field change during event request cannot bind a newly focused field',async()=>{
  const f=fixture();await f.link.start('live');
  f.link.get=async()=>{f.focus('fieldB');return batch([event(1,'segment.started','s1'),event(2,'segment.final','s1','Held')]);};
  await f.link.tick();assert.equal(f.insertions.length,0);assert.equal(f.link.pendingText(),'Held');
  const g=fixture();await g.link.start('live');
  g.link.get=async()=>{g.advance(1600);return batch([event(1,'segment.started','s2'),event(2,'segment.final','s2','Delayed')]);};
  await g.link.tick();assert.equal(g.insertions.length,0);assert.equal(g.link.pendingText(),'Delayed');
});
test('UI blockers are source-counted; missing writable field holds bounded text without clipboard changes',async()=>{
  const f=fixture();await f.link.start('live');
  f.link.setUiBlocked(true,'popup');f.link.setUiBlocked(true,'conversation');f.link.setUiBlocked(false,'popup');
  f.responses.push(batch([event(1,'segment.started','s1'),event(2,'segment.final','s1','Review first')]));await f.link.tick();
  assert.equal(f.insertions.length,0);assert.equal(f.link.pendingText(),'Review first');assert.equal(f.link.uiBlocked,true);
  f.link.setUiBlocked(false,'conversation');assert.equal(f.link.uiBlocked,false);
  f.link.hold('a'.repeat(9000),'held');f.link.hold('b'.repeat(2000),'held');
  assert.equal(f.link.status().queued_chars,2000);assert.equal(f.clipboard.length,0);
});
test('quick capture bypasses UIA and copies aggregate only once after successful final drain',async()=>{
  const f=fixture();await f.link.quick();assert.equal(f.posts[0].body.mode,'clipboard');assert.equal(f.prepared(),0);assert.equal(f.probed(),0);
  f.responses.push(batch([event(1,'segment.final','s1','First phrase')],'finishing',false));await f.link.tick();
  assert.equal(f.clipboard.length,0);assert.equal(f.link.status().state,'transcribing');
  f.responses.push(batch([event(2,'segment.final','s2','Second phrase')],'closed',true));await f.link.tick();
  assert.deepEqual(f.clipboard,['First phrase Second phrase']);assert.equal(f.link.status().copied,true);
  await f.link.tick();assert.equal(f.clipboard.length,1);
});
test('quick capture second click finishes, silence and error leave clipboard unchanged',async()=>{
  const f=fixture();await f.link.quick();await f.link.quick();
  assert.equal(f.posts.at(-1).route,BASE+'/lease1/stop');assert.equal(f.link.status().state,'transcribing');
  f.responses.push(batch([],'closed',true));await f.link.tick();assert.deepEqual(f.clipboard,[]);
  const g=fixture();await g.link.quick();
  g.responses.push(batch([event(1,'segment.final','s1','Partial thought'),event(2,'error','')],'error',true));await g.link.tick();
  assert.deepEqual(g.clipboard,[]);assert.equal(g.link.pendingText(),'Partial thought');assert.equal(g.link.status().enabled,false);
});
test('cancel and service failure never copy; disabled epochs ignore late results',async()=>{
  const f=fixture();await f.link.quick();const pending=deferred();
  f.link.get=()=>pending.promise;const tick=f.link.tick();await Promise.resolve();
  await f.link.stop();pending.resolve(batch([event(1,'segment.final','s1','Late words')],'closed',true));await tick;
  assert.deepEqual(f.clipboard,[]);assert.equal(f.link.pendingText(),'');assert.equal(f.link.status().enabled,false);assert.equal(f.cancelled(),1);
  const g=fixture();await g.link.quick();g.link.get=async()=>{throw Error('service stopped');};await g.link.tick();
  assert.equal(g.link.status().state,'unavailable');assert.equal(g.posts.at(-1).route,BASE+'/lease1/stop');assert.deepEqual(g.clipboard,[]);
});
test('start cancellation stops any late lease and cannot revive recording',async()=>{
  const f=fixture(),pending=deferred();f.link.post=async(route,body)=>{
    f.posts.push({route,body});return route.endsWith('/start')?pending.promise:{};
  };
  const start=f.link.quick();await Promise.resolve();await f.link.stop();
  pending.resolve({id:'lateLease'});await start;
  assert.equal(f.link.status().enabled,false);assert.equal(f.posts.at(-1).route,BASE+'/lateLease/stop');assert.equal(f.timers.size,0);
});
test('heartbeat has bounded cadence; quick capture finishes at30s and conflicts never stop another lease',async()=>{
  const f=fixture();await f.link.quick();f.advance(5001);await f.link.tick();
  assert.equal(f.posts.at(-1).route,BASE+'/lease1/heartbeat');f.advance(25000);await f.link.tick();
  assert.equal(f.posts.at(-1).route,BASE+'/lease1/stop');assert.equal(f.link.finishing,true);
  await assert.rejects(f.link.start('live'),/Finish/);
  const g=fixture();g.link.post=async()=>{throw Error('Another owner is active');};await assert.rejects(g.link.quick(),/owner/);
  assert.equal(g.link.status().enabled,false);assert.equal(g.posts.length,0);
});
test('a previous long poll cannot starve a newly enabled capture',async()=>{
  const f=fixture();await f.link.quick();const pending=deferred();
  f.link.get=()=>pending.promise;const old=f.link.tick();await Promise.resolve();await f.link.stop();
  await f.link.quick();f.link.get=async()=>batch([event(1,'segment.final','new','New capture')],'closed',true);
  await f.link.tick();assert.deepEqual(f.clipboard,['New capture']);
  pending.resolve(batch([event(1,'segment.final','old','Old capture')],'closed',true));await old;
  assert.deepEqual(f.clipboard,['New capture']);
});
function nativeShell(){
  const handlers={},app=new EventEmitter(),wc=new EventEmitter();wc.mainFrame={};wc.send=()=>{};
  const win=new EventEmitter();win.webContents=wc;win.isDestroyed=()=>false;
  const f=fixture(),controller=install({ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},
    app,getWindow:()=>win,get:f.link.get,post:f.link.post,native:f.native,clipboard:{writeText:text=>f.clipboard.push(text)}});
  return {...f,controller,handlers,app,win,wc};
}
test('IPC accepts only the main renderer; close, reload and quit revoke capture',async()=>{
  const f=nativeShell();assert.throws(()=>f.handlers['pinespeak:quick-capture']({sender:{}}),/desktop/);
  assert.equal(f.posts.length,0);
  await f.handlers['pinespeak:quick-capture']({sender:f.wc,senderFrame:f.wc.mainFrame});
  f.wc.emit('did-start-navigation',{},'file://index',false,true);assert.equal(f.controller.status().enabled,false);
  await f.controller.quick();f.wc.emit('render-process-gone');assert.equal(f.controller.status().enabled,false);
  await f.controller.quick();f.win.emit('closed');assert.equal(f.controller.status().enabled,false);
  await f.controller.quick();f.app.emit('before-quit');assert.equal(f.controller.status().enabled,false);
});
test('activity widget stays unfocusable, uses local content, exposes only own-sender stop and status',async()=>{
  const handlers={},instances=[];let stopCount=0;
  class FakeWindow extends EventEmitter{
    constructor(options){super();this.options=options;this.webContents=new EventEmitter();this.webContents.mainFrame={};this.webContents.send=(...args)=>{this.sent=args;};
      this.webContents.setWindowOpenHandler=fn=>{this.openHandler=fn;};instances.push(this);}
    isDestroyed(){return !!this.dead;}setBounds(value){this.bounds=value;}setAlwaysOnTop(){this.top=true;}
    showInactive(){this.inactive=true;}hide(){this.hidden=true;}destroy(){this.dead=true;this.emit('closed');}
    async loadFile(value){this.file=value;}
  }
  const widget=createWidget({BrowserWindow:FakeWindow,screen:{getCursorScreenPoint:()=>({x:800,y:600}),
    getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1040}})},
    ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},getStatus:()=>({enabled:true,state:'listening',mode:'live'}),onStop:()=>{stopCount++;}});
  widget.update({enabled:true,state:'listening',mode:'live'});
  const win=instances[0];assert.equal(win.options.focusable,false);assert.equal(win.options.webPreferences.sandbox,true);
  assert.equal(win.inactive,true);assert.equal(win.bounds.y,962);assert.match(win.file,/pinespeak-activity.html$/);
  assert.deepEqual(win.openHandler(),{action:'deny'});
  assert.throws(()=>handlers['pinespeak:activity-stop']({sender:{}}),/activity window/);assert.equal(stopCount,0);
  handlers['pinespeak:activity-stop']({sender:win.webContents,senderFrame:win.webContents.mainFrame});assert.equal(stopCount,1);
  assert.deepEqual(handlers['pinespeak:activity-status']({sender:win.webContents,senderFrame:win.webContents.mainFrame}),{enabled:true,state:'listening',mode:'live'});
  widget.destroy();assert.equal(win.dead,true);
});

test('top-level install binds lifecycle lazily before first authorized desktop capture',async()=>{
  const f=fixture(),handlers={},app=new EventEmitter();let win;
  const link=install({ipcMain:{handle:(n,h)=>{handlers[n]=h;}},app,getWindow:()=>win,
    get:f.link.get,post:f.link.post,native:f.native,clipboard:{writeText:()=>{}}});
  win=new EventEmitter();win.webContents=new EventEmitter();win.webContents.mainFrame={};win.webContents.send=()=>{};win.isDestroyed=()=>false;
  await handlers['pinespeak:quick-capture']({sender:win.webContents,senderFrame:win.webContents.mainFrame});
  handlers['pinespeak:live-status']({sender:win.webContents,senderFrame:win.webContents.mainFrame});
  assert.equal(win.listenerCount('closed'),1);assert.equal(win.webContents.listenerCount('did-start-navigation'),1);
  win.emit('closed');assert.equal(link.status().enabled,false);
  assert.equal(f.posts.at(-1).route,BASE+'/lease1/stop');
});
test('late widget page load cannot show a capture that has already stopped',()=>{
  const handlers={};let instance;
  class Window extends EventEmitter{
    constructor(){super();instance=this;this.shows=0;this.webContents=new EventEmitter();this.webContents.mainFrame={};this.webContents.send=()=>{};this.webContents.setWindowOpenHandler=()=>{};}
    isDestroyed(){return false;}setBounds(){}setAlwaysOnTop(){}showInactive(){this.shows++;}hide(){}destroy(){}async loadFile(){}
  }
  const widget=createWidget({BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1000}})},
    ipcMain:{handle:(n,h)=>{handlers[n]=h;}},getStatus:()=>({}),onStop:()=>{}});
  widget.update({enabled:true,state:'starting'});widget.update({enabled:false,state:'disabled'});
  const shows=instance.shows;instance.webContents.emit('did-finish-load');assert.equal(instance.shows,shows);widget.destroy();
});

test('leaving a field mid-phrase permanently invalidates that phrase even if focus later returns',async()=>{
  const f=fixture();await f.link.start('live');
  f.responses.push(batch([event(1,'segment.started','s1')]));await f.link.tick();
  f.focus('fieldB');await f.link.tick();f.focus('fieldA');
  f.responses.push(batch([event(2,'segment.final','s1','Moved mid phrase')]));await f.link.tick();
  assert.equal(f.insertions.length,0);assert.equal(f.link.pendingText(),'Moved mid phrase');
});
test('delivered state returns to listening and session history is bounded',async()=>{
  const f=fixture();await f.link.start('live');
  f.responses.push(batch([event(1,'segment.started','s1'),event(2,'segment.final','s1','Words')]));await f.link.tick();
  assert.equal(f.link.status().state,'delivered');f.advance(1801);await f.link.tick();assert.equal(f.link.status().state,'listening');
  const items=[];for(let i=0;i<1100;i++)items.push(event(i+3,'segment.final','old'+i,''));
  f.responses.push(batch(items));await f.link.tick();assert.equal(f.link.seen.size,1000);
  const started=[];for(let i=0;i<140;i++)started.push(event(i+1103,'segment.started','pending'+i));
  f.responses.push(batch(started));await f.link.tick();assert.equal(f.link.targets.size,128);
  f.advance(30001);f.link.status();assert.equal(f.link.targets.size,0);
  f.responses.push(batch([event(1,'segment.started','s1'),event(2,'segment.final','s1','Duplicate old words')]));await f.link.tick();
  assert.equal(f.insertions.length,1);
});

test('silence delay defaults, validates and persists without starting capture',async()=>{
  const f=fixture(),saved=[];f.link.writeSilence=value=>{saved.push(value);};
  assert.equal(f.link.status().silence_seconds,1.5);
  for(const value of [NaN,Infinity,-1,0.019,4.01,'1.5',true,null])assert.throws(()=>f.link.setSilence(value),/silence delay/);
  assert.equal(f.posts.length,0);
  await f.link.setSilence(0.02);await f.link.setSilence(4);
  assert.deepEqual(saved,[0.02,4]);assert.equal(f.link.status().silence_seconds,4);assert.equal(f.posts.length,0);
  await f.link.quick();assert.equal(f.posts[0].body.silence_seconds,4);await f.link.stop();
});
test('silence edits update active lease in order and a rejected update preserves the last setting',async()=>{
  const f=fixture();await f.link.quick();
  const first=f.link.setSilence(0.5),second=f.link.setSilence(2);
  await Promise.all([first,second]);
  assert.deepEqual(f.posts.slice(1).map(item=>item.body),[{silence_seconds:0.5},{silence_seconds:2}]);
  assert.ok(f.posts.slice(1).every(item=>item.route===BASE+'/lease1/settings'));
  assert.equal(f.link.status().silence_seconds,2);assert.equal(f.link.enabled,true);
  f.link.post=async()=>{throw Error('setting rejected');};
  await assert.rejects(f.link.setSilence(3),/rejected/);assert.equal(f.link.status().silence_seconds,2);
  await f.link.stop();
});
test('persisted preference is read safely and pending preference completes before capture starts',async()=>{
  const f=fixture(),persist=deferred();
  const link=new LiveLink({get:f.link.get,post:f.link.post,native:f.native,clipboard:{writeText:()=>{}},
    readSilence:()=>0.7,writeSilence:()=>persist.promise,schedule:()=>1,cancel:()=>{}});
  assert.equal(link.status().silence_seconds,0.7);
  const setting=link.setSilence(2.5),start=link.quick();assert.equal(link.state,'starting');
  assert.throws(()=>link.setSilence(3),/connect/);assert.equal(f.posts.length,0);
  persist.resolve();await setting;await start;
  assert.equal(f.posts[0].body.silence_seconds,2.5);await link.stop();
  const invalid=new LiveLink({get:f.link.get,post:f.link.post,native:f.native,readSilence:()=>99});
  assert.equal(invalid.status().silence_seconds,1.5);
});
test('immediate cancellation while waiting for preferences cannot start a later lease',async()=>{
  const f=fixture();const start=f.link.quick();await f.link.stop();await start;
  assert.equal(f.posts.length,0);assert.equal(f.link.enabled,false);assert.equal(f.link.mode,null);
});

test('focus diagnostics are fixed allowlisted messages and never expose provider data',()=>{
  assert.equal(focusFailure({code:'readonly_field',reason:'SECRET FIELD TEXT',url:'https://private'}).code,'readonly_field');
  assert.equal(focusFailure({code:'readonly_field',reason:'SECRET FIELD TEXT'}).reason,'The focused field reports that it is read-only.');
  assert.deepEqual(focusFailure({code:'PRIVATE DOCUMENT',reason:'SECRET FIELD TEXT'}),
    {code:'focus_unavailable',reason:'The focused application does not expose a writable text field.'});
});
test('failed focus probe reports a useful reason before speech, then clears on writable focus',async()=>{
  const f=fixture();f.native.probe=async()=>({ok:false,editable:false,code:'text_editability_unknown',reason:'PRIVATE FIELD'});
  await f.link.start('live');
  assert.equal(f.link.status().state,'waiting_for_text_field');
  assert.equal(f.link.status().focus_code,'text_editability_unknown');
  assert.match(f.link.status().focus_reason,/not confirmed/);
  assert.equal(JSON.stringify(f.link.status()).includes('PRIVATE FIELD'),false);
  assert.equal(f.insertions.length,0);
  f.native.probe=async()=>({ok:true,editable:true,target:'fieldA',point:{x:1,y:2}});
  await f.link.tick();
  assert.equal(f.link.status().state,'listening');assert.equal(f.link.status().focus_code,'');assert.equal(f.link.status().focus_reason,'');
  assert.equal(f.link.status().reason,'');assert.equal(f.insertions.length,0);
});
test('diagnostic focus recovery never flushes held text; only a new stable phrase is inserted',async()=>{
  const f=fixture();f.native.probe=async()=>({ok:false,code:'unsupported_text_control'});
  await f.link.start('live');
  f.responses.push(batch([event(1,'segment.started','s1'),event(2,'segment.final','s1','Held private words')]));await f.link.tick();
  assert.equal(f.link.pendingText(),'Held private words');assert.equal(f.insertions.length,0);
  assert.match(f.link.status().reason,/does not expose an editable/);
  f.native.probe=async()=>({ok:true,editable:true,target:'fieldA',point:{x:1,y:2}});
  await f.link.tick();assert.equal(f.link.status().state,'listening');assert.equal(f.link.pendingText(),'Held private words');
  assert.equal(f.insertions.length,0);
  f.responses.push(batch([event(3,'segment.started','s2'),event(4,'segment.final','s2','Fresh words')]));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'Fresh words '}]);
  assert.equal(f.link.pendingText(),'Held private words');
});
test('probe exceptions and popup blockers use safe diagnostics and cancellation drops late focus results',async()=>{
  const f=fixture();f.native.probe=async()=>{throw Error('SECRET PROVIDER DETAILS');};await f.link.start('live');
  assert.equal(f.link.status().focus_code,'accessibility_provider_error');
  assert.equal(JSON.stringify(f.link.status()).includes('SECRET'),false);
  f.link.setUiBlocked(true);await f.link.tick();assert.equal(f.link.status().focus_code,'pinebox_ui_active');
  await f.link.stop();assert.equal(f.link.status().focus_code,'');
  const g=fixture();await g.link.start('live');const pending=deferred();
  g.native.probe=()=>pending.promise;const tick=g.link.tick();await Promise.resolve();await g.link.stop();
  pending.resolve({ok:false,code:'readonly_field'});await tick;
  assert.equal(g.link.status().focus_code,'');assert.equal(g.link.status().state,'disabled');
});

test('finish stops live capture once, preserves its target and drains every final event page',async()=>{
  const f=fixture();await f.link.start('live');
  f.responses.push(batch([event(1,'segment.started','s1')]));await f.link.tick();
  const epoch=f.link.epoch;
  await Promise.all([f.link.finish(),f.link.finish()]);
  assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,1);
  assert.equal(f.link.epoch,epoch);assert.equal(f.cancelled(),0);
  assert.equal(f.link.cursor,1);assert.equal(f.link.targets.get('s1').target,'fieldA');
  assert.equal(f.link.status().enabled,true);assert.equal(f.link.status().finishing,true);
  assert.equal(f.link.status().state,'transcribing');
  f.responses.push(batch([event(2,'state',''),event(3,'segment.processing','s1')],'finishing',false));await f.link.tick();
  assert.equal(f.link.status().state,'transcribing');assert.equal(f.link.status().enabled,true);
  f.responses.push(batch([event(4,'segment.final','s1','The last words')],'closed',false));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'The last words '}]);
  assert.equal(f.link.status().enabled,true);assert.equal(f.link.status().state,'transcribing');
  f.responses.push(batch([event(5,'state','')],'closed',true));await f.link.tick();
  assert.equal(f.link.status().enabled,false);assert.equal(f.link.status().finishing,false);
  assert.equal(f.link.status().state,'delivered');assert.equal(f.link.status().mode,'live');
  await f.link.tick();assert.equal(f.insertions.length,1);assert.equal(f.timers.size,0);
  assert.equal(f.clipboard.length,0);
});
test('finish drains quick capture to the clipboard exactly once, without waiting for silence',async()=>{
  const f=fixture();await f.link.quick();await f.link.finish();
  f.responses.push(batch([event(1,'segment.final','s1','Captured before stop')],'finishing',false));await f.link.tick();
  assert.deepEqual(f.clipboard,[]);assert.equal(f.link.enabled,true);
  f.responses.push(batch([event(2,'segment.final','s2','Captured tail')],'closed',true));await f.link.tick();
  assert.deepEqual(f.clipboard,['Captured before stop Captured tail']);assert.equal(f.link.status().state,'copied');
  await f.link.finish();await f.link.tick();assert.equal(f.clipboard.length,1);
  assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,1);
});
test('finish does not retarget words when focus changes, and retains them for explicit copying',async()=>{
  const f=fixture();await f.link.start('live');
  f.responses.push(batch([event(1,'segment.started','s1')]));await f.link.tick();
  await f.link.finish();f.focus('fieldB');
  f.responses.push(batch([event(2,'segment.final','s1','Keep these words')],'closed',true));await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
  assert.equal(f.link.pendingText(),'Keep these words');assert.equal(f.link.status().state,'waiting_for_text_field');
  assert.equal(f.link.status().enabled,false);assert.match(f.link.status().reason,/Copy held words/);
});
test('finish without speech produces an honest terminal receipt',async()=>{
  for(const mode of ['live','clipboard']){
    const f=fixture();await f.link.start(mode);await f.link.finish();
    f.responses.push(batch([],'closed',true));await f.link.tick();
    assert.equal(f.link.status().state,'finished');assert.match(f.link.status().reason,/No speech captured/);
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);assert.equal(f.link.finishing,false);
  }
});
test('finish during connection cancels the pending start and closes any late lease',async()=>{
  const f=fixture(),pending=deferred();
  f.link.post=async(route,body)=>{f.posts.push({route,body});return route.endsWith('/start')?pending.promise:{};};
  const start=f.link.quick();await Promise.resolve();await Promise.resolve();
  await f.link.finish();pending.resolve({id:'lateLease'});await start;
  assert.equal(f.link.status().enabled,false);assert.equal(f.link.status().state,'disabled');
  if(f.posts.some(x=>x.route.endsWith('/start')))assert.equal(f.posts.at(-1).route,BASE+'/lateLease/stop');
  assert.equal(f.timers.size,0);assert.deepEqual(f.clipboard,[]);
});
test('unconfirmed finish drains to review without claiming insertion or clipboard success',async()=>{
  for(const mode of ['live','clipboard']){
    const f=fixture();await f.link.start(mode);
    if(mode==='live'){f.responses.push(batch([event(1,'segment.started','s1')]));await f.link.tick();}
    f.link.post=async()=>{throw Error('stop response lost');};
    await f.link.finish();assert.equal(f.link.finishing,true);assert.equal(f.link.status().state,'unavailable');
    f.advance(6000);
    f.responses.push(batch([event(2,'segment.final','s1','Unconfirmed words')],'closed',true));await f.link.tick();
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
    assert.equal(f.link.pendingText(),'Unconfirmed words');assert.equal(f.link.status().state,'unavailable');
    assert.equal(f.link.status().enabled,false);
  }
});
test('explicit cancellation while finishing still ignores a late transcript',async()=>{
  const f=fixture();await f.link.quick();await f.link.finish();
  const pending=deferred();f.link.get=()=>pending.promise;
  const poll=f.link.tick();await Promise.resolve();await f.link.stop();
  pending.resolve(batch([event(1,'segment.final','s1','Cancelled words')],'closed',true));await poll;
  assert.deepEqual(f.clipboard,[]);assert.equal(f.link.pendingText(),'');assert.equal(f.link.finishing,false);
});
test('a late failed finish response cannot change a new capture',async()=>{
  const f=fixture();await f.link.quick();const pending=deferred(),original=f.link.post;
  f.link.post=(route,body)=>route.endsWith('/stop')?pending.promise:original(route,body);
  const finish=f.link.finish();f.link.post=original;await f.link.stop();await f.link.quick();
  pending.reject(Error('old stop failed'));await finish;
  assert.equal(f.link.status().enabled,true);assert.equal(f.link.status().state,'listening');
  assert.equal(f.link.finishing,false);assert.equal(f.link.errorSeen,false);await f.link.stop();
});
test('activity IPC finishes capture, then X clears held words and dismisses the completed receipt',async()=>{
  const f=fixture(),handlers={},instances=[],app=new EventEmitter(),main=new EventEmitter();
  main.webContents=new EventEmitter();main.webContents.mainFrame={};main.webContents.send=()=>{};main.isDestroyed=()=>false;
  class Window extends EventEmitter{
    constructor(){super();this.webContents=new EventEmitter();this.webContents.mainFrame={};this.webContents.send=()=>{};this.webContents.setWindowOpenHandler=()=>{};instances.push(this);}
    isDestroyed(){return !!this.dead;}setBounds(){}setAlwaysOnTop(){}
    showInactive(){this.hidden=false;}hide(){this.hidden=true;}destroy(){this.dead=true;this.emit('closed');}async loadFile(){}
  }
  const controller=install({ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},getWindow:()=>main,
    app,BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1200,height:800}})},
    get:f.link.get,post:f.link.post,native:f.native,clipboard:{writeText:text=>f.clipboard.push(text)}});
  try{
    await controller.start('live');
    f.responses.push(batch([event(1,'segment.started','s1')]));await controller.tick();
    const widget=instances[0];
    await handlers['pinespeak:activity-stop']({sender:widget.webContents,senderFrame:widget.webContents.mainFrame});
    assert.equal(controller.enabled,true);assert.equal(controller.finishing,true);assert.equal(f.cancelled(),0);
    f.focus('fieldB');f.responses.push(batch([event(2,'segment.final','s1','Review this tail')],'closed',true));await controller.tick();
    assert.equal(controller.pendingText(),'Review this tail');assert.equal(widget.hidden,false);
    await handlers['pinespeak:activity-stop']({sender:widget.webContents,senderFrame:widget.webContents.mainFrame});
    assert.equal(widget.hidden,true);assert.equal(controller.pendingText(),'');
    assert.equal(controller.status().state,'disabled');assert.equal(controller.status().queued_chars,0);
    await controller.setSilence(2);assert.equal(widget.hidden,true);
    widget.webContents.emit('did-finish-load');assert.equal(widget.hidden,true);
    assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,1);
  }finally{controller.destroy();}
});

const BUTTON_BASE='/api/pinespeak/button-link';
const buttonEvent=(id,type,sid,extra={})=>({id,event:type,payload:{segment_id:sid,session_id:sid,...extra}});
function buttonBatch(items,{time=10,state='ready',closed=false}={}){
  return {items,next_cursor:items.at(-1)?.id||0,server_time:time,state,closed};
}
test('physical liveSpeak arms only this computer and never starts RTC or changes the clipboard',async()=>{
  const a=fixture(),b=fixture();
  assert.equal(a.link.status().live_speak_enabled,false);assert.equal(b.link.status().live_speak_enabled,false);
  await a.link.setLiveSpeakEnabled(true);
  assert.equal(a.posts.length,1);assert.equal(a.posts[0].route,BUTTON_BASE+'/start');
  assert.equal(typeof a.posts[0].body.client_instance,'string');
  assert.notEqual(a.link.clientInstance,b.link.clientInstance);
  assert.equal(a.link.status().live_speak_enabled,true);assert.equal(a.link.status().state,'armed');
  assert.equal(a.link.status().live_speak_active,false);
  assert.equal(b.link.status().live_speak_enabled,false);assert.deepEqual(b.posts,[]);
  assert.deepEqual(a.clipboard,[]);assert.deepEqual(a.insertions,[]);
  await a.link.setLiveSpeakEnabled(false);assert.equal(a.posts.at(-1).route,BUTTON_BASE+'/lease1/stop');
  assert.equal(a.link.status().live_speak_enabled,false);
});
test('a pause runs out on the bubble until speech or the end of the recording',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(1000);
  f.responses.push({...buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.7})],{time:11}),pause:null});await f.link.tick();
  assert.equal(f.link.status().pause,null);
  const pause={session_id:'sd1',since:11,seconds:1.5,remaining:1.2};
  f.responses.push({...buttonBatch([],{time:11.3}),pause});await f.link.tick();
  assert.deepEqual(f.link.status().pause,{key:'sd1:11',remaining_ms:1200,total_ms:1500});
  f.advance(200);assert.equal(f.link.status().pause.remaining_ms,1000);
  f.responses.push({...buttonBatch([],{time:11.5}),pause:null});await f.link.tick();assert.equal(f.link.status().pause,null);
  for(const bad of [{...pause,remaining:9},{...pause,seconds:'x'},{...pause,session_id:'other'}]){f.responses.push({...buttonBatch([],{time:11.6}),pause:bad});await f.link.tick();assert.equal(f.link.status().pause,null);}
  f.responses.push({...buttonBatch([buttonEvent(2,'recording.stopped','sd1')],{time:12}),pause});await f.link.tick();
  assert.equal(f.link.status().state,'transcribing');assert.equal(f.link.status().pause,null);await f.link.stop();
});
test('physical start pins a field at the observed button time and inserts its saved transcript once',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.7})],{time:11}));await f.link.tick();
  assert.equal(f.link.status().live_speak_active,true);assert.equal(f.link.targets.get('sd1').target,'fieldA');
  assert.equal(f.link.status().state,'listening');
  f.advance(300);f.responses.push(buttonBatch([buttonEvent(2,'recording.stopped','sd1')],{time:11.3}));await f.link.tick();
  assert.equal(f.link.status().state,'transcribing');
  f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','sd1',{text:'From the physical button'})],{time:11.3}));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'From the physical button '}]);
  assert.equal(f.link.status().state,'delivered');assert.equal(f.link.status().live_speak_enabled,true);
  assert.equal(f.link.status().live_speak_active,false);assert.deepEqual(f.clipboard,[]);
  f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','sd1',{text:'Duplicate'})]));await f.link.tick();
  assert.equal(f.insertions.length,1);await f.link.stop();
});
test('physical focus timing uses server event age, not matching clocks, and rejects a late/new field',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:50000.7})],{time:50001}));await f.link.tick();
  assert.equal(f.link.targets.get('sd1').target,'fieldA');await f.link.stop();
  const g=fixture();await g.link.setLiveSpeakEnabled(true);g.advance(1000);g.focus('fieldB');
  g.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.5})],{time:11}));await g.link.tick();
  assert.equal(g.link.targets.get('sd1').target,null);
  g.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd1',{text:'Started in another field'})]));await g.link.tick();
  assert.deepEqual(g.insertions,[]);assert.deepEqual(g.clipboard,['Started in another field']);assert.equal(g.link.pendingText(),'');await g.link.stop();
});
test('physical recordings stay pinned beyond thirty seconds only while focus is continuously verified',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.7})],{time:11}));await f.link.tick();
  for(let i=0;i<35;i++){f.advance(1000);await f.link.tick();}
  f.link.status();assert.equal(f.link.targets.get('sd1').target,'fieldA');
  f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd1',{text:'A longer recording'})]));await f.link.tick();
  assert.equal(f.insertions.length,1);await f.link.stop();
  const g=fixture();await g.link.setLiveSpeakEnabled(true);g.advance(1000);
  g.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.7})],{time:11}));await g.link.tick();
  g.focus('fieldB');await g.link.tick();g.focus('fieldA');await g.link.tick();
  g.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd1',{text:'Changed mid recording'})]));await g.link.tick();
  assert.deepEqual(g.insertions,[]);assert.deepEqual(g.clipboard,['Changed mid recording']);assert.equal(g.link.pendingText(),'');await g.link.stop();
});
test('physical link never types a historical final without a corresponding new button start',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);
  f.responses.push(buttonBatch([buttonEvent(1,'transcript.final','old',{text:'Historical recording'})]));await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.equal(f.link.pendingText(),'');
  assert.deepEqual(f.clipboard,[]);await f.link.stop();
});
test('physical link disarm and widget X stop only the watch, never the Clip recording',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.7})],{time:11}));await f.link.tick();
  const pending=deferred();f.link.get=()=>pending.promise;const poll=f.link.tick();await Promise.resolve();
  await f.link.finish();pending.resolve(buttonBatch([buttonEvent(2,'transcript.final','sd1',{text:'Late text'})]));await poll;
  assert.equal(f.posts.at(-1).route,BUTTON_BASE+'/lease1/stop');
  assert.ok(f.posts.every(x=>!x.route.includes('/record/')&&!x.route.includes('/live-link/')));
  assert.deepEqual(f.insertions,[]);assert.equal(f.link.status().enabled,false);
});
test('physical heartbeat uses its own lease and disconnection blocks pending delivery',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(5001);await f.link.tick();
  assert.equal(f.posts.at(-1).route,BUTTON_BASE+'/lease1/heartbeat');
  f.responses.push(buttonBatch([buttonEvent(1,'error','',{reason:'disconnected'})],{closed:true,state:'error'}));await f.link.tick();
  assert.equal(f.link.status().enabled,false);assert.equal(f.link.status().state,'unavailable');
  assert.equal(f.timers.size,0);assert.deepEqual(f.insertions,[]);
});
test('physical lease conflicts and cancellation during arm cannot link another computer implicitly',async()=>{
  const f=fixture();f.link.post=async()=>{throw Error('Another computer is linked');};
  await assert.rejects(f.link.setLiveSpeakEnabled(true),/Another computer/);
  assert.equal(f.link.status().live_speak_enabled,false);
  const g=fixture(),pending=deferred();g.link.post=async(route,body)=>{
    g.posts.push({route,body});return route.endsWith('/start')?pending.promise:{};
  };
  const start=g.link.setLiveSpeakEnabled(true);
  for(let i=0;i<8;i++)await Promise.resolve();
  await g.link.setLiveSpeakEnabled(false);pending.resolve({id:'lateButtonLease'});await start;
  assert.equal(g.link.status().live_speak_enabled,false);
  assert.equal(g.posts.at(-1).route,BUTTON_BASE+'/lateButtonLease/stop');
  assert.equal(g.timers.size,0);
});
test('physical arming IPC accepts only the owning desktop renderer',async()=>{
  const f=nativeShell();
  assert.throws(()=>f.handlers['pinespeak:livespeak-set-enabled']({sender:{}},true),/desktop/);
  await assert.rejects(f.handlers['pinespeak:livespeak-set-enabled']({sender:f.wc,senderFrame:f.wc.mainFrame},'true'),/enabled/);
  await f.handlers['pinespeak:livespeak-set-enabled']({sender:f.wc,senderFrame:f.wc.mainFrame},true);
  assert.equal(f.controller.status().live_speak_enabled,true);
  f.win.emit('closed');assert.equal(f.controller.status().live_speak_enabled,false);
});

test('a closed physical lease cannot deliver an earlier final in the same event page',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd1',{started_at:10.7})],{time:11}));await f.link.tick();
  f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd1',{text:'Do not insert after disconnect'}),buttonEvent(3,'error','')],{closed:true,state:'error'}));
  await f.link.tick();assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
  assert.equal(f.link.status().live_speak_enabled,false);assert.equal(f.link.status().state,'unavailable');
});

test('a closed physical lease page is rejected before the final page',async()=>{
  const f=fixture();await f.link.setLiveSpeakEnabled(true);
  f.responses.push(buttonBatch([],{closed:false,state:'closed',more:true}));await f.link.tick();
  assert.equal(f.link.status().enabled,false);assert.equal(f.timers.size,0);assert.deepEqual(f.insertions,[]);
});


function activityHarness(options={}){
  const handlers={},instances=[],blocks=[],timers=new Map(),screen=new EventEmitter();let nextTimer=0,stops=0;
  let state=options.state||{enabled:true,state:'listening',mode:'live'};
  screen.area=options.area||{x:0,y:0,width:1920,height:1040};
  screen.getCursorScreenPoint=()=>({x:700,y:300});
  screen.getDisplayNearestPoint=point=>{screen.lastPoint=point;return {workArea:screen.area};};
  class Window extends EventEmitter{
    constructor(value){super();this.options=value;this.webContents=new EventEmitter();this.webContents.mainFrame={};
      this.sent=[];this.webContents.send=(...args)=>this.sent.push(args);this.webContents.setWindowOpenHandler=()=>{};
      this.hidden=true;this.shows=0;instances.push(this);}
    isDestroyed(){return !!this.dead;}setBounds(value){this.bounds=value;}setAlwaysOnTop(){}
    showInactive(){this.hidden=false;this.shows++;}hide(){this.hidden=true;}
    destroy(){this.dead=true;this.emit('closed');}async loadFile(){}
  }
  const widget=createWidget({BrowserWindow:Window,screen,ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},
    getStatus:()=>state,onStop:()=>{stops++;},onHistoryOpen:value=>blocks.push(value),
    schedule:callback=>{timers.set(++nextTimer,callback);return nextTimer;},cancel:id=>timers.delete(id),
    ...options});
  widget.update(state);
  const win=instances[0],event=win?{sender:win.webContents,senderFrame:win.webContents.mainFrame}:null;
  return {handlers,instances,blocks,timers,screen,widget,win,event,Window,stops:()=>stops,
    update:value=>{state=value;widget.update(state);}};
}

test('activity history expands upward without focus, stays visible after capture, and closes without stopping',()=>{
  const f=activityHarness();
  try{
    const bottom=f.win.bounds.y+f.win.bounds.height;
    assert.deepEqual(f.handlers['pinespeak:activity-history-open'](f.event),{open:true});
    assert.deepEqual(f.blocks,[true]);assert.equal(f.win.options.focusable,false);
    assert.equal(f.win.bounds.width,380);assert.equal(f.win.bounds.height,430);
    assert.equal(f.win.bounds.y+f.win.bounds.height,bottom);assert.equal(f.stops(),0);
    f.update({enabled:false,state:'copied',mode:'clipboard'});
    assert.equal(f.win.hidden,false);assert.equal(f.timers.size,0);
    f.win.webContents.emit('did-finish-load');
    assert.deepEqual(f.win.sent.findLast(x=>x[0]==='pinespeak:activity-history-state')[1],{open:true});
    assert.deepEqual(f.handlers['pinespeak:activity-history-close'](f.event),{open:false});
    assert.deepEqual(f.blocks,[true,false]);assert.equal(f.win.bounds.height,58);assert.equal(f.stops(),0);
    assert.equal(f.timers.size,1);[...f.timers.values()][0]();assert.equal(f.win.hidden,true);
  }finally{f.widget.destroy();}
});

test('history remains on its chosen monitor, clamps to a small work area and releases its blocker on crash',()=>{
  const area={x:-320,y:50,width:320,height:220},f=activityHarness({area});
  try{
    f.widget.target({x:-200,y:100});
    f.handlers['pinespeak:activity-history-open'](f.event);
    assert.equal(f.win.bounds.width,296);assert.equal(f.win.bounds.height,180);
    assert.ok(f.win.bounds.x>=area.x&&f.win.bounds.x+f.win.bounds.width<=area.x+area.width);
    assert.ok(f.win.bounds.y>=area.y&&f.win.bounds.y+f.win.bounds.height<=area.y+area.height);
    f.widget.target({x:1500,y:100});assert.equal(f.screen.lastPoint.x,-200);
    f.screen.area={x:0,y:0,width:210,height:150};f.screen.emit('display-metrics-changed');
    assert.ok(f.win.bounds.x>=0&&f.win.bounds.x+f.win.bounds.width<=210);
    assert.ok(f.win.bounds.y>=0&&f.win.bounds.y+f.win.bounds.height<=150);
    f.win.webContents.emit('render-process-gone');
    assert.deepEqual(f.blocks,[true,false]);assert.equal(f.win.hidden,true);assert.equal(f.win.dead,true);
    f.update({enabled:true,state:'listening',mode:'live'});
    assert.equal(f.instances.length,2);assert.equal(f.instances[1].bounds.height,58);
    assert.equal(f.instances[1].options.focusable,false);assert.equal(f.instances[1].hidden,false);
    const shows=f.instances[1].shows;f.win.webContents.emit('did-finish-load');
    assert.equal(f.instances[1].shows,shows);
  }finally{f.widget.destroy();}
  assert.equal(f.screen.listenerCount('display-metrics-changed'),0);
});

test('all activity IPC requires the owning main frame, never an iframe or missing frame',async()=>{
  const f=activityHarness({getHistory:async()=>({items:[],total:0}),copyHistory:async()=>({copied:true})});
  try{
    for(const [name,handler]of Object.entries(f.handlers)){
      for(const event of [{sender:{}},{sender:f.win.webContents},{sender:f.win.webContents,senderFrame:{}}]){
        await assert.rejects(async()=>handler(event,name.endsWith('-copy')?'capture:id':undefined),/activity window/);
      }
    }
    assert.deepEqual(f.blocks,[]);assert.equal(f.stops(),0);
    const main=nativeShell();
    await assert.rejects(async()=>main.handlers['pinespeak:quick-capture']({sender:main.wc,senderFrame:{}}),/desktop/);
    assert.equal(main.posts.length,0);main.controller.destroy();
  }finally{f.widget.destroy();}
});

test('history listing validates bounds, limits concurrent reads and rejects a late page after close',async()=>{
  const pending=deferred(),calls=[],f=activityHarness({getHistory:value=>{calls.push(value);return pending.promise;}});
  try{
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-list'](f.event),/Open transcript history/);
    f.handlers['pinespeak:activity-history-open'](f.event);
    for(const value of [null,[],{limit:0},{limit:51},{limit:1.5},{offset:-1},{offset:1000001},{q:'x'.repeat(201)},{q:{}}])
      await assert.rejects(()=>f.handlers['pinespeak:activity-history-list'](f.event,value),/valid history pagination/);
    assert.equal(calls.length,0);
    const first=f.handlers['pinespeak:activity-history-list'](f.event);
    const second=f.handlers['pinespeak:activity-history-list'](f.event,{limit:5,offset:10,q:'garden'});
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-list'](f.event),/still loading/);
    assert.deepEqual(calls,[{limit:30,offset:0,q:''},{limit:5,offset:10,q:'garden'}]);
    f.handlers['pinespeak:activity-history-close'](f.event);
    pending.resolve({items:[],total:0});
    await assert.rejects(first,/was closed/);await assert.rejects(second,/was closed/);
    assert.equal(f.stops(),0);
  }finally{f.widget.destroy();}
});

function installedHistoryHarness(){
  const f=fixture(),ui=activityHarness();ui.widget.destroy();
  const main=new EventEmitter(),app=new EventEmitter(),handlers={},reads=[];
  main.webContents=new EventEmitter();main.webContents.mainFrame={};main.webContents.send=()=>{};main.isDestroyed=()=>false;
  const item={id:'capture:saved-1',kind:'capture',source:'quick_clipboard',title:'Saved thought',
    text:'Full saved text\nwith another line. ',saved_at:'2026-12-25T12:00:00Z',capture_id:'saved-1',
    recording_id:null,audio_available:false,transcript_ready:true,status:'ready',completion:'partial'};
  let detail=async()=>({...item});
  const controller=install({ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},getWindow:()=>main,app,
    BrowserWindow:ui.Window,screen:ui.screen,native:f.native,clipboard:{writeText:text=>f.clipboard.push(text)},
    post:f.link.post,get:async route=>{
      if(route.startsWith('/api/pinespeak/history')){
        reads.push(route);
        if(route.includes('?'))return {items:[{...item,text:'v'.repeat(5000),secret:'must not cross IPC'}],total:1};
        return detail();
      }
      return f.link.get(route);
    }});
  controller.schedule=f.link.schedule;controller.cancel=f.link.cancel;
  return {...f,controller,main,handlers,reads,item,
    setDetail:value=>{detail=value;},widget:()=>ui.instances.at(-1),
    event:()=>({sender:ui.instances.at(-1).webContents,senderFrame:ui.instances.at(-1).webContents.mainFrame})};
}

test('installed history copies only authoritative full text after explicit valid-ID click',async()=>{
  const f=installedHistoryHarness();
  try{
    await f.controller.start('live');
    const event=f.event();f.handlers['pinespeak:activity-history-open'](event);
    assert.equal(f.controller.uiBlocked,true);assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.reads,[]);
    const page=await f.handlers['pinespeak:activity-history-list'](event,{limit:30,offset:0,q:'a & b'});
    assert.equal(page.items[0].text.length,4000);assert.equal(page.items[0].secret,undefined);
    assert.equal(page.items[0].status,'ready');assert.equal(page.items[0].completion,'partial');
    assert.equal(f.reads[0],'/api/pinespeak/history?limit=30&offset=0&q=a%20%26%20b');
    assert.deepEqual(f.clipboard,[]);
    for(const id of ['../x','capture:../../x','recording:','https://bad','capture:'+'x'.repeat(81),{'id':'capture:saved-1',text:'injected'}])
      await assert.rejects(()=>f.handlers['pinespeak:activity-history-copy'](event,id),/Choose a saved transcript/);
    assert.equal(f.reads.length,1);
    const result=await f.handlers['pinespeak:activity-history-copy'](event,'capture:saved-1');
    assert.deepEqual(result,{copied:true,id:'capture:saved-1'});
    assert.deepEqual(f.clipboard,[f.item.text]);
    assert.equal(f.reads.at(-1),'/api/pinespeak/history/capture%3Asaved-1');
    assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
  }finally{f.controller.destroy();}
});

test('history close invalidates a pending copy and disallows overlapping or mismatched copies',async()=>{
  const f=installedHistoryHarness(),pending=deferred();
  try{
    await f.controller.start('live');const event=f.event();
    f.handlers['pinespeak:activity-history-open'](event);f.setDetail(()=>pending.promise);
    const copy=f.handlers['pinespeak:activity-history-copy'](event,'capture:saved-1');
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-copy'](event,'capture:saved-1'),/already being copied/);
    f.handlers['pinespeak:activity-history-close'](event);
    pending.resolve({...f.item});await assert.rejects(copy,/closed before copying/);
    assert.deepEqual(f.clipboard,[]);assert.equal(f.controller.enabled,true);
    f.handlers['pinespeak:activity-history-open'](event);
    f.setDetail(async()=>({...f.item,id:'capture:other'}));
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-copy'](event,'capture:saved-1'),/no transcript/);
    f.setDetail(async()=>({...f.item,text:''}));
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-copy'](event,'capture:saved-1'),/no transcript/);
    f.setDetail(async()=>{throw Error('Synthetic disconnected service');});
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-copy'](event,'capture:saved-1'),/Synthetic disconnected/);
    assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});

test('opening history holds an active phrase, closing does not stop capture or flush it into a field',async()=>{
  const f=installedHistoryHarness();
  try{
    await f.controller.start('live');const event=f.event();
    f.responses.push(batch([eventFactory(1,'segment.started','before')]));await f.controller.tick();
    f.controller.setUiBlocked(true,'other-popup');
    f.handlers['pinespeak:activity-history-open'](event);
    f.responses.push(batch([eventFactory(2,'segment.final','before','Held while browsing history')]));await f.controller.tick();
    assert.deepEqual(f.insertions,[]);assert.equal(f.controller.pendingText(),'Held while browsing history');
    f.handlers['pinespeak:activity-history-close'](event);
    assert.equal(f.controller.uiBlocked,true);assert.equal(f.controller.enabled,true);
    f.controller.setUiBlocked(false,'other-popup');assert.equal(f.controller.uiBlocked,false);
    await f.controller.tick();assert.deepEqual(f.insertions,[]);
    assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
    f.responses.push(batch([eventFactory(3,'segment.started','after'),eventFactory(4,'segment.final','after','New phrase')]));await f.controller.tick();
    assert.deepEqual(f.insertions,[{target:'fieldA',text:'New phrase '}]);
  }finally{f.controller.destroy();}
});
function eventFactory(...args){return event(...args);}

test('widget X while History is open dismisses without finishing; main navigation still stops capture',async()=>{
  const f=installedHistoryHarness();
  try{
    await f.controller.start('live');const event=f.event();
    f.handlers['pinespeak:activity-history-open'](event);
    await f.handlers['pinespeak:activity-stop'](event);
    assert.equal(f.controller.finishing,false);assert.equal(f.controller.enabled,true);
    assert.equal(f.widget().hidden,true);assert.equal(f.controller.uiBlocked,false);
    assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
    f.main.webContents.emit('did-start-navigation',{},'file://index',false,true);
    assert.equal(f.controller.enabled,false);assert.equal(f.controller.uiBlocked,false);
    assert.equal(f.widget().hidden,true);
    assert.deepEqual(f.widget().sent.findLast(x=>x[0]==='pinespeak:activity-history-state')[1],{open:false});
  }finally{f.controller.destroy();}
});


test('history save warnings remain visible without preventing quick copy or direct dictation',async()=>{
  const f=fixture();await f.link.quick();
  f.responses.push(batch([{id:1,event:'history.warning',payload:{reason:'history_save_failed',message:'unsafe provider detail'}},
    event(2,'segment.final','quick','Still useful words')],'closed',true));
  await f.link.tick();
  assert.deepEqual(f.clipboard,['Still useful words']);assert.equal(f.link.status().state,'copied');
  assert.match(f.link.status().history_warning,/could not be saved to History/);
  assert.doesNotMatch(f.link.status().history_warning,/unsafe provider/);assert.equal(f.link.errorSeen,false);
  await f.link.quick();assert.equal(f.link.status().history_warning,'');await f.link.stop();
  const g=fixture();await g.link.start('live');
  g.responses.push(batch([event(1,'segment.started','live'),
    {id:2,event:'history.warning',payload:{reason:'history_save_failed'}},event(3,'segment.final','live','Useful dictation')]));
  await g.link.tick();assert.deepEqual(g.insertions,[{target:'fieldA',text:'Useful dictation '}]);
  assert.match(g.link.status().history_warning,/could not be saved/);assert.equal(g.link.errorSeen,false);await g.link.stop();
});


test('public Live Link arms physical watching quietly through UI blockers and missing focus',async()=>{
  const f=fixture();f.focus(null);f.link.setUiBlocked(true,'menu');
  const ui=activityHarness({state:f.link.status()});f.link.notify=state=>ui.update(state);
  try{
    await f.link.setEnabled(true);
    assert.equal(f.posts[0].route,BUTTON_BASE+'/start');assert.equal(f.link.status().state,'armed');
    assert.equal(f.link.status().activity_visible,false);assert.equal(ui.instances.length,0);
    assert.equal(f.link.status().live_speak_enabled,true);assert.equal(f.link.status().button_supported,true);
    await f.link.setEnabled(true);assert.equal(f.posts.length,1);
    for(let i=0;i<3;i++){f.advance(1000);await f.link.tick();}
    assert.equal(ui.instances.length,0);assert.equal(f.link.status().state,'armed');
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
    await f.link.setEnabled(false);assert.equal(f.link.mode,null);
    await assert.rejects(f.link.setEnabled('true'),/enabled/);
  }finally{ui.widget.destroy();await f.link.stop();}
});

test('button startup errors never create an activity window and keep error in status',async()=>{
  for(const prepare of [false,true]){
    const f=fixture(),ui=activityHarness({state:f.link.status()});f.link.notify=state=>ui.update(state);
    if(prepare){f.link.clipboard=null;f.native.prepare=async()=>{throw Error('Adapter unavailable');};}
    else f.link.post=async()=>{throw Error('Service unavailable');};
    try{
      await assert.rejects(f.link.setEnabled(true),/unavailable/);
      assert.equal(f.link.status().enabled,false);assert.equal(f.link.status().state,'error');
      assert.equal(f.link.status().activity_visible,false);assert.equal(ui.instances.length,0);
    }finally{ui.widget.destroy();}
  }
});

test('button-only clipboard clients arm without native helpers and copy exact text once',async()=>{
  const f=fixture();f.native.capability=()=>({supported:false,reason:'No native adapter'});
  const ui=activityHarness({state:f.link.status()});f.link.notify=state=>ui.update(state);
  try{
    await f.link.setEnabled(true);
    assert.equal(f.prepared(),0);assert.equal(f.probed(),0);assert.equal(ui.instances.length,0);
    assert.equal(f.link.status().supported,false);assert.equal(f.link.status().button_supported,true);
    const text='  Clipboard fallback\nkeeps\tall whitespace.  ';
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10})]));await f.link.tick();
    assert.equal(ui.instances.length,1);assert.equal(ui.instances[0].hidden,false);
    f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd',{text})]));await f.link.tick();
    assert.deepEqual(f.clipboard,[text]);assert.equal(f.link.status().state,'copied');
    assert.equal(f.link.status().activity_visible,true);assert.equal(f.link.status().enabled,true);
    f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','sd',{text:'duplicate'})]));await f.link.tick();
    assert.deepEqual(f.clipboard,[text]);f.advance(2201);await f.link.tick();
    assert.equal(f.link.status().state,'armed');assert.equal(f.link.status().activity_visible,false);
    assert.equal(ui.instances[0].hidden,true);assert.equal(f.link.status().enabled,true);
  }finally{ui.widget.destroy();await f.link.stop();}
});

test('a failed insertion or long physical transcript uses exact clipboard fallback without retry',async()=>{
  for(const scenario of ['failure','throw','long']){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10.7})],{time:11}));await f.link.tick();
    let calls=0;
    f.native.insert=async()=>{calls++;if(scenario==='throw')throw Error('uncertain');return {ok:false};};
    const text=scenario==='long'?'Line\n'+'x'.repeat(15000)+'\tEnd ':'Exact\ntext\twith spacing ';
    f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd',{text})]));await f.link.tick();
    assert.deepEqual(f.clipboard,[text]);assert.equal(f.link.status().copied,true);
    assert.equal(calls,scenario==='long'?0:1);
    f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','sd',{text})]));await f.link.tick();
    assert.deepEqual(f.clipboard,[text]);await f.link.stop();
  }
});

test('clipboard failure retains exact text for review briefly without repeated writes',async()=>{
  const f=fixture();f.focus(null);let copies=0;
  f.link.clipboard={writeText:()=>{copies++;throw Error('locked');}};
  await f.link.setEnabled(true);
  const text='  Keep\nthis exact transcript. ';
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10}),
    buttonEvent(2,'transcript.final','sd',{text})]));await f.link.tick();
  assert.equal(copies,1);assert.equal(f.link.pendingText(),text);
  assert.equal(f.link.status().state,'error');assert.equal(f.link.status().activity_visible,true);
  f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','sd',{text})]));await f.link.tick();
  assert.equal(copies,1);f.advance(4501);await f.link.tick();
  assert.equal(f.link.status().activity_visible,false);assert.equal(f.link.status().state,'armed');
  assert.equal(f.link.pendingText(),text);await f.link.stop();
});

test('watch waiting/reset stays enabled, clears pins and rejects all prior-generation delivery',async()=>{
  const f=fixture();f.link.post=async(route,body)=>{f.posts.push({route,body});return route.endsWith('/start')?{id:'lease1',state:'waiting'}:{};};
  await f.link.setEnabled(true);assert.equal(f.link.status().state,'waiting');assert.equal(f.link.status().activity_visible,false);
  f.responses.push(buttonBatch([],{state:'armed'}));await f.link.tick();
  f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','old',{started_at:10.7})],{time:11,state:'listening'}));await f.link.tick();
  assert.equal(f.link.targets.size,1);
  f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','old',{text:'Never deliver this'}),
    {id:3,event:'watch.reset',payload:{state:'waiting'}}],{state:'waiting'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.targets.size,0);assert.equal(f.link.status().live_speak_active,false);
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
  f.advance(5000);f.responses.push(buttonBatch([],{state:'waiting'}));await f.link.tick();
  assert.equal(f.link.status().state,'waiting');assert.equal(f.link.status().activity_visible,false);
  assert.equal(f.posts.at(-1).route,BUTTON_BASE+'/lease1/heartbeat');
  f.responses.push(buttonBatch([buttonEvent(4,'transcript.final','old',{text:'Still never deliver'})],{state:'armed'}));await f.link.tick();
  assert.equal(f.link.status().state,'armed');assert.deepEqual(f.clipboard,[]);
  f.advance(1000);f.responses.push(buttonBatch([buttonEvent(5,'recording.started','new',{started_at:16.7}),
    buttonEvent(6,'transcript.final','new',{text:'New recording'})],{time:17,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'New recording '}]);await f.link.stop();
});

test('idle loss stays quiet while an actual recording failure has a bounded receipt',async()=>{
  for(const active of [false,true]){
    const f=fixture(),ui=activityHarness({state:f.link.status()});f.link.notify=state=>ui.update(state);
    try{
      await f.link.setEnabled(true);
      if(active){f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10})]));await f.link.tick();}
      f.link.get=async()=>{throw Object.assign(Error('Lease gone'),{status:404});};await f.link.tick();
      assert.equal(f.link.enabled,false);assert.equal(f.link.status().activity_visible,active);
      assert.equal(ui.instances.length,active?1:0);
      if(active){
        assert.equal(ui.timers.size,1);[...ui.timers.values()][0]();
        assert.equal(ui.instances[0].hidden,true);f.advance(4501);ui.update(f.link.status());
        assert.equal(ui.instances[0].hidden,true);
      }
    }finally{ui.widget.destroy();}
  }
});

test('button receipt hides on its deadline while explicit History stays open and never disarms',async()=>{
  const f=fixture(),ui=activityHarness({state:f.link.status()});f.link.notify=state=>ui.update(state);
  try{
    await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10.7}),
      buttonEvent(2,'transcript.final','sd',{text:'Words'})],{time:11}));await f.link.tick();
    const win=ui.instances[0],event={sender:win.webContents,senderFrame:win.webContents.mainFrame};
    assert.equal(win.hidden,false);assert.equal(ui.timers.size,1);
    ui.handlers['pinespeak:activity-history-open'](event);
    assert.equal(ui.timers.size,0);f.advance(2201);await f.link.tick();
    assert.equal(win.hidden,false);assert.equal(win.bounds.height,430);assert.equal(f.link.enabled,true);
    ui.handlers['pinespeak:activity-history-close'](event);
    assert.equal(win.hidden,true);assert.equal(f.link.enabled,true);assert.equal(ui.stops(),0);
    assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
  }finally{ui.widget.destroy();await f.link.stop();}
});

test('cancel during uncertain physical insertion prevents a later automatic clipboard write',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10.7})],{time:11}));await f.link.tick();
  const pending=deferred();f.native.insert=()=>pending.promise;
  f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','sd',{text:'Cancelled text'})]));
  const poll=f.link.tick();for(let i=0;i<8;i++)await Promise.resolve();
  await f.link.stop();pending.resolve({ok:false});await poll;
  assert.deepEqual(f.clipboard,[]);assert.equal(f.link.enabled,false);
});

test('new public Live Link IPC selects physical watching and rejects nonboolean values',async()=>{
  const f=nativeShell(),event={sender:f.wc,senderFrame:f.wc.mainFrame};
  try{
    await assert.rejects(async()=>f.handlers['pinespeak:live-set-enabled'](event,'true'),/enabled/);
    await f.handlers['pinespeak:live-set-enabled'](event,true);
    assert.equal(f.posts[0].route,BUTTON_BASE+'/start');assert.equal(f.controller.mode,'button');
    assert.equal(f.controller.status().activity_visible,false);
  }finally{f.controller.destroy();}
});


test('receipt for an earlier recording returns to the next active recording after its deadline',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','first',{started_at:10.7}),
    buttonEvent(2,'recording.stopped','first')],{time:11}));await f.link.tick();
  f.advance(300);
  f.responses.push(buttonBatch([buttonEvent(3,'recording.started','second',{started_at:11.2}),
    buttonEvent(4,'transcript.final','first',{text:'First recording'})],{time:11.3}));await f.link.tick();
  assert.equal(f.link.status().state,'delivered');assert.equal(f.link.status().live_speak_active,true);
  f.advance(2201);await f.link.tick();
  assert.equal(f.link.status().state,'listening');assert.equal(f.link.status().activity_visible,true);
  assert.equal(f.link.status().activity_ttl_ms,0);assert.equal(f.link.targets.size,1);await f.link.stop();
});

test('native preparation failure permits exact clipboard fallback without repeated adapter calls',async()=>{
  const f=fixture();let prepared=0;
  f.native.prepare=async()=>{prepared++;throw Error('Build unavailable');};
  await f.link.setEnabled(true);assert.equal(prepared,1);assert.equal(f.probed(),0);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10}),
    buttonEvent(2,'transcript.final','sd',{text:'Available through clipboard'})]));await f.link.tick();
  assert.deepEqual(f.clipboard,['Available through clipboard']);assert.equal(prepared,1);assert.equal(f.probed(),0);
  assert.equal(f.link.status().state,'copied');await f.link.stop();
});

test('reset after a final on an armed page invalidates the earlier generation before copying',async()=>{
  const f=fixture();f.focus(null);await f.link.setEnabled(true);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','old',{started_at:10})]));await f.link.tick();
  f.responses.push(buttonBatch([buttonEvent(2,'transcript.final','old',{text:'Stale'}),
    {id:3,event:'watch.reset',payload:{state:'waiting'}},
    {id:4,event:'state',payload:{state:'armed'}},
    buttonEvent(5,'recording.started','fresh',{started_at:10}),
    buttonEvent(6,'transcript.final','fresh',{text:'Fresh'})],{state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,['Fresh']);assert.deepEqual(f.insertions,[]);await f.link.stop();
});


function readinessFixture(){
  const pending=deferred(),app=new EventEmitter(),screen=new EventEmitter(),handlers={},windows=[];
  let ready=false,screenReads=0;
  app.isReady=()=>ready;app.whenReady=()=>pending.promise;
  screen.getCursorScreenPoint=()=>({x:400,y:300});
  screen.getDisplayNearestPoint=()=>({workArea:{x:0,y:0,width:1920,height:1040}});
  screen.screenToDipPoint=point=>({x:point.x/2,y:point.y/2});
  class Window extends EventEmitter{
    constructor(options){
      super();assert.equal(ready,true,'BrowserWindow must wait for app ready');
      this.options=options;this.webContents=new EventEmitter();this.webContents.mainFrame={};this.sent=[];
      this.webContents.send=(...args)=>this.sent.push(args);this.webContents.setWindowOpenHandler=()=>{};
      this.shows=0;windows.push(this);
    }
    isDestroyed(){return !!this.dead;}setBounds(value){this.bounds=value;}setAlwaysOnTop(){}
    showInactive(){this.shows++;this.hidden=false;}hide(){this.hidden=true;}
    destroy(){this.dead=true;this.emit('closed');}async loadFile(){}
  }
  const options={app,BrowserWindow:Window,ipcMain:{handle:(name,handler)=>{handlers[name]=handler;}},
    getStatus:()=>({enabled:false,state:'disabled'}),onStop:()=>{}};
  Object.defineProperty(options,'screen',{enumerable:true,get(){
    screenReads++;if(!ready)throw Error("The 'screen' module cannot be used before app ready");return screen;
  }});
  return {app,screen,handlers,windows,options,pending,reads:()=>screenReads,
    ready:async()=>{ready=true;pending.resolve();app.emit('ready');await Promise.resolve();await Promise.resolve();}};
}

test('createWidget defers the screen getter and window until ready and keeps only latest state',async()=>{
  const f=readinessFixture(),widget=createWidget(f.options);
  try{
    assert.ok(f.handlers['pinespeak:activity-status']);assert.equal(f.reads(),0);
    widget.target({x:800,y:600});
    widget.update({mode:'clipboard',enabled:true,state:'starting'});
    widget.update({mode:'button',enabled:true,state:'armed',activity_visible:false,live_speak_active:false});
    assert.equal(f.reads(),0);assert.equal(f.windows.length,0);
    await f.ready();
    assert.equal(f.reads(),1);assert.equal(f.windows.length,0);
    assert.equal(f.screen.listenerCount('display-metrics-changed'),1);
    assert.equal(f.screen.listenerCount('display-removed'),1);
    widget.update({mode:'button',enabled:true,state:'listening',activity_visible:true,live_speak_active:true});
    assert.equal(f.windows.length,1);assert.equal(f.windows[0].options.focusable,false);
    assert.equal(f.windows[0].sent.at(-1)[1].state,'listening');
    f.app.emit('ready');await Promise.resolve();assert.equal(f.reads(),1);
  }finally{widget.destroy();}
  assert.equal(f.screen.listenerCount('display-metrics-changed'),0);
});

test('ready replays the latest active widget state and deferred target exactly once',async()=>{
  const f=readinessFixture();let target;
  f.screen.getDisplayNearestPoint=point=>{target=point;return {workArea:{x:0,y:0,width:1920,height:1040}};};
  const widget=createWidget(f.options);
  try{
    widget.target({x:800,y:600});
    widget.update({mode:'clipboard',enabled:true,state:'starting',progress:'Old state'});
    widget.update({mode:'clipboard',enabled:true,state:'transcribing',progress:'Latest state'});
    assert.equal(f.windows.length,0);await f.ready();
    assert.equal(f.windows.length,1);assert.deepEqual(target,{x:400,y:300});
    assert.equal(f.windows[0].sent.at(-1)[1].progress,'Latest state');
    assert.equal(f.windows[0].shows,1);
  }finally{widget.destroy();}
});

test('destroy before readiness prevents screen access, subscriptions and late popup resurrection',async()=>{
  const f=readinessFixture(),widget=createWidget(f.options);
  widget.update({mode:'clipboard',enabled:true,state:'listening'});
  widget.destroy();widget.destroy();
  widget.update({mode:'clipboard',enabled:true,state:'listening'});widget.target({x:1,y:1});
  await f.ready();
  assert.equal(f.reads(),0);assert.equal(f.windows.length,0);
  assert.equal(f.screen.listenerCount('display-metrics-changed'),0);
  assert.deepEqual(widget.closeHistory(),{open:false});
});

test('early install registers IPC without reading screen and quiet arming stays invisible after ready',async()=>{
  const f=readinessFixture(),capture=fixture(),main=new EventEmitter();
  main.webContents=new EventEmitter();main.webContents.mainFrame={};main.webContents.send=()=>{};main.isDestroyed=()=>false;
  Object.assign(f.options,{getWindow:()=>main,get:capture.link.get,post:capture.link.post,
    native:capture.native,clipboard:{writeText:text=>capture.clipboard.push(text)}});
  const controller=install(f.options);controller.schedule=capture.link.schedule;controller.cancel=capture.link.cancel;
  try{
    assert.equal(f.reads(),0);assert.ok(f.handlers['pinespeak:live-set-enabled']);
    await controller.setEnabled(true);assert.equal(f.reads(),0);assert.equal(f.windows.length,0);
    await f.ready();assert.equal(f.reads(),1);assert.equal(f.windows.length,0);
    assert.equal(controller.status().live_speak_enabled,true);
    assert.deepEqual(capture.clipboard,[]);assert.equal(capture.posts[0].route,BUTTON_BASE+'/start');
  }finally{controller.destroy();}
});

test('early install with getScreen cancels a pending popup on quit before readiness',async()=>{
  const f=readinessFixture(),capture=fixture(),main=new EventEmitter();let screenCalls=0;
  main.webContents=new EventEmitter();main.webContents.mainFrame={};main.webContents.send=()=>{};main.isDestroyed=()=>false;
  const options={app:f.app,BrowserWindow:f.options.BrowserWindow,ipcMain:f.options.ipcMain,
    getScreen:()=>{screenCalls++;return f.options.screen;},getWindow:()=>main,
    get:capture.link.get,post:capture.link.post,native:capture.native,clipboard:{writeText:()=>{}}};
  const controller=install(options);controller.schedule=capture.link.schedule;controller.cancel=capture.link.cancel;
  await controller.quick();assert.equal(f.windows.length,0);assert.equal(screenCalls,0);
  f.app.emit('before-quit');await f.ready();
  assert.equal(controller.enabled,false);assert.equal(f.windows.length,0);
  assert.equal(screenCalls,0);assert.equal(f.reads(),0);
  assert.equal(capture.posts.at(-1).route,BASE+'/lease1/stop');
});

test('readiness event fallback removes its listener when widget is destroyed early',async()=>{
  const f=readinessFixture();delete f.app.whenReady;
  const widget=createWidget(f.options);
  assert.equal(f.app.listenerCount('ready'),1);widget.destroy();
  assert.equal(f.app.listenerCount('ready'),0);await f.ready();
  assert.equal(f.reads(),0);assert.equal(f.windows.length,0);
});


test('second X cancels immediately during an unresolved finish RPC and ignores its late final page',async()=>{
  const f=installedHistoryHarness(),finishResponse=deferred(),eventPage=deferred();
  try{
    await f.controller.quick();const ipcEvent=f.event();let stops=0;
    f.controller.post=async(route,body)=>{
      f.posts.push({route,body});
      if(route.endsWith('/stop')&&++stops===1)return finishResponse.promise;
      return {};
    };
    const first=f.handlers['pinespeak:activity-stop'](ipcEvent);
    assert.equal(first.finishing,true);assert.equal(first.state,'transcribing');
    assert.equal(typeof first.then,'undefined','first X must not wait for stop RPC');
    f.controller.get=()=>eventPage.promise;
    const poll=f.controller.tick();await Promise.resolve();
    const cancelled=f.handlers['pinespeak:activity-stop'](ipcEvent);
    assert.equal(cancelled.state,'disabled');assert.equal(cancelled.finishing,false);
    assert.equal(cancelled.queued_chars,0);assert.equal(f.widget().hidden,true);
    eventPage.resolve(batch([eventFactory(1,'segment.final','late','Do not copy this')],'closed',true));
    await poll;finishResponse.reject(Error('Late stop failure'));await Promise.resolve();await Promise.resolve();
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
    assert.equal(f.controller.pendingText(),'');assert.equal(f.controller.state,'disabled');
    f.handlers['pinespeak:live-status']({sender:f.main.webContents,senderFrame:f.main.webContents.mainFrame});
    await f.controller.setSilence(2);f.widget().webContents.emit('did-finish-load');
    assert.equal(f.widget().hidden,true);assert.equal(f.timers.size,0);
  }finally{f.controller.destroy();}
});

test('X cancels an enabled held operation instead of finishing it and returning held words again',async()=>{
  const f=installedHistoryHarness();
  try{
    await f.controller.start('live');const ipcEvent=f.event();
    f.responses.push(batch([eventFactory(1,'segment.started','held')]));await f.controller.tick();
    f.focus('fieldB');f.responses.push(batch([eventFactory(2,'segment.final','held','Discard pending words')]));await f.controller.tick();
    assert.equal(f.controller.enabled,true);assert.equal(f.controller.state,'waiting_for_text_field');
    assert.equal(f.controller.pendingText(),'Discard pending words');
    const result=f.handlers['pinespeak:activity-stop'](ipcEvent);
    assert.equal(result.enabled,false);assert.equal(result.state,'disabled');assert.equal(result.queued_chars,0);
    assert.equal(f.controller.finishing,false);assert.equal(f.widget().hidden,true);
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
    await f.controller.setSilence(2.5);assert.equal(f.widget().hidden,true);
    await f.controller.start('live');assert.equal(f.widget().hidden,false);
  }finally{f.controller.destroy();}
});

test('X cancels the no-target waiting state before any words without starting final drain',async()=>{
  const f=installedHistoryHarness();f.focus(null);
  try{
    await f.controller.start('live');const ipcEvent=f.event();
    assert.equal(f.controller.state,'waiting_for_text_field');assert.equal(f.controller.status().queued_chars,0);
    const result=f.handlers['pinespeak:activity-stop'](ipcEvent);
    assert.equal(result.state,'disabled');assert.equal(result.enabled,false);
    assert.equal(result.finishing,false);assert.equal(f.widget().hidden,true);
    assert.deepEqual(f.clipboard,[]);assert.equal(f.posts.at(-1).route,BASE+'/lease1/stop');
  }finally{f.controller.destroy();}
});

test('X while already transcribing cancels and cannot deliver a pending native event response',async()=>{
  const f=installedHistoryHarness(),pending=deferred();
  try{
    await f.controller.start('live');const ipcEvent=f.event();
    f.responses.push(batch([eventFactory(1,'segment.started','tail'),eventFactory(2,'segment.processing','tail')]));await f.controller.tick();
    assert.equal(f.controller.state,'transcribing');assert.equal(f.controller.finishing,false);
    f.controller.get=()=>pending.promise;const poll=f.controller.tick();
    for(let i=0;i<5;i++)await Promise.resolve();
    const result=f.handlers['pinespeak:activity-stop'](ipcEvent);
    assert.equal(result.state,'disabled');assert.equal(f.widget().hidden,true);
    pending.resolve(batch([eventFactory(3,'segment.final','tail','Late transcription')],'closed',true));await poll;
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
    assert.equal(f.controller.pendingText(),'');assert.equal(f.controller.targets.size,0);
  }finally{f.controller.destroy();}
});

test('History X preserves completed held text but dismisses its window and cancels pending copy',async()=>{
  const f=installedHistoryHarness(),detail=deferred();
  try{
    await f.controller.start('live');const ipcEvent=f.event();
    f.responses.push(batch([eventFactory(1,'segment.started','tail')]));await f.controller.tick();
    f.focus('fieldB');f.responses.push(batch([eventFactory(2,'segment.final','tail','Held completed text')],'closed',true));await f.controller.tick();
    assert.equal(f.controller.enabled,false);assert.ok(f.controller.status().queued_chars>0);
    f.handlers['pinespeak:activity-history-open'](ipcEvent);f.setDetail(()=>detail.promise);
    const copy=f.handlers['pinespeak:activity-history-copy'](ipcEvent,'capture:saved-1');
    const result=f.handlers['pinespeak:activity-stop'](ipcEvent);
    assert.equal(result.enabled,false);assert.ok(result.queued_chars>0);
    assert.equal(f.controller.uiBlocked,false);assert.equal(f.widget().hidden,true);
    detail.resolve({...f.item});await assert.rejects(copy,/closed before copying/);
    assert.deepEqual(f.clipboard,[]);assert.equal(f.controller.pendingText(),'Held completed text');
    const status=f.handlers['pinespeak:activity-status'](ipcEvent);
    assert.equal(status.enabled,false);assert.ok(status.queued_chars>0);
    f.controller.emit();assert.equal(f.widget().hidden,true);
  }finally{f.controller.destroy();}
});

test('dismissed widget cannot reopen from a stale receipt update but a new explicit capture can show',()=>{
  const held={enabled:false,state:'waiting_for_text_field',mode:'live',queued_chars:24};
  let dismissed=0;
  const f=activityHarness({state:held,onDismiss:()=>{dismissed++;}});
  try{
    f.handlers['pinespeak:activity-stop'](f.event);
    assert.equal(dismissed,1);assert.equal(f.win.hidden,true);
    f.update({...held});f.win.webContents.emit('did-finish-load');
    assert.equal(f.win.hidden,true);assert.equal(f.timers.size,0);
    f.update({mode:'clipboard',enabled:false,state:'copied'});assert.equal(f.win.hidden,true);
    f.update({mode:'clipboard',enabled:true,state:'starting'});assert.equal(f.win.hidden,false);
    f.update({mode:'clipboard',enabled:true,state:'listening'});assert.equal(f.win.hidden,false);
  }finally{f.widget.destroy();}
});

test('X during startup cancels the pending lease and never resurrects the activity after it resolves',async()=>{
  const f=installedHistoryHarness(),pending=deferred();
  try{
    f.controller.post=async(route,body)=>{
      f.posts.push({route,body});return route.endsWith('/start')?pending.promise:{};
    };
    const starting=f.controller.quick();
    for(let i=0;i<5;i++)await Promise.resolve();
    const result=f.handlers['pinespeak:activity-stop'](f.event());
    assert.equal(result.state,'disabled');assert.equal(f.widget().hidden,true);
    pending.resolve({id:'lateStart'});await starting;
    assert.equal(f.controller.enabled,false);assert.equal(f.widget().hidden,true);
    assert.equal(f.posts.at(-1).route,BASE+'/lateStart/stop');assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});


test('activity visibility is a boolean capability contract before arming and after every stop',async()=>{
  const f=fixture();
  function check(expected){
    const status=f.link.status();
    assert.equal(typeof status.button_supported,'boolean');
    assert.equal(typeof status.activity_visible,'boolean');
    assert.equal(status.activity_visible,expected);
  }
  check(false);
  await f.link.setEnabled(true);check(false);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10})]));await f.link.tick();
  check(true);await f.link.stop();check(false);
  assert.equal(f.link.mode,null);
  await f.link.start('live');check(false);await f.link.stop();check(false);
  await f.link.quick();check(false);await f.link.stop();check(false);
});

test('fresh installed desktop exposes quiet-button capability through initial status IPC',async()=>{
  const f=nativeShell(),event={sender:f.wc,senderFrame:f.wc.mainFrame};
  try{
    const initial=f.handlers['pinespeak:live-status'](event);
    assert.equal(initial.mode,null);assert.equal(initial.enabled,false);
    assert.equal(initial.button_supported,true);assert.equal(initial.activity_visible,false);
    assert.equal(typeof initial.activity_visible,'boolean');
    await f.handlers['pinespeak:live-set-enabled'](event,true);
    const armed=f.handlers['pinespeak:live-status'](event);
    assert.equal(armed.mode,'button');assert.equal(armed.enabled,true);assert.equal(armed.activity_visible,false);
    await f.handlers['pinespeak:live-set-enabled'](event,false);
    const stopped=f.handlers['pinespeak:live-status'](event);
    assert.equal(stopped.mode,null);assert.equal(stopped.enabled,false);
    assert.equal(stopped.button_supported,true);assert.equal(stopped.activity_visible,false);
  }finally{f.controller.destroy();}
});


async function flushMicrotasks(){for(let i=0;i<12;i++)await Promise.resolve();}
function fireHeartbeat(f){const id=f.link.heartbeatTimer,callback=f.timers.get(id);assert.equal(typeof callback,'function');f.timers.delete(id);callback();}

test('physical silence preference reaches start and active lease settings without RTC',async()=>{
  const f=fixture();await f.link.setSilence(.02);await f.link.setEnabled(true);
  assert.equal(f.posts[0].route,BUTTON_BASE+'/start');assert.equal(f.posts[0].body.silence_seconds,.02);
  await f.link.setSilence(4);
  assert.deepEqual(f.posts.at(-1),{route:BUTTON_BASE+'/lease1/settings',body:{silence_seconds:4}});
  assert.equal(f.link.status().silence_seconds,4);await f.link.stop();
});

test('physical heartbeat renews while event poll is stalled and never starts another lease',async()=>{
  const f=fixture();await f.link.setEnabled(true);
  const pending=deferred();f.link.get=()=>pending.promise;
  const poll=f.link.tick();await flushMicrotasks();f.advance(5001);fireHeartbeat(f);await flushMicrotasks();
  assert.equal(f.posts.at(-1).route,BUTTON_BASE+'/lease1/heartbeat');assert.equal(f.link.enabled,true);
  f.advance(5001);fireHeartbeat(f);await flushMicrotasks();
  assert.equal(f.posts.filter(item=>item.route.endsWith('/heartbeat')).length,2);
  assert.equal(f.posts.filter(item=>item.route.endsWith('/start')).length,1);
  pending.resolve(buttonBatch([],{state:'armed'}));await poll;await f.link.stop();assert.equal(f.timers.size,0);
});

test('physical heartbeat watchdog expires a hung renewal and ignores all late work',async()=>{
  const f=fixture();await f.link.setEnabled(true);
  const pending=deferred();f.link.post=async(route,body)=>{f.posts.push({route,body});return route.endsWith('/heartbeat')?pending.promise:{};};
  f.advance(5001);fireHeartbeat(f);await flushMicrotasks();assert.equal(f.link.enabled,true);
  f.advance(10000);fireHeartbeat(f);assert.equal(f.link.enabled,false);assert.equal(f.timers.size,0);
  pending.resolve({closed:false,state:'armed'});await flushMicrotasks();
  assert.equal(f.link.enabled,false);assert.equal(f.link.lease,null);assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
});

test('transient physical poll and heartbeat failures retry the same lease without an error popup',async()=>{
  const f=fixture();await f.link.setEnabled(true);const normalGet=f.link.get,normalPost=f.link.post;
  f.link.get=async()=>{throw Error('network timeout');};await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.status().activity_visible,false);assert.equal(f.link.cursor,0);
  f.link.get=normalGet;f.link.post=async(route,body)=>{if(route.endsWith('/heartbeat'))throw Error('temporary network');return normalPost(route,body);};
  f.advance(5001);fireHeartbeat(f);await flushMicrotasks();assert.equal(f.link.enabled,true);
  f.link.post=normalPost;f.advance(1001);fireHeartbeat(f);await flushMicrotasks();
  f.responses.push(buttonBatch([],{state:'armed'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.buttonPollFailedAt,null);
  assert.equal(f.posts.filter(item=>item.route.endsWith('/start')).length,1);await f.link.stop();
});

test('terminal heartbeat failure stops the watch and a late poll cannot deliver',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','sd',{started_at:10.7})],{time:11}));await f.link.tick();
  const pending=deferred();f.link.get=()=>pending.promise;const poll=f.link.tick();await flushMicrotasks();
  f.link.post=async(route)=>{if(route.endsWith('/heartbeat'))throw Object.assign(Error('Lease not found'),{status:404});return {};};
  f.advance(4001);fireHeartbeat(f);await flushMicrotasks();assert.equal(f.link.enabled,false);
  pending.resolve(buttonBatch([buttonEvent(2,'transcript.final','sd',{text:'Never late'})]));await poll;
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);assert.equal(f.timers.size,0);
});

test('rapid physical recordings insert in start order despite reversed ASR completion and replay',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','first',{started_at:10.7}),buttonEvent(2,'recording.stopped','first'),
    buttonEvent(3,'recording.started','second',{started_at:10.8}),buttonEvent(4,'recording.stopped','second')],{time:11}));await f.link.tick();
  f.responses.push(buttonBatch([buttonEvent(5,'transcript.final','second',{text:'Second words'})],{time:11}));await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.equal(f.link.targets.size,2);
  f.responses.push(buttonBatch([buttonEvent(6,'transcript.final','first',{text:'First words'})],{time:11}));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'First words '},{target:'fieldA',text:'Second words '}]);
  f.responses.push(buttonBatch([buttonEvent(7,'transcript.final','second',{text:'Duplicate'})]));await f.link.tick();assert.equal(f.insertions.length,2);
  f.advance(2201);await f.link.tick();assert.equal(f.link.state,'armed');assert.equal(f.link.status().activity_visible,false);
  f.advance(300);f.responses.push(buttonBatch([buttonEvent(8,'recording.started','third',{started_at:13.4}),buttonEvent(9,'transcript.final','third',{text:'Third words'})],{time:13.501}));await f.link.tick();
  assert.equal(f.insertions.at(-1).text,'Third words ');assert.equal(f.link.enabled,true);await f.link.stop();
});

test('failed earlier recording releases later completed text without holding the watch',async()=>{
  const f=fixture();f.focus(null);await f.link.setEnabled(true);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','first',{started_at:10}),buttonEvent(2,'recording.stopped','first'),
    buttonEvent(3,'recording.started','second',{started_at:10}),buttonEvent(4,'transcript.final','second',{text:'Second exact\nwords'})]));await f.link.tick();
  assert.deepEqual(f.clipboard,[]);
  f.responses.push(buttonBatch([buttonEvent(5,'recording.failed','first')]));await f.link.tick();
  assert.deepEqual(f.clipboard,['Second exact\nwords']);assert.equal(f.link.targets.size,0);assert.equal(f.link.enabled,true);await f.link.stop();
});

test('reconnect retains stopped metadata, revokes field pins and copies replay once while waiting',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','saved',{started_at:10.7}),buttonEvent(2,'recording.started','unfinished',{started_at:10.8})],{time:11}));await f.link.tick();
  const retained=['saved','unfinished','unseen'];
  f.responses.push({...buttonBatch([buttonEvent(3,'recording.stopped','saved'),buttonEvent(4,'transcript.final','saved',{text:'Old-page duplicate'}),
    {id:5,event:'watch.reset',payload:{state:'waiting',retained_segments:retained}},
    buttonEvent(6,'transcript.final','saved',{text:'Saved final'}),buttonEvent(7,'transcript.final','unfinished',{text:'Never unfinished'}),
    buttonEvent(8,'transcript.final','unseen',{text:'Never unseen'})],{time:11,state:'waiting'}),retained_segments:retained});await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Saved final']);assert.equal(f.link.enabled,true);
  f.responses.push({...buttonBatch([buttonEvent(9,'transcript.final','saved',{text:'Replay again'})],{state:'waiting'}),retained_segments:retained});await f.link.tick();
  assert.deepEqual(f.clipboard,['Saved final']);await f.link.stop();
});

test('a retained stopped recording still falls back safely after a field change or cancellation',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','saved',{started_at:10.7}),buttonEvent(2,'recording.stopped','saved')],{time:11}));await f.link.tick();
  f.focus('fieldB');f.responses.push({...buttonBatch([{id:3,event:'watch.reset',payload:{state:'waiting',retained_segments:['saved']}}],{state:'waiting'}),retained_segments:['saved']});await f.link.tick();
  assert.equal(f.link.targets.get('saved').target,null);
  f.responses.push({...buttonBatch([buttonEvent(4,'transcript.final','saved',{text:'Original field words'})],{state:'waiting'}),retained_segments:['saved']});await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Original field words']);await f.link.stop();
});


test('reset and rearm preserve stopped metadata but revoke its field pin',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','saved',{started_at:10.7}),buttonEvent(2,'recording.stopped','saved')],{time:11}));await f.link.tick();
  f.responses.push({...buttonBatch([{id:3,event:'watch.reset',payload:{state:'waiting',retained_segments:['saved']}},
    {id:4,event:'state',payload:{state:'waiting'}},{id:5,event:'state',payload:{state:'armed'}},
    buttonEvent(6,'transcript.final','saved',{text:'Retained across immediate rearm'})],{state:'armed'}),retained_segments:[]});await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Retained across immediate rearm']);assert.equal(f.link.enabled,true);await f.link.stop();
});


test('paginated waiting stop proof preserves owned metadata for clipboard-only delivery',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','saved',{started_at:10.7})],{time:11}));await f.link.tick();
  f.responses.push({...buttonBatch([buttonEvent(2,'recording.stopped','saved'),buttonEvent(3,'recording.stopped','unseen')],{time:11,state:'waiting'}),
    retained_segments:['saved','unseen'],more:true});await f.link.tick();
  assert.equal(f.link.targets.size,1);assert.equal(f.link.targets.get('saved').recording,false);
  assert.equal(f.link.targets.get('saved').target,null);assert.deepEqual(f.insertions,[]);
  f.responses.push({...buttonBatch([{id:4,event:'watch.reset',payload:{state:'waiting',retained_segments:['saved','unseen']}},
    {id:5,event:'state',payload:{state:'waiting'}},buttonEvent(6,'transcript.final','saved',{text:'Words across both pages'}),
    buttonEvent(7,'transcript.final','unseen',{text:'Do not admit history'})],{time:11,state:'waiting'}),retained_segments:['saved','unseen']});await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Words across both pages']);
  assert.equal(f.link.targets.size,0);assert.equal(f.link.enabled,true);await f.link.stop();
});


const recoverable=(id,sid,text,order=2,started=10.1,stopped=10.5,expires=611)=>buttonEvent(id,'transcript.final',sid,
  {text,observed_capture:{started_at:started,stopped_at:stopped,start_event_id:order,expires_at:expires}});

test('first poll after reset recovers a server-proven finished capture to clipboard exactly once without a field pin',async()=>{
  const f=fixture(),diagnostics=[];f.link.diagnostic=entry=>diagnostics.push(entry);await f.link.setEnabled(true);
  const sid='20261225113000',words='  Confirmed recording\nkeeps exact whitespace.  ';f.advance(1000);
  f.responses.push({...buttonBatch([{id:1,event:'state',payload:{state:'armed'}},buttonEvent(3,'recording.stopped',sid),
    {id:4,event:'watch.reset',payload:{state:'waiting',retained_segments:[sid]}},{id:5,event:'state',payload:{state:'waiting'}},
    {id:6,event:'watch.reset',payload:{state:'waiting',retained_segments:[sid]}},{id:7,event:'state',payload:{state:'waiting'}},
    recoverable(8,sid,words),{id:9,event:'state',payload:{state:'armed'}}],{time:11,state:'armed'}),retained_segments:[]});
  await f.link.tick();assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[words]);assert.equal(f.link.enabled,true);
  assert.equal(f.link.status().state,'copied');assert.equal(f.link.status().delivery_diagnostic.reason,'recovered_capture');
  f.responses.push(buttonBatch([recoverable(10,sid,words)],{time:11,state:'armed'}));await f.link.tick();assert.deepEqual(f.clipboard,[words]);
  assert.equal(f.link.status().delivery_diagnostic.reason,'duplicate');
  const encoded=JSON.stringify(diagnostics);for(const secret of [words,'fieldA','lease1',sid])assert.ok(!encoded.includes(secret));
  assert.ok(diagnostics.some(entry=>entry.event==='capture_recovered'));await f.link.stop();
});

test('recovery requires finite unexpired atomic proof from this active event stream',async()=>{
  for(const state of ['armed','waiting'])for(const change of [null,{started_at:NaN},{stopped_at:9},{stopped_at:12},{start_event_id:0},{start_event_id:8},{start_event_id:2.5},
    {expires_at:11},{expires_at:612},{started_at:'10.1'},{stopped_at:true}]){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);
    const item=recoverable(8,'20261225113000','Do not recover');
    item.payload.observed_capture=change===null?undefined:{...item.payload.observed_capture,...change};
    f.responses.push(buttonBatch([item],{time:11,state}));await f.link.tick();
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);assert.equal(f.link.status().delivery_diagnostic.reason,'missing_start_proof');await f.link.stop();
  }
});

test('waiting recovery is clipboard-only and a later ordinary capture still uses its own focused field',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);const sid='20261225113000';
  f.responses.push({...buttonBatch([{id:4,event:'watch.reset',payload:{state:'waiting',retained_segments:[sid]}},
    recoverable(5,sid,'Recovered words')],{time:11,state:'waiting'}),retained_segments:[sid]});await f.link.tick();
  assert.deepEqual(f.clipboard,['Recovered words']);assert.deepEqual(f.insertions,[]);
  f.responses.push(buttonBatch([{id:6,event:'state',payload:{state:'armed'}}],{time:11,state:'armed'}));await f.link.tick();
  f.advance(300);f.responses.push(buttonBatch([buttonEvent(7,'recording.started','next',{started_at:11.2}),
    buttonEvent(8,'transcript.final','next',{text:'Next focused words'})],{time:11.3,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.insertions,[{target:'fieldA',text:'Next focused words '}]);assert.deepEqual(f.clipboard,['Recovered words']);await f.link.stop();
});

test('late recovered older words never overwrite a newer successful clipboard delivery',async()=>{
  const f=fixture();f.focus(null);await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(5,'recording.started','newer',{started_at:10.6}),
    buttonEvent(6,'transcript.final','newer',{text:'Newest words'})],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,['Newest words']);
  f.responses.push(buttonBatch([recoverable(8,'20261225113000','Earlier words',2)],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,['Newest words']);assert.deepEqual(f.insertions,[]);
  assert.equal(f.link.status().state,'finished');assert.match(f.link.status().reason,/History/);
  assert.equal(f.link.status().delivery_diagnostic.reason,'older_capture');await f.link.stop();
});

test('multiple recovered finals in one page drain by source order and never inherit current focus',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([recoverable(8,'20261225113002','Second words',4,10.5,10.8),
    recoverable(9,'20261225113000','First words',2)],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,['First words','Second words']);assert.deepEqual(f.insertions,[]);await f.link.stop();
});

test('cancel or closed lease prevents atomic recovery from a pending final response',async()=>{
  for(const closed of [false,true]){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);const pending=deferred();f.link.get=()=>pending.promise;
    const poll=f.link.tick();await flushMicrotasks();if(!closed)await f.link.stop();
    pending.resolve(buttonBatch([recoverable(8,'20261225113000','Never late')],{time:11,state:closed?'closed':'armed',closed}));await poll;
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);assert.equal(f.link.enabled,false);
  }
});

test('diagnostic writer is bounded and diagnostics failures cannot block delivery',async()=>{
  const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
  const {diagnosticWriter}=require('../integrations/pinespeak-live-link.cjs');
  const directory=fs.mkdtempSync(path.join(os.tmpdir(),'pinespeak-diagnostic-'));
  try{
    const write=diagnosticWriter(directory);
    for(let i=0;i<2000;i++)write({event:'final_ignored',reason:'missing_start_proof',event_id:i,pending:0,at:'2026-12-25T11:00:00Z'});
    const file=path.join(directory,'pinespeak-live-link-diagnostics.jsonl');assert.ok(fs.statSync(file).size<=65536);
    const lines=fs.readFileSync(file,'utf8').trim().split('\n').map(line=>JSON.parse(line));assert.equal(lines.at(-1).event_id,1999);
    const f=fixture();f.link.diagnostic=()=>{throw Error('Disk unavailable');};await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([recoverable(8,'20261225113000','Deliver despite logging failure')],{time:11,state:'armed'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Deliver despite logging failure']);await f.link.stop();
  }finally{fs.rmSync(directory,{recursive:true,force:true});}
});


test('repeated reconnect replay neither recopies recovered words nor refreshes expired eligibility',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);const sid='20261225113000';
  f.responses.push(buttonBatch([recoverable(8,sid,'Recovered once')],{time:11,state:'armed'}));await f.link.tick();
  f.responses.push({...buttonBatch([{id:9,event:'watch.reset',payload:{state:'waiting',retained_segments:[sid]}},
    recoverable(10,sid,'Recovered once')],{time:12,state:'waiting'}),retained_segments:[sid]});await f.link.tick();
  assert.deepEqual(f.clipboard,['Recovered once']);assert.equal(f.link.status().delivery_diagnostic.reason,'duplicate');
  // Another unseen session with the same original expiry cannot be revived by replay.
  f.responses.push({...buttonBatch([{id:11,event:'watch.reset',payload:{state:'waiting',retained_segments:['20261225113002']}},
    recoverable(12,'20261225113002','Expired recovery',4)],{time:612,state:'waiting'}),retained_segments:['20261225113002']});await f.link.tick();
  assert.deepEqual(f.clipboard,['Recovered once']);assert.deepEqual(f.insertions,[]);
  assert.equal(f.link.status().delivery_diagnostic.reason,'missing_start_proof');await f.link.stop();
});


const pendingCapture=(id,sid,basis='inventory_delta',order=id,claimed=10.5)=>buttonEvent(id,'capture.pending',sid,
  {basis,order_event_id:order,claimed_at:claimed,clipboard_only:true});
const continuityFinal=(id,sid,text,basis='inventory_delta',order=2,claimed=10.1,completed=10.8,expires=611)=>buttonEvent(id,'transcript.final',sid,
  {text,clipboard_only:true,continuity_capture:{basis,claimed_at:claimed,completed_at:completed,order_event_id:order,expires_at:expires,clipboard_only:true}});

test('routine room dropout shows one neutral notice then remains quietly armed without diagnostic spam',async()=>{
  const f=fixture(),diagnostics=[],ui=activityHarness({state:f.link.status()});f.link.diagnostic=entry=>diagnostics.push(entry);f.link.notify=state=>ui.update(state);
  try{
    await f.link.setEnabled(true);f.advance(1000);f.responses.push(buttonBatch([buttonEvent(1,'recording.started','walking',{started_at:10.7})],{time:11}));await f.link.tick();
    f.responses.push(buttonBatch([{id:2,event:'watch.reset',payload:{state:'waiting',retained_segments:[]}}],{time:11,state:'waiting'}));await f.link.tick();
    assert.equal(f.link.status().state,'waiting');assert.equal(f.link.status().waiting_for_clip,true);assert.equal(f.link.status().activity_visible,true);
    const deadline=f.link.buttonReceiptUntil;
    for(let i=0;i<8;i++){f.advance(1000);f.responses.push(buttonBatch([],{state:'waiting'}));await f.link.tick();}
    assert.equal(deadline,14500);assert.equal(f.link.status().activity_visible,false);assert.equal(f.link.enabled,true);
    assert.equal(ui.instances[0].hidden,true);assert.equal(f.link.state,'waiting');
    assert.equal(diagnostics.filter(entry=>entry.event==='routing_reset').length,1);
    assert.ok(!f.states.some(state=>['error','unavailable'].includes(state.state)));assert.deepEqual(f.clipboard,[]);
  }finally{ui.widget.destroy();await f.link.stop();}
});

test('several minutes away retain quiet work and heartbeats then copy safely on return',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','saved',{started_at:10.7}),buttonEvent(2,'recording.stopped','saved')],{time:11}));await f.link.tick();
  f.responses.push({...buttonBatch([{id:3,event:'watch.reset',payload:{state:'waiting',retained_segments:['saved']}}],{state:'waiting'}),retained_segments:['saved']});await f.link.tick();
  assert.equal(f.link.targets.get('saved').target,null);
  for(let i=0;i<180;i++){f.advance(1000);f.responses.push({...buttonBatch([],{state:'waiting'}),retained_segments:['saved']});await f.link.tick();}
  assert.equal(f.link.enabled,true);assert.equal(f.link.status().pending_recordings,1);assert.equal(f.link.status().activity_visible,false);
  assert.ok(f.posts.filter(item=>item.route.endsWith('/heartbeat')).length>=30);
  f.responses.push(buttonBatch([{id:4,event:'state',payload:{state:'processing'}}],{state:'processing'}));await f.link.tick();
  assert.equal(f.link.state,'transcribing');assert.equal(f.link.status().waiting_for_clip,false);assert.equal(f.link.status().activity_visible,true);
  f.responses.push(buttonBatch([buttonEvent(5,'transcript.final','saved',{text:'Back from another room',clipboard_only:true})],{state:'armed'}));await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Back from another room']);await f.link.stop();
});

test('event endpoint may recover after20s only while same-lease heartbeat remains healthy',async()=>{
  const f=fixture();await f.link.setEnabled(true);const normalGet=f.link.get;
  f.link.get=async()=>{throw Object.assign(Error('temporarily busy'),{status:503});};await f.link.tick();
  for(let i=0;i<4;i++){f.advance(5000);fireHeartbeat(f);await flushMicrotasks();await f.link.tick();assert.equal(f.link.enabled,true);}
  assert.equal(f.link.status().activity_visible,false);f.link.get=normalGet;f.responses.push(buttonBatch([],{state:'armed'}));await f.link.tick();
  assert.equal(f.link.buttonPollFailedAt,null);assert.equal(f.posts.filter(item=>item.route.endsWith('/start')).length,1);await f.link.stop();
});

test('event retry stops at45s despite healthy heartbeats and never adopts a new lease',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.link.get=async()=>{throw Object.assign(Error('busy'),{status:503});};await f.link.tick();
  for(let i=0;i<9;i++){f.advance(5000);fireHeartbeat(f);await flushMicrotasks();await f.link.tick();if(i<8)assert.equal(f.link.enabled,true);}
  assert.equal(f.link.enabled,false);assert.equal(f.timers.size,0);assert.equal(f.posts.filter(item=>item.route.endsWith('/start')).length,1);
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
});

test('continuity proof recovers only bounded explicitly clipboard-only capture evidence',async()=>{
  for(const basis of ['observed_start','inventory_delta']){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([continuityFinal(8,'20261225113000','Room-to-room words',basis)],{time:11,state:'armed'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Room-to-room words']);assert.deepEqual(f.insertions,[]);await f.link.stop();
  }
  for(const change of [{basis:'older_history'},{claimed_at:12},{completed_at:9},{completed_at:12},{expires_at:11},{expires_at:612},{order_event_id:0},{order_event_id:8},{clipboard_only:false}]){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);const item=continuityFinal(8,'20261225113000','Never copy');
    Object.assign(item.payload.continuity_capture,change);f.responses.push(buttonBatch([item],{time:11,state:'waiting'}));await f.link.tick();
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);await f.link.stop();
  }
});

test('verified continuity pending claims preserve order across out-of-order completion and never pin a field',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);const first='20261225113000',second='20261225113002';
  f.responses.push(buttonBatch([pendingCapture(2,first),pendingCapture(3,second)],{time:11,state:'processing'}));await f.link.tick();
  assert.equal(f.link.targets.size,2);assert.ok([...f.link.targets.values()].every(saved=>saved.target===null));assert.equal(f.link.state,'transcribing');
  f.responses.push(buttonBatch([continuityFinal(4,second,'Second room words','inventory_delta',3)],{time:11,state:'processing'}));await f.link.tick();assert.deepEqual(f.clipboard,[]);
  f.responses.push(buttonBatch([continuityFinal(5,first,'First room words','inventory_delta',2)],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,['First room words','Second room words']);assert.deepEqual(f.insertions,[]);
  f.responses.push(buttonBatch([pendingCapture(6,first,'inventory_delta',2),continuityFinal(7,first,'Duplicate','inventory_delta',2)],{time:11,state:'armed'}));await f.link.tick();
  assert.equal(f.link.targets.size,0);assert.deepEqual(f.clipboard,['First room words','Second room words']);await f.link.stop();
});

test('pending metadata cannot bypass final continuity proof or force current-field insertion',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);const sid='20261225113000';
  f.responses.push(buttonBatch([pendingCapture(2,sid)],{time:11,state:'processing'}));await f.link.tick();
  f.responses.push(buttonBatch([buttonEvent(3,'transcript.final',sid,{text:'No proof'})],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);assert.equal(f.link.targets.size,0);await f.link.stop();
  const g=fixture();await g.link.setEnabled(true);g.advance(1000);
  g.responses.push(buttonBatch([buttonEvent(1,'recording.started','known',{started_at:10.7})],{time:11}));await g.link.tick();assert.equal(g.link.targets.get('known').target,'fieldA');
  g.responses.push(buttonBatch([buttonEvent(2,'transcript.final','known',{text:'Explicit clipboard only',clipboard_only:true})],{time:11}));await g.link.tick();
  assert.deepEqual(g.insertions,[]);assert.deepEqual(g.clipboard,['Explicit clipboard only']);await g.link.stop();
});


test('validated observed-start resume shows recording but never restores a field target',async()=>{
  const f=fixture();await f.link.setEnabled(true);f.advance(1000);const sid='20261225113000';
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started',sid,{started_at:10.7})],{time:11}));await f.link.tick();assert.equal(f.link.targets.get(sid).target,'fieldA');
  f.responses.push(buttonBatch([{id:2,event:'watch.reset',payload:{state:'waiting',retained_segments:[],clipboard_only:true}}],{time:11,state:'waiting'}));await f.link.tick();
  const resumed=pendingCapture(3,sid,'observed_start',1,10.7);resumed.payload.recording=true;
  f.responses.push(buttonBatch([resumed],{time:11,state:'recording'}));await f.link.tick();
  assert.equal(f.link.state,'listening');assert.equal(f.link.targets.get(sid).recording,true);assert.equal(f.link.targets.get(sid).target,null);
  assert.equal(f.link.status().activity_visible,true);assert.equal(f.link.status().waiting_for_clip,false);
  f.responses.push(buttonBatch([buttonEvent(4,'recording.stopped',sid),continuityFinal(5,sid,'Resumed room recording','observed_start',1,10.7,10.9)],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Resumed room recording']);
  assert.ok(f.posts.every(item=>!item.route.includes('/record/')&&!item.route.includes('/live-link/')));await f.link.stop();
});


test('capacity notice gives bounded History guidance without disarming or copying',async()=>{
  const f=fixture();await f.link.setEnabled(true);
  f.responses.push(buttonBatch([{id:1,event:'watch.notice',payload:{reason:'history_only_capacity'}}],{state:'waiting'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.state,'finished');assert.equal(f.link.status().activity_visible,true);
  assert.equal(f.link.progress,'More recordings in History');assert.equal(f.link.reason,'This clip remains available in History.');
  assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
  f.advance(4501);f.responses.push(buttonBatch([],{state:'waiting'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.status().activity_visible,false);assert.equal(f.link.state,'waiting');
  assert.equal(f.posts.filter(item=>item.route.endsWith('/start')).length,1);await f.link.stop();
});


test('ambiguous offline batch shows History guidance and never guesses clipboard order',async()=>{
  const f=fixture();await f.link.setEnabled(true);
  f.responses.push(buttonBatch([{id:1,event:'watch.notice',payload:{reason:'history_only_ambiguous_batch',count:3}}],{state:'armed'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.state,'finished');assert.equal(f.link.status().activity_visible,true);
  assert.equal(f.link.progress,'Recordings ready in History');assert.equal(f.link.reason,'Choose an entry to copy.');
  assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);assert.equal(f.link.targets.size,0);
  f.advance(4501);f.responses.push(buttonBatch([],{state:'armed'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.state,'armed');assert.equal(f.link.status().activity_visible,false);
  assert.equal(f.posts.filter(item=>item.route.endsWith('/start')).length,1);await f.link.stop();
});


test('a voice command is acknowledged but never typed or copied',async()=>{
  for(const pinned of [false,true]){
    const f=fixture();if(!pinned)f.focus(null);await f.link.setEnabled(true);f.advance(1000);f.clipboard.push('Previous useful words');
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','order',{started_at:10.7}),buttonEvent(2,'transcript.final','order',{text:'',command:{name:'Say on the radio',target:'pinebox'}})],{time:11,state:'armed'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Previous useful words']);assert.deepEqual(f.insertions,[]);
    assert.equal(f.link.progress,'Command heard');assert.match(f.link.reason,/^Say on the radio/);assert.equal(f.link.enabled,true);
  }
});

test('automatic physical nonwords preserve clipboard, settle once and stay armed',async()=>{
  for(const pinned of [false,true])for(const text of ['',' \r\n\t ','.','\u2026','!?+-$','\uD83C\uDF99\uFE0F','\u0301']){
    const f=fixture();if(!pinned)f.focus(null);await f.link.setEnabled(true);f.advance(1000);
    f.clipboard.push('Previous useful words');
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','noise',{started_at:10.7}),buttonEvent(2,'transcript.final','noise',{text})],{time:11,state:'armed'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Previous useful words']);assert.deepEqual(f.insertions,[]);
    assert.equal(f.link.targets.size,0);assert.equal(f.link.seen.has('noise'),true);assert.equal(f.link.enabled,true);
    assert.equal(f.link.state,'finished');assert.equal(f.link.progress,'No words detected');
    assert.equal(f.link.reason,'Recording saved in History. Try again.');assert.equal(f.link.copied,false);
    f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','noise',{text:'Replayed replacement must not deliver'})],{time:11,state:'armed'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Previous useful words']);assert.deepEqual(f.insertions,[]);
    f.advance(2201);f.responses.push(buttonBatch([],{time:13.201,state:'armed'}));await f.link.tick();
    assert.equal(f.link.state,'armed');assert.equal(f.link.status().activity_visible,false);await f.link.stop();
  }
});

test('recovered automatic nonwords never overwrite useful clipboard even on replay',async()=>{
  for(const proof of ['observed','continuity']){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);f.clipboard.push('Keep these words');const sid='20261225125400';
    const make=(id,text)=>proof==='observed'?recoverable(id,sid,text):continuityFinal(id,sid,text);
    f.responses.push(buttonBatch([make(8,'.')],{time:11,state:'waiting'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Keep these words']);assert.deepEqual(f.insertions,[]);assert.equal(f.link.targets.size,0);
    assert.equal(f.link.seen.has(sid),true);assert.equal(f.link.progress,'No words detected');assert.equal(f.link.enabled,true);
    f.responses.push(buttonBatch([make(9,'Duplicate now contains words')],{time:11,state:'waiting'}));await f.link.tick();
    assert.deepEqual(f.clipboard,['Keep these words']);assert.deepEqual(f.insertions,[]);await f.link.stop();
  }
});

test('automatic delivery preserves single Unicode letters and numbers',async()=>{
  for(const text of ['I','7','\u4E00','\u0434','\u0661','e\u0301']){
    const f=fixture();await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','single',{started_at:10.7}),buttonEvent(2,'transcript.final','single',{text})],{time:11,state:'armed'}));await f.link.tick();
    assert.deepEqual(f.insertions,[{target:'fieldA',text:text+' '}]);await f.link.stop();
    const g=fixture();await g.link.setEnabled(true);g.advance(1000);
    g.responses.push(buttonBatch([recoverable(8,'20261225125400',text)],{time:11,state:'armed'}));await g.link.tick();
    assert.deepEqual(g.clipboard,[text]);assert.deepEqual(g.insertions,[]);await g.link.stop();
  }
});

test('legacy live and quick automatic finals ignore nonwords without losing later words',async()=>{
  for(const mode of ['live','clipboard']){
    const f=fixture();await f.link.start(mode);f.clipboard.push('Existing clipboard');
    f.responses.push(batch([event(1,'segment.started','noise'),event(2,'segment.final','noise','.')], 'listening'));await f.link.tick();
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Existing clipboard']);assert.equal(f.link.targets.size,0);
    f.responses.push(batch([event(3,'segment.final','noise','Replayed duplicate')], 'closed',true));await f.link.tick();
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,['Existing clipboard']);assert.equal(f.link.progress,'No words detected');
    await f.link.start(mode);f.responses.push(batch([event(1,'segment.started','valid'),event(2,'segment.final','valid','\u4E00'),event(3,'segment.final','punct','!')],'closed',true));await f.link.tick();
    if(mode==='live')assert.deepEqual(f.insertions,[{target:'fieldA',text:'\u4E00 '}]);
    else assert.deepEqual(f.clipboard,['Existing clipboard','\u4E00']);await f.link.stop();
  }
});

test('ignored earlier nonwords release later completed physical words in order',async()=>{
  const f=fixture();f.focus(null);await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([buttonEvent(1,'recording.started','first',{started_at:10.5}),buttonEvent(2,'recording.started','second',{started_at:10.7}),buttonEvent(3,'transcript.final','second',{text:'Keep the useful later words'})],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,[]);
  f.responses.push(buttonBatch([buttonEvent(4,'transcript.final','first',{text:'.'})],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(f.clipboard,['Keep the useful later words']);assert.equal(f.link.targets.size,0);assert.equal(f.link.enabled,true);await f.link.stop();
});

test('explicit manual History copy still permits punctuation-only text',async()=>{
  const f=installedHistoryHarness();
  try{
    f.item.text=' . ';await f.controller.start('live');const ev=f.event();f.handlers['pinespeak:activity-history-open'](ev);
    const result=await f.handlers['pinespeak:activity-history-copy'](ev,f.item.id);
    assert.equal(result.copied,true);assert.deepEqual(f.clipboard,[' . ']);
  }finally{f.controller.destroy();}
});


test('waiting widget hides retained pending work after its receipt but explicit History remains available',async()=>{
  const f=fixture(),ui=activityHarness({state:f.link.status()});f.link.notify=value=>ui.update(value);
  try{
    await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([buttonEvent(1,'recording.started','saved',{started_at:10.7}),buttonEvent(2,'recording.stopped','saved')],{time:11,state:'processing'}));await f.link.tick();
    const win=ui.instances[0],ev={sender:win.webContents,senderFrame:win.webContents.mainFrame};assert.equal(win.hidden,false);
    f.responses.push({...buttonBatch([{id:3,event:'watch.reset',payload:{retained_segments:['saved'],state:'waiting'}}],{time:11,state:'waiting'}),retained_segments:['saved']});await f.link.tick();
    assert.equal(f.link.status().live_speak_active,true);assert.equal(f.link.status().waiting_for_clip,true);
    assert.equal(win.hidden,false);assert.equal(ui.timers.size,1);[...ui.timers.values()][0]();assert.equal(win.hidden,true);
    f.advance(3501);f.responses.push({...buttonBatch([],{time:14.501,state:'waiting'}),retained_segments:['saved']});await f.link.tick();
    assert.equal(f.link.targets.size,1);assert.equal(f.link.enabled,true);assert.equal(f.link.status().activity_visible,false);assert.equal(win.hidden,true);
    ui.handlers['pinespeak:activity-history-open'](ev);assert.equal(win.hidden,false);assert.equal(win.options.focusable,false);
    ui.handlers['pinespeak:activity-history-close'](ev);assert.equal(win.hidden,true);assert.equal(f.link.enabled,true);
    f.responses.push(buttonBatch([{id:4,event:'state',payload:{state:'processing'}}],{time:14.501,state:'processing'}));await f.link.tick();
    assert.equal(win.hidden,false);assert.equal(f.link.state,'transcribing');
  }finally{ui.widget.destroy();await f.link.stop();}
});


const historyGesture=(id,requested=10.8,gesture='a'.repeat(32)+':1')=>({id,event:'history.requested',
  payload:{requested_at:requested,source:'device_double_tap',gesture_id:gesture}});

test('fresh hardware history request opens once using the last successful field monitor without capture or copy',async()=>{
  const f=fixture(),opened=[];f.link.onHistory=(point,current)=>{opened.push({point,current:current()});return {open:true};};
  await f.link.setEnabled(true);f.advance(1000);f.focus(null);
  f.responses.push(buttonBatch([historyGesture(1)],{time:11,state:'armed'}));await f.link.tick();
  assert.deepEqual(opened,[{point:{x:400,y:300},current:true}]);assert.equal(f.link.enabled,true);
  assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);assert.equal(f.link.targets.size,0);
  assert.equal(f.posts.length,1);assert.equal(f.posts[0].route,BUTTON_BASE+'/start');
  assert.equal(f.link.status().delivery_diagnostic.event,'history_requested');
  f.responses.push(buttonBatch([historyGesture(2)],{time:11,state:'armed'}));await f.link.tick();assert.equal(opened.length,1);
  f.responses.push(buttonBatch([{id:3,event:'watch.reset',payload:{state:'waiting',retained_segments:[]}},historyGesture(4)],{time:11,state:'waiting'}));await f.link.tick();assert.equal(opened.length,1);
  f.responses.push(buttonBatch([historyGesture(5,10.9,'a'.repeat(32)+':2')],{time:11,state:'armed'}));await f.link.tick();assert.equal(opened.length,2);await f.link.stop();
});

test('hardware history ignores malformed, stale, future, closed and prior-reset gestures',async()=>{
  for(const patch of [{source:'recording_stop'},{requested_at:5.999},{requested_at:11.001},{requested_at:'10.8'},
    {gesture_id:'arbitrary'},{gesture_id:'a'.repeat(32)+':0'},{gesture_id:'A'.repeat(32)+':1'},{gesture_id:'a'.repeat(32)+':'+'1'.repeat(21)}]){
    const f=fixture();let opened=0;f.link.onHistory=()=>{opened++;return {open:true};};await f.link.setEnabled(true);f.advance(1000);
    const item=historyGesture(1);Object.assign(item.payload,patch);f.responses.push(buttonBatch([item],{time:11,state:'armed'}));await f.link.tick();
    assert.equal(opened,0);assert.equal(f.link.enabled,true);assert.deepEqual(f.clipboard,[]);await f.link.stop();
  }
  for(const closed of [true,false]){
    const f=fixture();let opened=0;f.link.onHistory=()=>{opened++;return {open:true};};await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([historyGesture(1)],{time:11,state:'closed',closed}));await f.link.tick();assert.equal(opened,0);assert.equal(f.link.enabled,false);
  }
  const f=fixture();let opened=0;f.link.onHistory=()=>{opened++;return {open:true};};await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([historyGesture(1),{id:2,event:'watch.reset',payload:{state:'waiting',retained_segments:[]}}],{time:11,state:'waiting'}));await f.link.tick();
  assert.equal(opened,0);await f.link.stop();
});

test('hardware history counts transport delay and rejects a late poll after cancellation',async()=>{
  for(const cancel of [false,true]){
    const f=fixture(),pending=deferred();let opened=0;f.link.onHistory=()=>{opened++;return {open:true};};
    await f.link.setEnabled(true);f.advance(1000);f.link.get=()=>pending.promise;const tick=f.link.tick();await flushMicrotasks();
    if(cancel)await f.link.stop();else f.advance(5001);
    pending.resolve(buttonBatch([historyGesture(1)],{time:11,state:'armed'}));await tick;
    assert.equal(opened,0);assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);await f.link.stop();
  }
});

test('hardware history is inert in quick or legacy RTC modes and popup errors do not disarm',async()=>{
  for(const mode of ['live','clipboard']){
    const f=fixture();let opened=0;f.link.onHistory=()=>{opened++;return {open:true};};await f.link.start(mode);
    f.responses.push(batch([historyGesture(1)]));await f.link.tick();assert.equal(opened,0);await f.link.stop();
  }
  const f=fixture();f.link.onHistory=()=>{throw Error('Popup unavailable');};await f.link.setEnabled(true);f.advance(1000);
  f.responses.push(buttonBatch([historyGesture(1)],{time:11,state:'armed'}));await f.link.tick();
  assert.equal(f.link.enabled,true);assert.equal(f.link.status().delivery_diagnostic.reason,'popup_unavailable');await f.link.stop();
});

test('native History can open before readiness without touching screen and survives its initial trusted navigation',async()=>{
  const f=readinessFixture(),blocks=[];let point;f.options.onHistoryOpen=value=>blocks.push(value);
  f.screen.getDisplayNearestPoint=value=>{point=value;return {workArea:{x:0,y:0,width:1920,height:1040}};};
  const widget=createWidget(f.options);
  try{
    widget.update({mode:'button',enabled:true,state:'armed',activity_visible:false,live_speak_active:false});
    assert.deepEqual(widget.openHistory({x:800,y:600},()=>true),{open:true});
    assert.equal(f.reads(),0);assert.equal(f.windows.length,0);assert.deepEqual(blocks,[true]);await f.ready();
    const win=f.windows[0];assert.equal(f.windows.length,1);assert.equal(win.options.focusable,false);
    assert.equal(win.bounds.width,380);assert.equal(win.bounds.height,430);assert.deepEqual(point,{x:400,y:300});
    win.webContents.emit('did-start-navigation',{},'file:///pinespeak-activity.html',false,true);
    assert.deepEqual(blocks,[true]);win.webContents.emit('did-finish-load');
    assert.deepEqual(win.sent.findLast(item=>item[0]==='pinespeak:activity-history-state')[1],{open:true});
    win.webContents.emit('did-start-navigation',{},'file:///pinespeak-activity.html',false,true);
    assert.deepEqual(blocks,[true,false]);assert.equal(win.hidden,true);
  }finally{widget.destroy();}
});

test('destroy or ended lease cancels a pending native History open before readiness',async()=>{
  for(const destroy of [false,true]){
    const f=readinessFixture(),blocks=[];let current=true;f.options.onHistoryOpen=value=>blocks.push(value);
    const widget=createWidget(f.options);widget.update({mode:'button',enabled:true,state:'armed',activity_visible:false,live_speak_active:false});
    widget.openHistory({x:800,y:600},()=>current);assert.equal(f.reads(),0);
    if(destroy)widget.destroy();else{current=false;widget.update({mode:null,enabled:false,state:'disabled'});}
    await f.ready();assert.equal(f.windows.length,0);assert.deepEqual(blocks,[true,false]);
    if(destroy)assert.equal(f.reads(),0);widget.destroy();
  }
});

test('installed hardware History opens from quiet arming, blocks insertion and close preserves the lease',async()=>{
  const f=installedHistoryHarness();f.controller.clock=f.link.clock;
  try{
    await f.controller.setEnabled(true);assert.equal(f.widget()?.dead,true);f.advance(1000);
    f.responses.push(buttonBatch([historyGesture(1)],{time:11,state:'armed'}));await f.controller.tick();
    const win=f.widget();assert.ok(win);assert.equal(win.options.focusable,false);assert.equal(win.hidden,false);assert.equal(win.bounds.height,430);
    assert.equal(f.controller.uiBlocked,true);assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);assert.deepEqual(f.reads,[]);
    win.webContents.emit('did-finish-load');assert.deepEqual(win.sent.findLast(item=>item[0]==='pinespeak:activity-history-state')[1],{open:true});
    f.handlers['pinespeak:activity-history-close'](f.event());assert.equal(f.controller.uiBlocked,false);assert.equal(f.controller.enabled,true);
    assert.equal(win.hidden,true);assert.equal(f.posts.filter(item=>item.route.endsWith('/stop')).length,0);
    f.responses.push(buttonBatch([],{time:11,state:'armed'}));await f.controller.tick();
    f.advance(300);f.responses.push(buttonBatch([buttonEvent(2,'recording.started','owned',{started_at:11.1})],{time:11.3,state:'recording'}));await f.controller.tick();
    assert.equal(f.controller.targets.get('owned').target,'fieldA');
    f.responses.push(buttonBatch([historyGesture(3,11.2,'a'.repeat(32)+':2')],{time:11.3,state:'recording'}));await f.controller.tick();
    assert.equal(f.controller.targets.get('owned').target,null);f.handlers['pinespeak:activity-history-close'](f.event());
    assert.equal(f.controller.targets.get('owned').target,null);assert.equal(f.controller.enabled,true);assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
  }finally{f.controller.destroy();}
});


test('hardware History works without any editable field or helper and tolerates server clock skew',async()=>{
  for(const cause of ['unfocused','unsupported','probe_failure']){
    const f=fixture(),opened=[];f.focus(null);
    if(cause==='unsupported')f.native.capability=()=>({supported:false,reason:'No insertion adapter'});
    if(cause==='probe_failure')f.native.probe=async()=>{throw Error('Provider unavailable');};
    f.link.onHistory=(point,current)=>{opened.push({point,current:current()});return {open:true};};
    await f.link.setEnabled(true);f.advance(1000);
    f.responses.push(buttonBatch([historyGesture(1,49999.8)],{time:50000,state:'armed'}));await f.link.tick();
    assert.deepEqual(opened,[{point:null,current:true}]);assert.equal(f.link.enabled,true);
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);await f.link.stop();
  }
});


async function openInstalledHistory(f,disabled=false){
  await f.controller.start('live');
  if(disabled)await f.controller.stop();
  const ev=f.event();f.handlers['pinespeak:activity-history-open'](ev);return ev;
}

test('explicit History card pastes exact full text once into current field without lease or submission',async()=>{
  const f=installedHistoryHarness();
  try{
    const ev=await openInstalledHistory(f,true),full='A'.repeat(4500)+'\nfull final paragraph\tend.';
    f.setDetail(async()=>({...f.item,text:full}));
    f.focus('fieldB');
    const result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    assert.deepEqual(result,{inserted:true,id:f.item.id});
    assert.deepEqual(f.pastes,[{target:'fieldB',text:full}]);assert.deepEqual(f.insertions,[]);
    assert.equal(f.reads.at(-1),'/api/pinespeak/history/capture%3Asaved-1');
    assert.equal(f.controller.enabled,false);assert.equal(f.controller.uiBlocked,true);
    assert.equal(f.widget().options.focusable,false);assert.equal(f.widget().bounds.height,430);
    assert.deepEqual(f.clipboard,[full]);assert.equal(f.posts.length,2);
    f.handlers['pinespeak:activity-history-close'](ev);assert.equal(f.controller.uiBlocked,false);
  }finally{f.controller.destroy();}
});

test('History insert validates owning renderer, active panel and ID before any lookup or native probe',async()=>{
  const f=installedHistoryHarness();
  try{
    await f.controller.start('live');const ev=f.event(),insert=f.handlers['pinespeak:activity-history-insert'];
    await assert.rejects(()=>insert(ev,f.item.id),/Open transcript history/);
    f.handlers['pinespeak:activity-history-open'](ev);
    const probes=f.probed();
    for(const fake of [{sender:{}},{sender:ev.sender},{sender:ev.sender,senderFrame:{}}])
      await assert.rejects(()=>insert(fake,f.item.id),/activity window/);
    for(const id of ['capture:../x','capture:'+'x'.repeat(81),'wrong:id',{id:f.item.id,text:'injected'}])
      await assert.rejects(()=>insert(ev,id),/Choose a saved transcript/);
    assert.equal(f.probed(),probes);assert.deepEqual(f.reads,[]);assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});

test('History insert rejects mismatched, pending, empty and oversize full text without truncation',async()=>{
  const f=installedHistoryHarness();
  try{
    const ev=await openInstalledHistory(f);
    for(const [change,reason]of [[{id:'capture:other'},'transcript_unavailable'],[{transcript_ready:false},'transcript_unavailable'],
      [{status:'pending'},'transcript_unavailable'],[{text:' \n\t '},'transcript_unavailable'],[{text:'x'.repeat(2000001)},'transcript_too_long'],[{text:'bad\u0000text'},'invalid_text']]){
      f.setDetail(async()=>({...f.item,...change}));
      const result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
      assert.equal(result.inserted,false);assert.equal(result.reason,reason);
    }
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);assert.equal(f.widget().bounds.height,430);
    f.setDetail(async()=>({...f.item,text:'x'.repeat(12000)+'\nfinal complete line'}));
    assert.equal((await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id)).inserted,true);
    assert.equal(f.pastes[0].text,'x'.repeat(12000)+'\nfinal complete line');assert.equal(f.clipboard[0],f.pastes[0].text);assert.deepEqual(f.insertions,[]);
  }finally{f.controller.destroy();}
});

test('History insertion unavailable or missing editable field gives guidance without clipboard fallback',async()=>{
  const f=installedHistoryHarness();
  try{
    const ev=await openInstalledHistory(f);f.focus(null);
    let result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    assert.equal(result.reason,'no_text_field');assert.deepEqual(f.reads,[]);
    f.native.capability=()=>({supported:false});
    result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    assert.equal(result.reason,'insertion_unavailable');assert.deepEqual(f.reads,[]);
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});

test('History does not retarget after focus changes during full-text fetch',async()=>{
  const f=installedHistoryHarness();
  try{
    const ev=await openInstalledHistory(f);
    f.setDetail(async()=>{f.focus('fieldB');return {...f.item};});
    const result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    assert.equal(result.reason,'focus_changed');assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
    assert.equal(f.controller.enabled,true);assert.equal(f.widget().bounds.height,430);
  }finally{f.controller.destroy();}
});

test('History insert blocks duplicate actions and close, reopen, destroy or disarm cancel a pending lookup',async()=>{
  for(const cancel of ['close','reopen','destroy','disarm','navigate']){
    const f=installedHistoryHarness(),pending=deferred();
    try{
      const ev=await openInstalledHistory(f);f.setDetail(()=>pending.promise);
      const action=f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
      await new Promise(setImmediate);assert.equal(f.reads.length,1);
      await assert.rejects(()=>f.handlers['pinespeak:activity-history-insert'](ev,f.item.id),/already in progress/);
      await assert.rejects(()=>f.handlers['pinespeak:activity-history-copy'](ev,f.item.id),/already being inserted/);
      if(cancel==='destroy')f.controller.destroy();
      else if(cancel==='disarm')await f.controller.stop();
      else if(cancel==='navigate')f.main.webContents.emit('did-start-navigation',{},'file://index',false,true);
      else {f.handlers['pinespeak:activity-history-close'](ev);if(cancel==='reopen')f.handlers['pinespeak:activity-history-open'](ev);}
      pending.resolve({...f.item});await assert.rejects(action,/closed|cancelled|activity window/);
      assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
    }finally{f.controller.destroy();}
  }
});

test('History insert waits for existing copy and does not retry partial or uncertain native delivery',async()=>{
  const f=installedHistoryHarness(),pending=deferred();
  try{
    const ev=await openInstalledHistory(f);f.setDetail(()=>pending.promise);
    const copy=f.handlers['pinespeak:activity-history-copy'](ev,f.item.id);
    await assert.rejects(()=>f.handlers['pinespeak:activity-history-insert'](ev,f.item.id),/already in progress/);
    pending.resolve({...f.item});await copy;const copied=f.clipboard.length;
    let attempts=0;f.setDetail(async()=>({...f.item}));
    for(const [nativeResult,reason]of [[{ok:false,partial:true},'partial_insert'],[{ok:false},'insertion_unconfirmed'],[{ok:false,code:'focus_changed'},'focus_changed'],[{ok:false,code:'clipboard_changed',copied:false},'clipboard_changed'],[{ok:false,code:'clipboard_unavailable'},'clipboard_unavailable'],[{ok:false,code:'invalid_text'},'invalid_text']]){
      f.native.paste=async()=>{attempts++;return nativeResult;};
      const result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
      assert.equal(result.inserted,false);assert.equal(result.reason,reason);
    }
    f.native.paste=async()=>{attempts++;throw Error('raw helper details must stay private');};
    const result=await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    assert.equal(result.reason,'insertion_unconfirmed');assert.doesNotMatch(JSON.stringify(result),/raw helper/);
    assert.equal(attempts,7);assert.equal(f.clipboard.length,copied);assert.equal(f.widget().bounds.height,430);
  }finally{f.controller.destroy();}
});

test('closing History during helper preparation prevents native probe or insertion',async()=>{
  const f=installedHistoryHarness(),pending=deferred();
  try{
    const ev=await openInstalledHistory(f),probes=f.probed();f.native.prepare=()=>pending.promise;
    const action=f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    f.handlers['pinespeak:activity-history-close'](ev);pending.resolve();
    await assert.rejects(action,/closed before insertion/);
    assert.equal(f.probed(),probes);assert.deepEqual(f.reads,[]);assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});

test('History closure revokes only its insertion signal and suppresses late success',async()=>{
  const f=installedHistoryHarness(),pending=deferred();let signal;
  try{
    const ev=await openInstalledHistory(f);f.native.paste=async(_target,_text,options)=>{signal=options.signal;return pending.promise;};
    const action=f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    await new Promise(setImmediate);assert.equal(signal.aborted,false);
    const cancels=f.cancelled();f.handlers['pinespeak:activity-history-close'](ev);
    assert.equal(signal.aborted,true);assert.equal(f.cancelled(),cancels);assert.equal(f.controller.enabled,true);
    pending.resolve({ok:true});await assert.rejects(action,/closed before insertion/);
    assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});

test('native request cannot spawn after scoped cancellation while helper preparation is pending',async()=>{
  const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),pending=deferred(),calls=[];
  const fakeFs={existsSync:()=>true,readFileSync:()=>Buffer.from('synthetic helper'),mkdirSync:()=>{},writeFileSync:()=>{}};
  const context={module:{exports:{}},require:name=>name==='node:fs'?fakeFs:require(name),__dirname:path.dirname(require.resolve('../integrations/pinespeak-live-link.cjs')),
    process:{env:{WINDIR:'C:\\Windows'},platform:'win32'},AbortController,Buffer,setTimeout,clearTimeout};
  vm.runInNewContext(fs.readFileSync(require.resolve('../integrations/pinespeak-live-link.cjs'),'utf8'),context);
  const native=context.module.exports.makeNative({userData:'synthetic',source:'synthetic.cs',platform:'win32',run:async(_exe,_args,input)=>{
    const body=JSON.parse(input);calls.push(body.op);if(body.op==='selftest')return pending.promise;return JSON.stringify({ok:true});
  }});
  const abort=new AbortController(),action=native.paste('fieldA','words',{signal:abort.signal});
  assert.deepEqual(calls,['selftest']);abort.abort();pending.resolve(JSON.stringify({ok:true,rejects_newline:true,focus_policy_passed:true,paste_policy_passed:true}));
  await assert.rejects(action,/cancelled/);assert.deepEqual(calls,['selftest']);
});


test('native transport gives explicit paste eight seconds and preserves exact text while legacy insert stays unchanged',async()=>{
  const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),calls=[];
  const fakeFs={existsSync:()=>true,readFileSync:()=>Buffer.from('synthetic paste helper'),mkdirSync:()=>{},writeFileSync:()=>{}};
  const context={module:{exports:{}},require:name=>name==='node:fs'?fakeFs:require(name),__dirname:path.dirname(require.resolve('../integrations/pinespeak-live-link.cjs')),
    process:{env:{WINDIR:'C:\\Windows'},platform:'win32'},AbortController,Buffer,setTimeout,clearTimeout};
  vm.runInNewContext(fs.readFileSync(require.resolve('../integrations/pinespeak-live-link.cjs'),'utf8'),context);
  const native=context.module.exports.makeNative({userData:'synthetic',source:'synthetic.cs',platform:'win32',run:async(_exe,_args,input,timeout,signal)=>{
    const body=JSON.parse(input);calls.push({body,timeout,signal});
    return JSON.stringify(body.op==='selftest'?{ok:true,rejects_newline:true,focus_policy_passed:true,paste_policy_passed:true}:{ok:true,copied:body.op==='paste',inputs_sent:body.op==='paste'?4:undefined});
  }});
  const full='word\n'.repeat(2500)+'Final text \u00e9 \u4f60\u597d \ud83d\ude00';
  await native.paste('fieldA',full);await native.insert('fieldA','live words');await native.probe();
  assert.deepEqual(calls.map(x=>[x.body.op,x.timeout]),[['selftest',3000],['paste',8000],['insert',2000],['probe',2000]]);
  assert.equal(calls[1].body.text,full);assert.equal(calls[1].body.target,'fieldA');assert.equal(calls[1].signal.aborted,false);
});

test('History paste diagnostics contain counts only and never transcript, target or raw provider errors',async()=>{
  const f=installedHistoryHarness(),diagnostics=[];f.controller.diagnostic=value=>diagnostics.push(value);
  try{
    const ev=await openInstalledHistory(f);await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    const receipt=diagnostics.find(x=>x.event==='history_paste');assert.equal(receipt.inputs_sent,4);assert.equal(receipt.chars,f.item.text.length);
    assert.equal(receipt.reason,'sent');assert.equal(JSON.stringify(receipt).includes(f.item.text),false);assert.equal(JSON.stringify(receipt).includes('fieldA'),false);
    assert.deepEqual(f.insertions,[]);assert.deepEqual(f.clipboard,[f.item.text]);
  }finally{f.controller.destroy();}
});

test('pasting or copying from History tells Spark the recording was used, by identifier only',async()=>{
  const f=installedHistoryHarness();
  try{
    const ev=await openInstalledHistory(f);await f.handlers['pinespeak:activity-history-insert'](ev,f.item.id);
    f.controller.reportHistoryUse('capture:abc','history_copied');
    f.controller.reportHistoryUse('recording:r1','history_copied');
    await new Promise(r=>setImmediate(r));
    const used=f.posts.filter(x=>x.route.endsWith('/profiler/delivery')).map(x=>x.body);
    assert.deepEqual(used.filter(x=>x.session_id==='r1'),[{session_id:'r1',delivery_mode:'history_copied'}]);
    assert.equal(used.some(x=>x.session_id==='abc'),false);
    if(f.item.id.startsWith('recording:'))assert.ok(used.some(x=>x.delivery_mode==='history_inserted'));
    assert.equal(JSON.stringify(used).includes(f.item.text),false);
  }finally{f.controller.destroy();}
});


async function armedHistoryHarness(){
  const f=installedHistoryHarness();f.controller.clock=f.link.clock;
  await f.controller.start('live');await f.controller.stop();
  f.posts.length=0;await f.controller.setEnabled(true);
  f.handlers['pinespeak:activity-history-open'](f.event());return f;
}

test('both History X routes hide the whole window while an idle physical watch remains armed',async()=>{
  for(const channel of ['pinespeak:activity-history-dismiss','pinespeak:activity-stop']){
    const f=await armedHistoryHarness();
    try{
      const before=f.controller.status(),shows=f.widget().shows,cancels=f.cancelled(),ev=f.event();
      const result=f.handlers[channel](ev);
      if(channel.endsWith('-dismiss'))assert.deepEqual(result,{open:false,dismissed:true});
      assert.equal(f.controller.enabled,true);assert.equal(f.controller.mode,'button');
      assert.equal(f.controller.lease,'lease1');assert.equal(f.controller.uiBlocked,false);
      assert.equal(f.controller.status().capture_generation,before.capture_generation);
      assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
      assert.equal(f.cancelled(),cancels);assert.equal(f.widget().hidden,true);
      for(let i=0;i<3;i++)f.controller.emit();
      f.widget().webContents.emit('did-finish-load');
      assert.equal(f.widget().hidden,true);assert.equal(f.widget().shows,shows);
      assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.pastes,[]);
      f.handlers['pinespeak:activity-history-open'](ev);
      assert.equal(f.widget().hidden,false);assert.equal(f.controller.uiBlocked,true);
      f.handlers['pinespeak:activity-history-close'](ev);
      assert.equal(f.widget().hidden,true);assert.equal(f.controller.enabled,true);
    }finally{f.controller.destroy();}
  }
});

test('History dismissal during a physical capture suppresses its processing and receipt until a new capture',async()=>{
  const f=await armedHistoryHarness();
  try{
    f.advance(1000);f.responses.push(buttonBatch([buttonEvent(1,'recording.started','first',{started_at:10.7})],{time:11}));await f.controller.tick();
    const generation=f.controller.status().capture_generation,shows=f.widget().shows,ev=f.event();
    f.handlers['pinespeak:activity-history-dismiss'](ev);
    assert.equal(f.controller.enabled,true);assert.equal(f.controller.buttonRecording,true);assert.equal(f.widget().hidden,true);
    f.responses.push(buttonBatch([buttonEvent(2,'recording.stopped','first')],{time:11}));await f.controller.tick();
    assert.equal(f.controller.state,'transcribing');assert.equal(f.widget().hidden,true);
    f.responses.push(buttonBatch([buttonEvent(3,'transcript.final','first',{text:'Completed existing capture'})],{time:11}));await f.controller.tick();
    assert.equal(f.controller.status().capture_generation,generation);assert.equal(f.widget().hidden,true);
    assert.equal(f.widget().shows,shows);assert.deepEqual(f.clipboard,['Completed existing capture']);
    f.responses.push(buttonBatch([buttonEvent(4,'recording.started','first',{started_at:11})],{time:11}));await f.controller.tick();
    assert.equal(f.controller.status().capture_generation,generation);assert.equal(f.widget().hidden,true);
    f.advance(1000);f.responses.push(buttonBatch([buttonEvent(5,'recording.started','second',{started_at:11.7})],{time:12}));await f.controller.tick();
    assert.equal(f.controller.status().capture_generation,generation+1);assert.equal(f.widget().hidden,false);
    assert.equal(f.widget().bounds.height,58);assert.equal(f.controller.enabled,true);
    assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
  }finally{f.controller.destroy();}
});

test('dismissed History rejects a pending page and never flashes on repeated capture status or load',async()=>{
  const pending=deferred(),state={mode:'button',enabled:true,state:'listening',live_speak_active:true,activity_visible:true,capture_generation:7};
  const f=activityHarness({state,getHistory:()=>pending.promise});
  try{
    f.widget.openHistory();const page=f.handlers['pinespeak:activity-history-list'](f.event),shows=f.win.shows;
    f.handlers['pinespeak:activity-history-dismiss'](f.event);
    pending.resolve({items:[],total:0});await assert.rejects(page,/was closed/);
    for(const value of ['listening','transcribing','copied','finished','starting'])f.update({...state,state:value});
    f.win.webContents.emit('did-finish-load');
    assert.equal(f.win.hidden,true);assert.equal(f.win.shows,shows);assert.equal(f.timers.size,0);
    assert.deepEqual(f.blocks,[true,false]);assert.equal(f.stops(),0);
    f.update({...state,capture_generation:8});assert.equal(f.win.hidden,false);
  }finally{f.widget.destroy();}
});

test('History dismissal aborts pending full-text copy or paste lookup without stopping the watch',async()=>{
  for(const action of ['copy','insert']){
    const f=await armedHistoryHarness(),pending=deferred();
    try{
      f.setDetail(()=>pending.promise);const ev=f.event();
      const result=f.handlers['pinespeak:activity-history-'+action](ev,f.item.id);
      await new Promise(setImmediate);assert.equal(f.reads.length,1);
      f.handlers['pinespeak:activity-history-dismiss'](ev);
      pending.resolve({...f.item});await assert.rejects(result,/closed before/);
      assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.pastes,[]);assert.equal(f.widget().hidden,true);
      assert.equal(f.controller.enabled,true);assert.equal(f.controller.uiBlocked,false);
      assert.equal(f.posts.filter(x=>x.route.endsWith('/stop')).length,0);
    }finally{f.controller.destroy();}
  }
});

test('History dismissal revokes only a pending paste signal and ignores its late success',async()=>{
  const f=await armedHistoryHarness(),pending=deferred();let signal;
  try{
    f.native.paste=async(_target,_text,options)=>{signal=options.signal;return pending.promise;};
    const result=f.handlers['pinespeak:activity-history-insert'](f.event(),f.item.id);
    await new Promise(setImmediate);assert.equal(signal.aborted,false);
    const cancels=f.cancelled();f.handlers['pinespeak:activity-history-dismiss'](f.event());
    assert.equal(signal.aborted,true);assert.equal(f.cancelled(),cancels);assert.equal(f.controller.enabled,true);
    pending.resolve({ok:true});await assert.rejects(result,/closed before insertion/);
    f.controller.emit();assert.equal(f.widget().hidden,true);assert.deepEqual(f.clipboard,[]);
  }finally{f.controller.destroy();}
});

test('History dismissed before Electron readiness never opens later and explicit reopen remains available',async()=>{
  const f=readinessFixture(),state={enabled:true,mode:'button',state:'armed',capture_generation:0,activity_visible:false};
  f.options.getStatus=()=>state;const widget=createWidget(f.options);
  try{
    widget.update(state);widget.openHistory();assert.equal(f.reads(),0);
    assert.deepEqual(widget.dismissHistory(),{open:false,dismissed:true});
    await f.ready();assert.equal(f.windows.length,0);
    widget.openHistory();assert.equal(f.windows.length,1);assert.equal(f.windows[0].hidden,false);
    widget.destroy();assert.deepEqual(widget.dismissHistory(),{open:false,dismissed:true});
    assert.deepEqual(widget.openHistory(),{open:false});
  }finally{widget.destroy();}
});


// Remembered desktop wake observes only fresh, recipient-scoped UI gestures.
function wakeFixture(){
  const f=fixture(),pages=[],opened=[];f.link.historyWakeEnabled=true;
  f.link.post=async(route,body)=>{f.posts.push({route,body});return pages.shift()||{recipient:false,state:'waiting',events:[],server_time:10};};
  f.link.onHistory=(point,current)=>{opened.push({point,current});return {open:true};};
  return {...f,pages,opened};
}
const wakePage=(body=historyGesture(1,9.8).payload,extra={})=>({recipient:true,state:'ready',server_time:10,
  events:[{event:'history.requested',payload:body}],...extra});

test('desktop identity is stable private metadata and remembers only explicit successful use',async t=>{
  const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
  const {desktopIdentity}=require('../integrations/pinespeak-live-link.cjs');
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'pinespeak-identity-'));t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const first=desktopIdentity(dir),second=desktopIdentity(dir);
  assert.equal(first.clientInstance,second.clientInstance);assert.equal(second.remembered,false);
  assert.match(first.clientInstance,/^[a-f0-9-]{36}$/);assert.equal(first.remember(),true);
  const restored=desktopIdentity(dir);assert.equal(restored.remembered,true);assert.equal(restored.clientInstance,first.clientInstance);
  const stored=JSON.parse(fs.readFileSync(path.join(dir,'pinespeak-desktop.json'),'utf8'));
  assert.deepEqual(Object.keys(stored).sort(),['client_instance','history_wake','version']);
  fs.writeFileSync(path.join(dir,'pinespeak-desktop.json'),'{broken');
  const repaired=desktopIdentity(dir);assert.notEqual(repaired.clientInstance,first.clientInstance);assert.equal(repaired.remembered,false);
  const a=fixture(),b=fixture();a.link.clientInstance=restored.clientInstance;b.link.clientInstance=restored.clientInstance;
  assert.notEqual(a.link.observerInstance,b.link.observerInstance);
});

test('only a successful explicit physical watch remembers desktop wake; never quick capture or failed arm',async()=>{
  for(const mode of ['button','clipboard']){
    const f=fixture();let remembered=0;f.link.rememberHistory=()=>remembered++;
    await f.link.start(mode);assert.equal(remembered,mode==='button'?1:0);assert.equal(f.link.historyWakeEnabled,mode==='button');
    f.link.closeHistoryWake();await f.link.stop();assert.equal(f.timers.size,0);
  }
  const f=fixture();let remembered=0;f.link.rememberHistory=()=>remembered++;f.link.post=async()=>{throw Error('busy');};
  await assert.rejects(()=>f.link.setEnabled(true),/busy/);assert.equal(remembered,0);assert.equal(f.link.historyWakeEnabled,false);
});

test('disabled last-recipient gesture opens noncapturing History once and preserves exact active-lease isolation',async()=>{
  const f=wakeFixture();
  try{
    f.pages.push(wakePage());await f.link.pollHistoryWake();
    assert.equal(f.opened.length,1);assert.equal(f.opened[0].current(),true);assert.equal(f.link.enabled,false);
    assert.equal(f.probed(),0);assert.equal(f.prepared(),0);assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
    assert.deepEqual(f.posts[0],{route:BUTTON_BASE+'/history-wake/poll',body:{client_instance:f.link.clientInstance,observer_instance:f.link.observerInstance}});
    await f.link.stop();f.pages.push(wakePage());await f.link.pollHistoryWake();assert.equal(f.opened.length,1);
    assert.ok(f.posts.every(row=>row.route.endsWith('/history-wake/poll')));
    assert.equal(f.opened[0].current(),false);
  }finally{f.link.closeHistoryWake();}
});

test('passive wake rejects other owners, active leases, malformed or expired gestures and tolerates server clock skew',async()=>{
  const pages=[wakePage(undefined,{recipient:false}),wakePage(undefined,{state:'busy'}),wakePage(undefined,{state:'active'}),
    wakePage({...historyGesture(1).payload,requested_at:4.9}),wakePage({...historyGesture(1).payload,requested_at:10.1}),
    wakePage({...historyGesture(1).payload,source:'recording_stop'}),wakePage({...historyGesture(1).payload,gesture_id:'bad'}),
    wakePage(undefined,{server_time:'10'})];
  for(const page of pages){const f=wakeFixture();f.pages.push(page);await f.link.pollHistoryWake();assert.equal(f.opened.length,0);assert.equal(f.link.state,'disabled');f.link.closeHistoryWake();}
  const f=wakeFixture();f.pages.push(wakePage({...historyGesture(1).payload,requested_at:49999.8},{server_time:50000}));
  await f.link.pollHistoryWake();assert.equal(f.opened.length,1);f.link.closeHistoryWake();
});

test('wake polls are single-flight, future guards reject transport delay and cancellation, and failures remain quiet',async()=>{
  for(const cause of ['delay','stop','close','active']){
    const f=wakeFixture(),pending=deferred();f.link.post=async(route,body)=>{f.posts.push({route,body});return pending.promise;};
    const poll=f.link.pollHistoryWake();await f.link.pollHistoryWake();assert.equal(f.posts.length,1);
    if(cause==='delay')f.advance(5001);
    if(cause==='stop')await f.link.stop();
    if(cause==='close')f.link.closeHistoryWake();
    if(cause==='active'){f.link.enabled=true;f.link.mode='button';}
    pending.resolve(wakePage());await poll;assert.equal(f.opened.length,0);assert.deepEqual(f.clipboard,[]);
    if(cause==='close')assert.equal(f.timers.size,0);f.link.closeHistoryWake();
  }
  const f=wakeFixture();f.link.post=async()=>{throw Error('temporary unavailable');};await f.link.pollHistoryWake();
  assert.equal(f.link.state,'disabled');assert.equal(f.states.length,0);assert.equal(f.opened.length,0);assert.equal(f.timers.size,1);f.link.closeHistoryWake();
  const g=fixture();await g.link.pollHistoryWake();assert.equal(g.posts.length,0);assert.equal(g.timers.size,0);
});

test('remembered install schedules passive wake without capture and main close cancels it',async()=>{
  const f=fixture(),handlers={},app=new EventEmitter(),main=new EventEmitter();
  main.webContents=new EventEmitter();main.webContents.mainFrame={};main.webContents.send=()=>{};main.isDestroyed=()=>false;
  const identity={clientInstance:'11111111-2222-3333-4444-555555555555',remembered:true,persistent:true,remember:()=>true};
  const link=install({ipcMain:{handle:(name,fn)=>handlers[name]=fn},app,getWindow:()=>main,identity,
    get:f.link.get,post:f.link.post,native:f.native,clipboard:{writeText:text=>f.clipboard.push(text)},
    schedule:f.link.schedule,cancel:f.link.cancel,clock:f.link.clock});
  assert.equal(link.clientInstance,identity.clientInstance);assert.equal(f.timers.size,1);
  assert.equal(f.posts.length,0);assert.equal(f.probed(),0);assert.equal(link.enabled,false);
  main.emit('closed');assert.equal(f.timers.size,0);await link.pollHistoryWake();assert.equal(f.posts.length,0);
});

test('passive wake remains ready-safe and cancellation before Electron ready suppresses its popup',async()=>{
  const f=wakeFixture(),ready=readinessFixture();ready.options.getStatus=()=>f.link.status();
  const widget=createWidget(ready.options);f.link.onHistory=(point,current)=>widget.openHistory(point,current);
  f.pages.push(wakePage());await f.link.pollHistoryWake();assert.equal(ready.windows.length,0);assert.equal(ready.reads(),0);
  f.link.closeHistoryWake();await ready.ready();assert.equal(ready.windows.length,0);widget.destroy();
});

test('explicit popup Enable quietly arms without copying, focusing or closing History',async()=>{
  const f=installedHistoryHarness();
  try{
    const ev=await openInstalledHistory(f,true),before=f.posts.length;
    const state=await f.handlers['pinespeak:activity-enable-live-link'](ev);
    assert.equal(state.enabled,true);assert.equal(state.mode,'button');assert.equal(state.state,'armed');
    assert.equal(f.posts.length,before+1);assert.equal(f.posts.at(-1).route,BUTTON_BASE+'/start');
    assert.equal(f.widget().hidden,false);assert.equal(f.widget().options.focusable,false);assert.equal(f.widget().bounds.height,430);
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
    await f.handlers['pinespeak:activity-enable-live-link'](ev);assert.equal(f.posts.length,before+1);
    f.handlers['pinespeak:activity-history-dismiss'](ev);assert.equal(f.widget().hidden,true);assert.equal(f.controller.enabled,true);
  }finally{f.controller.destroy();}
});

test('popup dismissal cancels only a newly pending enable and rejects its late lease without revival',async()=>{
  const f=installedHistoryHarness(),pending=deferred();
  try{
    const ev=await openInstalledHistory(f,true);const before=f.posts.length;
    f.controller.post=async(route,body)=>{f.posts.push({route,body});return route.endsWith('/start')?pending.promise:{};};
    const enabling=f.handlers['pinespeak:activity-enable-live-link'](ev);await flushMicrotasks();
    await assert.rejects(()=>f.handlers['pinespeak:activity-enable-live-link'](ev),/already being enabled/);
    assert.equal(f.controller.state,'starting');f.handlers['pinespeak:activity-history-dismiss'](ev);
    assert.equal(f.controller.enabled,false);assert.equal(f.controller.state,'disabled');assert.equal(f.widget().hidden,true);
    pending.resolve({id:'late-enabled',state:'armed'});await assert.rejects(enabling,/closed before enabling/);
    assert.equal(f.controller.enabled,false);assert.equal(f.widget().hidden,true);
    assert.deepEqual(f.posts.slice(before).map(row=>row.route),[BUTTON_BASE+'/start',BUTTON_BASE+'/late-enabled/stop']);
    assert.deepEqual(f.clipboard,[]);assert.deepEqual(f.insertions,[]);
  }finally{f.controller.destroy();}
});

test('active-PC presence watcher claims desktop and takes over Live Link on user activity without ping-pong',async()=>{
  let now=10000,idle=30,claims=0,starts=0,takeOver=true;
  const scheduled=[];
  const link=new LiveLink({
    get:async()=>({state:'armed',events:[],next_cursor:0,server_time:now/1000}),
    post:async(route)=>{
      if(route===BUTTON_BASE+'/claim'){claims++;return {claimed:true,already_active:false,take_over:takeOver,server_time:now/1000};}
      if(route===BUTTON_BASE+'/start'){starts++;return {id:'lease-'+starts,state:'armed'};}
      return {};
    },
    native:{capability:()=>({supported:true}),prepare:async()=>{},probe:async()=>({ok:true,editable:true,target:'fieldA'}),insert:async()=>({ok:true}),cancel:()=>{}},
    clipboard:{writeText:()=>{}},
    getIdleSeconds:()=>idle,
    clock:()=>now,
    schedule:(fn,ms)=>{const id={fn,ms};scheduled.push(id);return id;},
    cancel:()=>{},
  });
  await link.checkPresence();
  assert.equal(claims,0);assert.equal(link.userWasIdle,true);
  // User walks up and moves mouse on this PC
  idle=0;now+=2000;
  await link.checkPresence();
  assert.equal(claims,1);assert.equal(starts,1);assert.equal(link.enabled,true);assert.equal(link.mode,'button');
  // Another PC takes over the lease
  link.loseButtonLease(link.epoch,'transferred');
  assert.equal(link.enabled,false);assert.equal(link.isServerRecipient,false);
  // Immediately after transfer, PC must NOT ping-pong steal back even if idle is 1s
  idle=1;now+=1000;
  await link.checkPresence();
  assert.equal(claims,1);
  // After cooldown AND fresh input (idle===0), PC can reclaim cleanly
  idle=0;now+=4000;takeOver=false;
  await link.checkPresence();
  assert.equal(claims,2);assert.equal(link.isServerRecipient,true);
  link.closeHistoryWake();
});

test('universal button paste delivers Live Link dictation into non-UIA text boxes while blocking password fields',async()=>{
  let now=10000,uiaResult={ok:false,code:'unsupported_text_control'},pasteResult={ok:true,editable:true,target:'hwnd:4242',app:'main.py - pineSpeak - Visual Studio Code',point:{x:100,y:200}};
  const pastes=[],inserts=[],clipboard=[],reports=[];
  const pages=[
    {state:'recording',server_time:10,next_cursor:1,items:[{id:1,event:'recording.started',payload:{segment_id:'20261226080001',started_at:10}}]},
    {state:'armed',server_time:12,next_cursor:2,items:[{id:2,event:'transcript.final',payload:{segment_id:'20261226080001',session_id:'20261226080001',text:'hello any text box'}}]},
  ];
  const link=new LiveLink({
    get:async()=>pages.shift()||{state:'armed',server_time:now/1000,next_cursor:2,items:[]},
    post:async(route,body)=>route.endsWith('/profiler/delivery')?(reports.push(body),{}):route===BUTTON_BASE+'/start'?{id:'btn-1',state:'armed'}:{},
    native:{
      capability:()=>({supported:true}),prepare:async()=>{},universalButtonPaste:true,
      probe:async(opts)=>opts?.paste?pasteResult:uiaResult,
      insert:async(target,text)=>{inserts.push({target,text});return {ok:true};},
      paste:async(target,text)=>{pastes.push({target,text});return {ok:true,copied:true,inputs_sent:4};},
      cancel:()=>{},
    },
    clipboard:{writeText:text=>clipboard.push(text)},
    clock:()=>now,schedule:()=>null,cancel:()=>{},
  });
  await link.setEnabled(true);
  await link.tickButton(link.epoch);
  now+=500;
  await link.tickButton(link.epoch);
  assert.equal(pastes.length,1);assert.equal(pastes[0].target,'hwnd:4242');assert.equal(pastes[0].text,'Hello any text box. ');
  assert.equal(reports.at(-1)?.target_app,'main.py - pineSpeak - Visual Studio Code');
  assert.deepEqual(inserts,[]);
  // Modifier held / unavailable paste focus must still block cleanly
  pasteResult={ok:false,code:'modifier_held'};
  const blockedFocus=await link.probeFocus();
  assert.equal(blockedFocus,null);assert.equal(link.focusCode,'modifier_held');
  link.closeHistoryWake();
});

test('formatDialogue cleans choppy Whisper newlines, spacing, capitalization, and pronouns cleanly',()=>{
  const raw=" need that clip history window put the element that i have outlined at the bottom on that\nbottom line\nso that way there's more room for the text that has been showing\ni want this room to be optimal so i don't want any wasted space\n";
  assert.equal(
    formatDialogue(raw),
    "Need that clip history window put the element that I have outlined at the bottom on that bottom line so that way there's more room for the text that has been showing I want this room to be optimal so I don't want any wasted space."
  );
  assert.equal(formatDialogue("  hello ,  world !how are   you ?i'm fine  "),"Hello, world! How are you? I'm fine.");
  assert.equal(formatDialogue("first paragraph.\n\nsecond paragraph here"),"First paragraph.\n\nSecond paragraph here");
  assert.equal(formatDialogue("http://127.0.0.1:8189/profiler"),"http://127.0.0.1:8189/profiler");
});

test('duplicate hardware double-tap bounce within 750ms does not open-and-close history, and unavailable leases auto-rearm',async()=>{
  let now=10000,opened=0,claims=0,starts=0;
  const link=new LiveLink({
    get:async()=>({state:'armed',server_time:11,next_cursor:2,items:[
      {id:1,event:'history.requested',payload:{requested_at:10.900,source:'device_double_tap',gesture_id:'b'.repeat(32)+':9'}},
      {id:2,event:'history.requested',payload:{requested_at:10.902,source:'device_double_tap',gesture_id:'b'.repeat(32)+':10'}},
    ]}),
    post:async(route)=>{
      if(route===BUTTON_BASE+'/claim'){claims++;return {claimed:true,take_over:false};}
      if(route===BUTTON_BASE+'/start'){starts++;return {id:'btn-rearm-'+starts,state:'armed'};}
      return {};
    },
    native:{capability:()=>({supported:true}),prepare:async()=>{},universalButtonPaste:true,probe:async()=>({ok:false}),paste:async()=>({ok:true}),cancel:()=>{}},
    clipboard:{writeText:()=>{}},
    onHistory:()=>{opened++;return {open:opened%2===1,toggled:true};},
    getIdleSeconds:()=>0,
    clock:()=>now,schedule:()=>null,cancel:()=>{},
  });
  await link.setEnabled(true);
  await link.tickButton(link.epoch);
  assert.equal(opened,1);
  // If lease drops to unavailable, checkPresence must auto-rearm instead of staying dead
  link.loseButtonLease(link.epoch,'connection_lost');
  assert.equal(link.enabled,false);assert.equal(link.state,'unavailable');
  now+=2500;
  await link.checkPresence();
  assert.equal(claims,1);assert.equal(starts,2);assert.equal(link.enabled,true);assert.equal(link.state,'armed');
  link.closeHistoryWake();
});

test('idle button polling is held by the server and excludes held time from gesture age',async()=>{
  const f=fixture(),opened=[];f.native.universalButtonPaste=true;
  f.link.eventWaitSeconds=2;f.link.onHistory=()=>{opened.push(1);return {open:true};};
  let delay=null;const schedule=f.link.schedule;f.link.schedule=(cb,ms)=>{delay=ms;return schedule(cb,ms);};
  await f.link.setLiveSpeakEnabled(true);
  const gesture=id=>({id,event:'history.requested',payload:{source:'device_double_tap',requested_at:100,gesture_id:'a'.repeat(32)+':'+id}});
  // A server without support answers at once and keeps the ordinary cadence.
  f.responses.push({items:[],next_cursor:0,state:'armed',closed:false,server_time:100});
  await f.link.tick();assert.match(f.gets.at(-1),/&wait=2$/);assert.equal(delay,50);
  // Held for 4.9 seconds, delivered with a 0.2 second old gesture: still fresh.
  const get=f.link.get;f.link.get=async route=>{const result=await get(route);f.advance(4900);return result;};
  f.responses.push({items:[gesture(1)],next_cursor:1,state:'armed',closed:false,server_time:100.2,long_poll:true,held_seconds:4.9});
  await f.link.tick();assert.equal(opened.length,1);assert.equal(delay,5);
  // Real transport delay still makes a gesture stale.
  f.responses.push({items:[{...gesture(2),payload:{...gesture(2).payload,requested_at:102}}],next_cursor:2,state:'armed',closed:false,server_time:102.2,long_poll:true,held_seconds:0});
  await f.link.tick();assert.equal(opened.length,1);
  // An active recording needs focus observations, so it is never held.
  f.link.targets.set('sd',{at:f.link.clock(),seenAt:f.link.clock(),recording:true,order:3});f.link.buttonActive=true;
  await f.link.tick();assert.doesNotMatch(f.gets.at(-1),/wait=/);
  await f.link.stop();
});

test('prewarmed history opens in a loaded hidden window with cached rows, then renews it',async()=>{
  const page={items:[{id:'recording:one'}],total:1,limit:30,offset:0},ready=[];let reads=0;
  const f=activityHarness({prewarm:true,onWindowReady:win=>ready.push(win),deleteHistory:async()=>({deleted:true}),
    getHistory:async()=>{reads++;return page;},state:{enabled:true,state:'armed',mode:'button',activity_visible:false,capture_generation:0}});
  const run=async()=>{const due=[...f.timers];f.timers.clear();for(const [,callback]of due)callback();for(let i=0;i<8;i++)await Promise.resolve();};
  const states=win=>win.sent.filter(x=>x[0]==='pinespeak:activity-history-state').map(x=>x[1]);
  f.Window.prototype.getNativeWindowHandle=()=>1;
  try{
    assert.equal(f.instances.length,0);await run();
    const warm=f.instances[0];assert.equal(f.instances.length,1);assert.equal(warm.shows,0);assert.equal(reads,1);
    warm.webContents.emit('did-finish-load');assert.deepEqual(ready,[warm]);assert.equal(warm.shows,0);
    assert.deepEqual(states(warm).at(-1),{open:false,page});
    // Quiet status updates must neither show nor recycle the spare window.
    f.update({enabled:true,state:'armed',mode:'button',activity_visible:false,capture_generation:0});
    assert.equal(warm.dead,undefined);assert.equal(warm.shows,0);
    const event={sender:warm.webContents,senderFrame:warm.webContents.mainFrame};
    assert.equal(f.handlers['pinespeak:activity-status'](event).state,'armed');
    assert.throws(()=>f.handlers['pinespeak:activity-history-open'](event),/belongs to/);
    f.widget.toggleHistory(null,()=>true);
    assert.equal(f.instances.length,1);assert.equal(warm.shows>0,true);assert.deepEqual(states(warm).at(-1),{open:true,page});
    // The next spare is ready before this window is dismissed and destroyed.
    await run();const next=f.instances[1];assert.equal(f.instances.length,2);assert.equal(next.shows,0);
    next.webContents.emit('did-finish-load');assert.deepEqual(states(next).at(-1),{open:false,page});
    assert.equal(warm.hidden,false);
    // Deleted entries never return from the cached page.
    await f.handlers['pinespeak:activity-history-delete'](event,'recording:one');
    f.widget.toggleHistory(null,()=>true);
    await new Promise(resolve=>setImmediate(resolve));assert.equal(warm.dead,true);
    f.widget.toggleHistory(null,()=>true);
    assert.equal(f.instances.length,2);assert.equal(next.shows>0,true);assert.deepEqual(states(next).at(-1),{open:true});
  }finally{f.widget.destroy();}
  assert.equal(f.timers.size,0);assert.equal(f.instances.at(-1).dead,true);
});

test('a quick re-tap reuses the hidden window only until its replacement has loaded',async()=>{
  const f=activityHarness({prewarm:true,state:{enabled:true,state:'armed',mode:'button',activity_visible:false,capture_generation:0}});
  f.Window.prototype.getNativeWindowHandle=()=>1;
  const run=()=>{const due=[...f.timers.values()];f.timers.clear();for(const callback of due)callback();};
  const tap=()=>f.widget.toggleHistory(null,()=>true),settle=()=>new Promise(resolve=>setImmediate(resolve));
  try{
    run();const first=f.instances[0];first.webContents.emit('did-finish-load');
    tap();run();const next=f.instances[1];assert.equal(f.instances.length,2);
    tap();await settle();assert.equal(first.hidden,true);assert.equal(first.dead,undefined);
    // The replacement is still loading: the loaded window comes straight back.
    tap();assert.equal(first.hidden,false);assert.equal(next.shows,0);
    assert.equal(first.sent.filter(x=>x[0]==='pinespeak:activity-history-state').at(-1)[1].open,true);
    // Once loaded, the replacement takes over and the dismissed window is destroyed.
    tap();await settle();next.webContents.emit('did-finish-load');
    assert.equal(first.dead,true);assert.equal(next.dead,undefined);assert.equal(next.shows,0);
    tap();assert.equal(next.shows>0,true);
    // A replacement that never loads cannot keep a dismissed window alive.
    run();tap();await settle();assert.equal(next.dead,undefined);run();assert.equal(next.dead,true);
  }finally{f.widget.destroy();}
});

test('a lost pendant is announced once per gap without hiding behind or disabling Live Link',async()=>{
  const f=fixture();f.link.connectionNotices=true;const due=new Map();let n=0;
  f.link.schedule=(cb,ms)=>{due.set(++n,{cb,ms});return n;};f.link.cancel=id=>due.delete(id);
  const page=(state,reason)=>f.responses.push({items:[],next_cursor:0,state,reason,closed:false,server_time:1});
  const fire=()=>{const [id,item]=[...due].find(([,x])=>x.ms===4000)||[];if(id){due.delete(id);item.cb();}return !!id;};
  await f.link.setLiveSpeakEnabled(true);
  // A short flap stays quiet.
  page('waiting','disconnected');await f.link.tick();page('armed');await f.link.tick();
  assert.equal(fire(),false);assert.equal(f.link.status().connection_notice,false);
  // A longer gap is announced once, then its return is.
  page('waiting','disconnected');await f.link.tick();f.advance(4000);assert.equal(fire(),true);
  let status=f.link.status();assert.equal(status.connection_notice,true);assert.equal(status.progress,'Pendant disconnected');assert.equal(status.activity_visible,true);
  f.advance(5000);page('waiting','disconnected');await f.link.tick();assert.equal(fire(),false);
  assert.equal(f.link.status().connection_notice,false);assert.equal(f.link.status().enabled,true);
  page('armed');await f.link.tick();status=f.link.status();
  assert.equal(status.progress,'Pendant reconnected');assert.equal(status.connection_notice,true);
  f.link.dismissConnectionNotice();status=f.link.status();
  assert.equal(status.connection_notice,false);assert.equal(status.activity_visible,false);assert.equal(status.enabled,true);assert.equal(status.state,'armed');
  // Other waiting reasons are not a lost pendant.
  page('waiting','waiting_for_idle');await f.link.tick();assert.equal(fire(),false);
  await f.link.stop();assert.equal([...due.values()].some(x=>x.ms===4000),false);
});

test('connection notice shows after an earlier dismissal and its X only hides it',()=>{
  let dismissed=0,cancelled=0;
  const quiet={enabled:true,state:'armed',mode:'button',activity_visible:false,capture_generation:0};
  const notice={...quiet,state:'unavailable',activity_visible:true,activity_ttl_ms:4500,connection_notice:true};
  const f=activityHarness({state:notice,onDismissNotice:()=>{dismissed++;},onDismiss:()=>{cancelled++;}});
  try{
    f.handlers['pinespeak:activity-history-open'](f.event);f.handlers['pinespeak:activity-history-dismiss'](f.event);
    f.update(quiet);assert.equal(f.win.hidden,true);
    f.update({...notice,connection_notice:false});assert.equal(f.win.hidden,true);
    f.update(notice);assert.equal(f.win.hidden,false);
    f.handlers['pinespeak:activity-stop'](f.event);assert.equal(dismissed,1);assert.equal(cancelled,0);assert.equal(f.stops(),0);
  }finally{f.widget.destroy();}
});

test('the Clipboard History title opens the Notebook and closes History',async()=>{
  const handlers={},asked=[],{EventEmitter}=require('node:events');
  class Window extends EventEmitter{
    constructor(){super();this.webContents=Object.assign(new EventEmitter(),{mainFrame:{},send(){},setWindowOpenHandler(){}});Window.last=this;}
    setBounds(){}setAlwaysOnTop(){}setVisibleOnAllWorkspaces(){}setFocusable(){}setContentProtection(){}setIgnoreMouseEvents(){}
    loadFile(){return Promise.resolve();}showInactive(){this.hidden=false;}hide(){this.hidden=true;}isDestroyed(){return false;}isVisible(){return !this.hidden;}destroy(){}close(){}blur(){}moveTop(){}getBounds(){return {x:0,y:0,width:370,height:420};}
  }
  let broken=false;
  const widget=createWidget({BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1000}})},
    ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},getStatus:()=>({state:'idle',enabled:true}),onStop:()=>{},getHistory:async()=>({items:[],total:0}),
    openNotebook:async()=>{if(broken)throw Error('PineLink is not running');asked.push('open');}});
  try{
    widget.openHistory?.();
    const ev={sender:Window.last.webContents,senderFrame:Window.last.webContents.mainFrame};
    if(!widget.openHistory)handlers['pinespeak:activity-history-open'](ev);
    broken=true;await assert.rejects(handlers['pinespeak:activity-notebook'](ev));
    assert.notEqual(Window.last.hidden,true);
    broken=false;assert.deepEqual(await handlers['pinespeak:activity-notebook'](ev),{opened:true});
    assert.deepEqual(asked,['open']);
    await assert.rejects(handlers['pinespeak:activity-notebook'](ev),/history first/);
    await assert.rejects(handlers['pinespeak:activity-notebook']({sender:{},senderFrame:{}}));
  }finally{widget.destroy?.();}
});

test('closing the bar over a recording keeps liveSpeak wanted, turning it off when armed does not',async()=>{
  for(const [state,wanted]of [['listening',true],['transcribing',true],['armed',false]]){
    const f=installedHistoryHarness(),stops=[];
    try{
      await f.controller.start('live');
      f.controller.post=async(route,body)=>{if(/\/stop$/.test(route))stops.push(body);return {};};
      Object.assign(f.controller,{enabled:true,mode:'button',state,lease:'a'.repeat(32)});
      f.controller.emit();f.handlers['pinespeak:activity-stop'](f.event());
      await new Promise(done=>setImmediate(done));
      assert.deepEqual(stops,[wanted?{keep_wanted:true}:{}],state);
    }finally{f.controller.destroy();}
  }
});
