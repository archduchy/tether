// Ctrl, Shift and Alt with taps, drags and scrolling; keys that stay on; holding the middle button; the
// ring of a long press; the F keys; pasting what was copied on the phone. The page as in touch.test.mjs: the picture is
// 390 x 219 at the top of an upright phone, everything below it is trackpad.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { launch, STATIC } from './harness.mjs';

const read = f => fs.readFileSync(path.join(STATIC, f), 'utf8');
const POINTER = /^(move|rel|down|up|click|scroll|key|combo|text)$/;
const all = app => app.ws.sent.filter(m => POINTER.test(m.t));
const short = m => m.t + (m.b ? ':' + m.b : '') + (m.key ? ':' + m.key : '') + (m.keys ? ':' + [...m.keys].join('+') : '') + (m.mods ? ' [' + [...m.mods].join('+') + ']' : '');
const said = (app, from = 0) => all(app).slice(from).map(short).filter((x, i, a) => x !== a[i - 1]);
const mod = (app, k) => app.press(`#keys [data-mod="${k}"]`);
const armed = app => app.get('[...mods].join("+")');
async function slide(app, from, to, ms, step = 16) {
  const n = Math.max(1, Math.round(ms / step));
  for (let i = 1; i <= n; i++) {
    await app.run(step);
    await app.touch('touchmove', from.map(([x, y], f) => [x + (to[f][0] - x) * i / n, y + (to[f][1] - y) * i / n]));
  }
}
async function swipe(app, from, to, ms) { await app.touch('touchstart', from); await slide(app, from, to, ms); await app.touch('touchend'); }
const btn = (app, sel, type) => app.fire(sel, type, { pointerId: 1, pointerType: 'touch', button: 0 });

