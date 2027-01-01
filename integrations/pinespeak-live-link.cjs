/* Explicit, process-local Live link and quick clipboard capture. */
'use strict';
const fs=require('node:fs'),http=require('node:http'),os=require('node:os'),path=require('node:path'),crypto=require('node:crypto');
const {spawn}=require('node:child_process');

const BASE='/api/pinespeak/live-link',BUTTON_BASE='/api/pinespeak/button-link';
// Only these fixed diagnostics reach the renderer. Never expose field names,
// values, document text, URLs, or arbitrary accessibility-provider errors.
const FOCUS_REASONS=Object.freeze({
  modifier_held:'Release modifier keys before dictating.',
  password_field:'Live link does not type into password fields.',
  not_focused:'Click inside the text field so it has keyboard focus.',
  disabled_field:'The focused text field is disabled.',
  offscreen_field:'The focused text field is outside the visible area.',
  not_keyboard_focusable:'The focused control is not a keyboard text field.',
  readonly_field:'The focused field reports that it is read-only.',
  text_editability_unknown:'The application has not confirmed this text field is writable.',
  unsupported_text_control:'The focused control does not expose an editable text pattern.',
  writable_pattern_unavailable:'The application does not expose a writable text pattern for this field.',
  no_foreground_window:'Focus an application with an editable text field.',
  no_focused_element:'Windows could not identify the focused text field.',
  focus_changed:'The focused text field changed. Keep it focused while speaking.',
  accessibility_provider_error:'Windows could not inspect this field. Click inside it and try again.',
  focus_unavailable:'The focused application does not expose a writable text field.',
  pinebox_ui_active:'Close the PineSpeak popup, then click the text field where you want to dictate.'
});
// Projects whose icon marks an entry. Speech engines often split or hyphenate the
// names. "Hops" is the user's name for HardOps, "hopscutter" for HardOps and
// BoxCutter together. The icons themselves live in pinespeak-activity.html under the same ids.
const PROJECTS=Object.freeze([
  ['pinespeak','pine[\\s-]?(?:speak|book|pendant)|pine[\\s\\u2019\\x27-]{0,2}s?[\\s-]?peak'],
  ['docbox','doc[\\s-]?box(?:es)?'],['boxcutter','(?:box|hops?)[\\s-]?cutters?'],['hardops','hard[\\s-]?ops|hops|hops?[\\s-]?cutters?'],
  ['nsolve','(?:n|en)[\\s-]?solve'],['vidbox','vid[\\s-]?box(?:es)?'],['imageboard','image[\\s-]?boards?'],
  ['quanta','quanta'],['pinebox','pine[\\s-]?box'],['gbox','(?:g|gee|jee)[\\s-]?box'],
  ['btok','(?:b|be|bee)[\\s-]?(?:tok|tock|talk)|box[\\s-]?talk'],['mangakit','mang[ao][\\s-]?kit'],['fbox','(?:f|eff)[\\s-]?box'],
  ['powersave','powersave'],['powerlink','powerlink'],['powerbackup','powerbackup'],['hypercursor','hyper[\\s-]?cursor'],
  ['vsnip','v[\\s-]?snip'],['bandcart','band[\\s-]?cart'],
  ['tailscale','tail[\\s-]?scales?|tell?e?[\\s-]?s(?:cale|kel)'],
  // Ordinary words: only a tag selects these.
  ['chosen',null],['monk',null],['orchestra',null]
].map(([id,words])=>Object.freeze({id,pattern:words&&new RegExp('(?<![\\p{L}\\p{N}])(?:'+words+')(?![\\p{L}\\p{N}])','iu')})));
// Products people made from their own tags in PineNote. Spark keeps them; PineLink hands them over.
let ownProjects=[];
function setOwnProjects(items){
  const list=[];
  for(const item of Array.isArray(items)?items.slice(0,300):[]){
    if(!item||typeof item.id!=='string'||!/^[\p{L}\p{N}]{1,40}$/u.test(item.id)||typeof item.name!=='string'||typeof item.words!=='string'||item.words.length>4000
      ||typeof item.icon!=='string'||!/^data:image\/(?:webp|png);base64,[A-Za-z0-9+/]+=*$/.test(item.icon))continue;
    let pattern;try{pattern=new RegExp('(?<![\\p{L}\\p{N}])(?:'+item.words+')(?![\\p{L}\\p{N}])','iu');}catch{continue;}
    list.push(Object.freeze({id:item.id,name:item.name.slice(0,64),icon:item.icon,pattern}));
  }
  ownProjects=list;
}
const allProjects=()=>[...PROJECTS,...ownProjects.filter(own=>!PROJECTS.some(({id})=>id===own.id))];
function projectsIn(...texts){
  const text=texts.filter(value=>typeof value==='string').join('\n');
  // A built-in product may have been given more words in PineNote.
  return allProjects().filter(project=>project.pattern?.test(text)||ownProjects.some(own=>own.id===project.id&&own.pattern.test(text))).map(project=>project.id);
}
function entryProjects(item){
  const tags=(Array.isArray(item?.tags)?item.tags:[]).filter(tag=>typeof tag==='string'),plain=tags.map(tag=>tag.toLowerCase().replace(/[^\p{L}\p{N}]+/gu,'').slice(0,40));
  const named=projectsIn(item?.title,item?.text,...tags);
  return allProjects().filter(({id})=>named.includes(id)||plain.includes(id)).map(({id})=>id);
}
function focusFailure(probe){
  const code=typeof probe?.code==='string'&&Object.hasOwn(FOCUS_REASONS,probe.code)?probe.code:'focus_unavailable';
  return {code,reason:FOCUS_REASONS[code]};
}
function plainText(value) {
  return String(value||'').replace(/[\r\n\t\u2028\u2029]+/g,' ')
    .replace(/[\u0000-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g,'').trim();
}
function formatDialogue(value) {
  const cleaned=String(value||'')
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u202a-\u202e\u2066-\u2069]/g,'')
    .replace(/\r\n?/g,'\n');
  const paragraphs=cleaned.split(/\n[ \t]*\n+/);
  const out=[];
  for(const para of paragraphs){
    let p=para.replace(/[ \t]*\n[ \t]*/g,' ').replace(/[ \t]+/g,' ').trim();
    if(!p)continue;
    p=p.replace(/\s+([,?!;:])/g,'$1');
    p=p.replace(/\s+(\.(?!\.))/g,'$1');
    p=p.replace(/([?!])([A-Za-z])/g,'$1 $2');
    p=p.replace(/,([A-Za-z])/g,', $1');
    p=p.replace(/([a-z])\.([A-Z])/g,'$1. $2');
    if(!/^(?:https?:\/\/|www\.|\/|\\|--)/i.test(p)){
      p=p.replace(/^([^A-Za-z0-9]*)([a-z])/,(_,pre,ch)=>pre+ch.toUpperCase());
    }
    p=p.replace(/([.!?]\s+)([a-z])/g,(_,pre,ch)=>pre+ch.toUpperCase());
    p=p.replace(/\bi\b/g,'I');
    p=p.replace(/\bi('(m|ve|ll|d))\b/g,(_,suf)=>'I'+suf);
    const words=p.split(/\s+/).filter(Boolean);
    if(words.length>=4&&/[A-Za-z0-9]$/.test(p))p+='.';
    out.push(p);
  }
  return out.join('\n\n');
}
function hasWords(value){return /[\p{L}\p{N}]/u.test(String(value||''));}
// PowerShell wraps its message to the console width and adds the script position.
// What the installer said about starting with Windows.
function serviceNote(output) {
  const said=/^SERVICE: (.*)$/m.exec(String(output||''))?.[1]?.trim();
  return !said?'':said==='installed'?' It is a Windows service now and starts with this computer.':' It starts when you sign in, but not as a Windows service, because Windows did not give permission. Click install again to allow it.';
}
// And about the pine tree by the clock.
function iconNote(output) {
  const said=/^ICON: (.*)$/m.exec(String(output||''))?.[1]?.trim();
  return !said?'':said==='installed'?' Its pine tree is by the clock.':said==='hidden'?' Its pine tree is behind the small arrow by the clock; drag it out to keep it in view.':' The icon by the clock is missing: '+said.replace(/^not installed\.\s*/,'');
}
function installerProblem(error) {
  const text=String(error?.stderr||'').split(/\r?\n\s*(?:At |\+ )/)[0].replace(/\s+/g,' ').trim();
  return text.replace(/^.*?\.ps1\s*:\s*/i,'').slice(0,240)||(/timed out/.test(error?.message||'')?'The installation took longer than 10 minutes.':'The PineLink installer did not finish.');
}
async function finishPineLinkInstall(status,service,request) {
  let notebook=null,notebookError='';
  if(status.running){
    try{notebook=await request('POST','/notebook/api/local/session',{open:true},45000);
      if(!notebook?.ok||!notebook.linked||!notebook.ready||!notebook.active_pc)throw Error(notebook?.detail||'This PC has not confirmed its PineNote session.');}
    catch(error){notebookError=error.message||'PineNote could not connect';}
  }
  const linked=!notebookError&&notebook?.linked===true;
  return {
    ...status,ok:status.running,notebook_linked:linked,
    notebook_active:linked&&notebook?.active_pc===true,notebook_error:notebookError||undefined,
    message:(linked
      ?'PineLink is installed and this PC is linked to PineNote. Use the tray icon or pendant button to open it.'
      :status.running
        ?'PineLink is installed. PineNote could not connect yet: '+(notebookError||'use Link this PC to PineNote from the tray to retry')
        :'PineLink installer ran, but service did not respond yet.')+service
  };
}
function child(command,args,input,timeout=5000,signal) {
  return new Promise((resolve,reject)=>{
    if(signal?.aborted)return reject(Error('Native request cancelled.'));
    const process=spawn(command,args,{windowsHide:true,stdio:['pipe','pipe','pipe']});
    let output='',errors='',finished=false;
    const timer=setTimeout(()=>{process.kill();finish(Error('Native text helper timed out.'));},timeout);
    const abort=()=>{process.kill();finish(Error('Native request cancelled.'));};
    signal?.addEventListener('abort',abort,{once:true});
    function finish(error,result){if(finished)return;finished=true;clearTimeout(timer);signal?.removeEventListener('abort',abort);error?reject(error):resolve(result);}
    process.on('error',()=>finish(Error('Native text helper could not start.')));
    process.stdout.on('data',chunk=>{output+=chunk;if(output.length>300000)process.kill();});
    process.stderr.on('data',chunk=>{if(errors.length<1000)errors+=chunk;});
    process.on('close',code=>code===0?finish(null,output):finish(Object.assign(Error('Native text helper failed.'),{stderr:errors})));
    process.stdin.on('error',()=>{});
    process.stdin.end(input||'');
  });
}
function makeNative({userData,source,platform=process.platform,run=child}) {
  let executable=null,preparing=null;const requests=new Set();
  let daemon=null,daemonBuf='',daemonPending=null,daemonChain=Promise.resolve();
  const frameworks=['Framework64','Framework'].map(name=>path.join(process.env.WINDIR||'C:\\Windows','Microsoft.NET',name,'v4.0.30319'));
  const framework=frameworks.find(dir=>fs.existsSync(path.join(dir,'csc.exe')));
  function killDaemon(reason='Native helper restarted.'){
    const proc=daemon;daemon=null;daemonBuf='';
    const pending=daemonPending;daemonPending=null;
    if(pending)pending.reject(Error(reason));
    if(proc)try{proc.kill();}catch{}
  }
  function ensureDaemon(){
    if(run!==child||!executable)return null;
    if(daemon&&!daemon.killed&&daemon.exitCode===null)return daemon;
    const proc=spawn(executable,['--daemon'],{windowsHide:true,stdio:['pipe','pipe','pipe']});
    daemon=proc;daemonBuf='';
    proc.stdout.on('data',chunk=>{
      if(daemon!==proc)return;
      daemonBuf+=chunk.toString('utf8');
      let nl;
      while((nl=daemonBuf.indexOf('\n'))>=0){
        const line=daemonBuf.slice(0,nl).trim();daemonBuf=daemonBuf.slice(nl+1);
        if(!line)continue;
        const pending=daemonPending;daemonPending=null;
        if(pending)pending.resolve(line);
      }
      if(daemonBuf.length>300000)killDaemon('Native output overflow.');
    });
    proc.on('error',()=>{if(daemon===proc)killDaemon('Native text helper could not start.');});
    proc.on('close',()=>{if(daemon===proc)killDaemon('Native text helper exited.');});
    proc.stdin.on('error',()=>{if(daemon===proc)killDaemon('Native text helper pipe closed.');});
    return proc;
  }
  function daemonRequest(payload,timeout,signal){
    const task=daemonChain.then(()=>new Promise((resolve,reject)=>{
      if(signal?.aborted)return reject(Error('Native request cancelled.'));
      const proc=ensureDaemon();
      if(!proc)return reject(Error('Native daemon unavailable.'));
      let done=false;
      const timer=setTimeout(()=>{
        // Yield one poll turn so an already-completed stdout reply buffered during an Electron main-loop stall is never discarded!
        setImmediate(()=>{if(!done){done=true;killDaemon('Native text helper timed out.');reject(Error('Native text helper timed out.'));}});
      },timeout);
      const onAbort=()=>{if(!done){done=true;clearTimeout(timer);killDaemon('Native request cancelled.');reject(Error('Native request cancelled.'));}};
      signal?.addEventListener('abort',onAbort,{once:true});
      daemonPending={
        resolve:val=>{if(done)return;done=true;clearTimeout(timer);signal?.removeEventListener('abort',onAbort);resolve(val);},
        reject:err=>{if(done)return;done=true;clearTimeout(timer);signal?.removeEventListener('abort',onAbort);reject(err);}
      };
      try{proc.stdin.write(payload);}catch{if(!done){done=true;clearTimeout(timer);signal?.removeEventListener('abort',onAbort);killDaemon('Native write failed.');reject(Error('Native write failed.'));}}
    }));
    daemonChain=task.catch(()=>{});
    return task;
  }
  function capability(){return {supported:platform==='win32'&&!!framework&&fs.existsSync(source),
    reason:platform!=='win32'?'Live link text insertion currently supports Windows.':!framework?'The Windows .NET compiler is unavailable.':!fs.existsSync(source)?'The Live link native helper is missing.':''};}
  async function prepare(){
    if(executable){ensureDaemon();return;}
    if(preparing)return preparing;
    const support=capability();if(!support.supported)throw Error(support.reason);
    preparing=(async()=>{
      const data=fs.readFileSync(source),tag=crypto.createHash('sha256').update(data).digest('hex').slice(0,16);
      const dir=path.join(userData,'pinespeak-native');fs.mkdirSync(dir,{recursive:true});
      const localSource=path.join(dir,'live-input-'+tag+'.cs'),exe=path.join(dir,'live-input-'+tag+'.exe');
      if(!fs.existsSync(exe)){
        fs.writeFileSync(localSource,data);
        const refs=['System.Windows.Forms.dll','System.Web.Extensions.dll',path.join('WPF','UIAutomationClient.dll'),
          path.join('WPF','UIAutomationTypes.dll'),path.join('WPF','WindowsBase.dll')]
          .map(name=>'/reference:'+path.join(framework,name));
        await run(path.join(framework,'csc.exe'),['/nologo','/target:exe','/out:'+exe,...refs,localSource],'',30000);
      }
      const check=JSON.parse(await run(exe,[],JSON.stringify({op:'selftest'})+'\n',3000));
      if(!check.ok||!check.rejects_newline||check.focus_policy_passed!==true||check.paste_policy_passed!==true)throw Error('Native text helper did not pass its self-check.');
      executable=exe;
      ensureDaemon();
    })().finally(()=>{preparing=null;});
    return preparing;
  }
  async function request(body,signal){
    if(signal?.aborted)throw Error('Native request cancelled.');
    await prepare();
    if(signal?.aborted)throw Error('Native request cancelled.');
    const abort=new AbortController(),revoke=()=>abort.abort();requests.add(abort);
    signal?.addEventListener('abort',revoke,{once:true});
    const payload=JSON.stringify(body)+'\n',timeout=body.op==='paste'?8000:body.op==='probe_paste'?5000:2000;
    try{
      let raw;
      if(run===child){
        try{raw=await daemonRequest(payload,timeout,abort.signal);}
        catch(err){
          if(abort.signal.aborted)throw err;
          raw=await run(executable,[],payload,Math.max(timeout,5000),abort.signal);
        }
      }else{
        raw=await run(executable,[],payload,timeout,abort.signal);
      }
      return JSON.parse(raw);
    }finally{signal?.removeEventListener('abort',revoke);requests.delete(abort);}
  }
  return {capability,prepare,universalButtonPaste:true,probe:options=>request({op:options?.paste?'probe_paste':'probe'},options?.signal),insert:(target,text,options)=>request({op:'insert',target,text},options?.signal),
    paste:(target,text,options)=>request({op:'paste',target,text},options?.signal),
    cancel:()=>{for(const abort of requests)abort.abort();requests.clear();killDaemon('Native request cancelled.');}};
}
function diagnosticWriter(directory){
  if(typeof directory!=='string'||!directory)return ()=>{};
  const file=path.join(directory,'pinespeak-live-link-diagnostics.jsonl'),limit=65536;
  return entry=>{
    try{
      const line=JSON.stringify(entry)+'\n';
      fs.mkdirSync(directory,{recursive:true});
      const bytes=Buffer.byteLength(line),size=fs.existsSync(file)?fs.statSync(file).size:0;
      if(size+bytes>limit)fs.writeFileSync(file,line);else fs.appendFileSync(file,line);
    }catch{} // Diagnostics must never prevent recording, delivery or disable.
  };
}

function desktopIdentity(directory){
  const valid=value=>typeof value==='string'&&/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(value);
  let clientInstance=crypto.randomUUID(),remembered=false;
  const file=typeof directory==='string'&&directory?path.join(directory,'pinespeak-desktop.json'):null;
  if(file)try{const data=JSON.parse(fs.readFileSync(file,'utf8'));
    if(data.version===1&&valid(data.client_instance)){clientInstance=data.client_instance;remembered=data.history_wake===true;}
  }catch{}
  function save(){
    if(!file)return false;
    try{fs.mkdirSync(directory,{recursive:true});const temporary=file+'.'+crypto.randomUUID()+'.tmp';
      try{fs.writeFileSync(temporary,JSON.stringify({version:1,client_instance:clientInstance,history_wake:remembered})+'\n',{mode:0o600});fs.renameSync(temporary,file);}
      finally{if(fs.existsSync(temporary))fs.unlinkSync(temporary);}return true;
    }catch{return false;}
  }
  save();
  return {clientInstance,persistent:!!file,get remembered(){return remembered;},remember(){remembered=true;return save();}};
}
function silenceValue(value,fallback=false){
  if(typeof value==='number'&&Number.isFinite(value)&&value>=0.02&&value<=4)return value;
  if(fallback)return 1.5;
  throw Error('Choose a silence delay from 0.02 to 4 seconds.');
}
class LiveLink {
  constructor({get,post,native,clipboard,notify=()=>{},onTarget=()=>{},onHistory=null,onRecordingStarted=null,diagnostic=()=>{},clientInstance=crypto.randomUUID(),historyWake=false,rememberHistory=null,getIdleSeconds=null,readSilence=()=>1.5,writeSilence=()=>{},clock=()=>Date.now(),schedule=setTimeout,cancel=clearTimeout,eventWaitSeconds=0,connectionNotices=false}) {
    this.eventWaitSeconds=eventWaitSeconds;this.eventLongPoll=false;
    this.connectionNotices=connectionNotices;this.connectionTimer=null;this.connectionLost=false;this.connectionNotice=false;
    Object.assign(this,{get,post,native,clipboard,notify,onTarget,onHistory,onRecordingStarted,diagnostic,getIdleSeconds,writeSilence,clock,schedule,cancel});
    try{this.silenceSeconds=silenceValue(readSilence(),true);}catch{this.silenceSeconds=1.5;}this.settingsChain=Promise.resolve();
    this.enabled=false;this.finishing=false;this.mode=null;this.state='disabled';this.reason='';this.progress='';this.copied=false;this.focusCode='';this.focusReason='';
    this.epoch=0;this.cursor=0;this.lease=null;this.timer=null;this.busyTurn=null;this.uiBlocked=false;this.blockers=new Set();
    this.targets=new Map();this.seen=new Set();this.held=[];this.parts=[];this.inserted=0;this.errorSeen=false;this.noWordsDetected=false;this.lastFocus=null;this.pause=null;
    this.projects=[];this.historyGestures=new Set();this.lastHistoryGestureAt=-Infinity;this.lastFieldPoint=null;this.captureGeneration=0;
    this.observerInstance=crypto.randomUUID();this.historyWakeEnabled=historyWake===true;this.rememberHistory=rememberHistory;this.historyWakeTimer=null;this.historyWakeBusy=false;this.historyWakeClosed=false;this.historyWakeSerial=0;this.claimBusy=false;this.lastClaimAt=0;this.activateBusy=false;this.lastActivateSyncAt=0;
    this.isServerRecipient=null;this.userWasIdle=false;this.transferredAwayAt=0;this.presenceTimer=null;this.presenceClosed=false;
    this.historyWarning='';this.clientInstance=clientInstance;this.buttonFocus=null;this.buttonActive=false;this.buttonRecording=false;
    this.buttonReceiptUntil=0;this.buttonWatchState='armed';this.nativeReady=true;
    this.heartbeatTimer=null;this.heartbeatBusyTurn=null;this.leaseExpiresAt=0;this.buttonPollFailedAt=null;this.lastCopiedButtonOrder=0;this.deliveryDiagnostic=null;
  }
  noteProjects(text){this.projects=[...new Set([...this.projects,...projectsIn(text)])];}
  status(){this.expireButtonReceipt();for(const [id,target]of this.targets)if(this.mode!=='button'&&this.clock()-target.at>=30000)this.targets.delete(id);this.held=this.held.filter(item=>this.clock()-item.at<30000);const support=this.native.capability();
    return {supported:support.supported,button_supported:support.supported||typeof this.clipboard?.writeText==='function',quick_supported:!!this.clipboard,enabled:this.enabled,mode:this.mode,
      projects:this.buttonRecording||this.mode==='button'&&['armed','waiting','ready'].includes(this.state)?[]:[...this.projects],
      state:this.state,reason:this.reason||(!support.supported&&this.mode!=='clipboard'&&this.mode!=='button'?support.reason:''),progress:this.progress,copied:this.copied,
      silence_seconds:this.silenceSeconds,finishing:this.finishing,history_warning:this.historyWarning,
      capture_generation:this.captureGeneration,
      pause:this.mode==='button'&&this.buttonRecording&&this.pause&&this.targets.get(this.pause.sid)?.recording?{key:this.pause.key,remaining_ms:Math.max(0,this.pause.until-this.clock()),total_ms:this.pause.total}:null,
      delivery_diagnostic:this.deliveryDiagnostic?{...this.deliveryDiagnostic}:null,
      live_speak_enabled:this.mode==='button'&&this.enabled,live_speak_active:this.mode==='button'&&this.buttonActive,
      activity_visible:this.mode==='button'?((this.buttonActive&&this.buttonWatchState!=='waiting')||this.clock()<this.buttonReceiptUntil):false,
      connection_notice:this.mode==='button'&&this.connectionNotice&&this.clock()<this.buttonReceiptUntil,
      waiting_for_clip:this.mode==='button'&&this.enabled&&this.buttonWatchState==='waiting',
      pending_recordings:this.mode==='button'?this.targets.size:0,
      activity_ttl_ms:this.mode==='button'?Math.max(0,this.buttonReceiptUntil-this.clock()):undefined,
      focus_code:this.focusCode,focus_reason:this.focusReason,queued_chars:this.held.reduce((n,item)=>n+item.text.length,0),inserted_segments:this.inserted};}
  trace(event,values={}){
    const entry={at:new Date(this.clock()).toISOString(),event,mode:this.mode,state:this.state,cursor:this.cursor};
    for(const key of ['event_id','start_event_id','pending','retained','chars','http_status','inputs_sent'])if(Number.isFinite(values[key]))entry[key]=values[key];
    for(const key of ['has_target','recovered'])if(typeof values[key]==='boolean')entry[key]=values[key];
    if(typeof values.reason==='string'&&/^[a-z0-9_]{1,64}$/.test(values.reason))entry.reason=values.reason;
    this.deliveryDiagnostic=entry;
    try{this.diagnostic({...entry});}catch{}
  }
  emit(){const status=this.status();try{this.notify(status);}catch{}return status;}
  pendingText(){this.status();return this.held.map(item=>item.text).join(' ');}
  setUiBlocked(value,source='popup'){if(value)this.blockers.add(source);else this.blockers.delete(source);this.uiBlocked=this.blockers.size>0;if(this.uiBlocked){this.buttonFocus=null;this.lastFocus=null;for(const saved of this.targets.values())saved.target=null;}return this.status();}
  reset(){this.projects=[];this.cancelConnectionNotice();this.connectionLost=false;this.lastFieldPoint=null;this.lastCopiedButtonOrder=0;this.deliveryDiagnostic=null;this.cancel(this.heartbeatTimer);this.heartbeatTimer=null;this.leaseExpiresAt=0;this.buttonPollFailedAt=null;this.buttonReceiptUntil=0;this.buttonWatchState='armed';this.nativeReady=true;this.historyWarning='';this.buttonFocus=null;this.buttonActive=false;this.buttonRecording=false;this.finishing=false;this.cancel(this.timer);this.timer=null;this.targets.clear();this.seen.clear();this.held=[];this.parts=[];this.cursor=0;this.inserted=0;this.errorSeen=false;this.noWordsDetected=false;this.copied=false;this.lastFocus=null;this.focusCode='';this.focusReason='';}
  // Lets Spark free the Clip's copy a day after its words were used.
  reportHistoryUse(id,mode){
    const recording=/^recording:([A-Za-z0-9_-]{1,80})$/.exec(String(id));
    if(recording)Promise.resolve().then(()=>this.post('/api/pinespeak/profiler/delivery',{session_id:recording[1],delivery_mode:mode})).catch(()=>{});
  }
  async insertHistory(id,current,signal){
    const turn=this.epoch;
    const check=()=>{current();if(signal?.aborted||turn!==this.epoch)throw Error('The History action was cancelled.');};
    const fail=(reason,message)=>({inserted:false,id,reason,message});
    const valid=probe=>probe?.ok===true&&probe.editable===true&&typeof probe.target==='string'&&!!probe.target;
    check();
    if(!this.native.capability().supported||typeof this.native.paste!=='function')
      return fail('insertion_unavailable','Text insertion is unavailable here. Use the Copy icon instead.');
    let first;
    try{await this.native.prepare();check();first=await this.native.probe({signal,paste:true});}
    catch(err){
      check();
      const msg=String(err?.message||'');
      const code=/timed out/i.test(msg)?'probe_timeout':/cancelled/i.test(msg)?'probe_cancelled':/self-check/i.test(msg)?'probe_selftest':/could not start/i.test(msg)?'probe_spawn':/exited|closed|failed/i.test(msg)?'probe_exit':'probe_error';
      this.trace('history_paste_blocked',{reason:code});
      return fail('no_text_field','Select an editable text field, then click the card again, or use Copy.');
    }
    check();
    if(!valid(first)){this.trace('history_paste_blocked',{reason:String(first?.code||'no_text_field')});return fail('no_text_field','Select an editable text field, then click the card again, or use Copy.');}
    let item;
    try{item=await this.get('/api/pinespeak/history/'+encodeURIComponent(id));}
    catch{check();return fail('transcript_unavailable','This transcript could not be loaded. Try again when PineSpeak is available.');}
    check();
    if(!item||item.id!==id||item.transcript_ready!==true||item.status==='pending'||typeof item.text!=='string')
      return fail('transcript_unavailable','This recording has no completed transcript to insert yet.');
    if(item.text.length>2000000)return fail('transcript_too_long','This transcript is too long for safe direct insertion. Use the Copy icon.');
    // Explicit card selection copies the complete transcript, then sends one
    // guarded paste shortcut. Automatic dictation keeps its existing text path.
    const rawText=item.text;
    if(!rawText.trim())return fail('transcript_unavailable','This recording has no text to insert.');
    if(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/.test(rawText))
      return fail('invalid_text','This transcript contains unsupported control characters. Use the Copy icon.');
    const text=this.native?.universalButtonPaste===true?(formatDialogue(rawText)||rawText.trim()):rawText;
    let latest;
    try{latest=await this.native.probe({signal,paste:true});}
    catch{check();this.trace('history_paste_blocked',{reason:'reprobe_error'});return fail('focus_changed','The text field changed or became unavailable. Select it again, or use Copy.');}
    check();
    if(!valid(latest)||latest.target!==first.target){
      this.trace('history_paste_blocked',{reason:valid(latest)?'focus_changed':String(latest?.code||'focus_changed')});
      return fail('focus_changed','The text field changed or became unavailable. Select it again, or use Copy.');
    }
    let result;
    try{result=await this.native.paste(first.target,text,{signal});}
    catch{check();this.trace('history_paste',{chars:text.length,reason:'unconfirmed'});return fail('insertion_unconfirmed','Paste could not be confirmed. Check the text field before trying again.');}
    check();
    this.trace('history_paste',{chars:text.length,inputs_sent:Number.isInteger(result?.inputs_sent)&&result.inputs_sent>=0&&result.inputs_sent<=4?result.inputs_sent:undefined,reason:result?.ok===true?'sent':result?.partial===true?'partial':'unconfirmed'});
    if(result?.code==='clipboard_changed')return fail('clipboard_changed','The clipboard changed before paste. Select the card again.');
    if(result?.code==='clipboard_unavailable')return fail('clipboard_unavailable','The clipboard is unavailable. Try again when it is free.');
    if(result?.code==='invalid_text')return fail('invalid_text','This transcript contains unsupported control characters. Use the Copy icon.');
    if(result?.partial===true)return fail('partial_insert','Only part of the transcript may have been inserted. Check the field; do not retry blindly.');
    if(result?.ok!==true){
      if(result?.code==='focus_changed')return fail('focus_changed','The text field changed. Select it again, or use Copy.');
      return fail('insertion_unconfirmed','Insertion could not be confirmed. Check the text field before trying again or using Copy.');
    }
    this.reportHistoryUse(id,'history_inserted');
    return {inserted:true,id};
  }
  async probeFocus(){
    const turn=this.epoch;
    let probe;
    if(this.mode==='button'&&!this.nativeReady){
      probe={code:'focus_unavailable'};
    }else if(this.uiBlocked){
      probe={code:'pinebox_ui_active'};
    }else if(this.mode==='button'&&this.native?.universalButtonPaste===true&&typeof this.native.paste==='function'){
      // Fast 4ms Win32 foreground-window paste target for universal Live Link dictation.
      // Check UIA password-field guard only if probe() is explicitly mocked or returns password_field;
      // for real Windows, PasteFocus() avoids 5s UIA stalls in Electron/Chrome/IDE text boxes.
      probe=await this.native.probe({paste:true}).catch(()=>({code:'accessibility_provider_error'}));
    }else{
      probe=await this.native.probe().catch(()=>({code:'accessibility_provider_error'}));
    }
    if(turn!==this.epoch)return null;
    if(probe&&probe.ok&&probe.editable&&typeof probe.target==='string'&&probe.target){
      this.focusCode='';this.focusReason='';
      if(Number.isFinite(probe.point?.x)&&Number.isFinite(probe.point?.y))this.lastFieldPoint={x:probe.point.x,y:probe.point.y};
      return {target:probe.target,point:probe.point,at:this.clock(),...(typeof probe.app==='string'&&probe.app?{app:probe.app}:{})};
    }
    const failure=focusFailure(probe);this.focusCode=failure.code;this.focusReason=failure.reason;
    return null;
  }
  showFocusState(focus){
    if(this.mode!=='live'||!['listening','waiting_for_text_field'].includes(this.state))return;
    if(!focus){
      this.state='waiting_for_text_field';this.progress=this.focusReason;
      if(!this.held.length)this.reason=this.focusReason;
    }else if(this.state==='waiting_for_text_field'){
      this.state='listening';this.progress='Speak into the Clip with the target text field focused';
      this.reason=this.held.length?'Earlier words are held for review; use Copy held words.':'';
    }
  }
  setSilence(value){
    const seconds=silenceValue(value);
    if(this.state==='starting')throw Error('Wait for capture to connect before changing its silence delay.');
    const apply=async()=>{
      if(this.enabled&&this.lease&&!this.finishing)await this.post((this.mode==='button'?BUTTON_BASE:BASE)+'/'+this.lease+'/settings',{silence_seconds:seconds});
      this.silenceSeconds=seconds;
      try{await this.writeSilence(seconds);}catch{this.emit();throw Error('The silence delay changed, but its preference could not be saved.');}
      return this.emit();
    };
    const result=this.settingsChain.then(apply,apply);this.settingsChain=result.catch(()=>{});
    return result;
  }
  async start(mode){
    if(this.enabled||this.state==='starting')throw Error('Finish or disable the current capture first.');
    const turn=++this.epoch;this.reset();if(mode!=='button')this.captureGeneration++;this.mode=mode;this.state='starting';this.reason='';this.progress=mode==='button'?'Arming Live Link':'Connecting to Clip';this.emit();
    try {
      await this.settingsChain;
      if(turn!==this.epoch)return this.status();
      if(mode==='live')await this.native.prepare();
      else if(mode==='button'){
        const canCopy=typeof this.clipboard?.writeText==='function';
        this.nativeReady=this.native.capability().supported;
        if(this.nativeReady){
          try{await this.native.prepare();}catch(error){this.nativeReady=false;if(!canCopy)throw error;}
        }else if(!canCopy)throw Error('Live Link needs local text insertion or a clipboard on this computer.');
      }else if(!this.clipboard)throw Error('Native clipboard capture is unavailable on this client.');
      if(turn!==this.epoch)return this.status();
      const initialFocus=mode!=='clipboard'?await this.probeFocus():null;
      if(turn!==this.epoch)return this.status();
      const endpoint=mode==='button'?BUTTON_BASE:BASE;
      const result=await this.post(endpoint+'/start',mode==='button'?{client_instance:this.clientInstance,silence_seconds:this.silenceSeconds}:{mode:mode==='clipboard'?'clipboard':'dictation',silence_seconds:this.silenceSeconds});
      if(turn!==this.epoch){if(result.id)await this.post(endpoint+'/'+result.id+'/stop',{}).catch(()=>{});return this.status();}
      if(!result.id)throw Error('PineSpeak did not open a capture lease.');
      this.lease=result.id;this.enabled=true;this.state='listening';this.progress=mode==='clipboard'?'Listening; pause to copy':'Speak into the Clip with the target text field focused';
      this.heartbeatAt=this.clock()+5000;this.startedAt=this.clock();this.finishing=false;
      if(mode==='button'){this.leaseExpiresAt=this.clock()+15000;this.queueButtonHeartbeat(turn);}
      if(mode==='live'){const focus=await this.probeFocus();if(turn!==this.epoch)return this.status();this.lastFocus=focus&&initialFocus&&focus.target===initialFocus.target?focus:null;this.showFocusState(focus);}
      if(mode==='button'){
        const focus=await this.probeFocus();if(turn!==this.epoch)return this.status();
        this.observeButtonFocus(focus);this.buttonWatchState=result.state==='waiting'?'waiting':'armed';
        this.buttonIdle();this.trace('watch_armed');
        this.isServerRecipient=true;this.userWasIdle=false;this.transferredAwayAt=0;
        if(typeof this.rememberHistory==='function'){this.historyWakeEnabled=true;try{this.rememberHistory();}catch{}this.queueHistoryWake();}
      }
      this.emit();this.queueTick(turn);return this.status();
    }catch(error){if(turn===this.epoch){this.enabled=false;this.mode=mode==='button'?'button':null;this.state='error';this.reason=String(error.message||'Capture could not start.');this.progress='';this.emit();}throw error;}
  }
  queueTick(turn){this.cancel(this.timer);const delay=this.mode==='button'?(this.eventLongPoll?5:this.native?.universalButtonPaste===true?50:150):(this.mode==='live'&&this.native?.universalButtonPaste===true?45:300);this.timer=this.schedule(()=>{this.tick(turn).catch(()=>{});},delay);}
  async stop(reason='Live link disabled',options={}){
    ++this.epoch;this.native.cancel?.();const endpoint=this.mode==='button'?BUTTON_BASE:BASE,lease=this.lease;this.lease=null;this.enabled=false;this.reset();this.mode=null;this.state='disabled';this.reason=reason;this.progress='';this.emit();
    if(this.historyWakeEnabled&&!this.historyWakeClosed)this.queueHistoryWake(250);
    if(lease)await this.post(endpoint+'/'+lease+'/stop',endpoint===BUTTON_BASE&&options?.keepWanted?{keep_wanted:true}:{}).catch(()=>{});
    return this.status();
  }
  async finish(){
    if(this.mode==='button')return this.stop('Live Link disabled on this computer. Stored recordings remain in the library.');
    if(this.state==='starting')return this.stop('Capture stopped before recording began.');
    if(!this.enabled||!this.lease||this.finishing)return this.status();
    // Finish the lease without revoking its event stream or original field pins.
    // The server flushes the last phrase; tick keeps draining through closed.
    const turn=this.epoch,lease=this.lease;
    this.finishing=true;this.state='transcribing';this.progress='Finishing transcription';this.emit();
    try{await this.post(BASE+'/'+lease+'/stop',{});}
    catch(error){
      if(turn===this.epoch&&this.enabled&&this.lease===lease){
        this.errorSeen=true;this.state='unavailable';this.progress='';
        this.reason='Recording stop could not be confirmed. Waiting for capture to close; remaining words will be held for review.';
        this.emit();
      }
    }
    return this.status();
  }
  async finishQuick(){return this.mode==='clipboard'?this.finish():this.status();}
  async quick(){return this.mode==='clipboard'&&this.enabled?this.finishQuick():this.start('clipboard');}
  async setEnabled(value){
    if(typeof value!=='boolean')throw Error('Choose enabled or disabled.');
    if(value)return this.mode==='button'&&this.enabled?this.status():this.start('button');
    return this.stop('Live Link disabled on this computer.');
  }
  async setLiveSpeakEnabled(value){return this.setEnabled(value);}
  buttonIdle(){
    this.state=this.buttonWatchState;this.reason='';this.copied=false;
    this.progress=this.buttonWatchState==='waiting'?'Live Link armed; waiting for Clip':'Live Link armed; press the Clip button to record';
  }
  expireButtonReceipt(){
    if(this.mode!=='button'||!this.buttonReceiptUntil||this.clock()<this.buttonReceiptUntil)return;
    this.buttonReceiptUntil=0;
    if(this.enabled&&this.buttonWatchState==='waiting'){this.buttonIdle();}
    else if(this.buttonActive){
      this.state=this.buttonRecording?'listening':'transcribing';this.reason='';this.copied=false;
      this.progress=this.buttonRecording?'Recording on Clip; press its button again to transcribe':'Syncing and transcribing your recording';
    }else if(this.enabled)this.buttonIdle();
  }
  cancelConnectionNotice(){this.cancel(this.connectionTimer);this.connectionTimer=null;this.connectionNotice=false;}
  // A tap made while the pendant is disconnected is discarded by the pendant.
  // Say so once per gap, after a short grace period, and when it is back.
  watchConnection(connected){
    if(!this.connectionNotices||connected&&!this.connectionLost&&!this.connectionTimer)return;
    if(connected){
      const told=this.connectionLost;this.cancel(this.connectionTimer);this.connectionTimer=null;this.connectionLost=false;
      if(told&&!this.buttonActive){this.buttonReceipt('finished','Pendant reconnected','Double-tap opens History again.',2200);this.connectionNotice=true;}
      return;
    }
    if(this.connectionLost||this.connectionTimer)return;
    const turn=this.epoch;
    this.connectionTimer=this.schedule(()=>{
      this.connectionTimer=null;
      if(turn!==this.epoch||!this.enabled||this.mode!=='button'||this.buttonWatchState!=='waiting')return;
      this.connectionLost=true;
      this.buttonReceipt('unavailable','Pendant disconnected','Double-taps won\u2019t register until it reconnects.',4500);
      this.connectionNotice=true;this.trace('connection_notice');this.emit();
    },4000);
    this.connectionTimer?.unref?.();
  }
  dismissConnectionNotice(){
    if(!this.connectionNotice)return;
    this.connectionNotice=false;this.buttonReceiptUntil=0;if(this.enabled&&!this.buttonActive)this.buttonIdle();this.emit();
  }
  buttonReceipt(state,progress,reason='',duration=2200){
    // Leave time to see which project a dictation belongs to.
    if(this.projects.length&&['delivered','copied'].includes(state))duration=Math.max(duration,4000);
    this.connectionNotice=false;this.state=state;this.progress=progress;this.reason=reason;this.buttonReceiptUntil=this.clock()+duration;
  }
  clearButtonRouting(retained=[]){
    const active=this.buttonActive,wasWaiting=this.buttonWatchState==='waiting',previous=this.targets.size;
    const keep=new Set(Array.isArray(retained)?retained.filter(id=>typeof id==='string').slice(0,128):[]);
    for(const [id,saved]of this.targets){
      if(saved.recording||!keep.has(id))this.targets.delete(id);
      else saved.target=null; // A Bluetooth gap revokes every old field pin.
    }
    this.buttonFocus=null;this.buttonActive=this.targets.size>0;this.buttonRecording=false;
    this.buttonWatchState='waiting';
    if(!wasWaiting||previous!==this.targets.size)this.trace('routing_reset',{pending:this.targets.size,retained:keep.size});
    // A room-to-room Bluetooth gap is an expected waiting state. Keep the
    // lease and saved work, show one brief notice, then remain quietly armed.
    if(!wasWaiting&&active)this.buttonReceipt('waiting','Waiting for Clip','Still armed; reconnects automatically.',3500);
    else if(!this.buttonReceiptUntil)this.buttonIdle();
  }
  triggerReturnSync(){
    if(this.native?.universalButtonPaste!==true)return;
    const now=this.clock();
    if(this.lastActivateSyncAt&&now-this.lastActivateSyncAt<10000)return;
    this.lastActivateSyncAt=now;
    this.post('/api/pinespeak/sync',{}).catch(()=>{});
  }
  buttonAvailable(){
    const returning=this.buttonWatchState==='waiting';this.buttonWatchState='armed';
    if(returning){
      this.trace('clip_returned',{pending:this.targets.size});
      this.triggerReturnSync();
      if(this.state==='waiting'){
        this.buttonReceiptUntil=0;this.reason='';this.copied=false;
        if(this.buttonActive){this.state=this.buttonRecording?'listening':'transcribing';this.progress=this.buttonRecording?
          'Recording on Clip; pause or press its button again to transcribe':'Syncing and transcribing your recording';}
        else this.buttonIdle();
      }
    }
  }
  terminalButtonError(error){
    const code=Number(error?.status||error?.statusCode||error?.response?.status);
    return error?.terminal===true||(code>=400&&code<500&&![408,429].includes(code))||
      /^(?:HTTP\s+)?(?:400|401|403|404|409|410|422)\b/i.test(String(error?.message||''));
  }
  loseButtonLease(turn,reason=''){
    if(turn!==this.epoch||!this.enabled||this.mode!=='button')return;
    const active=this.buttonActive,lease=this.lease,watching=reason==='watch',transferred=reason==='transferred';++this.epoch;this.native.cancel?.();
    this.enabled=false;this.lease=null;this.buttonActive=false;this.buttonRecording=false;this.targets.clear();
    this.cancel(this.timer);this.timer=null;this.cancel(this.heartbeatTimer);this.heartbeatTimer=null;
    this.state=transferred||watching?'disabled':'unavailable';this.progress='';
    if(transferred){this.isServerRecipient=false;this.userWasIdle=true;this.transferredAwayAt=this.clock();}
    this.reason=watching?'The pendant is in watch mode. liveSpeak comes back when it ends.':transferred?'Live Link moved to another computer. Move the mouse or type here to bring it back.':'Live Link connection lost. Saved recordings remain in History; enable again to link this computer.';
    if(active&&!transferred&&!watching)this.buttonReceipt('unavailable','',this.reason,4500);
    this.trace('lease_closed',{reason:watching?'watch':transferred?'transferred':'connection_lost'});this.emit();if(this.historyWakeEnabled&&!this.historyWakeClosed)this.queueHistoryWake(250);if(lease&&!transferred)this.post(BUTTON_BASE+'/'+lease+'/stop',{keep_wanted:true}).catch(()=>{});
  }
  queueButtonHeartbeat(turn){
    this.cancel(this.heartbeatTimer);
    this.heartbeatTimer=this.schedule(()=>{
      this.heartbeatTimer=null;
      if(turn!==this.epoch||!this.enabled||this.mode!=='button')return;
      // Renew independently of UIA, event HTTP, insertion and ASR delays. The
      // repeating watchdog still expires a lease if a renewal itself hangs.
      this.renewButtonLease(turn).catch(()=>{});
      if(turn===this.epoch&&this.enabled)this.queueButtonHeartbeat(turn);
    },1000);
  }
  async renewButtonLease(turn){
    if(turn!==this.epoch||!this.enabled||this.mode!=='button')return;
    if(this.clock()>=this.leaseExpiresAt){this.loseButtonLease(turn);return;}
    if(this.clock()<this.heartbeatAt||this.heartbeatBusyTurn===turn)return;
    const lease=this.lease;this.heartbeatBusyTurn=turn;
    try{
      const result=await this.post(BUTTON_BASE+'/'+lease+'/heartbeat',{});
      if(turn!==this.epoch||!this.enabled||lease!==this.lease)return;
      if(result?.closed||['closed','error','expired'].includes(result?.state))return this.loseButtonLease(turn,result?.reason);
      this.leaseExpiresAt=this.clock()+15000;this.heartbeatAt=this.clock()+5000;
    }catch(error){
      if(turn===this.epoch&&this.enabled){
        if(this.terminalButtonError(error)||this.clock()>=this.leaseExpiresAt)this.loseButtonLease(turn);
        else this.heartbeatAt=this.clock()+1000;
      }
    }finally{if(this.heartbeatBusyTurn===turn)this.heartbeatBusyTurn=null;}
  }
  recoveryProof(body,eventId,serverTime){
    const finite=value=>typeof value==='number'&&Number.isFinite(value);
    if(!finite(serverTime))return null;
    if(body?.continuity_capture){
      const proof=body.continuity_capture;
      if(body.observed_capture||!proof||typeof proof!=='object'||Array.isArray(proof)||body.clipboard_only!==true||
        proof.clipboard_only!==true||!['observed_start','inventory_delta'].includes(proof.basis))return null;
      const {claimed_at:claimed,completed_at:completed,order_event_id:order,expires_at:expires}=proof;
      if(![claimed,completed,expires].every(finite)||!Number.isSafeInteger(order)||order<=0||order>=eventId||
        claimed<0||completed<claimed||completed>serverTime||expires<=serverTime||expires>serverTime+600)return null;
      return {order,kind:proof.basis};
    }
    const proof=body?.observed_capture;
    if(!proof||typeof proof!=='object'||Array.isArray(proof))return null;
    const {started_at:started,stopped_at:stopped,start_event_id:order,expires_at:expires}=proof;
    if(![started,stopped,expires].every(finite)||!Number.isSafeInteger(order)||order<=0||order>=eventId||
      started<0||stopped<started||stopped>serverTime||expires<=serverTime||expires>serverTime+600)return null;
    return {order,kind:'observed_capture'};
  }
  async drainButtonTranscripts(turn){
    // Sort by observed start-event order, including recovered capture proofs.
    // A failed earlier recording releases later completed transcripts.
    this.targets=new Map([...this.targets].sort((a,b)=>(a[1].order||0)-(b[1].order||0)));
    for(const [sid,saved]of this.targets){
      if(turn!==this.epoch||!this.enabled)return;
      if(!saved.complete&&!saved.failed)break;
      this.targets.delete(sid);this.buttonActive=this.targets.size>0;
      this.buttonRecording=[...this.targets.values()].some(item=>item.recording);
      if(saved.failed){this.buttonReceipt('error','','This recording could not finish processing. Check its saved entry in PineSpeak.',4500);continue;}
      if(saved.command){this.copied=false;this.trace('command',{start_event_id:saved.order});this.buttonReceipt('finished',saved.toRadio?'Sent to the radio':saved.toDocument?'Added to your document':'Command heard',saved.toRadio?saved.command+'. It is kept under Commands.':saved.toDocument?'Casual speak is on.':saved.command+'. PineNote shows the answer.',4500);continue;}
      const original=saved.text,baseText=plainText(original);
      this.projects=projectsIn(original);
      const text=this.native?.universalButtonPaste===true?(formatDialogue(original)||baseText):baseText;
      if(!hasWords(text)){
        this.copied=false;this.trace('no_words',{chars:original.length,start_event_id:saved.order});
        this.buttonReceipt('finished','No words detected','Recording saved in History. Try again.');continue;
      }
      let deliveryTarget=(saved.target&&this.clock()-saved.seenAt<1500)?saved.target:null;
      let targetApp=saved.targetApp||null;
      let probeMs=0,pasteMs=0;
      if(!deliveryTarget&&this.native?.universalButtonPaste===true&&typeof this.native.paste==='function'&&
        this.nativeReady&&!this.uiBlocked&&!saved.recovered&&text.length<=10000){
        const tProbe=this.clock();
        const liveProbe=await this.native.probe({paste:true}).catch(()=>null);
        probeMs=Math.max(0,this.clock()-tProbe);
        if(turn!==this.epoch||!this.enabled)return;
        if(liveProbe?.ok&&liveProbe.editable&&typeof liveProbe.target==='string'&&liveProbe.target){
          deliveryTarget=liveProbe.target;
          if(typeof liveProbe.app==='string'&&liveProbe.app)targetApp=liveProbe.app.slice(0,120);
        }
      }
      const reportDelivery=mode=>{
        if(this.native?.universalButtonPaste!==true)return;
        const offsetMs=Number.isFinite(saved.clockOffsetMs)?saved.clockOffsetMs:0;
        const deliveredAt=(this.clock()+offsetMs)/1000;
        this.post('/api/pinespeak/profiler/delivery',{
          session_id:sid,
          client_received_at:Number.isFinite(saved.receivedAtServer)?saved.receivedAtServer:deliveredAt,
          delivered_at:deliveredAt,
          probe_ms:Math.round(probeMs*10)/10,
          paste_ms:Math.round(pasteMs*10)/10,
          delivery_mode:mode,
          client_name:'PineBox@'+os.hostname(),
          target_app:targetApp||undefined
        }).catch(()=>{});
      };
      if(!deliveryTarget||this.uiBlocked||text.length>10000){this.copyButtonTranscript(original,saved.order,saved.recovered?'recovered_capture':'missing_target');reportDelivery('clipboard');continue;}
      // On real Windows desktop, atomic Ctrl+V paste (~15ms) is ~70x faster than char-by-char SendInput (~1,044ms).
      const usePaste=(deliveryTarget.startsWith('hwnd:')||this.native?.universalButtonPaste===true)&&typeof this.native.paste==='function';
      const tPaste=this.clock();
      const result=await (usePaste?this.native.paste(deliveryTarget,text+' '):this.native.insert(deliveryTarget,text+' ')).catch(()=>({ok:false}));
      pasteMs=Math.max(0,this.clock()-tPaste);
      if(turn!==this.epoch||!this.enabled)return;
      if(result?.ok){this.inserted++;this.copied=false;this.trace('inserted',{chars:original.length,start_event_id:saved.order,has_target:true});this.buttonReceipt('delivered','Words inserted on this computer');reportDelivery('inserted');}
      else {this.copyButtonTranscript(original,saved.order,'insertion_unconfirmed');reportDelivery('clipboard_fallback');}
    }
  }
  copyButtonTranscript(text,order=0,reason='missing_target'){
    // Only a local start pin or this lease's atomic physical-capture proof reaches here.
    // Preserve the exact saved transcript, including whitespace, on clipboard fallback.
    this.copied=false;
    if(order>0&&order<this.lastCopiedButtonOrder){
      this.trace('copy_preserved_newer',{chars:text.length,start_event_id:order,reason:'older_capture'});
      this.buttonReceipt('finished','Earlier recording saved','Newer words kept. Open History for this clip.',4500);
      return;
    }
    try{
      if(typeof this.clipboard?.writeText!=='function'||text.length>2000000)throw Error('Clipboard unavailable.');
      this.clipboard.writeText(text);this.copied=true;this.lastCopiedButtonOrder=Math.max(this.lastCopiedButtonOrder,order||0);
      this.trace('copied',{chars:text.length,start_event_id:order,reason,recovered:reason==='recovered_capture'});
      this.buttonReceipt('copied','Copied to this computer','Paste your words into any text field.');
    }catch{
      // Keep a bounded exact copy for explicit recovery; never retry an uncertain write.
      if(text.length<=2000000)this.held=[{text,at:this.clock()}];
      this.trace('copy_failed',{chars:text.length,start_event_id:order,reason:'clipboard_unconfirmed'});
      this.buttonReceipt('error','Transcript ready for review','Clipboard copying could not be confirmed. Open History or use Copy held words.',4500);
    }
  }
  observeButtonFocus(focus){
    const at=this.clock(),previous=this.buttonFocus;
    this.buttonFocus=focus?{...focus,since:previous&&previous.target===focus.target&&at-previous.at<1500?previous.since:at,at}:null;
    for(const saved of this.targets.values()){
      if(!focus||saved.target!==focus.target||at-saved.seenAt>=1500)saved.target=null;
      else saved.seenAt=at;
    }
  }
  queueHistoryWake(delay=250){
    this.cancel(this.historyWakeTimer);this.historyWakeTimer=null;
    if(this.historyWakeClosed||!this.historyWakeEnabled)return;
    this.historyWakeTimer=this.schedule(()=>{this.historyWakeTimer=null;this.pollHistoryWake().catch(()=>{});},delay);
    this.historyWakeTimer?.unref?.();
  }
  closeHistoryWake(){
    this.historyWakeClosed=true;++this.historyWakeSerial;
    this.cancel(this.historyWakeTimer);this.historyWakeTimer=null;
    this.stopPresenceWatch();
  }
  startPresenceWatch(delay=3000){
    this.cancel(this.presenceTimer);this.presenceTimer=null;
    if(this.presenceClosed||this.historyWakeClosed||typeof this.getIdleSeconds!=='function')return;
    this.presenceTimer=this.schedule(()=>{this.presenceTimer=null;this.checkPresence().catch(()=>{});},delay);
    this.presenceTimer?.unref?.();
  }
  stopPresenceWatch(){
    this.presenceClosed=true;
    this.cancel(this.presenceTimer);this.presenceTimer=null;
  }
  async checkPresence(){
    if(this.presenceClosed||this.historyWakeClosed||typeof this.getIdleSeconds!=='function')return;
    try{
      const raw=this.getIdleSeconds();
      const idle=typeof raw==='number'&&Number.isFinite(raw)&&raw>=0?raw:null;
      if(idle===null)return;
      if(idle>=2){this.userWasIdle=true;return;}
      if(idle<=1&&!this.enabled&&!this.finishing&&this.state!=='starting'&&!this.claimBusy){
        const now=this.clock();
        if(this.transferredAwayAt&&(idle>0||now-this.transferredAwayAt<3000))return;
        if((this.isServerRecipient!==true||this.userWasIdle||this.state==='unavailable')&&(!this.lastClaimAt||now-this.lastClaimAt>=2000)){
          await this.claimDesktop();
        }
      }
    }finally{
      if(!this.presenceClosed&&!this.historyWakeClosed)this.startPresenceWatch(300);
    }
  }
  async claimDesktop(){
    if(this.historyWakeClosed||this.claimBusy)return null;
    const now=this.clock();
    if(this.lastClaimAt&&now-this.lastClaimAt<1000)return null;
    this.claimBusy=true;
    try{
      const result=await this.post(BUTTON_BASE+'/claim',{client_instance:this.clientInstance});
      this.lastClaimAt=this.clock();
      if(result?.claimed!==true)return result;
      this.isServerRecipient=true;this.userWasIdle=false;this.transferredAwayAt=0;
      if(!this.historyWakeEnabled){
        this.historyWakeEnabled=true;
        if(typeof this.rememberHistory==='function')try{this.rememberHistory();}catch{}
      }
      if(!this.enabled&&!this.finishing&&this.state!=='starting'){
        if(result.take_over===true||this.state==='unavailable'){
          await this.setEnabled(true).catch(()=>{});
          this.triggerReturnSync();
        }else{
          this.pollHistoryWake().catch(()=>{});
        }
      }
      return result;
    }catch{return null;}
    finally{this.claimBusy=false;}
  }
  async activateOnThisComputer(){
    if(this.historyWakeClosed||this.activateBusy)return this.status();
    this.activateBusy=true;
    try{
      try{
        const claim=await this.post(BUTTON_BASE+'/claim',{client_instance:this.clientInstance});
        this.lastClaimAt=this.clock();
        if(claim?.claimed===true&&!this.historyWakeEnabled){
          this.historyWakeEnabled=true;
          if(typeof this.rememberHistory==='function')try{this.rememberHistory();}catch{}
        }
      }catch{}
      if(!this.enabled&&!this.finishing&&this.state!=='starting'){
        try{await this.setEnabled(true);}catch{}
      }
      const now=this.clock();
      if(!this.lastActivateSyncAt||now-this.lastActivateSyncAt>=8000){
        this.lastActivateSyncAt=now;
        this.post('/api/pinespeak/sync',{}).catch(()=>{});
      }
      return this.status();
    }finally{this.activateBusy=false;}
  }
  async pollHistoryWake(){
    if(this.historyWakeClosed||!this.historyWakeEnabled||this.historyWakeBusy)return;
    this.historyWakeBusy=true;let delay=250;
    const serial=this.historyWakeSerial,turn=this.epoch,requestedAt=this.clock();
    const current=()=>!this.historyWakeClosed&&serial===this.historyWakeSerial&&turn===this.epoch&&
      !this.enabled&&!this.finishing&&this.state!=='starting';
    try{
      if(!current()){delay=500;return;}
      const result=await this.post(BUTTON_BASE+'/history-wake/poll',{client_instance:this.clientInstance,observer_instance:this.observerInstance});
      if(!current())return;
      if(result&&typeof result.recipient==='boolean')this.isServerRecipient=result.recipient;
      if(result?.recipient===true&&result?.live_link_wanted===true&&result?.clip_connected===true){
        await this.setEnabled(true).catch(()=>{});
        this.triggerReturnSync();
        return;
      }
      if(result?.recipient!==true||result.state!=='ready'||!Array.isArray(result.events))return;
      for(const event of result.events.slice(0,20)){
        if(!current())break;
        if(event?.event==='history.requested')this.openRequestedHistory(event.payload,undefined,result.server_time,requestedAt,current,'last_recipient_gesture');
      }
    }catch{delay=5000;} // The passive UI wake never changes capture state or shows an error popup.
    finally{this.historyWakeBusy=false;if(!this.historyWakeClosed)this.queueHistoryWake(delay);}
  }
  requestHistory(body,eventId,serverTime,requestedAt,turn){
    const current=()=>turn===this.epoch&&this.enabled&&this.mode==='button';
    if(current())this.openRequestedHistory(body,eventId,serverTime,requestedAt,current,'device_double_tap');
  }
  openRequestedHistory(body,eventId,serverTime,requestedAt,current,reason){
    if(!current()||!body||typeof body!=='object')return;
    const requested=body.requested_at,gesture=body.gesture_id;
    const elapsed=(this.clock()-requestedAt)/1000,age=serverTime-requested;
    if(body.source!=='device_double_tap'||typeof requested!=='number'||!Number.isFinite(requested)||requested<0||
      typeof serverTime!=='number'||!Number.isFinite(serverTime)||!Number.isFinite(age)||age<0||elapsed<0||age+elapsed>5||
      typeof gesture!=='string'||!/^[a-f0-9]{32}:[1-9][0-9]{0,19}$/.test(gesture)){
      this.trace('history_ignored',{event_id:eventId,reason:'invalid_or_stale_gesture'});return;
    }
    const debounceSec=this.native?.universalButtonPaste===true?0.75:0.05;
    if(this.historyGestures.has(gesture)||Math.abs(requested-this.lastHistoryGestureAt)<debounceSec){this.trace('history_ignored',{event_id:eventId,reason:'duplicate_gesture'});return;}
    this.lastHistoryGestureAt=requested;
    this.historyGestures.add(gesture);while(this.historyGestures.size>256)this.historyGestures.delete(this.historyGestures.values().next().value);
    try{
      const result=typeof this.onHistory==='function'?this.onHistory(this.lastFieldPoint?{...this.lastFieldPoint}:null,current):null;
      if(result?.open!==true&&result?.toggled!==true){this.trace('history_ignored',{event_id:eventId,reason:'popup_unavailable'});return;}
      this.trace(result?.toggled&&!result?.open?'history_dismissed':'history_requested',{event_id:eventId,reason});
    }catch{this.trace('history_ignored',{event_id:eventId,reason:'popup_unavailable'});}
  }
  async tickButton(turn){
    if(turn!==this.epoch||!this.enabled||this.busyTurn===turn)return;
    this.busyTurn=turn;this.eventLongPoll=false;
    try{
      this.renewButtonLease(turn).catch(()=>{});
      if(turn!==this.epoch||!this.enabled)return;
      const fastIdle=this.native?.universalButtonPaste===true&&this.targets.size===0&&!this.buttonActive;
      const before=fastIdle?null:await this.probeFocus();
      if(turn!==this.epoch||!this.enabled)return;
      if(!fastIdle)this.observeButtonFocus(before);
      let requestedAt=this.clock();
      // While idle, let the server hold the request and answer the moment the
      // button is tapped. Receipts and recordings keep the short-poll cadence.
      const hold=fastIdle&&this.eventWaitSeconds>0&&!this.buttonReceiptUntil;
      const events=await this.get(BUTTON_BASE+'/'+this.lease+'/events?after='+this.cursor+(hold?'&wait='+this.eventWaitSeconds:''));
      if(turn!==this.epoch||!this.enabled)return;
      if(hold&&events.long_poll===true){
        this.eventLongPoll=true;
        // Time held by the server is not transport delay or gesture age.
        const held=Number(events.held_seconds)*1000;
        if(Number.isFinite(held)&&held>0)requestedAt=Math.min(this.clock(),requestedAt+held);
      }
      if(events.closed||events.state==='closed'||(events.items||[]).some(event=>event.event==='error'))throw Object.assign(Error('Physical-button link closed.'),{terminal:true,reason:events.reason});
      this.buttonPollFailedAt=null;
      const serverTime=Number(events.server_time),items=events.items||[],pause=events.pause;
      // The pause Spark is timing. The bubble shows it as a ring that runs out.
      const left=Number(pause?.remaining)*1000,total=Number(pause?.seconds)*1000;
      this.pause=pause&&Number.isFinite(left)&&total>0&&total<=10000&&left>=0&&left<=total?{key:String(pause.session_id)+':'+pause.since,sid:String(pause.session_id),until:this.clock()+left,total}:null;
      const needsAfterFocus=this.targets.size>0||items.some(event=>Number(event.id)>this.cursor&&event.event==='recording.started');
      const after=needsAfterFocus?await this.probeFocus():before;
      if(turn!==this.epoch||!this.enabled)return;
      if(needsAfterFocus)this.observeButtonFocus(after);
      const stable=before&&after&&before.target===after.target&&this.clock()-requestedAt<1500;
      // A reconnect/reset drops unfinished targets before delivery. Only explicit
      // retained metadata survives; every old field pin is revoked.
      if(events.state==='waiting'){if(events.reason==='disconnected')this.watchConnection(false);}
      const resetIndex=items.findLastIndex(event=>Number(event.id)>this.cursor&&event.event==='watch.reset');
      if(resetIndex>=0||events.state==='waiting'){
        // Stop proof can arrive before the reset on a separate event page.
        // Apply it only to pins already owned by this client, then prune using
        // the explicit retained IDs. Never create a pin from historical starts.
        const proof=resetIndex>=0?items.slice(0,resetIndex):items;
        for(const event of proof)if(Number(event.id)>this.cursor&&event.event==='recording.stopped'){
          const saved=this.targets.get(String(event.payload?.segment_id||event.payload?.session_id||''));
          if(saved)saved.recording=false;
        }
        this.clearButtonRouting(resetIndex>=0?items[resetIndex].payload?.retained_segments:events.retained_segments);
      }
      if(['armed','ready','processing','recording'].includes(events.state)){this.buttonAvailable();this.watchConnection(true);}
      for(let index=0;index<items.length;index++){
        const event=items[index],id=Number(event.id);
        if(!Number.isSafeInteger(id)||id<=this.cursor)continue;this.cursor=id;
        const body=event.payload||{},sid=String(body.segment_id||body.session_id||'');
        if(event.event==='history.warning')this.historyWarning='This transcription could not be saved to History. Copy the current text to keep it.';
        if(index<=resetIndex)continue;
        if(events.state==='waiting'&&!['transcript.final','capture.pending','watch.notice','history.requested'].includes(event.event)&&!(this.targets.has(sid)&&['recording.failed','processing','transcript.processing'].includes(event.event)))continue;
        if(event.event==='history.requested'){
          this.requestHistory(body,id,serverTime,requestedAt,turn);
        }else if(event.event==='watch.notice'&&body.reason==='history_only_ambiguous_batch'){
          this.buttonReceipt('finished','Recordings ready in History','Choose an entry to copy.',4500);
          this.trace('history_only',{event_id:id,reason:'ambiguous_offline_batch'});
        }else if(event.event==='watch.notice'&&body.reason==='history_only_capacity'){
          this.buttonReceipt('finished','More recordings in History','This clip remains available in History.',4500);
          this.trace('history_only',{event_id:id,reason:'pending_capacity'});
        }else if(event.event==='state'){
          if(body.state==='waiting')this.clearButtonRouting(body.retained_segments||(resetIndex>=0?items[resetIndex].payload?.retained_segments:events.retained_segments));
          else if(['armed','ready','processing','recording'].includes(body.state))this.buttonAvailable();
        }else if(event.event==='recording.started'&&sid&&!this.targets.has(sid)&&!this.seen.has(sid)){
          if(this.uiBlocked&&this.blockers.has('activity-history')&&typeof this.onRecordingStarted==='function'){
            try{this.onRecordingStarted();}catch{}
          }
          let focusAfter=after;
          if(!focusAfter&&!this.uiBlocked&&this.native?.universalButtonPaste===true){
            focusAfter=await this.probeFocus();
            if(turn!==this.epoch||!this.enabled)return;
            if(focusAfter)this.observeButtonFocus(focusAfter);
          }
          const started=Number(body.started_at),age=(serverTime-started)*1000;
          const strictPin=stable&&this.buttonFocus&&Number.isFinite(age)&&age>=0&&age<3000&&
            this.buttonFocus.since<=requestedAt-age-(this.clock()-requestedAt)&&!this.uiBlocked;
          const universalPin=!strictPin&&this.native?.universalButtonPaste===true&&!!focusAfter?.target&&!this.uiBlocked&&Number.isFinite(age)&&age>=0&&age<3000;
          const pin=strictPin||universalPin;
          this.targets.set(sid,{target:pin?focusAfter.target:null,targetApp:pin&&typeof focusAfter.app==='string'?focusAfter.app.slice(0,120):null,at:this.clock(),seenAt:this.clock(),recording:true,order:id});
          this.captureGeneration++;
          this.trace('recording_observed',{event_id:id,has_target:!!pin});
          while(this.targets.size>128)this.targets.delete(this.targets.keys().next().value);
          this.buttonActive=true;this.buttonRecording=true;this.buttonReceiptUntil=0;this.copied=false;this.state='listening';
          this.progress='Recording on Clip; pause or press its button again to transcribe';this.reason='';
          if(pin)this.onTarget(focusAfter.point);
          else this.reason='The transcript will be copied to this computer when ready.';
        }else if(event.event==='capture.pending'){
          const order=body.order_event_id,claimed=body.claimed_at;
          if(this.seen.has(sid))continue;
          if(!/^[0-9]{14}$/.test(sid)||body.session_id!==sid||body.clipboard_only!==true||
            !['observed_start','inventory_delta'].includes(body.basis)||!Number.isSafeInteger(order)||order<=0||order>id||
            typeof claimed!=='number'||!Number.isFinite(claimed)||claimed<0||!Number.isFinite(serverTime)||claimed>serverTime||
            (body.recording!==undefined&&typeof body.recording!=='boolean')||(body.recording===true&&body.basis!=='observed_start')){
            this.trace('pending_ignored',{event_id:id,reason:'invalid_continuity_claim'});continue;
          }
          let saved=this.targets.get(sid);
          if(saved&&saved.order!==order){this.trace('pending_ignored',{event_id:id,reason:'capture_order_changed'});continue;}
          if(!saved){if(this.targets.size>=128){this.trace('pending_ignored',{event_id:id,reason:'pending_limit'});continue;}saved={target:null,at:this.clock(),seenAt:this.clock(),recording:false,order};this.targets.set(sid,saved);}
          saved.target=null;saved.recording=body.recording===true;saved.recovered=true;saved.continuityBasis=body.basis;
          this.buttonActive=true;this.buttonRecording=[...this.targets.values()].some(item=>item.recording);
          if(this.buttonWatchState!=='waiting'){
            this.state=this.buttonRecording?'listening':'transcribing';this.progress=this.buttonRecording?
              'Recording on Clip; pause or press its button again to transcribe':'Syncing and transcribing your recording';this.reason='';
          }
          this.trace('capture_pending',{event_id:id,start_event_id:order,recovered:true,has_target:false,reason:body.basis});
        }else if(['recording.stopped','transcript.processing','processing'].includes(event.event)&&this.targets.has(sid)){
          this.targets.get(sid).recording=false;
          this.buttonRecording=[...this.targets.values()].some(saved=>saved.recording);
          this.buttonActive=true;this.state=this.buttonRecording?'listening':'transcribing';this.progress='Syncing and transcribing your recording';
        }else if(event.event==='transcript.final'&&sid){
          this.trace('final_received',{event_id:id,chars:typeof body.text==='string'?body.text.length:0,has_target:this.targets.has(sid)});
          if(this.seen.has(sid)){this.trace('final_ignored',{event_id:id,reason:'duplicate'});continue;}
          let saved=this.targets.get(sid);
          if(saved?.continuityBasis){
            const proof=this.recoveryProof(body,id,serverTime);
            if(!proof||proof.kind!==saved.continuityBasis||proof.order!==saved.order){
              saved.failed=true;this.trace('final_ignored',{event_id:id,reason:'invalid_continuity_proof'});continue;
            }
          }
          if(!saved){
            const proof=this.recoveryProof(body,id,serverTime);
            if(!proof||!/^[0-9]{14}$/.test(sid)||body.session_id!==sid){
              this.trace('final_ignored',{event_id:id,reason:'missing_start_proof'});continue;
            }
            // The owned lease supplies bounded observed or continuity evidence.
            // Recovery can restore text, never a focused-field pin.
            saved={target:null,at:this.clock(),seenAt:this.clock(),recording:false,order:proof.order,recovered:true};
            this.targets.set(sid,saved);this.buttonActive=true;
            this.trace('capture_recovered',{event_id:id,start_event_id:proof.order,recovered:true,has_target:false,reason:proof.kind});
          }
          if(body.clipboard_only===true||body.continuity_capture){saved.target=null;saved.recovered=true;}
          this.seen.add(sid);while(this.seen.size>1000)this.seen.delete(this.seen.values().next().value);
          saved.recording=false;const original=typeof body.text==='string'?body.text:'';
          const buffered=[...this.targets.values()].reduce((size,item)=>size+(item.text?.length||0),0);
          if(original.length>2000000||buffered+original.length>8000000)saved.failed=true;
          else{
            saved.complete=true;saved.text=original;
            if(typeof body.command?.name==='string'){saved.command=body.command.name.slice(0,80);saved.toRadio=['radio','djs','manager','callin'].includes(body.command.target);saved.toDocument=body.command.target==='document';}
            const nowMs=this.clock();
            saved.clockOffsetMs=Number.isFinite(serverTime)?(serverTime*1000-nowMs):0;
            saved.receivedAtServer=(nowMs+saved.clockOffsetMs)/1000;
          }
          this.buttonRecording=[...this.targets.values()].some(item=>item.recording);
        }else if(event.event==='recording.failed'&&this.targets.has(sid)){
          const saved=this.targets.get(sid);saved.recording=false;saved.failed=true;
          this.buttonRecording=[...this.targets.values()].some(item=>item.recording);
        }
      }
      if(this.state==='reconnecting'){
        if(this.buttonActive){this.state=this.buttonRecording?'listening':'transcribing';this.progress=this.buttonRecording?
          'Recording on Clip; pause or press its button again to transcribe':'Syncing and transcribing your recording';this.reason='';}
        else this.buttonIdle();
      }
      await this.drainButtonTranscripts(turn);
      if(turn!==this.epoch||!this.enabled)return;
      this.cursor=Math.max(this.cursor,Number(events.next_cursor)||0);
      this.expireButtonReceipt();
      if(!this.buttonActive&&!this.buttonReceiptUntil)this.buttonIdle();
      this.emit();
    }catch(error){
      if(turn===this.epoch&&this.enabled){
        if(this.buttonPollFailedAt===null)this.buttonPollFailedAt=this.clock();
        if(this.terminalButtonError(error)||this.clock()>=this.leaseExpiresAt||this.clock()-this.buttonPollFailedAt>=45000)this.loseButtonLease(turn,error?.reason);
        else{
          // A short transport failure is retried against the same lease/cursor.
          // Insertion pins become invalid if stable focus cannot be reverified.
          if(this.buttonActive){this.state='reconnecting';this.progress='Reconnecting to finish your recording';}
          this.trace('transport_retry',{http_status:Number(error?.status||error?.statusCode),reason:'temporary_transport'});this.emit();
        }
      }
    }finally{if(this.busyTurn===turn)this.busyTurn=null;if(turn===this.epoch&&this.enabled)this.queueTick(turn);}
  }
  hold(text,reason){
    this.held=this.held.filter(item=>this.clock()-item.at<30000);
    while(this.held.length&&this.held.reduce((n,item)=>n+item.text.length,0)+text.length>10000)this.held.shift();
    this.held.push({text,at:this.clock()});this.state='waiting_for_text_field';this.reason=reason+(this.focusReason?' '+this.focusReason:'');
  }
  async tick(turn=this.epoch){
    if(this.mode==='button')return this.tickButton(turn);
    if(turn!==this.epoch||!this.enabled||this.busyTurn===turn)return;
    this.busyTurn=turn;
    try {
      if(this.clock()>=this.heartbeatAt&&!this.finishing){await this.post(BASE+'/'+this.lease+'/heartbeat',{});this.heartbeatAt=this.clock()+5000;}
      if(turn!==this.epoch||!this.enabled)return;
      if(this.mode==='clipboard'&&!this.finishing&&this.clock()-this.startedAt>=30000)await this.finishQuick();
      if(turn!==this.epoch||!this.enabled)return;
      const beforeFocus=this.mode==='live'?await this.probeFocus():null;
      if(turn!==this.epoch||!this.enabled)return;
      const requestedAt=this.clock();
      const events=await this.get(BASE+'/'+this.lease+'/events?after='+this.cursor);
      if(turn!==this.epoch||!this.enabled)return;
      let eventFocus=beforeFocus;
      if(this.mode==='live'&&(events.items||[]).some(event=>event.event==='segment.started'))eventFocus=await this.probeFocus();
      if(turn!==this.epoch||!this.enabled)return;
      const stableFocus=beforeFocus&&eventFocus&&this.lastFocus&&beforeFocus.target===eventFocus.target&&
        this.lastFocus.target===eventFocus.target&&requestedAt-this.lastFocus.at<1500&&this.clock()-requestedAt<1500;
      this.lastFocus=eventFocus;
      if(this.mode==='live')for(const saved of this.targets.values()){
        if(!eventFocus||saved.target!==eventFocus.target)saved.target=null;
      }
      if(!this.finishing&&this.state==='delivered'&&this.clock()>=this.deliveredUntil){this.state='listening';this.progress='Speak into the Clip with the target text field focused';}
      this.showFocusState(eventFocus);
      if(['finishing','closed','error'].includes(events.state))this.finishing=true;
      if(['error','unavailable','disconnected','expired'].includes(events.state))this.errorSeen=true;
      for(const event of events.items||[]){
        const eventId=Number(event.id);if(!Number.isSafeInteger(eventId)||eventId<=this.cursor)continue;
        this.cursor=eventId;
        const body=event.payload||{},sid=String(body.segment_id||'');
        if(event.event==='history.warning')this.historyWarning='This transcription could not be saved to History. Copy the current text to keep it.';
        if(event.event==='state'){
          const phase=String(body.state||'');
          if(['transcribing','processing','finishing'].includes(phase)){
            this.state='transcribing';this.progress='Transcribing your words';
          }else if(phase==='listening'&&!this.finishing&&this.state!=='waiting_for_text_field'){
            this.state='listening';this.progress=this.mode==='clipboard'?'Listening; pause to copy':'Speak into the Clip with the target text field focused';
          }
        }
        if(event.event==='segment.processing'){this.state='transcribing';this.progress='Transcribing your words';}
        if(event.event==='segment.skipped'){this.targets.delete(sid);}
        if(event.event==='error'){this.errorSeen=true;this.reason='Clip capture ended before it could finish.';}
        if(event.event==='segment.started'&&this.mode==='live'){
          if(!this.finishing){this.state='listening';this.progress='Listening to your words';this.showFocusState(eventFocus);}let target=null;
          if(!this.uiBlocked&&stableFocus){target=eventFocus.target;this.onTarget(eventFocus.point);}
          if(turn!==this.epoch)return;
          this.targets.set(sid,{target,at:this.clock()});
          while(this.targets.size>128)this.targets.delete(this.targets.keys().next().value);
        }
        if(event.event==='segment.final'&&!this.seen.has(sid)){
          this.seen.add(sid);while(this.seen.size>1000)this.seen.delete(this.seen.values().next().value);
          const baseText=plainText(body.text);
          const text=this.native?.universalButtonPaste===true?(formatDialogue(body.text)||baseText):baseText;
          if(!hasWords(text)){this.noWordsDetected=true;this.targets.delete(sid);this.trace('no_words',{chars:text.length});continue;}
          this.noteProjects(text);
          if(text.length>10000){this.errorSeen=true;this.reason='A phrase exceeded the safe text limit.';continue;}
          if(this.mode==='clipboard'){if(this.parts.reduce((n,v)=>n+v.length,0)+text.length>100000){this.errorSeen=true;this.reason='Capture exceeded the clipboard text limit.';continue;}this.parts.push(text);this.state='transcribing';this.progress='Preparing clipboard text';}
          else if(!this.errorSeen){
            const target=this.targets.get(sid);this.targets.delete(sid);
            const srvTime=Number(events.server_time);
            const nowMs=this.clock();
            const offsetMs=Number.isFinite(srvTime)?(srvTime*1000-nowMs):0;
            const recvSrv=(nowMs+offsetMs)/1000;
            let probeMs=0,pasteMs=0;
            let liveApp=typeof target?.app==='string'?target.app:'';
            let liveTarget=target&&target.target&&!this.uiBlocked&&this.clock()-target.at<=30000?target.target:null;
            if(!liveTarget&&this.native?.universalButtonPaste===true&&typeof this.native.paste==='function'&&!this.uiBlocked){
              const tP=this.clock();
              const liveProbe=await this.native.probe({paste:true}).catch(()=>null);
              probeMs=Math.max(0,this.clock()-tP);
              if(turn!==this.epoch)return;
              if(liveProbe?.ok&&liveProbe.editable&&typeof liveProbe.target==='string'&&liveProbe.target){liveTarget=liveProbe.target;liveApp=typeof liveProbe.app==='string'?liveProbe.app:'';}
            }
            if(!liveTarget||this.uiBlocked){this.hold(text,'A phrase was held because its original text field is unavailable. Held words expire after 30 seconds.');continue;}
            const usePaste=(liveTarget.startsWith('hwnd:')||this.native?.universalButtonPaste===true)&&typeof this.native.paste==='function';
            const tIns=this.clock();
            const inserted=await (usePaste?this.native.paste(liveTarget,text+' '):this.native.insert(liveTarget,text+' ')).catch(()=>({ok:false,reason:'Native insertion was uncertain; this phrase will not be retried.'}));
            pasteMs=Math.max(0,this.clock()-tIns);
            if(turn!==this.epoch)return;
            if(this.native?.universalButtonPaste===true&&sid){
              this.post('/api/pinespeak/profiler/delivery',{
                session_id:sid,client_received_at:recvSrv,delivered_at:(this.clock()+offsetMs)/1000,
                probe_ms:Math.round(probeMs*10)/10,paste_ms:Math.round(pasteMs*10)/10,
                delivery_mode:inserted.ok?'rtc_inserted':'rtc_held',client_name:'PineBox-RTC@'+os.hostname(),target_app:liveApp.slice(0,120)||undefined
              }).catch(()=>{});
            }
            if(inserted.ok){this.inserted++;this.state='delivered';this.deliveredUntil=this.clock()+1800;this.progress='Words inserted';this.reason='';}
            else this.hold(text,inserted.reason||'Focus changed; this phrase was held.');
          }else{
            this.targets.delete(sid);
            this.hold(text,'Partial capture held for review; automatic insertion was not confirmed.');
          }
        }
      }
      this.cursor=Math.max(this.cursor,Number(events.next_cursor)||0);
      if(events.closed){
        const mode=this.mode;this.enabled=false;this.finishing=false;this.lease=null;this.cancel(this.timer);this.timer=null;
        if(mode==='clipboard'&&events.state==='closed'&&!this.errorSeen&&this.parts.length){
          const text=this.parts.join(' ').trim();this.clipboard.writeText(text);this.copied=true;this.state='copied';this.progress='Copied to this computer';this.reason='';
        }else if(mode==='live'&&events.state==='closed'&&!this.errorSeen){
          if(this.held.length){this.state='waiting_for_text_field';this.progress='Words held for review';this.reason='Capture finished. Use Copy held words in the microphone menu; the original field was unavailable.';}
          else if(this.inserted){this.state='delivered';this.progress='Words inserted';this.reason='Capture finished.';}
          else{this.state='finished';this.progress=this.noWordsDetected?'No words detected':'';
            this.reason=this.noWordsDetected?'Recording saved in History. Try again.':'No speech captured.';}
        }else{
          if(mode==='clipboard'&&this.parts.length)this.hold(this.parts.join(' ').slice(0,10000),'Partial capture held for review; clipboard unchanged.');
          this.state=this.errorSeen?'unavailable':'finished';this.progress=!this.errorSeen&&this.noWordsDetected?'No words detected':'';
          this.reason=this.errorSeen?(this.reason||'Clip disconnected; enable again when it returns.'):
            this.noWordsDetected?'Recording saved in History. Try again.':'No speech captured; clipboard unchanged.';
        }
        this.targets.clear();this.parts=[];this.mode=mode;this.emit();return;
      }
      if(this.finishing){
        this.state=this.errorSeen?'unavailable':'transcribing';
        this.progress=this.errorSeen?'':'Finishing transcription';
      }
      this.emit();
    }catch(error){
      if(turn===this.epoch){const lease=this.lease;this.enabled=false;this.finishing=false;this.lease=null;this.state='unavailable';this.reason='PineSpeak connection lost. Capture stopped; enable again to resume.';this.progress='';this.targets.clear();if(this.mode==='clipboard'&&this.parts.length)this.hold(this.parts.join(' ').slice(0,10000),'Partial capture held for review; clipboard unchanged.');this.parts=[];this.state='unavailable';this.emit();if(lease)this.post(BASE+'/'+lease+'/stop',{}).catch(()=>{});}
    }finally{if(this.busyTurn===turn)this.busyTurn=null;if(turn===this.epoch&&this.enabled)this.queueTick(turn);}
  }
}

// The Nabu speaker works without the Clip, so its steps are shown over whatever
// the bubble says about Live Link, and give way again when they are done.
const NABU_STEPS={
  mode_dictation:['ready','Dictation mode on','Press the Nabu button and speak',3500],
  mode_assistant:['finished','Assistant mode on','Nabu answers instead of typing',3000],
  listening:['listening','Listening on Nabu','Press again or pause to insert',75000],
  transcribing:['transcribing','Transcribing','Turning your words into text',25000],
  inserting:['transcribing','Inserting text','Typing into the focused text box',10000],
  inserted:['delivered','Text inserted','Ready for the next dictation',2500],
  clipboard:['copied','Copied to clipboard','No text box was focused; press Ctrl+V',5000],
  command:['finished','Command heard','PineNote shows the answer',4000],
  empty:['finished','Nothing heard','Press the Nabu button to try again',2500],
  failed:['error','Could not insert yet','Your words are kept and will be in history',6000]
};
function listenToPineLink(url,onEvent,{retryMs=2000,setTimer=setTimeout}={}){
  let closed=false,request=null,timer=null;
  function connect(){
    if(closed)return;
    let done=false;
    const again=()=>{if(done||closed)return;done=true;try{request?.destroy();}catch{}timer=setTimer(connect,retryMs);timer?.unref?.();};
    // PineLink sends a keepalive every 15 s, so a longer silence is a dead link.
    request=http.get(url,{headers:{Accept:'text/event-stream'},timeout:40000},res=>{
      if(res.statusCode!==200){res.resume();again();return;}
      let buffer='';res.setEncoding('utf8');
      res.on('data',chunk=>{
        buffer+=chunk;if(buffer.length>1048576){again();return;}
        let end;
        while((end=buffer.indexOf('\n\n'))>=0){
          const block=buffer.slice(0,end);buffer=buffer.slice(end+2);
          const name=/^event: (.*)$/m.exec(block)?.[1],data=/^data: (.*)$/m.exec(block)?.[1];
          if(!name||!data)continue;
          try{onEvent(name,JSON.parse(data));}catch{}
        }
      });
      res.on('end',again);res.on('close',again);res.on('error',again);
    });
    request.on('timeout',again);request.on('error',again);
  }
  connect();
  return ()=>{closed=true;clearTimeout(timer);try{request?.destroy();}catch{}};
}
function createWidget(options){
  // Electron's screen export may be a lazy native-module getter. Do not even
  // read it, subscribe to it, or construct BrowserWindow until app is ready.
  const {BrowserWindow,app,ipcMain,getStatus,onStop,onDismiss=()=>{},getHistory,onSyncHistory,getTags,saveTags,tagHistory,correctWord,copyText,copyHistory,deleteHistory,getHistoryAudio,openHistoryFolder,openNotebook,insertHistory,onEnableLiveLink,onHistoryOpen=()=>{},
    schedule=setTimeout,cancel=clearTimeout,prewarm=false,onWindowReady=()=>{},onDismissNotice=()=>{},captureMute=null,
    html=path.join(__dirname,'pinespeak-activity.html'),
    preload=path.join(__dirname,'pinespeak-activity-preload.cjs')}=options;
  let screen=null,ready=false,destroyed=false,pendingPoint=null;
  let win=null,timer=null,lastState=null,point=null,visible=false,historyOpen=false,historyPoint=null,historyEpoch=0;
  let windowShown=false,searchFocused=false,lastBounds=null;
  let playing=null,playingTimer=null,person=null;
  let nabu=null,nabuTimer=null,nabuHidden=false,menuOpen=false,menuTimer=null;
  let historyReads=0,copyBusy=false,insertBusy=false,historyInsertAbort=null,historyEnableAbort=null,enableBusy=false,dismissed=false,dismissedGeneration=null,historyGuard=null;
  const own=event=>{
    if(!win||win.isDestroyed()||event.sender!==win.webContents||!event.senderFrame||
       event.senderFrame!==win.webContents.mainFrame)
      throw Error('This control belongs to the PineSpeak activity window.');
  };
  // A hidden, loaded spare window plus the newest page let a hardware tap show
  // transcripts without waiting for a renderer launch (0.2 to 5+ seconds on a
  // busy PC) or a network request. The spare is built while its predecessor is
  // showing, because every dismissal destroys the visible window.
  // The page lives only in memory and every open still refreshes it.
  const HISTORY_PAGE=30,WARM_REFRESH_MS=20000;
  const loadedWindows=new WeakSet(),usable=item=>!!item&&!item.isDestroyed()&&loadedWindows.has(item);
  let spare=null,retired=null,retireTimer=null,warmTimer=null,pageTimer=null,historyPage=null,pageSerial=0,pageBusy=false;
  function queueWarm(delay=60){
    if(!prewarm||destroyed||spare||warmTimer)return;
    warmTimer=schedule(()=>{warmTimer=null;if(!destroyed&&ready&&!spare)spare=build();},delay);warmTimer?.unref?.();
  }
  // A dismissed window normally dies at once so it can never linger on screen.
  // Only while its replacement is still loading, keep it hidden for a quick re-tap.
  function dropRetired(){
    cancel(retireTimer);retireTimer=null;
    const old=retired;retired=null;
    if(old)try{if(!old.isDestroyed())old.destroy();}catch{}
  }
  function notifySpare(){if(spare&&!spare.isDestroyed())spare.webContents.send('pinespeak:activity-history-state',{...historyState(),open:false});}
  function queuePage(delay=WARM_REFRESH_MS){
    if(!prewarm||destroyed)return;
    cancel(pageTimer);pageTimer=schedule(()=>{pageTimer=null;refreshPage().catch(()=>{});},delay);pageTimer?.unref?.();
  }
  function keepPage(result){
    if(!prewarm||destroyed)return;
    ++pageSerial;historyPage=result;notifySpare();
  }
  function dropPage(){if(prewarm){++pageSerial;historyPage=null;queuePage(400);}}
  async function refreshPage(){
    if(!prewarm||destroyed||pageBusy||typeof getHistory!=='function')return;
    // An open panel already refreshes itself and feeds this page.
    if(historyOpen){queuePage();return;}
    const serial=pageSerial;pageBusy=true;
    try{const result=await getHistory({limit:HISTORY_PAGE,offset:0,q:''});if(serial===pageSerial)keepPage(result);}
    catch{}finally{pageBusy=false;if(!pageTimer)queuePage();}
  }
  function historyState(){return historyPage?{open:historyOpen,page:historyPage}:{open:historyOpen};}
  function notifyHistory(){if(win&&!win.isDestroyed())win.webContents.send('pinespeak:activity-history-state',historyState());}
  function setHistory(value,guard=null,useCursor=false){
    if(destroyed||value&&typeof guard==='function'&&!guard())return {open:false};
    if(value){dismissed=false;dismissedGeneration=null;}
    if(value===historyOpen)return historyState();
    historyOpen=value;historyGuard=value?guard:null;++historyEpoch;historyInsertAbort?.abort();historyEnableAbort?.abort();cancel(timer);timer=null;
    const cursorPt=ready&&typeof screen?.getCursorScreenPoint==='function'?screen.getCursorScreenPoint():null;
    historyPoint=value?((useCursor&&cursorPt)||point||cursorPt):null;
    onHistoryOpen(value);notifyHistory();
    update(lastState||getStatus());
    if(value)showWindow(true);
    return historyState();
  }
  function hideWindow(){
    if(menuOpen){menuOpen=false;cancel(menuTimer);menuTimer=null;try{if(win&&!win.isDestroyed())win.webContents.send('pinespeak:activity-menu',false);}catch{}}
    windowShown=false;searchFocused=false;lastBounds=null;
    if(!win||win.isDestroyed())return;
    const target=win;
    try{target.setFocusable?.(false);}catch{}
    try{target.setIgnoreMouseEvents?.(true);}catch{}
    try{target.setOpacity?.(0);}catch{}
    try{target.setAlwaysOnTop(false);}catch{}
    target.hide();
    if(typeof target.getNativeWindowHandle==='function'||typeof target.webContents?.getOSProcessId==='function'||typeof target.webContents?.getProcessId==='function'){
      win=null;
      if(prewarm&&usable(target)&&!usable(spare)){
        dropRetired();retired=target;retireTimer=schedule(dropRetired,10000);retireTimer?.unref?.();
      }else setImmediate(()=>{try{if(!target.isDestroyed())target.destroy();}catch{}});
      queueWarm();
    }
  }
  function showWindow(force=false){
    if(!win||win.isDestroyed())return;
    if(!force&&windowShown&&win.isVisible?.()!==false)return;
    windowShown=true;queueWarm(400);
    try{win.setIgnoreMouseEvents?.(false);}catch{}
    try{win.setOpacity?.(1);}catch{}
    // Float over normal app windows, while newer capture/annotation tools can cover us.
    try{win.setAlwaysOnTop(true,'floating');}catch{}
    win.showInactive();
    try{win.moveTop?.();}catch{}
  }
  function dismissHistory(){
    if(destroyed)return {open:false,dismissed:true};
    const state=getStatus();
    // A window dismissal is not capture cancellation. Keep the current lease
    // and silence/status polling, but suppress receipts from this same capture.
    dismissed=true;dismissedGeneration=Number.isSafeInteger(state.capture_generation)?state.capture_generation:null;
    if(historyOpen)setHistory(false);
    else {++historyEpoch;historyInsertAbort?.abort();historyEnableAbort?.abort();}
    cancel(timer);timer=null;visible=false;
    hideWindow();
    return {open:false,dismissed:true};
  }
  // The spare may read status while loading; every action still requires win.
  ipcMain.handle('pinespeak:activity-status',event=>{
    if(!(spare&&!spare.isDestroyed()&&event.sender===spare.webContents&&event.senderFrame&&event.senderFrame===spare.webContents.mainFrame))own(event);
    return shown(getStatus());
  });
  // Right-click menu of the bubble. It is drawn above the bubble inside this
  // never-focused window: a native menu would take focus from the text box.
  function setMenu(open){
    cancel(menuTimer);menuTimer=null;
    if(open){menuTimer=schedule(()=>setMenu(false),8000);menuTimer?.unref?.();}
    if(menuOpen===open||destroyed)return;
    menuOpen=open;
    if(win&&!win.isDestroyed())win.webContents.send('pinespeak:activity-menu',open);
    update(lastState||getStatus());
  }
  ipcMain.handle('pinespeak:activity-menu',(event,open)=>{own(event);setMenu(open===true);return {open:menuOpen};});
  ipcMain.handle('pinespeak:activity-capture-mute',async(event,value)=>{
    own(event);
    const microphone=value&&typeof value==='object'&&Object.keys(value).length===1&&(typeof value.microphone==='boolean'||typeof value.sound_name==='boolean');
    if(value!==undefined&&typeof value!=='boolean'&&!microphone)throw Error('Choose on or off.');
    if(typeof captureMute!=='function')throw Error('Needs PineLink on this computer.');
    const result=await captureMute(value);
    return {enabled:result?.enabled===true,supported:result?.supported===true,...(typeof result?.microphone==='boolean'?{microphone:result.microphone}:{}),...(typeof result?.sound_name==='boolean'?{sound_name:result.sound_name}:{})};
  });
  ipcMain.handle('pinespeak:activity-history-open',event=>{own(event);return setHistory(true);});
  ipcMain.handle('pinespeak:activity-history-close',event=>{own(event);return setHistory(false);});
  ipcMain.handle('pinespeak:activity-history-dismiss',event=>{own(event);return dismissHistory();});
  ipcMain.handle('pinespeak:activity-search-focus',(event,active)=>{
    own(event);
    if(!win||win.isDestroyed())return {focused:false};
    const want=active===true&&historyOpen;
    if(want===searchFocused)return {focused:searchFocused};
    searchFocused=want;
    if(want){
      try{win.setFocusable?.(true);win.focus?.();}catch{}
      return {focused:true};
    }
    try{if(win.isFocused?.())win.blur?.();win.setFocusable?.(false);}catch{}
    return {focused:false};
  });
  ipcMain.handle('pinespeak:activity-enable-live-link',async event=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(enableBusy)throw Error('Live Link is already being enabled.');
    if(typeof onEnableLiveLink!=='function')throw Error('Live Link is unavailable on this computer.');
    const epoch=historyEpoch,abort=new AbortController();historyEnableAbort=abort;enableBusy=true;
    // Enabling is explicit: retain the visible panel when the passive wake's
    // disabled-mode guard becomes obsolete. It still owns its action epoch.
    historyGuard=null;
    const current=()=>{own(event);if(abort.signal.aborted||!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed before enabling Live Link.');};
    try{const result=await onEnableLiveLink(current,abort.signal);current();return result;}
    finally{enableBusy=false;if(historyEnableAbort===abort)historyEnableAbort=null;}
  });
  ipcMain.handle('pinespeak:activity-history-list',async(event,value)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(historyReads>=2)throw Error('History is still loading.');
    const options=value===undefined?{}:value;
    if(!options||typeof options!=='object'||Array.isArray(options))throw Error('Choose valid history pagination.');
    const limit=options.limit===undefined?30:options.limit,offset=options.offset===undefined?0:options.offset,q=options.q===undefined?'':options.q;
    if(!Number.isSafeInteger(limit)||limit<1||limit>50||!Number.isSafeInteger(offset)||offset<0||offset>1000000||
       typeof q!=='string'||q.length>200)throw Error('Choose valid history pagination.');
    if(typeof getHistory!=='function')throw Error('Transcript history is unavailable.');
    const epoch=historyEpoch;historyReads++;
    try{
      const result=await getHistory({limit,offset,q});
      own(event);
      if(!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed.');
      if(limit===HISTORY_PAGE&&offset===0&&!q)keepPage(result);
      return result;
    }finally{historyReads--;}
  });
  ipcMain.handle('pinespeak:activity-history-sync',async event=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof onSyncHistory!=='function')throw Error('Sync is unavailable.');
    const epoch=historyEpoch;
    const result=await onSyncHistory();
    own(event);
    if(!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed.');
    return result;
  });
  ipcMain.handle('pinespeak:activity-tags-get',async event=>{
    own(event);
    if(typeof getTags!=='function')return {tags:[]};
    return await getTags();
  });
  ipcMain.handle('pinespeak:activity-tags-save',async(event,tags)=>{
    own(event);
    if(!Array.isArray(tags)||tags.length>60)throw Error('Invalid tag list.');
    if(typeof saveTags!=='function')return {tags:[]};
    return await saveTags(tags);
  });
  ipcMain.handle('pinespeak:activity-history-tag',async(event,payload)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    const id=payload?.id,tags=payload?.tags,addToRules=payload?.addToRules!==false;
    if(typeof id!=='string'||!/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(id))throw Error('Choose a saved transcript.');
    if(!Array.isArray(tags)||tags.length>60)throw Error('Invalid tag list.');
    if(typeof tagHistory!=='function')throw Error('Tagging entries is unavailable.');
    try{return await tagHistory(id,tags,addToRules);}finally{dropPage();}
  });
  ipcMain.handle('pinespeak:activity-correct-word',async(event,payload)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    const wrong=typeof payload?.wrong==='string'?payload.wrong.trim():'';
    const right=typeof payload?.right==='string'?payload.right.trim():'';
    const historyId=typeof payload?.history_id==='string'&&payload.history_id?payload.history_id:null;
    const updateHistory=payload?.update_history!==false;
    if(!wrong||!right||wrong.length>80||right.length>80)throw Error('Enter both the original and corrected spelling.');
    if(historyId&&!/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(historyId))throw Error('Invalid history entry.');
    if(typeof correctWord!=='function')throw Error('Word correction is unavailable.');
    try{return await correctWord({wrong,right,history_id:historyId,update_history:updateHistory});}finally{dropPage();}
  });
  ipcMain.handle('pinespeak:activity-history-copy-text',(event,text)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof text!=='string'||!text.trim()||text.length>2000000)throw Error('Nothing to copy.');
    if(typeof copyText!=='function')throw Error('Clipboard is unavailable.');
    return copyText(text);
  });
  ipcMain.handle('pinespeak:activity-history-copy',async(event,id)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof id!=='string'||!/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(id))throw Error('Choose a saved transcript.');
    if(copyBusy)throw Error('A transcript is already being copied.');
    if(insertBusy)throw Error('A transcript is already being inserted.');
    if(typeof copyHistory!=='function')throw Error('Transcript copying is unavailable.');
    const epoch=historyEpoch;copyBusy=true;
    const current=()=>{
      own(event);
      if(!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed before copying.');
    };
    try{return await copyHistory(id,current);}
    finally{copyBusy=false;}
  });
  ipcMain.handle('pinespeak:activity-history-delete',async(event,id)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof id!=='string'||!/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(id))throw Error('Choose a saved transcript.');
    if(typeof deleteHistory!=='function')throw Error('Deleting history entries is unavailable.');
    const epoch=historyEpoch;
    let result;try{result=await deleteHistory(id);}finally{dropPage();}
    own(event);
    if(!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed.');
    return result;
  });
  ipcMain.handle('pinespeak:activity-history-audio',async(event,recordingId)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof recordingId!=='string'||!/^[A-Za-z0-9_-]{1,80}$/.test(recordingId))throw Error('Choose a saved recording.');
    if(typeof getHistoryAudio!=='function')throw Error('Audio playback is unavailable.');
    const epoch=historyEpoch;
    const result=await getHistoryAudio(recordingId);
    own(event);
    if(!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed.');
    return result;
  });
  ipcMain.handle('pinespeak:activity-history-folder',async(event,recordingId)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof recordingId!=='string'||!/^[A-Za-z0-9_-]{1,80}$/.test(recordingId))throw Error('Choose a saved recording.');
    if(typeof openHistoryFolder!=='function')throw Error('Opening the recording folder is unavailable.');
    return await openHistoryFolder(recordingId);
  });
  ipcMain.handle('pinespeak:activity-notebook',async event=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof openNotebook!=='function')throw Error('PineNote needs PineLink on this PC.');
    await openNotebook();
    if(historyOpen)setHistory(false);
    return {opened:true};
  });
  ipcMain.handle('pinespeak:activity-history-insert',async(event,id)=>{
    own(event);
    if(!historyOpen)throw Error('Open transcript history first.');
    if(typeof id!=='string'||!/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(id))throw Error('Choose a saved transcript.');
    if(insertBusy||copyBusy)throw Error('A transcript action is already in progress.');
    if(typeof insertHistory!=='function')throw Error('Transcript insertion is unavailable.');
    const epoch=historyEpoch,abort=new AbortController();historyInsertAbort=abort;insertBusy=true;
    const current=()=>{
      own(event);
      if(abort.signal.aborted||!historyOpen||epoch!==historyEpoch)throw Error('Transcript history was closed before insertion.');
    };
    try{
      if(win&&!win.isDestroyed()&&win.isFocused?.()){
        searchFocused=false;
        try{win.blur?.();win.setFocusable?.(false);}catch{}
        await new Promise(resolve=>setTimeout(resolve,40));
      }
      return await insertHistory(id,current,abort.signal);
    }
    finally{insertBusy=false;if(historyInsertAbort===abort)historyInsertAbort=null;}
  });
  ipcMain.handle('pinespeak:activity-stop',event=>{
    own(event);const state=getStatus();
    if(historyOpen){dismissHistory();return getStatus();}
    if(nabu){
      nabuHidden=true;endNabu();
      // A pendant that waits for its words underneath would come straight back: this X is meant for both.
      if(!(state.mode==='button'&&state.state==='transcribing'))return getStatus();
    }
    // Closing this notice must not turn off Live Link.
    if(state.connection_notice===true){onDismissNotice();return getStatus();}
    const finishCapture=state.enabled&&!state.finishing&&state.mode!=='button'&&
      ['listening','delivered'].includes(state.state);
    if(finishCapture){
      // finish() changes state synchronously. Return that state immediately so
      // a second X can cancel even while the server's stop request is pending.
      const pending=onStop();pending?.catch?.(()=>{});
      return getStatus();
    }
    // Cancel held, processing, starting, physical-watch and completed states.
    // Latch the dismissal before callbacks can publish another outcome.
    dismissed=true;dismissedGeneration=Number.isSafeInteger(state.capture_generation)?state.capture_generation:null;
    if(historyOpen)setHistory(false);
    ++historyEpoch;cancel(timer);timer=null;visible=false;
    hideWindow();
    const pending=onDismiss();pending?.catch?.(()=>{});
    return getStatus();
  });
  function position(){
    if(destroyed||!ready||!win||win.isDestroyed())return;
    const location=historyPoint||point||screen.getCursorScreenPoint();
    const display=screen.getDisplayNearestPoint(location),area=display.workArea;
    const marginX=Math.min(12,Math.max(0,Math.floor(area.width/10)));
    const marginY=Math.min(20,Math.max(0,Math.floor(area.height/10)));
    const width=Math.max(1,Math.min(historyOpen?380:300,area.width-marginX*2));
    const height=Math.max(1,Math.min(historyOpen?430:(menuOpen?192:58)+(playing?.named?16:0),area.height-marginY*2));
    const desiredX=(historyOpen&&historyPoint&&Number.isFinite(historyPoint.x)&&typeof win.getNativeWindowHandle==='function')
      ?Math.max(area.x+marginX,Math.min(area.x+area.width-width-marginX,Math.round(historyPoint.x-width/2)))
      :Math.round(area.x+(area.width-width)/2);
    const next={x:desiredX,y:Math.round(area.y+area.height-height-marginY),width,height};
    if(lastBounds&&lastBounds.x===next.x&&lastBounds.y===next.y&&lastBounds.width===next.width&&lastBounds.height===next.height)return;
    lastBounds=next;
    win.setBounds(next,false);
  }
  function releaseHistory(){
    if(!historyOpen)return;
    historyOpen=false;historyGuard=null;historyPoint=null;++historyEpoch;historyInsertAbort?.abort();historyEnableAbort?.abort();onHistoryOpen(false);
  }
  function ensure(){
    if(destroyed||!ready||win&&!win.isDestroyed())return;
    windowShown=false;lastBounds=null;
    // A loaded spare has no later load event, so hand over the current state now.
    if(!usable(spare)&&usable(retired)){win=retired;retired=null;cancel(retireTimer);retireTimer=null;notifyHistory();}
    else if(spare&&!spare.isDestroyed()){win=spare;spare=null;notifyHistory();}
    else {spare=null;win=build();}
  }
  function build(){
    const created=new BrowserWindow({width:300,height:58,show:false,frame:false,transparent:true,
      resizable:false,movable:false,minimizable:false,maximizable:false,closable:true,
      focusable:false,alwaysOnTop:true,skipTaskbar:true,hasShadow:false,
      webPreferences:{preload,contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:false}});
    let loaded=false;
    created.setAlwaysOnTop(true,'floating');
    created.webContents.setWindowOpenHandler(()=>({action:'deny'}));
    created.webContents.on('will-navigate',event=>event.preventDefault());
    created.webContents.on('did-start-navigation',(_event,_url,inPlace,isMainFrame)=>{if(win===created&&loaded&&isMainFrame&&!inPlace&&historyOpen)setHistory(false);});
    created.webContents.on('render-process-gone',()=>{
      if(retired===created){dropRetired();return;}
      if(spare===created){spare=null;if(!created.isDestroyed())created.destroy();return;}
      if(win!==created)return;releaseHistory();cancel(timer);timer=null;visible=false;
      if(!created.isDestroyed()){created.hide();created.destroy();}
    });
    created.webContents.once('did-finish-load',()=>{
      loaded=true;loadedWindows.add(created);teach(created);if(playing)tellPlaying(created);if(person)tellPerson(created);
      if(prewarm&&!created.isDestroyed())try{onWindowReady(created);}catch{}
      if(spare===created){dropRetired();notifySpare();return;}
      if(historyOpen&&historyGuard&&!historyGuard()){releaseHistory();notifyHistory();update(lastState||getStatus());return;}
      if(!destroyed&&ready&&win===created&&visible&&lastState&&!created.isDestroyed()){
        win.webContents.send('pinespeak:activity-state',shown(lastState));notifyHistory();position();showWindow(true);
      }
    });
    created.on('closed',()=>{if(spare===created)spare=null;if(retired===created)retired=null;if(win!==created)return;releaseHistory();cancel(timer);timer=null;visible=false;windowShown=false;searchFocused=false;lastBounds=null;win=null;});
    created.loadFile(html).catch(()=>{if((win===created||spare===created)&&!created.isDestroyed())created.destroy();});
    return created;
  }
  // The window has no network of its own, so icons made in PineNote are handed to it.
  function teach(target){
    if(!target||target.isDestroyed()||!loadedWindows.has(target))return;
    try{Promise.resolve(target.webContents.executeJavaScript?.('setOwnProjects('+JSON.stringify(ownProjects.map(({id,name,icon})=>({id,name,icon})))+')')).catch(()=>{});}catch{}
  }
  // What others hear instead of you, while it sounds. PineLink sends a font along, another one every time.
  function tellPlaying(target){
    if(!target||target.isDestroyed()||!loadedWindows.has(target))return;
    try{Promise.resolve(target.webContents.executeJavaScript?.('setPlaying('+JSON.stringify(playing)+')')).catch(()=>{});}catch{}
  }
  function showPlaying(data){
    if(destroyed)return;
    const title=typeof data?.title==='string'?data.title.slice(0,300):'';
    const font=title&&typeof data.font?.data==='string'&&/^[A-Za-z0-9+/=]+$/.test(data.font.data)?data.font.data:'';
    cancel(playingTimer);playingTimer=null;
    if(!title&&!playing)return;
    playing=title?{title,font,named:data.named!==false}:null;  // an older PineLink always names it
    // PineLink may go away in the middle of a recording.
    if(playing){playingTimer=schedule(()=>showPlaying(null),900000);playingTimer?.unref?.();}
    tellPlaying(win);tellPlaying(spare);position();
  }
  // Who the words are typed to, when a chat with one person is in front.
  function tellPerson(target){
    if(!target||target.isDestroyed()||!loadedWindows.has(target))return;
    try{Promise.resolve(target.webContents.executeJavaScript?.('setPerson('+JSON.stringify(person)+')')).catch(()=>{});}catch{}
  }
  function showPerson(data){
    if(destroyed)return;
    const name=typeof data?.name==='string'?data.name.trim().slice(0,200):'';
    person=name?{name,app:String(data.app||'').slice(0,60),icon:typeof data.icon==='string'&&/^[A-Za-z0-9+/=]+$/.test(data.icon)?data.icon:''}:null;
    tellPerson(win);tellPerson(spare);
  }
  // How loud it is, in bands from low to high, many times a second.
  function showLevel(data){
    if(destroyed||!playing||!windowShown||!win||win.isDestroyed()||!loadedWindows.has(win))return;
    const bars=Array.isArray(data?.bars)?data.bars.slice(0,32).map(n=>Math.max(0,Math.min(100,Math.round(Number(n)||0)))):[];
    try{Promise.resolve(win.webContents.executeJavaScript?.('setLevel('+JSON.stringify(bars)+')')).catch(()=>{});}catch{}
  }
  function shown(state){
    return nabu?{...nabu,enabled:state?.enabled===true,base_mode:state?.mode,history_warning:state?.history_warning,
      inserted_segments:state?.inserted_segments}:state;
  }
  function endNabu(){
    cancel(nabuTimer);nabuTimer=null;
    if(!nabu)return;
    nabu=null;update(lastState||getStatus());
  }
  function showNabu(phase,text=''){
    const step=Object.hasOwn(NABU_STEPS,phase)?NABU_STEPS[phase]:null;
    if(destroyed||!step)return;
    // Closing the bubble hides the rest of that dictation, not the next one.
    if(phase==='listening'||phase.startsWith('mode_'))nabuHidden=false;
    if(nabuHidden)return;
    if(phase==='inserted'||phase==='clipboard')queuePage(400);
    cancel(nabuTimer);
    const projects=phase==='inserting'?projectsIn(text):['inserted','clipboard'].includes(phase)?nabu?.projects||[]:[];
    nabu={state:step[0],mode:'nabu',progress:step[1],reason:step[2],projects};
    nabuTimer=schedule(endNabu,projects.length?Math.max(step[3],4000):step[3]);
    update(lastState||getStatus());
  }
  function update(state){
    if(destroyed)return;
    if(historyOpen&&historyGuard&&!historyGuard()){releaseHistory();notifyHistory();}
    const generation=Number.isSafeInteger(state.capture_generation)?state.capture_generation:null;
    const newCapture=generation!==null&&dismissedGeneration!==null?generation>dismissedGeneration:
      state.state==='starting'&&lastState?.state!=='starting';
    if(dismissed&&newCapture){dismissed=false;dismissedGeneration=null;}
    // A finished dictation is the entry most likely to be wanted next.
    if(['copied','delivered','finished'].includes(state.state)&&lastState?.state!==state.state)queuePage(400);
    lastState=state;cancel(timer);timer=null;
    const button=state.mode==='button';
    const active=button?state.live_speak_active===true&&state.activity_visible===true&&state.waiting_for_clip!==true:state.enabled||state.state==='starting';
    const outcome=button?state.activity_visible===true:
      ['copied','delivered','finished','error','unavailable','waiting_for_text_field'].includes(state.state);
    // An earlier dismissal hides capture receipts, not a lost pendant.
    visible=historyOpen||menuOpen||nabu!==null||(!dismissed||state.connection_notice===true)&&(active||outcome);
    if(!ready)return;
    if(!visible){hideWindow();return;}
    ensure();if(!win||win.isDestroyed())return;
    position();win.webContents.send('pinespeak:activity-state',shown(state));showWindow();
    if(!nabu&&!active&&!historyOpen&&!menuOpen)timer=schedule(()=>{
      if(historyOpen)return;visible=false;hideWindow();
    },button?Math.max(1,Math.min(5000,Number(state.activity_ttl_ms)||1)):state.queued_chars?30000:5000);
  }
  function target(nativePoint){
    if(destroyed||!nativePoint||!Number.isFinite(nativePoint.x)||!Number.isFinite(nativePoint.y))return;
    pendingPoint={x:Math.round(nativePoint.x),y:Math.round(nativePoint.y)};
    if(!ready)return;
    point=screen.screenToDipPoint?screen.screenToDipPoint(pendingPoint):pendingPoint;position();
  }
  function activate(){
    if(destroyed||ready||typeof app?.isReady==='function'&&!app.isReady())return;
    screen=typeof options.getScreen==='function'?options.getScreen():options.screen;
    if(!screen)return;
    ready=true;
    screen.on?.('display-metrics-changed',position);
    screen.on?.('display-removed',position);
    if(pendingPoint)target(pendingPoint);
    // Readiness may arrive after stop/disarm. Only the latest state may show.
    if(lastState)update(lastState);
    queueWarm(1500);queuePage(1000);
  }
  function destroy(){
    if(destroyed)return;destroyed=true;
    cancel(nabuTimer);nabuTimer=null;nabu=null;cancel(menuTimer);menuTimer=null;menuOpen=false;
    cancel(warmTimer);cancel(pageTimer);warmTimer=pageTimer=null;historyPage=null;
    app?.removeListener?.('ready',activate);
    cancel(timer);timer=null;visible=false;releaseHistory();++historyEpoch;
    if(ready){
      screen.removeListener?.('display-metrics-changed',position);screen.removeListener?.('display-removed',position);
    }
    if(win&&!win.isDestroyed())win.destroy();win=null;
    if(spare&&!spare.isDestroyed())spare.destroy();spare=null;dropRetired();
  }
  if(typeof app?.isReady==='function'&&!app.isReady()){
    if(typeof app.whenReady==='function')Promise.resolve(app.whenReady()).then(activate).catch(()=>{});
    else app.once?.('ready',activate);
  }else activate();
  return {update,target,destroy,showNabu,showPlaying,showLevel,refreshProjects:()=>{teach(win);teach(spare);if(historyOpen)notifyHistory();},inUse:()=>historyOpen||menuOpen||nabu!==null,openHistory:(nativePoint,current)=>{
    if(destroyed||typeof current==='function'&&!current())return {open:false};
    if(nativePoint)target(nativePoint);return setHistory(true,current);
  },toggleHistory:(nativePoint,current)=>{
    if(destroyed||typeof current==='function'&&!current())return {open:false};
    if(historyOpen){dismissHistory();return {open:false,toggled:true};}
    // Always open on the monitor where the user's cursor currently is on multi-monitor setups,
    // rather than an older field target left behind on another display.
    const liveDesktop=Boolean(ready&&typeof screen?.getCursorScreenPoint==='function'&&process.platform==='win32');
    if(!liveDesktop&&nativePoint)target(nativePoint);
    return setHistory(true,current,liveDesktop);
  },closeHistory:()=>setHistory(false),dismissHistory};
}
// PineLink runs from its own folder, so Pine Box carries new versions to it.
// Paths are relative to Pine Box's desktop folder; the installed copy is flat.
const PINELINK_FILES=Object.freeze(['pinelink/pinelink_service.py','pinelink/pinelink_cli.py','pinelink/pinelink.cmd','pinelink/local_ble.py',
  'pinelink/library_backup.py','pinelink/blender_assets.py','pinelink/profiler.html','pinelink/PineLinkTray.cs','pinelink/install-pinelink.ps1','pinelink/pinespeak-window.cjs','pinelink/pinespeak-window-preload.cjs','pinelink/pinespeak-clipboard.cjs','pinelink/pinespeak-widget-preload.cjs','pinelink/pinespeak-widget.html','pinelink/pinespeak-voice.html','pinelink/pinespeak-menu.html',
  'pinespeak-local-asr.py','pinespeak-live-input.cs']);
