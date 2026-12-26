'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const {install,filename,consume,MAX_PLAY}=require('../integrations/pinespeak-library.cjs');
const Menu=require('../integrations/pinespeak-menu.cjs');
function setup(overrides={}) {
  const handlers={},frame={},webContents={mainFrame:frame},win={webContents};
  const event={sender:webContents,senderFrame:frame},calls=[];
  install({ipcMain:{handle:(name,fn)=>{handlers[name]=fn;}},getWindow:()=>win,
    get:async route=>{calls.push(route);return {id:'abc123',title:'My spoken words',text:'Hello words',audio_available:true};},
    request:async route=>{calls.push(route);return new Response(Buffer.from('OggS synthetic fixture'),{headers:{'content-type':'audio/ogg'}});},
    dialog:{showSaveDialog:async()=>({canceled:true})},...overrides});
  return {handlers,event,win,calls};
}
test('playback uses fixed route and returns only audio bytes',async()=>{
 const f=setup(),r=await f.handlers['pinespeak:recording-bytes'](f.event,'abc123');
 assert.equal(r.mime,'audio/ogg');assert.match(r.filename,/My spoken words/);
 assert.equal(Buffer.from(r.data,'base64').toString(),'OggS synthetic fixture');
 assert.deepEqual(f.calls,['/api/pinespeak/entries/abc123','/api/pinespeak/recordings/abc123/audio']);
});
test('untrusted window, subframe and path injection fail before reads',async()=>{
 const f=setup(),run=f.handlers['pinespeak:recording-bytes'];
 await assert.rejects(run({sender:{}},'abc123'),/Pine Box window/);
 await assert.rejects(run({...f.event,senderFrame:{}},'abc123'),/Pine Box window/);
 for(const value of ['../token','a/b','%2f',null,'a?x'])await assert.rejects(run(f.event,value),/Invalid recording/);
 assert.equal(f.calls.length,0);
});
test('Trash cannot be read or exported',async()=>{
 const f=setup({get:async()=>({trashed_at:123})});
 await assert.rejects(f.handlers['pinespeak:recording-bytes'](f.event,'abc123'),/Restore/);
});
test('playback bounds declared and actual streams and rejects nonaudio',async()=>{
 for(const response of [
  new Response('12345',{headers:{'content-type':'audio/ogg','content-length':'99'}}),
  new Response('123456',{headers:{'content-type':'audio/ogg'}}),
  new Response('error',{headers:{'content-type':'application/json'}})])
   await assert.rejects(consume(response,5,()=>{}),/large|limit|invalid/);
});
test('cancelled export does not request audio',async()=>{
 const f=setup();assert.deepEqual(await f.handlers['pinespeak:export'](f.event,{recordingId:'abc123',format:'audio'}),{saved:false,cancelled:true});
 assert.deepEqual(f.calls,['/api/pinespeak/entries/abc123']);
});
test('text export saves the current draft and safe filename',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pinespeak-export-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const dest=path.join(dir,'speech.txt');let proposed;
 const f=setup({dialog:{showSaveDialog:async(_win,opts)=>{proposed=opts;return {filePath:dest};}}});
 const result=await f.handlers['pinespeak:export'](f.event,{recordingId:'abc123',format:'text',text:'Edited spoken words'});
 assert.equal(result.saved,true);assert.equal(await fs.readFile(dest,'utf8'),'Edited spoken words');
 assert.match(proposed.defaultPath,/\.txt$/);assert.equal(proposed.properties.includes('showOverwriteConfirmation'),true);
 assert.deepEqual(await fs.readdir(dir),['speech.txt']);
});
test('audio export streams into the selected file',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pinespeak-export-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const dest=path.join(dir,'speech.ogg');
 const f=setup({dialog:{showSaveDialog:async()=>({filePath:dest})}});
 const result=await f.handlers['pinespeak:export'](f.event,{recordingId:'abc123',format:'audio'});
 assert.equal(result.saved,true);assert.equal(await fs.readFile(dest,'utf8'),'OggS synthetic fixture');
});
test('failed stream preserves existing destination and removes partial',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pinespeak-export-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const dest=path.join(dir,'speech.ogg');await fs.writeFile(dest,'existing');
 let count=0;
 const f=setup({dialog:{showSaveDialog:async()=>({filePath:dest})},
  request:async()=>new Response(new ReadableStream({pull(controller){if(count++)controller.error(new Error('connection lost'));else controller.enqueue(Buffer.from('OggS'));}}),{headers:{'content-type':'audio/ogg'}})});
 await assert.rejects(f.handlers['pinespeak:export'](f.event,{recordingId:'abc123',format:'audio'}),/connection lost/);
 assert.equal(await fs.readFile(dest,'utf8'),'existing');assert.deepEqual(await fs.readdir(dir),['speech.ogg']);
});
test('filenames cannot escape folders or use Windows devices',()=>{
 assert.match(filename('../../a:bad\nname','abcdef','ogg'),/\.ogg$/);
 assert.doesNotMatch(filename('../../a:bad\nname','abcdef','ogg'),/[/\\:\n]/);
 assert.equal(filename('CON','abcdef','txt'),'Recording-abcdef.txt');
});
test('menu lists sanitized recent entries and fixed actions',()=>{
 const sent=[],s=Menu.snapshot({items:[{id:'Clip_B1FB',connected:true,status:{state:'IDLE'}}]},
 {items:[{id:'abc123',title:'Words & more\nwords',text:'Hello',audio_available:true},{id:'../bad'}]},
 {supported:true,enabled:false});
 assert.equal(s.entries.length,1);assert.equal(s.connected,true);
 const menu=Menu.buildTemplate(s,a=>sent.push(a));
 const recent=menu.find(x=>x.label==='Recent recordings').submenu;
 assert.equal(recent[0].label,'Words && more words');
 recent[0].submenu.find(x=>x.label==='Copy transcript').click();
 assert.deepEqual(sent,[{type:'pinespeak',action:'copy-entry',recordingId:'abc123'}]);
 assert.equal(menu.some(x=>/delete/i.test(x.label||'')),false);
});
test('offline menu retains library access but disables device controls',()=>{
 const menu=Menu.buildTemplate({loaded:true,available:true,connected:false,entries:[]},()=>{});
 assert.notEqual(menu.find(x=>x.label==='Recordings and transcripts...').enabled,false);
 assert.equal(menu.find(x=>x.label==='Start recording').enabled,false);
 assert.equal(menu.find(x=>x.label==='Sync when Clip is available').enabled,true);
});
test('settings slider is not used to start capture through menus',()=>{
 const menu=Menu.buildTemplate({loaded:true,available:true,connected:true,liveSupported:true,liveEnabled:true},()=>{});
 assert.equal(menu.find(x=>x.label==='Live Link').checked,true);
 assert.equal(menu.find(x=>x.label==='Start recording').enabled,false);
 assert.equal(MAX_PLAY,33554432);
});

