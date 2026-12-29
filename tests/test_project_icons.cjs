const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),EventEmitter=require('node:events');
const {PROJECTS,projectsIn,entryProjects,setOwnProjects,createWidget,LiveLink,install}=require('../integrations/pinespeak-live-link.cjs');
const html=fs.readFileSync(path.join(__dirname,'../integrations/pinespeak-activity.html'),'utf8');

test('spoken spellings are recognised and ordinary words are not',()=>{
  for(const [text,ids]of [['In doc box, open it',['docbox']],["DocBox's menu",['docbox']],['the Box-Cutter and Hard Ops tools',['boxcutter','hardops']],
    ['Hops needs a fix',['hardops']],['hard hops',['hardops']],['Hopscutter, then hops cutter',['boxcutter','hardops']],['the hop-cutters',['boxcutter','hardops']],['hop on, shops, hopscotch, chops, hoping',[]],
    ['use N-Solve or en solve',['nsolve']],['VidBox, image board and Quanta.',['vidbox','imageboard','quanta']],['PineBox then G box',['pinebox','gbox']],['make sure btalk and b-tok work',['btok']],['manga kit, F box and V snip',['mangakit','fbox','vsnip']],
    ['the chosen monk hears an orchestra; save power and talk',[]],
    ['documents in a box, a big box, hard options, resolve and solve, quantity, a video, an image',[]],['mygboxes',[]],['',[]]])
    assert.deepEqual(projectsIn(text),ids,text);
  assert.deepEqual(entryProjects({text:'nothing',tags:['btok','Monk','Power Save','other',7]}),['btok','powersave','monk']);
  assert.deepEqual(entryProjects({}),[]);
  assert.deepEqual(projectsIn(null,undefined,'x',['gbox']),[]);
});
test('every project has a name and an embedded icon, and nothing remote may load',()=>{
  for(const {id}of PROJECTS)assert.match(html,new RegExp('  '+id+":\\{name:'[A-Za-z]+',icon:'data:image/png;base64,iVBOR"));
  assert.equal((html.match(/icon:'data:image/g)||[]).length,PROJECTS.length);
  assert.match(html,/default-src 'none';.*img-src data:;.*connect-src 'none'/);
});
function bubble(){
  const sent=[],timers=new Map();let seq=0,win;
  class Window extends EventEmitter{constructor(){super();win=this;this.webContents=new EventEmitter();this.webContents.mainFrame={};this.webContents.setWindowOpenHandler=()=>{};
    this.webContents.send=(n,v)=>{if(n==='pinespeak:activity-state')sent.push(v);};}
    isDestroyed(){return false;}isVisible(){return true;}setBounds(){}setAlwaysOnTop(){}showInactive(){}hide(){}destroy(){}async loadFile(){}}
  const armed={enabled:true,mode:'button',state:'armed'};
  const widget=createWidget({BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1000}})},
    ipcMain:{handle(){}},getStatus:()=>armed,onStop(){},schedule:(fn,ms)=>{timers.set(++seq,ms);return seq;},cancel:id=>timers.delete(id)});
  widget.update(armed);return {widget,sent,ms:()=>[...timers.values()].at(-1)};
}
test('a Nabu dictation keeps its projects through insertion and drops them for the next one',()=>{
  const f=bubble(),seen=()=>f.sent.at(-1).projects;
  f.widget.showNabu('transcribing');assert.deepEqual(seen(),[]);
  f.widget.showNabu('inserting','fix the doc box icon in gBox');assert.deepEqual(seen(),['docbox','gbox']);
  f.widget.showNabu('inserted');assert.deepEqual(seen(),['docbox','gbox']);assert.equal(f.ms(),4000);
  assert.ok(!JSON.stringify(f.sent).includes('fix the'));  // the words themselves never reach the bubble
  f.widget.showNabu('listening');assert.deepEqual(seen(),[]);
  f.widget.showNabu('inserting','nothing here');f.widget.showNabu('inserted');assert.deepEqual(seen(),[]);f.widget.destroy();
});
test('a pendant dictation shows its projects until the next recording',()=>{
  const link=new LiveLink({get:async()=>({}),post:async()=>({}),native:{capability:()=>({supported:true})},clipboard:{writeText(){}},clock:()=>1000});
  link.mode='button';link.enabled=true;link.projects=projectsIn('ask VidBox');link.copyButtonTranscript('ask VidBox',1);
  assert.deepEqual(link.status().projects,['vidbox']);assert.equal(link.buttonReceiptUntil,5000);
  link.buttonRecording=true;assert.deepEqual(link.status().projects,[]);
  link.buttonRecording=false;link.buttonIdle();assert.deepEqual(link.status().projects,[]);link.closeHistoryWake();
});
test('choosing a project lists every spelling and every tagged entry, in pages',async()=>{
  const rows=Array.from({length:95},(_,n)=>({id:'recording:r'+n,title:'t',text:n%3?'nothing':n%2?'about doc box':'about DocBox',saved_at:n,transcript_ready:true,tags:n===1?['DocBox']:[]}));
  const calls=[],handlers={};let win;
  class Window extends EventEmitter{constructor(){super();win=this;this.webContents=new EventEmitter();this.webContents.mainFrame={};this.webContents.setWindowOpenHandler=()=>{};this.webContents.send=()=>{};}
    isDestroyed(){return false;}isVisible(){return true;}setBounds(){}setAlwaysOnTop(){}showInactive(){}hide(){}destroy(){}async loadFile(){}}
  const made=install({BrowserWindow:Window,screen:{getCursorScreenPoint:()=>({x:0,y:0}),getDisplayNearestPoint:()=>({workArea:{x:0,y:0,width:1920,height:1000}})},
    ipcMain:{handle:(n,h)=>{handlers[n]=h;}},getWindow:()=>null,userData:fs.mkdtempSync(path.join(require('node:os').tmpdir(),'ps-proj-')),native:{capability:()=>({supported:false})},clipboard:{writeText(){}},
    post:async()=>({}),get:async url=>{const u=new URL(url,'http://x');if(u.pathname!=='/api/pinespeak/history')return {};calls.push(u.search);
      const l=+u.searchParams.get('limit'),o=+u.searchParams.get('offset');assert.equal(u.searchParams.get('q'),'');return {items:rows.slice(o,o+l),total:rows.length};}});
  const event=()=>({sender:win.webContents,senderFrame:win.webContents.mainFrame});
  try{
  assert.equal(made.onHistory(null,()=>true).open,true);assert.ok(win);
  const list=o=>handlers['pinespeak:activity-history-list'](event(),{limit:30,offset:o,q:'project:docbox'});
  const first=await list(0),second=await list(30);
  assert.equal(first.total,33);assert.equal(first.items.length,30);assert.equal(second.items.length,3);
  assert.ok(first.items.some(item=>item.id==='recording:r1')&&first.items.every(item=>item.projects.includes('docbox')));
  assert.equal(calls.filter(q=>q.includes('limit=500')).length,1);  // the second page reuses the first read
  }finally{made.destroy();}
});

