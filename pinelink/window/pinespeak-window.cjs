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
// The computer report is a program of its own, so that it opens while an older widget or PineNote is still running.
if (process.argv.includes('--report')) {
  app.setPath('userData', path.join(HOME, 'report-data'));
  app.setAppUserModelId('PineSpeak.Report');
  let report = null;
  const front = () => { if (!report || report.isDestroyed()) return; if (report.isMinimized()) report.restore(); report.show(); report.moveTop(); report.focus(); };
  if (!app.requestSingleInstanceLock()) { app.quit(); return; }
  app.on('second-instance', front);
  app.on('window-all-closed', () => app.quit());
  void app.whenReady().then(() => {
    Menu.setApplicationMenu(null);
    const f = path.join(HOME, 'pine.ico');
    report = new BrowserWindow({width: 1360, height: 860, minWidth: 720, minHeight: 520, show: false, title: 'Computer report', icon: fs.existsSync(f) ? nativeImage.createFromPath(f) : undefined, backgroundColor: '#0f1512',
      titleBarStyle: 'hidden', titleBarOverlay: {color: '#0f1512', symbolColor: '#e9f1eb', height: 38}, webPreferences: {contextIsolation: true, sandbox: true, nodeIntegration: false}});
    report.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
    report.webContents.on('will-navigate', (e, url) => { if (url !== SITE + '/report') e.preventDefault(); });
    report.webContents.on('did-fail-load', (e, code, text, url, main) => { if (main && code !== -3) setTimeout(() => { if (!report.isDestroyed()) void report.loadURL(SITE + '/report').catch(() => {}); }, 2000); });
    report.webContents.on('before-input-event', (e, k) => { if (k.type === 'keyDown' && k.key === 'Escape') report.close(); });
    report.once('ready-to-show', front);
    void report.loadURL(SITE + '/report').catch(() => {});
  });
  return;
}

const STORE = path.join(HOME, 'widget.json');
const PRESS = {click: 'Click', double: 'Double-click', triple: 'Triple-click', shift: 'Shift+Click', ctrl: 'Ctrl+Click', alt: 'Alt+Click'};
const TASKS = [['capture', 'Repeat capture'], ['casual', 'Casual speak on or off'], ['notebook', 'Open PineNote'], ['document', 'Open the casual speak document'], ['new', 'Start a new document'],
  ['watch', 'Watch mode on or off'], ['dictation', 'Nabu dictation on or off'], ['sync', 'Fetch new recordings'], ['none', 'Nothing']];
const WHEEL = {plain: 'Wheel', shift: 'Shift+Wheel', ctrl: 'Ctrl+Wheel', alt: 'Alt+Wheel'};
// The lists of PineNote the wheel can go through.
const LISTS = [['all', 'All requests'], ['board', 'PineShare'], ['ideas', 'Idea board'], ['projects', 'By project'], ['requests', 'General requests'], ['commands', 'Commands'], ['reminders', 'Reminders'], ['updated', 'Recently updated'], ['stagefright', 'StageFright'], ['none', 'Nothing']];
const listName = id => LISTS.find(x => x[0] === id)?.[1] || '';
const SIZES = [[72, 'Small'], [104, 'Medium'], [144, 'Large'], [196, 'Extra large']];
const LEAST = 40, MOST = 420;  // a corner can be dragged to any size between
const NEW = {on: false, startup: true, size: 104, top: true, clock: true, x: null, y: null, seen: 0,
  tasks: {click: {do: 'casual'}, double: {do: 'none'}, triple: {do: 'none'}, shift: {do: 'capture'}, ctrl: {do: 'document'}, alt: {do: 'new'}}, wheel: {plain: 'all', shift: 'board', ctrl: 'ideas', alt: 'reminders'}};
function read() {
  let kept = {};
  try { kept = JSON.parse(fs.readFileSync(STORE, 'utf8')) || {}; } catch {}
  if (kept.tasks?.shift?.do === 'notebook' && !kept.capture) kept.tasks = {...kept.tasks, shift: {do: 'capture'}};  // once: Repeat capture came with Shift+Click
  kept.capture = true;
  const s = {...NEW, ...kept, tasks: {...NEW.tasks, ...kept.tasks}};
  s.wheel = Object.fromEntries(Object.entries(NEW.wheel).map(([k, d]) => [k, listName(kept.wheel?.[k]) ? kept.wheel[k] : d]));
  if (!Number.isFinite(s.size)) s.size = NEW.size;
  s.size = Math.round(Math.min(MOST, Math.max(LEAST, s.size)));
  return s;
}
let state = read(), widget = null, hand = null, notebook = null, now = {}, commands = [], timer = null, reached = true, missed = 0;
function keep(change) {
  state = {...state, ...change};
  try { fs.mkdirSync(HOME, {recursive: true}); fs.writeFileSync(STORE + '.new', JSON.stringify(state)); fs.renameSync(STORE + '.new', STORE); } catch (e) { console.warn(e.message); }
  notebook?.webContents.send('widget', shown());
}
const shown = () => ({on: !!widget, startup: state.startup});

async function ask(route, body, ms = 12000) {
  const r = await fetch(API + route, {method: body ? 'POST' : 'GET', headers: body ? {'Content-Type': 'application/json'} : {}, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(ms)});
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
// Only this program decides where PineNote is and how large: as the person left it. Kept while it is moved, and before it closes.
let placing = null;
function keepPlace() {
  clearTimeout(placing); placing = null;
  const w = notebook; if (!w || w.isDestroyed() || !w.isVisible() || w.isMinimized() || w.isFullScreen()) return;
  const full = w.isMaximized(), b = screen.dipToScreenRect(null, full ? w.getNormalBounds() : w.getBounds()), file = path.join(HOME, 'notebook-window.txt');  // set side by side counts as it is, not as it was before
  try { fs.writeFileSync(file + '.new', [b.x, b.y, b.x + b.width, b.y + b.height, full ? 1 : 0].join(' ')); fs.renameSync(file + '.new', file); } catch (e) { console.warn(e.message); }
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
    // Over a player of another site the page itself hears nothing of the click.
    if (p.frame && p.frame !== page.mainFrame) return void page.executeJavaScript(`window.filmMenuAt?.(${Math.round(p.x)},${Math.round(p.y)})`).catch(() => {});
    const items = p.dictionarySuggestions.map(word => ({label: word, click: () => page.replaceMisspelling(word)}));
    if (p.mediaType === 'image' || p.mediaType === 'canvas') items.push({label: 'Copy image', enabled: p.hasImageContents !== false, click: () => page.copyImageAt(p.x, p.y)});
    if (p.misspelledWord) items.push(...(items.length ? [] : [{label: 'No suggestions', enabled: false}]), {label: 'Add to dictionary', click: () => page.session.addWordToSpellCheckerDictionary(p.misspelledWord)}, {type: 'separator'});
    if (p.isEditable) items.push({role: 'cut', label: 'Cut', enabled: p.editFlags.canCut}, {role: 'copy', label: 'Copy', enabled: p.editFlags.canCopy}, {role: 'paste', label: 'Paste', enabled: p.editFlags.canPaste});
    else if (p.selectionText) items.push({role: 'copy', label: 'Copy'});
    if (items.length) Menu.buildFromTemplate(items).popup({window: w});
  });
  for (const moved of ['resize', 'move', 'maximize', 'unmaximize']) w.on(moved, () => { clearTimeout(placing); placing = setTimeout(keepPlace, 400); });
  w.on('close', keepPlace);
  w.on('closed', () => { clearTimeout(placing); notebook = null; leave(); });
  void w.loadURL(SITE + '/notebook').catch(() => {});
}