test('quick capture availability is independent of Windows dictation support',()=>{
 const s=Menu.snapshot({items:[{connected:true}]},{items:[]},{supported:false,quick_supported:true,enabled:true,mode:'clipboard'});
 assert.equal(s.liveEnabled,false);assert.equal(s.quickActive,true);
 const menu=Menu.buildTemplate(s,()=>{});
 assert.equal(menu.find(x=>x.label==='Record to clipboard').enabled,true);
 assert.equal(menu.find(x=>x.label==='Live Link').checked,false);
});
test('full downloads reject partial206 and mismatched content lengths',async()=>{
 await assert.rejects(consume(new Response('12345',{status:206,headers:{'content-type':'audio/ogg','content-range':'bytes 0-4/10'}}),100,()=>{}),/incomplete/);
 await assert.rejects(consume(new Response('12345',{headers:{'content-type':'audio/ogg','content-length':'6'}}),100,()=>{}),/incomplete/);
});

test('one Live Link checkbox arms physical-button mode even while the Clip is away',()=>{
 for(const native of [true,false]) {
  const sent=[],s=Menu.snapshot({items:[{connected:false}]},{items:[]},
   {supported:true,enabled:true,mode:'button',live_speak_enabled:true,live_speak_active:false});
  const menu=Menu.buildTemplate(s,action=>sent.push(action),native),toggle=menu.find(x=>x.label==='Live Link');
  assert.equal(toggle.checked,true);assert.equal(toggle.enabled,true);
  assert.equal(menu.filter(x=>x.type==='checkbox').length,1);
  assert.equal(menu.some(x=>x.label==='liveSpeak'),false);
  toggle.click();assert.deepEqual(sent,[{type:'pinespeak',action:'live-toggle'}]);
  const other=Menu.snapshot({items:[{connected:false}]},{items:[]},{supported:true,enabled:false});
  const unarmed=Menu.buildTemplate(other,()=>{},native).find(x=>x.label==='Live Link');
  assert.equal(unarmed.checked,false);assert.equal(unarmed.enabled,true);
 }
});
test('armed Live Link keeps library access but reserves capture controls',()=>{
 const s=Menu.snapshot({items:[{connected:true}]},{items:[]},
  {supported:true,quick_supported:true,enabled:true,mode:'button',live_speak_enabled:true,live_speak_active:true});
 const sent=[],menu=Menu.buildTemplate(s,action=>sent.push(action));
 assert.equal(menu.find(x=>x.label==='Live Link').checked,true);
 assert.equal(menu.find(x=>x.label==='Start recording').enabled,false);
 assert.equal(menu.find(x=>x.label==='Record to clipboard').enabled,false);
 menu.find(x=>x.label==='Recordings and transcripts...').click();
 assert.deepEqual(sent,[{type:'pinespeak',action:'library'}]);
 const unsupported=Menu.buildTemplate({...s,liveSupported:false},()=>{});
 assert.equal(unsupported.find(x=>x.label==='Live Link').enabled,false);
});
test('clipboard-capable button support is separate from continuous RTC activity',()=>{
 const available={items:[{connected:true}]},library={items:[]};
 const clipboard=Menu.snapshot(available,library,{supported:false,button_supported:true,quick_supported:true,enabled:false});
 assert.equal(Menu.buildTemplate(clipboard,()=>{}).find(x=>x.label==='Live Link').enabled,true);
 const rtc=Menu.snapshot(available,library,{supported:true,quick_supported:true,enabled:true,mode:'live'});
 const menu=Menu.buildTemplate(rtc,()=>{});
 assert.equal(menu.find(x=>x.label==='Live Link').checked,false);
 assert.equal(menu.find(x=>x.label==='Live Link').enabled,false);
 assert.equal(menu.find(x=>x.label==='Start recording').enabled,false);
 assert.equal(menu.find(x=>x.label==='Record to clipboard').enabled,false);
});

