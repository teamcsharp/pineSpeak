'use strict';
const {contextBridge, ipcRenderer, webUtils} = require('electron');
// For the hidden page that feeds the virtual microphone.
if (location.pathname.endsWith('/pinespeak-voice.html')) contextBridge.exposeInMainWorld('stand', {
  on: (what, told) => { if (what === 'voice') ipcRenderer.on(what, (e, data) => told(data)); },
  song: () => ipcRenderer.invoke('stand:song'), status: s => ipcRenderer.send('stand:status', s), level: bars => ipcRenderer.send('stand:level', bars), ready: () => ipcRenderer.send('stand:ready')
});
// The list of the last entries, on a right-click.
else if (location.pathname.endsWith('/pinespeak-menu.html')) contextBridge.exposeInMainWorld('list', {
  on: (what, told) => { if (['list', 'open'].includes(what)) ipcRenderer.on(what, (e, data) => told(data)); },
  size: (w, h) => ipcRenderer.send('list:size', w, h), copy: id => ipcRenderer.send('list:copy', String(id)), more: (by, offset) => ipcRenderer.invoke('list:more', by, offset), options: (x, y) => ipcRenderer.send('list:options', x, y),
  close: () => ipcRenderer.send('list:close'), rebuild: () => ipcRenderer.send('list:rebuild')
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
