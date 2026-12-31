'use strict';
// PineNote for the Mac. pine.json says which one it is: "net" joins the PineNet of the house, "own" keeps a notebook on this Mac.
const {app, BrowserWindow, Menu, Tray, clipboard, dialog, ipcMain, nativeImage, powerMonitor, screen, session, shell, systemPreferences} = require('electron');
const {spawn} = require('node:child_process'), {pathToFileURL} = require('node:url');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), crypto = require('node:crypto');
const {Link} = require('./link.cjs'), typist = require('./typist.cjs');
const PINE = JSON.parse(fs.readFileSync(path.join(__dirname, 'pine.json'), 'utf8')), OWN = PINE.mode === 'own', MAC = process.platform === 'darwin', NAME = 'PineNote';
app.setName(NAME);
if (OWN) app.setPath('userData', path.join(app.getPath('appData'), 'PineNote Notebook'));
if (process.env.PINENOTE_HOME) app.setPath('userData', process.env.PINENOTE_HOME);
if (!app.requestSingleInstanceLock()) app.exit(0);
// The page may use the microphone although it comes without a certificate from the house's own network.
if (!OWN) app.commandLine.appendSwitch('unsafely-treat-insecure-origin-as-secure', PINE.addresses.join(','));

const file = () => path.join(app.getPath('userData'), 'pinenote.json');
let state = {}, base = null, link = null, book = null, widget = null, hand = null, tray = null, server = null, quitting = false, now = {}, trusted = true;
const load = () => { try { state = JSON.parse(fs.readFileSync(file(), 'utf8')); } catch { state = {}; } state = {size: 104, widget: true, ...state}; if (!state.instance) keep({instance: crypto.randomBytes(24).toString('hex')}); };
const keep = more => { Object.assign(state, more); try { fs.mkdirSync(path.dirname(file()), {recursive: true}); fs.writeFileSync(file() + '.new', JSON.stringify(state)); fs.renameSync(file() + '.new', file()); } catch (e) { console.warn(e.message); } };
const alive = w => w && !w.isDestroyed(), note = text => { if (alive(widget)) widget.webContents.send('note', String(text).slice(0, 160)); };
const guard = work => () => void Promise.resolve().then(work).catch(e => note(e.message));

// ---- PineNote
const ours = url => { try { return !!base && new URL(url).origin === new URL(base).origin; } catch { return false; } };
function openBook() {
  if (alive(book)) { if (book.isMinimized()) book.restore(); book.show(); book.focus(); return; }
  const b = state.place, seen = b && screen.getAllDisplays().some(d => b.x < d.workArea.x + d.workArea.width - 80 && b.x + b.width > d.workArea.x + 80 && b.y >= d.workArea.y - 10 && b.y < d.workArea.y + d.workArea.height - 80);
  const w = book = new BrowserWindow({width: 1280, height: 860, ...(seen ? b : {}), minWidth: 380, minHeight: 420, title: NAME, backgroundColor: '#0f1713', webPreferences: {preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, spellcheck: true}});
  const page = w.webContents;
  page.setWindowOpenHandler(({url}) => { if (url === 'about:blank' || ours(url.replace(/^blob:/, ''))) return {action: 'allow', overrideBrowserWindowOptions: {backgroundColor: '#0f1713', webPreferences: {preload: undefined}}}; if (/^(https?|mailto):/i.test(url)) void shell.openExternal(url); return {action: 'deny'}; });
  page.on('will-navigate', (e, url) => { if (!ours(url)) { e.preventDefault(); if (/^(https?|mailto):/i.test(url)) void shell.openExternal(url); } });
  // The page saves what is being written before the window closes.
  page.on('will-prevent-unload', e => { if (w.closing) return e.preventDefault(); w.closing = true; setTimeout(() => { if (!w.isDestroyed()) w.close(); }, 700); setTimeout(() => { w.closing = false; }, 5000); });
  page.on('did-fail-load', (e, code, text, url, main) => { if (main && code !== -3 && ours(url)) void show(text); });
  let late; const place = () => { clearTimeout(late); late = setTimeout(() => { if (!w.isDestroyed() && !w.isMinimized() && !w.isFullScreen()) keep({place: w.getBounds()}); }, 400); };
  w.on('move', place); w.on('resize', place); w.on('closed', () => { clearTimeout(late); if (book === w) book = null; });
  void show();
}
let trying = null, why = '';
async function show(problem) {
  if (!alive(book)) return;
  clearTimeout(trying);
  if (problem) base = OWN ? base : null;
  if (await find()) { if (alive(book)) await book.loadURL(base + '/notebook').catch(() => {}); return; }
  if (!alive(book)) return;
  await book.loadFile(path.join(__dirname, 'lost.html'), {query: {...(OWN ? {own: '1'} : {}), why}}).catch(() => {});
  if (!OWN) trying = setTimeout(async () => { if (await find()) void show(); else again(); }, 4000);
}
const again = () => { clearTimeout(trying); trying = setTimeout(async () => { if (await find()) void show(); else again(); }, 4000); };
// Where Spark is: by its address, and by its name should the address have changed.
async function find() {
  if (base) return base;
  if (OWN) return null;
  for (const at of PINE.addresses) {
    try { const got = await new Link({base: at, key: () => null}).ask('GET', '/healthz', undefined, 2500); if (got.status === 200) { base = at; if (link) link.base = at; else { await comeIn().catch(e => console.error(e)); join(); } status({reached: true, joined: !!await cookie()}); return base; } }
    catch (e) { why = `${at.replace('http://', '')}: ${{EHOSTUNREACH: 'macOS does not let PineNote reach the network, or Spark is off', ENOTFOUND: 'this name is not known here', ECONNREFUSED: 'Spark is there, but PineNote on the network is switched off', ETIMEDOUT: 'no answer'}[e.code] || e.message}`; }
  }
  return null;
}
ipcMain.on('mac:again', e => { if (alive(book) && e.sender === book.webContents) void show(); });
ipcMain.on('mac:settings', e => { if (alive(book) && e.sender === book.webContents) void shell.openExternal('x-apple.systempreferences:com.apple.preference.security?Privacy_LocalNetwork'); });

