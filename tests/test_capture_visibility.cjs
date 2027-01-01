'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const stage = process.env.CAPTURE_VISIBILITY_STAGE || path.join(root, 'runtime/capture-visibility');
const tsPath = process.env.CAPTURE_VISIBILITY_TYPESCRIPT || 'C:/_tools/vidBox/source/node_modules/typescript';
const available = fs.existsSync(path.join(stage, 'vidbox/electron/showInCaptures.ts')) && fs.existsSync(tsPath);
const ts = available ? require(tsPath) : null;
const source = name => fs.readFileSync(path.join(stage, name), 'utf8');
function compiled(text) {
  const output = ts.transpileModule(text, {reportDiagnostics:true, compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}});
  assert.deepEqual(output.diagnostics.filter(d => d.category === ts.DiagnosticCategory.Error), []);
  return output.outputText;
}
function helper() {
  const ctx = {exports:{}};
  vm.runInNewContext(compiled(source('vidbox/electron/showInCaptures.ts')), ctx);
  return ctx.exports.showInCaptures;
}
function method(file, name, globals = {}) {
  const text = source('vidbox/electron/' + file), ast = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true);
  let result;
  function walk(node) {if (ts.isMethodDeclaration(node) && node.name?.getText(ast) === name) result = node.getText(ast); else ts.forEachChild(node, walk);}
  walk(ast);assert.ok(result, name);
  const ctx = {exports:{}, ...globals};
  vm.runInNewContext(compiled('class Target {' + result + '}\nexports.Target = Target;'), ctx);
  return new ctx.exports.Target();
}

test('camera and StageFright capture visibility is reapplied on show', {skip:!available}, () => {
  const listeners={}, calls=[];let destroyed=false;
  const win={isDestroyed:()=>destroyed,setContentProtection:value=>calls.push(value),on:(event,fn)=>listeners[event]=fn};
  helper()(win);listeners.show();listeners.show();
  assert.deepEqual(calls,[false,false,false]);
  destroyed=true;listeners.show();assert.equal(calls.length,3);
});

test('HUD health checks do not raise over a screenshot or annotation window', {skip:!available}, () => {
  const timers=[];let raised=0,synced=0,moved=0;
  const guard=method('stagefright.ts','guardHud',{
    clearTimeout(){},setTimeout(fn,ms){assert.equal(ms,1000);timers.push(fn);return 1;},
    strayed:(a,b)=>a.x!==b.x||a.y!==b.y,console,
  });
  Object.assign(guard,{config:{},hudMadeAt:Date.now(),hudWin:{isDestroyed:()=>false,getBounds:()=>({x:10,y:10}),setPosition:()=>moved++},
    hudSpot:()=>({x:10,y:10}),syncSwarm:()=>synced++,raiseHud:()=>raised++,guardCamera:()=>{raised++;return {raise:true};}});
  guard.guardHud();for(let i=0;i<10;i++)timers.shift()();
  assert.equal(synced,11);assert.equal(raised,0);assert.equal(moved,0);
  guard.hudSpot=()=>({x:50,y:50});timers.shift()();assert.equal(moved,1);
});

test('entrance graphics are capture-visible and keep their click-through behavior', {skip:!available}, () => {
  const made=[];
  class Window {
    constructor(opts){this.opts=opts;this.events={};this.webContents={on(){},once(){}};this.protection=[];made.push(this);}
    isDestroyed(){return false;}setIgnoreMouseEvents(v){this.ignore=v;}setAlwaysOnTop(...args){this.level=args;}
    setContentProtection(v){this.protection.push(v);}setBounds(){}on(name,fn){this.events[name]=fn;}
  }
  const frame=method('regionFrame.ts','ensure',{BrowserWindow:Window,showInCaptures:helper()});
  Object.assign(frame,{win:null,madeAt:0,preload:'preload',load(){}});
  const win=frame.ensure({bounds:{x:0,y:0,width:1920,height:1080}});
  assert.equal(win.ignore,true);assert.deepEqual(Array.from(win.level),[true,'floating']);
  assert.deepEqual(win.protection,[false]);win.events.show();assert.deepEqual(win.protection,[false,false]);
});

test('avatar retains its topmost toggle without a repeating raise or blur handler', {skip:!available}, () => {
  const levels=[];let raises=0;
  const avatar=method('gboxAvatar.ts','applyAlwaysOnTop',{process:{platform:'win32'}});
  const win={isDestroyed:()=>false,isVisible:()=>true,setAlwaysOnTop:(...args)=>levels.push(Array.from(args)),moveTop:()=>raises++};
  Object.assign(avatar,{prefs:{alwaysOnTop:true},win,shouldYieldToHud:()=>false});
  avatar.applyAlwaysOnTop();assert.deepEqual(levels,[[true,'floating']]);assert.equal(raises,1);
  avatar.prefs.alwaysOnTop=false;avatar.applyAlwaysOnTop();assert.deepEqual(levels[1],[false]);
  const text=source('vidbox/electron/gboxAvatar.ts');
  assert.doesNotMatch(text,/topRaiser|\.on\('blur'/);
});

test('PineBox status refresh does not reassert topmost over capture tools', {skip:!available}, () => {
  const main=source('pinebox/main.js'),start=main.indexOf('ipcMain.handle("talk:overlay"');
  const end=main.indexOf('/* ===================== end #1224',start);
  let handler,raises=0,paints=0;
  const win={isDestroyed:()=>false,isVisible:()=>true,setAlwaysOnTop:()=>raises++,hide(){}};
  const ctx={ipcMain:{handle:(name,fn)=>handler=fn},talkOverlayWin:win,talkOverlayTimer:null,talkOverlayLast:null,
    talkOverlayWindow:()=>win,talkOverlayPaint:()=>paints++,TALK_OVERLAY_CEILING_MS:1000,setTimeout:()=>1,clearTimeout(){}};
  vm.runInNewContext(main.slice(start,end),ctx);
  for(let i=0;i<10;i++)assert.equal(handler(null,{mode:'recording',level:i/10}).ok,true);
  assert.equal(raises,0);assert.equal(paints,10);
});

test('all staged companion TypeScript files transpile', {skip:!available}, () => {
  for(const file of ['showInCaptures','pinecam','regionFrame','stagefright','gboxAvatar']) compiled(source('vidbox/electron/'+file+'.ts'));
});