test('products made from tags are recognised in dictation, and bad ones are ignored',()=>{
  const icon='data:image/webp;base64,UklGRg==',words="robot[\\s&'./-]{0,3}fight(?:s|es)?";
  setOwnProjects([{id:'robotfight',name:'Robot Fight',words,icon},{id:'docbox',name:'DocBox',words:'doc',icon},
    {id:'x y',name:'bad id',words:'x',icon},{id:'remote',name:'r',words:'r',icon:'https://x.example/a.webp'},{id:'broken',name:'b',words:'(',icon}]);
  try{
    assert.deepEqual(projectsIn('The robot-fights need craters, and DocBox too'),['docbox','robotfight']);
    assert.deepEqual(projectsIn('robots fighting','doc'),['docbox']);  // a built-in product may be given more words
    assert.deepEqual(projectsIn('robots fighting'),[]);
    assert.deepEqual(entryProjects({text:'x',tags:['Robot  fight!']}),['robotfight']);
    const code=html.slice(html.indexOf(' const BUILT_IN='),html.indexOf(' const activityProjects='));
    const shown=new Function('PROJECTS',code+'setOwnProjects([{id:"robotfight",name:"Robot Fight",icon:"a"},{id:"docbox",name:"other",icon:"b"}]);const first={...PROJECTS};setOwnProjects([]);return [first,PROJECTS];')({docbox:{name:'DocBox',icon:'z'}});
    assert.deepEqual(shown,[{docbox:{name:'DocBox',icon:'b'},robotfight:{name:'Robot Fight',icon:'a'}},{docbox:{name:'DocBox',icon:'z'}}]);
  }finally{setOwnProjects([]);}
  assert.deepEqual(projectsIn('robot fight'),[]);
});
