'use strict';
// PineSpeak's own program on a PC: PineNote in a window of its own, and the desktop widget.
// PineLink's icon by the clock starts it. It runs once; a second start only passes on what was asked:
//   --notebook   --widget=on|off|toggle|start   --voice   --quit
const {app, BrowserWindow, Menu, clipboard, desktopCapturer, globalShortcut, ipcMain, nativeImage, screen, session, shell} = require('electron');
const fs = require('node:fs'), path = require('node:path');

const HOME = process.env.PINESPEAK_HOME || path.join(process.env.LOCALAPPDATA || app.getPath('home'), 'PineLink');
const LINK = (process.env.PINELINK_URL || 'http://127.0.0.1:8189').replace(/\/$/, '');
const SITE = LINK.replace('//127.0.0.1', '//localhost'), API = LINK + '/notebook/api';
app.setPath('userData', path.join(HOME, 'window-data'));
app.setAppUserModelId('PineSpeak.Notebook');
app.setName('PineSpeak');

const STORE = path.join(HOME, 'widget.json');
const PRESS = {click: 'Click', double: 'Double-click', triple: 'Triple-click', shift: 'Shift+Click', ctrl: 'Ctrl+Click', alt: 'Alt+Click'};
const TASKS = [['casual', 'Casual speak on or off'], ['notebook', 'Open PineNote'], ['document', 'Open the casual speak document'], ['new', 'Start a new document'],
  ['watch', 'Watch mode on or off'], ['dictation', 'Nabu dictation on or off'], ['sync', 'Fetch new recordings'], ['none', 'Nothing']];
const SIZES = [[72, 'Small'], [104, 'Medium'], [144, 'Large'], [196, 'Extra large']];
const NEW = {on: false, startup: true, size: 104, top: true, x: null, y: null, seen: 0,
  tasks: {click: {do: 'casual'}, double: {do: 'none'}, triple: {do: 'none'}, shift: {do: 'notebook'}, ctrl: {do: 'document'}, alt: {do: 'new'}}};
function read() {
  let kept = {};
  try { kept = JSON.parse(fs.readFileSync(STORE, 'utf8')) || {}; } catch {}
  const s = {...NEW, ...kept, tasks: {...NEW.tasks, ...kept.tasks}};
  if (!SIZES.some(x => x[0] === s.size)) s.size = NEW.size;
  return s;
}
let state = read(), widget = null, notebook = null, now = {}, commands = [], timer = null, reached = true;
function keep(change) {
  state = {...state, ...change};
  try { fs.mkdirSync(HOME, {recursive: true}); fs.writeFileSync(STORE + '.new', JSON.stringify(state)); fs.renameSync(STORE + '.new', STORE); } catch (e) { console.warn(e.message); }
  notebook?.webContents.send('widget', shown());
}
const shown = () => ({on: !!widget, startup: state.startup});

async function ask(route, body) {
  const r = await fetch(API + route, {method: body ? 'POST' : 'GET', headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(12000)});
  const answer = await r.json().catch(() => null);
  if (!r.ok) throw Error(typeof answer?.detail === 'string' ? answer.detail : 'PineLink answered ' + r.status);
  return answer;
}