// ---- a notebook of its own
async function ownNotebook() {
  const python = path.join(process.resourcesPath, 'python', 'bin', 'python3'), start = path.join(process.resourcesPath, 'notebook', 'serve.py');
  server = spawn(process.env.PINENOTE_PYTHON || python, [process.env.PINENOTE_SERVE || start, path.join(app.getPath('userData'), 'notebook')], {stdio: ['pipe', 'pipe', 'pipe'], env: {...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONNOUSERSITE: '1', PYTHONUTF8: '1', PYTHONPATH: ''}});
  let errors = ''; server.stderr.on('data', d => { errors = (errors + d).slice(-4000); });
  const told = await new Promise((done, fail) => {
    let out = ''; const late = setTimeout(() => fail(Error('It took too long')), 60000);
    server.stdout.on('data', d => { out += d; const end = out.indexOf('\n'); if (end >= 0) { clearTimeout(late); try { done(JSON.parse(out.slice(0, end))); } catch (e) { fail(e); } out = ''; server.stdout.removeAllListeners('data'); server.stdout.resume(); } });
    server.on('error', fail); server.on('exit', () => { clearTimeout(late); fail(Error(errors.trim().split('\n').pop() || 'It ended by itself')); });
  });
  server.on('exit', () => { if (!quitting) { base = null; why = 'It ended by itself. Quit PineNote and open it again.'; void show('ended'); } });
  await session.defaultSession.cookies.set({url: told.at, name: 'pinenote', value: told.key, httpOnly: true, sameSite: 'strict'});
  base = told.at;
}

