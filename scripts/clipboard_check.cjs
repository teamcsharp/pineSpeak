'use strict';
// No system clipboard writes: exercise real renderer helpers and native adapters with a private sink.
const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm'), {EventEmitter} = require('node:events');
const {test} = require('node:test');
const root = path.resolve(__dirname, '..'), html = fs.readFileSync(path.join(root, 'pinespeak/static/notebook.html'), 'utf8');
function renderer(extra = {}) {
  const ctx = {window: {}, navigator: {}, Blob, Promise, ...extra};
  ctx.window = {...ctx.window};
  vm.createContext(ctx);
  vm.runInContext(html.slice(html.indexOf('const nativeClipboard='), html.indexOf('const readyPicture=')), ctx);
  return ctx;
}
test('browser copy reserves user activation before a slow PNG resolves', async () => {
  let resolve, item, called = false;
  const png = new Promise(done => {resolve = done;});
  const ctx = renderer({ClipboardItem: class {constructor(data) {item = data;}}, navigator: {clipboard: {write: async () => {called = true; await item['image/png'];}}}});
  const copying = ctx.writePicture(png);
  assert.equal(called, true); assert.equal(await Promise.race([item['image/png'].then(()=>true), Promise.resolve(false)]), false);
  resolve(new Blob(['pixels'], {type:'image/png'})); await copying;
});
test('PineNote native image copy survives delayed decoding and reports failures', async () => {
  const writes = [], bridge = {writeClipboard: async value => {writes.push(value); return true;}};
  const ctx = renderer({window:{pineWindow:bridge}, pineWindow:bridge, asData:async blob=>'data:image/png;base64,'+await blob.text()});
  await ctx.writePicture(Promise.resolve(new Blob(['pixels'])));
  assert.equal(writes[0].png, 'data:image/png;base64,pixels');
  bridge.writeClipboard = async () => false;
  await assert.rejects(ctx.writePicture(new Blob(['pixels'])), /could not be copied/);
});
test('embedded PineBox copies rich text without dropping HTML', async () => {
  let wrote;
  const bridge = {copyRich:(...args)=>{wrote=args;return true;}};
  const ctx = renderer({window:{pineDesktop:bridge}, pineDesktop:bridge});
  await ctx.writeRich('Words', '<b>Words</b>'); assert.deepEqual(wrote, ['Words','<b>Words</b>']);
});
test('native writes reject invalid images without replacing existing clipboard', () => {
  const {write} = require('../pinelink/window/pinespeak-clipboard.cjs'), writes = [];
  const clipboard = {write:data=>writes.push(data)}, image = {isEmpty:()=>false}, nativeImage = {createFromDataURL:()=>image};
  assert.equal(write(clipboard,nativeImage,{text:'Words',html:'<b>Words</b>'}),true);
  assert.equal(write(clipboard,nativeImage,{png:'data:image/png;base64,AAAA'}),true);
  assert.equal(writes[1].image,image);
  assert.throws(()=>write(clipboard,nativeImage,{png:'file:///private.png'}),/PNG/);
  assert.throws(()=>write(clipboard,{createFromDataURL:()=>({isEmpty:()=>true})},{png:'data:image/png;base64,AAAA'}),/decoded/);
  assert.equal(writes.length,2);
});
test('native right-click copies rendered images and uses the clicked guest for text', () => {
  const {attach} = require('../integrations/pine-clipboard.cjs'), guest = new EventEmitter(), calls = [];
  Object.assign(guest,{isDestroyed:()=>false,copyImageAt:(x,y)=>calls.push(['image',x,y]),copy:()=>calls.push(['text']),paste:()=>calls.push(['paste']),cut:()=>{},selectAll:()=>{},hostWebContents:{}});
  let items;
  const native = {Menu:{buildFromTemplate:rows=>{items=rows;return{popup:()=>{}};}},BrowserWindow:{fromWebContents:()=>({})},clipboard:{writeText:text=>calls.push(['link',text])}};
  attach(guest,native);attach(guest,native); assert.equal(guest.listenerCount('context-menu'),1);
  guest.emit('context-menu',{}, {mediaType:'image',hasImageContents:true,x:37,y:81,linkURL:'https://example.com/image',editFlags:{}});
  items.find(i=>i.label==='Copy image').click(); items.find(i=>i.label==='Copy link address').click();
  guest.emit('context-menu',{}, {isEditable:true,selectionText:'selected',editFlags:{canCopy:true,canPaste:true}});
  items.find(i=>i.label==='Copy').click();items.find(i=>i.label==='Paste').click();
  assert.deepEqual(calls,[['image',37,81],['link','https://example.com/image'],['text'],['paste']]);
});
