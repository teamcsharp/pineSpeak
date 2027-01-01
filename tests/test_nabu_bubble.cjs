const {test}=require('node:test'),assert=require('node:assert/strict'),http=require('node:http'),EventEmitter=require('node:events');
const {createWidget,listenToPineLink}=require('../integrations/pinespeak-live-link.cjs');
function setup(status){
  const handlers={},sent=[],timers=new Map();let seq=0,win,stops=0,dismissals=0;
  class Window extends EventEmitter{
    constructor(){super();win=this;this.shown=false;this.dead=false;this.webContents=new EventEmitter();this.webContents.mainFrame={};
      this.webContents.send=(n,v)=>{if(n==='pinespeak:activity-state')sent.push(v);};this.webContents.setWindowOpenHandler=()=>{};}
    isDestroyed(){return this.dead;}isVisible(){return this.shown;}setBounds(b){this.bounds=b;}setAlwaysOnTop(){}showInactive(){this.shown=true;}hide(){this.shown=false;}destroy(){this.dead=true;}async loadFile(){}
  }
  const widget=createWidget({BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1000}})},
    ipcMain:{handle:(n,h)=>{handlers[n]=h;}},getStatus:()=>status,onStop:()=>{stops++;},onDismiss:()=>{dismissals++;},
    schedule:(fn,ms)=>{timers.set(++seq,{fn,ms});return seq;},cancel:id=>timers.delete(id)});
  const event=()=>({sender:win.webContents,senderFrame:win.webContents.mainFrame});
  return {widget,sent,win:()=>win,shown:()=>win.shown,close:()=>handlers['pinespeak:activity-stop'](event()),read:()=>handlers['pinespeak:activity-status'](event()),
    expire:()=>{const [id,t]=[...timers].at(-1);timers.delete(id);t.fn();},timers,counts:()=>[stops,dismissals]};
}
const ARMED={enabled:true,mode:'button',state:'armed',live_speak_active:true,activity_visible:false,inserted_segments:7};
test('every step shows over an armed Live Link, then the bubble goes away',()=>{
  const f=setup(ARMED);f.widget.update(ARMED);
  for(const [step,state]of [['listening','listening'],['transcribing','transcribing'],['inserting','transcribing'],['inserted','delivered']]){
    f.widget.showNabu(step);assert.equal(f.shown(),true);assert.equal(f.sent.at(-1).mode,'nabu');assert.equal(f.sent.at(-1).state,state);
    assert.equal(f.sent.at(-1).inserted_segments,7);
  }
  f.widget.update({...ARMED,state:'waiting'});assert.equal(f.sent.at(-1).mode,'nabu');
  assert.equal(f.read().mode,'nabu');
  f.expire();assert.equal(f.shown(),false);f.widget.showNabu('constructor');assert.equal(f.shown(),false);f.widget.destroy();
});
test('closing it hides only this dictation and never turns off Live Link',()=>{
  const f=setup(ARMED);f.widget.update(ARMED);f.widget.showNabu('listening');f.close();
  assert.equal(f.shown(),false);assert.deepEqual(f.counts(),[0,0]);
  f.widget.showNabu('inserted');assert.equal(f.shown(),false);
  f.widget.showNabu('listening');assert.equal(f.shown(),true);f.widget.destroy();
});
test('a Clip recording that is showing comes back afterwards',()=>{
  const clip={...ARMED,state:'listening',activity_visible:true};const f=setup(clip);f.widget.update(clip);
  f.widget.showNabu('mode_dictation');assert.equal(f.sent.at(-1).progress,'Dictation mode on');f.expire();
  assert.equal(f.shown(),true);assert.equal(f.sent.at(-1).mode,'button');f.widget.destroy();
});
test('the PineLink feed survives split chunks and a dropped link',async()=>{
  let links=0;const server=http.createServer((_q,res)=>{links++;res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.write('event: status\ndata: {}\n\nevent: nabu.act');setTimeout(()=>{res.write('ivity\ndata: {"phase":"listening"}\n');res.write('\n');if(links===1)res.end();},20);});
  await new Promise(r=>server.listen(0,'127.0.0.1',r));const got=[];
  const stop=listenToPineLink('http://127.0.0.1:'+server.address().port+'/events',(n,d)=>{if(n==='nabu.activity')got.push(d.phase);},{retryMs:10});
  for(let i=0;i<100&&got.length<2;i++)await new Promise(r=>setTimeout(r,20));
  stop();server.closeAllConnections();server.close();assert.deepEqual(got,['listening','listening']);
});
test('the bubble names what others hear, while it sounds',()=>{
  const status={...ARMED,state:'listening',activity_visible:true},f=setup(status),ran=[];
  f.widget.update(status);const w=f.win();w.webContents.executeJavaScript=async s=>{ran.push(s);};w.webContents.emit('did-finish-load');ran.length=0;
  const low=w.bounds.height;
  f.widget.showPlaying({title:''});assert.equal(ran.length,0);
  f.widget.showPlaying({title:'A "song" </script>',font:{family:'x',data:'AAAA'}});
  assert.equal(ran.at(-1),'setPlaying('+JSON.stringify({title:'A "song" </script>',font:'AAAA',named:true})+')');assert.equal(w.bounds.height,low+16);
  f.widget.showPlaying({title:'B',font:{data:'no");evil('}});assert.equal(ran.at(-1),'setPlaying({"title":"B","font":"","named":true})');
  f.widget.showPlaying({title:'B',named:false});assert.equal(ran.at(-1),'setPlaying({"title":"B","font":"","named":false})');assert.equal(w.bounds.height,low);  // only its bars: as low as ever
  f.widget.showLevel({bars:[0,50.4,200,-3,'x',null]});assert.equal(ran.at(-1),'setLevel([0,50,100,0,0,0])');
  f.widget.showPlaying({title:'',font:null});assert.equal(ran.at(-1),'setPlaying(null)');assert.equal(w.bounds.height,low);
  f.widget.showLevel({bars:[9]});assert.equal(ran.at(-1),'setPlaying(null)');
});
test('closing it over a pendant that is stuck transcribing puts that away as well',()=>{
  const clip={...ARMED,state:'transcribing',activity_visible:true};const f=setup(clip);f.widget.update(clip);
  f.widget.showNabu('inserted');f.close();assert.equal(f.shown(),false);assert.deepEqual(f.counts(),[0,1]);f.widget.destroy();
});