// ---- the PineNet
// How it goes is kept in a file, which the installer reads, and told to Spark whenever it changes: that is how a problem is found.
let last = '';
function status(more = {}) {
  Object.assign(status.now ||= {reached: false, joined: false, typing: false, error: ''}, more, {typing: allowed()});
  const said = JSON.stringify(status.now); if (OWN || said === last) return; last = said;
  try { fs.writeFileSync(path.join(app.getPath('userData'), 'status.json'), JSON.stringify(status.now, null, 1)); } catch {}
  console.log(new Date().toISOString(), said);
  if (base) void tellSpark(status.now.error ? 'app-error' : 'app', !status.now.error, `PineNote ${PINE.mark}, macOS ${process.getSystemVersion()}, ${process.arch}\n${status.now.error ? 'PROBLEM: ' + status.now.error + '\n' : ''}${said}`);
}
const tellSpark = (step, ok, text) => fetch(base + '/install/report?' + new URLSearchParams({ok: ok ? '1' : '0', step, name: os.hostname().replace(/\.local$/, '').replace(/[^A-Za-z0-9 ._-]/g, '').slice(0, 60)}), {method: 'POST', body: text.split(os.homedir()).join('~').slice(-60000), signal: AbortSignal.timeout(8000)}).catch(() => {});
for (const kind of ['uncaughtException', 'unhandledRejection']) process.on(kind, e => { console.error(e); if (!OWN) status({error: String(e?.stack || e).slice(0, 3000)}); });
app.on('child-process-gone', (e, d) => { if (!quitting && !OWN && d.reason !== 'clean-exit' && d.reason !== 'killed') status({error: `${d.type} ended: ${d.reason} ${d.exitCode}`}); });
// A code given to the installer lets this Mac in without typing it again.
async function comeIn() {
  const at = path.join(app.getPath('userData'), 'join'); let code = '';
  try { code = fs.readFileSync(at, 'utf8').trim(); fs.unlinkSync(at); } catch { return; }
  if (!/^\d{6}$/.test(code) || await cookie()) return;
  const r = await fetch(base + '/api/v1/pinespeak/notebook/share/join', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({code, name: 'Mac: ' + os.hostname().replace(/\.local$/, '').slice(0, 50)}), signal: AbortSignal.timeout(8000)});
  const key = /pinenote=([^;]+)/.exec(r.headers.getSetCookie().join(';'))?.[1];
  if (!r.ok || !key) { status({error: 'The code was not accepted: ' + r.status}); return; }
  await session.defaultSession.cookies.set({url: base, name: 'pinenote', value: key, httpOnly: true, sameSite: 'strict', expirationDate: Date.now() / 1000 + 400 * 86400}); await session.defaultSession.cookies.flushStore();
}
// The same installer brings a newer PineNote. It ends this one and starts the new one.
let newer = false;
async function renew(now) {
  const mark = base && await fetch(base + '/install/version', {signal: AbortSignal.timeout(8000)}).then(r => r.ok ? r.text() : '').catch(() => ''); newer = !!mark && mark.trim() !== PINE.mark;
  if (!now) return;
  if (!newer) return note('PineNote is up to date');
  note('Updating');
  const log = fs.openSync(path.join(app.getPath('userData'), 'update.log'), 'w');
  spawn('/bin/bash', ['-c', `curl -fsS -m 20 '${base}/install' | /bin/bash`], {detached: true, stdio: ['ignore', log, log]}).unref();
}
const cookie = async () => base ? (await session.defaultSession.cookies.get({url: base, name: 'pinenote'}))[0]?.value || null : null;
function join() {
  if (link || OWN) return;
  link = new Link({base, key: cookie, instance: state.instance, name: os.hostname().replace(/\.local$/, ''), idle: () => powerMonitor.getSystemIdleTime(), can: () => trusted, front: typist.front, open: openBook, told: hear,
    insert: async (text, only) => {
      clipboard.writeText(text + (only ? '' : ' '));  // it stays there, should no text field have been open
      if (only || !allowed()) return 'clipboard';
      try { await typist.paste(); return 'inserted'; } catch (e) { status({error: 'Typing did not work: ' + e.message}); return 'clipboard'; }
    }});
  link.start();
}
function hear(got) {
  if ('typed' in got) { note(got.typed === 'inserted' ? 'Typed' : 'On the clipboard: press Command V'); return; }
  now = got.reached ? got : {...now, reached: false}; status(got.reached ? {reached: true, joined: true} : {reached: !!got.refused, joined: false});
  if (alive(widget)) widget.webContents.send('now', now);
}
const allowed = ask => { trusted = !MAC || systemPreferences.isTrustedAccessibilityClient(ask === true); return trusted; };

