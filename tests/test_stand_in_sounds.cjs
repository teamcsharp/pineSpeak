'use strict';
// Runs the real sound code of pinespeak-voice.html on made-up speech.
const test = require('node:test'), assert = require('node:assert'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const dir = path.join(__dirname, '..', 'pinelink', 'window');
const page = fs.readFileSync(path.join(dir, 'pinespeak-voice.html'), 'utf8');
const RATE = 48000;
function voice(style, follow = true, tinkle = false) {
  let made = null;
  const code = page.match(/const DSP=`([\s\S]*?)`;/)[1];
  vm.runInNewContext(code, {sampleRate: RATE, Math, Float32Array, AudioWorkletProcessor: class { constructor() { this.port = {postMessage() {}}; } }, registerProcessor: (_, c) => { made = c; }});
  const v = new made();
  v.port.onmessage({data: {set: {style, volume: 1, follow, tinkle}}});
  return v;
}
// Syllables four times a second at 130 Hz while talking(t) says so.
function run(v, seconds, talking) {
  const out = new Float32Array(seconds * RATE), dry = new Float32Array(128), wet = new Float32Array(128), mic = new Float32Array(128);
  for (let at = 0; at + 128 <= out.length; at += 128) {
    for (let i = 0; i < 128; i++) { const t = (at + i) / RATE; mic[i] = talking(t) ? .2 * Math.max(0, Math.sin(2 * Math.PI * 4 * t)) * (2 * ((t * 130) % 1) - 1) : 0; }
    v.process([[mic], []], [[dry], [wet]]);
    out.set(wet, at);
  }
  return out;
}
const rms = (x, a, b) => { let s = 0; for (let i = a * RATE; i < b * RATE; i++) s += x[i] * x[i]; return Math.sqrt(s / ((b - a) * RATE)); };

for (const style of ['wah', 'brr', 'robot', 'melody', 'chorus', 'tinkle', 'chord']) test(`${style} is heard while recording, never overloads`, () => {
  const v = voice(style);
  assert.equal(rms(run(v, 1, () => true), 0, 1), 0, 'nothing before a recording');
  v.port.onmessage({data: {on: true}});
  const x = run(v, 6, () => true);
  assert.ok(x.every(y => Number.isFinite(y) && Math.abs(y) <= 1));
  assert.ok(rms(x, 1, 6) > .03, `level ${rms(x, 1, 6)}`);
});
test('the bells ring softly at the start and now and then, and can be added to any sound', () => {
  const heard = (style, tinkle, seconds) => { const v = voice(style, true, tinkle); v.port.onmessage({data: {on: true}}); return run(v, seconds, () => true); };
  const bells = heard('songs', true, 24), chorus = heard('chorus', false, 12);  // no song is loaded: only the bells are heard
  assert.ok(rms(bells, 0, 1) > .003, 'at the start');
  for (let at = 0; at < 24; at += 8) assert.ok(rms(bells, at, at + 8) > .0008, `from ${at} seconds: ${rms(bells, at, at + 8)}`);
  assert.ok(rms(bells, 0, 24) < .15 * rms(chorus, 0, 12), `well below the chorus: ${rms(bells, 0, 24)} and ${rms(chorus, 0, 12)}`);
  for (const x of [heard('tinkle', false, 6), heard('chorus', true, 6)]) assert.ok(x.every(y => Math.abs(y) <= 1));
  assert.equal(rms(heard('silence', true, 3), 0, 3), 0, 'silence stays silent');
});
for (const style of ['chorus', 'tinkle', 'chord', 'melody']) test(`${style} goes on through pauses and silence`, () => {
  const v = voice(style);
  v.port.onmessage({data: {on: true}});
  const x = run(v, 24, t => t < 12 && t % 5 < 3), all = rms(x, 2, 12);
  // No half second is close to silent, neither in a pause nor after the voice has gone away.
  for (let at = 2 * RATE; at + RATE / 2 <= x.length; at += RATE / 2) { let s = 0; for (let i = at; i < at + RATE / 2; i++) s += x[i] * x[i]; const now = Math.sqrt(s / (RATE / 2)); assert.ok(now > .3 * all, `at ${at / RATE} s: ${now} of ${all}`); }
  assert.ok(rms(x, 16, 24) > .6 * all, `${rms(x, 16, 24)} of ${all}`);
});
test('the window programs can be read, and every list names the same sounds', () => {
  for (const f of fs.readdirSync(dir).filter(f => f.endsWith('.cjs'))) new vm.Script(`(function(){${fs.readFileSync(path.join(dir, f), 'utf8')}\n})`, {filename: f});
  const keys = t => [...t.matchAll(/\['(\w+)', ?'/g)].map(m => m[1]);
  const line = (f, start) => fs.readFileSync(f, 'utf8').split('\n').find(l => l.startsWith(start));
  const menu = keys(line(path.join(dir, 'pinespeak-window.cjs'), 'const STANDINS'));
  assert.deepEqual(menu, keys(line(path.join(__dirname, '..', 'pinespeak', 'static', 'notebook.html'), 'const STANDINS')));
  assert.deepEqual(menu, [...fs.readFileSync(path.join(__dirname, '..', 'pinelink', 'pinelink_service.py'), 'utf8').match(/STYLES = \((.*)\)/)[1].matchAll(/"(\w+)"/g)].map(m => m[1]));
});
