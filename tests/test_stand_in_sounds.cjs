'use strict';
// Runs the real sound code of pinespeak-voice.html on made-up speech.
const test = require('node:test'), assert = require('node:assert'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const dir = path.join(__dirname, '..', 'pinelink', 'window');
const page = fs.readFileSync(path.join(dir, 'pinespeak-voice.html'), 'utf8');
const RATE = 48000;
function voice(style, follow = true, tinkle = false) {
  let made = null;
  const code = page.match(/const DSP=`([\s\S]*?)`;/)[1];
  // Not in a context of its own: there every use of a name is looked up, which makes the sums twenty times slower.
  new Function('sampleRate', 'AudioWorkletProcessor', 'registerProcessor', code)(RATE, class { constructor() { this.port = {postMessage() {}}; } }, (_, c) => { made = c; });
  const v = new made();
  v.port.onmessage({data: {set: {style, level: 1, follow, tinkle}}});
  return v;
}
// Syllables four times a second at 130 Hz while talking(t) says so.
function run(v, seconds, talking, loud = .2) {
  const out = new Float32Array(seconds * RATE), dry = new Float32Array(128), wet = new Float32Array(128), mic = new Float32Array(128);
  for (let at = 0; at + 128 <= out.length; at += 128) {
    for (let i = 0; i < 128; i++) { const t = (at + i) / RATE; mic[i] = talking(t) ? loud * Math.max(0, Math.sin(2 * Math.PI * 4 * t)) * (2 * ((t * 130) % 1) - 1) : 0; }
    v.process([[mic], []], [[dry], [wet]]);
    out.set(wet, at);
  }
  return out;
}
const rms = (x, a, b) => { let s = 0; for (let i = a * RATE; i < b * RATE; i++) s += x[i] * x[i]; return Math.sqrt(s / ((b - a) * RATE)); };

for (const style of ['wah', 'brr', 'robot', 'melody', 'chorus', 'tinkle', 'chord', 'lofi', 'hiphop', 'dubstep']) test(`${style} is heard while recording, never overloads`, () => {
  const v = voice(style);
  assert.equal(rms(run(v, 1, () => true), 0, 1), 0, 'nothing before a recording');
  v.port.onmessage({data: {on: true}});
  const x = run(v, 6, () => true);
  assert.ok(x.every(y => Number.isFinite(y) && Math.abs(y) <= 1));
  assert.ok(rms(x, 1, 6) > .03, `level ${rms(x, 1, 6)}`);
});
test('every sound is as loud as the voice it replaces, and softer when asked', () => {
  const heard = (style, loud, level = 1) => { const v = voice(style); v.port.onmessage({data: {set: {style, level, follow: true}}}); run(v, 5, () => true, loud); v.port.onmessage({data: {on: true}}); const x = run(v, 14, () => true, loud); return [rms(x, 0, 1), rms(x, 4, 14)]; };
  const spoken = loud => { const x = new Float32Array(4 * RATE); for (let i = 0; i < x.length; i++) { const t = i / RATE; x[i] = loud * Math.max(0, Math.sin(2 * Math.PI * 4 * t)) * (2 * ((t * 130) % 1) - 1); } return rms(x, 0, 4); };
  for (const loud of [.04, .3]) for (const style of ['wah', 'robot', 'chorus', 'lofi', 'violin']) { const [first, rest] = heard(style, loud), own = spoken(loud); assert.ok(rest > .6 * own && rest < 1.5 * own, `${style}: ${rest} for a voice of ${own}`); assert.ok(first < 1.5 * own, `${style} begins at ${first} for ${own}`); }
  const [, full] = heard('violin', .2), [, half] = heard('violin', .2, .5);
  assert.ok(half / full > .3 && half / full < .7,  // other notes each time
    `${half} of ${full}`);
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
for (const style of ['chorus', 'tinkle', 'chord', 'melody', 'lofi', 'hiphop', 'dubstep']) test(`${style} goes on through pauses and silence`, () => {
  const v = voice(style);
  v.port.onmessage({data: {on: true}});
  const x = run(v, 24, t => t < 12 && t % 5 < 3), all = rms(x, 2, 12);
  // No half second is close to silent, neither in a pause nor after the voice has gone away. A beat has gaps between its hits, and is serene without a voice.
  const beat = ['lofi', 'hiphop', 'dubstep'].includes(style), long = beat ? RATE : RATE / 2;
  for (let at = 2 * RATE; at + long <= x.length; at += long) { let s = 0; for (let i = at; i < at + long; i++) s += x[i] * x[i]; const now = Math.sqrt(s / long); assert.ok(now > (beat ? .15 : .3) * all, `at ${at / RATE} s: ${now} of ${all}`); }
  assert.ok(rms(x, 16, 24) > (beat ? .3 : .6) * all, `${rms(x, 16, 24)} of ${all}`);
});
for (const style of ['chorus', 'tinkle', 'chord', 'melody', 'lofi', 'hiphop', 'dubstep', 'songs']) test(`${style} dies down gracefully when the recording ends`, () => {
  const v = voice(style, true, style === 'songs');
  v.port.onmessage({data: {on: true}});
  const before = rms(run(v, 8, () => true), 4, 8);
  v.port.onmessage({data: {on: false}});
  const x = run(v, 8, () => false);
  assert.ok(x.every(y => Math.abs(y) <= 1));
  assert.ok(rms(x, 0, 1) > (style === 'songs' ? .002 : .25 * before), `it does not stop at once: ${rms(x, 0, 1)} of ${before}`);
  assert.ok(rms(x, 3, 4) < rms(x, 0, 2) * .7, `it gets quieter: ${rms(x, 3, 4)} of ${rms(x, 0, 2)}`);
  assert.equal(rms(x, 5, 8), 0, 'then it is silent');
  v.port.onmessage({data: {on: true}});
  assert.ok(rms(run(v, 3, () => true), 1, 3) > (style === 'songs' ? .0005 : .4 * before), 'and starts again with the next one');
});
for (const style of ['lofi', 'hiphop', 'dubstep']) test(`${style} builds up with a voice that gets intense, and calms down again`, () => {
  const v = voice(style), out = [];
  v.port.onmessage({data: {on: true}});
  const speak = (seconds, loud) => { const x = new Float32Array(seconds * RATE), dry = new Float32Array(128), wet = new Float32Array(128), mic = new Float32Array(128); for (let at = 0; at + 128 <= x.length; at += 128) { for (let i = 0; i < 128; i++) { const t = (at + i) / RATE; mic[i] = loud * Math.max(0, Math.sin(2 * Math.PI * 4 * t)) * (2 * ((t * 130) % 1) - 1); } v.process([[mic], []], [[dry], [wet]]); x.set(wet, at); } out.push([v.heat, rms(x, seconds - 6, seconds)]); assert.ok(x.every(y => Math.abs(y) <= 1)); };
  speak(12, .06); speak(8, .22); speak(12, .06);
  const [calm, hard, after] = out;
  assert.ok(calm[0] < .5 && hard[0] > .75 && after[0] < .5, JSON.stringify(out));
  assert.ok(hard[1] > 1.35 * calm[1] && hard[1] > 1.35 * after[1], JSON.stringify(out));
});
test('the bells run down once at the end, and a voice sound stops with the recording', () => {
  const v = voice('tinkle');
  v.port.onmessage({data: {on: true}});
  run(v, 2, () => true);
  const rung = [];
  v.port.onmessage({data: {on: false}});
  for (let k = 0; k < 40; k++) { run(v, 1 / 8, () => false); for (const b of v.bells) if (!rung.includes(b)) rung.push(b); }
  const down = rung.slice(-12).map(b => b.f);
  assert.ok(down.every((f, k) => !k || f < down[k - 1]), down.join());
  const w = voice('wah');
  w.port.onmessage({data: {on: true}});
  run(w, 2, () => true);
  w.port.onmessage({data: {on: false}});
  assert.ok(rms(run(w, 2, () => true), 1, 2) === 0);
});
test('the window programs can be read, and every list names the same sounds', () => {
  for (const f of fs.readdirSync(dir).filter(f => f.endsWith('.cjs'))) new vm.Script(`(function(){${fs.readFileSync(path.join(dir, f), 'utf8')}\n})`, {filename: f});
  const keys = t => [...t.matchAll(/\['(\w+)', ?'/g)].map(m => m[1]);
  const line = (f, start) => fs.readFileSync(f, 'utf8').split('\n').find(l => l.startsWith(start));
  const menu = keys(line(path.join(dir, 'pinespeak-window.cjs'), 'const STANDINS'));
  assert.deepEqual(menu, keys(line(path.join(__dirname, '..', 'pinespeak', 'static', 'notebook.html'), 'const STANDINS')));
  assert.deepEqual(menu, [...fs.readFileSync(path.join(__dirname, '..', 'pinelink', 'pinelink_service.py'), 'utf8').match(/STYLES = \((.*)\)/)[1].matchAll(/"(\w+)"/g)].map(m => m[1]));
});