// ---- the widget
const ROOM = 1.9;  // the window is larger than the box, for what flies out of it
const full = () => state.size + 2 * Math.round((Math.max(state.size * ROOM, 190) - state.size) / 2);  // and wide enough for the words below the box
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
  w.setIgnoreMouseEvents(true);
  w.webContents.on('will-navigate', e => e.preventDefault());
  w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  w.webContents.on('did-finish-load', () => { setup(); tell(); });
  w.once('ready-to-show', () => { if (!w.isDestroyed()) { w.showInactive(); hand?.showInactive(); } });
  w.on('closed', () => { if (widget === w) { widget = null; if (hand && !hand.isDestroyed()) hand.destroy(); hand = null; clearInterval(drag); drag = null; listen(false); panel?.destroy(); panel = null; hideCard(); card?.destroy(); card = null; } clearTimeout(timer); notebook?.webContents.send('widget', shown()); leave(); });
  const three = [path.join(__dirname, 'vendor', 'three.min.js'), path.join(HOME, 'vendor', 'three.min.js')].find(f => fs.existsSync(f));
  // The hand lies on the picture: as large as the box, and never lets a click through. A process of its own takes them.
  const h = hand = new BrowserWindow({...palm(), show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, minWidth: 1, minHeight: 1,
    skipTaskbar: true, focusable: false, alwaysOnTop: state.top, parent: w, title: 'PineSpeak widget, mouse', icon: icon(), backgroundColor: '#00000000',
    webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false}});
  if (state.top) h.setAlwaysOnTop(true, 'floating');
  h.webContents.on('will-navigate', e => e.preventDefault());
  h.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  h.on('page-title-updated', e => e.preventDefault());
  h.webContents.on('did-finish-load', () => { sized(); setup(); });
  h.webContents.on('render-process-gone', () => { if (!h.isDestroyed()) h.reload(); });
  void h.loadFile(path.join(__dirname, 'pinespeak-widget.html'), {query: {hand: '1'}});
  void w.loadFile(path.join(__dirname, 'pinespeak-widget.html'), {query: {three: three ? require('node:url').pathToFileURL(three).href : ''}});
  void watch();
  void ask('/commands').then(r => { commands = (r.items || []).filter(c => c.enabled); }).catch(() => {});
}
// Where the hand lies: the box in the middle of the picture's window.
function grip(b = widget.getBounds()) { return {x: Math.round(b.x + (b.width - state.size) / 2), y: Math.round(b.y + (b.height - state.size) / 2), width: state.size, height: state.size}; }
// The hand reaches a little past the box, so its edges and corners are easy to take hold of.
// While an update waits and the mouse is on the widget, it reaches as far as the red ring round the box, which can be clicked.
const ringOf = s => ({thin: Math.max(10, Math.round(s * .12)), wide: Math.max(16, Math.round(s * .2))});
const past = () => due && !renewing && hovered ? ringOf(state.size).wide + 2 : 8;
function palm(b) { const g = grip(b), p = past(); return {x: g.x - p, y: g.y - p, width: g.width + 2 * p, height: g.height + 2 * p}; }
function put(b) { if (!widget || widget.isDestroyed()) return; widget.setBounds(b); if (hand && !hand.isDestroyed()) hand.setBounds(palm(b)); }
// These act on the first click even when a second one could follow: they can be taken back, or do no harm.
const QUICK = new Set(['casual', 'none', 'notebook', 'document', 'sync']);
let doubleClick = 500;  // as set in Windows; some people need more time than others
if (process.platform === 'win32') require('node:child_process').execFile('reg', ['query', 'HKCU\\Control Panel\\Mouse', '/v', 'DoubleClickSpeed'], {windowsHide: true}, (e, out) => { const n = Number(/REG_SZ\s+(\d+)/.exec(out || '')?.[1]); if (n) { doubleClick = Math.min(1500, Math.max(200, n)); setup(); } });
const setup = () => {
  const s = {size: state.size, past: past(), ring: due && !renewing && hovered, ...ringOf(state.size), wait: doubleClick, entry: cardUp, most: cardUp ? 1 : state.tasks.triple.do !== 'none' ? 3 : state.tasks.double.do !== 'none' ? 2 : 1, quick: {click: cardUp || QUICK.has(state.tasks.click.do), double: QUICK.has(state.tasks.double.do)}};
  for (const w of [widget, hand]) if (w && !w.isDestroyed()) w.webContents.send('setup', s);
};
let fetched = 0, keyed = false, onIt = null;
// The widget never takes the keyboard from the window you work in, so F5 is listened for only while the mouse is
// moving over it, or was a moment ago.
function listen(on) {
  if (on === keyed) return;
  keyed = on ? globalShortcut.register('F5', () => void rebuildAll()) : (globalShortcut.unregister('F5'), false);
  clearInterval(onIt); onIt = null; pasteKey();
  if (keyed) onIt = setInterval(() => {  // should the mouse have left unseen
    const p = screen.getCursorScreenPoint(), b = hand && !hand.isDestroyed() ? hand.getBounds() : null;
    if (!b || p.x < b.x || p.y < b.y || p.x > b.x + b.width || p.y > b.y + b.height) over(false);
  }, 1000);
}
// Ctrl+V over the widget shares what is on the clipboard. Dictated words are typed with that same key, so it is left
// alone while something is recorded and until the words have surely arrived.
let pastes = false, spokeAt = 0, sharedAt = 0;
function pasteKey() {
  if (speaking() || now.doing?.pendant?.step && now.doing.pendant.age < 5 || now.doing?.nabu?.step && now.doing.nabu.age < 5) spokeAt = Date.now();
  const on = keyed && Date.now() - spokeAt > 5000;
  if (on === pastes) return;
  pastes = on ? globalShortcut.register('CommandOrControl+V', () => { if (Date.now() - sharedAt > 900) void shareClipboard(); sharedAt = Date.now(); }) : (globalShortcut.unregister('CommandOrControl+V'), false);  // held down, it is still one paste
}
const look = l => { if (widget && !widget.isDestroyed()) widget.webContents.send('look', l); };
// The mouse on the widget makes this computer the one the pendant and Nabu type into, and looks for them until they answer.
let seek = 0;
async function reach() {
  const mine = ++seek; let said = '', was = '', since = Date.now();
  look({link: 'seeking'});
  while (mine === seek && hovered && widget) {
    const got = await ask('/local/here', {}).catch(() => null);
    if (mine !== seek || !widget) return;
    const pendant = !!got?.pendant?.connected, ready = pendant && got.already_active === true, late = Date.now() - since > 6000;
    const link = ready ? 'ready' : late ? 'lost' : 'seeking';
    if (link !== was) { was = link; look({link}); if (ready) widget.webContents.send('fire', 'link'); }
    const text = ready ? got.nabu?.ready ? 'Pendant and Nabu ready' : got.nabu?.reason === 'mode' ? 'Pendant ready, Nabu dictation is off' : 'Pendant ready, Nabu is not'
      : !got ? late ? 'Spark is not answering' : 'Connecting' : !pendant ? late ? 'Pendant not found: is it on and nearby?' : 'Looking for the pendant' : late ? 'The pendant is there, but its button is not linked' : 'Linking the pendant';
    if (text !== said && Date.now() - sharedAt > 3500) { said = text; note(text); }
    await new Promise(r => setTimeout(r, ready ? 5000 : pendant ? 500 : 1500));
  }
}
function over(on) {
  const came = on && !hovered;
  if (on !== hovered) ring({hovered: on});
  if (came) void reach(); else if (!on) { seek++; look({link: ''}); }
  look({hover: on}); listen(on);
  if (on) { makePanel(); makeCard(); if (Date.now() - fetched > 15000) { fetched = Date.now(); void refresh(); } }
}
const tell = () => { if (widget && !widget.isDestroyed()) widget.webContents.send('now', {...now, reached, locked: lockText(), due, renewing, soon: queued}); };
// What screenshots are locked on to, for the line below the widget.
let lock = null, lockAt = 0;
const lockText = () => !lock ? '' : lock.kind === 'region' ? 'Locked on to a region' : lock.lost ? lock.name + ' is closed or minimized' : 'Locked on to ' + lock.name;
const lockFrom = m => { lock = m?.screenshot ? m.area || null : null; lockAt = Date.now(); };
async function watch() {
  clearTimeout(timer);
  if (!widget) return;
  if (Date.now() - lockAt > 4000) { lockAt = Date.now(); void ask('/local/mute').then(lockFrom).catch(() => {}); }
  try { const got = await ask('/notebook/casual'); now = wanted === null ? got : {...got, on: wanted, devices: now.devices}; reached = true; missed = 0; } catch { reached = ++missed < 3; }  // one late answer is not worth a message
  if (!widget) return;
  tell(); void lookForUpdate(); countPresses(); pasteKey();
  if (queued && reached && !speaking()) { queued = false; void rebuildAll(); }
  const busy = ['listening', 'pause', 'transcribing'].includes(now.doing?.pendant?.step) || ['listening', 'pause', 'transcribing'].includes(now.doing?.nabu?.step) && now.doing.nabu.age < 75;
  timer = setTimeout(watch, !reached ? 5000 : busy ? 200 : 600);
}
// A press on the pendant's button while it records: said here at once, as the pendant itself only buzzes.
let counted = null;
function countPresses() {
  const m = now.doing?.pendant?.marks; if (!m) return;
  const n = m.ages?.length || 0, before = counted; counted = {session: m.session, n};
  if (!before || before.session !== m.session || n <= before.n || now.doing.pendant.step !== 'listening') return;
  widget?.webContents.send('fire', 'double'); if (now.split) note('Request ' + (n + 1));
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
      if (m.settings?.style === 'off' && !m.anxiety && !m.preview && !m.trying && !heard.trying) { w.close(); return; }
      known = m.known; w.webContents.send('voice', {anxiety: m.anxiety, cue: m.cue, recording: m.recording, settings: m.settings, preview: m.preview, trying: m.trying});
    } catch {
      // Without PineLink nothing says that a recording ended: your own voice comes back.
      if (++misses === 2 && !w.isDestroyed()) w.webContents.send('voice', {recording: false, anxiety: null});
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
// Casual speak shows its new state at once. Spark hears about it right after, and the last click counts.
let wanted = null, switching = false, before = null;
async function casual(on) {
  wanted = on; now = {...now, on}; tell(); note('Casual speak: ' + (on ? 'on' : 'off'));
  if (switching) return;
  switching = true;
  try {
    while (wanted !== null) { const w = wanted, got = await ask('/notebook/casual', {do: w ? 'on' : 'off'}); if (wanted === w) { wanted = null; now = {...now, ...got}; } }
    tell();
    if (now.on && now.devices?.length === 1) note('Casual speak: only ' + (now.devices[0] === 'nabu' ? 'Nabu' : 'the pendant'));
  } catch (x) { wanted = null; void watch(); throw x; } finally { switching = false; }
}
// ---- repeat capture: every screenshot is of one window or one region, until it is stopped
const AREA = data => `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none';script-src 'unsafe-inline';style-src 'unsafe-inline'"><style>
html,body{margin:0;height:100%;overflow:hidden;cursor:crosshair;user-select:none;font:13px "Segoe UI",sans-serif;color:#e9f1eb;background:#080e0b59}
#b{position:fixed;display:none;box-sizing:border-box;border:2px solid #8fdcb0;background:#8fdcb01f}#b.on{display:block}#b.drawn{background:none;box-shadow:0 0 0 9999px #080e0b66}
.t{position:fixed;padding:6px 11px;background:#161e19;border:1px solid #47614f;border-radius:6px;white-space:nowrap;pointer-events:none}#n{display:none}#h{top:24px;left:50%;transform:translateX(-50%);font-size:14px;padding:10px 16px}
</style><div id="b"></div><div class="t" id="n"></div><div class="t" id="h"></div><script>
const D=${JSON.stringify(data).replace(/</g, '\\u003c')},b=document.getElementById('b'),n=document.getElementById('n'),h=document.getElementById('h'),R=10;let from=null,over=null,drawn=null;
h.textContent=D.once?'Draw a region, or click a window. Esc goes back':'Click a window to lock on to it, or draw a region. '+(D.locked?'Esc stops the repeat capture of '+D.locked:'Esc closes this');
const lines=k=>[0,k?innerHeight:innerWidth].concat(...D.items.map(o=>k?[o.sides[1]?o.y:null,o.sides[3]?o.y+o.h:null]:[o.sides[0]?o.x:null,o.sides[2]?o.x+o.w:null])).filter(v=>v!==null);
const snap=(v,k,free)=>free?v:lines(k).reduce((best,l)=>Math.abs(l-v)<Math.min(R,Math.abs(best-v)||R)||best===v&&Math.abs(l-v)<R?l:best,v);
const show=(x,y,w,t,text,cls)=>{b.className='on '+cls;Object.assign(b.style,{left:x+'px',top:y+'px',width:w+'px',height:t+'px'});n.style.display='block';n.textContent=text;const s=n.getBoundingClientRect();n.style.left=Math.max(6,Math.min(innerWidth-s.width-6,x+8))+'px';n.style.top=Math.max(6,Math.min(innerHeight-s.height-6,y+8))+'px';};
const hide=()=>{b.className='';n.style.display='none';},size=(w,t)=>Math.round(w*D.scale)+' \u00D7 '+Math.round(t*D.scale);
const find=e=>D.items.find(o=>e.clientX>=o.x&&e.clientX<o.x+o.w&&e.clientY>=o.y&&e.clientY<o.y+o.h);
onpointermove=e=>{if(!from){over=find(e);if(over)show(over.x,over.y,over.w,over.h,over.name+'  '+size(over.w,over.h),'');else hide();return;}
 if(!drawn&&Math.hypot(e.clientX-from.x,e.clientY-from.y)<6)return;const x0=snap(from.x,0,e.altKey),y0=snap(from.y,1,e.altKey),x1=snap(Math.max(0,Math.min(innerWidth,e.clientX)),0,e.altKey),y1=snap(Math.max(0,Math.min(innerHeight,e.clientY)),1,e.altKey);
 drawn={x:Math.min(x0,x1),y:Math.min(y0,y1),w:Math.abs(x1-x0),h:Math.abs(y1-y0)};show(drawn.x,drawn.y,drawn.w,drawn.h,'Region  '+size(drawn.w,drawn.h),'drawn');};
onpointerdown=e=>{if(e.button){area.done(null);return;}document.documentElement.setPointerCapture(e.pointerId);over=find(e);from={x:e.clientX,y:e.clientY};drawn=null;};
onpointerup=e=>{if(!from)return;from=null;if(drawn){if(drawn.w>=16&&drawn.h>=16)area.done({region:drawn});else{drawn=null;hide();}}else if(over)area.done({hwnd:over.hwnd});};
onpointerleave=()=>{if(!from)hide();};onkeydown=e=>{if(e.key==='Escape')area.done(null);};oncontextmenu=e=>e.preventDefault();
</script>`;
let picking = null;
async function setArea(area) {
  const m = await ask('/local/mute', area ? {area, screenshot: true} : {area: false});
  lockFrom(m); tell(); note(area ? lockText() : 'Repeat capture is released');
}
async function pickArea() {
  if (picking) return picking();
  note('Repeat capture: choose a window or region');
  const [{items}, mutes] = await Promise.all([ask('/local/windows'), ask('/local/mute')]);
  if (picking) return;
  const got = await chooseArea(items, {locked: mutes.area ? mutes.area.name || 'a region' : ''});
  if (got || got === null && mutes.area) await setArea(got);
}
// A veil over every screen, to draw a region on or click a window.
async function chooseArea(items, words) {
  let finish = null;  // of this choice only: a veil may report late that it is gone
  const veils = screen.getAllDisplays().map(d => {
    const w = new BrowserWindow({...d.bounds, show: false, frame: false, transparent: true, hasShadow: false, resizable: false, movable: false, minimizable: false, maximizable: false, fullscreenable: false, enableLargerThanScreen: true, skipTaskbar: true, alwaysOnTop: true, title: 'PineSpeak capture', backgroundColor: '#00000000',
      webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false}});
    w.setAlwaysOnTop(true, 'screen-saver');
    w.webContents.on('will-navigate', e => e.preventDefault());
    w.webContents.on('render-process-gone', () => finish?.()); w.on('closed', () => finish?.());  // never left waiting for a veil that is gone; the lock stays
    const here = items.map(o => { const r = screen.screenToDipRect(null, {x: o.left, y: o.top, width: o.width, height: o.height}); return {hwnd: o.hwnd, name: o.name, sides: o.sides, x: r.x - d.bounds.x, y: r.y - d.bounds.y, w: r.width, h: r.height}; });
    w.webContents.once('did-finish-load', () => { if (w.isDestroyed()) return; w.setBounds(d.bounds); w.show(); if (d.id === screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).id) w.focus(); });
    void w.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(AREA({items: here, scale: d.scaleFactor, ...words})));
    return {w, d};
  });
  const got = await new Promise(done => {
    picking = finish = done;
    globalShortcut.register('Escape', () => done(null));
    for (const {w, d} of veils) w.webContents.ipc.on('area:done', (e, a) => {
      if (Number.isInteger(a?.hwnd)) return done({kind: 'window', hwnd: a.hwnd});
      const r = a?.region;
      if (!r || ![r.x, r.y, r.w, r.h].every(Number.isFinite)) return done(null);
      const p = screen.dipToScreenRect(w, {x: Math.round(d.bounds.x + r.x), y: Math.round(d.bounds.y + r.y), width: Math.round(r.w), height: Math.round(r.h)});
      done({kind: 'region', left: p.x, top: p.y, width: p.width, height: p.height});
    });
  });
  picking = null; globalShortcut.unregister('Escape');
  for (const {w} of veils) if (!w.isDestroyed()) w.destroy();
  return got;
}
// One picture of the screen for the page: PineNote steps aside while it is drawn, and is back as soon as it is taken.
async function snip() {
  if (picking || !notebook) return null;
  const mine = notebook;
  let got = null;
  mine.hide();
  try {
    const {items} = await ask('/local/windows');
    if (picking) return null;
    got = await chooseArea(items, {once: true});
    if (got) { await new Promise(r => setTimeout(r, 90)); await ask('/local/snip', {area: got}); }  // the veil is off the screen by then
  } finally { if (!mine.isDestroyed()) { mine.show(); mine.focus(); } }
  if (!got) return null;
  const r = await fetch(API + '/local/snip', {signal: AbortSignal.timeout(20000)});
  if (!r.ok) throw Error('The picture did not arrive');
  return r.arrayBuffer();
}
// What the widget was asked to do and what came of it: kept on this PC, so that a click that did nothing can be found.
const CLICKS = path.join(HOME, 'widget-clicks.log');
function jot(text) {
  try {
    if (!jot.trimmed) { jot.trimmed = true; const old = fs.existsSync(CLICKS) ? fs.readFileSync(CLICKS, 'utf8').split('\n') : []; if (old.length > 300) fs.writeFileSync(CLICKS, old.slice(-150).join('\n')); }
    fs.appendFileSync(CLICKS, new Date().toISOString() + ' ' + text + '\n');
  } catch {}
}
async function perform(task) {
  before = null;
  if (task.do === 'none') return;
  if (task.do === 'notebook') { if (!notebook) note('Opening PineNote'); return openNotebook(); }
  if (task.do === 'capture') return pickArea();
  if (task.do === 'casual') { before = !!now.on; return casual(!now.on); }
  note({new: 'Starting a new document', watch: 'Switching watch mode', dictation: 'Switching Nabu dictation', sync: 'Fetching new recordings', command: 'Sending: ' + task.text}[task.do] || 'Working');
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
const STANDINS = [['random', 'Random'], ['off', 'Off'], ['radio', 'Pine Box DJ'], ['wah', 'Nanny'], ['brr', 'Brr brr brr'], ['robot', 'Broken robot'], ['melody', 'Gentle melody'], ['chorus', 'Ambient chorus'], ['tinkle', 'Tinkle'], ['chord', 'HiChord'], ['lofi', 'Lo-fi beat'], ['hiphop', 'Hip-hop beat'], ['dubstep', 'Dubstep beat'], ['violin', 'Somber violin'], ['songs', 'Parts of my songs'], ['file', 'A sound of mine'], ['silence', 'Silence']];
// An entry of PineNote on the clipboard: its words, or its files.
async function copyEntry(item) {
  if (item.text?.trim() && !item.files) clipboard.writeText(item.text);
  else await ask('/local/copy', {id: item.id, whole: true, text: item.text || ''}, 60000);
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
const send = () => { if (panel && !panel.isDestroyed() && loaded === panel) panel.webContents.send('list', {...first, kinds, faces: {programs: faces.programs, products: faces.products, people: faces.people || {}}}); };
const NARROW = {person: id => '&q=' + encodeURIComponent('person:"' + id.replace(/["\\]/g, '\\$&') + '"'), view: id => '&view=' + encodeURIComponent(id), product: id => '&project=' + encodeURIComponent(id),
  program: id => '&q=' + encodeURIComponent('program:"' + id.replace(/["\\]/g, '\\$&') + '"'), project: id => '&q=' + encodeURIComponent('project:"' + id.replace(/["\\]/g, '\\$&') + '"')};
async function block(by, offset) {
  const got = await ask('/notebook/pages?limit=' + BLOCK + '&offset=' + offset + (by ? NARROW[by.kind](by.id) : ''));
  const items = got.items.filter(i => !i.failed).map(i => ({id: i.id, title: i.title, text: i.text, app: i.where?.app || i.app, person: i.where?.person || '', folder: i.where?.project || '', projects: i.projects, idea: !!i.idea, reminder: !!i.reminder}));
  for (const i of items) given.set(i.id, i);
  return {items, next: offset + got.items.length, end: !got.items.length || offset + got.items.length >= got.total};
}
async function refresh() {
  await Promise.all([block(null, 0).then(got => { first = got; }).catch(() => {}), ask('/notebook/kinds').then(k => { kinds = k; }).catch(() => {}),
    Date.now() - faces.at < 300000 ? null : Promise.all([soon('/notebook/programs', 4000), soon('/notebook/projects', 4000), soon('/notebook/people', 4000)]).then(([programs, products, people]) => {
      if (programs?.items && products?.items) faces = {people: people?.items || faces.people || {}, programs: programs.items, products: products.items.map(p => ({id: p.id, name: p.name, icon: p.icon || ''})), at: Date.now()};
    })].map(p => p?.then(send)));
}
const LIST = path.join(__dirname, 'pinespeak-menu.html');
function makePanel() {
  if (panel || !fs.existsSync(LIST)) return;
  const w = panel = new BrowserWindow({...box, show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, alwaysOnTop: true,
    title: 'PineNote entries', icon: icon(), backgroundColor: '#00000000', webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false}});
  w.on('page-title-updated', e => e.preventDefault());  // never PineNote's title: it is found by that
  w.setAlwaysOnTop(true, 'floating');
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

// ---- rolling the wheel over the widget: one entry of PineNote at a time beside it, with its clock, and a click copies it.
// PineNote itself draws the entry (its address ends in #card), so it looks there as it does here.
let card = null, cardReady = false, cardUp = false, cardAt = null, cardSize = null, cardWatch = null, cardSince = 0, cardHeld = 0, waiting = 0, cardList = 'all';
function makeCard() {
  if (card) return;
  const w = card = new BrowserWindow({...cardPlace([480, 300]).box, show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, focusable: false, alwaysOnTop: true,
    title: 'PineNote entry', icon: icon(), backgroundColor: '#00000000', webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false}});
  cardReady = false; cardAt = null; cardSince = Date.now();
  w.on('page-title-updated', e => e.preventDefault());  // never PineNote's title: it is found by that
  w.setAlwaysOnTop(true, 'floating');
  w.webContents.on('will-navigate', e => e.preventDefault());
  w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  const failed = () => { if (card === w) { hideCard(); card = null; if (!w.isDestroyed()) w.destroy(); } };  // the next time the mouse comes it is tried again
  w.webContents.on('did-fail-load', (e, code, text, url, main) => { if (main && code !== -3) failed(); });
  w.webContents.on('render-process-gone', failed);
  w.on('closed', () => { if (card === w) { card = null; hideCard(); } });
  void w.loadURL(SITE + '/notebook#card').catch(() => {});
}
const cardSend = data => { if (card && !card.isDestroyed() && cardReady) card.webContents.send('card', data); };
function cardPlace([w, h] = cardSize) {  // to the right of the box, or to the left where there is no room
  const g = grip(), a = screen.getDisplayMatching(g).workArea, gap = Math.max(12, past() + 4), right = g.x + g.width + gap;
  const left = right + w > a.x + a.width && g.x - gap - w >= a.x;
  return {left, high: a.height - 12, box: {x: Math.round(left ? g.x - gap - w : Math.min(right, a.x + a.width - w)), y: Math.round(Math.max(a.y + 6, Math.min(g.y, a.y + a.height - 6 - h))), width: w, height: h}};
}
function turnCard(by, key) {  // over the entry itself, without a key, the list that is shown goes on
  if (!widget || sizing || drag || panel?.isVisible()) return;
  const list = key in WHEEL ? state.wheel[key] : cardList;
  if (list === 'none') return;
  if (list !== cardList) { cardList = list; cardAt = null; waiting = 0; }
  makeCard();
  if (!cardUp) {
    cardUp = true; setup(); let away = 0;
    clearInterval(cardWatch);
    cardWatch = setInterval(() => {  // it stays while the mouse is on the widget or on the entry
      const p = screen.getCursorScreenPoint(), on = (w, m) => { if (!w || w.isDestroyed() || !w.isVisible()) return false; const b = w.getBounds(); return p.x >= b.x - m && p.y >= b.y - m && p.x < b.x + b.width + m && p.y < b.y + b.height + m; };
      away = Date.now() - cardHeld < 60000 || on(hand, 2) || on(card, 14) ? 0 : away + 1;
      if (away > 2) hideCard();
    }, 120);
  }
  if (!cardReady) { waiting += by; note('Opening your entries'); return; }
  const {left, high} = cardPlace([480, 100]);
  cardSend({by, view: cardList, clock: state.clock, left, high});
}
function hideCard() {
  clearInterval(cardWatch); cardWatch = null; waiting = 0;
  if (!cardUp) return;
  cardUp = false; cardAt = null; cardSize = null; cardHeld = 0; setup();
  if (!card || card.isDestroyed()) return;
  card.hide(); cardSend({closed: true});
  if (Date.now() - cardSince > 600000) { cardReady = false; cardSince = Date.now(); card.webContents.reload(); }  // PineNote may be newer by now
}
async function copyCard() {
  if (!cardUp || !cardAt?.id) return;
  const id = cardAt.id;
  await copyEntry(cardAt);
  cardSend({copied: id});
}
ipcMain.on('orb:turn', (e, by, key) => { if (from(e, hand) && Number.isInteger(by) && Math.abs(by) <= 5) turnCard(by, String(key)); });
ipcMain.on('card:turn', (e, by, key) => { if (from(e, card) && cardUp && Number.isInteger(by) && Math.abs(by) <= 5) turnCard(by, key === 'plain' ? '' : String(key)); });
ipcMain.on('card:ready', e => { if (!from(e, card)) return; cardReady = true; if (cardUp) turnCard(waiting); waiting = 0; });
ipcMain.on('card:now', (e, id, text, files) => { if (from(e, card)) cardAt = {id, text, files}; });
ipcMain.on('card:copy', e => { if (from(e, card)) void copyCard().catch(x => note(x.message)); });
// Words marked in the entry shown go to the clipboard at once, as they are written there.
ipcMain.on('card:part', (e, text, html, n) => {
  if (!from(e, card) || !cardUp || typeof text !== 'string' || typeof html !== 'string' || !text.trim() && !/<img/i.test(html) || html.length > 20e6) return;
  clipboard.write({text, html});
  cardSend({part: true}); widget?.webContents.send('fire', 'copy'); note(n > 1 ? n + ' pieces copied to the clipboard' : 'Copied to the clipboard');
});
// While words are being marked the mouse may leave the entry.
ipcMain.on('card:hold', (e, on) => { if (from(e, card)) cardHeld = on === true ? Date.now() : 0; });
ipcMain.on('card:size', (e, w, h) => {
  if (!from(e, card) || !cardUp || !widget || ![w, h].every(Number.isFinite)) return;
  cardSize = [Math.min(900, Math.max(100, Math.round(w))), Math.min(4000, Math.max(40, Math.round(h)))];
  card.setBounds(cardPlace().box);
  if (!card.isVisible()) { card.showInactive(); card.setBounds(cardPlace().box); }  // a window that was never shown may forget its place
});

// ---- the red ring: something newer is there than what runs. Clicked, it does what F5 does.
let due = false, renewing = false, hovered = false, queued = false, lookedAt = 0;
// This program may have been replaced on the disk while it goes on running.
const MINE = ['pinespeak-window.cjs', 'pinespeak-widget.html', 'pinespeak-widget-preload.cjs', 'pinespeak-voice.html', 'pinespeak-menu.html'];
const mine = () => MINE.map(f => { try { return fs.readFileSync(path.join(__dirname, f), 'latin1'); } catch { return ''; } }).join('\0');
const started = mine();
const speaking = () => ['listening', 'pause', 'transcribing'].includes(now.doing?.pendant?.step) || ['listening', 'pause', 'transcribing'].includes(now.doing?.nabu?.step) && now.doing.nabu.age < 75;
function ring(change) {
  const was = past(); ({due, renewing, hovered} = {due, renewing, hovered, ...change});
  if (!widget || widget.isDestroyed()) return;
  if (was !== past() && hand && !hand.isDestroyed() && !sizing) hand.setBounds(palm());
  if (!sizing) setup();
  tell();
}
async function lookForUpdate() {
  if (Date.now() - lookedAt < 15000 || renewing) return;
  lookedAt = Date.now(); let found = false, replaced = '';
  try { found = (await ask('/local/update')).waiting === true; } catch { if (due) return; }  // PineLink is older, or away
  try { replaced = mine(); } catch {}
  found ||= replaced !== started;
  if (found !== due && !renewing) { ring({due: found}); if (found) note('An update is ready'); }
}
ipcMain.on('orb:renew', e => {
  if (!from(e, hand) || !due || renewing) return;
  if (speaking()) { queued = true; tell(); return; }
  void rebuildAll();
});
// PineNote does the rebuild when it is open; the widget follows it.
async function followRebuild() {
  const began = Date.now(); ring({renewing: true});
  while (Date.now() - began < 330000) {
    await new Promise(r => setTimeout(r, 1500));
    try { const r = await ask('/local/rebuild'); if (r.done && Date.now() - began > 5000) break; } catch {}
  }
  lookedAt = 0; ring({renewing: false});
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
  if (notebook) { if (notebook.isMinimized()) notebook.restore(); notebook.show(); notebook.webContents.send('rebuild'); if (!renewing) void followRebuild(); return; }
  if (rebuilding) return;
  rebuilding = true; ring({renewing: true});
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
  } catch (e) { if (due && /still dictating/.test(e.message)) queued = true; else note(e.message); }
  rebuilding = false; ring({renewing: false});
}
function anxietyMenu(got) {
  if (!got?.supported) return [];
  const pick = sound => () => void ask('/local/anxiety', {sound}).catch(e => note(e.message));
  const last = (key, kind) => () => void ask('/local/anxiety', {[key]: kind, ...(kind === 'none' ? {} : {hear: key})}).catch(e => note(e.message));
  return [{type: 'separator'}, {label: 'Anxiety sound', submenu: [{label: 'Off', type: 'radio', checked: !got.settings.sound, click: pick('')},
    ...got.sounds.map(s => ({label: plain(s.name), type: 'radio', checked: s.id === got.settings.sound, click: pick(s.id)})),
    {type: 'separator'}, ...[['over', 'When the recording stops'], ['done', 'As your words are typed']].map(([key, label]) => ({label, enabled: !!got.settings.sound, submenu: [...[['roll', 'Drumroll'], ['drums', 'Two drum hits'], ['buzzer', 'Buzzer'], ['bell', 'Bell'], ['none', 'Nothing']], ...got.sounds.map(s => [s.id, plain(s.name)])]
      .map(([k, label]) => ({label, type: 'radio', checked: got.settings[key] === k, click: last(key, k)}))})),
    {type: 'separator'}, {label: 'From a link...', click: () => { const link = clipboard.readText().trim(); openAt({anxiety: /^https?:\/\/\S+\.\S+$/i.test(link) ? link : ' '}); }}, {label: 'Settings...', click: () => openAt({anxiety: ''})}]}];
}
function optionsMenu(mutes, standing, nerves) {
  const mute = (label, key) => ({label, type: 'checkbox', checked: mutes[key] === true, click: m => void ask('/local/mute', {[key]: m.checked}).catch(e => note(e.message))});
  const go = (label, task) => ({label, click: () => void perform(task).catch(e => note(e.message))});
  // Repeat capture first: released, locked on to again, or on to something else.
  const area = mutes?.area, act = run => () => void run().catch(e => note(e.message));
  const repeat = typeof mutes?.screenshot !== 'boolean' ? [] : [
    ...(area ? [{label: 'Repeat capture: ' + (area.lost ? plain(area.name) + ' is closed or minimized' : 'locked on to ' + plain(area.name || 'a region')), enabled: false}, {label: 'Release it', click: act(() => setArea(false))}]
      : mutes.area_before ? [{label: 'Lock repeat capture on to ' + plain(mutes.area_before) + ' again', click: act(() => setArea('again'))}] : []),
    {label: area ? 'Lock on to something else...' : 'Repeat capture: choose a window or region...', click: act(pickArea)}, {type: 'separator'}];
  return [
    ...repeat, {label: 'What I say', enabled: false},
    ...[['Is typed into the window I am in', []], ['Goes into one document: every device', ['pendant', 'nabu']], ['Goes into one document: only Nabu', ['nabu']], ['Goes into one document: only the pendant', ['pendant']]].map(([label, devices]) =>
      ({label, type: 'radio', checked: String(now.on ? now.devices || ['pendant', 'nabu'] : []) === String(devices), click: () => void perform({do: 'devices', devices}).catch(e => note(e.message))})),
    ...(typeof now.split === 'boolean' ? [{type: 'separator'}, {label: "The pendant's button, pressed while I speak, starts a new request", type: 'checkbox', checked: now.split, click: m => void ask('/notebook/casual', {do: m.checked ? 'split' : 'whole'}).then(g => { now = {...now, split: g.split}; note(g.split ? 'Press the pendant while you speak: a new request' : 'Each recording is one request'); }).catch(e => note(e.message))}] : []),
    {type: 'separator'},
    {...go('Open the document' + (now.words ? ' (' + now.words.toLocaleString('en-US') + (now.words === 1 ? ' word)' : ' words)') : ''), {do: 'document'}), enabled: !!now.page}, go('Start a new document', {do: 'new'}), go('Open PineNote', {do: 'notebook'}),
    {label: 'Paste into PineShare', accelerator: 'Ctrl+V', registerAccelerator: false, click: () => void shareClipboard()},
    {type: 'separator'},
    ...Object.entries(PRESS).map(([k, label]) => ({label: label + ':  ' + plain(taskName(state.tasks[k])), submenu: chooser(k)})),
    {type: 'separator'},
    {label: 'Size', submenu: [...SIZES.map(([n, label]) => ({label, type: 'radio', checked: n === state.size, click: () => resize(n)})), {type: 'separator'}, {label: 'Now ' + state.size + ' × ' + state.size + '. Drag a corner for any size', enabled: false}]},
    ...Object.entries(WHEEL).map(([k, label]) => ({label: label + ':  ' + listName(state.wheel[k]), submenu: LISTS.map(([id, name]) => ({label: name, type: 'radio', checked: state.wheel[k] === id, click: () => keep({wheel: {...state.wheel, [k]: id}})}))})),
    {label: 'Rolling the wheel shows', submenu: [[true, 'The clock, the title and the text'], [false, 'Only the title and the text']].map(([on, label]) => ({label, type: 'radio', checked: state.clock === on, click: () => keep({clock: on})}))},
    {label: 'Always on top', type: 'checkbox', checked: state.top, click: m => { keep({top: m.checked}); widget?.setAlwaysOnTop(m.checked, 'floating'); hand?.setAlwaysOnTop(m.checked, 'floating'); }},
    {label: 'Show when Windows starts', type: 'checkbox', checked: state.startup, click: m => keep({startup: m.checked})},
    ...anxietyMenu(nerves),
    ...(mutes?.supported && typeof mutes.microphone === 'boolean' ? [{type: 'separator'}, ...(typeof mutes.screenshot === 'boolean' ? [{label: 'Screenshot with each prompt', submenu: [mute('On', 'screenshot'), {type: 'separator'}, ...(mutes.screenshot_when ? [...[['start', 'As I begin to speak'], ['press', "Only when I press the pendant's button while I speak"]].map(([k, label]) =>
      ({label, type: 'radio', checked: mutes.screenshot_when === k, click: () => void ask('/local/mute', {screenshot_when: k}).catch(e => note(e.message))})), {type: 'separator'}] : []), ...[['paste', 'Paste it right after the words'], ['copy', 'Leave it on the clipboard'], ['keep', 'Only keep it on the page'], ['draw', 'Open it to crop and draw']].map(([k, label]) =>
      ({label, type: 'radio', checked: mutes.screenshot_then === k, click: () => void ask('/local/mute', {screenshot_then: k}).catch(e => note(e.message))}))]}] : []), mute('Mute while recording', 'enabled'), mute('Mute microphone while recording', 'microphone'), ...(typeof mutes.document === 'boolean' ? [mute('Speak into the open document', 'document')] : []), ...(typeof mutes.sound_name === 'boolean' ? [mute('Show the name of the sound', 'sound_name')] : []), ...(standing?.supported ? [{label: 'Others hear instead', submenu: [...(typeof standing.settings.talkback === 'boolean' ? [{label: 'Talkback: I hear it too', type: 'checkbox', checked: standing.settings.talkback, click: m => void ask('/local/voice', {talkback: m.checked}).catch(e => note(e.message))}] : []), ...(typeof standing.settings.tinkle === 'boolean' ? [{label: 'Add tinkling to the sound', type: 'checkbox', checked: standing.settings.tinkle || standing.settings.style === 'tinkle', enabled: !['off', 'silence', 'tinkle'].includes(standing.settings.style), click: m => void ask('/local/voice', {tinkle: m.checked}).catch(e => note(e.message))}] : []), {label: 'In every program', type: 'checkbox', checked: standing.settings.everywhere === true, click: m => void ask('/local/voice', {everywhere: m.checked}).catch(e => note(e.message))}, ...(typeof standing.settings.level === 'number' ? [{label: 'Volume: ' + (standing.settings.level === 1 ? 'as loud as my voice' : Math.round(standing.settings.level * 100) + ' % of my voice') + '...', click: () => openLevel(standing.settings.level)}] : []), {type: 'separator'}, ...STANDINS.flatMap(([id, label]) => [{label, type: 'radio', checked: standing.settings.style === id && !(id === 'file' && standing.clip), click: () => void ask('/local/voice', {style: id}).catch(e => note(e.message))},
      ...(id === 'off' ? (standing.clips || []).map(c => ({label: plain(c.name), type: 'radio', checked: standing.settings.style === 'file' && standing.clip === c.id, click: () => void ask('/local/voice', {clip: c.id}).catch(e => note(e.message))})) : [])]),
    ...(standing.clips ? [{type: 'separator'}, {label: 'From a link...', click: () => { const link = clipboard.readText().trim(); openAt({anxiety: /^https?:\/\/\S+\.\S+$/i.test(link) ? link : ' ', others: true}); }}] : [])]}] : [])] : []),
    {type: 'separator'}, {label: 'Rebuild everything', accelerator: 'F5', registerAccelerator: false, click: () => void rebuildAll()},
    {type: 'separator'}, {label: 'Hide the widget', click: () => switchWidget('off')}];
}
function resize(size) {
  if (!widget || widget.isDestroyed()) return keep({size});
  const g = grip(), mid = {x: g.x + g.width / 2, y: g.y + g.height / 2};
  settle({x: Math.round(mid.x - size / 2), y: Math.round(mid.y - size / 2), size});
}
// The box is to be here, this large. Kept on its screen, and kept for the next time.
function settle(b) {
  state.size = b.size; const s = full(), edge = (s - b.size) / 2; state.x = Math.round(b.x - edge); state.y = Math.round(b.y - edge);
  put(corner()); const at = widget.getBounds(); keep({size: b.size, x: at.x, y: at.y}); setup();
}

const from = (e, w) => w && !w.isDestroyed() && e.sender === w.webContents && e.senderFrame === e.sender.mainFrame;
ipcMain.handle('window:clipboard', (e, value) => {
  if (!from(e, notebook) || !ours(e.senderFrame.url)) throw Error('This window cannot write to the clipboard');
  return require('./pinespeak-clipboard.cjs').write(clipboard, nativeImage, value);
});
// The names of your projects, tags and corrected words are never misspelled.
ipcMain.on('window:words', async (e, words) => {
  if (!from(e, notebook) || !Array.isArray(words)) return;
  try {
    const page = e.sender.session, have = new Set(await page.listWordsInSpellCheckerDictionary());
    for (const w of words.slice(0, 6000)) if (typeof w === 'string' && /^[\p{L}\p{M}\p{N}'\u2019.-]{2,60}$/u.test(w) && !have.has(w)) page.addWordToSpellCheckerDictionary(w);
  } catch (x) { console.warn(x.message); }
});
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
ipcMain.handle('window:snip', async e => { if (!from(e, notebook)) return null; try { return {png: await snip()}; } catch (x) { return {wrong: x.message}; } });
ipcMain.handle('widget:state', e => from(e, notebook) ? shown() : null);
ipcMain.handle('widget:switch', (e, want) => { if (from(e, notebook) && ['on', 'off', 'toggle'].includes(want)) switchWidget(want); return shown(); });
ipcMain.handle('widget:startup', (e, on) => { if (from(e, notebook)) keep({startup: on === true}); return shown(); });
ipcMain.on('orb:over', (e, on) => { if (from(e, hand)) over(on === true); });
ipcMain.on('orb:at', (e, x, y) => { if (from(e, hand) && Number.isFinite(x) && Number.isFinite(y)) look({at: [Math.max(-1.5, Math.min(1.5, x)), Math.max(-1.5, Math.min(1.5, y))]}); });
ipcMain.on('orb:look', (e, l) => { if (from(e, hand) && l?.down === true) jot('pressed'); if (from(e, hand)) look(typeof l?.down === 'boolean' ? {down: l.down} : typeof l?.ring === 'boolean' ? {ring: l.ring} : {drop: l?.drop === true}); });
ipcMain.on('orb:fire', (e, kind) => { if (from(e, hand)) widget?.webContents.send('fire', kind); });
ipcMain.on('orb:unread', e => { if (from(e, hand)) note('That could not be read'); });
ipcMain.on('orb:undo', e => { if (from(e, hand) && before !== null) { const b = before; before = null; void casual(b).catch(x => note(x.message)); } });
// Something of PineNote is asked for from the widget. A window that is still opening asks for it itself, once it is ready.
let wish = null;
function openAt(what) { wish = what; openNotebook(); if (notebook?.listening) { notebook.webContents.send('open', wish); wish = null; } }
ipcMain.on('window:listening', e => { if (!notebook || e.sender !== notebook.webContents) return; notebook.listening = true; if (wish) { e.sender.send('open', wish); wish = null; } });
ipcMain.on('stand:ready', e => { if (from(e, voice)) void followRecording(voice); });
ipcMain.on('stand:status', (e, s) => { if (from(e, voice)) { heard = s || {}; void ask('/local/voice/status', heard).catch(() => {}); } });
let levelling = false;  // one at a time: a late picture of the sound is worth nothing
ipcMain.on('stand:level', (e, bars) => {
  if (!from(e, voice) || levelling || !Array.isArray(bars)) return;
  levelling = true;
  void ask('/local/voice/level', {bars}).catch(() => {}).finally(() => { levelling = false; });
});
// Pine Box radio, straight from the station. The connection stays open while it is the chosen sound, so that it is there at once.
let tuned = null;
ipcMain.on('stand:radio', (e, on) => {
  if (!from(e, voice)) return;
  if (!on) { tuned?.abort(); tuned = null; return; }
  if (!tuned) void hearRadio(voice, tuned = new AbortController());
});
async function hearRadio(w, mine) {
  while (tuned === mine && !w.isDestroyed()) {
    try {
      const r = await fetch(API + '/notebook/radio/live', {signal: mine.signal});
      if (!r.ok || !r.body) throw Error('The station answered ' + r.status);
      for await (const part of r.body) { if (tuned !== mine || w.isDestroyed()) break; w.webContents.send('radio', part); }
    } catch { /* tried again below */ }
    if (tuned === mine) await new Promise(r => setTimeout(r, 1000));
  }
  mine.abort(); if (tuned === mine) tuned = null;
}
ipcMain.handle('stand:anxiety', async (e, id) => from(e, voice) ? fs.promises.readFile((await ask('/local/anxiety/path' + (/^[0-9a-f]{12}$/.test(id) ? '?id=' + id : ''))).path).then(b => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength)) : null);
ipcMain.handle('stand:song', async e => {
  if (!from(e, voice)) return null;
  const s = await ask('/local/voice/song');
  return {name: s.name, data: await fs.promises.readFile(s.path)};
});
ipcMain.on('orb:press', (e, press) => { if (!from(e, hand) || !Object.hasOwn(PRESS, press)) return; if (cardUp) { jot('copy the entry shown'); return void copyCard().catch(x => note(x.message)); } const task = state.tasks[press]; jot(press + ': ' + task.do); void perform(task).then(() => jot('  done, casual speak ' + (now.on ? 'on' : 'off')), x => { jot('  ' + x.message); note(x.message); }); });
ipcMain.on('orb:menu', async e => {
  if (!from(e, hand)) return;
  hideCard();
  if (fs.existsSync(LIST)) return openPanel();
  // An older Pine Box did not bring the list along. A rebuild (in Options) does.
  const [mutes, standing, nerves] = await Promise.all([soon('/local/mute'), soon('/local/voice'), soon('/local/anxiety')]);
  if (widget && !widget.isDestroyed()) Menu.buildFromTemplate(optionsMenu(mutes, standing, nerves)).popup({window: hand || widget});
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
ipcMain.on('list:close', e => { if (from(e, panel)) panel.hide(); else if (from(e, dial)) dial.destroy(); });
// The volume of what others hear. A menu of Windows cannot hold a slider, so it opens one where the menu was.
let dial = null, dialled = null, dialling = false;
function openLevel(level) {
  dial?.destroy();
  const size = {width: 320, height: 100}, p = screen.getCursorScreenPoint(), a = screen.getDisplayNearestPoint(p).workArea;
  const w = dial = new BrowserWindow({...size, x: Math.round(Math.max(a.x, Math.min(p.x - 40, a.x + a.width - size.width))), y: Math.round(Math.max(a.y, Math.min(p.y - 30, a.y + a.height - size.height))),
    show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, title: 'PineSpeak volume', icon: icon(), backgroundColor: '#00000000',
    webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false}});
  w.setAlwaysOnTop(true, 'floating');
  w.on('page-title-updated', e => e.preventDefault());
  w.webContents.on('will-navigate', e => e.preventDefault());
  w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
  w.webContents.on('did-finish-load', () => { w.webContents.send('level', level); w.show(); w.focus(); });
  w.on('blur', () => { if (!w.isDestroyed()) w.destroy(); });
  w.on('closed', () => { if (dial === w) dial = null; });
  void w.loadFile(LIST, {hash: 'level'});
}
ipcMain.on('list:level', async (e, v) => {
  if (!from(e, dial) || !(v >= 0 && v <= 1)) return;
  dialled = v; if (dialling) return;
  dialling = true;
  try { while (dialled !== null) { const level = dialled; dialled = null; await ask('/local/voice', {level}); } } catch (x) { note(x.message); } finally { dialling = false; }
});
ipcMain.on('list:rebuild', e => { if (from(e, panel)) void rebuildAll(); });
ipcMain.on('list:options', async (e, x, y) => {
  if (!from(e, panel) || chosen || ![x, y].every(Number.isFinite)) return;
  chosen = true;
  const [mutes, standing, nerves] = await Promise.all([soon('/local/mute'), soon('/local/voice'), soon('/local/anxiety')]);
  if (!panel || panel.isDestroyed()) { chosen = false; return; }
  Menu.buildFromTemplate(optionsMenu(mutes, standing, nerves)).popup({window: panel, x: Math.round(x), y: Math.round(y), callback: () => { chosen = false; if (panel && !panel.isDestroyed()) panel.hide(); }});
});
// Export: PineNote as a program for a Mac. Spark makes it, and it lands in Downloads.
let exporting = false;
async function exportApp(kind) {
  if (exporting) return note('Already making one');
  exporting = true;
  try {
    let now = await ask('/local/export', {kind}), said = '';
    while (now.busy) { if (now.step !== said) note((said = now.step) + '...'); await new Promise(r => setTimeout(r, 800)); now = await ask('/local/export'); }
    if (now.error) throw Error(now.error);
    note('In your Downloads folder');
  } finally { exporting = false; }
}
function exportMenu(address) {
  const make = kind => () => void exportApp(kind).catch(e => note(e.message));
  return [
    {label: 'PineNote for a Mac on my PineNet...', click: make('net')},
    {label: 'PineNote for somebody else, with a notebook of its own...', click: make('own')},
    ...(address ? [{type: 'separator'}, {label: 'Copy the line that installs it on a Mac', click: () => { clipboard.writeText(`curl ${address}/install | bash`); note('Copied. Paste it into Terminal on the Mac'); }}] : [])];
}
ipcMain.on('list:exports', async (e, x, y) => {
  if (!from(e, panel) || chosen || ![x, y].every(Number.isFinite)) return;
  chosen = true;
  const got = await soon('/notebook/apps');
  if (!panel || panel.isDestroyed()) { chosen = false; return; }
  Menu.buildFromTemplate(exportMenu(/^http:\/\/[\w.:-]+$/.test(got?.address || '') ? got.address.slice(7) : '')).popup({window: panel, x: Math.round(x), y: Math.round(y), callback: () => { chosen = false; if (panel && !panel.isDestroyed()) panel.hide(); }});
});
ipcMain.on('window:back', e => { e.returnValue = from(e, notebook) ? back : null; if (from(e, notebook)) back = null; });
ipcMain.handle('window:restart', (e, kept) => {
  if (!from(e, notebook)) return false;
  // The new window opens where this one is, as big as this one.
  keepPlace();
  try {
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
  if (!from(e, hand)) return;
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
// Whatever is on the clipboard: files as they are, words, or a picture.
async function shareClipboard() {
  try {
    const copied = await ask('/local/share-copied', {});
    if (copied.name) { widget?.webContents.send('fire', 'drop'); return note('To PineShare: ' + copied.name); }
    const html = clipboard.readHTML(), picture = clipboard.readImage(), link = /<img[^>]+src="(https?:[^"]+)"/i.exec(html)?.[1]?.replace(/&amp;/g, '&') || '';
    let text = clipboard.readText();
    if (!text.trim() && picture.isEmpty()) text = html.replace(/<(style|script)[\s\S]*?<\/\1>/gi, '').replace(/<br[^>]*>|<\/(p|div|li|tr|h\d)>/gi, '\n').replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&amp;/g, '&');
    const file = (name, data, from) => share('/send/file?' + new URLSearchParams({name, ...(from ? {from} : {})}), data, 'application/octet-stream');
    const at = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace('T', ' ').replace(/:/g, '.');
    const drawn = !picture.isEmpty() && (!text.trim() || /^https?:\/\/\S+$/.test(text.trim())), long = text.length > 1500000;
    if (!drawn && !text.trim()) throw Error(clipboard.availableFormats().length ? 'What is on the clipboard cannot be shared' : 'There is nothing on the clipboard');
    widget?.webContents.send('fire', 'drop'); note('To PineShare: ' + (drawn ? 'the picture' : /^https?:\/\/\S+$/.test(text.trim()) ? 'the link' : 'the text'));
    if (drawn) await file('Picture ' + at + '.png', picture.toPNG(), link || text.trim());
    else if (long) await file('Text ' + at + '.txt', Buffer.from(text, 'utf8'));
    else await share('/send', JSON.stringify({text}), 'application/json');
  } catch (x) { note(/fetch failed/.test(x.message) ? 'PineLink is not answering' : x.message); }
}
let drag = null;
const follow = (each, done) => {  // the cursor, until the button is let go
  const began = Date.now(); clearInterval(drag);
  drag = setInterval(() => {
    if (!widget || widget.isDestroyed() || Date.now() - began > 60000) { clearInterval(drag); drag = null; if (widget && !widget.isDestroyed()) done?.(); return; }
    each(screen.getCursorScreenPoint());
  }, 7);
};
// Where the button went down: the mouse has moved on a little before it counts as dragging.
const pressed = (x, y) => { const p = screen.getCursorScreenPoint(), off = n => Number.isFinite(n) && Math.abs(n) < 200 ? n : 0; return {x: p.x - off(x), y: p.y - off(y)}; };
ipcMain.on('orb:drag', (e, on, x, y) => {
  if (!from(e, hand)) return;
  hideCard(); sized(); clearInterval(drag); drag = null;
  if (!on) { const b = widget.getBounds(); return keep({x: b.x, y: b.y}); }
  const a = pressed(x, y), b = widget.getBounds(), s = full();
  follow(p => put({x: b.x + p.x - a.x, y: b.y + p.y - a.y, width: s, height: s}));
});
// A corner is dragged: the one across from it stays where it is. Close to the size of another small widget on the
// desktop it takes exactly that size. Meanwhile the picture's window is large enough for any size, so nothing jumps.
let sizing = null;
function sized() {
  if (!sizing) return;
  clearInterval(drag); drag = null;
  const {box} = sizing; sizing = null; settle(box);
}
ipcMain.on('orb:size', (e, corner, x, y) => {
  if (!from(e, hand)) return;
  if (corner === null) return sized();
  if (!['nw', 'ne', 'sw', 'se'].includes(corner)) return;
  hideCard(); sized();  // one whose end was never heard of
  const g = grip(), east = corner[1] === 'e', south = corner[0] === 's', a = pressed(x, y);
  const fixed = {x: east ? g.x : g.x + g.width, y: south ? g.y : g.y + g.height}, reach = Math.round(MOST * 1.5), stage = {x: fixed.x - reach, y: fixed.y - reach, width: reach * 2, height: reach * 2};
  const mine = sizing = {box: {x: g.x, y: g.y, size: g.width}, near: []};
  ask('/local/widgets').then(r => { mine.near = (r.items || []).map(n => { const d = screen.screenToDipRect(null, n); return {name: n.name, sizes: [...new Set([d.width, d.height])]}; }); }).catch(() => {});
  let first = true, told = '';
  follow(p => {
    const dx = (p.x - a.x) * (east ? 1 : -1), dy = (p.y - a.y) * (south ? 1 : -1); let size = Math.round(Math.min(MOST, Math.max(LEAST, g.width + (Math.abs(dx) > Math.abs(dy) ? dx : dy)))), as = null;
    for (const n of mine.near) for (const s of n.sizes) if (Math.abs(s - size) <= 5 && s >= LEAST && s <= MOST && (!as || Math.abs(s - size) < Math.abs(as.size - size))) as = {name: n.name, size: s};
    if (as) size = as.size;
    const now = size + (as?.name || ''); if (now === told) return;
    told = now; state.size = size;
    mine.box = {x: east ? fixed.x : fixed.x - size, y: south ? fixed.y : fixed.y - size, size};
    widget.webContents.send('setup', {size, at: {x: mine.box.x + size / 2 - stage.x, y: mine.box.y + size / 2 - stage.y}, say: size + ' × ' + size + (as ? ', the same as ' + as.name : '')});
    if (first) { first = false; widget.setBounds(stage); }
  }, sized);
});

function leave() { if (!widget && !notebook && !voice && !process.env.PINESPEAK_STAY) app.quit(); }
function told(argv) {
  if (argv.includes('--quit')) { panel?.destroy(); panel = null; listen(false); hand?.destroy(); hand = null; widget?.destroy(); widget = null; voice?.destroy(); voice = null; voiceTurn++; return notebook ? undefined : app.quit(); }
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
    for (const change of ['display-removed', 'display-metrics-changed']) screen.on(change, () => { if (widget && !drag) put(corner()); });
    try { const b = JSON.parse(fs.readFileSync(BACK, 'utf8')); fs.rmSync(BACK); if (process.argv.includes('--notebook') && Date.now() - b.at < 60000) back = b.kept; } catch {}
    told(process.argv);
    // A new version was installed: start it, once nothing is open that would be lost.
    const own = fs.statSync(__filename).mtimeMs;
    setInterval(() => { try { if (!notebook && !rebuilding && (widget || voice) && !drag && fs.statSync(__filename).mtimeMs !== own) restart([]); } catch {} }, 30000).unref?.();
  });
}
