'use strict';
// The Mac's side of the PineNet: this computer takes the pendant and Nabu, and types what was said.
// It knows nothing of windows, so that it can be tried without a Mac.
const http = require('node:http');
const API = '/api/v1/pinespeak', pause = ms => new Promise(r => setTimeout(r, ms));

// The same shaping of the words as on Windows (format_dialogue in pinelink_service.py).
function shape(text) {
  return String(text ?? '').replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/g, '').replace(/\r\n?/g, '\n').split(/\n[ \t]*\n+/).map(para => {
    let p = para.replace(/[ \t]*\n[ \t]*/g, ' ').replace(/[ \t]+/g, ' ').trim();
    if (!p) return '';
    p = p.replace(/\s+([,?!;:])/g, '$1').replace(/\s+(\.(?!\.))/g, '$1').replace(/([?!])([A-Za-z])/g, '$1 $2').replace(/,([A-Za-z])/g, ', $1').replace(/([a-z])\.([A-Z])/g, '$1. $2');
    if (!/^(?:https?:\/\/|www\.|\/|\\|--)/i.test(p)) p = p.replace(/^([^A-Za-z0-9]*)([a-z])/, (m, a, b) => a + b.toUpperCase());
    p = p.replace(/([.!?]\s+)([a-z])/g, (m, a, b) => a + b.toUpperCase()).replace(/\bi\b/g, 'I');
    return p.split(/\s+/).length >= 4 && /[A-Za-z0-9]$/.test(p) ? p + '.' : p;
  }).filter(Boolean).join('\n\n');
}

class Link {
  // `key` gives the cookie this Mac was let in with, `insert` types words and says how that went.
  constructor({base, key, instance, name, idle, insert, front, can = () => true, told = () => {}, open = () => {}}) {
    Object.assign(this, {base, key, instance, name, idle, insert, front, can, told, open});
    this.stopped = false; this.lease = null; this.cursor = 0; this.after = 0; this.first = true; this.seen = new Set(); this.away = false; this.on = true; this.lost = 0; this.beat = 0; this.queue = Promise.resolve();
  }
  async ask(method, route, body, wait = 6000) {
    const key = await this.key(), sent = body === undefined ? null : Buffer.isBuffer(body) ? body : Buffer.from(JSON.stringify(body));
    return new Promise((done, fail) => {
      const headers = {...(key ? {Cookie: 'pinenote=' + key} : {}), ...(sent ? {'Content-Type': Buffer.isBuffer(body) ? 'application/octet-stream' : 'application/json', 'Content-Length': sent.length} : {})};
      const r = http.request(this.base + (route === '/healthz' ? route : API + route), {method, headers, timeout: wait}, a => {
        const parts = []; a.on('data', d => parts.push(d)); a.on('error', fail);
        a.on('end', () => { let json = null; try { json = JSON.parse(Buffer.concat(parts).toString('utf8')); } catch {} done({status: a.statusCode, json}); });
      });
      r.on('timeout', () => r.destroy(Error('Spark took too long to answer'))); r.on('error', fail); r.end(sent);
    });
  }
  async get(route) { const a = await this.ask('GET', route); if (a.status !== 200) throw Object.assign(Error(typeof a.json?.detail === 'string' ? a.json.detail : 'Spark answered ' + a.status), {status: a.status}); return a.json; }
  async post(route, body = {}, wait) { const a = await this.ask('POST', route, body, wait); if (a.status >= 300) throw Object.assign(Error(typeof a.json?.detail === 'string' ? a.json.detail : 'Spark answered ' + a.status), {status: a.status}); return a.json; }
  start() { this.loops = [this.round(() => this.speakers(), 400), this.round(() => this.pendant(), 150), this.round(() => this.look(), 700, true)]; }
  async stop() { this.stopped = true; const l = this.lease; this.lease = null; if (l) await this.post(`/button-link/${l}/stop`, {keep_wanted: true}, 1500).catch(() => {}); await Promise.all(this.loops || []); }
  // Without a key there is nothing to ask for yet; when Spark is away it is asked less often.
  async round(work, every, tells = false) {
    while (!this.stopped) {
      let rest = every;
      try { if (await this.key()) await work(); else rest = 1500; } catch (e) { rest = e.status === 401 ? 5000 : 2000; if (tells) this.told({reached: false, refused: e.status === 401, why: e.code || e.message}); }
      const until = Date.now() + rest; while (!this.stopped && Date.now() < until) await pause(Math.min(100, rest));
    }
  }
  async look() { const now = await this.get('/notebook/casual'); this.told({...now, reached: true}); }

