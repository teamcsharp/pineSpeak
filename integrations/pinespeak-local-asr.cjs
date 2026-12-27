'use strict';
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const { spawn } = require('node:child_process');

function httpJson(baseUrl, method, route, body = null, timeoutMs = 1500) {
  return new Promise((resolve, reject) => {
    let parsed;
    try { parsed = new URL(route, baseUrl); } catch (err) { return reject(err); }
    const payload = body !== null ? Buffer.from(JSON.stringify(body), 'utf8') : null;
    const req = http.request({
      hostname: parsed.hostname,
      port: parsed.port || 80,
      path: parsed.pathname + parsed.search,
      method,
      headers: payload
        ? { 'Content-Type': 'application/json', 'Content-Length': payload.length, Accept: 'application/json' }
        : { Accept: 'application/json' },
      timeout: timeoutMs,
    }, res => {
      let raw = '';
      res.setEncoding('utf8');
      res.on('data', chunk => { if (raw.length < 200000) raw += chunk; });
      res.on('end', () => {
        try { resolve({ status: res.statusCode || 0, data: raw ? JSON.parse(raw) : {} }); }
        catch { resolve({ status: res.statusCode || 0, data: {} }); }
      });
    });
    req.on('timeout', () => { req.destroy(Error('timeout')); });
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}

function createLocalAsr({
  post,
  clientInstance,
  isActive = () => true,
  isBusy = () => false,
  scriptPath = path.join(__dirname, 'pinespeak-local-asr.py'),
  pythonBin = process.platform === 'win32' ? 'python' : 'python3',
  pineLinkUrl = process.env.PINELINK_URL || 'http://127.0.0.1:8189',
  diagnostic = () => {},
}) {
  let closed = false;
  let available = false;
  let ready = false;
  let model = null;
  let msPerAudioSec = 250;
  let delegatedToPineLink = false;
  let nativeHistoryOverlay = false;
  let pineLinkFailures = 0;
  let pineLinkTimer = null;
  let proc = null;
  let buf = '';
  let pending = null;
  let chain = Promise.resolve();
  let pollTimer = null;
  let registerTimer = null;
  let polling = false;
  let startTimer = null;

  function trace(event, data = {}) {
    try { diagnostic({ at: new Date().toISOString(), event, ...data }); } catch {}
  }

  function killProc(reason = 'stopped') {
    const p = proc;
    proc = null;
    if (!delegatedToPineLink) ready = false;
    buf = '';
    const wait = pending;
    pending = null;
    if (wait) wait.reject(Error(reason));
    if (p) {
      try { p.kill(); } catch {}
    }
  }

  function clearEmbeddedTimers() {
    if (pollTimer) clearTimeout(pollTimer);
    if (registerTimer) clearInterval(registerTimer);
    pollTimer = registerTimer = null;
  }

  async function heartbeatPineLink() {
    if (closed || !pineLinkUrl) return false;
    try {
      const res = await httpJson(pineLinkUrl, 'POST', '/pinebox/heartbeat', {
        client_instance: clientInstance,
        active: Boolean(isActive()),
        busy: Boolean(isBusy()),
      }, 1500);
      if (res.status === 200 && res.data && res.data.ok === true && res.data.service === 'pineLink') {
        const wasDelegated = delegatedToPineLink;
        delegatedToPineLink = true;
        nativeHistoryOverlay = Boolean(res.data.native_history_overlay);
        pineLinkFailures = 0;
        available = true;
        ready = Boolean(res.data.asr_ready);
        if (res.data.model) model = res.data.model;
        if (Number.isFinite(res.data.ms_per_audio_sec) && res.data.ms_per_audio_sec > 0) {
          msPerAudioSec = res.data.ms_per_audio_sec;
        }
        if (!wasDelegated) {
          // Stop any embedded Python worker so PineLink owns the single warm ONNX instance.
          clearEmbeddedTimers();
          killProc('delegated_to_pinelink');
          trace('local_asr_delegated_pinelink', { model, asr_ready: ready });
        }
        return true;
      }
    } catch {}
    return false;
  }

  function schedulePineLinkLoop(ms = 2000) {
    if (pineLinkTimer) clearTimeout(pineLinkTimer);
    pineLinkTimer = null;
    if (closed || !pineLinkUrl) return;
    pineLinkTimer = setTimeout(async () => {
      pineLinkTimer = null;
      if (closed) return;
      const ok = await heartbeatPineLink();
      if (ok) {
        schedulePineLinkLoop(isBusy() ? 500 : 2000);
        return;
      }
      if (delegatedToPineLink) {
        pineLinkFailures++;
        if (pineLinkFailures >= 3) {
          delegatedToPineLink = false;
          nativeHistoryOverlay = false;
          ready = false;
          trace('local_asr_pinelink_lost', {});
          probeAndStartEmbedded();
        }
        schedulePineLinkLoop(2000);
      } else {
        // Re-check periodically in case PineLink service starts later.
        schedulePineLinkLoop(10000);
      }
    }, ms);
    pineLinkTimer?.unref?.();
  }

  function startDaemon() {
    if (closed || delegatedToPineLink || !available || proc || !fs.existsSync(scriptPath)) return;
    const p = spawn(pythonBin, [scriptPath, '--daemon'], {
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'pipe'],
    });
    proc = p;
    buf = '';
    p.stdout.on('data', chunk => {
      if (proc !== p) return;
      buf += chunk.toString('utf8');
      let nl;
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue;
        let msg;
        try { msg = JSON.parse(line); } catch { continue; }
        if (msg && msg.ready === true && !ready) {
          ready = true;
          model = msg.model || model;
          trace('local_asr_ready', { model, load_ms: msg.load_ms });
          register().catch(() => {});
          schedulePoll(300);
          continue;
        }
        const wait = pending;
        pending = null;
        if (wait) wait.resolve(msg);
      }
      if (buf.length > 500000) killProc('overflow');
    });
    p.on('error', () => { if (proc === p) killProc('spawn_error'); });
    p.on('close', () => { if (proc === p) killProc('exited'); });
    p.stdin.on('error', () => { if (proc === p) killProc('stdin_closed'); });
  }

  function transcribeBase64(audioB64, timeoutMs = 20000) {
    const task = chain.then(() => new Promise((resolve, reject) => {
      if (closed || !ready || !proc) return reject(Error('Local ASR daemon not ready.'));
      let done = false;
      const timer = setTimeout(() => {
        if (!done) {
          done = true;
          killProc('timeout');
          reject(Error('Local ASR timed out.'));
        }
      }, timeoutMs);
      pending = {
        resolve: val => { if (!done) { done = true; clearTimeout(timer); resolve(val); } },
        reject: err => { if (!done) { done = true; clearTimeout(timer); reject(err); } },
      };
      try {
        proc.stdin.write(JSON.stringify({ op: 'transcribe', audio_b64: audioB64 }) + '\n');
      } catch {
        if (!done) {
          done = true;
          clearTimeout(timer);
          killProc('write_failed');
          reject(Error('Local ASR write failed.'));
        }
      }
    }));
    chain = task.catch(() => {});
    return task;
  }

  async function register() {
    if (closed || delegatedToPineLink || !ready || !model) return;
    try {
      await post('/api/pinespeak/local-asr/register', {
        client_instance: clientInstance,
        available: true,
        model,
        ms_per_audio_sec: msPerAudioSec,
      });
    } catch {}
  }

  function schedulePoll(ms) {
    if (pollTimer) clearTimeout(pollTimer);
    pollTimer = null;
    if (closed || delegatedToPineLink || !ready) return;
    pollTimer = setTimeout(() => {
      pollTimer = null;
      pollOnce().catch(() => {});
    }, ms);
    pollTimer?.unref?.();
  }

  async function pollOnce() {
    if (closed || delegatedToPineLink || !ready || polling) return;
    polling = true;
    let nextDelay = isBusy() ? 75 : isActive() ? 350 : 1500;
    try {
      if (!isActive() && !isBusy()) return;
      const res = await post('/api/pinespeak/local-asr/poll', { client_instance: clientInstance });
      if (closed || delegatedToPineLink || !res || !res.job_id || !res.audio_b64) return;
      nextDelay = 150;
      const out = await transcribeBase64(res.audio_b64, 25000);
      if (closed || !out || out.ok !== true) return;
      if (Number.isFinite(out.ms_per_audio_sec) && out.ms_per_audio_sec > 0) {
        msPerAudioSec = Math.round((msPerAudioSec * 0.5 + out.ms_per_audio_sec * 0.5) * 10) / 10;
      }
      await post('/api/pinespeak/local-asr/submit', {
        client_instance: clientInstance,
        job_id: res.job_id,
        recording_id: res.recording_id,
        text: String(out.text || ''),
        model: String(out.model || model || 'handy/local'),
        elapsed_ms: Number(out.elapsed_ms) || 0,
        ms_per_audio_sec: Number(out.ms_per_audio_sec) || msPerAudioSec,
      });
      trace('local_asr_transcribed', { elapsed_ms: out.elapsed_ms, chars: String(out.text || '').length });
    } catch {
      nextDelay = 1500;
    } finally {
      polling = false;
      if (!closed && !delegatedToPineLink && ready) schedulePoll(nextDelay);
    }
  }

  function probeAndStartEmbedded() {
    if (closed || delegatedToPineLink || !fs.existsSync(scriptPath)) return;
    const p = spawn(pythonBin, [scriptPath, '--probe'], {
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    let out = '';
    const t = setTimeout(() => { try { p.kill(); } catch {} }, 5000);
    p.stdout.on('data', chunk => { out += chunk.toString('utf8'); });
    p.on('error', () => clearTimeout(t));
    p.on('close', () => {
      clearTimeout(t);
      if (closed || delegatedToPineLink) return;
      try {
        const info = JSON.parse(out.trim());
        if (info && info.available === true) {
          available = true;
          model = info.model || 'handy/local';
          startDaemon();
          if (registerTimer) clearInterval(registerTimer);
          registerTimer = setInterval(() => {
            if (!closed && !delegatedToPineLink && ready) register().catch(() => {});
          }, 10000);
          registerTimer?.unref?.();
        }
      } catch {}
    });
  }

  async function boot() {
    if (closed) return;
    const hasPineLink = await heartbeatPineLink();
    if (closed) return;
    if (hasPineLink) {
      schedulePineLinkLoop(2000);
      return;
    }
    probeAndStartEmbedded();
    schedulePineLinkLoop(10000);
  }

  function start(delayMs = 800) {
    if (closed) return;
    startTimer = setTimeout(() => {
      startTimer = null;
      boot().catch(() => {});
    }, delayMs);
    startTimer?.unref?.();
  }

  function stop() {
    closed = true;
    if (startTimer) clearTimeout(startTimer);
    if (pineLinkTimer) clearTimeout(pineLinkTimer);
    clearEmbeddedTimers();
    startTimer = pineLinkTimer = null;
    killProc('closed');
  }

  function status() {
    return {
      available,
      ready,
      model,
      ms_per_audio_sec: msPerAudioSec,
      delegated_to_pinelink: delegatedToPineLink,
      native_history_overlay: delegatedToPineLink && nativeHistoryOverlay,
      pinelink_url: pineLinkUrl,
    };
  }

  function hasNativeOverlay() {
    return delegatedToPineLink && nativeHistoryOverlay;
  }

  async function checkNow() {
    if (closed) return status();
    const ok = await heartbeatPineLink();
    if (ok) schedulePineLinkLoop(isBusy() ? 500 : 2000);
    return status();
  }

  return { start, stop, status, register, checkNow, hasNativeOverlay };
}

module.exports = { createLocalAsr };
