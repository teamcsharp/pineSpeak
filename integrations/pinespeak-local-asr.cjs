'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');

function createLocalAsr({
  post,
  clientInstance,
  isActive = () => true,
  isBusy = () => false,
  scriptPath = path.join(__dirname, 'pinespeak-local-asr.py'),
  pythonBin = process.platform === 'win32' ? 'python' : 'python3',
  diagnostic = () => {},
}) {
  let closed = false;
  let available = false;
  let ready = false;
  let model = null;
  let msPerAudioSec = 250;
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
    ready = false;
    buf = '';
    const wait = pending;
    pending = null;
    if (wait) wait.reject(Error(reason));
    if (p) {
      try { p.kill(); } catch {}
    }
  }

  function startDaemon() {
    if (closed || !available || proc || !fs.existsSync(scriptPath)) return;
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
    if (closed || !ready || !model) return;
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
    if (closed || !ready) return;
    pollTimer = setTimeout(() => {
      pollTimer = null;
      pollOnce().catch(() => {});
    }, ms);
    pollTimer?.unref?.();
  }

  async function pollOnce() {
    if (closed || !ready || polling) return;
    polling = true;
    let nextDelay = isBusy() ? 200 : isActive() ? 450 : 2000;
    try {
      if (!isActive() && !isBusy()) return;
      const res = await post('/api/pinespeak/local-asr/poll', { client_instance: clientInstance });
      if (closed || !res || !res.job_id || !res.audio_b64) return;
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
      if (!closed && ready) schedulePoll(nextDelay);
    }
  }

  function probeAndStart() {
    if (closed || !fs.existsSync(scriptPath)) return;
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
      if (closed) return;
      try {
        const info = JSON.parse(out.trim());
        if (info && info.available === true) {
          available = true;
          model = info.model || 'handy/local';
          startDaemon();
          registerTimer = setInterval(() => {
            if (!closed && ready) register().catch(() => {});
          }, 10000);
          registerTimer?.unref?.();
        }
      } catch {}
    });
  }

  function start(delayMs = 4000) {
    if (closed) return;
    startTimer = setTimeout(() => {
      startTimer = null;
      probeAndStart();
    }, delayMs);
    startTimer?.unref?.();
  }

  function stop() {
    closed = true;
    if (startTimer) clearTimeout(startTimer);
    if (pollTimer) clearTimeout(pollTimer);
    if (registerTimer) clearInterval(registerTimer);
    startTimer = pollTimer = registerTimer = null;
    killProc('closed');
  }

  function status() {
    return { available, ready, model, ms_per_audio_sec: msPerAudioSec };
  }

  return { start, stop, status, register };
}

module.exports = { createLocalAsr };
