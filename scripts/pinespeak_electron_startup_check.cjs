/* Real Electron cold-start check. All device, field, and clipboard adapters are fake. */
'use strict';
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const electron=require('electron'),{app,BrowserWindow,ipcMain}=electron;
const reportPath=process.argv[2],modulePath=process.argv[3]||path.resolve(__dirname,'../integrations/pinespeak-live-link.cjs');
if(!reportPath)throw Error('Pass an output report path.');
const isolated=path.join(os.tmpdir(),'pinespeak-startup-check-'+process.pid);
fs.mkdirSync(isolated,{recursive:true});app.setPath('userData',isolated);
let done=false,screenReads=0,clipboardWrites=0,requests=[],freshStatus=null,stoppedStatus=null;
function finish(error){
 if(done)return;done=true;
 fs.writeFileSync(reportPath,JSON.stringify({status:error?'failed':'passed',electron:process.versions.electron,
  real_electron:true,module_path:modulePath,windows_created:BrowserWindow.getAllWindows().length,screen_reads:screenReads,
  clipboard_writes:clipboardWrites,device_requests:0,network_requests:0,mock_requests:requests,
   fresh_status:freshStatus,stopped_status:stoppedStatus,
  error:error?String(error.message||error):null},null,2)+'\n');
 app.exit(error?1:0);
}
process.on('uncaughtException',finish);process.on('unhandledRejection',finish);
setTimeout(()=>finish(Error('Electron startup check timed out')),10000);
(async()=>{
 assert.equal(app.isReady(),false,'This must exercise a cold main-process startup');
 const {install}=require(modulePath);
 const controller=install({app,BrowserWindow,ipcMain,getScreen:()=>{screenReads++;assert.ok(app.isReady());return electron.screen;},
  getWindow:()=>null,userData:isolated,clipboard:{writeText:()=>clipboardWrites++},
  native:{capability:()=>({supported:true}),prepare:async()=>{},probe:async()=>({code:'no_text_field'}),
   insert:async()=>{throw Error('No field insertion is permitted in this check');},cancel:()=>{}},
  get:async route=>{requests.push(route);return {items:[],next_cursor:0,state:'armed',closed:false,server_time:Date.now()/1000};},
  post:async route=>{requests.push(route);return {id:'synthetic-only-lease',state:'armed'};}});
 assert.equal(screenReads,0,'install must not resolve screen before ready');
 assert.equal(BrowserWindow.getAllWindows().length,0);
 const initial=controller.status();
  freshStatus={enabled:initial.enabled,mode:initial.mode,button_supported:initial.button_supported,activity_visible:initial.activity_visible};
  assert.equal(typeof initial.button_supported,'boolean');
  assert.equal(initial.activity_visible,false,'Fresh Live Link host must advertise activity_visible=false before arming');
  const arming=controller.setEnabled(true);
 assert.equal(screenReads,0,'quiet arming must not resolve screen before ready');
 await app.whenReady();await arming;
 await new Promise(resolve=>setTimeout(resolve,30));
 assert.equal(controller.status().mode,'button');assert.equal(controller.status().enabled,true);
 assert.equal(controller.status().activity_visible,false);assert.equal(BrowserWindow.getAllWindows().length,0);
 assert.equal(screenReads,1);assert.equal(clipboardWrites,0);
 assert.ok(requests.includes('/api/pinespeak/button-link/start'));
 assert.ok(!requests.some(route=>route.startsWith('/api/pinespeak/live-link/')));
 await controller.stop('Synthetic reload reset');
  const stopped=controller.status();
  stoppedStatus={enabled:stopped.enabled,mode:stopped.mode,button_supported:stopped.button_supported,activity_visible:stopped.activity_visible};
  assert.equal(stopped.enabled,false);assert.equal(stopped.mode,null);
  assert.equal(stopped.activity_visible,false,'A reset host must still pass the quiet Live Link capability check');
  controller.destroy();finish();
})().catch(finish);
