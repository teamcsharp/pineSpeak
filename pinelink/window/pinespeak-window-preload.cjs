'use strict';
const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('pineWindow', {
  screens: () => ipcRenderer.invoke('film:screens'),
  chooseScreen: (id, sound) => ipcRenderer.invoke('film:choose', id, sound),
  widget: () => ipcRenderer.invoke('widget:state'),
  switchWidget: want => ipcRenderer.invoke('widget:switch', want),
  widgetAtStart: on => ipcRenderer.invoke('widget:startup', on),
  onWidget: told => { ipcRenderer.on('widget', (e, state) => told(state)); }
});
