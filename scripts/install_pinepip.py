"""Install the PineSpeak bridge and PiP extension without replacing unrelated PineBox changes."""
import argparse
import ast
import datetime
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
TARGETS = [Path('/home/ehm_eckx/PineStack'), Path('/home/ehm_eckx/pinevoice-stack/spark-agent')]
BEGIN = '// BEGIN PINESPEAK PIP BUNDLE\n'
END = '// END PINESPEAK PIP BUNDLE\n'
MOUNT = "    root.PineSpeak?.mount({host: line, api, isActive: () => !!state?.active}); // pinespeak-pip-mount\n"
ANCHOR = '    line.append(weightModeBtn, weightScore, weightTag, weightText, weightDialogueWrap, weightTray, weightDots, cta);\n'

def digest(data):
    return hashlib.sha256(data).hexdigest()

BASELINES = {}

def target_text(path):
    data = path.read_bytes()
    BASELINES[path] = digest(data)
    return data.decode()

def unchanged(path):
    current = digest(path.read_bytes()) if path.exists() else None
    if current != BASELINES[path]:
        raise RuntimeError('Concurrent edit during candidate generation; retry: '+str(path))

def candidates():
    BASELINES.clear()
    module = (ROOT/'integrations/pinespeak-menu.cjs').read_text() + '\n' + (ROOT/'integrations/pinebox-conversation-draft.js').read_text() + '\n' + (ROOT/'integrations/pinespeak-pip.js').read_text()
    module += """\n(function(root) {
  const bridge=root.pineDesktop;
  if(typeof bridge?.onPinespeakConversationDraft!=='function')return;
  root.__pineSpeakDraftUnsubscribe?.();
  root.__pineSpeakDraftUnsubscribe=bridge.onPinespeakConversationDraft(async value=>{
    let ok=false;
    try { if(typeof value?.text==='string'&&value.text.length<=100000) {
      await root.PineSpeakConversationDraft.setDraft(value.text);ok=true;
    }} catch(_) {}
    bridge.pinespeakConversationDraftAck({id:value?.id,ok}).catch(()=>{});
  });
})(window);
"""
    popup_source = (ROOT/'integrations/pinespeak-pip.js').read_text()
    css_start = popup_source.index('const CSS = String.raw'+chr(96)) + len('const CSS = String.raw'+chr(96))
    css_end = popup_source.index(chr(96)+';', css_start)
    # One extra body selector lets hot-loaded CSS supersede an older injected style.
    popup_css = re.sub(r'(^|[{},])([ \t]*)(\.pinespeak-[^{},]+)(?=[,{])',
                       lambda m: m[1]+m[2]+'body '+m[3], popup_source[css_start:css_end], flags=re.M)
    bridge = (ROOT/'integrations/pinebox_pinespeak.py').read_bytes()
    result = {}
    for target in TARGETS:
        # Source and deployed roots are patched independently.
        # Preserve structured HTTP status for lease expiry/auth failure handling.
        request_path = target/'desktop/json-request.cjs'
        request_source = target_text(request_path)
        original_error = 'throw new Error(detail || `${response.status} ${response.statusText}`);'
        status_error = 'throw Object.assign(new Error(detail || `${response.status} ${response.statusText}`), {status: response.status});'
        if status_error not in request_source:
            assert request_source.count(original_error) == 1, str(request_path)
            request_source = request_source.replace(original_error, status_error)
        result[request_path] = request_source.encode()
        main_path = target/'desktop/main.js'
        main = target_text(main_path)
        native_begin = '// BEGIN PINESPEAK NATIVE\n'
        native_end = '// END PINESPEAK NATIVE\n'
        if native_begin in main:
            before, rest = main.split(native_begin, 1)
            main = before + rest.split(native_end, 1)[1]
        main_anchor = 'ipcMain.handle("agent:get", (_event, route) => fetchJson('+chr(96)+chr(36)+'{readConfig().baseUrl}'+chr(36)+'{route}'+chr(96)+'));'
        native = '''const pineSpeakController = require('./pinespeak-live-link.cjs').install({
  ipcMain, BrowserWindow, getScreen: () => require('electron').screen, app,
  getWindow: () => win, userData: app.getPath('userData'), clipboard: require('electron').clipboard,
  readSilence: () => readConfig().pinespeakSilenceSeconds,
  writeSilence: value => writeConfig({ ...readConfig(), pinespeakSilenceSeconds: value }),
  get: route => fetchJson(readConfig().baseUrl + route, { signal: AbortSignal.timeout(12000) }),
  post: (route, body) => fetchJson(readConfig().baseUrl + route, {
    method: 'POST', body: JSON.stringify(body || {}), signal: AbortSignal.timeout(45000)
  })
});
'''
        native += '''const pineSpeakManager = require('./pinespeak-manager.cjs').install({
  ipcMain, BrowserWindow, app, getWindow: () => win, getScreen: () => require('electron').screen,
  userData: app.getPath('userData'), clipboard: require('electron').clipboard, controller: pineSpeakController,
  get: route => fetchJson(readConfig().baseUrl + route, { signal: AbortSignal.timeout(12000) }),
  post: (route, body) => fetchJson(readConfig().baseUrl + route, {
    method: 'POST', body: JSON.stringify(body || {}), signal: AbortSignal.timeout(45000)
  })
});
require('./pinespeak-library.cjs').install({
  ipcMain, getWindow: () => win, dialog: require('electron').dialog,\n  authorizeManager: event => pineSpeakManager.authorize(event),
  get: route => fetchJson(readConfig().baseUrl + route, { signal: AbortSignal.timeout(12000) }),
  request: route => fetch(readConfig().baseUrl + route, {
    headers: authHeaders(readConfig()), redirect: 'error', signal: AbortSignal.timeout(120000)
  })
});
'''
        assert main.count(main_anchor) == 1, str(main_path)
        result[main_path] = main.replace(main_anchor, native_begin+native+native_end+main_anchor).encode()
        preload_path = target/'desktop/preload.js'
        preload = target_text(preload_path)
        if native_begin in preload:
            before, rest = preload.split(native_begin, 1)
            preload = before + rest.split(native_end, 1)[1]
        preload_anchor = '  get: (route) => ipcRenderer.invoke("agent:get", route),'
        methods = '''  pinespeakManagerOpen: config => ipcRenderer.invoke('pinespeak:manager-open', config),
  onPinespeakConversationDraft: callback => {
    if (typeof callback !== 'function') return () => {};
    const handler = (_event, value) => callback(value);
    ipcRenderer.on('pinespeak:conversation-draft', handler);
    return () => ipcRenderer.removeListener('pinespeak:conversation-draft', handler);
  },
  pinespeakConversationDraftAck: value => ipcRenderer.invoke('pinespeak:conversation-draft-ack', value),
  pinespeakLiveStatus: () => ipcRenderer.invoke('pinespeak:live-status'),
  pinespeakLiveActivate: () => ipcRenderer.invoke('pinespeak:live-activate'),
  pinespeakLiveSetSilence: seconds => ipcRenderer.invoke('pinespeak:live-set-silence', seconds),
  pinespeakLiveSpeakSetEnabled: value => ipcRenderer.invoke('pinespeak:livespeak-set-enabled', value),
  pinespeakRecordingBytes: id => ipcRenderer.invoke('pinespeak:recording-bytes', id),
  pinespeakExport: options => ipcRenderer.invoke('pinespeak:export', options),
  pinespeakLiveSetEnabled: value => ipcRenderer.invoke('pinespeak:live-set-enabled', value),
  pinespeakLiveSetUiBlocked: (blocked, source = 'popup') => ipcRenderer.invoke('pinespeak:live-ui-blocked', { blocked, source }),
  pinespeakLivePendingText: () => ipcRenderer.invoke('pinespeak:live-pending-text'),
  pinespeakQuickCapture: () => ipcRenderer.invoke('pinespeak:quick-capture'),
  pinespeakQuickCancel: () => ipcRenderer.invoke('pinespeak:quick-cancel'),
  onPinespeakLiveState: callback => {
    if (typeof callback !== 'function') return () => {};
    const handler = (_event, state) => callback(state);
    ipcRenderer.on('pinespeak:live-state', handler);
    return () => ipcRenderer.removeListener('pinespeak:live-state', handler);
  },
'''
        assert preload.count(preload_anchor) == 1, str(preload_path)
        result[preload_path] = preload.replace(preload_anchor, native_begin+methods+native_end+preload_anchor).encode()
        for name in ['pinespeak-manager.cjs', 'pinespeak-manager-preload.cjs', 'pinespeak-manager.html', 'pinespeak-manager.js', 'pinespeak-pip.js', 'pinespeak-menu.cjs', 'pinespeak-library.cjs', 'pinespeak-live-link.cjs', 'pinespeak-live-input.cs', 'pinespeak-activity.html', 'pinespeak-activity-preload.cjs']:
            result[target/'desktop'/name] = (ROOT/'integrations'/name).read_bytes()
        menu_path = target/'desktop/pip-window.cjs'
        menu_text = target_text(menu_path)
        menu_require = "const PineSpeakMenu = require('./pinespeak-menu.cjs'); // pinespeak-main-menu\n"
        if menu_require not in menu_text:
            menu_text = menu_require + menu_text
        menu_item = "      { label: 'pinespeak', submenu: PineSpeakMenu.buildTemplate(playback?.pinespeak, action => getWindow()?.webContents.send('pip:action', action)) }, // pinespeak-submenu\n"
        menu_anchor = "      { label: 'Parody', submenu: ["
        if menu_item not in menu_text:
            assert menu_text.count(menu_anchor) == 1, str(menu_path)
            menu_text = menu_text.replace(menu_anchor, menu_item+menu_anchor)
        result[menu_path] = menu_text.encode()
        for relative in ['desktop/renderer/pine-pip.js', 'app/src/main/assets/pine-views/pine-pip.js']:
            path = target/relative
            text = target_text(path)
            if text.startswith(BEGIN):
                text = text.split(END, 1)[1]
            assert text.count(ANCHOR) == 1, str(path)
            guard = "      if (e.target.closest('.pinespeak-mic-slot')) return; // pinespeak-context-guard\n"
            menu_anchor = "    overlay.addEventListener('contextmenu', e => {\n"
            assert text.count(menu_anchor) == 1, str(path)
            text = text.replace(guard, '')
            text = text.replace(menu_anchor, menu_anchor+guard)
            action_hook = "    if (action?.type === 'pinespeak') return root.PineSpeak?.runMenuAction(action); // pinespeak-menu-action\n"
            action_anchor = "  async function runAction(action) {\n"
            text = text.replace(action_hook, '')
            assert text.count(action_anchor) == 1, str(path)
            text = text.replace(action_anchor, action_anchor+action_hook)
            prime = "      const pinespeak = await root.PineSpeakMenu?.prime(api()); // pinespeak-menu-snapshot\n"
            text = text.replace(prime, '')
            opening = "      const opening = api().pipMenu({...playbackCache,"
            assert text.count(opening) == 1, str(path)
            text = text.replace(opening, prime+opening)
            text = text.replace("{...playbackCache,pinespeak,favorites", "{...playbackCache,favorites")
            text = text.replace("{...playbackCache,favorites", "{...playbackCache,pinespeak,favorites")
            text = text.replace(MOUNT, '')
            text = BEGIN + module + '\n' + END + text.replace(ANCHOR, ANCHOR+MOUNT)
            result[path] = text.encode()
        tablet_path = target/'app/src/main/assets/pine-views/pine-pip-tablet.js'
        tablet = target_text(tablet_path)
        tablet_crlf = '\r\n' in tablet
        tablet = tablet.replace('\r\n','\n')
        tablet_hook = "    root.PineSpeakMenu?.mountSection(panel,api); // pinespeak-tablet-menu\n"
        tablet_anchor = "    var head=document.createElement('header');head.textContent='PineTab PiP';panel.appendChild(head);button(head,'Close',function(){panel.remove();});\n"
        tablet = tablet.replace(tablet_hook, '')
        assert tablet.count(tablet_anchor) == 1, str(tablet_path)
        tablet = tablet.replace(tablet_anchor, tablet_anchor+tablet_hook)
        tablet_methods = "    copyText:function(text){return bridge().copyText(text);},keepClip:function(options){return bridge().keepClip(options);},saveText:function(options){return bridge().saveText(options);}, // pinespeak-tablet-library\n"
        tablet = tablet.replace(tablet_methods, '')
        tablet_api_anchor = "    pipState:function()"
        assert tablet.count(tablet_api_anchor) == 1, str(tablet_path)
        tablet = tablet.replace(tablet_api_anchor,tablet_methods+tablet_api_anchor)
        result[tablet_path] = (tablet.replace('\n','\r\n') if tablet_crlf else tablet).encode()
        kotlin_path = target/'app/src/main/java/com/pinebox/kiosk/bridge/PineDesktopBridge.kt'
        kotlin = target_text(kotlin_path)
        a = kotlin.index('"saveText" -> {')
        # Scope to saveText; all existing JSON exports retain their MIME.
        b = kotlin.index('"saveBytes" -> {',a)
        section = kotlin[a:b]
        before = '"application/json")'
        after = 'if (name.endsWith(".txt", ignoreCase = true)) "text/plain" else "application/json")'
        if after not in section:
            assert section.count(before) == 1, str(kotlin_path)
            kotlin = kotlin[:a]+section.replace(before,after)+kotlin[b:]
        result[kotlin_path] = kotlin.encode()
        for relative in ['desktop/renderer/pine-pip.css', 'app/src/main/assets/pine-views/pine-pip.css']:
            css_path = target/relative
            css = target_text(css_path)
            lines = css.splitlines(keepends=True)
            hits = [i for i,line in enumerate(lines) if line.startswith('body.pine-pip:not(.pine-pip-tablet) > ') and 'display: none !important' in line]
            assert len(hits) == 1, str(css_path)
            i = hits[0]
            if ':not(.pinespeak-overlay)' not in lines[i]:
                lines[i] = lines[i].replace(' { display:', ':not(.pinespeak-overlay):not(#pineSpeakConversationDraft) { display:')
            css = ''.join(lines)
            css_begin = '\n/* BEGIN PINESPEAK HOT CSS */\n'
            css_end = '/* END PINESPEAK HOT CSS */\n'
            if css_begin in css:
                before, rest = css.split(css_begin, 1)
                css = before + rest.split(css_end, 1)[1]
            result[css_path] = (css + css_begin + popup_css + '\n' + css_end).encode()
        popups = target/'desktop/renderer/pine-pip-popups.js'
        text = target_text(popups)
        original = "function label(key){return key.replace"
        patched = "function label(key){if(key==='PineSpeak')return 'PineSpeak voice clipboard';return key.replace"
        if patched not in text:
            assert text.count(original) == 1, str(popups)
            text = text.replace(original, patched)
        result[popups] = text.encode()
        app = target/'app.py'
        text = target_text(app)
        hook = '\n# PineSpeak private voice clipboard bridge.\nimport pinebox_pinespeak\npinebox_pinespeak.install(app, globals())\n'
        anchor = 'station_troubleshoot_runtime.install(app, globals())\n'
        if hook not in text:
            assert text.count(anchor) == 1, str(app)
            text = text.replace(anchor, anchor+hook)
        result[app] = text.encode()
        result[target/'pinebox_pinespeak.py'] = bridge
    for path, content in result.items():
        if path not in BASELINES:
            BASELINES[path] = digest(path.read_bytes()) if path.exists() else None
        unchanged(path)
        if path.suffix == '.py':
            ast.parse(content, filename=str(path))
        elif path.suffix in ('.js', '.cjs'):
            subprocess.run(['node', '--check', '-'], input=content, check=True, capture_output=True)
    return result