// ------------------------------------------------------------ 1: with a tap, a drag and scrolling
const GESTURES = {
  'a tap on the picture': [app => app.tap(195, 110), ['click:left']],
  'a long press on it': [app => app.tap(195, 110, 700), ['click:right']],
  'a two-finger tap': [async app => { await app.touch('touchstart', [[100, 100]]); await app.touch('touchstart', [[100, 100], [150, 100]]); await app.run(60); await app.touch('touchend'); }, ['click:right']],
  'a drag on it': [app => swipe(app, [[50, 50]], [[250, 150]], 300), ['down:left', 'move', 'up:left']],
  'a tap on the trackpad': [app => app.tap(100, 500), ['click:left']],
  'a drag on the trackpad': [async app => { await app.touch('touchstart', [[100, 500]]); await app.run(450); await slide(app, [[100, 500]], [[200, 500]], 200); await app.touch('touchend'); }, ['down:left', 'rel', 'up:left']],
  'two fingers that scroll and glide on': [async app => { await swipe(app, [[100, 500], [160, 500]], [[100, 380], [160, 380]], 100); assert.ok(app.get('!!momentum')); await app.run(4000); }, ['scroll']],
  'the scroll strip': [async app => { await swipe(app, [[380, 400]], [[380, 500]], 400); await app.run(3000); }, ['scroll']],
  'the Left button': [async app => { await btn(app, '#lcBtn', 'pointerdown'); await app.run(40); await btn(app, '#lcBtn', 'pointerup'); await app.run(400); }, ['click:left']],
  'a finger resting on Middle': [async app => { await btn(app, '#mcBtn', 'pointerdown'); await app.run(300); await btn(app, '#mcBtn', 'pointerup'); }, ['down:middle', 'up:middle']],
  'Keys > Double': [app => app.press('[data-click="double"]'), ['click:left']],
  'a mouse wheel': [async app => { await app.fire('#cv', 'wheel', { deltaX: 0, deltaY: 100 }); await app.run(100); await app.fire('#cv', 'wheel', { deltaX: 0, deltaY: 100 }); await app.run(900); }, ['scroll']],
};
for (const [name, [make, want]] of Object.entries(GESTURES)) test(`Ctrl, Shift and Alt with ${name}, once; without them nothing changes`, async () => {
  const bare = await launch(); await make(bare); await bare.run(500);
  assert.deepEqual(said(bare).filter(x => !(want[0] === 'scroll' && x === 'move')), want);
  assert.ok(all(bare).every(m => !('mods' in m)));
  for (const keys of [['ctrl'], ['shift'], ['alt'], ['ctrl', 'shift', 'alt']]) {
    const app = await launch();
    for (const k of keys) await mod(app, k);
    await make(app); await app.run(500);
    const got = all(app).filter(m => /^(down|click|scroll)$/.test(m.t));
    assert.ok(got.length && got.every(m => [...m.mods].join() === keys.join()), JSON.stringify(got[0]));
    assert.ok(all(app).filter(m => !got.includes(m)).every(m => !m.mods), 'only on what presses');
    assert.equal(armed(app), '', 'used up');
    const n = all(app).length;
    await app.tap(100, 520); await app.run(400);
    assert.deepEqual(said(app, n), ['click:left'], 'the next one is plain');
  }
});
test('Win goes with keys only: let go of alone it would open the Start menu', async () => {
  const app = await launch(); await mod(app, 'win'); await app.tap(195, 110);
  assert.deepEqual(said(app), ['click:left']); assert.equal(armed(app), 'win');
  await app.press('#keys [data-k="tab"]');
  assert.equal(said(app).at(-1), 'combo:win+tab');
});
test('a tap right after a scroll with Ctrl is a plain one, and so is what was tapped before the key', async () => {
  const app = await launch(); await mod(app, 'ctrl');
  await swipe(app, [[100, 500], [160, 500]], [[100, 440], [160, 440]], 400); await app.run(50);
  await app.tap(100, 500);
  assert.equal(said(app).at(-1), 'click:left');
  const b = await launch();
  await btn(b, '#lcBtn', 'pointerdown'); await b.run(40); await btn(b, '#lcBtn', 'pointerup');
  await mod(b, 'shift'); await b.run(500);
  assert.deepEqual(said(b), ['click:left']); assert.equal(armed(b), 'shift');
});
const strip = async app => { await mod(app, 'ctrl'); await swipe(app, [[100, 500], [160, 500]], [[100, 380], [160, 380]], 100); assert.ok(app.get('!!momentum')); };
const typed = async (app, s) => { app.$('#kb').value += s; await app.fire('#kb', 'input', {}); };
test('what is typed after a scroll with Ctrl is typed without it: while it glides on, and right after it', async () => {
  for (const ms of [0, 60, 3000]) for (const [what, want] of [['w', 'text'], ['key', 'key:tab'], ['back', 'key:backspace']]) {
    const app = await launch(); await app.press('#typeBtn'); await strip(app);
    if (ms) await app.run(ms); else { await app.touch('touchstart', [[100, 500]]); await app.touch('touchend'); }
    if (ms === 3000) app.get('mods.add("ctrl"); scrolling()');   // at rest, but for less than 400 ms
    const n = all(app).length;
    if (what === 'w') await typed(app, 'w'); else if (what === 'back') { app.$('#kb').value = '   '; await app.fire('#kb', 'input', {}); } else await app.press('#keys [data-k="tab"]');
    assert.deepEqual(said(app, n).filter(x => !/^(scroll|click)/.test(x)), [want], `${what} after ${ms} ms`);
    if (what === 'w') { await typed(app, 'x'); assert.equal(app.$('#kb').value.trim(), 'wx', 'text, not a shortcut'); }
  }
});
test('Ctrl and a tap on Left, then a key at once: only the click has it', async () => {
  const app = await launch(); await mod(app, 'ctrl');
  await btn(app, '#lcBtn', 'pointerdown'); await app.run(40); await btn(app, '#lcBtn', 'pointerup'); await app.run(60);
  await app.press('#keys [data-k="tab"]');
  assert.deepEqual(said(app), ['click:left [ctrl]', 'key:tab']);
});
test('Hold middle and Double right after a scroll with Ctrl are without it; Win stays for a key', async () => {
  const a = await launch(); await strip(a); await a.press('#holdMidBtn'); let n = all(a).length;
  await swipe(a, [[50, 50]], [[250, 150]], 300);
  assert.deepEqual(said(a, n).slice(0, 2), ['up:middle', 'down:middle']);
  const b = await launch(); await strip(b); n = all(b).length; await b.press('[data-click="double"]');
  assert.deepEqual(said(b, n), ['click:left']);
  const c = await launch(); await mod(c, 'win'); await mod(c, 'shift'); await c.press('[data-click="double"]');
  assert.deepEqual(said(c), ['click:left [shift]']); assert.equal(armed(c), 'win');
});
test('a tap on Ctrl right after a scroll with it switches it off, as it looks', async () => {
  const app = await launch(); await strip(app); assert.equal(armed(app), 'ctrl');
  await mod(app, 'ctrl'); assert.equal(armed(app), '');
  await mod(app, 'ctrl'); assert.equal(armed(app), 'ctrl'); assert.equal(app.get('kept.size'), 0);
});
test('Hold middle with a key that stays on: switched off, or dropped by the lock screen, the next drag is without it', async () => {
  for (const off of [a => mod(a, 'shift'), a => a.ws.recv({ t: 'capture', ok: false, why: 'locked' })]) {
    const app = await launch(); await mod(app, 'shift'); await mod(app, 'shift'); await app.press('#holdMidBtn');
    await off(app); await app.run(500);
    if (!app.get('heldMid')) continue;
    app.ws.recv({ t: 'capture', ok: true }); const n = all(app).length;
    await swipe(app, [[50, 50]], [[250, 150]], 300);
    assert.deepEqual(said(app, n).slice(0, 2), ['up:middle', 'down:middle']);
  }
});
test('a drag that is cut off sends nothing more, and the next connection starts without the key', async () => {
  const app = await launch(); await mod(app, 'shift'); await app.run(500); await mod(app, 'shift'); await app.run(500);
  await mod(app, 'ctrl'); await mod(app, 'ctrl');
  await app.touch('touchstart', [[50, 50]]); await slide(app, [[50, 50]], [[150, 100]], 200);
  assert.equal(said(app)[0], 'down:left [ctrl]');
  app.ws.end(); await app.run(3000);
  assert.equal(armed(app), ''); assert.deepEqual(all(app), []);
});

