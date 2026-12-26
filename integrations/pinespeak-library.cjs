'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const MAX_PLAY = 32*1024*1024, MAX_EXPORT = 512*1024*1024;
function recordingId(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{1,80}$/.test(value)) throw new Error('Invalid recording.');
  return value;
}
function filename(title, id, extension) {
  let name=String(title||'Recording').normalize('NFKC').replace(/[<>:"/\\|?*\x00-\x1f]/g,' ').replace(/\s+/g,' ').replace(/[. ]+$/g,'').trim().slice(0,90);
  if (!name || /^(CON|PRN|AUX|NUL|COM\d|LPT\d)$/i.test(name)) name='Recording';
  return name+'-'+id.slice(-8)+'.'+extension;
}
async function consume(response, limit, write) {
  if (!response.ok) {await response.body?.cancel?.().catch(()=>{});throw new Error('PineSpeak could not load this recording ('+response.status+').');}
  if(response.status!==200 || response.headers.get('content-range')) {
    await response.body?.cancel?.().catch(()=>{});throw new Error('PineSpeak returned an incomplete recording.');
  }
  const kind=String(response.headers.get('content-type')||'').split(';')[0].toLowerCase();
  if (!['audio/ogg','application/ogg','audio/wav','audio/x-wav','audio/mpeg','audio/opus'].includes(kind)) {
    await response.body?.cancel?.().catch(()=>{});throw new Error('PineSpeak returned an invalid audio file.');
  }
  const rawLength=response.headers.get('content-length');
  const declared=rawLength!==null&&/^\d+$/.test(rawLength)?Number(rawLength):null;
  if (declared>limit) {await response.body?.cancel?.().catch(()=>{});throw new Error('Recording is too large for this operation. Use Export audio for a longer recording.');}
  let size=0;
  for await(const chunk of response.body) {
    size+=chunk.length;if(size>limit)throw new Error('Recording exceeds the size limit.');
    await write(Buffer.from(chunk));
  }
  if(declared!==null&&size!==declared)throw new Error('Recording download was incomplete.');
  if(!size)throw new Error('This recording has no audio.');
  return kind;
}
function install({ipcMain,getWindow,get,request,dialog,authorizeManager}) {
  function authorize(event) {
    const win=getWindow();
    if (!win || win.isDestroyed?.() || event.sender!==win.webContents ||
      (event.senderFrame && win.webContents.mainFrame && event.senderFrame!==win.webContents.mainFrame))
      {if(authorizeManager)return authorizeManager(event);
       throw new Error('PineSpeak is only available to the Pine Box window.');}
    return {win,check:()=>{
      if(win!==getWindow()||win.isDestroyed?.()||event.sender!==win.webContents||
          (event.senderFrame&&win.webContents.mainFrame&&event.senderFrame!==win.webContents.mainFrame))
        throw new Error('The Pine Box window was closed.');
    }};
  }
  async function detail(id) {
    const value=await get('/api/pinespeak/entries/'+id);
    const entry=value?.item||value?.entry||value;
    if (!entry || value?.ok===false || entry.trashed || entry.trashed_at || entry.deleted_at) throw new Error('Recording is unavailable. Restore it from Trash first.');
    return entry;
  }
  ipcMain.handle('pinespeak:recording-bytes',async(event,value)=>{
    const owner=authorize(event);const id=recordingId(value);const entry=await detail(id);owner.check();
    const chunks=[];const mime=await consume(await request('/api/pinespeak/recordings/'+id+'/audio'),MAX_PLAY,chunk=>{owner.check();chunks.push(chunk);});
    owner.check();return {data:Buffer.concat(chunks).toString('base64'),mime,filename:filename(entry.title,id,'ogg')};
  });
  let exporting=false;
  ipcMain.handle('pinespeak:export',async(event,options)=>{
    const owner=authorize(event),win=owner.win;
    if(exporting)throw new Error('A PineSpeak export is already open.');
    const id=recordingId(options?.recordingId),format=options?.format;
    if(!['audio','text'].includes(format))throw new Error('Choose an audio or text export.');
    if(options.text!==undefined && (typeof options.text!=='string'||options.text.length>200000))throw new Error('Transcript is too large.');
    exporting=true;let partial=null,handle=null;
    try {
      const entry=await detail(id);owner.check();
      const text=options.text ?? entry.edited_text ?? entry.text ?? entry.machine_text ?? '';
      if(format==='text'&&!String(text).trim())throw new Error('There is no transcript to export yet.');
      const ext=format==='audio'?'ogg':'txt';
      const choice=await dialog.showSaveDialog(win,{title:format==='audio'?'Export PineSpeak recording':'Export PineSpeak transcript',
        defaultPath:filename(entry.title,id,ext),filters:[{name:format==='audio'?'Ogg audio':'Text document',extensions:[ext]}],
        properties:['showOverwriteConfirmation','createDirectory']});
      if(choice.canceled||!choice.filePath)return {saved:false,cancelled:true};
      owner.check();
      partial=path.join(path.dirname(choice.filePath),'.pinespeak-'+randomUUID()+'.partial');
      handle=await fs.open(partial,'wx',0o600);
      if(format==='text')await handle.writeFile(String(text),'utf8');
      else await consume(await request('/api/pinespeak/recordings/'+id+'/audio'),MAX_EXPORT,chunk=>{owner.check();return handle.writeFile(chunk);});
      await handle.sync();await handle.close();handle=null;owner.check();
      await fs.rename(partial,choice.filePath);partial=null;
      return {saved:true,cancelled:false,path:choice.filePath};
    } finally {
      await handle?.close().catch(()=>{});
      if(partial)await fs.unlink(partial).catch(()=>{});
      exporting=false;
    }
  });
}
module.exports={install,filename,consume,MAX_PLAY,MAX_EXPORT};