test('History is a navigation action on native and tablet menus, including while the Clip is away',()=>{
  for(const native of [true,false]) {
    for(const available of [true,false]) {
      const sent=[];
      const menu=Menu.buildTemplate({loaded:true,available,connected:false,entries:[]},action=>sent.push(action),native);
      const history=menu.find(item=>item.label==='History...');
      assert.ok(history);assert.notEqual(history.enabled,false);
      history.click();
      assert.deepEqual(sent,[{type:'pinespeak',action:'history'}]);
    }
  }
});


test('latest words, capture history and record-to-clipboard remain distinct native/tablet actions',()=>{
 for(const native of [true,false]){
  const sent=[],menu=Menu.buildTemplate({loaded:true,available:true,connected:true,quickSupported:true},value=>sent.push(value),native);
  const latest=menu.find(item=>item.label==='Copy latest words');
  assert.equal(latest.enabled,true);latest.click();
  menu.find(item=>item.label==='Capture history').click();
  menu.find(item=>item.label==='History...').click();
  menu.find(item=>item.label==='Record to clipboard').click();
  assert.deepEqual(sent,[
   {type:'pinespeak',action:'copy-latest'},
   {type:'pinespeak',action:'capture-history'},
   {type:'pinespeak',action:'history'},
   {type:'pinespeak',action:'quick'}
  ]);
  assert.equal(menu.filter(item=>item.label==='Copy latest words').length,1);
  assert.equal(menu.filter(item=>item.label==='Capture history').length,1);
 }
});

