'use strict';
const {contextBridge, ipcRenderer, webUtils} = require('electron');
// For the hidden page that feeds the virtual microphone.
if (location.pathname.endsWith('/pinespeak-voice.html')) contextBridge.exposeInMainWorld('stand', {
  on: (what, told) => { if (what === 'voice') ipcRenderer.on(what, (e, data) => told(data)); },
  song: () => ipcRenderer.invoke('stand:song'), status: s => ipcRenderer.send('stand:status', s), ready: () => ipcRenderer.send('stand:ready')
});
else contextBridge.exposeInMainWorld('orb', {
  over: on => ipcRenderer.send('orb:over', on === true),
  press: kind => ipcRenderer.send('orb:press', String(kind)),
  place: file => webUtils.getPathForFile(file),
  drop: got => ipcRenderer.invoke('orb:drop', got),
  menu: () => ipcRenderer.send('orb:menu'),
  drag: on => ipcRenderer.send('orb:drag', on === true),
  on: (what, told) => { if (['setup', 'now', 'note', 'fire'].includes(what)) ipcRenderer.on(what, (e, data) => told(data)); }
});