// ---- the widget: the same page as on Windows, with the picture in one window and the mouse in another
const ROOM = () => { const s = state.size; return s + 2 * Math.round((Math.max(s * 1.9, 190) - s) / 2); }, PAST = 8;
function spot() {
  const s = ROOM(), edge = (s - state.size) / 2, main = screen.getPrimaryDisplay().workArea, x = state.x ?? main.x + main.width - s, y = state.y ?? main.y + main.height - s;
  const a = screen.getDisplayNearestPoint({x: Math.round(x + s / 2), y: Math.round(y + s / 2)}).workArea;
  return {x: Math.round(Math.min(a.x + a.width - s + edge, Math.max(a.x - edge, x))), y: Math.round(Math.min(a.y + a.height - s + edge, Math.max(a.y - edge, y))), width: s, height: s};
}
const palm = b => ({x: Math.round(b.x + (b.width - state.size) / 2) - PAST, y: Math.round(b.y + (b.height - state.size) / 2) - PAST, width: state.size + 2 * PAST, height: state.size + 2 * PAST});
const put = b => { widget.setBounds(b); hand.setBounds(palm(b)); };
const setup = () => { for (const w of [widget, hand]) if (alive(w)) w.webContents.send('setup', {size: state.size, past: PAST, ring: false, wait: 420, most: 2, quick: {click: true, double: true}}); };
function showWidget() {
  if (OWN || alive(widget)) return;
  const kind = {show: false, frame: false, transparent: true, hasShadow: false, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true, focusable: false, acceptFirstMouse: true, alwaysOnTop: true, backgroundColor: '#00000000',
    webPreferences: {preload: path.join(__dirname, 'pinespeak-widget-preload.cjs'), contextIsolation: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false}};
  widget = new BrowserWindow({...kind, ...spot(), title: 'PineSpeak widget'}); hand = new BrowserWindow({...kind, ...palm(spot()), title: 'PineSpeak widget, mouse'});
  widget.setIgnoreMouseEvents(true);
  for (const w of [widget, hand]) {
    w.setAlwaysOnTop(true, 'floating'); if (MAC) w.setVisibleOnAllWorkspaces(true, {visibleOnFullScreen: true});
    w.webContents.on('will-navigate', e => e.preventDefault()); w.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
    w.webContents.on('did-finish-load', () => { setup(); if (alive(widget)) { widget.webContents.send('now', now); if (process.env.PINENOTE_TEST) return; widget.showInactive(); hand.showInactive(); } });
  }
  const page = path.join(__dirname, 'pinespeak-widget.html');
  void hand.loadFile(page, {query: {hand: '1'}}); void widget.loadFile(page, {query: {three: pathToFileURL(path.join(__dirname, 'three.min.js')).href}});
}
function hideWidget() { seek++; clearInterval(drag); for (const w of [hand, widget]) if (alive(w)) w.destroy(); widget = hand = null; }
const mine = e => alive(hand) && e.sender === hand.webContents, look = l => { if (alive(widget)) widget.webContents.send('look', l); }, fire = kind => { if (alive(widget)) widget.webContents.send('fire', kind); };
let seek = 0, hovered = false, drag = null;
// The mouse on the widget makes this Mac the one the pendant and Nabu type into.
async function reach() {
  const turn = ++seek, since = Date.now(); let was = '', said = '';
  look({link: 'seeking'});
  while (turn === seek && hovered) {
    const got = link && await cookie() ? await link.here().catch(() => null) : null;
    if (turn !== seek) return;
    const pendant = !!got?.pendant?.connected, ready = pendant && got.already_active, late = Date.now() - since > 6000, now = ready ? 'ready' : late ? 'lost' : 'seeking';
    if (now !== was) { was = now; look({link: now}); if (ready) fire('link'); }
    const text = ready ? got.nabu?.ready ? 'Pendant and Nabu ready' : 'Pendant ready' : !got ? late ? await cookie() ? 'Spark is not answering' : 'Open PineNote and type the code first' : 'Connecting' : late ? 'Pendant not found: is it on and nearby?' : 'Looking for the pendant';
    if (text !== said) note(said = text);
    await new Promise(r => setTimeout(r, ready ? 5000 : 1500));
  }
}
ipcMain.on('orb:over', (e, on) => { if (!mine(e)) return; const came = on === true && !hovered; hovered = on === true; look({hover: hovered}); if (came) void reach(); else if (!hovered) { seek++; look({link: ''}); } });
ipcMain.on('orb:at', (e, x, y) => { if (mine(e) && Number.isFinite(x) && Number.isFinite(y)) look({at: [x, y]}); });
ipcMain.on('orb:look', (e, l) => { if (mine(e)) look(typeof l?.down === 'boolean' ? {down: l.down} : {drop: l?.drop === true}); });
ipcMain.on('orb:fire', (e, kind) => { if (mine(e)) fire(kind); });
ipcMain.on('orb:unread', e => { if (mine(e)) note('That could not be read'); });
let before = null;
const casual = async on => { before = !!now.on; const got = await link.post('/notebook/casual', {do: on ? 'on' : 'off'}); now = {...now, ...got}; if (alive(widget)) widget.webContents.send('now', now); note(on ? 'Casual speak: into one document' : 'Casual speak is off'); };
ipcMain.on('orb:press', (e, kind) => { if (!mine(e)) return; if (kind === 'double') openBook(); else if (kind === 'click' && link) guard(() => casual(!now.on))(); });
ipcMain.on('orb:undo', e => { if (mine(e) && before !== null) { const b = before; before = null; guard(() => casual(b))(); } });
ipcMain.on('orb:menu', e => { if (mine(e)) Menu.buildFromTemplate(choices()).popup({window: hand}); });
ipcMain.on('orb:drag', (e, on) => {
  if (!mine(e)) return;
  clearInterval(drag); drag = null;
  if (on !== true) { const b = widget.getBounds(); return keep({x: b.x, y: b.y}); }
  const a = screen.getCursorScreenPoint(), b = widget.getBounds();
  drag = setInterval(() => { if (!alive(widget)) return clearInterval(drag); const p = screen.getCursorScreenPoint(); put({...b, x: b.x + p.x - a.x, y: b.y + p.y - a.y}); }, 16);
});
ipcMain.on('orb:size', (e, corner) => {
  if (!mine(e)) return;
  clearInterval(drag); drag = null;
  if (corner === null) { const b = widget.getBounds(); return keep({size: state.size, x: b.x, y: b.y}); }
  if (!['nw', 'ne', 'sw', 'se'].includes(corner)) return;
  const a = screen.getCursorScreenPoint(), size = state.size, b = widget.getBounds(), mid = {x: b.x + b.width / 2, y: b.y + b.height / 2}, east = corner[1] === 'e' ? 1 : -1, south = corner[0] === 's' ? 1 : -1;
  drag = setInterval(() => {
    if (!alive(widget)) return clearInterval(drag);
    const p = screen.getCursorScreenPoint(), more = Math.max((p.x - a.x) * east, (p.y - a.y) * south), to = Math.round(Math.max(56, Math.min(320, size + more))); if (to === state.size) return;
    state.size = to; const s = ROOM(), grown = (to - size) / 2; put({x: Math.round(mid.x + grown * east - s / 2), y: Math.round(mid.y + grown * south - s / 2), width: s, height: s}); setup();
  }, 16);
});
// Files, links and text dropped on it go to PineShare.
const plain = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'})[c]);
ipcMain.handle('orb:drop', async (e, got) => {
  if (!mine(e) || !link) return;
  try {
    const paths = Array.isArray(got?.paths) ? got.paths.filter(p => typeof p === 'string') : [], files = Array.isArray(got?.files) ? got.files : [], all = [];
    for (const p of paths) { const s = fs.statSync(p); if (s.isDirectory()) throw Error('Folders can be shared from PineNote itself'); if (s.size > 1 << 30) throw Error('Over 1 GB: share it from PineNote itself'); all.push([path.basename(p), fs.readFileSync(p)]); }
    for (const f of files) all.push([String(f.name || 'File'), Buffer.from(f.data)]);
    for (const [name, data] of all) await link.file(name, data);
    const web = typeof got?.link === 'string' && /^https?:\/\//i.test(got.link) ? got.link : '', text = typeof got?.text === 'string' ? got.text.trim() : '';
    if (!all.length && !web && !text) throw Error('There is nothing in that to share');
    if (!all.length) await link.post('/notebook/pages', {page: web ? `<p><a href="${plain(web)}">${plain(web)}</a></p>` : text.split(/\n{2,}/).map(p => `<p>${plain(p).replace(/\n/g, '<br>')}</p>`).join(''), title: String(got.title || web || '').slice(0, 200) || null, board: true});
    note('In PineShare');
  } catch (x) { note(x.message); }
});

