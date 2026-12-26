'use strict';
const {contextBridge,ipcRenderer}=require('electron');
function subscribe(channel,callback){
  if(typeof callback!=='function')return ()=>{};
  const handle=(_event,value)=>callback(value);ipcRenderer.on(channel,handle);
  return ()=>ipcRenderer.removeListener(channel,handle);
}
const api=Object.freeze({
  get:route=>ipcRenderer.invoke('pinespeak:manager-get',route),
  post:(route,body)=>ipcRenderer.invoke('pinespeak:manager-post',route,body),
  copyText:text=>ipcRenderer.invoke('pinespeak:manager-copy',text),
  pinespeakRecordingBytes:id=>ipcRenderer.invoke('pinespeak:recording-bytes',id),
  pinespeakExport:options=>ipcRenderer.invoke('pinespeak:export',options),
  pinespeakManagerReady:()=>ipcRenderer.invoke('pinespeak:manager-ready'),
  pinespeakManagerHide:()=>ipcRenderer.invoke('pinespeak:manager-hide'),
  onPinespeakManagerOpen:callback=>subscribe('pinespeak:manager-opened',callback),
  onPinespeakManagerVisibility:callback=>subscribe('pinespeak:manager-visibility',callback),
  pinespeakConversationDraft:text=>ipcRenderer.invoke('pinespeak:manager-conversation',text),
  pinespeakLiveStatus:()=>ipcRenderer.invoke('pinespeak:manager-live','status'),
  pinespeakLiveSetUiBlocked:()=>ipcRenderer.invoke('pinespeak:manager-live','blocked'),
  pinespeakLiveSetEnabled:value=>ipcRenderer.invoke('pinespeak:manager-live','enabled',value),
  pinespeakLiveSpeakSetEnabled:value=>ipcRenderer.invoke('pinespeak:manager-live','enabled',value),
  pinespeakLiveSetSilence:value=>ipcRenderer.invoke('pinespeak:manager-live','silence',value),
  pinespeakLivePendingText:()=>ipcRenderer.invoke('pinespeak:manager-live','pending'),
  pinespeakQuickCapture:()=>ipcRenderer.invoke('pinespeak:manager-live','quick'),
  pinespeakQuickCancel:()=>ipcRenderer.invoke('pinespeak:manager-live','cancel'),
});
contextBridge.exposeInMainWorld('pineSpeakManager',true);
contextBridge.exposeInMainWorld('pineAPI',api);
contextBridge.exposeInMainWorld('pineDesktop',api);