// ------------------------------------------------------------ 2: tapped twice, it stays on
const capOf = (app, k, where = '#keys') => app.$(`${where} [data-mod="${k}"]`);
test('a double tap keeps a key on, underlined, for keys and taps, until it is tapped again', async () => {
  const app = await launch();
  await mod(app, 'ctrl'); await app.run(200); await mod(app, 'ctrl');
  for (const where of ['#keys', '#strip']) {
    const b = capOf(app, 'ctrl', where);
    assert.ok(b.classList.contains('kept') && b.classList.contains('on'), where);
    assert.equal(b.getAttribute('aria-pressed'), 'true'); assert.equal(b.getAttribute('aria-label'), 'Ctrl, stays on');
  }
  assert.equal(app.$('#keysBtn').querySelector('span').textContent, 'Ctrl'); assert.ok(app.$('#keysBtn').classList.contains('kept'));
  await app.tap(195, 110); await app.run(600); await app.tap(100, 500); await app.run(600);
  await app.press('#keys [data-k="tab"]'); await app.press('#keys [data-k="f4"]');
  await mod(app, 'shift'); await app.tap(195, 110); await app.run(600); await app.tap(195, 110);
  assert.deepEqual(said(app), ['click:left [ctrl]', 'combo:ctrl+tab', 'combo:ctrl+f4', 'click:left [ctrl+shift]', 'click:left [ctrl]']);
  await app.run(600); await mod(app, 'ctrl');
  assert.equal(armed(app), ''); assert.ok(!capOf(app, 'ctrl').classList.contains('kept')); assert.equal(capOf(app, 'ctrl').getAttribute('aria-label'), null);
  assert.ok(!app.$('#keysBtn').classList.contains('kept'));
});
test('two slow taps are on and off, as ever; one that was used in between starts afresh', async () => {
  const app = await launch();
  await mod(app, 'alt'); await app.run(500); await mod(app, 'alt'); assert.equal(armed(app), '');
  await app.run(500);
  await mod(app, 'alt'); await app.press('#keys [data-k="tab"]'); await mod(app, 'alt');
  assert.equal(armed(app), 'alt'); assert.equal(app.get('kept.size'), 0);
});
test('Ctrl that stays on goes with one Backspace of a correction, not with all of them', async () => {
  const app = await launch(); await app.press('#typeBtn');
  app.$('#kb').value += 'abc'; await app.fire('#kb', 'input', {});
  app.get('mods.add("ctrl"); kept.add("ctrl")');
  const n = all(app).length;
  app.$('#kb').value = app.get('PAD'); await app.fire('#kb', 'input', {});
  assert.deepEqual(all(app).slice(n).map(short), ['combo:ctrl+backspace', 'key:backspace', 'key:backspace']);
});
for (const [name, away] of Object.entries({
  'the page is hidden': app => app.hide(), 'the connection is lost': app => app.ws.end(),
  'the PC is locked': app => app.ws.recv({ t: 'capture', ok: false, why: 'locked' }),
})) test(`a key that stays on goes off by itself when ${name}`, async () => {
  const app = await launch(); await mod(app, 'shift'); await mod(app, 'shift');
  assert.equal(app.get('kept.size'), 1);
  await away(app); await app.run(20);
  assert.equal(app.get('kept.size') + app.get('mods.size'), 0);
  assert.ok(!capOf(app, 'shift').classList.contains('on'));
});

