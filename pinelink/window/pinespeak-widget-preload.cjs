'use strict';
const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('orb', {
  over: on => ipcRenderer.send('orb:over', on === true),
  press: kind => ipcRenderer.send('orb:press', String(kind)),
  menu: () => ipcRenderer.send('orb:menu'),
  drag: on => ipcRenderer.send('orb:drag', on === true),
  on: (what, told) => { if (['setup', 'now', 'note'].includes(what)) ipcRenderer.on(what, (e, data) => told(data)); }
});