// ---- menus
function choices() {
  const typing = allowed();
  return [{label: 'Open PineNote', click: openBook},
    ...(OWN ? [] : [{type: 'separator'},
      {label: 'The pendant and Nabu type into this Mac', click: guard(async () => { await link.here(); note('They type into this Mac'); }), enabled: !!link},
      {label: 'Casual speak: into one document', type: 'checkbox', checked: !!now.on, enabled: !!link, click: m => guard(() => casual(m.checked))()},
      ...(typing ? [] : [{label: 'Allow typing into other programs...', click: permit}]), {type: 'separator'},
      {label: 'Show the widget', type: 'checkbox', checked: state.widget, click: m => { keep({widget: m.checked}); m.checked ? showWidget() : hideWidget(); }}]),
    ...(OWN ? [] : [{label: newer ? 'Update PineNote' : 'Look for an update', click: guard(() => renew(true))}]),
    // The installer made it a service already, which starts by itself.
    ...(fs.existsSync(path.join(os.homedir(), 'Library/LaunchAgents/local.pinespeak.pinenote.plist')) && !OWN ? [] : [{label: 'Open when I log in', type: 'checkbox', checked: app.getLoginItemSettings().openAtLogin, click: m => app.setLoginItemSettings({openAtLogin: m.checked})}]), {type: 'separator'}, {label: 'Quit PineNote', click: () => app.quit()}];
}
function permit() {
  allowed(true);
  dialog.showMessageBox({type: 'info', message: 'Let PineNote type for you', detail: 'In System Settings, Privacy & Security, Accessibility, switch on PineNote. Until then your words are put on the clipboard, and Command V types them.', buttons: ['Open the settings', 'Later'], defaultId: 0, cancelId: 1})
    .then(r => { if (r.response === 0) void shell.openExternal('x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility'); });
}
function menus() {
  Menu.setApplicationMenu(Menu.buildFromTemplate([...(MAC ? [{role: 'appMenu'}] : []), {label: 'File', submenu: [{label: 'Open PineNote', accelerator: 'CmdOrCtrl+Shift+O', click: openBook}, {role: 'close'}]}, {role: 'editMenu'},
    {label: 'View', submenu: [{label: 'Load again', accelerator: 'CmdOrCtrl+R', click: () => { if (alive(book)) void show(); }}, {role: 'togglefullscreen'}]}, {role: 'windowMenu'}]));
  const sign = nativeImage.createFromPath(path.join(__dirname, 'trayTemplate.png')); sign.setTemplateImage(true);
  tray = new Tray(sign); tray.setToolTip(NAME); tray.on('click', () => tray.popUpContextMenu(Menu.buildFromTemplate(choices()))); tray.on('right-click', () => tray.popUpContextMenu(Menu.buildFromTemplate(choices())));
}