// ------------------------------------------------------------ 4: holding the middle button
test('Middle: tap, keep a finger on it, double tap to hold; Hold middle does the same from the Keys sheet', async () => {
  const app = await launch();
  const tap = async () => { await btn(app, '#mcBtn', 'pointerdown'); await app.run(40); await btn(app, '#mcBtn', 'pointerup'); };
  await tap(); await app.run(400); assert.deepEqual(said(app), ['click:middle']);
  let n = all(app).length;
  await tap(); await app.run(100); await tap(); await app.run(400);
  assert.deepEqual(said(app, n), ['down:middle']); assert.equal(app.$('#mcBtn').getAttribute('aria-pressed'), 'true');
  assert.equal(app.$('#holdMidBtn').getAttribute('aria-pressed'), 'true'); assert.match(app.status, /Hold middle/);
  await app.press('#holdMidBtn'); assert.equal(said(app).at(-1), 'up:middle');
  await app.press('#holdMidBtn'); assert.equal(said(app).at(-1), 'down:middle');
  await app.press('[data-click="middle"]'); assert.equal(said(app).at(-1), 'up:middle', 'the Middle key lets go of it');
  assert.equal(app.get('heldMid'), false);
});
test('Hold middle: a slide on the trackpad turns the view; on the picture each drag starts at the finger, with the same keys', async () => {
  const app = await launch(); await mod(app, 'shift'); await app.press('#holdMidBtn');
  assert.deepEqual(said(app), ['down:middle [shift]']); assert.equal(armed(app), '');
  let n = all(app).length;
  await swipe(app, [[100, 500]], [[200, 560]], 300);
  assert.deepEqual(said(app, n), ['rel'], 'the button stays as it is');
  n = all(app).length;
  await swipe(app, [[50, 50]], [[250, 150]], 300); await app.run(200);
  assert.deepEqual(said(app, n), ['up:middle', 'down:middle [shift]', 'move']);
  const d = all(app).slice(n).find(m => m.t === 'down');
  assert.ok(Math.abs(d.x - 50 / 390) < 0.01, 'at the finger, not where the last drag ended');
  n = all(app).length;
  await app.tap(300, 100); await app.run(400);
  assert.deepEqual(said(app, n), [], 'a tap would throw the view about');
});
test('Hold middle ends with the page, the connection and the PC’s own word', async () => {
  const a = await launch(); await a.press('#holdMidBtn'); a.hide(); await a.run(20);
  assert.ok(said(a).includes('up:middle')); assert.equal(a.get('heldMid'), false);
  const b = await launch(); await b.press('#holdMidBtn'); b.ws.end(); await b.run(20); assert.equal(b.get('heldMid'), false);
  const c = await launch(); await c.press('#holdMidBtn'); c.ws.recv({ t: 'released', b: 'left' }); await c.run(20); assert.equal(c.get('heldMid'), true);
  c.ws.recv({ t: 'released', b: 'middle' }); await c.run(20); assert.equal(c.get('heldMid'), false);
  assert.match(c.status, /let go of the middle button/);
});

