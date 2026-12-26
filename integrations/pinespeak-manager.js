/* Restricted desktop manager bootstrap. No network credentials or transcript persistence. */
(function (root) {
  'use strict';
  const bridge = root.pineAPI || root.pineDesktop;
  const status = document.getElementById('manager-status');
  const cleanups = [];
  let visible = false, opened = false, revision = -1, disposed = false, pending = null, visibilityReceived = false;
  function unavailable() {
    status.hidden = false;
    status.textContent = 'PineSpeak could not open. Close this window and reopen it from the microphone menu.';
  }
  if (!root.pineSpeakManager || !bridge || !root.PineSpeak ||
      typeof bridge.pinespeakManagerReady !== 'function') { unavailable(); return; }
  if (typeof bridge.pinespeakConversationDraft === 'function') {
    root.PineSpeakConversationDraft = {setDraft: async text => {
      const result = await bridge.pinespeakConversationDraft(text);
      if (!result || result.ok === false || result.staged === false)
        throw new Error('The Pine Box conversation could not receive this draft. Your words remain here.');
      return result;
    }};
  }
  function visibility(value) {
    if (disposed) return;
    visibilityReceived = true;
    visible = value && value.visible === true;
    if (!visible) pending = null;
    root.PineSpeak.setManagerVisible(visible);
    if (visible) drain();
  }
  async function drain() {
    if (disposed || !visible || !pending) return;
    const value = pending; pending = null;
    const config = value.config && typeof value.config === 'object' ? value.config : {};
    status.hidden = true;
    try {
      if (opened && !Object.keys(config).length) { await root.PineSpeak.refresh(); return; }
      opened = true;
      if (config.action) await root.PineSpeak.runMenuAction(config);
      else root.PineSpeak.open(config);
    } catch (_) { if (visible) unavailable(); }
  }
  function route(value, initial = false) {
    if (disposed || !value || !Number.isSafeInteger(value.revision) || value.revision <= revision) return;
    revision = value.revision; pending = value;
    // A first route may arrive before ready-to-show. Keep it until paint;
    // a newer native visibility event takes precedence over the Ready snapshot.
    if (!initial || !visibilityReceived) {
      visible = value.visible === true;
      root.PineSpeak.setManagerVisible(visible);
    }
    if (visible) drain();
  }
  root.PineSpeak.mount({
    host: document.getElementById('manager-host'), api: () => bridge, isActive: () => visible
  });
  if (typeof bridge.onPinespeakManagerOpen === 'function') {
    const off = bridge.onPinespeakManagerOpen(route); if (typeof off === 'function') cleanups.push(off);
  }
  if (typeof bridge.onPinespeakManagerVisibility === 'function') {
    const off = bridge.onPinespeakManagerVisibility(visibility); if (typeof off === 'function') cleanups.push(off);
  }
  Promise.resolve(bridge.pinespeakManagerReady()).then(value => route(value, true)).catch(unavailable);
  root.addEventListener('beforeunload', () => {
    disposed = true;
    cleanups.forEach(off => { try { off(); } catch (_) {} });
    root.PineSpeak.dispose();
  }, {once: true});
})(window);
