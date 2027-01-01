'use strict';
const {contextBridge, ipcRenderer} = require('electron');
// After a rebuild this is a new program: what the page kept for itself is put back before it looks for it.
const KEPT = ['notebook.rebuild', 'notebook.back'];
try { for (const [k, v] of Object.entries(ipcRenderer.sendSync('window:back') || {})) if (KEPT.includes(k) && typeof v === 'string') sessionStorage.setItem(k, v); } catch {}
contextBridge.exposeInMainWorld('pineWindow', {
  writeClipboard: value => ipcRenderer.invoke('window:clipboard', value),
  screens: () => ipcRenderer.invoke('film:screens'),
  chooseScreen: (id, sound) => ipcRenderer.invoke('film:choose', id, sound),
  snip: () => ipcRenderer.invoke('window:snip'),
  widget: () => ipcRenderer.invoke('widget:state'),
  switchWidget: want => ipcRenderer.invoke('widget:switch', want),
  widgetAtStart: on => ipcRenderer.invoke('widget:startup', on),
  restart: () => ipcRenderer.invoke('window:restart', Object.fromEntries(KEPT.map(k => [k, sessionStorage.getItem(k)]).filter(x => x[1]))),
  knownWords: words => ipcRenderer.send('window:words', words),
  onRebuild: told => { ipcRenderer.on('rebuild', () => told()); },
  onOpen: told => { ipcRenderer.on('open', (e, what) => told(what)); ipcRenderer.send('window:listening'); },
  onWidget: told => { ipcRenderer.on('widget', (e, state) => told(state)); }
});
