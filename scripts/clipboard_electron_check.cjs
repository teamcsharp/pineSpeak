'use strict';
// Real sandboxed Electron preload/IPC/image decoding; a private clipboard sink preserves the user's clipboard.
const electron = require('electron'), {app,BrowserWindow,ipcMain,nativeImage} = electron;
const fs = require('node:fs'), path = require('node:path'), assert = require('node:assert/strict');
const root=path.resolve(__dirname,'..'), report=process.argv[2]||path.join(root,'runtime/clipboard-electron-check.json');
app.setPath('userData',path.join(root,'runtime/clipboard-electron-userdata'));
let window, done=false, copies=[], contextMenus=[], notifyMenu;
function finish(error){if(done)return;done=true;fs.mkdirSync(path.dirname(report),{recursive:true});fs.writeFileSync(report,JSON.stringify({status:error?'failed':'passed',electron:process.versions.electron,real_preload:true,real_native_image:true,system_clipboard_writes:0,copies,context_menus:contextMenus,error:error?String(error.stack||error):null},null,2));app.exit(error?1:0);}
process.on('uncaughtException',finish);process.on('unhandledRejection',finish);setTimeout(()=>finish(Error('Native clipboard check timed out')),12000);
// PineBox installs this while main.js loads, before Electron's ready event.
require('../integrations/pine-clipboard.cjs').install({...electron,clipboard:{writeText:()=>{throw Error('No physical copy allowed');}},Menu:{buildFromTemplate:items=>({popup:()=>{contextMenus.push(items.map(i=>i.label).filter(Boolean));notifyMenu?.();}})}});
ipcMain.on('window:back',e=>{e.returnValue=null;});
ipcMain.handle('window:clipboard',(event,value)=>{
 assert.equal(event.sender,window.webContents);assert.equal(event.senderFrame,event.sender.mainFrame);
 return require('../pinelink/window/pinespeak-clipboard.cjs').write({write:data=>copies.push({text:data.text,html:data.html,size:data.image?.getSize()})},nativeImage,value);
});
void app.whenReady().then(async()=>{
 window=new BrowserWindow({show:false,webPreferences:{preload:path.join(root,'pinelink/window/pinespeak-window-preload.cjs'),contextIsolation:true,sandbox:true,nodeIntegration:false}});
 await window.loadURL('data:text/html,<title>Private clipboard check</title>');
 const bitmap=Buffer.from([10,20,30,255,40,50,60,255,70,80,90,255,100,110,120,255]);
 const image=nativeImage.createFromBitmap(bitmap,{width:2,height:2});assert.equal(image.isEmpty(),false);
 const png=image.toDataURL();
 assert.equal(await window.webContents.executeJavaScript(`pineWindow.writeClipboard({png:${JSON.stringify(png)}})`),true);
 assert.equal(await window.webContents.executeJavaScript(`pineWindow.writeClipboard({text:'Private words',html:'<b>Private words</b>'})`),true);
 assert.deepEqual(copies,[{text:undefined,html:undefined,size:{width:2,height:2}},{text:'Private words',html:'<b>Private words</b>',size:undefined}]);
 await assert.rejects(window.webContents.executeJavaScript(`pineWindow.writeClipboard({png:'data:image/png;base64,bm90IGEgcG5n'})`),/decoded/);
 assert.equal(copies.length,2);
 // Exercise an actual Chromium right-click with the staged PiP interceptors.
 const staged=path.join(root,'runtime/pinebox-clipboard-stage/renderer/pine-pip.js');
 if(fs.existsSync(staged)){
   const code=fs.readFileSync(staged,'utf8'), overlay=code.match(/    overlay\.addEventListener\('contextmenu', e => \{[\s\S]*?\n    \}, true\);/)?.[0], host=code.match(/    host\.addEventListener\('contextmenu', e => \{[^\n]+/)?.[0];
   assert.ok(overlay&&host,'Both production PiP interceptors must be present');
   await window.loadURL('data:text/html,'+encodeURIComponent('<style>body{margin:0}img{width:80px;height:80px}</style><div id="overlay"><div id="host"><img id="test"></div></div>'));
   await window.webContents.executeJavaScript(`new Promise(done=>{test.onload=done;test.src=${JSON.stringify(png)}})`);
   await window.webContents.executeJavaScript(`(()=>{const overlay=document.getElementById('overlay'),host=document.getElementById('host'),root=window,w=window;${overlay};${host};})()`);
   await new Promise((resolve,reject)=>{const limit=setTimeout(()=>reject(Error('Native right-click did not reach the menu')),2000);notifyMenu=()=>{clearTimeout(limit);resolve();};window.webContents.sendInputEvent({type:'mouseDown',button:'right',x:30,y:30,clickCount:1});window.webContents.sendInputEvent({type:'mouseUp',button:'right',x:30,y:30,clickCount:1});});
   assert.ok(contextMenus[0].includes('Copy image'));
 }
 finish();
}).catch(finish);
