'use strict';
// PineSpeak's own program on a PC: PineNote in a window of its own, and the desktop widget.
// PineLink's icon by the clock starts it. It runs once; a second start only passes on what was asked:
//   --notebook   --widget=on|off|toggle|start   --voice   --quit
const {app, BrowserWindow, Menu, clipboard, desktopCapturer, ipcMain, nativeImage, nativeTheme, screen, session, shell} = require('electron');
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
  w.on('closed', () => { if (widget === w) { widget = null; clearInterval(watchCursor); } clearTimeout(timer); notebook?.webContents.send('widget', shown()); leave(); });
  const three = [path.join(__dirname, 'vendor', 'three.min.js'), path.join(HOME, 'vendor', 'three.min.js')].find(f => fs.existsSync(f));
  void w.loadFile(path.join(__dirname, 'pinespeak-widget.html'), {query: {three: three ? require('node:url').pathToFileURL(three).href : ''}});
  void watch();
  void ask('/commands').then(r => { commands = (r.items || []).filter(c => c.enabled); }).catch(() => {});
}
// A click waits for a second and third one only when those do something.
const setup = () => { if (widget && !widget.isDestroyed()) widget.webContents.send('setup', {size: state.size, most: state.tasks.triple.do !== 'none' ? 3 : state.tasks.double.do !== 'none' ? 2 : 1}); };
// The window is larger than the box, and lets clicks through around it. Something dragged from another program
// moves no mouse in here, so the place of the cursor is looked at as well.
let solid = false, watchCursor = null;
function hit(on) { if (on === solid || !widget || widget.isDestroyed()) return; solid = on; widget.setIgnoreMouseEvents(!on, {forward: true}); }
function cursor() {
  if (!widget || widget.isDestroyed() || drag) return;
  const b = widget.getBounds(), p = screen.getCursorScreenPoint(), edge = (b.width - state.size) / 2;
  hit(p.x >= b.x + edge && p.x < b.x + b.width - edge && p.y >= b.y + edge && p.y < b.y + b.height - edge);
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
// The last entries of PineNote, each with a copy sign: a click puts its words, or its files, on the clipboard.
const COPY = nativeImage.createFromBuffer(Buffer.from('iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAAk0lEQVR4AeyWQQ6AIAwEqy/DlxlfJj/D3SZypQk1ctimVQ7tspkD6W4/hwyIgAisT6C1VlA3KiupVd7nJ0LgRHMfwHk2qUVN14kY4IBtSeG3mrmmISIG0PZdyoAIiIAIiIAIiIAIRAhUriNZCyG1UK6Jv0UMXGjsAzjPJrWo6TpDA1gFK+pAZSW1aCJmwLsmPqPRBwAA///CTQ9LAAAABklEQVQDAHM0pkEVDEM5AAAAAElFTkSuQmCC', 'base64'), {scaleFactor: 2});
function copySign() {
  if (nativeTheme.shouldUseDarkColors) return COPY;
  const dots = COPY.toBitmap({scaleFactor: 2});
  for (let i = 0; i < dots.length; i += 4) dots[i] = dots[i + 1] = dots[i + 2] = 0;
  return nativeImage.createFromBitmap(dots, {width: 32, height: 32, scaleFactor: 2});
}
async function copyEntry(item) {
  if (item.text?.trim()) clipboard.writeText(item.text);
  else await ask('/local/copy', {id: item.id});
  widget?.webContents.send('fire', 'copy');
  note('Copied');
}
let entries = [];
function widgetMenu(mutes, standing) {
  const sign = copySign();
  return Menu.buildFromTemplate([
    ...(entries.length ? entries.map(i => ({label: plain((i.title || i.text || 'Entry').replace(/\s+/g, ' ').trim()), icon: sign, click: () => void copyEntry(i).catch(e => note(e.message))})) : [{label: 'PineNote has no entries to show', enabled: false}]),
    {type: 'separator'}, {label: 'Options', submenu: optionsMenu(mutes, standing)}]);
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
ipcMain.handle('stand:song', async e => {
  if (!from(e, voice)) return null;
  const s = await ask('/local/voice/song');
  return {name: s.name, data: await fs.promises.readFile(s.path)};
});
ipcMain.on('orb:press', (e, press) => { if (from(e, widget) && Object.hasOwn(PRESS, press)) void perform(state.tasks[press]).catch(x => note(x.message)); });
ipcMain.on('orb:menu', async e => {
  if (!from(e, widget)) return;
  const soon = route => Promise.race([ask(route).catch(() => null), new Promise(r => setTimeout(r, 600, null))]);
  const [mutes, standing, last] = await Promise.all([soon('/local/mute'), soon('/local/voice'), soon('/notebook/pages?limit=20')]);
  if (last?.items) entries = last.items.slice(0, 20);
  if (widget && !widget.isDestroyed()) widgetMenu(mutes, standing).popup({window: widget});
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
  if (argv.includes('--quit')) { widget?.destroy(); widget = null; voice?.destroy(); voice = null; voiceTurn++; return notebook ? undefined : app.quit(); }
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
      {label: 'View', submenu: [{role: 'reload', accelerator: 'F5'}, {role: 'zoomIn'}, {role: 'zoomIn', accelerator: 'CommandOrControl+=', visible: false}, {role: 'zoomOut'}, {role: 'resetZoom'}, {role: 'togglefullscreen'}, {role: 'close', accelerator: 'CommandOrControl+W'}]}]));
    const allowed = new Set(['media', 'display-capture', 'clipboard-read', 'clipboard-sanitized-write', 'fullscreen', 'notifications', 'local-fonts']);
    session.defaultSession.setDisplayMediaRequestHandler(capture);
    const speaks = (page, what) => !!voice && page === voice.webContents && ['media', 'speaker-selection'].includes(what);
    session.defaultSession.setPermissionRequestHandler((page, what, done, about) => done(speaks(page, what) || what === 'fullscreen' || allowed.has(what) && page === notebook?.webContents && ours(about.requestingUrl || page.getURL())));
    session.defaultSession.setPermissionCheckHandler((page, what, origin) => speaks(page, what) || allowed.has(what) && ours(origin));
    for (const change of ['display-removed', 'display-metrics-changed']) screen.on(change, () => { if (widget && !drag) widget.setBounds(corner()); });
    told(process.argv);
    // A new version was installed: start it, once nothing is open that would be lost.
    const own = fs.statSync(__filename).mtimeMs;
    setInterval(() => { try { if (!notebook && (widget || voice) && !drag && fs.statSync(__filename).mtimeMs !== own) { app.relaunch({args: process.argv.slice(1).filter(a => !a.startsWith('--')).concat(widget ? '--widget=on' : [], voice ? '--voice' : [])}); app.exit(0); } } catch {} }, 30000).unref?.();
  });
}
