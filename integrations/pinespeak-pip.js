/* PineSpeak voice clipboard for PinePiP. No credentials or persistent audio stored in the browser. */
(function (root) {
  'use strict';
  if (root.PineSpeak && root.PineSpeak.__pipVoice) return;
  const BASE = '/api/pinespeak';
  const MIC = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/></svg>';
  const HISTORY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11a9 9 0 1 1 2.7 6.4M3 4v7h7M12 7v5l3 2"/></svg>';
  const COPY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V3H4v13h4"/></svg>';
  const INSTALL_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3v12m0 0-4-4m4 4 4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg>';
  const INSTALL_READY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 7 9 18l-5-5"/></svg>';
  const CSS = String.raw`
.pinespeak-mic-slot{display:inline-flex;align-items:center;justify-content:center;flex:0 0 18px;width:18px;height:18px;margin-right:3px;vertical-align:middle;-webkit-app-region:no-drag}
.pinespeak-mic{display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;padding:2px;border:0;border-radius:4px;background:transparent;color:#7fe1bd;cursor:pointer;-webkit-app-region:no-drag}
.pinespeak-mic:hover,.pinespeak-mic:focus-visible{background:#215445;outline:1px solid #8beac9}
.pinespeak-mic svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
.pinespeak-mic[data-recording="true"]{color:#ff8989}
.pinespeak-mic[data-presence="away"],.pinespeak-mic[data-presence="reconnecting"]{color:#a2bbae}
.pinespeak-mic[data-presence="processing"],.pinespeak-mic[data-presence="busy"]{color:#e9cd91}
.pinespeak-overlay{position:fixed;inset:0;z-index:2147483200;display:flex;align-items:flex-start;justify-content:flex-start;padding:30px 10px 10px;background:rgba(3,10,8,.34);box-sizing:border-box;-webkit-app-region:no-drag}
.pinespeak-popup{display:flex;flex-direction:column;width:min(700px,100%);max-height:calc(100vh - 40px);min-height:280px;overflow:hidden;background:#0d1715;color:#e5f4ed;border:1px solid #38594e;border-radius:12px;box-shadow:0 16px 64px #000b;font:13px/1.45 system-ui,sans-serif;text-align:left;letter-spacing:normal;text-transform:none}
.pinespeak-popup *{box-sizing:border-box}
.pinespeak-popup> :not(.pinespeak-body){flex:0 0 auto}
.pinespeak-popup button,.pinespeak-popup input,.pinespeak-popup textarea,.pinespeak-popup select{height:auto;min-height:0;max-height:none;margin:0;line-height:1.45;white-space:normal;text-indent:0;vertical-align:middle}
.pinespeak-popup button{width:auto;min-width:0;max-width:100%;overflow:visible;flex-shrink:0;align-self:auto;position:static;transform:none}
.pinespeak-popup .pinespeak-item{height:auto!important;min-height:0!important;max-height:none!important;line-height:1.45!important;white-space:normal!important;overflow:hidden!important}
.pinespeak-popup .pinespeak-item strong,.pinespeak-popup .pinespeak-item small{height:auto;min-height:0;max-height:none;margin:0;line-height:1.45;white-space:normal}
.pinespeak-popup .pinespeak-head,.pinespeak-popup .pinespeak-selection,.pinespeak-popup .pinespeak-foot{height:auto;max-height:none;line-height:1.45}
.pinespeak-popup button,.pinespeak-popup input,.pinespeak-popup textarea,.pinespeak-popup select{font:inherit;letter-spacing:normal;text-transform:none;color:inherit}
.pinespeak-popup button{border:1px solid #38554a;border-radius:6px;background:#1b3029;padding:6px 10px;cursor:pointer;white-space:normal}
.pinespeak-popup button:hover:not(:disabled){background:#2a4b3d}
.pinespeak-popup button:disabled{opacity:.45;cursor:default}
.pinespeak-popup button:focus-visible,.pinespeak-popup input:focus-visible,.pinespeak-popup textarea:focus-visible,.pinespeak-popup select:focus-visible{outline:2px solid #83e5b8;outline-offset:2px}
.pinespeak-popup input,.pinespeak-popup textarea,.pinespeak-popup select{background:#101e19;border:1px solid #38554a;border-radius:6px;padding:8px;min-width:0}
.pinespeak-head{display:flex;align-items:center;gap:10px;padding:12px 14px;border-bottom:1px solid #294239}
.pinespeak-title{font-size:15px;font-weight:650;flex:1}
.pinespeak-close{font-size:20px!important;padding:0 8px!important;background:transparent!important}
.pinespeak-presence{padding:9px 14px 0;color:#b2d8c7;font-size:12px}
.pinespeak-notice{margin:8px 14px 0;padding:8px 10px;border:1px solid #4d675c;border-radius:6px;background:#182c23;font-size:12px;overflow-wrap:anywhere}
.pinespeak-notice[data-kind="error"]{border-color:#9b5b50;background:#3a231e;color:#ffcec2}
.pinespeak-tools{display:flex;flex-wrap:wrap;gap:6px;padding:9px 14px}
.pinespeak-tools button{padding:5px 9px;font-size:12px}
.pinespeak-search{padding:0 14px 9px;display:flex;gap:6px}
.pinespeak-search input{width:100%;font-size:12px}
.pinespeak-tabs{display:flex;flex-wrap:wrap;gap:6px;padding:0 14px 9px}
.pinespeak-tabs button{padding:4px 9px;font-size:12px}
.pinespeak-tabs button[aria-selected="true"]{background:#355e49;border-color:#7eb59c}
.pinespeak-popup .pinespeak-history-note{padding:0 14px 9px;color:#a8c5b6;font-size:11px;line-height:1.45;overflow-wrap:anywhere}
.pinespeak-popup .pinespeak-history-date,.pinespeak-popup .pinespeak-saved-date{display:block;position:static;color:#90b3a0;font-size:10px;line-height:1.4;white-space:normal;overflow-wrap:anywhere}
.pinespeak-popup .pinespeak-history-date{margin-top:4px}
.pinespeak-popup .pinespeak-saved-date{font-size:11px}
.pinespeak-body{display:grid;grid-template-columns:minmax(145px,30%) minmax(0,1fr);flex:1 1 auto;min-height:0;overflow:hidden;border-top:1px solid #294239}
.pinespeak-library{display:flex;flex-direction:column;min-width:0;min-height:0;overflow:hidden;border-right:1px solid #294239}
.pinespeak-list{overflow:auto;min-height:0;max-height:none;padding:6px;flex:1 1 auto;overscroll-behavior:contain}
.pinespeak-item{display:block!important;width:100%;text-align:left;margin:0 0 4px;padding:8px!important;border-color:transparent!important;background:transparent!important;overflow-wrap:anywhere}
.pinespeak-item[aria-pressed="true"]{background:#234235!important;border-color:#609e80!important}
.pinespeak-popup .pinespeak-item-heading{display:flex;align-items:flex-start;gap:6px;min-width:0}
.pinespeak-popup .pinespeak-item-heading strong{flex:1;min-width:0}
.pinespeak-popup .pinespeak-new-badge{display:inline-flex;flex:0 0 auto;align-items:center;position:static;padding:1px 5px;border:1px solid #659c7d;border-radius:8px;background:#224732;color:#bff0cf;font-size:10px;font-weight:650;line-height:1.4;white-space:nowrap}
.pinespeak-item strong{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:12px;font-weight:600}
.pinespeak-item small{display:block;color:#a8bcaf;font-size:11px}
.pinespeak-item .pinespeak-preview{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;color:#d0e4d7;font-size:11px;line-height:1.4;margin-top:4px;white-space:normal}
.pinespeak-empty{padding:18px 10px;color:#aac5b6;font-size:12px}
.pinespeak-pages{display:flex;flex:0 0 auto;align-items:center;justify-content:space-between;gap:4px;padding:7px;border-top:1px solid #294239;font-size:11px}
.pinespeak-pages button{padding:3px 7px;font-size:12px}
.pinespeak-detail{display:flex;flex-direction:column;padding:12px;min-width:0;min-height:0;overflow:auto;gap:8px;overscroll-behavior:contain}.pinespeak-detail>*{flex-shrink:0}
.pinespeak-selection{font-size:12px;font-weight:600;color:#c9e7d7;overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.pinespeak-draft-note{font-size:11px;color:#c8b984;min-height:16px}
.pinespeak-warning{padding:8px;border:1px solid #85664c;border-radius:6px;background:#33291c;color:#f6d5a4;font-size:12px;overflow-wrap:anywhere}
.pinespeak-popup .pinespeak-text{width:100%;resize:vertical;height:150px;min-height:100px;flex:1 0 100px;line-height:1.55!important}
.pinespeak-actions{display:flex;flex-wrap:wrap;gap:6px}
.pinespeak-primary{background:#275b40!important;border-color:#74b590!important}
.pinespeak-job{color:#adcabb;font-size:11px;overflow-wrap:anywhere}
.pinespeak-foot{padding:9px 14px;border-top:1px solid #294239;color:#8eb39e;font-size:11px}
.pinespeak-targets{display:flex;gap:6px;align-items:center;flex-wrap:wrap}
.pinespeak-targets select{flex:1;max-width:100%;font-size:12px}
.pinespeak-popup [hidden]{display:none!important}
@media(max-width:440px){.pinespeak-overlay{padding:24px 5px 5px}.pinespeak-popup{max-height:calc(100vh - 29px);border-radius:9px}.pinespeak-body{display:block;overflow:auto}.pinespeak-library{border-right:0;border-bottom:1px solid #294239;overflow:visible}.pinespeak-list{max-height:130px;min-height:75px;flex:0 0 auto}.pinespeak-detail{overflow:visible;padding:10px}.pinespeak-popup .pinespeak-list,.pinespeak-popup .pinespeak-detail{overscroll-behavior:auto}.pinespeak-popup .pinespeak-text{height:140px;min-height:100px;flex:0 0 140px}.pinespeak-head{padding:10px}.pinespeak-tools{padding:8px 10px}.pinespeak-presence{padding-left:10px;padding-right:10px}.pinespeak-foot{padding:7px 10px}}
@media(max-height:520px){.pinespeak-overlay{padding-top:24px}.pinespeak-popup{max-height:calc(100vh - 34px);min-height:0}.pinespeak-head{padding:7px 10px}.pinespeak-presence{padding:6px 10px 0;font-size:11px}.pinespeak-tools{padding:6px 10px}.pinespeak-search{padding:0 10px 6px}.pinespeak-search input{padding:5px 7px}.pinespeak-tabs{padding:0 10px 6px}.pinespeak-foot{padding:5px 10px;font-size:10px}.pinespeak-detail{padding:8px}.pinespeak-popup .pinespeak-text{height:100px;min-height:80px;flex-basis:100px}.pinespeak-close{line-height:1.15!important}}

.pinespeak-mic{position:relative;pointer-events:auto}
.pinespeak-mic[data-live-enabled="true"]::after,.pinespeak-mic[data-live-speak-enabled="true"]::after,.pinespeak-mic[data-quick-active="true"]::after{content:"";position:absolute;right:-1px;bottom:-1px;width:5px;height:5px;border-radius:50%;background:#87e8bf;border:1px solid #0d1715}
.pinespeak-mic[data-quick-active="true"]::after{background:#ff9b81}
.pinespeak-mic[data-native-state="transcribing"]{color:#f0d28f}
.pinespeak-mic[data-native-state="error"]{color:#ff958e}
.pinespeak-live-overlay{display:block;padding:0;background:transparent;z-index:2147483250}
.pinespeak-popup.pinespeak-live-menu{position:absolute;display:block;width:280px;max-width:calc(100vw - 12px);min-height:0;max-height:calc(100vh - 12px);overflow:auto;padding:6px;border-radius:9px}
.pinespeak-live-menu .pinespeak-live-row{display:flex;align-items:center;gap:4px;min-width:0}
.pinespeak-live-menu .pinespeak-live-row .pinespeak-live-toggle{flex:1;min-width:0;width:auto}
.pinespeak-popup .pinespeak-pinelink-install{position:relative;display:inline-flex;align-items:center;justify-content:center;flex:0 0 30px;width:30px;height:30px;min-height:30px;padding:6px;border-radius:6px;border:1px solid #355849;background:#162c22;color:#9de3bf;cursor:pointer}
.pinespeak-popup .pinespeak-pinelink-install:hover:not(:disabled){background:#244838;border-color:#74c79d;color:#e6fff2}
.pinespeak-popup .pinespeak-pinelink-install[data-state="ready"]{border-color:#4b8f6a;background:#1a3d2b;color:#8ff2bc}
.pinespeak-popup .pinespeak-pinelink-install[data-state="ready"]::after{content:"";position:absolute;right:2px;top:2px;width:6px;height:6px;border-radius:50%;background:#6ef2a8;border:1px solid #0d1715}
.pinespeak-popup .pinespeak-pinelink-install[data-state="installing"]{border-color:#9e894c;background:#2f2818;color:#f3d88b}
.pinespeak-popup .pinespeak-pinelink-install svg{display:block;width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.9;stroke-linecap:round;stroke-linejoin:round}
.pinespeak-live-menu .pinespeak-live-toggle,.pinespeak-live-menu .pinespeak-quick-action{display:flex;align-items:center;gap:8px;width:100%;height:auto;min-height:34px;text-align:left;background:transparent;border-color:transparent;padding:7px 9px;line-height:1.4}
.pinespeak-live-check{display:inline-flex;align-items:center;justify-content:center;width:15px;height:15px;flex:0 0 15px;border:1px solid #749f89;border-radius:3px;color:#b1ffd7;font-size:12px}
.pinespeak-live-explainer,.pinespeak-live-state{margin:5px 9px;color:#a8c7b5;font-size:11px;line-height:1.45;white-space:normal;overflow-wrap:anywhere}
.pinespeak-live-state{color:#d7e9df}
.pinespeak-native-status{padding:0 14px 5px;color:#c4dfa8;font-size:11px;line-height:1.4}
.pinespeak-popup .pinespeak-management{display:block;margin:0;border:1px solid #294239;border-radius:7px;padding:7px 8px;min-width:0}
.pinespeak-management summary{display:list-item;cursor:pointer;font-size:12px;color:#c5ddcf;line-height:1.45;white-space:normal}
.pinespeak-management .pinespeak-actions{margin-top:8px}
.pinespeak-popup .pinespeak-audio{display:block;width:100%;height:34px;min-height:34px;max-height:34px;margin-top:8px}
.pinespeak-popup .pinespeak-danger{color:#ffc5b8;border-color:#875b4e;background:#34251f}
.pinespeak-confirm{padding:10px;border:1px solid #a07658;border-radius:7px;background:#30271d;color:#f4ddc3;font-size:12px;line-height:1.5}
.pinespeak-confirm p{margin:0 0 8px;font:inherit;white-space:normal;overflow-wrap:anywhere}
.pinespeak-silence{display:block;margin:9px;padding:8px 0;border-top:1px solid #294239;border-bottom:1px solid #294239;font-size:11px;color:#c9dfd1}
.pinespeak-silence label{display:flex;justify-content:space-between;align-items:center;gap:8px;white-space:normal}
.pinespeak-popup .pinespeak-silence input[type=range]{display:block;width:100%;height:24px;min-height:24px;max-height:24px;padding:0;margin:5px 0;background:transparent;accent-color:#8adbb1;cursor:pointer}
.pinespeak-silence small{display:block;font-size:10px;color:#9cbaa8;line-height:1.4}
.pinespeak-popup .pinespeak-reference{display:block;min-width:0;border:1px solid #294239;border-radius:7px;padding:8px;background:#11221b}
.pinespeak-reference label{display:block;font-size:11px;font-weight:600;color:#d5eadc;margin-bottom:5px;line-height:1.4}
.pinespeak-reference-controls{display:flex;flex-wrap:wrap;align-items:center;gap:6px;min-width:0}
.pinespeak-reference-controls input{flex:1 1 140px;width:100%;min-width:0;font-size:12px;padding:6px 8px}
.pinespeak-reference-controls button{padding:5px 8px;font-size:11px}
.pinespeak-reference-help{font-size:11px;color:#afcbb9;line-height:1.45;overflow-wrap:anywhere;margin-top:6px}
.pinespeak-item .pinespeak-reference-badge{display:block;margin:4px 0 0;font-size:10px;line-height:1.4;color:#93dbb4;overflow-wrap:anywhere}
.pinespeak-automation{font-size:11px;color:#bcd8a3;margin-top:3px;line-height:1.4;overflow-wrap:anywhere}
.pinespeak-automation[data-state="error"]{color:#f5c09c}
@media(max-width:440px) and (max-height:520px){.pinespeak-popup:not(.pinespeak-live-menu){overflow-y:auto}.pinespeak-popup:not(.pinespeak-live-menu)>.pinespeak-body{flex:0 0 auto;overflow:visible;min-height:140px}.pinespeak-popup:not(.pinespeak-live-menu)>.pinespeak-head{position:sticky;top:0;z-index:1;background:#0d1715}}


.pinespeak-popup .pinespeak-latest-row{display:flex;align-items:stretch;gap:4px;margin:9px 3px 3px;min-width:0}
.pinespeak-live-menu .pinespeak-latest-action{flex:1;min-width:0;text-align:left;background:#254b3a;border-color:#618d75;padding:8px 9px}
.pinespeak-popup .pinespeak-icon-action{display:inline-flex;align-items:center;justify-content:center;flex:0 0 34px;width:34px;height:34px;min-height:34px;padding:7px;align-self:center}
.pinespeak-popup .pinespeak-icon-action svg{display:block;width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.pinespeak-popup.pinespeak-capture-panel{width:min(420px,100%);height:min(570px,calc(100vh - 40px));min-height:0;max-height:calc(100vh - 40px);overflow:hidden;display:flex;flex-direction:column}
.pinespeak-capture-panel .pinespeak-head{padding:10px 12px;gap:6px}
.pinespeak-capture-panel .pinespeak-title{font-size:14px}
.pinespeak-popup.pinespeak-capture-panel .pinespeak-capture-list{flex:1 1 auto;min-height:0;overflow:auto;overscroll-behavior:contain;padding:5px 9px}
.pinespeak-capture-panel .pinespeak-capture-row{display:flex;align-items:flex-start;gap:9px;padding:11px 3px;border-bottom:1px solid #284037;min-width:0}
.pinespeak-capture-panel .pinespeak-capture-content{flex:1;min-width:0}
.pinespeak-capture-panel .pinespeak-capture-title{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;margin:0;font:600 12px/1.45 system-ui,sans-serif;overflow-wrap:anywhere;color:#e5f4ed}
.pinespeak-capture-panel .pinespeak-capture-meta{margin:4px 0;color:#91b7a2;font-size:10px;line-height:1.4;overflow-wrap:anywhere}
.pinespeak-capture-panel .pinespeak-capture-preview{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;margin:4px 0 0;color:#bfd5c8;font-size:12px;line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}
.pinespeak-capture-panel .pinespeak-capture-notice{margin:0;padding:7px 12px;font-size:11px;line-height:1.4;color:#b7d6c4;background:#15291f;overflow-wrap:anywhere}
.pinespeak-capture-panel .pinespeak-capture-notice[data-kind=error]{color:#ffd0bf;background:#35251e}
.pinespeak-capture-panel .pinespeak-capture-search{display:flex;padding:8px 12px;gap:6px;border-bottom:1px solid #294239}
.pinespeak-capture-panel .pinespeak-capture-search input{width:100%;padding:6px 8px;font-size:12px}
.pinespeak-capture-panel .pinespeak-pages{padding:8px 12px}
@media(max-width:440px){.pinespeak-popup.pinespeak-capture-panel{height:calc(100vh - 32px);max-height:calc(100vh - 32px);overflow:hidden}}

`;
  let options = null, slot = null, mic = null, overlay = null, ui = {};
  let timer = null, searchTimer = null, generation = 0, restoreFocus = null;
  let managerVisible = !root.pineSpeakManager, managerRouteSequence = 0, readStateChanged = false;
  let pollBusy = false, libraryBusy = false, actionBusy = false;
  let serviceConnected = false, clip = null, lastStatusError = '', automation = null;
  let entries = [], sessions = [], trashEntries = [], jobs = [], entryTotal = 0, historyTotal = 0, awayTotal = null, awayPageTotal = 0, sessionTotal = 0, trashTotal = 0;
  let offset = 0, tab = 'library', query = '', selected = null, entriesLoaded = false;
  let librarySequence = 0, targetSequence = 0, deliveryReceipt = null;
  let destinationMap = new Map(), newestReadyId = null, pendingTranscript = null;
  let liveMenu = null, liveUi = {}, nativeStatus = null, nativeUnsubscribe = null;
  let nativeBusy = false, micClickTimer = null, nativeMessage = '', hoverActivateBusy = false, lastHoverActivateAt = 0;
  let pineLinkStatus = null, pineLinkInstallBusy = false;
  let latestBusy = false, latestTurn = 0, latestTimer = null, latestMessage = '';
  let captureOverlay = null, captureUi = {}, captureTurn = 0, captureBusy = false, captureCopyBusy = false;
  let captureOffset = 0, captureTotal = 0, captureItems = [], captureQuery = '', captureSearchTimer = null;
  let captureLoadError = false, captureCopyFeedbackUntil = 0;
  const CAPTURE_PAGE = 30;
  let audioUrl = null, audioId = null, audioLoading = false, audioSequence = 0;
  let openTask = Promise.resolve(), openSequence = 0, routedSelection = false;
  let silenceTimer = null, silencePending = null, silenceBusy = false, silenceTask = null;
  const SILENCE_KEY = 'pinespeak.silence_seconds';
  const READ_KEY = 'pinespeak.recordings.read.v1';
  const TAGS_KEY = 'pinespeak.saved_tags.v1';
  let savedTags = [];
  try {
    const storedTags = JSON.parse(root.localStorage.getItem(TAGS_KEY) || '[]');
    if (Array.isArray(storedTags)) savedTags = storedTags.filter(t => typeof t === 'string' && t.trim()).map(t => t.trim().slice(0, 64));
  } catch (_) {}
  let awaySupported = null, unreadScope = '', unreadState = null, readRanges = [];
  const PAGE = 100, drafts = new Map(), referenceDrafts = new Map(), targetChoices = new Map();
  function node(tag, cls, text) {
    const value = document.createElement(tag);
    if (cls) value.className = cls;
    if (text !== undefined) value.textContent = text;
    return value;
  }
  function button(text, handler, cls) {
    const value = node('button', cls, text); value.type = 'button';
    value.addEventListener('click', handler); return value;
  }
  function api() {
    const value = options && (typeof options.api === 'function' ? options.api() : options.api);
    if (!value) throw new Error('PinePiP connection is unavailable.');
    return value;
  }
  async function request(method, path, body) {
    const bridge = api();
    if (typeof bridge[method] !== 'function') throw new Error('PinePiP connection does not support this action.');
    let result = await bridge[method](BASE + path, body);
    if (result && result.ok === false) throw new Error(result.error || result.detail || 'PineSpeak request failed.');
    if (result && result.error && !Array.isArray(result.items) && result.service_connected !== false)
      throw new Error(typeof result.error === 'string' ? result.error : 'PineSpeak request failed.');
    return result || {};
  }
  function message(text, kind) {
    if (!overlay) return;
    delete ui.notice.dataset.source;
    ui.notice.textContent = text || ''; ui.notice.hidden = !text;
    ui.notice.dataset.kind = kind || 'info';
    ui.notice.setAttribute('role', kind === 'error' ? 'alert' : 'status');
  }
  function state() {
    return String(clip && clip.status && clip.status.state || '').toUpperCase();
  }
  function connected() { return !!(serviceConnected && clip && clip.connected); }
  function active() {
    if (root.pineSpeakManager) return managerVisible;
    try { return !!overlay || !!captureOverlay || !options || !options.isActive || !!options.isActive(); }
    catch (_) { return !!overlay || !!captureOverlay; }
  }
  function readableError(error) {
    return String(error && error.message || error || 'Request failed').slice(0, 320);
  }
  function transcript(entry) {
    return entry && (entry.edited_text != null ? entry.edited_text : entry.text != null ? entry.text : entry.machine_text != null ? entry.machine_text : entry.body_text) || '';
  }
  function compactReadRanges(ranges) {
    const merged = [];
    for (const pair of ranges.sort((a, b) => a[0] - b[0])) {
      const last = merged[merged.length - 1];
      if (last && pair[0] <= last[1] + 1) last[1] = Math.max(last[1], pair[1]);
      else merged.push([pair[0], pair[1]]);
    }
    return merged;
  }
  function persistReadState() {
    if (!unreadState || !unreadScope) return;
    try {
      root.localStorage.setItem(READ_KEY + ':' + unreadScope, JSON.stringify({
        ...unreadState, read_ranges: readRanges
      }));
    } catch (_) { /* Read state still works in this window if storage is unavailable. */ }
  }
  function acceptLibraryMetadata(data) {
    if (!data || typeof data !== 'object') return;
    awaySupported = data.away_filter_supported === true;
    if (!awaySupported) awayTotal = null;
    else if (Number.isSafeInteger(data.away_total) && data.away_total >= 0) awayTotal = data.away_total;
    const scope = data.library_id, sequence = data.library_import_sequence;
    if (typeof scope !== 'string' || !/^[A-Za-z0-9_-]{1,100}$/.test(scope) ||
        !Number.isSafeInteger(sequence) || sequence < 0) {
      unreadScope = ''; unreadState = null; readRanges = [];
      return;
    }
    if (unreadState && unreadScope === scope && !readStateChanged) return;
    const priorRanges = unreadScope === scope ? readRanges : [];
    readStateChanged = false;
    unreadScope = scope; unreadState = null; readRanges = [];
    try {
      const stored = JSON.parse(root.localStorage.getItem(READ_KEY + ':' + scope));
      if (stored && stored.version === 1 && Number.isSafeInteger(stored.baseline) && stored.baseline >= 0 &&
          Array.isArray(stored.read_ranges)) {
        unreadState = {version: 1, baseline: stored.baseline,
          seedBatch: typeof stored.seedBatch === 'string' ? stored.seedBatch : null};
        readRanges = compactReadRanges(stored.read_ranges.filter(pair => Array.isArray(pair) &&
          Number.isSafeInteger(pair[0]) && pair[0] > 0 &&
          Number.isSafeInteger(pair[1]) && pair[1] >= pair[0]));
      }
    } catch (_) { /* Invalid or unavailable storage starts with the current batch only. */ }
    if (!unreadState) unreadState = {version: 1, baseline: sequence,
      seedBatch: typeof data.latest_away_batch_id === 'string' ? data.latest_away_batch_id : null};
    readRanges = compactReadRanges([...readRanges, ...priorRanges]);
    persistReadState();
  }
  function unreadEntry(item) {
    const sequence = item && item.import_sequence;
    if (!unreadState || !item || item.kind === 'session' || item.trashed ||
        !Number.isSafeInteger(sequence) || sequence <= 0 ||
        readRanges.some(([start, end]) => sequence >= start && sequence <= end)) return false;
    return sequence > unreadState.baseline || !!(unreadState.seedBatch && item.away && item.away.batch_id === unreadState.seedBatch);
  }
  function markEntryRead(item) {
    if (!unreadEntry(item)) return;
    readRanges = compactReadRanges([...readRanges, [item.import_sequence, item.import_sequence]]);
    persistReadState();
  }
  function savedTab(value) { return value === 'library' || value === 'history' || value === 'away'; }
  function datedTab(value) { return value === 'history' || value === 'away'; }
  function searchPlaceholder() {
    return tab === 'clip' ? 'Filter recordings on this page' : tab === 'away' ? 'Search recordings collected while away' : tab === 'history' ? 'Search saved transcripts' : 'Search transcripts';
  }
  function savedDate(item) {
    const value = item && item.synced_at;
    if (value == null || value === '') return null;
    const numeric = Number(value);
    const date = new Date(Number.isFinite(numeric) ? numeric * 1000 : value);
    if (!Number.isFinite(date.getTime())) return null;
    return {iso: date.toISOString(), label: 'Saved ' + date.toLocaleString(undefined, {
      year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'
    })};
  }
  function blocked(entry) {
    return !!(entry && (entry.verification_error || entry.audio_available === false));
  }
  function jobFor(item) {
    if (!item) return null;
    const latest = jobs.find(j => item.kind === 'session' ? j.session_id === item.id :
      j.recording_id === item.id || j.session_id === item.session_id);
    return latest && !['complete','completed','cancelled'].includes(latest.state) ? latest : null;
  }
  function sessionName(item) {
    if (item.title) return String(item.title);
    const id = String(item.session_id || item.id || '').replace(/^0+/, '') || '0';
    const text = transcript(item).replace(/\s+/g, ' ').trim();
    const title = text.split(' ').slice(0, 8).join(' ').slice(0, 64).trim();
    return title ? title + ' \u00b7 ' + id : 'Recording ' + id;
  }
  function reference(item) {
    const value = item && item.session_reference;
    return value && typeof value === 'object' ? value : {label: '', source: 'none', match_status: 'none'};
  }
  function targetKey() { return selected && selected.kind !== 'session' ? String(selected.id) : ''; }
  function applyTargetChoice() {
    if (!overlay || !ui.targets) return;
    const key = targetKey(), ref = reference(selected);
    const choice = targetChoices.has(key) ? targetChoices.get(key) :
      ref.match_status === 'matched' ? String(ref.destination_id || '') : '';
    ui.targets.value = destinationMap.has(choice) ? choice : '';
  }
  function renderReference() {
    if (!overlay || !ui.reference) return;
    const usable = selected && selected.kind !== 'session' && !selected.trashed;
    ui.reference.hidden = !usable;
    if (!usable) { applyTargetChoice(); return; }
    const ref = reference(selected), dirty = referenceDrafts.has(selected.id);
    const value = dirty ? referenceDrafts.get(selected.id) : String(ref.label || '');
    if (ui.referenceInput.value !== value) ui.referenceInput.value = value;
    ui.referenceSave.disabled = actionBusy || !serviceConnected || !dirty;
    ui.referenceAuto.disabled = actionBusy || !serviceConnected || (ref.source !== 'manual' && !dirty);
    let text = dirty ? 'Unsaved session reference. Save it to organize this recording.' :
      ref.source === 'manual' && !ref.label ? 'Session reference cleared. Choose Use spoken reference to detect it again.' :
      ref.label ? (ref.source === 'spoken' ? 'Heard at the beginning: ' : 'Saved reference: ') + String(ref.label) + '. ' :
      'Begin your recording with ?Session garden project.? Then speak your note.';
    if (!dirty && ref.label) text += ref.match_status === 'matched' ?
      'Suggested session: ' + String(ref.destination_name || ref.destination_id || ref.label) + '. Review, then send when ready.' :
      ref.match_status === 'ambiguous' ? 'Several sessions match. Choose the destination below.' :
      'No connected session matches yet. The label is saved so you can find this clip later.';
    ui.referenceHelp.textContent = text;
    applyTargetChoice();
  }
  async function saveReference(useSpoken) {
    const item = selected;
    if (!item || item.kind === 'session' || item.trashed || actionBusy) return false;
    const value = useSpoken ? null : ui.referenceInput.value.trim();
    if (value !== null && value.length > 160) { message('Session references can be up to 160 characters.', 'error'); return false; }
    const pending = referenceDrafts.get(item.id);
    actionBusy = true; renderActionState();
    try {
      const saved = await request('post', '/entries/' + encodeURIComponent(item.id) + '/session-reference', {session_reference: value});
      const fresh = {...item, ...saved};
      entries = entries.map(entry => entry.id === item.id ? fresh : entry);
      if (referenceDrafts.get(item.id) === pending) referenceDrafts.delete(item.id);
      targetChoices.delete(String(item.id));
      if (selected && selected.id === item.id && selected.kind !== 'session') { selected = {...fresh, kind: 'entry'}; renderReference(); }
      renderList(); message(useSpoken ? 'Session reference now follows the start of the transcript.' : 'Session reference saved. Review the destination before sending.');
      return true;
    } catch (error) { message('Could not save the session reference: ' + readableError(error) + '. Your local change is preserved.', 'error'); return false; }
    finally { actionBusy = false; renderActionState(); }
  }
  function duration(item) {
    const seconds = Number(item.duration);
    return Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0') : '';
  }
  function quickActive() {
    return !!(nativeStatus && nativeStatus.mode === 'clipboard' && nativeStatus.enabled);
  }
  function liveLinkEnabled() {
    return !!(nativeStatus && (nativeStatus.live_speak_enabled || (nativeStatus.mode === 'button' && nativeStatus.enabled)));
  }
  function liveSpeakActive() {
    return !!(nativeStatus && nativeStatus.live_speak_active);
  }
  function buttonSupported() {
    return !!(nativeStatus && (typeof nativeStatus.button_supported === 'boolean' ? nativeStatus.button_supported : nativeStatus.supported !== false));
  }
  const QUIET_LINK_UPDATE = 'Update and rebuild Pine to enable quiet physical-button Live Link.';
  function quietButtonHost() {
    return !!(nativeStatus && typeof nativeStatus.button_supported === 'boolean' && typeof nativeStatus.activity_visible === 'boolean');
  }
  function rtcCaptureActive() {
    return !!(nativeStatus && nativeStatus.enabled && nativeStatus.mode !== 'button');
  }
  function nativeLabel() {
    if (!nativeStatus) return '';
    if (nativeStatus.copied) return 'Copied to clipboard';
    if (liveLinkEnabled() && nativeStatus.state === 'ready')
      return 'Live Link armed quietly. Press the Clip button to record; press again or pause to transcribe.';
    const names = {
      disabled: 'Live Link is off', starting: 'Connecting to Clip', listening: nativeStatus.mode === 'button' ? 'Recording on Clip' : 'Listening',
      waiting_for_text_field: 'Focus an editable text field', transcribing: 'Transcribing', delivered: 'Text inserted',
      unavailable: 'Voice capture unavailable', error: 'Voice capture error'
    };
    const mode = nativeStatus.mode === 'button' ? 'Live Link: ' : nativeStatus.mode === 'clipboard' ? 'Quick clipboard: ' :
      nativeStatus.mode === 'live' ? 'Voice capture: ' : '';
    return mode + (names[nativeStatus.state] || String(nativeStatus.state || 'Ready').replace(/_/g, ' ')) +
      (nativeStatus.reason ? ' - ' + String(nativeStatus.reason).slice(0, 220) : '');
  }
  function updateUiBlocked() {
    if (root.pineSpeakManager) return; // The native window owns its own visibility blocker.
    try {
      const bridge = api();
      if (typeof bridge.pinespeakLiveSetUiBlocked === 'function')
        Promise.resolve(bridge.pinespeakLiveSetUiBlocked(!!overlay || !!liveMenu || !!captureOverlay)).catch(() => {});
    } catch (_) {}
  }
  function micPresence() {
    const nativeRecording = nativeStatus && nativeStatus.enabled && !nativeStatus.finishing &&
      nativeStatus.state === 'listening' && (nativeStatus.mode !== 'button' || nativeStatus.live_speak_active);
    const processing = latestBusy || nativeStatus && (nativeStatus.finishing ||
      nativeStatus.enabled && nativeStatus.state === 'transcribing') ||
      automation && (Number(automation.pending_transcriptions) > 0 || automation.transcription_phase === 'transcribing');
    if (/RECORD|PAUSE/.test(state()) || nativeRecording)
      return {state:'recording', text:nativeRecording && nativeStatus.mode !== 'button' ? 'Listening to your words' : 'Recording on Clip'};
    if (processing) return {state:'processing', text:'Processing your words; recordings and history remain available'};
    if (clip && clip.busy) return {state:'busy', text:'Syncing Clip recordings'};
    if (!serviceConnected) return {state:'reconnecting', text:'PineSpeak connection unavailable; retry or open history'};
    if (!connected()) return {state:'away', text:'Clip away; recordings and history remain available'};
    return {state:'connected', text:'Clip connected'};
  }
  function renderNativeState() {
    if (mic) {
      const presence = micPresence();
      mic.style.visibility = 'visible'; mic.setAttribute('aria-hidden', 'false'); mic.tabIndex = 0;
      mic.dataset.presence = presence.state;
      mic.dataset.recording = String(presence.state === 'recording');
      mic.setAttribute('aria-description', presence.text);
      mic.dataset.liveEnabled = String(liveLinkEnabled());
      mic.dataset.liveSpeakEnabled = String(liveLinkEnabled());
      mic.dataset.liveSpeakActive = String(liveSpeakActive());
      mic.dataset.quickActive = String(quickActive());
      mic.dataset.nativeState = nativeStatus && nativeStatus.state || '';
      mic.title = presence.text + '\nClick: recordings. Double-click: quick voice clipboard. Right-click: voice options.' +
        (nativeLabel() ? '\n' + nativeLabel() : '');
    }
    if (overlay && ui.nativeStatus) {
      ui.nativeStatus.textContent = nativeLabel();
      ui.nativeStatus.hidden = !nativeStatus || (!nativeStatus.enabled && !nativeStatus.copied && !['error','unavailable'].includes(nativeStatus.state));
      if (ui.record) ui.record.disabled = actionBusy || !connected() || !!(clip && clip.busy) || !state() || !!(nativeStatus && nativeStatus.enabled);
    }
    if (!liveMenu) return;
    if (liveUi.silence && silencePending == null && !silenceBusy) {
      liveUi.silence.value = String(silenceValue());
      liveUi.silenceValue.textContent = silenceValue().toFixed(2) + ' s';
    }
    let bridge = null; try { bridge = api(); } catch (_) {}
    const liveAvailable = !!(bridge && typeof bridge.pinespeakLiveSetEnabled === 'function' &&
      (buttonSupported() || liveLinkEnabled()) && !rtcCaptureActive());
    const checked = liveLinkEnabled();
    liveUi.silence.disabled = silenceBusy || !bridge || typeof bridge.pinespeakLiveSetSilence !== 'function';
    liveUi.toggle.disabled = nativeBusy || !liveAvailable;
    liveUi.toggle.setAttribute('aria-checked', String(checked));
    liveUi.toggle.title = !checked && !quietButtonHost() ? QUIET_LINK_UPDATE : checked ? 'Turn off Live Link on this computer' : 'Arm quiet physical-button Live Link';
    liveUi.check.textContent = checked ? '\u2713' : '';
    if (liveUi.installPineLink) {
      const canInstall = !!(bridge && typeof bridge.pinespeakPineLinkInstall === 'function');
      liveUi.installPineLink.hidden = !canInstall;
      liveUi.installPineLink.disabled = !canInstall || pineLinkInstallBusy;
      const ready = !!(pineLinkStatus && pineLinkStatus.running && pineLinkStatus.ready);
      const running = !!(pineLinkStatus && pineLinkStatus.running);
      liveUi.installPineLink.dataset.state = pineLinkInstallBusy ? 'installing' : ready ? 'ready' : running ? 'loading' : 'idle';
      liveUi.installPineLink.innerHTML = INSTALL_ICON;
      liveUi.installPineLink.title = pineLinkInstallBusy
        ? 'Installing PineLink service & initializing local Parakeet V3\u2026'
        : ready
          ? ('PineLink service active (' + (pineLinkStatus.model || 'local Parakeet V3') + '). Click to reinstall or update.')
          : running
            ? 'PineLink service running (initializing local Parakeet V3\u2026). Click to reinstall.'
            : 'Install PineLink Windows service on this computer and initialize local Parakeet V3 transcription';
      liveUi.installPineLink.setAttribute('aria-label', liveUi.installPineLink.title);
    }
    liveUi.quick.disabled = nativeBusy || liveLinkEnabled() || !bridge || typeof bridge.pinespeakQuickCapture !== 'function' || !!(nativeStatus && nativeStatus.quick_supported === false);
    liveUi.quick.textContent = quickActive() ? 'Finish quick capture' : 'Record to clipboard';
    liveUi.latest.disabled = latestBusy || !bridge || typeof bridge.post !== 'function';
    liveUi.latest.textContent = latestBusy ? 'Getting latest words\u2026' : 'Copy latest words';
    liveUi.latestCancel.hidden = !latestBusy;
    liveUi.quick.title = liveLinkEnabled() ? 'Turn off Live Link before starting quick capture' : 'Record a short phrase and copy it to this computer';
    liveUi.held.hidden = !(nativeStatus && Number(nativeStatus.queued_chars) > 0 && bridge && typeof bridge.pinespeakLivePendingText === 'function');
    liveUi.held.disabled = nativeBusy;
    liveUi.cancel.hidden = !quickActive();
    liveUi.cancel.disabled = nativeBusy;
    liveUi.status.textContent = latestMessage || nativeMessage || nativeLabel() || 'Live Link requires the Pine Box desktop app.';
  }
  function acceptNativeStatus(value, preserveMessage = false) {
    if (!value || typeof value !== 'object') return;
    nativeStatus = value; if (!preserveMessage) nativeMessage = ''; renderNativeState();
  }
  async function refreshNativeState(preserveMessage = false) {
    try {
      const bridge = api();
      if (typeof bridge.pinespeakLiveStatus !== 'function') { nativeStatus = null; renderNativeState(); return; }
      const current = generation;
      const value = await bridge.pinespeakLiveStatus();
      if (current === generation) acceptNativeStatus(value, preserveMessage);
    } catch (_) { /* Keep the most recent authoritative native state during a transient IPC failure. */ }
  }
  function attachNativeState() {
    try {
      const bridge = api();
      if (typeof bridge.onPinespeakLiveState === 'function') {
        const cleanup = bridge.onPinespeakLiveState(acceptNativeStatus);
        if (typeof cleanup === 'function') nativeUnsubscribe = cleanup;
      }
    } catch (_) {}
  }
  async function refreshPineLinkStatus() {
    try {
      const bridge = api();
      if (typeof bridge.pinespeakPineLinkStatus !== 'function') return;
      const result = await bridge.pinespeakPineLinkStatus();
      if (result && typeof result === 'object') { pineLinkStatus = result; renderNativeState(); }
    } catch (_) {}
  }
  async function installPineLinkService(event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    if (pineLinkInstallBusy) return;
    let bridge = null; try { bridge = api(); } catch (_) {}
    if (!bridge || typeof bridge.pinespeakPineLinkInstall !== 'function') {
      nativeMessage = 'Update Pine Box desktop to install the PineLink service.';
      renderNativeState(); return;
    }
    pineLinkInstallBusy = true;
    nativeMessage = 'Installing PineLink service & initializing local Parakeet V3\u2026';
    renderNativeState();
    try {
      const res = await bridge.pinespeakPineLinkInstall();
      if (res && typeof res === 'object') pineLinkStatus = res;
      nativeMessage = (res && res.message) || (res && res.ready ? 'PineLink installed and Parakeet V3 is ready.' : 'PineLink service installed.');
    } catch (error) {
      nativeMessage = 'PineLink install failed: ' + readableError(error);
    } finally {
      pineLinkInstallBusy = false;
      renderNativeState();
      refreshPineLinkStatus();
    }
  }
  async function toggleLiveSpeak() { return toggleLive(); }
  async function toggleLive() {
    if (nativeBusy || !nativeStatus) return;
    const enabled = !liveLinkEnabled();
    // Older desktop hosts map this public call to continuous RTC capture.
    // Require the new physical-button/quiet-activity contract before enabling.
    if (enabled && !quietButtonHost()) {
      nativeMessage = QUIET_LINK_UPDATE;
      if (!liveMenu) openLiveMenu();
      renderNativeState();
      return;
    }
    if ((!buttonSupported() && enabled) || rtcCaptureActive()) return;
    nativeBusy = true; nativeMessage = ''; renderNativeState();
    try {
      const bridge = api();
      if (enabled && !await flushSilence()) return;
      acceptNativeStatus(await bridge.pinespeakLiveSetEnabled(enabled));
      if (!['error','unavailable'].includes(nativeStatus.state)) { close(false); closeLiveMenu(); }
    } catch (error) {
      nativeMessage = readableError(error); if (liveMenu) liveUi.status.textContent = nativeMessage;
    } finally { nativeBusy = false; renderNativeState(); }
  }
  async function quickCapture() {
    clearTimeout(micClickTimer);
    if (nativeBusy) return;
    nativeBusy = true; nativeMessage = ''; renderNativeState();
    try {
      const bridge = api();
      if (typeof bridge.pinespeakQuickCapture !== 'function') {
        nativeMessage = 'Quick voice clipboard requires the Pine Box desktop app.'; openLiveMenu(); renderNativeState(); return;
      }
      if (!quickActive() && !await flushSilence()) return;
      closeLiveMenu();
      acceptNativeStatus(await bridge.pinespeakQuickCapture());
    } catch (error) {
      nativeMessage = readableError(error); openLiveMenu(); renderNativeState();
    } finally { nativeBusy = false; renderNativeState(); }
  }
  async function cancelQuickCapture() {
    if (!quickActive()) return;
    try {
      const bridge = api();
      if (typeof bridge.pinespeakQuickCancel === 'function')
        acceptNativeStatus(await bridge.pinespeakQuickCancel());
    } catch (error) { nativeMessage = readableError(error); if (liveMenu) liveUi.status.textContent = nativeMessage; }
  }
  async function copyHeldWords() {
    try {
      const bridge = api(), text = await bridge.pinespeakLivePendingText();
      if (!text) { nativeMessage = 'No unexpired words are waiting.'; renderNativeState(); return; }
      const copied = typeof bridge.copyText === 'function' && await bridge.copyText(text) === true;
      nativeMessage = copied ? 'Held words copied. Paste them into your chosen text field.' : 'The native clipboard is unavailable.';
      renderNativeState();
    } catch (error) { nativeMessage = readableError(error); renderNativeState(); }
  }
  function silenceValue() {
    const actual = Number(nativeStatus && nativeStatus.silence_seconds);
    if (Number.isFinite(actual) && actual >= 0.02 && actual <= 4) return actual;
    try {
      const saved = Number(root.localStorage.getItem(SILENCE_KEY));
      if (saved >= 0.02 && saved <= 4) return saved;
    } catch (_) {}
    return 1.5;
  }
  function commitSilence() {
    clearTimeout(silenceTimer);
    if (silenceBusy) return silenceTask;
    if (silencePending == null) return Promise.resolve(true);
    const value = silencePending; silencePending = null; silenceBusy = true;
    renderNativeState();
    silenceTask = applySilence(value);
    return silenceTask;
  }
  async function flushSilence() {
    if (!await commitSilence()) return false;
    return silencePending == null ? true : flushSilence();
  }
  async function applySilence(value) {
    try {
      const bridge = api();
      if (typeof bridge.pinespeakLiveSetSilence !== 'function') throw new Error('Silence delay requires the Pine Box desktop app.');
      const result = await bridge.pinespeakLiveSetSilence(value);
      acceptNativeStatus(result);
      const accepted = Number(result && result.silence_seconds);
      const saved = Number.isFinite(accepted) ? accepted : value;
      try { root.localStorage.setItem(SILENCE_KEY, String(saved)); } catch (_) {}
      if (nativeStatus && !Number.isFinite(accepted)) nativeStatus.silence_seconds = saved;
      nativeMessage = 'Silence delay set to ' + saved.toFixed(2) + ' seconds for Live Link and quick capture.';
      return true;
    } catch (error) { nativeMessage = readableError(error); return false; }
    finally {
      silenceBusy = false; renderNativeState();
      if (silencePending != null) silenceTimer = setTimeout(commitSilence, 250);
    }
  }
  async function copyExactText(text, current = () => true) {
    if (!current()) return;
    if (typeof text !== 'string' || !text.trim()) throw new Error('No words are ready to copy.');
    const bridge = api();
    if (typeof bridge.copyText === 'function' && await bridge.copyText(text) === true) return;
    if (!current()) return;
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text); return;
    }
    throw new Error('Clipboard is unavailable on this computer. Open recordings to copy manually.');
  }
  function cancelLatestCopy(showMessage = false) {
    ++latestTurn; clearTimeout(latestTimer); latestTimer = null; latestBusy = false;
    latestMessage = showMessage ? 'Copy cancelled. Any background processing continues in History.' : '';
    renderNativeState();
  }
  function latestCurrent(turn) { return latestBusy && !!liveMenu && turn === latestTurn; }
  async function advanceLatest(result, turn, expectedId = null) {
    if (!latestCurrent(turn)) return;
    try {
      const extractionId = expectedId || result.id;
      if (typeof extractionId !== 'string' || !extractionId || result.id !== extractionId)
        throw new Error('PineSpeak returned a different extraction request. Try again.');
      if (result.state === 'ready') {
        if (typeof result.text !== 'string' || !result.text.trim()) throw new Error('The latest recording contains no transcribed words.');
        await copyExactText(result.text, () => latestCurrent(turn));
        if (!latestCurrent(turn)) return;
        latestBusy = false; latestMessage = 'Latest words copied. Paste into any app.'; renderNativeState(); return;
      }
      if (result.state === 'error') throw new Error(typeof result.message === 'string' && result.message.trim() ? result.message : 'The latest recording could not be transcribed. Try again or choose it in History.');
      const stages = {
        queued: 'Checking the latest Clip recording\u2026',
        waiting_for_device: 'Waiting for your Clip. It will sync when it returns.',
        waiting_for_idle: 'Finish recording with the Clip button. Waiting for the latest block\u2026',
        synchronizing: 'Saving the latest recording from your Clip\u2026',
        transcribing: 'Transcribing your latest words\u2026'
      };
      if (!stages[result.state]) throw new Error('PineSpeak returned an incomplete extraction status.');
      latestMessage = stages[result.state]; renderNativeState();
      latestTimer = setTimeout(async () => {
        if (!latestCurrent(turn)) return;
        try { await advanceLatest(await request('get', '/extract/' + encodeURIComponent(extractionId)), turn, extractionId); }
        catch (error) { failLatest(error, turn); }
      }, 900);
    } catch (error) { failLatest(error, turn); }
  }
  function failLatest(error, turn) {
    if (!latestCurrent(turn)) return;
    latestBusy = false; latestMessage = readableError(error); renderNativeState();
  }
  async function copyLatestWords() {
    if (latestBusy) return;
    if (!liveMenu) openLiveMenu();
    latestBusy = true; const turn = ++latestTurn;
    latestMessage = 'Checking the latest Clip recording\u2026'; renderNativeState();
    try { await advanceLatest(await request('post', '/extract/latest', {}), turn); }
    catch (error) { failLatest(error, turn); }
  }
  function captureMessage(text, kind) {
    if (!captureOverlay) return;
    captureUi.notice.textContent = text || ''; captureUi.notice.hidden = !text;
    captureUi.notice.dataset.kind = kind || 'info';
  }
  function captureControls() {
    if (!captureOverlay) return;
    captureUi.refresh.disabled = captureBusy;
    captureUi.previous.disabled = captureBusy || captureOffset <= 0;
    captureUi.next.disabled = captureBusy || captureOffset + CAPTURE_PAGE >= captureTotal;
    captureUi.range.textContent = captureTotal ? (captureOffset + 1) + '\u2013' + Math.min(captureOffset + captureItems.length, captureTotal) + ' of ' + captureTotal : 'No captures';
    for (const control of captureUi.list.querySelectorAll('.pinespeak-capture-copy')) control.disabled = captureCopyBusy || control.dataset.ready !== 'true';
  }
  function renderCaptureHistory(resetScroll = false) {
    if (!captureOverlay) return;
    const scroll = resetScroll ? 0 : captureUi.list.scrollTop;
    const focused = captureUi.list.contains(document.activeElement) && document.activeElement.closest('.pinespeak-capture-row');
    const focusedId = focused && focused.dataset.id;
    captureUi.list.replaceChildren();
    if (!captureItems.length) captureUi.list.append(node('p', 'pinespeak-empty', captureBusy ? 'Loading your captures\u2026' :
      captureQuery ? 'No captures match your search.' : 'No previous captures yet. Saved recordings and new voice captures will appear here.'));
    for (const item of captureItems) {
      const row = node('article', 'pinespeak-capture-row'); row.setAttribute('role', 'listitem'); row.dataset.id = item.id;
      const content = node('div', 'pinespeak-capture-content');
      const title = String(item.title || 'Saved transcript');
      const heading = node('h3', 'pinespeak-capture-title', title); heading.title = title;
      const source = {clip: 'Clip recording', live_link: 'Live Link', quick_clipboard: 'Voice clipboard', nabu: 'Nabu dictation'}[item.source] || 'Saved capture';
      const time = typeof item.saved_at === 'number' ? item.saved_at * 1000 : item.saved_at;
      const date = time ? new Date(time) : null;
      const saved = date && Number.isFinite(date.getTime()) ? date.toLocaleString(undefined, {month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}) : '';
      const partial = item.completion === 'partial' || item.status === 'partial';
      const meta = node('div', 'pinespeak-capture-meta', [source, saved, partial ? 'Partial capture' : ''].filter(Boolean).join(' \u00b7 '));
      const text = typeof item.text === 'string' ? item.text : '';
      const ready = item.transcript_ready === true && !!text.trim();
      const preview = node('p', 'pinespeak-capture-preview', text.trim() ? text.slice(0, 700) : 'Transcript pending. PineSpeak will process this recording when available.');
      const copy = button('', () => copyCapture(item.id), 'pinespeak-icon-action pinespeak-capture-copy');
      copy.innerHTML = COPY_ICON; copy.dataset.ready = String(ready);
      copy.title = ready ? 'Copy transcript' : 'Transcript is not ready';
      copy.setAttribute('aria-label', 'Copy transcript: ' + title);
      content.append(heading, meta, preview); row.append(content, copy); captureUi.list.append(row);
    }
    captureUi.list.scrollTop = scroll; captureControls();
    if (focusedId) {
      const row = [...captureUi.list.children].find(item => item.dataset.id === focusedId);
      const copy = row && row.querySelector('.pinespeak-capture-copy');
      if (copy && !copy.disabled) copy.focus({preventScroll:true});
    }
  }
  async function loadCaptureHistory(nextOffset = captureOffset, quiet = false) {
    if (!captureOverlay || quiet && (captureBusy || captureCopyBusy || captureSearchTimer != null || Date.now() < captureCopyFeedbackUntil)) return;
    const turn = ++captureTurn, oldOffset = captureOffset;
    captureBusy = true;
    if (!quiet) captureMessage('Loading capture history\u2026');
    captureControls();
    try {
      const result = await request('get', '/history?limit=' + CAPTURE_PAGE + '&offset=' + nextOffset + '&q=' + encodeURIComponent(captureQuery));
      if (!captureOverlay || turn !== captureTurn) return;
      // Copy feedback and pending clipboard work take priority over a background list refresh.
      if (quiet && (captureCopyBusy || Date.now() < captureCopyFeedbackUntil)) {
        captureBusy = false; captureControls(); return;
      }
      if (!Array.isArray(result.items) || !Number.isFinite(Number(result.total))) throw new Error('PineSpeak returned an incomplete history page.');
      const total = Math.max(0, Number(result.total));
      const changed = nextOffset !== oldOffset || total !== captureTotal || JSON.stringify(result.items) !== JSON.stringify(captureItems);
      captureItems = result.items; captureTotal = total;
      captureOffset = nextOffset; captureBusy = false;
      if (!quiet || captureLoadError) captureMessage('');
      captureLoadError = false;
      if (!quiet || changed) renderCaptureHistory(oldOffset !== nextOffset);
      else captureControls();
    } catch (error) {
      if (!captureOverlay || turn !== captureTurn) return;
      captureBusy = false;
      if (quiet && (captureCopyBusy || Date.now() < captureCopyFeedbackUntil)) { captureControls(); return; }
      captureLoadError = true;
      captureMessage('Could not load capture history. Use Refresh to try again.', 'error'); captureControls();
    }
  }
  async function copyCapture(id) {
    if (!captureOverlay || captureCopyBusy || typeof id !== 'string' || !/^(recording|capture):[A-Za-z0-9_-]{1,80}$/.test(id)) return;
    captureCopyBusy = true; captureLoadError = false; const panel = captureOverlay;
    captureMessage('Copying transcript\u2026'); captureControls();
    try {
      const item = await request('get', '/history/' + encodeURIComponent(id));
      if (captureOverlay !== panel) return;
      if (item.id !== id) throw new Error('The selected transcript is unavailable.');
      await copyExactText(item.text, () => captureOverlay === panel);
      if (captureOverlay === panel) { captureCopyFeedbackUntil = Date.now() + 1800; captureMessage('Copied. Paste into any app.'); }
    } catch (error) {
      if (captureOverlay === panel) { captureCopyFeedbackUntil = Date.now() + 1800; captureMessage('Could not copy this transcript. Refresh and try again.', 'error'); }
    } finally {
      if (captureOverlay === panel) { captureCopyBusy = false; captureControls(); }
    }
  }
  function closeCaptureHistory(restore = false) {
    ++captureTurn; clearTimeout(captureSearchTimer); captureSearchTimer = null;
    if (!captureOverlay) return;
    captureOverlay.remove(); captureOverlay = null; captureUi = {}; captureBusy = false; captureCopyBusy = false;
    updateUiBlocked(); if (restore && mic) mic.focus();
  }
  function openCaptureHistory() {
    clearTimeout(micClickTimer); closeLiveMenu(); close(false); closeCaptureHistory();
    captureOffset = 0; captureTotal = 0; captureItems = []; captureQuery = ''; captureLoadError = false; captureCopyFeedbackUntil = 0;
    captureOverlay = node('div', 'pinespeak-overlay');
    const panel = node('section', 'pinespeak-popup pinespeak-capture-panel');
    panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', 'Capture history');
    const head = node('div', 'pinespeak-head');
    const closeButton = button('\u00d7', () => closeCaptureHistory(true), 'pinespeak-close');
    closeButton.setAttribute('aria-label', 'Close capture history');
    captureUi.refresh = button('Refresh', () => loadCaptureHistory());
    captureUi.refresh.setAttribute('aria-label', 'Refresh capture history');
    head.append(node('div', 'pinespeak-title', 'Capture history'), captureUi.refresh, closeButton);
    const search = node('div', 'pinespeak-capture-search'), input = node('input');
    input.placeholder = 'Search all transcripts'; input.setAttribute('aria-label', 'Search capture history');
    input.addEventListener('input', () => {
      captureQuery = input.value; ++captureTurn; captureBusy = false; clearTimeout(captureSearchTimer);
      captureSearchTimer = setTimeout(() => { captureSearchTimer = null; loadCaptureHistory(0); }, 250);
    });
    search.append(input);
    captureUi.notice = node('div', 'pinespeak-capture-notice'); captureUi.notice.setAttribute('role', 'status'); captureUi.notice.setAttribute('aria-live', 'polite');
    captureUi.list = node('div', 'pinespeak-capture-list'); captureUi.list.setAttribute('role', 'list'); captureUi.list.setAttribute('aria-label', 'Previous capture transcripts');
    const pages = node('div', 'pinespeak-pages');
    captureUi.previous = button('\u2039', () => loadCaptureHistory(Math.max(0, captureOffset - CAPTURE_PAGE)));
    captureUi.previous.setAttribute('aria-label', 'Previous captures');
    captureUi.next = button('\u203a', () => loadCaptureHistory(captureOffset + CAPTURE_PAGE));
    captureUi.next.setAttribute('aria-label', 'Next captures');
    captureUi.range = node('span', ''); pages.append(captureUi.previous, captureUi.range, captureUi.next);
    panel.append(head, search, captureUi.notice, captureUi.list, pages); captureOverlay.append(panel);
    ['click','dblclick','mousedown','mouseup','pointerdown','pointerup','contextmenu','wheel'].forEach(name => captureOverlay.addEventListener(name, e => e.stopPropagation()));
    captureOverlay.addEventListener('click', e => { if (e.target === captureOverlay) closeCaptureHistory(); });
    captureOverlay.addEventListener('contextmenu', e => e.preventDefault());
    document.body.append(captureOverlay); updateUiBlocked(); renderCaptureHistory(); loadCaptureHistory(); closeButton.focus();
  }
  function closeLiveMenu() {
    cancelLatestCopy();
    if (!liveMenu) return;
    liveMenu.remove(); liveMenu = null; liveUi = {}; updateUiBlocked();
  }
  function openLiveMenu(event) {
    if (event) { event.preventDefault(); event.stopPropagation(); }
    clearTimeout(micClickTimer); closeLiveMenu(); closeCaptureHistory();
    liveMenu = node('div', 'pinespeak-overlay pinespeak-live-overlay');
    const menu = node('div', 'pinespeak-popup pinespeak-live-menu');
    menu.setAttribute('role', 'menu'); menu.setAttribute('aria-label', 'PineSpeak microphone');
    const liveRow = node('div', 'pinespeak-live-row');
    liveUi.toggle = button('', toggleLive, 'pinespeak-live-toggle');
    liveUi.toggle.setAttribute('role', 'menuitemcheckbox');
    liveUi.toggle.setAttribute('aria-label', 'Live Link');
    liveUi.check = node('span', 'pinespeak-live-check'); liveUi.check.setAttribute('aria-hidden', 'true');
    liveUi.toggle.append(liveUi.check, node('span', '', 'Live Link'));
    liveUi.installPineLink = button('', installPineLinkService, 'pinespeak-pinelink-install');
    liveUi.installPineLink.innerHTML = INSTALL_ICON;
    liveUi.installPineLink.setAttribute('role', 'menuitem');
    liveUi.installPineLink.title = 'Install PineLink Windows service on this computer and initialize local Parakeet V3 transcription';
    liveUi.installPineLink.setAttribute('aria-label', liveUi.installPineLink.title);
    liveRow.append(liveUi.toggle, liveUi.installPineLink);
    const latestRow = node('div', 'pinespeak-latest-row');
    liveUi.latest = button('Copy latest words', copyLatestWords, 'pinespeak-latest-action'); liveUi.latest.setAttribute('role', 'menuitem');
    liveUi.latest.title = 'Fetch the newest Clip recording, transcribe it, and copy its words to this computer';
    const captureHistory = button('', openCaptureHistory, 'pinespeak-icon-action');
    captureHistory.innerHTML = HISTORY_ICON; captureHistory.title = 'Capture history'; captureHistory.setAttribute('role', 'menuitem'); captureHistory.setAttribute('aria-label', 'Capture history');
    latestRow.append(liveUi.latest, captureHistory);
    liveUi.latestCancel = button('Cancel latest copy', () => cancelLatestCopy(true), 'pinespeak-quick-action'); liveUi.latestCancel.setAttribute('role', 'menuitem');
    liveUi.quick = button('Record to clipboard', quickCapture, 'pinespeak-quick-action');
    liveUi.quick.setAttribute('role', 'menuitem');
    liveUi.held = button('Copy held words', copyHeldWords, 'pinespeak-quick-action'); liveUi.held.setAttribute('role', 'menuitem');
    liveUi.cancel = button('Cancel quick capture', cancelQuickCapture, 'pinespeak-quick-action');
    liveUi.cancel.setAttribute('role', 'menuitem');
    const library = button('Open recordings', () => { closeLiveMenu(); open({tab: 'library'}); }, 'pinespeak-quick-action');
    library.setAttribute('role', 'menuitem');
    const history = button('History', () => { closeLiveMenu(); open({tab: 'history'}); }, 'pinespeak-quick-action');
    history.setAttribute('role', 'menuitem');
    liveUi.status = node('div', 'pinespeak-live-state'); liveUi.status.setAttribute('aria-live', 'polite');
    const silence = node('div', 'pinespeak-silence');
    const silenceLabel = node('label', '', 'Silence before transcription');
    liveUi.silenceValue = node('span', '', silenceValue().toFixed(2) + ' s');
    liveUi.silence = node('input'); liveUi.silence.type = 'range';
    liveUi.silence.min = '0.02'; liveUi.silence.max = '4'; liveUi.silence.step = '0.02';
    liveUi.silence.value = String(silenceValue()); liveUi.silence.id = 'pinespeak-silence-delay';
    liveUi.silence.setAttribute('aria-label', 'Silence delay in seconds');
    silenceLabel.htmlFor = liveUi.silence.id; silenceLabel.append(liveUi.silenceValue);
    liveUi.silence.addEventListener('input', () => {
      silencePending = Number(liveUi.silence.value);
      liveUi.silenceValue.textContent = silencePending.toFixed(2) + ' s';
      clearTimeout(silenceTimer); silenceTimer = setTimeout(commitSilence, 300);
    });
    liveUi.silence.addEventListener('change', () => {
      clearTimeout(silenceTimer); silenceTimer = setTimeout(commitSilence, 120);
    });
    silence.append(silenceLabel, liveUi.silence,
      node('small', '', 'Applies to Live Link and quick capture. Clip pause timing is approximate (about 0.2 s updates).'));
    menu.append(liveRow,
      node('div', 'pinespeak-live-explainer', 'Arms quietly on this computer. Press the Clip button to record, then press again or pause to transcribe. The activity pill appears while recording or processing.'),
      node('div', 'pinespeak-live-explainer', 'Choose a text field before recording. Text goes into that field if it stays available, or to this computer\'s clipboard.'),
      latestRow, liveUi.latestCancel, liveUi.quick, liveUi.cancel, liveUi.held, silence, history, library, liveUi.status);
    liveMenu.append(menu);
    ['click','dblclick','mousedown','mouseup','pointerdown','pointerup','contextmenu','wheel'].forEach(name => liveMenu.addEventListener(name, e => e.stopPropagation()));
    liveMenu.addEventListener('contextmenu', e => e.preventDefault());
    liveMenu.addEventListener('click', e => { if (e.target === liveMenu) closeLiveMenu(); });
    liveMenu.addEventListener('keydown', e => {
      e.stopPropagation();
      if (e.key === 'Escape') { e.preventDefault(); cancelQuickCapture(); closeLiveMenu(); if (mic) mic.focus(); }
      if (e.target === liveUi.silence && e.key !== 'Tab') return;
      if (!['ArrowDown','ArrowUp','Tab'].includes(e.key)) return;
      e.preventDefault();
      const controls = Array.from(menu.querySelectorAll('button:not(:disabled),input:not(:disabled)')).filter(item => item.getClientRects().length);
      const direction = e.key === 'ArrowUp' || (e.key === 'Tab' && e.shiftKey) ? -1 : 1;
      const index = controls.indexOf(document.activeElement);
      if (controls.length) controls[(index + direction + controls.length) % controls.length].focus();
    });
    document.body.append(liveMenu);
    const anchor = mic && mic.getBoundingClientRect();
    const x = event && event.clientX || anchor && anchor.left || 6;
    const y = event && event.clientY || anchor && anchor.bottom || 24;
    const bounds = menu.getBoundingClientRect();
    menu.style.left = Math.max(6, Math.min(x, root.innerWidth - bounds.width - 6)) + 'px';
    menu.style.top = Math.max(6, Math.min(y, root.innerHeight - bounds.height - 6)) + 'px';
    updateUiBlocked(); renderNativeState(); refreshNativeState(true); refreshPineLinkStatus();
    const first = menu.querySelector('button:not(:disabled)'); if (first) first.focus();
  }
  function quickEscape(event) {
    if (event.key !== 'Escape') return;
    if (captureOverlay) { event.preventDefault(); closeCaptureHistory(true); return; }
    if (quickActive()) { event.preventDefault(); cancelQuickCapture(); }
    if (liveMenu) { event.preventDefault(); closeLiveMenu(); if (mic) mic.focus(); }
  }
  function renderAutomation() {
    if (!overlay || !ui.presence || !automation || !serviceConnected) return;
    const status = automation, count = value => Math.max(0, Math.floor(Number(value) || 0));
    const waiting = count(status.pending_sync), transcribing = count(status.pending_transcriptions);
    const failed = count(status.failed), parts = [];
    if (!status.enabled) parts.push('Automatic import is off');
    else {
      const phase = status.device_phase || status.phase || 'idle';
      const text = {
        discovering: 'Finding new recordings', synchronizing: 'Saving recordings from Clip',
        checking: 'Checking Clip for new recordings', waiting_for_device: 'Waiting for Clip to return',
        recording: 'Recording on Clip; import starts after you stop',
        paused_live_link: 'Voice capture is using Clip; import resumes when it ends',
        idle: connected() ? 'Watching for new recordings' : 'Waiting for Clip to return',
        manual: 'Automatic import is off'
      };
      parts.push(text[phase] || 'Automatic import is on');
      if (waiting) parts.push(waiting + ' clip' + (waiting === 1 ? '' : 's') + ' to save');
      if (transcribing || status.transcription_phase === 'transcribing')
        parts.push('Transcribing ' + (transcribing || 1) + ' saved clip' + (transcribing === 1 || !transcribing ? '' : 's'));
      else if (status.last_transcribed) parts.push('Latest transcript ready');
    }
    if (failed) parts.push(failed + ' clip' + (failed === 1 ? '' : 's') + ' need' + (failed === 1 ? 's' : '') + ' attention');
    const line = node('div', 'pinespeak-automation', parts.join(' \u00b7 '));
    line.dataset.state = failed ? 'error' : String(status.phase || 'idle');
    line.title = 'PineSpeak runs on Spark and processes saved audio even while this window is closed.';
    ui.presence.append(line);
  }
  function syncPresence() {
    renderNativeState();
    if (!overlay) return;
    const battery = clip && clip.status && clip.status.battery;
    const stateText = state().toLowerCase().replace(/_/g, ' ');
    ui.presence.textContent = !serviceConnected ?
      'PineSpeak is unavailable. Your visible library remains here; connection retries automatically.' :
      connected() ? 'Clip connected' + (battery != null ? ' \u00b7 ' + battery + '% battery' : '') +
        (stateText ? ' \u00b7 ' + stateText : '') + (clip.busy ? ' \u00b7 syncing' : '') :
      'Clip is away. Saved transcripts still work. PineSpeak reconnects and syncs when it returns.';
    renderAutomation();
    ui.record.textContent = /RECORD|PAUSE/.test(state()) ? 'Stop recording' : 'Start recording';
    ui.record.disabled = actionBusy || !connected() || !!(clip && clip.busy) || !state() || !!(nativeStatus && nativeStatus.enabled);
    ui.sync.disabled = actionBusy || !serviceConnected;
    ui.sync.textContent = connected() ? 'Sync Clip' : 'Sync when available';
    renderActionState();
  }
  async function refreshPresence() {
    if (root.pineSpeakManager && !managerVisible) return;
    const current = generation;
    try {
      const result = await request('get', '/status');
      if (current !== generation) return;
      serviceConnected = result.service_connected !== false;
      clip = (result.items || []).find(item => item.id === 'Clip_B1FB') || (result.items || [])[0] || null;
      automation = clip && clip.automation || result.automation || null;
      lastStatusError = result.error || '';
    } catch (error) {
      if (current !== generation) return;
      serviceConnected = false; clip = null; automation = null; lastStatusError = readableError(error);
    }
    syncPresence();
  }
  function renderActionState() {
    if (!overlay) return;
    const isEntry = selected && selected.kind !== 'session', trashed = !!(selected && selected.trashed);
    const date = datedTab(tab) && isEntry ? savedDate(selected) : null;
    ui.savedDate.hidden = !date;
    ui.savedDate.textContent = date ? date.label : '';
    if (date) ui.savedDate.dateTime = date.iso;
    const usable = isEntry && !trashed, text = ui.text.value.trim();
    ui.copy.disabled = !isEntry || !text;
    ui.transcribe.hidden = !usable;
    ui.transcribe.disabled = actionBusy || !serviceConnected || !usable || blocked(selected) ||
      !!(jobFor(selected) && !['failed'].includes(jobFor(selected).state));
    ui.fetch.hidden = !selected || selected.kind !== 'session';
    ui.fetch.disabled = actionBusy || !serviceConnected || !selected;
    ui.save.hidden = !usable;
    ui.save.disabled = actionBusy || !serviceConnected || !usable || !drafts.has(selected.id);
    ui.play.hidden = !usable;
    ui.play.disabled = actionBusy || audioLoading || !serviceConnected || !usable || blocked(selected);
    ui.exportAudio.hidden = !usable;
    ui.exportAudio.disabled = actionBusy || !serviceConnected || !usable || blocked(selected);
    ui.exportText.hidden = !usable;
    ui.exportText.disabled = actionBusy || !usable || !text;
    ui.trash.hidden = !usable;
    ui.trash.disabled = actionBusy || !serviceConnected || !usable;
    ui.restore.hidden = !trashed;
    ui.restore.disabled = actionBusy || !serviceConnected || !trashed;
    ui.deleteClip.hidden = !selected || selected.kind !== 'session';
    ui.deleteClip.disabled = actionBusy || !connected() || !selected || !!(clip && clip.busy) || !/^IDLE$/.test(state());
    ui.management.hidden = !selected;
    renderReference();
    if (ui.send) ui.send.disabled = !text || !ui.targets.value || actionBusy || trashed;
  }
  function normalizeTags(list) {
    const out = [], seen = new Set();
    for (const raw of list || []) {
      if (typeof raw !== 'string') continue;
      const tag = raw.replace(/\s+/g, ' ').trim().slice(0, 64), key = tag.toLowerCase();
      if (tag && !seen.has(key)) { seen.add(key); out.push(tag); }
      if (out.length >= 60) break;
    }
    return out;
  }
  function cacheTagsLocally() {
    try { root.localStorage.setItem(TAGS_KEY, JSON.stringify(savedTags)); } catch (_) {}
  }
  async function loadSavedTags() {
    try {
      const data = await request('get', '/tags');
      if (data && Array.isArray(data.tags)) {
        savedTags = normalizeTags(data.tags);
        cacheTagsLocally();
        renderTagTray(); renderList();
      }
    } catch (_) {}
  }
  async function persistSavedTags(next) {
    savedTags = normalizeTags(next);
    cacheTagsLocally();
    renderTagTray(); renderList();
    try {
      const data = await request('post', '/tags', {tags: savedTags});
      if (data && Array.isArray(data.tags)) {
        savedTags = normalizeTags(data.tags);
        cacheTagsLocally();
        renderTagTray(); renderList();
      }
    } catch (_) {}
  }
  function addSavedTag(raw) {
    const term = String(raw || '').replace(/\s+/g, ' ').trim().slice(0, 64);
    if (!term) return;
    if (savedTags.some(t => t.toLowerCase() === term.toLowerCase())) {
      applyTagFilter(term); return;
    }
    persistSavedTags([...savedTags, term]);
  }
  function removeSavedTag(tag) {
    const key = String(tag || '').toLowerCase();
    const next = savedTags.filter(t => t.toLowerCase() !== key);
    if (query.trim().toLowerCase() === key) {
      query = ''; if (ui.search) ui.search.value = ''; offset = 0; ++librarySequence; libraryBusy = false; refreshLibrary();
    }
    persistSavedTags(next);
  }
  function applyTagFilter(tag) {
    const key = String(tag || '').toLowerCase();
    const active = query.trim().toLowerCase() === key;
    query = active ? '' : tag;
    if (ui.search) ui.search.value = query;
    offset = 0; ++librarySequence; libraryBusy = false;
    clearTimeout(searchTimer);
    renderTagTray();
    refreshLibrary();
  }
  function matchingTagsFor(item) {
    if (!savedTags.length || !item) return [];
    const hay = (String(item.title || '') + ' ' + transcript(item)).toLowerCase();
    if (!hay.trim()) return [];
    return savedTags.filter(tag => hay.includes(tag.toLowerCase()));
  }
  async function copyAllMatching() {
    const rows = tab === 'trash' ? trashEntries : tab === 'clip' ? sessions : entries;
    const parts = rows.map(item => transcript(item).trim()).filter(Boolean);
    if (!parts.length) { message('No matching transcripts to copy.', 'error'); return; }
    const combined = parts.join('\n\n');
    try {
      const bridge = api();
      if (typeof bridge.copyText === 'function') {
        const ok = await bridge.copyText(combined);
        if (ok === false) throw new Error('Clipboard copy failed');
      } else if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(combined);
      }
      message('Copied ' + parts.length + ' matching transcript' + (parts.length === 1 ? '' : 's') + ' to clipboard.');
    } catch (_) {
      message('Could not copy matching transcripts.', 'error');
    }
  }
  function renderTagTray() {
    if (!overlay || !ui.tagTray) return;
    ui.tagTray.replaceChildren();
    const activeKey = query.trim().toLowerCase();
    if (!savedTags.length) {
      ui.tagTray.append(node('span', 'pinespeak-tag-empty', 'Type in search and click + Tag to pin filter bubbles here.'));
      return;
    }
    for (const tag of savedTags) {
      const isActive = activeKey === tag.toLowerCase();
      const pill = node('span', 'pinespeak-tag-bubble' + (isActive ? ' is-active' : ''));
      const label = button(tag, () => applyTagFilter(tag), 'pinespeak-tag-label');
      label.title = isActive ? 'Clear tag filter' : 'Filter entries containing "' + tag + '"';
      label.setAttribute('aria-pressed', String(isActive));
      const del = button('\u00d7', event => { event.stopPropagation(); removeSavedTag(tag); }, 'pinespeak-tag-remove');
      del.title = 'Remove tag "' + tag + '"';
      del.setAttribute('aria-label', 'Remove tag ' + tag);
      pill.append(label, del);
      ui.tagTray.append(pill);
    }
    if (activeKey && savedTags.some(t => t.toLowerCase() === activeKey)) {
      const copyAll = button('Copy all', copyAllMatching, 'pinespeak-tag-copyall');
      copyAll.title = 'Copy all transcripts matching this tag';
      ui.tagTray.append(copyAll);
    }
  }
  function renderList() {
    if (!overlay) return;
    const pageKey = JSON.stringify([tab, offset, query]);
    const previousScroll = savedTab(tab) && ui.list.dataset.pageKey === pageKey ? ui.list.scrollTop : 0;
    ui.list.replaceChildren();
    ui.list.dataset.pageKey = pageKey;
    ui.list.setAttribute('aria-label', tab === 'away' ? 'Recordings collected while away' : tab === 'history' ? 'Saved transcription history' : 'Recordings');
    ui.historyNote.hidden = !datedTab(tab);
    ui.historyNote.textContent = tab === 'away' ? 'Collected after reconnecting. New clears when you open an entry on this computer.' : 'Saved recordings, newest first. Select an entry to copy or manage.';
    const items = savedTab(tab) ? entries : tab === 'trash' ? trashEntries : sessions.filter(s => !query || sessionName(s).toLowerCase().includes(query.toLowerCase()));
    const titleCounts = new Map();
    if (datedTab(tab)) items.forEach(item => titleCounts.set(sessionName(item), (titleCounts.get(sessionName(item)) || 0) + 1));
    if (!items.length) ui.list.append(node('div', 'pinespeak-empty',
      !entriesLoaded ? 'Loading recordings...' : query ? 'No recordings match this search.' :
      tab === 'trash' ? 'Trash is empty. Restored recordings return to your Library.' :
      tab === 'clip' ? 'No Clip recordings discovered yet. Sync when the Clip is nearby.' :
      tab === 'away' ? 'No recordings collected while away yet. Record on Clip, then return within range to sync.' :
      tab === 'history' ? 'No saved history yet. Record on your Clip, then let PineSpeak sync and transcribe it.' :
      'No recordings yet. Record on your Clip, then sync.'));
    items.forEach(item => {
      const isSession = tab === 'clip';
      const value = button('', () => select({ ...item, kind: isSession ? 'session' : 'entry' }, true), 'pinespeak-item');
      value.dataset.recordingId = item.id;
      value.setAttribute('aria-pressed', String(!!selected && selected.id === item.id && (selected.kind === 'session') === isSession));
      const title = sessionName(item), identifier = String(item.session_id || item.id || '');
      const displayTitle = datedTab(tab) && titleCounts.get(title) > 1 && identifier ? title + ' \u00b7 ' + identifier : title;
      const heading = node('span', 'pinespeak-item-heading');
      heading.append(node('strong', '', displayTitle));
      if (!isSession && unreadEntry(item)) {
        const badge = node('span', 'pinespeak-new-badge', 'New');
        badge.title = 'Not yet opened on this computer'; heading.append(badge);
      }
      value.append(heading);
      value.title = displayTitle;
      const job = jobFor({...item, kind: isSession ? 'session' : 'entry'});
      const jobLabel = job ? ({
        waiting_for_device: 'Waiting for Clip', queued: 'Queued for processing', downloading: 'Saving audio',
        syncing: 'Saving audio', transcribing: 'Transcribing', verifying: 'Verifying audio', failed: 'Needs attention'
      }[job.state] || String(job.state).replace(/_/g, ' ')) : '';
      const info = isSession ? [String(item.state || 'On Clip').replace(/_/g, ' '), jobLabel].filter(Boolean).join(' \u00b7 ') : item.trashed ? 'In Trash - restore to use audio' :
        [duration(item), blocked(item) ? 'Audio needs re-sync' : jobLabel || (transcript(item).trim() ? 'Transcript ready' : datedTab(tab) ? 'Transcript pending' : 'Ready to transcribe')].filter(Boolean).join(' \u00b7 ');
      value.append(node('small', '', info));
      if (!isSession && transcript(item).trim()) value.append(node('span', 'pinespeak-preview', transcript(item)));
      const date = datedTab(tab) ? savedDate(item) : null;
      if (date) {
        const saved = node('time', 'pinespeak-history-date', date.label);
        saved.dateTime = date.iso; value.append(saved);
      }
      const ref = reference(item);
      if (!isSession && ref.label) value.append(node('span', 'pinespeak-reference-badge', 'Session: ' + String(ref.label)));
      const itemTags = matchingTagsFor(item);
      if (itemTags.length) {
        const tagRow = node('span', 'pinespeak-item-tags');
        for (const tag of itemTags.slice(0, 5)) {
          tagRow.append(node('span', 'pinespeak-item-tag', tag));
        }
        value.append(tagRow);
      }
      ui.list.append(value);
    });
    const total = tab === 'away' ? awayPageTotal : tab === 'history' ? historyTotal : tab === 'library' ? entryTotal : tab === 'trash' ? trashTotal : sessionTotal;
    ui.libraryTab.textContent = 'Library (' + entryTotal + ')';
    ui.awayTab.textContent = 'While away' + (awayTotal != null ? ' (' + awayTotal + ')' : '');
    ui.awayTab.disabled = awaySupported === false;
    ui.awayTab.title = awaySupported === false ? 'Update PineSpeak to view recordings collected after reconnecting.' : '';
    ui.clipTab.textContent = 'On Clip (' + sessionTotal + ')';
    ui.trashTab.textContent = 'Trash (' + trashTotal + ')';
    ui.libraryTab.setAttribute('aria-selected', String(tab === 'library'));
    ui.historyTab.setAttribute('aria-selected', String(tab === 'history'));
    ui.awayTab.setAttribute('aria-selected', String(tab === 'away'));
    ui.clipTab.setAttribute('aria-selected', String(tab === 'clip'));
    ui.trashTab.setAttribute('aria-selected', String(tab === 'trash'));
    ui.pageLabel.textContent = total ? (offset + 1) + '-' + Math.min(offset + PAGE, total) + ' of ' + total : '0 recordings';
    ui.previous.disabled = offset === 0 || libraryBusy;
    ui.next.disabled = offset + PAGE >= total || libraryBusy;
    if (savedTab(tab)) ui.list.scrollTop = previousScroll;
  }
  function renderDetail() {
    if (!overlay) return;
    if (!selected) {
      ui.selection.textContent = 'Choose a recording';
      ui.text.value = ''; ui.text.disabled = true;
      ui.text.placeholder = 'Your spoken words will appear here.';
      ui.warning.hidden = true; ui.draft.textContent = ''; ui.job.textContent = '';
      renderActionState(); return;
    }
    ui.selection.textContent = sessionName(selected) + (duration(selected) ? ' \u00b7 ' + duration(selected) : '');
    ui.selection.title = sessionName(selected);
    const draft = drafts.get(selected.id);
    ui.text.disabled = selected.kind === 'session';
    ui.text.readOnly = !!selected.trashed;
    ui.text.value = selected.kind === 'session' ? '' : draft && draft.dirty ? draft.text : transcript(selected);
    ui.text.placeholder = selected.kind === 'session' ? 'Sync this recording to make its transcript available in the Library.' : 'No transcript yet. Select Transcribe.';
    ui.draft.textContent = selected.trashed ? 'In Trash. Restore to edit, export or transcribe this recording.' :
      draft && draft.dirty ? 'Unsaved edits. Save edits to keep them in your Library.' : 'Edit, copy or save your words. Clipboard stays on this device.';
    ui.warning.hidden = !blocked(selected) || selected.kind === 'session';
    ui.warning.textContent = blocked(selected) ? 'Saved text is preserved, but its audio needs re-sync before transcription. ' +
      String(selected.verification_error || 'Audio is not available.') : '';
    renderJob(); renderActionState();
  }
  function renderJob() {
    if (!overlay) return;
    const job = jobFor(selected);
    const unfinished = jobs.filter(j => !['complete','completed','cancelled','failed'].includes(j.state));
    ui.job.textContent = job ? 'Job: ' + job.state.replace(/_/g, ' ') + (job.error ? ' \u00b7 ' + job.error : '') :
      unfinished.length ? unfinished.length + ' job' + (unfinished.length === 1 ? '' : 's') + ' in progress' : '';
  }
  function select(item, explicit = false) {
    if (explicit) markEntryRead(item);
    if (!selected || !item || selected.id !== item.id || selected.kind !== item.kind) releaseAudio();
    if (ui.confirm) ui.confirm.hidden = true;
    selected = item; renderList(); renderDetail();
  }
  async function refreshLibrary() {
    if (!overlay || !active()) return;
    const current = generation, sequence = ++librarySequence;
    const expectedTab = tab, expectedOffset = offset, expectedQuery = query;
    libraryBusy = true;
    try {
      const path = expectedTab !== 'clip' ? '/entries?limit=' + PAGE + '&offset=' + expectedOffset + '&q=' + encodeURIComponent(expectedQuery) + '&trash=' + (expectedTab === 'trash' ? 'only' : 'exclude') + (expectedTab === 'away' ? '&away=true' : '') :
        '/sessions?limit=' + PAGE + '&offset=' + expectedOffset;
      const results = await Promise.all([request('get', path), request('get', '/jobs?limit=100&offset=0')]);
      if (!overlay || current !== generation || sequence !== librarySequence) return;
      const data = results[0];
      if (expectedTab !== 'clip') acceptLibraryMetadata(data);
      if (expectedTab === 'away' && (data.away_filter_supported !== true || data.away_filter_applied !== true)) {
        entries = []; awayPageTotal = 0; entriesLoaded = true; libraryBusy = false;
        selected = null; renderList(); renderDetail();
        message('While away is not available through this connection yet. Update and rebuild Pine, then refresh.', 'error');
        ui.notice.dataset.source = 'away-filter';
        return;
      }
      if (ui.notice.dataset.source === 'away-filter') message('');
      jobs = results[1].items || [];
      if (savedTab(expectedTab)) {
        entries = data.items || [];
        if (expectedTab === 'away') {
          awayPageTotal = Number(data.total || 0);
          if (!expectedQuery) awayTotal = awayPageTotal;
        }
        else if (expectedTab === 'history') historyTotal = Number(data.total || 0);
        else entryTotal = Number(data.total || 0);
        if (expectedTab === 'library' && expectedOffset === 0 && !expectedQuery && !routedSelection) {
          const ready = entries.find(item => transcript(item).trim());
          if (ready) {
            if (newestReadyId && newestReadyId !== ready.id) {
              const draft = selected && drafts.get(selected.id);
              if ((draft && draft.dirty) || (selected && referenceDrafts.has(selected.id))) {
                pendingTranscript = ready;
                ui.newReady.hidden = false;
                ui.newReady.title = sessionName(ready);
              } else {
                select({ ...ready, kind: 'entry' });
                pendingTranscript = null; ui.newReady.hidden = true;
              }
            }
            newestReadyId = ready.id;
          }
        }
      }
      else if (expectedTab === 'trash') { trashEntries = (data.items || []).map(item => ({...item, trashed: true})); trashTotal = Number(data.total || 0); }
      else { sessions = data.items || []; sessionTotal = Number(data.total || 0); }
      entriesLoaded = true;
      const items = savedTab(expectedTab) ? entries : expectedTab === 'trash' ? trashEntries : sessions;
      const fresh = selected && items.find(item => item.id === selected.id);
      if (fresh && (selected.kind === 'session') === (expectedTab === 'clip')) {
        const oldText = transcript(selected); selected = { ...fresh, kind: selected.kind };
        ui.selection.textContent = sessionName(selected) + (duration(selected) ? ' \u00b7 ' + duration(selected) : '');
        ui.selection.title = sessionName(selected);
        const draft = drafts.get(selected.id);
        if (draft && draft.dirty) {
          if (oldText !== transcript(selected)) ui.draft.textContent = 'New transcript available; your local edits are preserved.';
          renderJob(); renderActionState();
        } else {
          // Preserve caret and selection when a poll has no new text.
          if (oldText !== transcript(selected)) ui.text.value = transcript(selected);
          renderJob(); renderActionState();
          ui.warning.hidden = !blocked(selected) || selected.kind === 'session';
          ui.warning.textContent = blocked(selected) ? 'Saved text is preserved, but its audio needs re-sync before transcription. ' +
            String(selected.verification_error || 'Audio is not available.') : '';
        }
      } else if (!selected && items.length) {
        const first = savedTab(expectedTab) ? items.find(item => transcript(item).trim()) || items[0] : items[0];
        select({ ...first, kind: expectedTab === 'clip' ? 'session' : 'entry' });
      }
      libraryBusy = false; renderList(); renderJob();
    } catch (error) {
      if (!overlay || current !== generation || sequence !== librarySequence) return;
      libraryBusy = false; renderList();
      message('Could not refresh recordings: ' + readableError(error) + '. Visible text is retained.', 'error');
    }
  }
  async function loadCounts() {
    if (root.pineSpeakManager && !managerVisible) return;
    try {
      const current = generation;
      const results = await Promise.allSettled([
        request('get', '/sessions?limit=1&offset=0'),
        request('get', '/entries?limit=1&offset=0&trash=only'),
        request('get', '/entries?limit=1&offset=0&trash=exclude')
      ]);
      if (!overlay || current !== generation) return;
      if (results[0].status === 'fulfilled') sessionTotal = Number(results[0].value.total || 0);
      if (results[1].status === 'fulfilled') trashTotal = Number(results[1].value.total || 0);
      if (results[2].status === 'fulfilled') { entryTotal = Number(results[2].value.total || 0); acceptLibraryMetadata(results[2].value); }
      renderList();
    } catch (_) { /* Library remains usable when device inventory is unavailable. */ }
  }
  async function poll() {
    if (pollBusy || !options || !active()) return;
    pollBusy = true;
    try {
      await refreshPresence();
      if (!active()) return;
      await refreshNativeState();
      if (!active()) return;
      if (overlay && serviceConnected) {
        await refreshLibrary(); await refreshTargets(); await refreshDelivery();
      }
      if (captureOverlay) await loadCaptureHistory(captureOffset, true);
    }
    finally { pollBusy = false; }
  }
  async function action(path, body, success) {
    if (actionBusy) return;
    actionBusy = true; syncPresence(); message('');
    try {
      await request('post', path, body || {});
      let syncWarning = '';
      if (path.endsWith('/record/stop')) {
        try { await request('post', '/sync', {}); }
        catch (error) { syncWarning = 'Recording stopped; immediate sync could not be queued: ' + readableError(error); }
      }
      message(syncWarning || success, syncWarning ? 'error' : 'info'); await refreshPresence(); await refreshLibrary();
    } catch (error) { message(readableError(error), 'error'); await refreshPresence(); }
    finally { actionBusy = false; syncPresence(); }
  }
  async function copyText() {
    const field = ui.text, text = field && field.value, current = generation;
    const usable = () => current === generation && field && field.isConnected && (!root.pineSpeakManager || managerVisible);
    if (!text || !text.trim() || !usable()) return;
    try {
      const bridge = api();
      if (typeof bridge.copyText === 'function' && await bridge.copyText(text) === true) {
        if (usable()) message('Copied. Paste into any app or session.'); return true;
      }
    } catch (_) { /* Try the browser clipboard on clients without native clipboard support. */ }
    if (!usable()) return false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text); message('Copied. Paste into any app or session.'); return true;
      }
    } catch (_) { /* Manual copy is available even without browser clipboard permission. */ }
    if (!usable()) return false;
    field.focus(); field.select();
    message('Text selected. Press Ctrl+C (or Command+C) to copy, then paste into your destination.');
    return false;
  }
  function filenameFor(item, extension) {
    const title = sessionName(item).replace(/[<>:"/\\|?*\u0000-\u001f]/g, '-').replace(/[. ]+$/g, '').slice(0, 110) || 'PineSpeak recording';
    return title + '.' + extension;
  }
  function normalizeResult(value) {
    if (typeof value === 'string') { try { return JSON.parse(value); } catch (_) {} }
    return value;
  }
  function releaseAudio() {
    ++audioSequence; audioLoading = false;
    if (ui.audio) {
      ui.audio.pause(); ui.audio.removeAttribute('src'); ui.audio.load(); ui.audio.hidden = true;
    }
    if (audioUrl) URL.revokeObjectURL(audioUrl);
    audioUrl = null; audioId = null;
  }
  async function recordingBlob(item) {
    const bridge = api();
    const result = normalizeResult(typeof bridge.pinespeakRecordingBytes === 'function' ?
      await bridge.pinespeakRecordingBytes(item.id) :
      await request('get', '/recordings/' + encodeURIComponent(item.id) + '/content'));
    if (!result || typeof result.data !== 'string' || result.error)
      throw new Error(result && result.error || 'Audio bytes were not returned.');
    if (result.data.length > Math.ceil(32 * 1024 * 1024 / 3) * 4)
      throw new Error('This recording is too large for in-window playback. Use Export audio in the desktop app.');
    if (!/^audio\/[a-z0-9.+-]+$/i.test(result.mime || ''))
      throw new Error('The recording has an unsupported audio type.');
    const binary = atob(result.data), bytes = new Uint8Array(binary.length);
    if (bytes.length > 32 * 1024 * 1024) throw new Error('Audio exceeds the 32 MiB playback limit.');
    for (let index = 0; index < binary.length; index++) bytes[index] = binary.charCodeAt(index);
    return {blob: new Blob([bytes], {type: result.mime}), filename: result.filename};
  }
  async function playAudio() {
    const item = selected;
    if (!item || item.kind === 'session' || item.trashed || blocked(item) || audioLoading) return false;
    const field = ui.audio;
    if (audioId === item.id && audioUrl) {
      try { await field.play(); return true; } catch (error) { message('Playback failed: ' + readableError(error), 'error'); return false; }
    }
    releaseAudio(); const sequence = audioSequence;
    audioLoading = true; renderActionState(); message('Loading recording audio...');
    try {
      const result = await recordingBlob(item);
      if (!overlay || sequence !== audioSequence || !selected || selected.id !== item.id) return false;
      audioUrl = URL.createObjectURL(result.blob); audioId = item.id;
      field.src = audioUrl; field.hidden = false; ui.management.open = true;
      await field.play(); message('Playing the selected recording.'); return true;
    } catch (error) {
      if (overlay && sequence === audioSequence) message('Playback failed: ' + readableError(error), 'error');
      return false;
    } finally { if (sequence === audioSequence) { audioLoading = false; renderActionState(); } }
  }
  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob), link = node('a');
    link.href = url; link.download = filename; link.hidden = true; document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }
  async function exportRecording(format) {
    const item = selected, field = ui.text, current = generation;
    if (!item || item.kind === 'session' || item.trashed || actionBusy) return false;
    const text = field.value;
    if (format === 'audio' && blocked(item)) { message('Re-sync the audio before exporting it.', 'error'); return false; }
    if (format === 'text' && !text.trim()) return false;
    const filename = filenameFor(item, format === 'text' ? 'txt' : 'ogg');
    actionBusy = true; renderActionState();
    try {
      const bridge = api();
      if (typeof bridge.pinespeakExport === 'function') {
        const result = normalizeResult(await bridge.pinespeakExport({
          recordingId: item.id, format, ...(format === 'text' ? {text} : {}), filename
        }));
        if (result && result.cancelled) { message('Export cancelled.'); return false; }
        if (!result || !result.saved) throw new Error(result && (result.error || result.reason) || 'The file was not saved.');
      } else if (format === 'audio' && typeof bridge.keepClip === 'function') {
        const result = normalizeResult(await bridge.keepClip({
          route: BASE + '/recordings/' + encodeURIComponent(item.id) + '/audio',
          said: filename.replace(/\.ogg$/i, ''), id: item.id, where: 'downloads'
        }));
        if (!result || result.ok !== true) throw new Error(result && (result.error || result.detail) || 'The audio file was not saved.');
      } else if (format === 'text' && typeof bridge.saveText === 'function') {
        const result = normalizeResult(await bridge.saveText({text, name: filename, where: 'downloads'}));
        if (!result || result.ok !== true) throw new Error(result && (result.error || result.detail) || 'The text file was not saved.');
      } else {
        const blob = format === 'text' ? new Blob([text], {type: 'text/plain;charset=utf-8'}) : (await recordingBlob(item)).blob;
        if (current !== generation || root.pineSpeakManager && !managerVisible) return false;
        downloadBlob(blob, filename);
        message('Download requested. Check your browser downloads.'); return true;
      }
      message(format === 'audio' ? 'Audio exported.' : 'Transcript exported with the edits shown here.'); return true;
    } catch (error) { message('Could not export: ' + readableError(error), 'error'); return false; }
    finally { actionBusy = false; renderActionState(); }
  }
  async function saveEdits() {
    const item = selected, text = ui.text.value;
    if (!item || item.kind === 'session' || item.trashed || actionBusy || !drafts.has(item.id)) return false;
    if (text.length > 200000) { message('Saved transcripts are limited to 200,000 characters.', 'error'); return false; }
    actionBusy = true; renderActionState();
    try {
      const saved = await request('post', '/entries/' + encodeURIComponent(item.id) + '/transcript', {edited_text: text});
      const fresh = {...item, ...saved, edited_text: text};
      entries = entries.map(entry => entry.id === item.id ? fresh : entry);
      const draft = drafts.get(item.id);
      if (draft && draft.text === text) drafts.delete(item.id);
      if (selected && selected.id === item.id && selected.kind !== 'session') {
        selected = {...fresh, kind: 'entry'}; renderDetail();
      }
      renderList(); message('Edits saved to your PineSpeak Library.'); return true;
    } catch (error) { message('Could not save edits: ' + readableError(error) + '. Your local draft is preserved.', 'error'); return false; }
    finally { actionBusy = false; renderActionState(); }
  }
  function confirmManagement(kind) {
    const item = selected;
    if (!item || actionBusy) return;
    ui.confirm.replaceChildren(); ui.confirm.hidden = false;
    const title = kind === 'device' ? 'Delete this recording from the Clip?' : 'Move this saved recording to Trash?';
    const body = kind === 'device' ?
      'Only the recording on the Clip will be deleted. Your verified audio and transcript in the PineSpeak Library are kept. Device deletion cannot be undone.' :
      'The saved audio and transcript will be hidden from the Library. You can restore them from Trash. Sync will not bring them back automatically. The Clip copy is unchanged.';
    ui.confirm.append(node('p', '', title), node('p', '', sessionName(item)), node('p', '', body));
    const actions = node('div', 'pinespeak-actions');
    const cancel = button('Cancel', () => {
      ui.confirm.hidden = true;
      const origin = kind === 'device' ? ui.deleteClip : ui.trash;
      if (origin && origin.isConnected) origin.focus();
    });
    const confirm = button(kind === 'device' ? 'Delete Clip copy' : 'Confirm move to Trash', () => manageRecording(kind, item), 'pinespeak-danger');
    actions.append(cancel, confirm); ui.confirm.append(actions);
    ui.confirm.scrollIntoView({block: 'nearest'}); cancel.focus();
  }
  async function manageRecording(kind, item) {
    if (!item || actionBusy || !['trash','restore','device'].includes(kind)) return false;
    if (kind === 'device' && !/^\d{14}$/.test(String(item.id))) {
      message('This Clip recording has an unsupported session identifier. No recording was deleted.', 'error'); return false;
    }
    const path = kind === 'device' ? '/devices/Clip_B1FB/sessions/' + encodeURIComponent(item.id) + '/delete' :
      '/entries/' + encodeURIComponent(item.id) + '/' + kind;
    actionBusy = true; renderActionState();
    try {
      await request('post', path, kind === 'device' ? {confirm: true, session_id: String(item.id)} : {});
      if (kind === 'trash') {
        entries = entries.filter(entry => entry.id !== item.id);
        if (pendingTranscript && pendingTranscript.id === item.id) { pendingTranscript = null; if (ui.newReady) ui.newReady.hidden = true; }
      } else if (kind === 'restore') trashEntries = trashEntries.filter(entry => entry.id !== item.id);
      else sessions = sessions.filter(entry => entry.id !== item.id);
      if (selected && selected.id === item.id) select(null);
      if (ui.confirm) ui.confirm.hidden = true;
      await refreshLibrary(); await loadCounts();
      message(kind === 'device' ? 'Clip copy deleted. Your saved Library copy is kept.' :
        kind === 'restore' ? 'Recording restored to the Library.' : 'Recording moved to Trash. You can restore it there.');
      return true;
    } catch (error) { message('No confirmed change: ' + readableError(error), 'error'); return false; }
    finally { actionBusy = false; renderActionState(); }
  }
  async function refreshTargets() {
    if (!overlay || !active()) return;
    const sequence = ++targetSequence;
    const targets = [];
    if (root.PineSpeakConversationDraft && typeof root.PineSpeakConversationDraft.setDraft === 'function')
      targets.push({id: 'local:pinebox-conversation', name: 'Pine Box conversation', kind: 'local', available: true});
    let unavailable = false;
    try {
      let destinationOffset = 0, destinationTotal = 1;
      const seen = new Set();
      while (destinationOffset < destinationTotal) {
        const result = await request('get', '/destinations?limit=500&offset=' + destinationOffset);
        if (!overlay || sequence !== targetSequence) return;
        const page = result.items || [];
        page.forEach(target => {
          if (target && target.id != null && !seen.has(String(target.id))) {
            targets.push(target); seen.add(String(target.id));
          }
        });
        destinationOffset += page.length;
        destinationTotal = Number(result.total == null ? destinationOffset : result.total);
        if (!page.length) break;
      }
    } catch (_) { unavailable = true; }
    if (!overlay || sequence !== targetSequence) return;
    destinationMap = new Map(targets.map(target => [String(target.id), target]));
    ui.targets.replaceChildren(node('option', '', 'Choose a session'));
    ui.targets.firstChild.value = '';
    targets.forEach(target => {
      const option = node('option', '', String(target.name || target.id) +
        (target.available === false ? ' (offline - queue draft)' : ''));
      option.value = String(target.id); ui.targets.append(option);
    });
    applyTargetChoice();
    ui.targetRow.hidden = false;
    ui.targetHelp.textContent = targets.length ?
      'Send creates a draft. Review it in the destination before submitting.' :
      unavailable ? 'Session connections are unavailable. You can still copy text.' :
      'Connect an agent or other session to PineSpeak to receive transcript drafts.';
    renderActionState();
  }
  async function refreshDelivery() {
    if (!overlay || !deliveryReceipt || ['acknowledged','failed','rejected'].includes(deliveryReceipt.status)) return;
    try {
      const receipt = await request('get', '/deliveries/' + encodeURIComponent(deliveryReceipt.id));
      if (!overlay || !deliveryReceipt || receipt.id !== deliveryReceipt.id) return;
      deliveryReceipt = receipt; showDelivery();
    } catch (_) { /* Preserve the last known receipt; do not claim delivery during connection loss. */ }
  }
  function showDelivery() {
    if (!overlay || !deliveryReceipt) return;
    const status = deliveryReceipt.status;
    ui.delivery.textContent = status === 'acknowledged' ? 'Session acknowledged the transcript draft.' :
      status === 'claimed' ? 'Session picked up the draft; waiting for acknowledgement.' :
      status === 'pending' ? 'Draft queued; waiting for the selected session.' :
      'Draft status: ' + String(status || 'unknown').replace(/_/g, ' ');
    ui.delivery.hidden = false;
  }
  async function sendToSession() {
    const id = ui.targets.value, text = ui.text.value, target = destinationMap.get(id);
    if (!target || !text.trim() || actionBusy) return;
    if (text.length > 100000) { message('This transcript exceeds the session inbox limit. Select a shorter excerpt or use Copy text.', 'error'); return; }
    actionBusy = true; renderActionState();
    try {
      if (target.kind === 'local') {
        await root.PineSpeakConversationDraft.setDraft(text);
        close(); return;
      }
      const receipt = await request('post', '/deliveries', {
        destination_id: id, text, recording_id: selected && selected.kind !== 'session' ? selected.id : undefined
      });
      deliveryReceipt = receipt; showDelivery();
      message(target.available === false ? 'Session is offline. Draft queued until it reconnects.' :
        'Transcript draft queued. The session must receive and acknowledge it.');
    } catch (error) { message('Could not send transcript: ' + readableError(error), 'error'); }
    finally { actionBusy = false; renderActionState(); }
  }
  function switchTab(value) {
    if (tab === value) return;
    if (tab === 'away' || value === 'away') { entries = []; entriesLoaded = false; }
    tab = value; offset = 0; query = ''; select(null);
    message('');
    ui.search.value = '';
    ui.search.placeholder = searchPlaceholder();
    renderList(); refreshLibrary();
  }
  function makePopup() {
    overlay = node('div', 'pinespeak-overlay');
    const popup = node('section', 'pinespeak-popup');
    popup.setAttribute('role', 'dialog'); popup.setAttribute('aria-modal', 'true');
    popup.setAttribute('aria-labelledby', 'pinespeak-dialog-title'); popup.tabIndex = -1;
    const head = node('div', 'pinespeak-head');
    const title = node('div', 'pinespeak-title', 'PineSpeak');
    title.id = 'pinespeak-dialog-title';
    ui.close = button('\u00d7', close, 'pinespeak-close'); ui.close.setAttribute('aria-label', 'Close PineSpeak');
    ui.presence = node('div', 'pinespeak-presence'); ui.presence.setAttribute('aria-live', 'polite');
    ui.nativeStatus = node('div', 'pinespeak-native-status'); ui.nativeStatus.hidden = true; ui.nativeStatus.setAttribute('aria-live', 'polite');
    ui.notice = node('div', 'pinespeak-notice'); ui.notice.hidden = true; ui.notice.setAttribute('aria-live', 'polite');
    const tools = node('div', 'pinespeak-tools');
    ui.sync = button('Sync Clip', () => action('/sync', {}, 'Sync requested. Recordings will appear as the Clip becomes available.'));
    ui.record = button('Start recording', () => {
      const stopping = /RECORD|PAUSE/.test(state());
      action('/devices/Clip_B1FB/record/' + (stopping ? 'stop' : 'start'), {},
        stopping ? 'Recording stopped. Sync and transcription are queued.' : 'Recording started on your Clip.');
    });
    const refresh = button('Refresh', async () => { await poll(); await loadCounts(); await refreshTargets(); });
    ui.newReady = button('New transcript ready', () => {
      if (!pendingTranscript) return;
      const entry = pendingTranscript; pendingTranscript = null; ui.newReady.hidden = true;
      tab = 'library'; offset = 0; query = ''; ui.search.value = ''; ui.search.placeholder = 'Search transcripts';
      select({ ...entry, kind: 'entry' }, true); refreshLibrary();
    }, 'pinespeak-primary');
    ui.newReady.hidden = !pendingTranscript;
    tools.append(ui.record, ui.sync, refresh, ui.newReady);
    const searchWrap = node('div', 'pinespeak-search');
    ui.search = node('input'); ui.search.type = 'search'; ui.search.placeholder = searchPlaceholder();
    ui.search.setAttribute('aria-label', 'Search recordings'); ui.search.value = query;
    ui.search.addEventListener('input', () => {
      query = ui.search.value; offset = 0; ++librarySequence; libraryBusy = false; clearTimeout(searchTimer);
      renderTagTray();
      searchTimer = setTimeout(() => refreshLibrary(), 250);
    });
    ui.search.addEventListener('keydown', event => {
      if (event.key === 'Enter' && ui.search.value.trim()) {
        event.preventDefault(); addSavedTag(ui.search.value);
      }
    });
    ui.addTag = button('+ Tag', () => addSavedTag(ui.search.value), 'pinespeak-tag-add');
    ui.addTag.title = 'Save current search text as a reusable tag bubble';
    searchWrap.append(ui.search, ui.addTag);
    ui.tagTray = node('div', 'pinespeak-tag-tray');
    ui.tagTray.setAttribute('aria-label', 'Saved search tags');
    const tabs = node('div', 'pinespeak-tabs'); tabs.setAttribute('role', 'tablist');
    ui.libraryTab = button('Library', () => switchTab('library'));
    ui.historyTab = button('History', () => switchTab('history'));
    ui.awayTab = button('While away', () => switchTab('away'));
    ui.clipTab = button('On Clip', () => switchTab('clip'));
    ui.trashTab = button('Trash', () => switchTab('trash'));
    [ui.libraryTab, ui.historyTab, ui.awayTab, ui.clipTab, ui.trashTab].forEach(value => value.setAttribute('role', 'tab'));
    tabs.append(ui.libraryTab, ui.historyTab, ui.awayTab, ui.clipTab, ui.trashTab);
    ui.historyNote = node('div', 'pinespeak-history-note', 'Saved recordings, newest first. Select an entry to copy or manage.');
    ui.historyNote.setAttribute('role', 'note');
    ui.historyNote.hidden = !datedTab(tab);
    const body = node('div', 'pinespeak-body'), library = node('div', 'pinespeak-library');
    ui.list = node('div', 'pinespeak-list'); ui.list.setAttribute('aria-label', 'Recordings');
    const pages = node('div', 'pinespeak-pages');
    ui.previous = button('\u2039', () => { offset = Math.max(0, offset - PAGE); refreshLibrary(); });
    ui.next = button('\u203a', () => { offset += PAGE; refreshLibrary(); });
    ui.previous.setAttribute('aria-label', 'Previous recordings'); ui.next.setAttribute('aria-label', 'Next recordings');
    ui.pageLabel = node('span'); pages.append(ui.previous, ui.pageLabel, ui.next);
    const detail = node('div', 'pinespeak-detail');
    ui.selection = node('div', 'pinespeak-selection');
    ui.savedDate = node('time', 'pinespeak-saved-date'); ui.savedDate.hidden = true;
    ui.warning = node('div', 'pinespeak-warning'); ui.warning.hidden = true;
    ui.text = node('textarea', 'pinespeak-text'); ui.text.setAttribute('aria-label', 'Transcript to copy'); ui.text.spellcheck = true;
    ui.draft = node('div', 'pinespeak-draft-note');
    ui.text.addEventListener('input', () => {
      if (!selected) return;
      if (ui.text.value !== transcript(selected)) drafts.set(selected.id, {text: ui.text.value, dirty: true});
      else drafts.delete(selected.id);
      ui.draft.textContent = drafts.has(selected.id) ? 'Unsaved edits. Save edits to keep them in your Library.' : 'Edits match the saved transcript.'; renderActionState();
    });
    const actions = node('div', 'pinespeak-actions');
    ui.copy = button('Copy text', copyText, 'pinespeak-primary');
    ui.transcribe = button('Transcribe', () => selected && action('/jobs/transcribe',
      {recording_id: selected.id, force: false}, 'Transcription queued. It will appear here when ready.'));
    ui.fetch = button('Sync this recording', () => selected && action('/sessions/' + encodeURIComponent(selected.id) + '/sync',
      {}, 'Recording sync queued. Open Library when it finishes.'));
    ui.save = button('Save edits', saveEdits);
    actions.append(ui.copy, ui.transcribe, ui.save, ui.fetch);
    ui.management = node('details', 'pinespeak-management');
    const more = node('summary', '', 'Audio & library tools');
    const managementActions = node('div', 'pinespeak-actions');
    ui.play = button('Play audio', playAudio);
    ui.exportAudio = button('Export audio', () => exportRecording('audio'));
    ui.exportText = button('Export text', () => exportRecording('text'));
    ui.trash = button('Move to Trash', () => confirmManagement('trash'), 'pinespeak-danger');
    ui.restore = button('Restore recording', () => manageRecording('restore', selected));
    ui.deleteClip = button('Delete from Clip', () => confirmManagement('device'), 'pinespeak-danger');
    ui.deleteClip.title = 'Requires an idle Clip and a verified copy in the saved Library.';
    managementActions.append(ui.play, ui.exportAudio, ui.exportText, ui.trash, ui.restore, ui.deleteClip);
    ui.audio = node('audio', 'pinespeak-audio'); ui.audio.controls = true; ui.audio.preload = 'none'; ui.audio.hidden = true;
    ui.audio.setAttribute('aria-label', 'Selected recording audio');
    ui.management.append(more, managementActions, ui.audio);
    ui.confirm = node('div', 'pinespeak-confirm'); ui.confirm.hidden = true; ui.confirm.setAttribute('role', 'group');
    ui.confirm.setAttribute('aria-label', 'Confirm recording management');
    ui.reference = node('section', 'pinespeak-reference'); ui.reference.hidden = true;
    const referenceLabel = node('label', '', 'Session reference');
    referenceLabel.htmlFor = 'pinespeak-session-reference';
    const referenceControls = node('div', 'pinespeak-reference-controls');
    ui.referenceInput = node('input'); ui.referenceInput.id = 'pinespeak-session-reference';
    ui.referenceInput.type = 'text'; ui.referenceInput.maxLength = 160; ui.referenceInput.placeholder = 'e.g. garden project';
    ui.referenceInput.autocomplete = 'off';
    ui.referenceInput.addEventListener('input', () => {
      if (!selected || selected.kind === 'session') return;
      if (ui.referenceInput.value !== String(reference(selected).label || '')) referenceDrafts.set(selected.id, ui.referenceInput.value);
      else referenceDrafts.delete(selected.id);
      renderActionState();
    });
    ui.referenceSave = button('Save reference', () => saveReference(false));
    ui.referenceAuto = button('Use spoken reference', () => saveReference(true));
    ui.referenceHelp = node('div', 'pinespeak-reference-help');
    ui.referenceHelp.id = 'pinespeak-reference-help'; ui.referenceInput.setAttribute('aria-describedby', ui.referenceHelp.id);
    referenceControls.append(ui.referenceInput, ui.referenceSave, ui.referenceAuto);
    ui.reference.append(referenceLabel, referenceControls, ui.referenceHelp);
    ui.targetRow = node('div', 'pinespeak-targets'); ui.targetRow.hidden = true;
    ui.targets = node('select'); ui.targets.setAttribute('aria-label', 'Destination session');
    ui.targets.addEventListener('change', () => { targetChoices.set(targetKey(), ui.targets.value); renderActionState(); });
    ui.send = button('Send to session', sendToSession); ui.targetRow.append(ui.targets, ui.send);
    ui.targetHelp = node('div', 'pinespeak-job');
    ui.delivery = node('div', 'pinespeak-job'); ui.delivery.hidden = true; ui.delivery.setAttribute('aria-live', 'polite');
    ui.job = node('div', 'pinespeak-job'); ui.job.setAttribute('aria-live', 'polite');
    detail.append(ui.selection, ui.savedDate, actions, ui.management, ui.confirm, ui.warning, ui.text, ui.draft, ui.reference, ui.targetRow, ui.targetHelp, ui.delivery, ui.job);
    if (root.pineSpeakManager) {
      head.append(title, searchWrap, ui.close);
      library.append(ui.list, pages);
      const main = node('div', 'pinespeak-main');
      const mainTop = node('div', 'pinespeak-main-top');
      const mainTopLeft = node('div', 'pinespeak-main-top-left');
      mainTopLeft.append(ui.presence, ui.nativeStatus, tools);
      mainTop.append(mainTopLeft, ui.tagTray);
      main.append(head, mainTop, ui.notice, tabs, ui.historyNote, detail,
        node('div', 'pinespeak-foot', 'Copy your words into any app. Closing this window keeps unsaved edits until PineBox exits.'));
      body.append(library, main);
      popup.append(body);
    } else {
      head.append(title, ui.close);
      library.append(ui.list, pages);
      body.append(library, detail);
      popup.append(head, ui.presence, ui.nativeStatus, ui.notice, tools, searchWrap, tabs, ui.historyNote, body,
        node('div', 'pinespeak-foot', 'Copy your words into any app. Closing this window keeps local edits until PinePiP reloads.'));
    }
    overlay.append(popup);
    ['click','dblclick','mousedown','mouseup','pointerdown','pointerup','touchstart','touchend','wheel','contextmenu'].forEach(name => {
      overlay.addEventListener(name, event => event.stopPropagation());
    });
    overlay.addEventListener('click', event => { if (event.target === overlay) close(); });
    overlay.addEventListener('keydown', event => {
      event.stopPropagation();
      if (event.key === 'Escape') { event.preventDefault(); if (!ui.confirm.hidden) { ui.confirm.hidden = true; return; } close(); return; }
      if (event.key !== 'Tab') return;
      const focusable = Array.from(popup.querySelectorAll('button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),[tabindex="0"]'))
        .filter(element => element.getClientRects().length);
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (!first) { event.preventDefault(); popup.focus(); }
      else if (event.shiftKey && (document.activeElement === first || document.activeElement === popup)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    });
    overlay.addEventListener('keyup', event => event.stopPropagation());
    document.body.append(overlay); updateUiBlocked(); syncPresence(); renderTagTray(); loadSavedTags(); renderList(); renderDetail(); showDelivery(); ui.close.focus();
  }
  function managerBridge() {
    if (root.pineSpeakManager || !options) return null;
    try { const bridge = api(); return typeof bridge.pinespeakManagerOpen === 'function' ? bridge : null; }
    catch (_) { return null; }
  }
  function delegateManager(config, fallback) {
    const bridge = managerBridge();
    if (!bridge) return null;
    const turn = ++managerRouteSequence;
    return Promise.resolve().then(() => bridge.pinespeakManagerOpen(config)).then(result => {
      if (!result || result.opened === false || result.ok === false) throw new Error('The PineSpeak window could not open.');
      if (turn === managerRouteSequence) { close(false, true); closeLiveMenu(); closeCaptureHistory(); }
      return true;
    }).catch(() => {
      if (turn !== managerRouteSequence) return false;
      const result = fallback();
      message('Could not open the separate window; using the in-app manager. Update and rebuild Pine, then retry.', 'error');
      return result;
    });
  }
  function open(config) {
    const value = config && typeof config === 'object' && !config.preventDefault ? config : {};
    const delegated = delegateManager(value, () => { openLocal(value); return openTask; });
    if (delegated) { openTask = delegated; return true; }
    return openLocal(value);
  }
  function readStorageChanged(event) {
    if (unreadScope && event.key === READ_KEY + ':' + unreadScope) readStateChanged = true;
  }
  function setManagerVisible(value) {
    if (!root.pineSpeakManager) return;
    const visible = value === true;
    if (managerVisible === visible) return;
    managerVisible = visible;
    if (overlay) overlay.hidden = !visible;
    if (!visible) {
      ++generation; ++openSequence; ++librarySequence; ++targetSequence;
      libraryBusy = false; clearTimeout(searchTimer); clearTimeout(micClickTimer);
      releaseAudio(); closeLiveMenu(); closeCaptureHistory();
    } else {
      readStateChanged = true;
      if (overlay) { renderActionState(); poll(); }
    }
  }
  function hideManager() {
    try {
      const bridge = api();
      if (typeof bridge.pinespeakManagerHide !== 'function') throw new Error('The window cannot be hidden yet.');
      Promise.resolve(bridge.pinespeakManagerHide()).catch(() => message('Could not close this window. Try the window close button.', 'error'));
    } catch (_) { message('Could not close this window. Try the window close button.', 'error'); }
  }
  function openLocal(config) {
    closeCaptureHistory();
    clearTimeout(micClickTimer); closeLiveMenu();
    if (!options) return false;
    const value = config && typeof config === 'object' && !config.preventDefault ? config : {};
    const desiredTab = ['library','history','away','clip','trash'].includes(value.tab) ? value.tab : value.recordingId ? 'library' : tab;
    if (desiredTab !== tab) { if (tab === 'away' || desiredTab === 'away') { entries = []; entriesLoaded = false; } tab = desiredTab; offset = 0; query = ''; selected = null; releaseAudio(); if (ui.confirm) ui.confirm.hidden = true; }
    if (!overlay) { restoreFocus = document.activeElement; makePopup(); }
    else {
      ui.search.value = query;
      ui.search.placeholder = searchPlaceholder();
      renderList(); renderDetail(); ui.close.focus();
    }
    const sequence = ++openSequence;
    routedSelection = !!value.recordingId;
    openTask = (async () => {
      await refreshPresence(); await refreshLibrary();
      if (!overlay || sequence !== openSequence) return false;
      if (value.recordingId) {
        const id = String(value.recordingId);
        let item = (tab === 'clip' ? sessions : tab === 'trash' ? trashEntries : entries).find(entry => String(entry.id) === id);
        if (!item && tab !== 'clip' && tab !== 'trash') item = await request('get', '/entries/' + encodeURIComponent(id));
        if (!overlay || sequence !== openSequence) return false;
        if (!item) throw new Error('That recording is not visible in this view. Refresh or search for it.');
        select({...item, kind: tab === 'clip' ? 'session' : 'entry'}, true);
      }
      return true;
    })().catch(error => { message(readableError(error), 'error'); return false; })
      .finally(() => { if (sequence === openSequence) routedSelection = false; });
    loadCounts(); refreshTargets();
    if (value.action) {
      const requested = openTask;
      requested.then(ready => { if (ready && overlay && sequence === openSequence) dispatchEntryAction(value.action); });
    }
    return true;
  }
  async function dispatchEntryAction(actionName) {
    if (!selected) { message('Choose a recording first.', 'error'); return false; }
    if (actionName === 'copy-entry') return copyText();
    if (actionName === 'export-text') return exportRecording('text');
    if (actionName === 'export-audio') return exportRecording('audio');
    if (actionName === 'play-entry') return playAudio();
    if (actionName === 'transcribe-entry') {
      if (selected.kind === 'session' || selected.trashed || blocked(selected)) {
        message('Restore or re-sync this saved recording before transcription.', 'error'); return false;
      }
      await action('/jobs/transcribe', {recording_id: selected.id, force: false}, 'Transcription queued. It will appear here when ready.');
      return true;
    }
    if (actionName === 'open-entry') return true;
    message('This recording action is not available.', 'error'); return false;
  }
  async function runMenuAction(value, inline = false) {
    const config = typeof value === 'string' ? {action: value} : value || {};
    const name = config.action || 'library';
    const managerActions = ['library','history','away','while-away','clip','trash','sync','record-start','record-stop',
      'open-entry','copy-entry','transcribe-entry','export-text','export-audio','play-entry'];
    if (!inline && managerActions.includes(name)) {
      const delegated = delegateManager(config, () => runMenuAction(config, true));
      if (delegated) return delegated;
    }
    if (name === 'copy-latest') { await copyLatestWords(); return true; }
    if (name === 'capture-history') { openCaptureHistory(); return true; }
    if (name === 'quick') { await quickCapture(); return true; }
    if (name === 'live-toggle') { await refreshNativeState(); await toggleLive(); return true; }
    if (name === 'live-speak-toggle') { await refreshNativeState(); await toggleLiveSpeak(); return true; }
    const tabs = {library: 'library', history: 'history', away: 'away', 'while-away': 'away', clip: 'clip', trash: 'trash'};
    if (tabs[name]) { openLocal({tab: tabs[name]}); return openTask; }
    if (['sync','record-start','record-stop'].includes(name)) {
      openLocal({tab: 'library'});
      const sequence = openSequence;
      if (!await openTask || !overlay || sequence !== openSequence || !active()) return false;
      const path = name === 'sync' ? '/sync' : '/devices/Clip_B1FB/record/' + (name === 'record-start' ? 'start' : 'stop');
      await action(path, {}, name === 'sync' ? 'Sync requested.' : name === 'record-start' ?
        'Recording started on your Clip.' : 'Recording stopped. Sync and transcription are queued.');
      return true;
    }
    if (!['open-entry','copy-entry','transcribe-entry','export-text','export-audio','play-entry'].includes(name))
      throw new Error('Unsupported PineSpeak menu action.');
    openLocal({tab: 'library', recordingId: config.recordingId});
    const sequence = openSequence;
    if (!await openTask || !overlay || sequence !== openSequence) return false;
    return dispatchEntryAction(name);
  }
  function close(restore = true, destroy = false) {
    if (!overlay) return;
    if (root.pineSpeakManager && !destroy) { hideManager(); return; }
    releaseAudio(); ++openSequence; routedSelection = false;
    overlay.remove(); overlay = null; ui = {}; updateUiBlocked(); ++librarySequence; ++targetSequence; libraryBusy = false;
    clearTimeout(searchTimer);
    if (restore && restoreFocus && restoreFocus.isConnected && typeof restoreFocus.focus === 'function') restoreFocus.focus();
  }
  function dispose() {
    close(false, true); closeLiveMenu(); closeCaptureHistory(); ++generation; ++managerRouteSequence; clearInterval(timer); clearTimeout(searchTimer); clearTimeout(micClickTimer); clearTimeout(silenceTimer); silencePending = null;
    if (nativeUnsubscribe) nativeUnsubscribe(); nativeUnsubscribe = null;
    root.removeEventListener('keydown', quickEscape, true); root.removeEventListener('storage', readStorageChanged);
    if (slot) slot.remove(); slot = null; mic = null; options = null;
    pollBusy = false; libraryBusy = false; timer = null;
  }
  function mount(value) {
    if (!value || !value.host) throw new Error('PineSpeak.mount requires a host element.');
    const host = typeof value.host === 'string' ? document.querySelector(value.host) : value.host;
    if (!host) return false;
    if (options && slot && slot.parentNode === host) { options = value; poll(); return true; }
    dispose(); options = value;
    if (!document.getElementById('pinespeak-pip-style')) {
      const style = node('style'); style.id = 'pinespeak-pip-style'; style.textContent = CSS; document.head.append(style);
    }
    slot = node('span', 'pinespeak-mic-slot');
    mic = button('', event => {
      event.preventDefault(); event.stopPropagation(); clearTimeout(micClickTimer);
      if (event.detail === 0) open();
      else micClickTimer = setTimeout(open, 280);
    }, 'pinespeak-mic');
    mic.addEventListener('pointerenter', () => {
      if (root.pineSpeakManager || hoverActivateBusy) return;
      const now = Date.now();
      if (now - lastHoverActivateAt < 5000) return;
      let bridge;
      try { bridge = api(); } catch (_) { return; }
      if (typeof bridge?.pinespeakLiveActivate !== 'function') return;
      hoverActivateBusy = true; lastHoverActivateAt = now;
      Promise.resolve(bridge.pinespeakLiveActivate()).then(state => {
        if (state && typeof state === 'object') { nativeStatus = state; syncPresence(); }
      }).catch(() => {}).finally(() => { hoverActivateBusy = false; });
    });
    mic.addEventListener('dblclick', event => { event.preventDefault(); event.stopPropagation(); clearTimeout(micClickTimer); quickCapture(); });
    mic.addEventListener('contextmenu', openLiveMenu);
    mic.innerHTML = MIC; mic.setAttribute('aria-label', 'Open PineSpeak recordings'); mic.setAttribute('aria-haspopup', 'dialog');
    ['pointerdown','mousedown','dblclick','keydown','keyup'].forEach(name => mic.addEventListener(name, event => event.stopPropagation()));
    slot.append(mic); host.insertBefore(slot, host.firstChild); syncPresence();
    attachNativeState(); root.addEventListener('keydown', quickEscape, true); root.addEventListener('storage', readStorageChanged);
    timer = setInterval(poll, 5000); poll(); return true;
  }
  root.PineSpeak = { __pipVoice: true, mount, open, close, dispose, runMenuAction, refresh: poll, setManagerVisible };
})(window);
