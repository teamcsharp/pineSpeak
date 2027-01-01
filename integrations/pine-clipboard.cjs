'use strict';

// Use Chromium's rendered image and the clicked WebContents (including guests).
// Fetching the URL again loses authenticated/blob images and user activation.
function attach(contents, {Menu, BrowserWindow, clipboard}) {
  if (contents.__pineClipboardMenu) return;
  contents.__pineClipboardMenu = true;
  contents.on('context-menu', (event, p) => {
    const items = [], live = run => () => { if (!contents.isDestroyed()) run(); };
    if (p.mediaType === 'image' || p.mediaType === 'canvas') items.push({label: 'Copy image', enabled: p.hasImageContents !== false,
      click: live(() => contents.copyImageAt(p.x, p.y))});
    if (p.linkURL) items.push({label: 'Copy link address', click: () => clipboard.writeText(p.linkURL)});
    if (p.isEditable || p.selectionText) {
      if (items.length) items.push({type: 'separator'});
      if (p.isEditable) items.push({label: 'Cut', enabled: !!p.editFlags?.canCut, click: live(() => contents.cut())});
      items.push({label: 'Copy', enabled: !!p.selectionText || !!p.editFlags?.canCopy, click: live(() => contents.copy())});
      if (p.isEditable) items.push({label: 'Paste', enabled: !!p.editFlags?.canPaste, click: live(() => contents.paste())},
        {label: 'Select all', click: live(() => contents.selectAll())});
    }
    if (!items.length) return;
    const owner = BrowserWindow.fromWebContents(contents.hostWebContents || contents);
    Menu.buildFromTemplate(items).popup(owner ? {window: owner} : {});
  });
}
function install(electron) {
  for (const contents of electron.webContents.getAllWebContents()) attach(contents, electron);
  electron.app.on('web-contents-created', (_event, contents) => attach(contents, electron));
}
module.exports = {attach, install};
