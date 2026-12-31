'use strict';
const {contextBridge, ipcRenderer, webUtils} = require('electron');
// For the hidden page that feeds the virtual microphone.
if (location.pathname.endsWith('/pinespeak-voice.html')) contextBridge.exposeInMainWorld('stand', {
  on: (what, told) => { if (['voice', 'radio'].includes(what)) ipcRenderer.on(what, (e, data) => told(data)); },
  radio: on => ipcRenderer.send('stand:radio', on === true), song: () => ipcRenderer.invoke('stand:song'), anxiety: id => ipcRenderer.invoke('stand:anxiety', id), status: s => ipcRenderer.send('stand:status', s), level: bars => ipcRenderer.send('stand:level', bars), ready: () => ipcRenderer.send('stand:ready')
});
// The veil over the screens on which a window or region is chosen.
else if (location.protocol === 'data:') contextBridge.exposeInMainWorld('area', {done: a => ipcRenderer.send('area:done', a)});
// The list of the last entries, on a right-click.
else if (location.pathname.endsWith('/pinespeak-menu.html')) contextBridge.exposeInMainWorld('list', {
  on: (what, told) => { if (['list', 'open', 'level'].includes(what)) ipcRenderer.on(what, (e, data) => told(data)); },
  size: (w, h) => ipcRenderer.send('list:size', w, h), copy: id => ipcRenderer.send('list:copy', String(id)), more: (by, offset) => ipcRenderer.invoke('list:more', by, offset), options: (x, y) => ipcRenderer.send('list:options', x, y), exports: (x, y) => ipcRenderer.send('list:exports', x, y),
  close: () => ipcRenderer.send('list:close'), rebuild: () => ipcRenderer.send('list:rebuild'), level: v => ipcRenderer.send('list:level', Number(v))
});
// PineNote itself, showing one entry beside the widget as the wheel is turned.
else if (location.hash === '#card') contextBridge.exposeInMainWorld('pineCard', {
  on: told => ipcRenderer.on('card', (e, data) => told(data)), ready: () => ipcRenderer.send('card:ready'), size: (w, h) => ipcRenderer.send('card:size', w, h),
  now: (id, text, files) => ipcRenderer.send('card:now', String(id), String(text), files === true), copy: () => ipcRenderer.send('card:copy'), part: (text, html, n) => ipcRenderer.send('card:part', String(text), String(html), n), hold: on => ipcRenderer.send('card:hold', on === true), turn: (by, key) => ipcRenderer.send('card:turn', by, key)
});
else contextBridge.exposeInMainWorld('orb', {
  over: on => ipcRenderer.send('orb:over', on === true), at: (x, y) => ipcRenderer.send('orb:at', x, y),
  press: kind => ipcRenderer.send('orb:press', String(kind)), undo: () => ipcRenderer.send('orb:undo'), fire: kind => ipcRenderer.send('orb:fire', String(kind)),
  ring: on => ipcRenderer.send('orb:look', {ring: on === true}), renew: () => ipcRenderer.send('orb:renew'),
  down: on => ipcRenderer.send('orb:look', {down: on === true}), glow: on => ipcRenderer.send('orb:look', {drop: on === true}), unread: () => ipcRenderer.send('orb:unread'),
  size: (corner, x, y) => ipcRenderer.send('orb:size', corner, x, y),
  place: file => webUtils.getPathForFile(file),
  drop: got => ipcRenderer.invoke('orb:drop', got),
  menu: () => ipcRenderer.send('orb:menu'), turn: (by, key) => ipcRenderer.send('orb:turn', by, key),
  drag: (on, x, y) => ipcRenderer.send('orb:drag', on === true, x, y),
  on: (what, told) => { if (['setup', 'now', 'note', 'fire', 'look'].includes(what)) ipcRenderer.on(what, (e, data) => told(data)); }
});
