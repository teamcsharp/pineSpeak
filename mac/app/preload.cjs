'use strict';
const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('pineMac', {again: () => ipcRenderer.send('mac:again'), settings: what => ipcRenderer.send('mac:settings', String(what))});
