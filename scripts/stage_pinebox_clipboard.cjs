'use strict';
// Stage exact, reviewable changes from an installed or maintained desktop tree.
// This script never writes to that tree. Apply the reported snippets after review.
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto');
const root = process.argv[2], out = process.argv[3];
if (!root || !out) throw Error('Usage: node stage_pinebox_clipboard.cjs <desktop-source> <workspace-stage>');
const changes = [
  ['main.js', 'app.on("web-contents-created", (event, contents) => {',
    'require("./pine-clipboard.cjs").install(require("electron")); // pine-native-clipboard\n\napp.on("web-contents-created", (event, contents) => {'],
  ...['preload.js', 'renderer/webview-preload.js'].map(file => [file, '  copyImage: (dataUrl) => {',
    '  copyRich: (text, html) => { // pine-native-clipboard\n    try { clipboard.write({text: String(text ?? ""), html: String(html ?? "")}); return true; } catch { return false; }\n  },\n  copyImage: (dataUrl) => {']),
  ['renderer/pine-pip.js', "    overlay.addEventListener('contextmenu', e => {",
    "    overlay.addEventListener('contextmenu', e => {\n      // pine-native-clipboard: keep ordinary image/text clicks on Chromium's native menu.\n      if (e.target.closest('img,canvas,a[href],input,textarea,[contenteditable=true]') || root.getSelection?.().toString()) return;",
    [{before:"    host.addEventListener('contextmenu', e => { e.preventDefault(); e.stopPropagation(); w.postMessage({ type: 'pine-pip-gesture', action: 'menu' }, '*'); });",
      after:"    host.addEventListener('contextmenu', e => { if (e.target.closest('img,canvas,a[href],input,textarea,[contenteditable=true]') || w.getSelection?.().toString()) return; /* pine-native-clipboard */ e.preventDefault(); e.stopPropagation(); w.postMessage({ type: 'pine-pip-gesture', action: 'menu' }, '*'); });"}]],
];
const report = [];
for (const [file, before, after, additional_edits = []] of changes) {
  const original = fs.readFileSync(path.join(root, file), 'utf8'), eol = original.includes('\r\n') ? '\r\n' : '\n';
  const marker = after.includes('pine-native-clipboard') ? 'pine-native-clipboard' : '';
  if (marker && original.includes(marker)) { report.push({file, status: 'already-patched'}); continue; }
  const count = original.split(before).length - 1;
  if (count !== 1) throw Error(file + ': expected exactly one patch location, found ' + count);
  let content = original.replace(before, after.replace(/\n/g, eol));
  for (const edit of additional_edits) {
    if (content.split(edit.before).length - 1 !== 1) throw Error(file + ': extra patch location did not match exactly once');
    content = content.replace(edit.before, edit.after.replace(/\n/g, eol));
  }
  const target = path.join(out, file);
  fs.mkdirSync(path.dirname(target), {recursive: true}); fs.writeFileSync(target, content);
  report.push({file, before_sha256: crypto.createHash('sha256').update(original).digest('hex'), after_sha256: crypto.createHash('sha256').update(content).digest('hex'), before, after, ...(additional_edits.length?{additional_edits}:{})});
}
fs.copyFileSync(path.resolve(__dirname, '../integrations/pine-clipboard.cjs'), path.join(out, 'pine-clipboard.cjs'));
fs.writeFileSync(path.join(out, 'clipboard-patches.json'), JSON.stringify(report, null, 2) + '\n');
console.log(JSON.stringify(report.map(({file,before_sha256,after_sha256,status})=>({file,before_sha256,after_sha256,status})),null,2));