  // ---- what Nabu and PineVoice heard
  async speakers() {
    const got = await this.post('/dictations/poll', {client_instance: this.instance, client_name: this.name, idle_seconds: this.idle(), after: this.after, can_insert: this.can()});
    if (got.notebook) this.open();
    const next = Number(got.next_cursor) || 0;
    if (next < this.after) { this.after = 0; return; }  // Spark counts from a lower number again
    this.after = next;
    for (const i of got.items || []) await this.type(String(i.capture_id || i.session_id || ''), i.text, got.server_time, String(i.session_id || i.capture_id || ''));
  }
  // ---- the pendant: whoever holds its link gets its words
  // Coming back to the Mac takes it, as does the mouse on the widget. Another computer takes it back the same way.
  async claim() { this.on = true; await this.post('/button-link/claim', {client_instance: this.instance}); await this.arm(); }
  async arm() {
    if (this.lease) return;
    const got = await this.post('/button-link/start', {client_instance: this.instance, silence_seconds: 1.5});
    if (got.id) { this.lease = got.id; this.cursor = 0; this.beat = Date.now(); }
  }
  async here() {
    const got = await this.post('/button-link/here', {client_instance: this.instance});
    if (!this.lease) await this.arm().catch(() => {});
    return {...got, already_active: !!this.lease};
  }
  drop(reason) { this.lease = null; this.lost = Date.now(); if (reason === 'transferred') this.away = false; }
  async pendant() {
    if (!this.lease) {
      const idle = this.idle();
      if (idle >= 20 || this.first) { this.away = true; this.first = false; }
      if (this.on && this.away && idle < 2 && Date.now() - this.lost > 4000) { this.away = false; await this.claim(); }
      return;
    }
    if (Date.now() - this.beat > 5000) { const b = await this.post(`/button-link/${this.lease}/heartbeat`).catch(e => { if (e.status) return {closed: true}; throw e; }); this.beat = Date.now(); if (b.closed) return this.drop(b.reason); }
    if (!this.lease) return;
    const page = await this.get(`/button-link/${this.lease}/events?after=${this.cursor}`).catch(e => { if (e.status) return {closed: true}; throw e; });
    if (page.closed) return this.drop(page.reason);
    this.cursor = Math.max(this.cursor, Number(page.next_cursor) || 0);
    for (const e of page.items || []) {
      if (e.event === 'history.requested') { this.post('/sync').catch(() => {}); this.open(); }
      else if (e.event === 'transcript.final') { const p = e.payload || {}; await this.type(String(p.session_id || ''), p.text, page.server_time, String(p.session_id || ''), p.clipboard_only); }
    }
  }
  // One after another, and each only once.
  type(id, words, time, session, only) {
    if (id && this.seen.has(id)) return;
    if (id) { this.seen.add(id); if (this.seen.size > 256) this.seen = new Set([...this.seen].slice(-128)); }
    const text = shape(words); if (!text) return;
    const ahead = Number.isFinite(time) ? time - Date.now() / 1000 : 0, came = Date.now() / 1000 + ahead;
    return this.queue = this.queue.then(async () => {
      const began = Date.now(), app = await this.front().catch(() => ''), how = await this.insert(text, !!only).catch(() => 'failed');
      if (session) await this.post('/profiler/delivery', {session_id: session, client_received_at: came, delivered_at: Date.now() / 1000 + ahead, probe_ms: 0, paste_ms: Date.now() - began, delivery_mode: how === 'inserted' ? 'inserted' : 'clipboard', client_name: 'PineNote@' + this.name, ...(app ? {target_app: app.slice(0, 200)} : {})}).catch(() => {});
      this.told({typed: how, text});
    });
  }
  // ---- PineShare
  file(name, data) { return this.post('/notebook/board?' + new URLSearchParams({name}), data, 600000); }
}
module.exports = {Link, shape};
