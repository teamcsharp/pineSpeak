'use strict';
const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('pinespeakActivity',Object.freeze({
  getStatus:()=>ipcRenderer.invoke('pinespeak:activity-status'),
  stop:()=>ipcRenderer.invoke('pinespeak:activity-stop'),
  enableLiveLink:()=>ipcRenderer.invoke('pinespeak:activity-enable-live-link'),
  openHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-open'),
  closeHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-close'),
  dismissHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-dismiss'),
  listHistory:options=>ipcRenderer.invoke('pinespeak:activity-history-list',options),
  copyHistory:id=>ipcRenderer.invoke('pinespeak:activity-history-copy',id),
  insertHistory:id=>ipcRenderer.invoke('pinespeak:activity-history-insert',id),
  onHistoryState:callback=>{
    if(typeof callback!=='function')throw Error('A history callback is required.');
    const listener=(_event,state)=>callback(state);
    ipcRenderer.on('pinespeak:activity-history-state',listener);
    return ()=>ipcRenderer.removeListener('pinespeak:activity-history-state',listener);
  },
  onState:callback=>{
    if(typeof callback!=='function')throw Error('A status callback is required.');
    const listener=(_event,state)=>callback(state);
    ipcRenderer.on('pinespeak:activity-state',listener);
    return ()=>ipcRenderer.removeListener('pinespeak:activity-state',listener);
  }
}));