test('copy latest words remains available while recording or processing so the backend can wait for completion',()=>{
 const base={loaded:true,available:true,connected:false,liveEnabled:true,liveSpeakEnabled:true};
 for(const native of [true,false]){
  const quiet=Menu.buildTemplate(base,()=>{},native);
  assert.equal(quiet.find(item=>item.label==='Copy latest words').enabled,true);
  assert.equal(quiet.find(item=>item.label==='Record to clipboard').enabled,false);
  for(const busy of [{recording:true},{liveSpeakActive:true},{rtcActive:true},{quickActive:true}]){
   const menu=Menu.buildTemplate({...base,...busy},()=>{},native);
   assert.equal(menu.find(item=>item.label==='Copy latest words').enabled,true);
   assert.notEqual(menu.find(item=>item.label==='Capture history').enabled,false);
   assert.notEqual(menu.find(item=>item.label==='History...').enabled,false);
  }
  const unavailable=Menu.buildTemplate({...base,available:false},()=>{},native);
  assert.equal(unavailable.find(item=>item.label==='Copy latest words').enabled,false);
  assert.notEqual(unavailable.find(item=>item.label==='Capture history').enabled,false);
 }
});

test('recent History metadata preserves an intentionally empty edit instead of falling back to machine text',()=>{
 const state=Menu.snapshot({items:[{connected:false}]},{items:[
  {id:'explicit-empty',edited_text:'',machine_text:'Original words'},
  {id:'edited',edited_text:'Updated words',machine_text:'Original words'}
 ]},null);
 assert.equal(state.entries[0].text,false);assert.equal(state.entries[1].text,true);
 const recent=Menu.buildTemplate(state,()=>{}).find(item=>item.label==='Recent recordings').submenu;
 assert.equal(recent[0].submenu.find(item=>item.label==='Copy transcript').enabled,false);
 assert.equal(recent[1].submenu.find(item=>item.label==='Copy transcript').enabled,true);
});

test('manager playback is separately authorized and late detail cannot start audio after hiding',async()=>{
 const frame={},manager={webContents:{mainFrame:frame}},event={sender:manager.webContents,senderFrame:frame};
 let visible=true,release;const pending=new Promise(resolve=>{release=resolve;});let requests=0;
 const f=setup({authorizeManager:input=>{
   assert.equal(input.sender,manager.webContents);const active=visible;
   if(!active)throw Error('manager hidden');
   return {win:manager,check:()=>{if(!visible)throw Error('manager hidden');}};
 },get:()=>pending,request:async()=>{requests++;return new Response('audio');}});
 const promise=f.handlers['pinespeak:recording-bytes'](event,'abc123');
 visible=false;release({id:'abc123',text:'Synthetic'});
 await assert.rejects(promise,/hidden/);assert.equal(requests,0);
});
test('manager export is parented to its window and hiding during dialog prevents file creation',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pinespeak-manager-export-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const dest=path.join(dir,'words.txt'),frame={},manager={webContents:{mainFrame:frame}};
 const event={sender:manager.webContents,senderFrame:frame};let visible=true;
 const f=setup({authorizeManager:()=>({win:manager,check:()=>{if(!visible)throw Error('manager hidden');}}),
   dialog:{showSaveDialog:async parent=>{assert.equal(parent,manager);visible=false;return {filePath:dest};}}});
 await assert.rejects(f.handlers['pinespeak:export'](event,{recordingId:'abc123',format:'text'}),/hidden/);
 assert.deepEqual(await fs.readdir(dir),[]);
});
test('manager hide during audio download removes partial export and preserves destination',async t=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'pinespeak-manager-export-'));t.after(()=>fs.rm(dir,{recursive:true,force:true}));
 const dest=path.join(dir,'words.ogg');await fs.writeFile(dest,'existing');
 const frame={},manager={webContents:{mainFrame:frame}},event={sender:manager.webContents,senderFrame:frame};let visible=true;
 const f=setup({authorizeManager:()=>({win:manager,check:()=>{if(!visible)throw Error('manager hidden');}}),
   dialog:{showSaveDialog:async()=>({filePath:dest})},
   request:async()=>new Response(new ReadableStream({start(c){visible=false;c.enqueue(Buffer.from('OggS'));c.close();}}),{headers:{'content-type':'audio/ogg'}})});
 await assert.rejects(f.handlers['pinespeak:export'](event,{recordingId:'abc123',format:'audio'}),/hidden/);
 assert.equal(await fs.readFile(dest,'utf8'),'existing');assert.deepEqual(await fs.readdir(dir),['words.ogg']);
});