def write(path, content, mode):
    temp = path.with_name(path.name+'.pinespeak-new')
    try:
        temp.write_bytes(content)
        temp.chmod(mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--rollback', type=Path)
    args=parser.parse_args()
    if args.rollback:
        manifest=json.loads((args.rollback/'manifest.json').read_text())
        for item in manifest:
            path=Path(item['path'])
            assert any(path.is_relative_to(base) for base in TARGETS)
            if path.exists() and digest(path.read_bytes()) != item['after']:
                raise RuntimeError('File changed since installation; refusing rollback: '+str(path))
        for item in reversed(manifest):
            path=Path(item['path'])
            if item['existed']:
                write(path,(args.rollback/item['backup']).read_bytes(),item['mode'])
            else:
                path.unlink(missing_ok=True)
        print('Rolled back '+str(args.rollback))
        return
    planned=candidates()
    for path in planned:
        unchanged(path)
    changes={p:v for p,v in planned.items() if not p.exists() or p.read_bytes()!=v}
    if not args.apply:
        print(json.dumps({'syntax':'passed','changes':[str(p) for p in changes]},indent=2))
        return
    backup=ROOT/'runtime/backups'/('pinepip-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    backup.mkdir(parents=True,mode=0o700)
    manifest=[]
    for index,(path,content) in enumerate(changes.items()):
        unchanged(path)
        existed=path.exists()
        mode=(path.stat().st_mode & 0o777) if existed else 0o644
        item={'path':str(path),'existed':existed,'mode':mode,'backup':str(index),'after':digest(content)}
        if existed:
            old=path.read_bytes()
            (backup/str(index)).write_bytes(old)
            item['before']=digest(old)
        manifest.append(item)
    (backup/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    # Back up every target before the first mutation.
    for item in manifest:
        path=Path(item['path'])
        if item['existed'] and digest(path.read_bytes())!=item['before']:
            raise RuntimeError('Concurrent edit; retry installation: '+str(path))
        write(path,changes[path],item['mode'])
    print(json.dumps({'installed':len(changes),'backup':str(backup)},indent=2))

if __name__=='__main__':
    main()