// ------------------------------------------------------------ 5: the ring
test('a ring at the finger once a long press has worked, on the picture and on the trackpad; none for a tap or a slide', async () => {
  const app = await launch(), ring = app.$('#ring');
  await app.touch('touchstart', [[120, 90]]); await app.run(500); assert.equal(ring.hidden, true, 'not before it has worked');
  await app.run(80); assert.equal(ring.hidden, false); assert.deepEqual([ring.style.left, ring.style.top], ['120px', '90px']);
  await app.touch('touchend'); await app.run(700); assert.equal(ring.hidden, true, 'gone by itself');
  await app.touch('touchstart', [[200, 500]]); await app.run(420); assert.equal(ring.hidden, false); assert.equal(ring.style.top, '500px');
  await app.touch('touchend'); await app.run(700);
  await app.tap(120, 90); await app.run(300); await swipe(app, [[50, 500]], [[250, 500]], 700); assert.equal(ring.hidden, true);
  const held = await launch(); await held.press('#holdBtn'); await held.touch('touchstart', [[120, 90]]); await held.run(700);
  assert.equal(held.$('#ring').hidden, true, 'with a button held a long press does nothing');
});
test('the ring takes no touches, is not read out, and only appears when there is to be less motion', () => {
  assert.match(read('index.html'), /<div id="ring" aria-hidden="true" hidden>/);
  const css = read('app.css').replace(/\r?\n\s*/g, ' ');
  assert.match(css, /#ring \{[^}]*pointer-events:none[^}]*animation:ring/);
  assert.match(css, /:root\.still \*,[^{]*\{ animation:none !important/); assert.match(css, /prefers-reduced-motion:reduce\) \{ \*,[^{]*\{ animation:none !important/);
});

// ------------------------------------------------------------ 6: F1 to F12
test('F1 to F12 in one row that can be swiped sideways, each once on the sheet, also with Ctrl', async () => {
  const app = await launch(); await app.press('#keysBtn');
  const row = app.document.querySelectorAll('#fnRow .cap'), names = Array.from({ length: 12 }, (_, i) => 'f' + (i + 1));
  assert.deepEqual(row.map(b => b.dataset.k), names); assert.deepEqual(row.map(b => b.textContent), names.map(n => n.toUpperCase()));
  for (const n of names) assert.equal(app.document.querySelectorAll(`#keys [data-k="${n}"]`).length, 1, n);
  for (const b of row) await app.press(b);
  assert.deepEqual(said(app), names.map(n => 'key:' + n));
  await mod(app, 'ctrl'); await app.press(row[4]); assert.equal(said(app).at(-1), 'combo:ctrl+f5');
  const css = read('app.css');
  assert.match(css, /\.row\.swipe, \.row\.swipe \.cap \{ touch-action:pan-x pan-y; \}/); assert.match(css, /\.row\.swipe \{[^}]*overflow-x:auto/);
});

// ------------------------------------------------------------ 3: from the phone's clipboard
async function withPc(opt = {}) {
  const asked = [];
  const app = await launch({ ...opt, pc: { meta: { pc: true, ...opt.meta } }, src: read('app.js') + '\n' + read('extras.js'),
    routes: { 'pc/clipboard/set': async req => { asked.push(req.json); return opt.answer || { ok: true }; } } });
  await app.run(50); app.asked = asked; app.reads = 0;
  return app;
}
function copied(app, give) { app.globals.navigator.clipboard.readText = () => { app.reads++; app.inTap = app.tapping; return give(); }; }
test('From iPhone: read inside the tap, pasted in one go; what is written in Send stays', async () => {
  for (const id of ['#fromBtn', '#stripPaste']) {
    const app = await withPc(); copied(app, async () => 'one\ntwo “x”');
    await app.press('#sendBtn'); await app.type('#sendBox', 'draft'); await app.run(500);
    assert.equal(app.reads, 0, 'never without a tap');
    await app.press(id); await app.run(50);
    assert.equal(app.reads, 1); assert.ok(app.inTap, 'inside the tap');
    assert.deepEqual(app.asked.map(q => ({ ...q })), [{ text: 'one\ntwo “x”', paste: true, enter: false }]);
    assert.equal(app.$('#sendBox').value, 'draft'); assert.match(app.status, /Pasted on the PC/);
    assert.ok(![...app.storage.values()].some(v => /two/.test(v)), 'kept nowhere');
    app.get(`front = { app: 'terminal' }`); await app.press(id); await app.run(50);
    assert.equal(app.asked[1].text, 'one\ntwo "x"', 'straight quotes in code, as with Paste');
  }
});
test('From iPhone: nothing copied or a picture, a closed bubble, one never answered, and a PC that refuses', async () => {
  const app = await withPc();
  copied(app, async () => ''); await app.press('#fromBtn'); await app.run(20);
  assert.match(app.status, /no text to paste/); assert.equal(app.asked.length, 0);
  copied(app, async () => { throw new Error('NotAllowedError'); }); await app.press('#fromBtn'); await app.run(20);
  assert.match(app.status, /Not pasted/); assert.equal(app.asked.length, 0);
  let late; copied(app, () => new Promise(r => { late = r; })); await app.press('#fromBtn'); await app.run(5000);
  copied(app, async () => 'second'); await app.press('#fromBtn'); await app.run(20); late('first'); await app.run(20);
  assert.deepEqual(app.asked.map(q => q.text), ['second']);
  const no = await withPc({ answer: { status: 409, body: { error: 'locked' } } }); copied(no, async () => 'x');
  await no.press('#fromBtn'); await no.run(20); assert.match(no.status, /locked/);
});
test('Paste from iPhone is only there where it can work: not without HTTPS, not on a view-only PC; it says which phone', async () => {
  const hidden = app => ['#fromBtn', '#stripPaste'].map(id => app.$(id).hidden);
  assert.deepEqual(hidden(await withPc()), [false, false]);
  assert.deepEqual(hidden(await withPc({ before: a => { delete a.globals.navigator.clipboard; } })), [true, true]);
  assert.deepEqual(hidden(await withPc({ meta: { pc: false, ro: true } })), [true, true]);
  const app = await withPc(); const want = /iPhone/.test(app.globals.navigator.userAgent) ? 'iPhone' : 'phone';
  assert.equal(app.$('#fromBtn').textContent, 'Paste from ' + want); assert.equal(app.$('#stripPaste').getAttribute('aria-label'), 'Paste from ' + want);
});
test('the help names every new thing', () => {
  const help = read('index.html').split('id="help"')[1].split('</section>\n\n')[0];
  for (const w of ['next tap, drag or scroll', 'Double-tap one and it stays on', 'Paste from iPhone', 'Hold middle', 'ring', 'F1 to F12']) assert.ok(help.includes(w), w);
});