const PINELINK_NEEDED=Object.freeze(['pinelink/pinelink_service.py','pinelink/pinelink_cli.py','pinelink/PineLinkTray.cs',
  'pinelink/install-pinelink.ps1','pinelink/pinespeak-window.cjs','pinelink/pinespeak-window-preload.cjs','pinelink/pinespeak-clipboard.cjs',
  'pinelink/pinespeak-widget-preload.cjs','pinelink/pinespeak-widget.html','pinespeak-local-asr.py','pinespeak-live-input.cs']);
// The previous install carries its own installer. A working older bundle must
// remain recoverable even when this update introduces new required files.
const PINELINK_RESTORE_NEEDED=Object.freeze(['pinelink/pinelink_service.py','pinelink/pinelink_cli.py',
  'pinelink/install-pinelink.ps1','pinespeak-local-asr.py','pinespeak-live-input.cs']);
class PineLinkUpdater{
  // sources: where Spark's newest parts are: a folder, or a function that brings them. Never this program's own
  // folder: it may be older than what is installed. runInstaller(ps1) replaces the copy and
  // restarts it. isRunning() asks PineLink itself. isBusy() is true during any capture.
  constructor({sources,installDir,workDir,runInstaller,isRunning,isBusy,trace=()=>{},wait=ms=>new Promise(r=>setTimeout(r,ms)),settleMs=3000,healthTries=60}){
    Object.assign(this,{sources,installDir,workDir,runInstaller,isRunning,isBusy,trace,wait,settleMs,healthTries});this.working=false;this.closed=false;
  }
  async read(dir,flat=false){
    const files=new Map();
    for(const name of PINELINK_FILES){
      try{files.set(name,await fs.promises.readFile(path.join(dir,flat?path.basename(name):name)));}
      catch(error){if(error.code!=='ENOENT')throw error;}
    }
    return files;
  }
  version(files){
    const hash=crypto.createHash('sha256');
    for(const [name,data]of files)hash.update(name+'\0'+data.length+'\0').update(data);
    return hash.digest('hex').slice(0,16);
  }
  async newest(){
    for(const from of this.sources){
      try{
        const get=typeof from==='function'?from:()=>this.read(from),files=await get();if(!PINELINK_NEEDED.every(name=>files.get(name)?.length))continue;
        // Spark may be replacing these files right now: take only a set that holds still.
        await this.wait(this.settleMs);
        if(this.version(await get())===this.version(files))return files;
      }catch{}
    }
    return null;
  }
  async stage(name,files){
    const dir=path.join(this.workDir,name);await fs.promises.rm(dir,{recursive:true,force:true});
    for(const [file,data]of files){const to=path.join(dir,file);await fs.promises.mkdir(path.dirname(to),{recursive:true});await fs.promises.writeFile(to,data);}
    return path.join(dir,'pinelink','install-pinelink.ps1');
  }
  async healthy(){
    for(let i=0;i<this.healthTries;i++){if(await this.isRunning().catch(()=>false))return true;await this.wait(1000);}
    return false;
  }
  async check(){
    if(this.working||this.closed)return 'busy';
    this.working=true;
    try{
      const current=await this.read(this.installDir,true);
      if(!current.has('pinelink/pinelink_service.py'))return 'not_installed';
      const next=await this.newest();if(!next)return 'no_source';
      if([...next].every(([name,data])=>current.get(name)?.equals(data)))return 'current';
      const version=this.version(next),record=path.join(this.workDir,'state.json');let state={};
      try{state=JSON.parse(await fs.promises.readFile(record,'utf8'))||{};}catch{}
      const failures=state.version===version?Number(state.failures)||0:0;
      if(failures>=2)return 'rejected';
      if(this.closed||await this.isBusy())return 'waiting';
      const restore=PINELINK_RESTORE_NEEDED.every(name=>current.get(name)?.length)?await this.stage('previous',current):null;
      const installer=await this.stage('next',next);
      if(this.closed||await this.isBusy())return 'waiting';
      let ok=false;
      try{await this.runInstaller(installer);ok=await this.healthy();}catch{ok=await this.isInstalled(next)&&await this.healthy();}
      if(ok){await fs.promises.writeFile(record,JSON.stringify({version,failures:0,at:Date.now()}));this.trace('pinelink_updated','updated');return 'updated';}
      await fs.promises.writeFile(record,JSON.stringify({version,failures:failures+1,at:Date.now()}));
      if(restore){try{await this.runInstaller(restore);}catch{}}
      const back=await this.healthy();this.trace('pinelink_update_failed',back?'previous_restored':'not_running');return back?'restored':'failed';
    }catch{this.trace('pinelink_update_failed','error');return 'error';}
    finally{this.working=false;}
  }
  async isInstalled(files){const now=await this.read(this.installDir,true).catch(()=>new Map());return [...files].every(([name,data])=>now.get(name)?.equals(data));}
}
function install(options){
  const {ipcMain,getWindow,userData,clipboard,app,BrowserWindow,
    source=path.join(__dirname,'pinespeak-live-input.cs'),native,readSilence,writeSilence}=options;
  const fallbackGet=options.get,fallbackPost=options.post;
  // Route fast-path PineSpeak calls through local PineLink (127.0.0.1:8189 -> direct Spark :8179)
  // when running in the live desktop app so double-tap Clipboard History & Live Link stay ~15ms
  // even when spark-agent (:8096) is saturated with broadcast/LLM work.
  const usePineLinkFastPath=Boolean(options.pineLinkDirect!==false&&app&&typeof app.isReady==='function'&&process.platform==='win32');
  const pineLinkBase=(process.env.PINELINK_URL||'http://127.0.0.1:8189').replace(/\/+$/,'');
  let pineLinkDownUntil=0;
  function pineLinkRequest(method,route,body,timeoutMs){
    return new Promise((resolve,reject)=>{
      const parsed=new URL(pineLinkBase+route);
      const payload=body!==undefined?JSON.stringify(body):null;
      const headers={Accept:'application/json'};
      if(payload!==null){headers['Content-Type']='application/json';headers['Content-Length']=Buffer.byteLength(payload);}
      const req=http.request({hostname:parsed.hostname,port:parsed.port,path:parsed.pathname+parsed.search,method,headers,timeout:timeoutMs},res=>{
        let raw='';res.setEncoding('utf8');
        res.on('data',c=>{if(raw.length<8*1024*1024)raw+=c;});
        res.on('end',()=>{
          let data={};
          try{data=raw?JSON.parse(raw):{};}catch{return reject(Object.assign(Error('Invalid PineLink JSON'),{fallback:true}));}
          if(res.statusCode>=200&&res.statusCode<300)return resolve(data);
          if(res.statusCode===404&&data?.error==='route_not_proxied')return reject(Object.assign(Error('Route not proxied'),{fallback:true}));
          const err=Error(typeof data?.detail==='string'?data.detail:('HTTP '+res.statusCode));
          err.status=res.statusCode;err.httpStatus=res.statusCode;
          reject(err);
        });
      });
      req.on('timeout',()=>{req.destroy(Object.assign(Error('PineLink request timed out'),{fallback:true}));});
      req.on('error',err=>{err.fallback=true;reject(err);});
      if(payload!==null)req.write(payload);
      req.end();
    });
  }
  const canFastPath=route=>usePineLinkFastPath&&typeof route==='string'&&route.startsWith('/api/pinespeak/')&&!route.startsWith('/api/pinespeak/recordings/')&&Date.now()>=pineLinkDownUntil;
  const leaseTransport=new Map();
  const leaseIdFor=route=>{
    const m=typeof route==='string'?route.match(/^\/api\/pinespeak\/(?:button|live)-link\/([A-Za-z0-9_-]{8,80})(?:\/|$)/):null;
    return m?m[1]:null;
  };
  const rememberLease=(id,via)=>{
    if(!id)return;
    leaseTransport.set(id,via);
    while(leaseTransport.size>32)leaseTransport.delete(leaseTransport.keys().next().value);
  };
  const get=async route=>{
    const lid=leaseIdFor(route);
    const pinned=lid?leaseTransport.get(lid):null;
    if(pinned==='pinelink'){
      return await pineLinkRequest('GET',route,undefined,6000);
    }
    if(pinned==='fallback'){
      return await fallbackGet(route);
    }
    if(canFastPath(route)){
      try{return await pineLinkRequest('GET',route,undefined,6000);}
      catch(err){if(err?.fallback){pineLinkDownUntil=Date.now()+4000;}else throw err;}
    }
    return fallbackGet(route);
  };
  const post=async(route,body)=>{
    const lid=leaseIdFor(route);
    const pinned=lid?leaseTransport.get(lid):null;
    const isStart=route==='/api/pinespeak/button-link/start'||route==='/api/pinespeak/live-link/start';
    if(pinned==='pinelink'){
      return await pineLinkRequest('POST',route,body||{},route.includes('/live-link/')?40000:8000);
    }
    if(pinned==='fallback'){
      return await fallbackPost(route,body);
    }
    if(canFastPath(route)){
      try{
        const res=await pineLinkRequest('POST',route,body||{},route.includes('/live-link/')?40000:8000);
        if(isStart&&res?.id)rememberLease(res.id,'pinelink');
        return res;
      }catch(err){if(err?.fallback){pineLinkDownUntil=Date.now()+4000;}else throw err;}
    }
    const res=await fallbackPost(route,body);
    if(isStart&&res?.id)rememberLease(res.id,'fallback');
    return res;
  };
  // Task Scheduler launches Pine Box Below Normal. On a saturated PC that starves
  // the main loop and popup, so a tap could wait seconds for CPU time.
  const raisePriority=pid=>{
    if(!usePineLinkFastPath||!Number.isInteger(pid)||pid<=0)return;
    try{os.setPriority(pid,os.constants.priority.PRIORITY_ABOVE_NORMAL);}catch{}
  };
  raisePriority(process.pid);
  // PineLink mutes the speakers while the Clip records for this PC. It drops
  // the mute 6 s after the last report, so a Pine Box freeze cannot keep it.
  let captureReported=false,captureTimer=null;
  function reportCapture(){
    if(!usePineLinkFastPath)return;
    const recording=controller.enabled&&(controller.mode==='button'
      ?controller.buttonRecording===true&&controller.buttonWatchState!=='waiting'
      :controller.mode==='clipboard'&&controller.state==='listening');
    if(recording===captureReported)return;
    captureReported=recording;clearInterval(captureTimer);captureTimer=null;
    const send=()=>pineLinkRequest('POST','/capture-mute',{recording:captureReported},1500).catch(()=>{});
    send();
    if(recording){captureTimer=setInterval(()=>{reportCapture();if(captureReported)send();},2000);captureTimer.unref?.();}
  }
  let projectCache=null;const clockNow=()=>Date.now();
  let widget=null;const identity=options.identity||desktopIdentity(userData);
  const getIdleSeconds=typeof options.getIdleSeconds==='function'?options.getIdleSeconds:
    (app&&typeof app.isReady==='function'?()=>{
      if(!app.isReady())return null;
      try{const pm=require('electron').powerMonitor;return typeof pm?.getSystemIdleTime==='function'?pm.getSystemIdleTime():null;}catch{return null;}
    }:null);
  const controller=new LiveLink({get,post,clipboard,readSilence,writeSilence,clientInstance:identity.clientInstance,historyWake:identity.remembered,
    rememberHistory:identity.persistent?()=>identity.remember():null,getIdleSeconds,clock:options.clock,schedule:options.schedule,cancel:options.cancel,eventWaitSeconds:usePineLinkFastPath?2:0,connectionNotices:usePineLinkFastPath,diagnostic:options.diagnostic||diagnosticWriter(userData),native:native||makeNative({userData,source}),
    onTarget:point=>widget?.target(point),onHistory:(point,current)=>widget?.toggleHistory(point,current),
    onRecordingStarted:()=>widget?.closeHistory(),
    notify:state=>{const win=getWindow();if(win&&!win.isDestroyed())win.webContents.send('pinespeak:live-state',state);widget?.update(state);reportCapture();}});
  if(BrowserWindow&&(typeof options.getScreen==='function'||'screen' in options))widget=createWidget({BrowserWindow,app,prewarm:usePineLinkFastPath,onDismissNotice:()=>controller.dismissConnectionNotice(),
    captureMute:usePineLinkFastPath?value=>pineLinkRequest('POST','/capture-mute',value===undefined?{}:typeof value==='boolean'?{enabled:value}:value,2500):null,
    onWindowReady:created=>raisePriority(created.webContents.getOSProcessId?.()),
    getScreen:()=>typeof options.getScreen==='function'?options.getScreen():options.screen,
    ipcMain,getStatus:()=>controller.status(),
    onStop:()=>controller.finish(),
    // Closing the bar over a recording puts only that one away; liveSpeak arms again by itself.
    onDismiss:()=>controller.stop('PineSpeak operation stopped.',{keepWanted:controller.mode==='button'&&!['armed','waiting','ready','starting'].includes(controller.state)}),
    onHistoryOpen:value=>controller.setUiBlocked(value,'activity-history'),
    onEnableLiveLink:async(current,signal)=>{
      current();
      if(controller.enabled&&controller.mode==='button')return controller.status();
      const pending=controller.setEnabled(true),turn=controller.epoch;
      const abort=()=>{if(controller.epoch===turn&&controller.mode==='button')controller.stop('Live Link enable cancelled.').catch(()=>{});};
      signal.addEventListener('abort',abort,{once:true});if(signal.aborted)abort();
      try{const result=await pending;current();return result;}
      finally{signal.removeEventListener('abort',abort);}
    },
    getHistory:async({limit,offset,q})=>{
      const page=async(count,from,query)=>{
        const result=await get('/api/pinespeak/history?limit='+count+'&offset='+from+'&q='+encodeURIComponent(query));
        if(!result||!Array.isArray(result.items)||!Number.isSafeInteger(result.total)||result.total<0)
          throw Error('PineSpeak returned an invalid history page.');
        return result;
      };
      // One project can be spelled several ways, which the plain word search cannot match.
      const wanted=/^project:([\p{L}\p{N}]{1,40})$/u.exec(q)?.[1];let result;
      if(wanted){
        const newest=await page(30,0,''),key=JSON.stringify([newest.total,newest.items]);
        if(projectCache?.key!==key||clockNow()-projectCache.at>30000){
          const all=[...newest.items];
          while(all.length<newest.total&&all.length<20000){
            const more=await page(500,all.length,'');if(!more.items.length)break;all.push(...more.items);
          }
          const seen=new Set();
          projectCache={key,at:clockNow(),items:all.filter(item=>item&&!seen.has(item.id)&&seen.add(item.id))};
        }
        const matches=projectCache.items.filter(item=>entryProjects(item).includes(wanted));
        result={items:matches.slice(offset,offset+limit),total:matches.length};
      }else result=await page(limit,offset,q);
      const items=result.items.slice(0,limit).map(item=>{
        if(!item||typeof item.id!=='string'||!/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(item.id))
          throw Error('PineSpeak returned an invalid history entry.');
        return {id:item.id,kind:item.kind==='capture'?'capture':'recording',
          source:['clip','live_link','quick_clipboard','nabu'].includes(item.source)?item.source:'clip',
          title:String(item.title||'Saved transcript').slice(0,300),text:String(item.text||'').slice(0,4000),
          saved_at:typeof item.saved_at==='string'||typeof item.saved_at==='number'?item.saved_at:null,
          recording_id:typeof item.recording_id==='string'?item.recording_id:null,
          capture_id:typeof item.capture_id==='string'?item.capture_id:null,
          projects:entryProjects(item),
          tags:Array.isArray(item.tags)?item.tags.filter(t=>typeof t==='string'&&t.trim()).slice(0,60):[],
          audio_available:item.audio_available===true,transcript_ready:item.transcript_ready===true,
          status:['ready','pending','partial'].includes(item.status)?item.status:(item.transcript_ready?'ready':'pending'),
          completion:item.completion==='partial'?'partial':'complete'};
      });
      return {items,total:result.total,limit,offset};
    },
    onSyncHistory:async()=>{
      let syncQueued=false;
      try{await post('/api/pinespeak/sync',{});syncQueued=true;}catch{}
      let queuedTranscriptions=0;
      try{
        const recent=await get('/api/pinespeak/history?limit=10&offset=0&q=');
        if(recent&&Array.isArray(recent.items)){
          for(const item of recent.items){
            if(item&&item.transcript_ready!==true&&typeof item.recording_id==='string'&&item.recording_id){
              try{await post('/api/pinespeak/jobs/transcribe',{recording_id:item.recording_id,force:false});queuedTranscriptions++;}catch{}
            }
          }
        }
      }catch{}
      return {ok:true,sync_queued:syncQueued,transcriptions_queued:queuedTranscriptions};
    },
    getTags:async()=>{
      const result=await get('/api/pinespeak/tags');
      return {tags:Array.isArray(result?.tags)?result.tags:[]};
    },
    saveTags:async tags=>{
      const result=await post('/api/pinespeak/tags',{tags});
      return {tags:Array.isArray(result?.tags)?result.tags:[]};
    },
    tagHistory:async(id,tags,addToRules=true)=>{
      projectCache=null;
      const result=await post('/api/pinespeak/history/'+encodeURIComponent(id)+'/tags',{tags,add_to_rules:addToRules!==false});
      return {id,tags:Array.isArray(result?.tags)?result.tags:[],saved_tags:Array.isArray(result?.saved_tags)?result.saved_tags:null};
    },
    correctWord:async({wrong,right,history_id,update_history=true})=>{
      projectCache=null;
      return await post('/api/pinespeak/vocabulary/corrections',{
        wrong,right,history_id:history_id||null,update_history:update_history!==false
      });
    },
    copyText:text=>{
      if(!clipboard||typeof clipboard.writeText!=='function')throw Error('The local clipboard is unavailable.');
      clipboard.writeText(text);
      return {copied:true};
    },
    insertHistory:(id,current,signal)=>controller.insertHistory(id,current,signal),
    deleteHistory:async id=>{
      const result=await post('/api/pinespeak/history/'+encodeURIComponent(id)+'/delete',{});
      return {deleted:result?.deleted===true,id};
    },
    getHistoryAudio:async recordingId=>{
      const result=await get('/api/pinespeak/recordings/'+encodeURIComponent(recordingId)+'/content');
      if(!result||typeof result.data!=='string'||!result.data)throw Error('Recording audio is unavailable.');
      return {data:result.data,mime:typeof result.mime==='string'?result.mime:'audio/ogg',
        filename:typeof result.filename==='string'?result.filename:'pinespeak-'+recordingId+'.ogg'};
    },
    // PineLink's tray opens the one Notebook window, or brings it to the front.
    openNotebook:usePineLinkFastPath?()=>pineLinkRequest('POST','/notebook/api/local/open',{},4000):null,
    openHistoryFolder:async recordingId=>{
      const result=await get('/api/pinespeak/recordings/'+encodeURIComponent(recordingId)+'/content');
      if(!result||typeof result.data!=='string'||!result.data)throw Error('Recording audio is unavailable.');
      const rawName=typeof result.filename==='string'&&result.filename?path.basename(result.filename):'pinespeak-'+recordingId+'.ogg';
      const safeName=rawName.replace(/[^A-Za-z0-9._-]/g,'_')||('pinespeak-'+recordingId+'.ogg');
      const baseDir=(typeof app?.getPath==='function'?(()=>{try{return app.getPath('downloads');}catch{return '';}})():'')||userData||require('node:os').tmpdir();
      const dir=path.join(baseDir,'PineSpeak');
      fs.mkdirSync(dir,{recursive:true});
      const filePath=path.join(dir,safeName);
      fs.writeFileSync(filePath,Buffer.from(result.data,'base64'));
      const shell=options.shell||require('electron').shell;
      if(typeof shell?.showItemInFolder==='function')shell.showItemInFolder(filePath);
      else if(typeof shell?.openPath==='function')await shell.openPath(dir);
      return {opened:true,path:filePath};
    },
    copyHistory:async(id,current)=>{
      if(!clipboard||typeof clipboard.writeText!=='function')throw Error('The local clipboard is unavailable.');
      const item=await get('/api/pinespeak/history/'+encodeURIComponent(id));
      current();
      if(!item||item.id!==id||typeof item.text!=='string'||!item.text.trim())
        throw Error('This saved recording has no transcript to copy yet.');
      if(item.text.length>2000000)throw Error('This transcript exceeds the clipboard size limit.');
      const copyOut=controller.native?.universalButtonPaste===true?(formatDialogue(item.text)||item.text.trim()):item.text;
      clipboard.writeText(copyOut);
      controller.reportHistoryUse(id,'history_copied');
      return {copied:true,id};
    }});
  function own(event){const main=getWindow();if(!main||event.sender!==main.webContents||!event.senderFrame||
    event.senderFrame!==main.webContents.mainFrame)throw Error('PineSpeak capture belongs to this desktop.');bind(main);}
  function findHandyParakeet(){
    if(process.platform!=='win32')return false;
    for(const envKey of ['APPDATA','LOCALAPPDATA']){
      const base=process.env[envKey];
      if(!base)continue;
      const modelsDir=path.join(base,'com.pais.handy','models');
      try{
        if(!fs.existsSync(modelsDir))continue;
        for(const entry of fs.readdirSync(modelsDir,{withFileTypes:true})){
          if(entry.isDirectory()&&/parakeet/i.test(entry.name))return true;
        }
      }catch{}
    }
    return false;
  }
  function probePineLinkHttp(urlStr='http://127.0.0.1:8189/health',timeoutMs=900){
    return new Promise(resolve=>{
      let parsed;
      try{parsed=new URL(urlStr);}catch{return resolve(null);}
      const req=http.get({hostname:parsed.hostname,port:parsed.port||80,path:parsed.pathname+parsed.search,timeout:timeoutMs,headers:{Accept:'application/json'}},res=>{
        let raw='';res.setEncoding('utf8');
        res.on('data',c=>{if(raw.length<65536)raw+=c;});
        res.on('end',()=>{try{resolve(res.statusCode===200&&raw?JSON.parse(raw):null);}catch{resolve(null);}});
      });
      req.on('timeout',()=>{req.destroy();resolve(null);});
      req.on('error',()=>resolve(null));
    });
  }
  async function getPineLinkStatus(){
    const url=process.env.PINELINK_URL||'http://127.0.0.1:8189';
    const localInstall=process.env.LOCALAPPDATA?path.join(process.env.LOCALAPPDATA,'PineLink','pinelink_service.py'):'';
    const installed=Boolean(localInstall&&fs.existsSync(localInstall));
    const parakeetFound=findHandyParakeet();
    const health=await probePineLinkHttp(url.replace(/\/+$/,'')+'/health',900);
    const running=Boolean(health&&health.ok===true&&health.service==='pineLink');
    const notebook=running?await probePineLinkHttp(url.replace(/\/+$/,'')+'/notebook/api/local/session',900):null;
    return {
      supported:process.platform==='win32',
      installed,
      running,
      ready:running&&health.ready===true,
      loading:running&&health.loading===true,
      model:running&&health.model?String(health.model):null,
      provider:running&&health.provider?String(health.provider):null,
      parakeet_found:parakeetFound,
      pinebox_connected:running&&health.pinebox_connected===true,
      notebook_linked:running&&notebook?.linked===true,
      notebook_active:running&&notebook?.active_pc===true,
      url
    };
  }
  let pineLinkInstallBusy=false;
  async function installPineLinkService(){
    if(process.platform!=='win32')throw Error('PineLink service installation is only supported on Windows.');
    if(pineLinkInstallBusy||updater?.working)throw Error('PineLink installation is already in progress.');
    const candidates=[
      path.join(__dirname,'pinelink','install-pinelink.ps1'),
      path.join(__dirname,'..','pinelink','windows','install-pinelink.ps1'),
      '\\\\10.89.1.246\\ehm_eckx\\pineSpeak\\pinelink\\windows\\install-pinelink.ps1'
    ];
    const installer=candidates.find(p=>{try{return fs.existsSync(p);}catch{return false;}});
    if(!installer)throw Error('PineLink installer script was not found on this computer.');
    pineLinkInstallBusy=true;
    try{
      // Asks Windows for permission once, to add the service that starts with the computer.
      let service='';
      try{const said=await child('powershell.exe',['-NoProfile','-ExecutionPolicy','Bypass','-File',installer,'-SystemService'],'',600000);service=iconNote(said)+serviceNote(said);}
      catch(error){throw Error(installerProblem(error));}
      const url=(process.env.PINELINK_URL||'http://127.0.0.1:8189').replace(/\/+$/,'');
      for(let i=0;i<24;i++){
        const health=await probePineLinkHttp(url+'/health',900);
        if(health&&health.ok===true&&(health.ready===true||health.loading===false))break;
        await new Promise(r=>setTimeout(r,500));
      }
      if(localAsr&&typeof localAsr.checkNow==='function'){
        try{await localAsr.checkNow();}catch{}
      }
      const st=await getPineLinkStatus();
      return await finishPineLinkInstall(st,service,pineLinkRequest);
    }finally{pineLinkInstallBusy=false;}
  }
  const handlers={
    'pinespeak:live-status':()=>controller.status(),
    'pinespeak:live-activate':()=>controller.activateOnThisComputer(),
    'pinespeak:pinelink-status':()=>getPineLinkStatus(),
    'pinespeak:pinelink-install':()=>installPineLinkService(),
    'pinespeak:livespeak-set-enabled':value=>controller.setLiveSpeakEnabled(value),
    'pinespeak:live-set-enabled':value=>{if(typeof value!=='boolean')throw Error('Choose enabled or disabled.');return controller.setEnabled(value);},
    'pinespeak:live-ui-blocked':value=>controller.setUiBlocked(typeof value==='object'?value?.blocked===true:value===true,typeof value==='object'&&typeof value?.source==='string'?value.source.slice(0,40):'popup'),
    'pinespeak:live-set-silence':value=>controller.setSilence(value),
    'pinespeak:live-pending-text':()=>controller.pendingText(),
    'pinespeak:quick-capture':()=>controller.quick(),
    'pinespeak:quick-cancel':()=>controller.mode==='clipboard'?controller.stop('Quick capture cancelled; clipboard unchanged.'):controller.status()
  };
  for(const [name,handle]of Object.entries(handlers))ipcMain.handle(name,(event,arg)=>{own(event);return handle(arg);});
  const bound=new WeakSet();
  let updateTimer=null,updater=null;
  if(usePineLinkFastPath&&userData&&process.env.LOCALAPPDATA&&process.env.PINE_NO_SELFSYNC!=='1'&&options.pineLinkUpdates!==false){
    updater=new PineLinkUpdater({
      sources:[path.join(process.env.PINE_AGENT_ROOT||'\\\\10.89.1.246\\ehm_eckx\\pinevoice-stack\\spark-agent','desktop'),
        async()=>{const got=await pineLinkRequest('GET','/notebook/api/notebook/parts?whole=true',undefined,20000);return new Map(PINELINK_FILES.filter(name=>got?.data?.[name]).map(name=>[name,Buffer.from(got.data[name],'base64')]));}],
      installDir:path.join(process.env.LOCALAPPDATA,'PineLink'),workDir:path.join(userData,'pinelink-update'),
      runInstaller:file=>child('powershell.exe',['-NoProfile','-NonInteractive','-ExecutionPolicy','Bypass','-File',file],'',600000),
      isRunning:async()=>(await getPineLinkStatus()).running,
      // Never restart PineLink under someone's words, a pending paste or an open list.
      isBusy:()=>pineLinkInstallBusy||controller.buttonRecording||controller.buttonActive||controller.targets.size>0||
        controller.enabled&&controller.mode!=='button'||controller.finishing||widget?.inUse?.()===true,
      trace:(event,reason)=>controller.trace(event,{reason})});
    const next=async delay=>{updateTimer=setTimeout(async()=>{
      const result=await updater.check();if(!updater.closed)next(result==='waiting'?20000:300000);
    },delay);updateTimer.unref?.();};
    next(20000);
  }
  // Products made in PineNote: asked for now and then, and sent only when they changed.
  let ownVersion=0,ownTimer=null,ownStopped=false;
  const learnProjects=async()=>{
    try{const got=await pineLinkRequest('GET','/notebook/api/notebook/products?have='+ownVersion,undefined,20000);
      if(Array.isArray(got?.items)){setOwnProjects(got.items);ownVersion=Number(got.version)||0;projectCache=null;widget?.refreshProjects();}}catch{}
    if(!ownStopped){ownTimer=setTimeout(learnProjects,20000);ownTimer.unref?.();}
  };
  if(usePineLinkFastPath&&widget){ownTimer=setTimeout(learnProjects,2000);ownTimer.unref?.();}
  const stopNabu=usePineLinkFastPath&&widget?listenToPineLink(pineLinkBase+'/events',(name,data)=>{
    if(name==='voice.level')widget.showLevel(data);
    if(name==='voice.playing')widget.showPlaying(data);
    if(name==='voice.person')widget.showPerson(data);
    if(name==='nabu.activity')widget.showNabu(String(data?.phase||''),data?.text);
    // Three taps start with two, which opened History. What the third does replaces it.
    if(name==='notebook.open'||name==='history.close')widget.closeHistory();
  }):null;
  const close=()=>{if(updater)updater.closed=true;clearTimeout(updateTimer);ownStopped=true;clearTimeout(ownTimer);stopNabu?.();localAsr?.stop?.();controller.closeHistoryWake();controller.blockers.clear();controller.uiBlocked=false;controller.stop('Pine Box closed.',{keepWanted:true}).catch(()=>{});widget?.destroy();};
  let localAsr=null;
  if(options.localAsr!==false&&app&&typeof app.isReady==='function'&&fs.existsSync(path.join(__dirname,'pinespeak-local-asr.cjs'))){
    try{
      const {createLocalAsr}=require('./pinespeak-local-asr.cjs');
      localAsr=createLocalAsr({
        post,
        clientInstance:identity.clientInstance,
        isActive:()=>controller.enabled||controller.isServerRecipient===true,
        isBusy:()=>controller.buttonActive===true||controller.state==='transcribing'||controller.state==='listening',
        diagnostic:options.diagnostic||diagnosticWriter(userData),
      });
      localAsr.start(800);
    }catch{}
  }
  function bind(main){
    if(!main||bound.has(main))return;bound.add(main);
    main.once('closed',close);
    main.on?.('focus',()=>{controller.claimDesktop().catch(()=>{});});
    main.webContents.on('render-process-gone',()=>{widget?.closeHistory();controller.blockers.clear();controller.uiBlocked=false;controller.stop('Pine Box renderer stopped.',{keepWanted:true}).catch(()=>{});});
    main.webContents.on('did-start-navigation',(_event,_url,inPlace,isMainFrame)=>{
      if(isMainFrame&&!inPlace){widget?.closeHistory();controller.blockers.clear();controller.uiBlocked=false;controller.stop('Pine Box reloaded; enable again to resume.',{keepWanted:true}).catch(()=>{});}
    });
  }
  app?.once('before-quit',close);
  bind(getWindow());
  controller.destroy=close;controller.queueHistoryWake(2500);
  if(typeof getIdleSeconds==='function'){
    if(typeof app?.isReady==='function'&&!app.isReady()){
      if(typeof app.whenReady==='function')Promise.resolve(app.whenReady()).then(()=>controller.startPresenceWatch(3000)).catch(()=>{});
      else app.once?.('ready',()=>controller.startPresenceWatch(3000));
    }else controller.startPresenceWatch(3000);
  }
  return controller;
}
module.exports={PineLinkUpdater,PINELINK_FILES,PROJECTS,setOwnProjects,projectsIn,entryProjects,install,installerProblem,serviceNote,iconNote,finishPineLinkInstall,listenToPineLink,NABU_STEPS,LiveLink,makeNative,plainText,formatDialogue,createWidget,silenceValue,focusFailure,diagnosticWriter,desktopIdentity};
