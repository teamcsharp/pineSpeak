const {test}=require('node:test'),assert=require('node:assert/strict'),EventEmitter=require('node:events');
const {createWidget}=require('../integrations/pinespeak-live-link.cjs');
const ARMED={enabled:true,mode:'button',state:'armed',live_speak_active:true,activity_visible:false};
function setup(captureMute){
  const handlers={},menus=[],heights=[],timers=new Map();let seq=0,win;
  class Window extends EventEmitter{
    constructor(){super();win=this;this.shown=false;this.dead=false;this.webContents=new EventEmitter();this.webContents.mainFrame={};
      this.webContents.send=(n,v)=>{if(n==='pinespeak:activity-menu')menus.push(v);};this.webContents.setWindowOpenHandler=()=>{};}
    isDestroyed(){return this.dead;}isVisible(){return this.shown;}setBounds(b){heights.push(b.height);}setAlwaysOnTop(){}showInactive(){this.shown=true;}hide(){this.shown=false;}destroy(){this.dead=true;}async loadFile(){}
  }
  const widget=createWidget({BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1000}})},
    ipcMain:{handle:(n,h)=>{handlers[n]=h;}},getStatus:()=>ARMED,onStop:()=>{},onDismiss:()=>{},captureMute,
    schedule:(fn,ms)=>{timers.set(++seq,{fn,ms});return seq;},cancel:id=>timers.delete(id)});
  widget.update(ARMED);
  const call=(n,v)=>handlers['pinespeak:activity-'+n]({sender:win.webContents,senderFrame:win.webContents.mainFrame},v);
  const fire=ms=>{const [id,t]=[...timers].reverse().find(([,t])=>t.ms===ms);timers.delete(id);t.fn();};
  return {widget,call,fire,menus,heights,shown:()=>win.shown,handlers};
}
test('right-click keeps the bubble up with room for the toggle, then lets it go',()=>{
  const f=setup(async()=>({}));f.widget.showNabu('inserted');assert.equal(f.heights.at(-1),58);
  assert.deepEqual(f.call('menu',true),{open:true});assert.equal(f.heights.at(-1),192);
  f.fire(2500);assert.equal(f.shown(),true);
  f.fire(8000);assert.equal(f.shown(),false);assert.deepEqual(f.menus,[true,false]);f.widget.destroy();
});
test('closing the bubble closes the menu and the next one starts plain',()=>{
  const f=setup(async()=>({}));f.widget.showNabu('listening');f.call('menu',true);f.call('stop');
  f.fire(8000);assert.equal(f.shown(),false);
  f.widget.showNabu('listening');assert.equal(f.heights.at(-1),58);f.widget.destroy();
});
test('the toggle reads and saves only through PineLink',async()=>{
  const asked=[];const f=setup(async v=>{asked.push(v);return {ok:true,enabled:v===true,supported:true,extra:1};});
  f.widget.showNabu('listening');
  assert.deepEqual(await f.call('capture-mute'),{enabled:false,supported:true});
  assert.deepEqual(await f.call('capture-mute',true),{enabled:true,supported:true});assert.deepEqual(asked,[undefined,true]);
  await assert.rejects(f.call('capture-mute','yes'));await assert.rejects(f.call('capture-mute',{microphone:1}));await assert.rejects(f.call('capture-mute',{microphone:true,recording:true}));
  const both=setup(async v=>{asked.push(v);return {enabled:false,microphone:v?.microphone!==false,supported:true};});both.widget.showNabu('listening');
  assert.deepEqual(await both.call('capture-mute',{microphone:false}),{enabled:false,supported:true,microphone:false});assert.deepEqual(asked.at(-1),{microphone:false});both.widget.destroy();
  await assert.rejects(f.handlers['pinespeak:activity-capture-mute']({sender:{},senderFrame:{}},true));
  const none=setup(null);none.widget.showNabu('listening');await assert.rejects(none.call('capture-mute'),/PineLink/);
  f.widget.destroy();none.widget.destroy();
});
