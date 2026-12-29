'use strict';
const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('pinespeakActivity',Object.freeze({
  getStatus:()=>ipcRenderer.invoke('pinespeak:activity-status'),
  stop:()=>ipcRenderer.invoke('pinespeak:activity-stop'),
  setMenu:open=>ipcRenderer.invoke('pinespeak:activity-menu',open===true),
  captureMute:value=>ipcRenderer.invoke('pinespeak:activity-capture-mute',value),
  enableLiveLink:()=>ipcRenderer.invoke('pinespeak:activity-enable-live-link'),
  openHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-open'),
  closeHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-close'),
  dismissHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-dismiss'),
  listHistory:options=>ipcRenderer.invoke('pinespeak:activity-history-list',options),
  syncHistory:()=>ipcRenderer.invoke('pinespeak:activity-history-sync'),
  getTags:()=>ipcRenderer.invoke('pinespeak:activity-tags-get'),
  saveTags:tags=>ipcRenderer.invoke('pinespeak:activity-tags-save',tags),
  tagHistory:(id,tags,addToRules=true)=>ipcRenderer.invoke('pinespeak:activity-history-tag',{id,tags,addToRules}),
  correctWord:payload=>ipcRenderer.invoke('pinespeak:activity-correct-word',payload),
  copyText:text=>ipcRenderer.invoke('pinespeak:activity-history-copy-text',text),
  setSearchFocus:active=>ipcRenderer.invoke('pinespeak:activity-search-focus',Boolean(active)),
  copyHistory:id=>ipcRenderer.invoke('pinespeak:activity-history-copy',id),
  deleteHistory:id=>ipcRenderer.invoke('pinespeak:activity-history-delete',id),
  audioHistory:recordingId=>ipcRenderer.invoke('pinespeak:activity-history-audio',recordingId),
  openHistoryFolder:recordingId=>ipcRenderer.invoke('pinespeak:activity-history-folder',recordingId),
  openNotebook:()=>ipcRenderer.invoke('pinespeak:activity-notebook'),
  insertHistory:id=>ipcRenderer.invoke('pinespeak:activity-history-insert',id),
  onHistoryState:callback=>{
    if(typeof callback!=='function')throw Error('A history callback is required.');
    const listener=(_event,state)=>callback(state);
    ipcRenderer.on('pinespeak:activity-history-state',listener);
    return ()=>ipcRenderer.removeListener('pinespeak:activity-history-state',listener);
  },
  onMenu:callback=>{
    if(typeof callback!=='function')throw Error('A menu callback is required.');
    const listener=(_event,open)=>callback(open===true);
    ipcRenderer.on('pinespeak:activity-menu',listener);
    return ()=>ipcRenderer.removeListener('pinespeak:activity-menu',listener);
  },
  onState:callback=>{
    if(typeof callback!=='function')throw Error('A status callback is required.');
    const listener=(_event,state)=>callback(state);
    ipcRenderer.on('pinespeak:activity-state',listener);
    return ()=>ipcRenderer.removeListener('pinespeak:activity-state',listener);
  }
}));
