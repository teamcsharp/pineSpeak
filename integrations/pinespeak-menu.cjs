/* Shared native/tablet PineSpeak menu. Only plain metadata crosses the menu IPC. */
(function(root, factory) {
  const value = factory(root);
  if (typeof module === 'object' && module.exports) module.exports = value;
  else root.PineSpeakMenu = value;
})(typeof window !== 'undefined' ? window : globalThis, function(root) {
  'use strict';
  let cache = { loaded:false, available:false, entries:[] }, at = 0, pending = null;
  const validId = value => typeof value === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(value);
  const label = value => String(value || '').replace(/[\r\n\t\x00-\x1f]/g,' ').trim().slice(0,90);
  function snapshot(status, library, live) {
    const clip = (status?.items || []).find(item => item.id === 'Clip_B1FB') || status?.items?.[0];
    return {
      loaded:true, available:status?.service_connected !== false && !!status,
      connected:!!clip?.connected, recording:['REC','RECORDING','PAUSED'].includes(String(clip?.status?.state || '').toUpperCase()),
      liveSupported:(live?.button_supported ?? live?.supported) === true, liveEnabled:!!live?.enabled&&live?.mode==='button',
      rtcActive:!!live?.enabled&&live?.mode==='live',
      liveSpeakEnabled:live?.live_speak_enabled === true, liveSpeakActive:live?.live_speak_active === true,
      quickSupported:live?.quick_supported === true, quickActive:!!live?.enabled&&live?.mode==='clipboard',
      entries:(Array.isArray(library?.items) ? library.items : []).filter(item=>validId(item?.id)).slice(0,8).map(item=>({
        id:item.id,title:label(item.title || 'Recording '+item.id.slice(-8)),
        text:!!String(item.edited_text ?? item.text ?? item.machine_text ?? '').trim(),
        audio:item.audio_available !== false && !item.verification_error
      }))
    };
  }
  function refresh(api) {
    if (pending) return pending;
    if (cache.loaded && Date.now()-at<3000) return Promise.resolve(cache);
    at=Date.now();
    pending=Promise.allSettled([
      api.get('/api/pinespeak/status'),api.get('/api/pinespeak/entries?limit=8'),
      typeof api.pinespeakLiveStatus==='function' ? api.pinespeakLiveStatus() : Promise.resolve(null)
    ]).then(([status,library,live])=>{
      const previous=cache;
      cache=snapshot(status.status==='fulfilled'?status.value:null,
        library.status==='fulfilled'?library.value:null,
        live.status==='fulfilled'?live.value:null);
      if(library.status!=='fulfilled')cache.entries=previous.entries;
      return cache;
    }).catch(()=>{cache={...cache,loaded:true,available:false};return cache;}).finally(()=>{pending=null;});
    return pending;
  }
  async function prime(api) {
    const work=refresh(api);
    if (!cache.loaded) await Promise.race([work,new Promise(resolve=>setTimeout(resolve,250))]);
    return cache;
  }
  function buildTemplate(raw, send, native=true) {
    const s=raw&&typeof raw==='object'?raw:{};
    const title=value=>native?label(value).replace(/&/g,'&&'):label(value);
    const action=(name,id)=>()=>send({type:'pinespeak',action:name,...(id?{recordingId:id}:{})});
    const recent=(Array.isArray(s.entries)?s.entries:[]).filter(item=>validId(item?.id)).slice(0,8).map(item=>({
      label:title(item.title || 'Recording '+item.id.slice(-8)),submenu:[
        {label:'Open recording and transcript...',click:action('open-entry',item.id)},
        {label:'Copy transcript',enabled:!!item.text,click:action('copy-entry',item.id)},
        {label:'Transcribe',enabled:!!s.available&&!!item.audio,click:action('transcribe-entry',item.id)},
        {type:'separator'},
        {label:'Export transcript...',enabled:!!item.text,click:action('export-text',item.id)},
        {label:'Export audio...',enabled:!!item.audio,click:action('export-audio',item.id)}
      ]
    }));
    return [
      {label:!s.loaded?'Checking PineSpeak...':!s.available?'PineSpeak is unavailable':s.connected?(s.recording?'Clip connected - recording':'Clip connected'):'Clip is away - saved recordings available',enabled:false},
      {label:'Copy latest words',enabled:!!s.available,click:action('copy-latest')},
      {label:'Capture history',click:action('capture-history')},
      {label:'History...',click:action('history')},
      {label:'Recordings and transcripts...',click:action('library')},
      {label:'On Clip...',click:action('clip')},
      {label:'Trash / restore recordings...',click:action('trash')},
      {label:'Recent recordings',submenu:recent.length?recent:[{label:'Open the library to load recordings',enabled:false}]},
      {type:'separator'},
      {label:s.connected?'Sync Clip now':'Sync when Clip is available',enabled:!!s.available,click:action('sync')},
      {label:s.recording?'Stop recording and transcribe':'Start recording',enabled:!!s.available&&!!s.connected&&!s.liveEnabled&&!s.liveSpeakEnabled&&!s.rtcActive&&!s.quickActive,click:action(s.recording?'record-stop':'record-start')},
      {type:'separator'},
      {label:'Record to clipboard',enabled:!!s.quickSupported&&!!s.available&&!!s.connected&&!s.liveEnabled&&!s.rtcActive,click:action('quick')},
      {label:'Live Link',type:'checkbox',checked:!!s.liveEnabled,enabled:!!s.liveSupported&&(!!s.liveEnabled||!!s.available)&&!s.quickActive&&!s.rtcActive,click:action('live-toggle')}
    ];
  }
  function mountSection(panel, api) {
    const section=root.document.createElement('details');
    section.className='pinespeak-settings-section';
    const summary=root.document.createElement('summary');summary.textContent='pinespeak';
    summary.style.cssText='padding:12px 4px;cursor:pointer;font-weight:600';
    const content=root.document.createElement('div');
    content.style.cssText='display:grid;gap:6px;min-width:0;padding:0 4px 12px';
    section.append(summary,content);panel.appendChild(section);
    function render() {
      content.replaceChildren();
      function append(items,host) {
        for(const item of items) {
          if(item.type==='separator'){host.appendChild(root.document.createElement('hr'));continue;}
          if(item.submenu) {
            const more=root.document.createElement('details'),head=root.document.createElement('summary');
            head.textContent=item.label;head.style.cssText='padding:8px 0;overflow-wrap:anywhere;cursor:pointer';
            more.append(head);append(item.submenu,more);host.append(more);continue;
          }
          const el=root.document.createElement(item.enabled===false?'span':'button');
          el.textContent=(item.type==='checkbox'?(item.checked?'(on) ':'(off) '):'')+item.label;
          el.style.cssText='display:block;width:100%;height:auto;min-height:32px;white-space:normal;text-align:left;overflow-wrap:anywhere;line-height:1.4;padding:7px 10px;box-sizing:border-box';
          if(item.enabled===false)el.style.opacity='.65';
          else {el.type='button';el.addEventListener('click',()=>{panel.remove();item.click?.();});}
          host.append(el);
        }
      }
      append(buildTemplate(cache,action=>Promise.resolve(root.PineSpeak?.runMenuAction(action)).catch(()=>{}),false),content);
    }
    render();
    refresh(api).then(()=>{if(section.isConnected)render();});
    section.addEventListener('toggle',()=>{if(section.open)refresh(api).then(()=>{if(section.isConnected)render();});});
    return section;
  }
  return {prime,refresh,buildTemplate,mountSection,snapshot};
});