// ---- PineNote
function place() {  // kept by PineLink's icon, in real pixels
  try {
    const n = fs.readFileSync(path.join(HOME, 'notebook-window.txt'), 'utf8').trim().split(' ').map(Number);
    if (n.length !== 5 || n.some(x => !Number.isFinite(x)) || n[2] - n[0] < 100 || n[3] - n[1] < 100) return null;
    const box = screen.screenToDipRect(null, {x: n[0], y: n[1], width: n[2] - n[0], height: n[3] - n[1]});
    const on = screen.getAllDisplays().some(d => box.x < d.bounds.x + d.bounds.width - 40 && box.x + box.width > d.bounds.x + 40 && box.y < d.bounds.y + d.bounds.height - 40 && box.y + box.height > d.bounds.y);
    return on ? {box, full: n[4] === 1} : null;
  } catch { return null; }
}
const ours = url => { try { return new URL(url).origin === new URL(SITE).origin; } catch { return false; } };
const outside = url => { if (/^(https?|mailto):/i.test(url)) void shell.openExternal(url); };
const icon = () => { const f = path.join(HOME, 'pine.ico'); return fs.existsSync(f) ? nativeImage.createFromPath(f) : undefined; };
function openNotebook() {
  if (notebook) { if (notebook.isMinimized()) notebook.restore(); notebook.show(); notebook.focus(); return; }
  const at = place();
  notebook = new BrowserWindow({width: 1280, height: 860, ...at?.box, show: false, title: 'PineNote', icon: icon(), backgroundColor: '#0f1512',
    titleBarStyle: 'hidden', titleBarOverlay: {color: '#0b100d', symbolColor: '#e9f1eb', height: 34},
    webPreferences: {preload: path.join(__dirname, 'pinespeak-window-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: true}});
  if (at) notebook.setBounds(at.box);  // again: a screen with other scaling may have resized it
  const page = notebook.webContents, w = notebook;
  let up = false;
  const reveal = () => { if (up || w.isDestroyed()) return; up = true; if (at?.full) w.maximize(); w.show(); };
  w.once('ready-to-show', reveal); setTimeout(reveal, 4000);
  page.setWindowOpenHandler(({url}) => { if (url === 'about:blank' || ours(url.replace(/^blob:/, ''))) return {action: 'allow', overrideBrowserWindowOptions: {icon: icon(), autoHideMenuBar: true, backgroundColor: '#0f1512', webPreferences: {preload: undefined}}}; outside(url); return {action: 'deny'}; });
  page.on('will-navigate', (e, url) => { if (!ours(url)) { e.preventDefault(); outside(url); } });
  page.on('will-prevent-unload', e => { if (!w.closing) { w.closing = true; setTimeout(() => { w.closing = false; }, 5000); setTimeout(() => { if (!w.isDestroyed()) w.close(); }, 700); } else e.preventDefault(); });  // the page saves what is being written first
  page.on('did-fail-load', (e, code, text, url, main) => { if (main && code !== -3) setTimeout(() => { if (!w.isDestroyed()) void w.loadURL(SITE + '/notebook').catch(() => {}); }, 2000); });
  // The page has its own menu. This one only comes with Shift, or for a word that is spelled wrong.
  page.on('context-menu', (e, p) => {
    const items = p.dictionarySuggestions.map(word => ({label: word, click: () => page.replaceMisspelling(word)}));
    if (p.misspelledWord) items.push(...(items.length ? [] : [{label: 'No suggestions', enabled: false}]), {label: 'Add to dictionary', click: () => page.session.addWordToSpellCheckerDictionary(p.misspelledWord)}, {type: 'separator'});
    if (p.isEditable) items.push({role: 'cut', label: 'Cut', enabled: p.editFlags.canCut}, {role: 'copy', label: 'Copy', enabled: p.editFlags.canCopy}, {role: 'paste', label: 'Paste', enabled: p.editFlags.canPaste});
    else if (p.selectionText) items.push({role: 'copy', label: 'Copy'});
    if (items.length) Menu.buildFromTemplate(items).popup({window: w});
  });
  w.on('closed', () => { notebook = null; leave(); });
  void w.loadURL(SITE + '/notebook').catch(() => {});
}

// ---- the widget
const ROOM = 1.9;  // the window is larger than the box, for what flies out of it
const full = () => Math.round(state.size * ROOM);
function corner() {
  const s = full(), all = screen.getAllDisplays();
  let {x, y} = state;
  if (x == null || y == null) { const a = screen.getPrimaryDisplay().workArea; x = a.x + a.width - s; y = a.y + a.height - s; }
  const mid = {x: x + s / 2, y: y + s / 2}, a = (all.find(d => mid.x >= d.bounds.x && mid.x < d.bounds.x + d.bounds.width && mid.y >= d.bounds.y && mid.y < d.bounds.y + d.bounds.height) || screen.getDisplayNearestPoint({x: Math.round(mid.x), y: Math.round(mid.y)})).bounds, edge = (s - state.size) / 2;
  return {x: Math.round(Math.min(a.x + a.width - s + edge, Math.max(a.x - edge, x))), y: Math.round(Math.min(a.y + a.height - s + edge, Math.max(a.y - edge, y))), width: s, height: s};
}
function showWidget() {
  if (widget) return;
  widget = new BrowserWindow({...corner(), show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false,
    skipTaskbar: true, focusable: false, alwaysOnTop: state.top, title: 'PineSpeak widget', icon: icon(), backgroundColor: '#00000000',
    webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false}});
  const w = widget;
  if (state.top) w.setAlwaysOnTop(true, 'floating');
  solid = false; w.setIgnoreMouseEvents(true, {forward: true});
  clearInterval(watchCursor); watchCursor = setInterval(cursor, 80);
  w.webContents.on('will-navigate', e => e.preventDefault());
  w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  w.webContents.on('did-finish-load', () => { setup(); tell(); });
  w.once('ready-to-show', () => { if (!w.isDestroyed()) w.showInactive(); });
  w.on('closed', () => { if (widget === w) { widget = null; clearInterval(watchCursor); listen(false); panel?.destroy(); panel = null; } clearTimeout(timer); notebook?.webContents.send('widget', shown()); leave(); });
  const three = [path.join(__dirname, 'vendor', 'three.min.js'), path.join(HOME, 'vendor', 'three.min.js')].find(f => fs.existsSync(f));
  void w.loadFile(path.join(__dirname, 'pinespeak-widget.html'), {query: {three: three ? require('node:url').pathToFileURL(three).href : ''}});
  void watch();
  void ask('/commands').then(r => { commands = (r.items || []).filter(c => c.enabled); }).catch(() => {});
}
// A click waits for a second and third one only when those do something.
const setup = () => { if (widget && !widget.isDestroyed()) widget.webContents.send('setup', {size: state.size, most: state.tasks.triple.do !== 'none' ? 3 : state.tasks.double.do !== 'none' ? 2 : 1}); };
// The window is larger than the box, and lets clicks through around it. Something dragged from another program
// moves no mouse in here, so the place of the cursor is looked at as well.
let solid = false, watchCursor = null, fetched = 0, moved = {x: 0, y: 0, at: 0}, keyed = false;
// The widget never takes the keyboard from the window you work in, so F5 is listened for only while the mouse is
// moving over it, or was a moment ago.
function listen(on) {
  if (on === keyed) return;
  keyed = on ? globalShortcut.register('F5', () => void rebuildAll()) : (globalShortcut.unregister('F5'), false);
}
function hit(on) { if (on === solid || !widget || widget.isDestroyed()) return; solid = on; if (on) { makePanel(); if (Date.now() - fetched > 15000) { fetched = Date.now(); void refresh(); } } widget.setIgnoreMouseEvents(!on, {forward: true}); }
function cursor() {
  if (!widget || widget.isDestroyed()) return listen(false);
  if (drag) return;
  const b = widget.getBounds(), p = screen.getCursorScreenPoint(), edge = (b.width - state.size) / 2;
  const inside = p.x >= b.x + edge && p.x < b.x + b.width - edge && p.y >= b.y + edge && p.y < b.y + b.height - edge;
  if (p.x !== moved.x || p.y !== moved.y) moved = {x: p.x, y: p.y, at: Date.now()};
  hit(inside); listen(inside && Date.now() - moved.at < 15000);
}
const tell = () => { if (widget && !widget.isDestroyed()) widget.webContents.send('now', {...now, reached}); };
async function watch() {
  clearTimeout(timer);
  if (!widget) return;
  try { now = await ask('/notebook/casual'); reached = true; } catch { reached = false; }
  if (!widget) return;
  tell();
  const busy = ['listening', 'pause', 'transcribing'].includes(now.doing?.pendant?.step) || ['listening', 'transcribing'].includes(now.doing?.nabu?.step) && now.doing.nabu.age < 75;
  timer = setTimeout(watch, !reached ? 5000 : busy ? 200 : 600);
}
// The stand-in for your voice: a hidden page feeds the virtual microphone. PineLink says when something is recorded.
const VOICE = path.join(__dirname, 'pinespeak-voice.html');
let voice = null, heard = {}, voiceTurn = 0;
function openVoice() {
  if (voice || !fs.existsSync(VOICE)) return;
  const w = voice = new BrowserWindow({show: false, width: 300, height: 200, skipTaskbar: true, title: 'PineSpeak voice',
    webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false, autoplayPolicy: 'no-user-gesture-required'}});
  w.webContents.on('will-navigate', e => e.preventDefault());
  w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  w.webContents.on('render-process-gone', () => { if (!w.isDestroyed()) w.destroy(); });
  w.on('closed', () => { if (voice === w) { voice = null; voiceTurn++; leave(); } });
  void w.loadFile(VOICE);
}
async function followRecording(w) {
  const mine = ++voiceTurn; let known = '', misses = 0;
  while (mine === voiceTurn && voice === w && !w.isDestroyed()) {
    try {
      const r = await fetch(API + '/local/voice/wait?known=' + encodeURIComponent(known), {signal: AbortSignal.timeout(40000)});
      if (!r.ok) throw Error('PineLink answered ' + r.status);
      const m = await r.json(); misses = 0;
      if (mine !== voiceTurn || w.isDestroyed()) return;
      if (m.settings?.style === 'off' && !m.preview && !heard.trying) { w.close(); return; }
      known = m.known; w.webContents.send('voice', {recording: m.recording, settings: m.settings, preview: m.preview});
    } catch {
      // Without PineLink nothing says that a recording ended: your own voice comes back.
      if (++misses === 2 && !w.isDestroyed()) w.webContents.send('voice', {recording: false});
      await new Promise(r => setTimeout(r, 1000));
    }
  }
}
function switchWidget(want) {
  const on = want === 'toggle' ? !widget : want === 'start' ? state.on && state.startup : want === 'on';
  if (want === 'start' && !on) return leave();
  if (on) showWidget(); else if (widget) widget.close();
  keep({on});
}
const note = text => widget?.webContents.send('note', String(text).slice(0, 160));
async function perform(task) {
  if (task.do === 'none') return;
  if (task.do === 'notebook') return openNotebook();
  if (task.do === 'document') {
    if (!now.page) return note('Nothing has been collected yet');
    await ask('/local/open', {id: now.page});
    return openNotebook();
  }
  now = {...now, ...await ask('/notebook/casual', {do: task.do, text: task.text || '', ...(task.devices ? {devices: task.devices} : {})})};
  const speaking = 'Casual speak: ' + (!now.on ? 'off' : now.devices?.length === 1 ? 'only ' + (now.devices[0] === 'nabu' ? 'Nabu' : 'the pendant') : 'every device');
  note({casual: speaking, devices: speaking, new: 'What you say next starts a new document', watch: 'Watch mode switched', dictation: 'Nabu dictation switched',
    sync: 'Fetching new recordings', command: 'Sent: ' + task.text}[task.do]);
  void watch();
}
const plain = t => t.replace(/&/g, '&&');
function chooser(press) {
  const t = state.tasks[press], set = task => { keep({tasks: {...state.tasks, [press]: task}}); setup(); };
  const spoken = commands.filter(c => c.target !== 'ideas' && c.triggers?.length).map(c => ({label: plain(c.name) + ':  "' + plain(c.triggers[0]) + '"', type: 'radio', checked: t.do === 'command' && t.text === c.triggers[0], click: () => set({do: 'command', text: c.triggers[0]})}));
  return [...TASKS.map(([id, label]) => ({label, type: 'radio', checked: t.do === id, click: () => set({do: id})})), {type: 'separator'},
    {label: 'Voice commands', submenu: spoken.length ? spoken : [{label: 'No voice commands yet', enabled: false}]}];
}
const taskName = t => t.do === 'command' ? t.text : TASKS.find(x => x[0] === t.do)?.[1] || '';
const STANDINS = [['off', 'Off'], ['wah', 'Nanny'], ['brr', 'Brr brr brr'], ['robot', 'Broken robot'], ['melody', 'Gentle melody'], ['songs', 'Parts of my songs'], ['file', 'A sound of mine'], ['silence', 'Silence']];
// An entry of PineNote on the clipboard: its words, or its files.
async function copyEntry(item) {
  if (item.text?.trim()) clipboard.writeText(item.text);
  else await ask('/local/copy', {id: item.id});
  widget?.webContents.send('fire', 'copy');
  note('Copied');
}
// The entries, seven at a time, in a window of its own: a menu of Windows can neither scroll by the row nor let words
// run by. More are fetched while it scrolls, down to the first one. Options stays a menu of Windows.
const BLOCK = 60;
let first = {items: [], next: 0, end: true}, kinds = null, panel = null, chosen = false, faces = {programs: {}, products: [], at: 0}, box = {width: 380, height: 316};
const given = new Map();  // every entry the list was given, for copying
const soon = (route, ms = 600) => Promise.race([ask(route).catch(() => null), new Promise(r => setTimeout(r, ms, null))]);
let loaded = null;  // the list that is ready to be told something
const send = () => { if (panel && !panel.isDestroyed() && loaded === panel) panel.webContents.send('list', {...first, kinds, faces: {programs: faces.programs, products: faces.products}}); };
const NARROW = {view: id => '&view=' + encodeURIComponent(id), product: id => '&project=' + encodeURIComponent(id),
  program: id => '&q=' + encodeURIComponent('program:"' + id.replace(/["\\]/g, '\\$&') + '"'), project: id => '&q=' + encodeURIComponent('project:"' + id.replace(/["\\]/g, '\\$&') + '"')};
async function block(by, offset) {
  const got = await ask('/notebook/pages?limit=' + BLOCK + '&offset=' + offset + (by ? NARROW[by.kind](by.id) : ''));
  const items = got.items.filter(i => !i.failed).map(i => ({id: i.id, title: i.title, text: i.text, app: i.where?.app || i.app, folder: i.where?.project || '', projects: i.projects, idea: !!i.idea, reminder: !!i.reminder}));
  for (const i of items) given.set(i.id, i);
  return {items, next: offset + got.items.length, end: !got.items.length || offset + got.items.length >= got.total};
}
async function refresh() {
  await Promise.all([block(null, 0).then(got => { first = got; }).catch(() => {}), ask('/notebook/kinds').then(k => { kinds = k; }).catch(() => {}),
    Date.now() - faces.at < 300000 ? null : Promise.all([soon('/notebook/programs', 4000), soon('/notebook/projects', 4000)]).then(([programs, products]) => {
      if (programs?.items && products?.items) faces = {programs: programs.items, products: products.items.map(p => ({id: p.id, name: p.name, icon: p.icon || ''})), at: Date.now()};
    })].map(p => p?.then(send)));
}
const LIST = path.join(__dirname, 'pinespeak-menu.html');
function makePanel() {
  if (panel || !fs.existsSync(LIST)) return;
  const w = panel = new BrowserWindow({...box, show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, alwaysOnTop: true,
    title: 'PineNote entries', icon: icon(), backgroundColor: '#00000000', webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false}});
  w.setAlwaysOnTop(true, 'pop-up-menu');
  w.webContents.on('will-navigate', e => e.preventDefault());
  w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  w.webContents.on('did-finish-load', () => { loaded = w; send(); });
  w.on('blur', () => { if (!chosen) w.hide(); });
  w.on('closed', () => { if (panel === w) panel = null; });
  void w.loadFile(LIST);
}
function putPanel(p) {  // beside the cursor, and whole on its screen
  const a = screen.getDisplayNearestPoint(p).workArea, x = p.x + box.width > a.x + a.width ? p.x - box.width : p.x, y = p.y + box.height > a.y + a.height ? p.y - box.height : p.y;
  panel.setBounds({x: Math.max(a.x, x), y: Math.max(a.y, y), ...box});
}
let pressedAt = {x: 0, y: 0};
function openPanel() {
  makePanel(); pressedAt = screen.getCursorScreenPoint();
  const show = () => { if (!panel || panel.isDestroyed()) return; panel.webContents.send('open'); putPanel(pressedAt); panel.show(); panel.focus(); };
  if (loaded !== panel) panel.webContents.once('did-finish-load', () => setTimeout(show, 60)); else show();
  void refresh();
}

// ---- F5: everything is fetched and made again. PineNote shows it when it is open, otherwise the widget does.
let rebuilding = false, back = null;
const BACK = path.join(HOME, 'window-back.json');
function restart(more) {
  const args = process.argv.slice(1).filter(a => !a.startsWith('--')).concat(widget ? '--widget=on' : [], voice ? '--voice' : [], more);
  app.relaunch({args}); app.exit(0);
}
async function rebuildAll() {
  panel?.hide();
  if (notebook) { if (notebook.isMinimized()) notebook.restore(); notebook.show(); notebook.webContents.send('rebuild'); return; }
  if (rebuilding) return;
  rebuilding = true;
  const fire = kind => widget?.webContents.send('fire', kind);
  try {
    let now = await ask('/local/rebuild', {}), shown = 0, quiet = Date.now();
    fire('triple'); note('Rebuilding everything');
    while (!now.done || shown < now.lines.length) {
      for (; shown < now.lines.length; shown++) { note(now.lines[shown].text); fire('ctrl'); await new Promise(r => setTimeout(r, 1100)); }
      if (now.done) break;
      await new Promise(r => setTimeout(r, 500));
      try { now = await ask('/local/rebuild'); quiet = Date.now(); } catch { if (Date.now() - quiet > 90000) throw Error('PineLink did not come back'); }  // it is being replaced
      if (Date.now() - now.at * 1000 > 330000) throw Error('The rebuild stopped on the way');
    }
    note(now.ok ? 'Everything was rebuilt' : 'Not everything could be rebuilt'); fire('drop');
    await new Promise(r => setTimeout(r, now.ok ? 1200 : 3500));
    if (!notebook) return restart([]);
  } catch (e) { note(e.message); }
  rebuilding = false;
}
function optionsMenu(mutes, standing) {
  const mute = (label, key) => ({label, type: 'checkbox', checked: mutes[key] === true, click: m => void ask('/local/mute', {[key]: m.checked}).catch(e => note(e.message))});
  const go = (label, task) => ({label, click: () => void perform(task).catch(e => note(e.message))});
  return [
    {label: 'What I say', enabled: false},
    ...[['Is typed into the window I am in', []], ['Goes into one document: every device', ['pendant', 'nabu']], ['Goes into one document: only Nabu', ['nabu']], ['Goes into one document: only the pendant', ['pendant']]].map(([label, devices]) =>
      ({label, type: 'radio', checked: String(now.on ? now.devices || ['pendant', 'nabu'] : []) === String(devices), click: () => void perform({do: 'devices', devices}).catch(e => note(e.message))})),
    {type: 'separator'},
    {...go('Open the document' + (now.words ? ' (' + now.words.toLocaleString('en-US') + (now.words === 1 ? ' word)' : ' words)') : ''), {do: 'document'}), enabled: !!now.page}, go('Start a new document', {do: 'new'}), go('Open PineNote', {do: 'notebook'}),
    {type: 'separator'},
    ...Object.entries(PRESS).map(([k, label]) => ({label: label + ':  ' + plain(taskName(state.tasks[k])), submenu: chooser(k)})),
    {type: 'separator'},
    {label: 'Size', submenu: SIZES.map(([n, label]) => ({label, type: 'radio', checked: n === state.size, click: () => resize(n)}))},
    {label: 'Always on top', type: 'checkbox', checked: state.top, click: m => { keep({top: m.checked}); widget?.setAlwaysOnTop(m.checked, 'floating'); }},
    {label: 'Show when Windows starts', type: 'checkbox', checked: state.startup, click: m => keep({startup: m.checked})},
    ...(mutes?.supported && typeof mutes.microphone === 'boolean' ? [{type: 'separator'}, mute('Mute while recording', 'enabled'), mute('Mute microphone while recording', 'microphone'), ...(standing?.supported ? [{label: 'Others hear instead', submenu: STANDINS.map(([id, label]) => ({label, type: 'radio', checked: standing.settings.style === id, click: () => void ask('/local/voice', {style: id}).catch(e => note(e.message))}))}] : [])] : []),
    {type: 'separator'}, {label: 'Rebuild everything', accelerator: 'F5', registerAccelerator: false, click: () => void rebuildAll()},
    {type: 'separator'}, {label: 'Hide the widget', click: () => switchWidget('off')}];
}
function resize(size) {
  const old = widget?.getBounds(); keep({size});
  if (!old) return;
  const s = full(); state.x = Math.round(old.x + (old.width - s) / 2); state.y = Math.round(old.y + (old.height - s) / 2);
  widget.setBounds(corner()); keep({x: state.x, y: state.y}); setup();
}

const from = (e, w) => w && !w.isDestroyed() && e.sender === w.webContents && e.senderFrame === e.sender.mainFrame;
// Recording a screen for a page: PineNote shows the choices, and only what was chosen there is captured.
let filmed = null;
ipcMain.handle('film:screens', async e => from(e, notebook) ? (await desktopCapturer.getSources({types: ['screen', 'window'], thumbnailSize: {width: 380, height: 220}}))
  .filter(s => !s.thumbnail.isEmpty()).map(s => ({id: s.id, name: s.name, picture: s.thumbnail.toDataURL()})) : []);
ipcMain.handle('film:choose', (e, id, sound) => { if (from(e, notebook)) filmed = {id: String(id), sound: sound === true, at: Date.now()}; });
async function capture(request, done) {
  const want = filmed; filmed = null;
  try {
    if (!want || Date.now() - want.at > 10000 || request.frame !== notebook?.webContents.mainFrame) return done(null);
    const all = await desktopCapturer.getSources({types: ['screen', 'window'], thumbnailSize: {width: 0, height: 0}});
    const video = want.id ? all.find(s => s.id === want.id) : all.find(s => s.id.startsWith('screen:'));
    done(video ? {video, ...(want.sound ? {audio: 'loopback'} : {})} : null);
  } catch { try { done(null); } catch {} }
}
ipcMain.handle('widget:state', e => from(e, notebook) ? shown() : null);
ipcMain.handle('widget:switch', (e, want) => { if (from(e, notebook) && ['on', 'off', 'toggle'].includes(want)) switchWidget(want); return shown(); });
ipcMain.handle('widget:startup', (e, on) => { if (from(e, notebook)) keep({startup: on === true}); return shown(); });
ipcMain.on('orb:over', (e, over) => { if (from(e, widget)) hit(over === true); });
ipcMain.on('stand:ready', e => { if (from(e, voice)) void followRecording(voice); });
ipcMain.on('stand:status', (e, s) => { if (from(e, voice)) { heard = s || {}; void ask('/local/voice/status', heard).catch(() => {}); } });
let levelling = false;  // one at a time: a late picture of the sound is worth nothing
ipcMain.on('stand:level', (e, bars) => {
  if (!from(e, voice) || levelling || !Array.isArray(bars)) return;
  levelling = true;
  void ask('/local/voice/level', {bars}).catch(() => {}).finally(() => { levelling = false; });
});
ipcMain.handle('stand:song', async e => {
  if (!from(e, voice)) return null;
  const s = await ask('/local/voice/song');
  return {name: s.name, data: await fs.promises.readFile(s.path)};
});
ipcMain.on('orb:press', (e, press) => { if (from(e, widget) && Object.hasOwn(PRESS, press)) void perform(state.tasks[press]).catch(x => note(x.message)); });
ipcMain.on('orb:menu', async e => {
  if (!from(e, widget)) return;
  if (fs.existsSync(LIST)) return openPanel();
  // An older Pine Box did not bring the list along. A rebuild (in Options) does.
  const [mutes, standing] = await Promise.all([soon('/local/mute'), soon('/local/voice')]);
  if (widget && !widget.isDestroyed()) Menu.buildFromTemplate(optionsMenu(mutes, standing)).popup({window: widget});
});
ipcMain.on('list:size', (e, w, h) => {
  if (!from(e, panel) || ![w, h].every(Number.isFinite)) return;
  box = {width: Math.min(900, Math.max(200, Math.round(w))), height: Math.min(600, Math.max(40, Math.round(h)))};
  if (panel.isVisible()) putPanel(pressedAt); else panel.setBounds({...panel.getBounds(), ...box});
});
ipcMain.on('list:copy', (e, id) => {
  const item = from(e, panel) && given.get(id);
  if (item) { panel.hide(); void copyEntry(item).catch(x => note(x.message)); }
});
ipcMain.handle('list:more', (e, by, offset) => {
  if (!from(e, panel) || !Number.isInteger(offset) || offset < 0 || by && (!Object.hasOwn(NARROW, by.kind) || typeof by.id !== 'string' || by.id.length > 300)) return null;
  return block(by || null, offset).catch(() => null);
});
ipcMain.on('list:close', e => { if (from(e, panel)) panel.hide(); });
ipcMain.on('list:rebuild', e => { if (from(e, panel)) void rebuildAll(); });
ipcMain.on('list:options', async (e, x, y) => {
  if (!from(e, panel) || chosen || ![x, y].every(Number.isFinite)) return;
  chosen = true;
  const [mutes, standing] = await Promise.all([soon('/local/mute'), soon('/local/voice')]);
  if (!panel || panel.isDestroyed()) { chosen = false; return; }
  Menu.buildFromTemplate(optionsMenu(mutes, standing)).popup({window: panel, x: Math.round(x), y: Math.round(y), callback: () => { chosen = false; if (panel && !panel.isDestroyed()) panel.hide(); }});
});
ipcMain.on('window:back', e => { e.returnValue = from(e, notebook) ? back : null; if (from(e, notebook)) back = null; });
ipcMain.handle('window:restart', (e, kept) => {
  if (!from(e, notebook)) return false;
  // The new window opens where this one is, as big as this one.
  const b = screen.dipToScreenRect(null, notebook.getNormalBounds());
  try {
    fs.writeFileSync(path.join(HOME, 'notebook-window.txt'), [b.x, b.y, b.x + b.width, b.y + b.height, notebook.isMaximized() ? 1 : 0].join(' '));
    fs.writeFileSync(BACK, JSON.stringify({at: Date.now(), kept}));
  } catch (x) { console.warn(x.message); return false; }
  setImmediate(() => restart(['--notebook']));
  return true;
});
// Dropped on the widget: PineLink puts it in PineShare, and its window by the clock shows how far it is.
const LOCAL_LINK = new URL(LINK).origin;
async function share(route, body, type) {
  const r = await fetch(LOCAL_LINK + route, {method: 'POST', headers: {'Content-Type': type}, body, signal: AbortSignal.timeout(1800000)});
  if (!r.ok) throw Error((await r.json().catch(() => null))?.detail || 'PineLink answered ' + r.status);
}
ipcMain.handle('orb:drop', async (e, got) => {
  if (!from(e, widget)) return;
  const text = v => typeof v === 'string' ? v : '', paths = (Array.isArray(got?.paths) ? got.paths : []).filter(p => text(p)), files = Array.isArray(got?.files) ? got.files : [];
  const many = paths.length + files.length, name = many > 1 ? many + ' items' : paths[0] ? path.basename(paths[0]) : files[0] ? text(files[0].name) : text(got?.link) ? 'the link' : 'the text';
  try {
    if (!many && !text(got?.text).trim() && !text(got?.link)) throw Error('There is nothing in that to share');
    note('To PineShare: ' + name);
    if (paths.length) await share('/send', JSON.stringify({paths}), 'application/json');
    for (const f of files) await share('/send/file?' + new URLSearchParams({name: text(f.name) || 'File', ...(text(got.link) ? {from: got.link} : {})}), Buffer.from(f.data), 'application/octet-stream');
    if (!many) await share('/send', JSON.stringify(text(got.link) ? {url: got.link, title: text(got.title)} : {text: got.text}), 'application/json');
  } catch (x) { note(/fetch failed/.test(x.message) ? 'PineLink is not answering' : x.message); }
});
let drag = null;
ipcMain.on('orb:drag', (e, on) => {
  if (!from(e, widget)) return;
  clearInterval(drag); drag = null;
  if (!on) { const b = widget.getBounds(); return keep({x: b.x, y: b.y}); }
  const a = screen.getCursorScreenPoint(), b = widget.getBounds(), began = Date.now();
  drag = setInterval(() => {
    if (!widget || widget.isDestroyed() || Date.now() - began > 60000) { clearInterval(drag); drag = null; return; }
    const p = screen.getCursorScreenPoint(), s = full();
    widget.setBounds({x: b.x + p.x - a.x, y: b.y + p.y - a.y, width: s, height: s});
  }, 12);
});

function leave() { if (!widget && !notebook && !voice && !process.env.PINESPEAK_STAY) app.quit(); }
function told(argv) {
  if (argv.includes('--quit')) { panel?.destroy(); panel = null; listen(false); widget?.destroy(); widget = null; voice?.destroy(); voice = null; voiceTurn++; return notebook ? undefined : app.quit(); }
  const want = argv.find(a => /^--widget=(on|off|toggle|start)$/.test(a))?.split('=')[1];
  if (argv.includes('--voice')) openVoice();
  if (argv.includes('--notebook')) openNotebook();
  if (want) switchWidget(want);
  if (!want && !argv.includes('--notebook') && !argv.includes('--voice')) openNotebook();
}
if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', (e, argv) => told(argv));
  app.on('window-all-closed', () => {});
  app.whenReady().then(() => {
    Menu.setApplicationMenu(Menu.buildFromTemplate([{label: 'Edit', submenu: [{role: 'undo'}, {role: 'redo'}, {role: 'cut'}, {role: 'copy'}, {role: 'paste'}, {role: 'pasteAndMatchStyle'}, {role: 'selectAll'}]},
      {label: 'View', submenu: [{label: 'Rebuild everything', accelerator: 'F5', click: () => void rebuildAll()}, {role: 'zoomIn'}, {role: 'zoomIn', accelerator: 'CommandOrControl+=', visible: false}, {role: 'zoomOut'}, {role: 'resetZoom'}, {role: 'togglefullscreen'}, {role: 'close', accelerator: 'CommandOrControl+W'}]}]));
    const allowed = new Set(['media', 'display-capture', 'clipboard-read', 'clipboard-sanitized-write', 'fullscreen', 'notifications', 'local-fonts']);
    session.defaultSession.setDisplayMediaRequestHandler(capture);
    const speaks = (page, what) => !!voice && page === voice.webContents && ['media', 'speaker-selection'].includes(what);
    session.defaultSession.setPermissionRequestHandler((page, what, done, about) => done(speaks(page, what) || what === 'fullscreen' || allowed.has(what) && page === notebook?.webContents && ours(about.requestingUrl || page.getURL())));
    session.defaultSession.setPermissionCheckHandler((page, what, origin) => speaks(page, what) || allowed.has(what) && ours(origin));
    for (const change of ['display-removed', 'display-metrics-changed']) screen.on(change, () => { if (widget && !drag) widget.setBounds(corner()); });
    try { const b = JSON.parse(fs.readFileSync(BACK, 'utf8')); fs.rmSync(BACK); if (process.argv.includes('--notebook') && Date.now() - b.at < 60000) back = b.kept; } catch {}
    told(process.argv);
    // A new version was installed: start it, once nothing is open that would be lost.
    const own = fs.statSync(__filename).mtimeMs;
    setInterval(() => { try { if (!notebook && !rebuilding && (widget || voice) && !drag && fs.statSync(__filename).mtimeMs !== own) restart([]); } catch {} }, 30000).unref?.();
  });
}