app.on('second-instance', openBook); app.on('activate', () => { if (!alive(book)) openBook(); });
app.on('window-all-closed', () => { if (!MAC && OWN) app.quit(); });  // the pendant goes on typing without a window
app.on('before-quit', () => { quitting = true; });
app.on('will-quit', e => { if (link && !link.stopped) { e.preventDefault(); void Promise.race([link.stop(), new Promise(r => setTimeout(r, 2000))]).then(() => app.quit()); return; } server?.stdin.end(); });
void app.whenReady().then(async () => {
  load(); menus();
  const local = new Set(['media', 'clipboard-read', 'clipboard-sanitized-write', 'fullscreen', 'local-fonts', 'notifications']);
  session.defaultSession.setPermissionRequestHandler((w, what, done) => done(ours(w?.getURL() || '') && local.has(what)));
  session.defaultSession.setPermissionCheckHandler((w, what, origin) => ours(origin) && local.has(what));
  if (MAC && !OWN) void systemPreferences.askForMediaAccess('microphone').catch(() => {});
  if (!OWN) { status(); setInterval(() => void renew().catch(() => {}), 600000); setInterval(() => status(), 5000); }
  if (OWN) await ownNotebook().catch(e => { why = e.message; }); else await find();
  openBook();
  if (OWN) return;
  if (state.widget) showWidget();
  void renew().catch(() => {});
  screen.on('display-metrics-changed', () => { if (alive(widget)) put(spot()); }); screen.on('display-removed', () => { if (alive(widget)) put(spot()); });
  if (!allowed() && !state.asked) { keep({asked: true}); permit(); }
});
