// Fingers on the picture, the trackpad and the Left and Right buttons. The numbers are those in docs/findings-page-touch.md.
// The picture is 390 x 219 at the top of an upright phone; everything below y = 219 is trackpad.
import test from 'node:test';
import assert from 'node:assert/strict';
import { launch } from './harness.mjs';

const POINTER = ['move', 'rel', 'down', 'up', 'click', 'scroll', 'key', 'combo', 'text'];
const pad = (opt = {}) => launch({ ...opt, storage: { mode: 'pad', ...opt.storage } });
const all = app => app.ws.sent.filter(m => POINTER.includes(m.t));
// What the PC was told, short: 'down:left', 'rel', ... Repeats of the same thing count once.
const said = (app, from = 0) => all(app).slice(from).map(m => (m.b ? `${m.t}:${m.b}` : m.key ? `key:${m.key}` : m.t)).filter((x, i, a) => x !== a[i - 1]);
const total = app => app.sent('rel').reduce((a, m) => ({ x: a.x + m.dx, y: a.y + m.dy }), { x: 0, y: 0 });
// What is still pressed on the PC
function pressed(app) {
  const on = new Set();
  for (const s of app.all('/ws')) { on.clear(); for (const m of s.sent) { if (m.t === 'down') on.add(m.b); else if (m.t === 'up' || m.t === 'click') on.delete(m.b); } }
  return [...on];
}
// Moves the fingers from one place to another in steps of 16 ms. Points are lists of [x, y].
async function slide(app, from, to, ms, step = 16) {
  const n = Math.max(1, Math.round(ms / step));
  for (let i = 1; i <= n; i++) {
    await app.run(step);
    await app.touch('touchmove', from.map(([x, y], f) => [x + (to[f][0] - x) * i / n, y + (to[f][1] - y) * i / n]));
  }
}
async function swipe(app, from, to, ms) { await app.touch('touchstart', from); await slide(app, from, to, ms); await app.touch('touchend'); }
const btn = (app, sel, type, id = 1) => app.fire(sel, type, { pointerId: id, pointerType: 'touch', button: 0 });
const tapBtn = async (app, sel, id = 1) => { await btn(app, sel, 'pointerdown', id); await app.run(40); await btn(app, sel, 'pointerup', id); };
const flickScroll = app => swipe(app, [[100, 500], [160, 500]], [[100, 380], [160, 380]], 100);
async function zoomIn(app, z = 3, x = 0, y = 0) {   // x, y: -1 left/top edge, 0 middle, 1 right/bottom edge
  app.get(`zoom = ${z}; panX = ${-x * 1e4}; panY = ${-y * 1e4}; refresh()`);
  await app.run(400);
}

// ------------------------------------------------------------ plain use
test('taps, double taps, long presses and two-finger taps', async () => {
  const app = await launch();
  await app.tap(195, 110);
  assert.deepEqual(said(app), ['click:left']);
  const a = app.sent('click')[0];
  assert.ok(Math.abs(a.x - 0.5) < 0.01 && Math.abs(a.y - 0.5) < 0.01);
  await app.run(100); await app.tap(199, 113);
  const b = app.sent('click')[1];
  assert.deepEqual([b.x, b.y], [a.x, a.y], 'the second tap lands on the same pixel');
  await app.run(1000); await app.tap(100, 100, 600);
  assert.equal(app.sent('click')[2].b, 'right');
  await app.touch('touchstart', [[100, 100]]); await app.run(10); await app.touch('touchstart', [[100, 100], [150, 100]]);
  await app.run(60); await app.touch('touchend');
  assert.equal(app.sent('click')[3].b, 'right');
  assert.equal(app.sent('click').length, 4);
  await app.tap(100, 500);
  assert.deepEqual([app.sent('click')[4].b, app.sent('click')[4].x], ['left', undefined], 'the trackpad clicks where the pointer is');
});

test('dragging on the picture and hold-then-slide on the trackpad press once and let go once', async () => {
  const app = await launch();
  await swipe(app, [[50, 50]], [[250, 150]], 300);
  assert.deepEqual(said(app), ['down:left', 'move', 'up:left']);
  const m = app.sent('move').at(-1);
  assert.ok(Math.abs(m.x - 250 / 390) < 0.01 && Math.abs(m.y - 150 / 219.4) < 0.01);
  const n = all(app).length;
  await app.touch('touchstart', [[100, 500]]); await app.run(450);
  assert.match(app.status, /Drag/);
  await slide(app, [[100, 500]], [[200, 500]], 200); await app.touch('touchend');
  assert.deepEqual(said(app, n), ['down:left', 'rel', 'up:left']);
});

// ------------------------------------------------------------ 64, 73, 76, 84: Left and Right
test('64: a tap on Left clicks before anything that comes after it', async () => {
  const app = await pad();
  await tapBtn(app, '#lcBtn');
  await swipe(app, [[100, 400]], [[200, 400]], 150);
  assert.deepEqual(said(app), ['click:left', 'rel']);
  let n = all(app).length;
  await app.run(500); await tapBtn(app, '#lcBtn'); await app.press('[data-k="enter"]');
  assert.deepEqual(said(app, n), ['click:left', 'key:enter']);
  n = all(app).length;
  await app.run(500); await tapBtn(app, '#lcBtn'); await tapBtn(app, '#rcBtn'); await app.run(500);
  assert.deepEqual(said(app, n), ['click:left', 'click:right']);
  const seqs = all(app).filter(m => m.s).map(m => m.s);
  assert.deepEqual(seqs, [...seqs].sort((a, b) => a - b), 'numbered in the order they are sent');
});

test('64: a double tap on Left still holds, the next tap lets go', async () => {
  const app = await pad();
  await tapBtn(app, '#lcBtn'); await app.run(100); await tapBtn(app, '#lcBtn'); await app.run(1000);
  assert.deepEqual(said(app), ['down:left']);
  assert.match(app.status, /Hold/);
  await tapBtn(app, '#lcBtn'); await app.run(1000);
  assert.deepEqual(said(app), ['down:left', 'up:left']);
});

test('64: leaving the page forgets a click that has not gone out', async () => {
  const app = await pad();
  await tapBtn(app, '#lcBtn'); await app.hide(); await app.run(1000); await app.show(); await app.run(1000);
  assert.deepEqual(said(app), []);
});

test('73: thumb on Left and a slide at the same moment: down first, then the moves', async () => {
  const app = await pad();
  await btn(app, '#lcBtn', 'pointerdown');
  await swipe(app, [[100, 400]], [[200, 400]], 150);
  assert.deepEqual(said(app), ['down:left', 'rel']);
  await btn(app, '#lcBtn', 'pointerup');
  assert.deepEqual(said(app), ['down:left', 'rel', 'up:left']);
});

test('76: a second finger brushing Left does not end the hold of the first', async () => {
  const app = await pad();
  await btn(app, '#lcBtn', 'pointerdown', 1); await app.run(300);
  await btn(app, '#lcBtn', 'pointerdown', 2); await app.run(50); await btn(app, '#lcBtn', 'pointerup', 2);
  assert.deepEqual(pressed(app), ['left']);
  await btn(app, '#lcBtn', 'pointerup', 1);
  assert.deepEqual(pressed(app), []);
  await btn(app, '#lcBtn', 'pointerdown', 3); await app.run(300);
  await btn(app, '#lcBtn', 'lostpointercapture', 3);   // the phone took the touch without a pointerup
  assert.deepEqual(pressed(app), []);
});

test('84: pressing Left stops a gliding scroll', async () => {
  const app = await pad();
  await flickScroll(app); await app.run(50);
  const n = app.sent('scroll').length;
  assert.ok(n > 5);
  await btn(app, '#lcBtn', 'pointerdown'); await app.run(500);
  assert.equal(app.sent('scroll').length, n);
});

// ------------------------------------------------------------ 69, 77, 78: touches that are no click
test('69: a tap that stops a gliding scroll does not click, the next one does', async () => {
  for (const two of [false, true]) {
    const app = await pad();
    await flickScroll(app); await app.run(50);
    await app.fire('#cv', 'pointerdown', { pointerId: 1, pointerType: 'touch', button: 0 });
    await app.touch('touchstart', [[100, 400]]);
    if (two) { await app.run(10); await app.touch('touchstart', [[100, 400], [150, 400]]); }
    await app.run(50); await app.touch('touchend');
    assert.equal(app.sent('click').length, 0);
    await app.run(300); await app.tap(100, 400);
    assert.equal(app.sent('click').length, 1);
  }
});

test('77: a tap or a mouse press that closes a sheet does not click; a drag still works', async () => {
  const app = await launch();
  await app.press('#keysBtn'); assert.equal(app.$('#keys').hidden, false);
  await app.tap(100, 100);
  assert.equal(app.$('#keys').hidden, true);
  assert.deepEqual(said(app), []);
  await app.press('#keysBtn');
  await app.fire('#cv', 'mousedown', { button: 0, clientX: 100, clientY: 100 }); await app.fire('window', 'mouseup', { button: 0 });
  assert.deepEqual(said(app), []);
  await app.run(500);
  await swipe(app, [[50, 50]], [[150, 100]], 200);
  assert.deepEqual(said(app), ['down:left', 'move', 'up:left']);
});

test('77/69: a finger that closes a sheet or stops a glide presses nothing, however long it rests or slides', async () => {
  const before = { sheet: app => app.press('#keysBtn'), glide: async app => { await flickScroll(app); await app.run(50); assert.ok(app.get('momentum')); } };
  for (const [what, start] of Object.entries(before)) for (const mode of ['direct', 'pad']) {
    const app = await launch({ storage: { mode } }), y = mode === 'pad' ? 400 : 100, presses = () => said(app).filter(s => /^(down|click)/.test(s));
    await start(app); await app.tap(100, y, 900);
    assert.deepEqual([presses(), app.get('sheet'), app.get('momentum')], [[], '', null], `${what}, ${mode}: rest`);
    await app.run(500); await start(app); await swipe(app, [[100, y]], [[200, y]], 300);
    assert.deepEqual(presses(), [], `${what}, ${mode}: slide`);
    await app.run(500); await start(app);
    await app.touch('touchstart', [[100, y]]); await app.run(700); await slide(app, [[100, y]], [[200, y]], 300); await app.touch('touchend');
    assert.deepEqual(presses(), [], `${what}, ${mode}: rest, then slide`);
    await app.run(500);   // and the next finger does what it always does
    await app.touch('touchstart', [[100, y]]); await app.run(mode === 'pad' ? 450 : 0); await slide(app, [[100, y]], [[200, y]], 300); await app.touch('touchend');
    assert.deepEqual(presses(), ['down:left'], `${what}, ${mode}: next one`);
  }
});

test('77: with Hold on, a slide that closes the Keys sheet does drag', async () => {
  const app = await launch();
  app.get("setHold('left', true)"); await app.press('#keysBtn');
  await swipe(app, [[50, 50]], [[150, 100]], 200);
  assert.deepEqual(said(app), ['down:left', 'move']);
});

test('78: before the first picture, nothing on the stage reaches the PC', async () => {
  const app = await launch({ pc: { auto: false } });
  assert.notEqual(app.veil, null);
  await app.tap(195, 110); await swipe(app, [[50, 50]], [[150, 100]], 200);
  await app.fire('#cv', 'mousedown', { button: 0, clientX: 100, clientY: 100 }); await app.fire('window', 'mouseup', { button: 0 });
  await app.fire('#cv', 'wheel', { deltaX: 0, deltaY: 50 });
  assert.deepEqual(said(app), []);
});

// ------------------------------------------------------------ 66, 110: slow slides, the start of a slide
test('66: a slow slide on the trackpad only moves the pointer', async () => {
  for (const speed of [8, 17, 30]) {   // CSS pixels a second
    const app = await pad();
    await swipe(app, [[100, 400]], [[100 + speed * 2, 400]], 2000);
    assert.deepEqual(said(app), ['rel'], `${speed} px/s`);
    assert.ok(total(app).x > 0);
  }
});

test('66: a wobbly tap still clicks, without moving the pointer; a resting finger still arms a drag', async () => {
  const app = await pad();
  await app.touch('touchstart', [[100, 400]]); await slide(app, [[100, 400]], [[105, 402]], 100); await app.touch('touchend');
  assert.deepEqual(said(app), ['click:left']);
  await app.touch('touchstart', [[100, 400]]); await slide(app, [[100, 400]], [[102, 400]], 100); await app.run(350);
  assert.match(app.status, /Drag/);
  await app.touch('touchcancel');
});

test('110: the pointer does not leap at the start of a slide', async () => {
  for (const [w, h] of [[1920, 1080], [2560, 1440]]) {
    const app = await pad({ pc: { meta: { w, h } } });
    await swipe(app, [[100, 400]], [[160, 400]], 1000);   // 60 px/s: an aiming finger
    const steps = app.sent('rel').map(m => m.dx);
    assert.ok(steps[0] <= 3, `first step ${steps[0]}`);
    assert.ok(Math.max(...steps) <= 4, `largest step ${Math.max(...steps)}`);
  }
});

test('110: the same for a drag', async () => {
  const app = await pad();
  await app.touch('touchstart', [[100, 400]]); await app.run(450);
  await slide(app, [[100, 400]], [[160, 400]], 1000); await app.touch('touchend');
  assert.ok(app.sent('rel')[0].dx <= 3);
  assert.deepEqual(pressed(app), []);
});

// ------------------------------------------------------------ pointer feel (addition 4)
test('speed: slow fingers move finely, quick ones go as far as before', async () => {
  const run = async (px, ms, opt) => { const app = await pad(opt); await swipe(app, [[60, 400]], [[60 + px, 400]], ms); return total(app).x / px; };
  const base = 1920 / 390 * 0.55;
  const slow = await run(60, 2000), quick = await run(300, 150);   // 30 and 2000 CSS pixels a second
  assert.ok(slow < 1 && slow > 0.5, `slow: ${slow} PC pixels per CSS pixel`);
  const before = base * (1 + 2 * 0.9);
  assert.ok(quick > before * 0.93 && quick < before * 1.05, `quick: ${quick}, before: ${before}`);
  assert.ok(Math.abs(await run(300, 150, { storage: { mode: 'pad', ptrSpeed: '0.5' } }) - quick / 2) < 0.1);
});

test('speed: the curve is smooth, always rising, and meets the old one at 400 CSS pixels a second', async () => {
  const app = await pad(), g = v => app.get(`gain(${v})`), old = v => 1920 / 390 * 0.55 * (1 + Math.min(v / 1000, 2.5) * 0.9);
  for (let v = 0; v < 3000; v += 10) { const d = g(v + 10) - g(v); assert.ok(d >= -1e-9 && d < 0.13, `at ${v}: ${d}`); }
  for (const v of [400, 700, 1500, 2500, 5000]) assert.ok(Math.abs(g(v) - old(v)) < 1e-9);
});

test('fractions of a pixel are kept, also from one slide to the next', async () => {
  const app = await pad();
  await app.touch('touchstart', [[100, 400]]);
  await slide(app, [[100, 400]], [[130, 400]], 1500); await app.run(100);
  const k = app.get('gain(20)');
  assert.ok(k < 1, 'less than a PC pixel per CSS pixel');
  assert.ok(Math.abs(total(app).x - 26 * k) < 1.5, `${total(app).x} for ${26 * k}`);
  assert.ok(app.sent('rel').every(m => Number.isInteger(m.dx) && Number.isInteger(m.dy)));
  assert.ok(Math.abs(app.get('accX')) < 1);
  await app.touch('touchend');
  const left = app.get('accX');
  await app.tap(100, 400);
  assert.equal(app.get('accX'), left);
});

test('lift-off: the last roll of the fingertip does not move the pointer', async () => {
  const app = await pad();
  await app.touch('touchstart', [[100, 400]]); await slide(app, [[100, 400]], [[180, 400]], 400); await app.run(300);
  const at = total(app);
  await slide(app, [[180, 400]], [[180, 402.5]], 32); await app.touch('touchend'); await app.run(300);
  assert.deepEqual(total(app), at);
});

test('lift-off: a slow slide is late by a moment only, and nothing of it is lost if the finger stays', async () => {
  const app = await pad();
  await app.touch('touchstart', [[100, 400]]); await slide(app, [[100, 400]], [[180, 400]], 400); await app.run(300);
  const at = total(app).x;
  await slide(app, [[180, 400]], [[186, 400]], 96); await app.run(60);
  assert.ok(total(app).x - at >= 5, `${total(app).x - at}`);
  await app.touch('touchend');
});

test('lift-off: a drag on the picture drops where it was aimed', async () => {
  const app = await launch();
  await app.touch('touchstart', [[50, 50]]); await slide(app, [[50, 50]], [[250, 150]], 400); await app.run(300);
  const aimed = app.sent('move').at(-1);
  assert.ok(Math.abs(aimed.x - 250 / 390) < 1e-6, 'the last bit has arrived');
  await slide(app, [[250, 150]], [[251, 152]], 32); await app.touch('touchend'); await app.run(300);
  assert.deepEqual(app.sent('move').at(-1), aimed);
  assert.deepEqual(pressed(app), []);
});

test('zoomed in, a drag held at the edge takes the view along until the end of the screen', async () => {
  const app = await launch();
  await zoomIn(app);
  await app.touch('touchstart', [[195, 200]]); await slide(app, [[195, 200]], [[380, 200]], 300);
  const x = app.sent('move').at(-1).x;
  await app.run(500);
  assert.ok(app.sent('move').at(-1).x > x + 0.1, 'the drag goes on although the finger is still');
  await app.run(3000);
  const last = app.sent('move').at(-1).x, n = app.sent('move').length;
  assert.ok(last > 0.97);
  await app.run(500);
  assert.equal(app.sent('move').length, n, 'and stops at the end');
  await app.touch('touchend');
  assert.deepEqual(pressed(app), []);
});

test('edge panning: not without zoom, not with Lock view, not for a finger that came down at the edge, not after the end', async () => {
  const app = await launch();
  await app.touch('touchstart', [[195, 100]]); await slide(app, [[195, 100]], [[385, 100]], 300); await app.run(100);
  let n = app.sent('move').length; await app.run(500);
  assert.equal(app.sent('move').length, n);
  await app.touch('touchend');
  await zoomIn(app);
  const pan = () => app.get('panX');
  let was = pan();
  await app.touch('touchstart', [[380, 200]]); await slide(app, [[380, 200]], [[380, 240]], 300); await app.run(500); await app.touch('touchend');
  assert.equal(pan(), was);
  app.get('setLockView(true)');
  await app.touch('touchstart', [[195, 200]]); await slide(app, [[195, 200]], [[385, 200]], 300); await app.run(500); await app.touch('touchend');
  assert.equal(pan(), was);
  app.get('setLockView(false)');
  await app.touch('touchstart', [[195, 200]]); await slide(app, [[195, 200]], [[385, 200]], 300); await app.run(50);
  assert.notEqual(pan(), was);
  await app.touch('touchcancel'); was = pan(); n = app.sent('move').length;
  await app.run(500);
  assert.equal(pan(), was); assert.equal(app.sent('move').length, n);
});

test('settings: scroll speed and direction, Lock view; all are kept and nonsense is ignored', async () => {
  const scrolled = async opt => {
    const app = await launch({ storage: opt });
    await swipe(app, [[100, 400], [160, 400]], [[100, 500], [160, 500]], 1000);
    return app.sent('scroll').reduce((a, m) => a + m.dy, 0);
  };
  const usual = await scrolled({});
  assert.ok(usual > 300 && usual <= 400, `${usual}`);
  assert.ok(Math.abs(await scrolled({ scrollSpeed: '2' }) - 2 * usual) < 4);
  assert.equal(await scrolled({ scrollDir: 'reverse' }), -usual);
  assert.equal(await scrolled({ scrollSpeed: 'x', scrollDir: 'up', ptrSpeed: '-3' }), usual);
  const app = await launch();
  app.get('setPtrSpeed(1.5); setScrollSpeed(99); setScrollDir("reverse"); setLockView(true)');
  assert.deepEqual(['ptrSpeed', 'scrollSpeed', 'scrollDir', 'lockView'].map(k => app.storage.get(k)), ['1.5', '4', 'reverse', '1']);
});

test('Lock view: two fingers scroll, zoomed in too, and never zoom', async () => {
  const app = await launch({ storage: { lockView: '1' } });
  await zoomIn(app);
  const view = () => app.get('[zoom, panX, panY].join()'), was = view();
  await swipe(app, [[100, 200], [160, 200]], [[100, 300], [160, 300]], 300);
  assert.ok(app.sent('scroll').length > 3);
  await app.run(2000);
  const n = app.sent('scroll').length;
  await swipe(app, [[150, 200], [200, 200]], [[90, 200], [260, 200]], 200);
  assert.equal(view(), was);
  assert.equal(app.sent('click').length, 0, 'a pinch that does nothing is no right-click');
  assert.ok(app.sent('scroll').length - n < 3);
});

test('the scroll strip: one thumb scrolls and flicks; taps and holds there do nothing', async () => {
  const app = await launch(), strip = app.$('#scrollStrip');
  assert.equal(strip.shown, true);
  assert.equal(strip.style.top, '219px');
  await app.tap(380, 400); await app.tap(380, 400, 600);
  assert.deepEqual(said(app), []);
  await app.touch('touchstart', [[380, 500]]); await slide(app, [[380, 500]], [[380, 400]], 100);
  assert.deepEqual(said(app), ['scroll']);
  assert.ok(app.sent('scroll')[0].dy < 0 && app.sent('scroll')[0].dy > -80, 'no jump at the start');
  assert.ok(app.sent('scroll').every(m => m.dx === 0));
  const n = app.sent('scroll').length;
  await app.touch('touchend'); await app.run(300);
  assert.ok(app.sent('scroll').length > n + 5, 'it glides on');
});

test('the scroll strip: a sideways slide and two fingers work as on the rest of the trackpad; no strip sideways or zoomed in', async () => {
  const app = await launch();
  await swipe(app, [[380, 400]], [[280, 405]], 300);
  assert.deepEqual(said(app), ['rel']);
  await app.touch('touchstart', [[380, 400]]); await app.touch('touchstart', [[380, 400], [330, 400]]); await app.run(60); await app.touch('touchend');
  assert.equal(app.sent('click').at(-1).b, 'right');
  await app.touch('touchstart', [[380, 500]]); await slide(app, [[380, 500]], [[380, 400]], 100); await app.touch('touchcancel');
  const n = app.sent('scroll').length; await app.run(300);
  assert.equal(app.sent('scroll').length, n, 'taken away by the phone: no glide');
  await zoomIn(app);
  assert.equal(app.$('#scrollStrip').hidden, true);
  app.get('zoom = 1; refresh()'); await app.run(50);
  assert.equal(app.$('#scrollStrip').hidden, false);
  await app.turn(600, 844); await app.turn(844, 390); await app.run(400);
  assert.equal(app.$('#scrollStrip').hidden, true);
});

// ------------------------------------------------------------ 67, 72, 74, 75: a held button
test('72: with Hold on, a finger resting on the picture sends no right-click and can still slide', async () => {
  const app = await launch();
  app.$('#holdBtn').click();
  await app.touch('touchstart', [[100, 100]]); await app.run(700); await slide(app, [[100, 100]], [[200, 100]], 200); await app.touch('touchend');
  assert.deepEqual(said(app), ['down:left', 'move']);
  await app.touch('touchstart', [[100, 100]]); await app.touch('touchstart', [[100, 100], [150, 100]]); await app.run(50); await app.touch('touchend');
  assert.equal(app.sent('click').length, 0, 'nor does a two-finger tap');
  app.$('#holdBtn').click();
  assert.deepEqual(pressed(app), []);
});

test('67: with Right held, no gesture presses the left button', async () => {
  const app = await launch();
  await tapBtn(app, '#rcBtn'); await app.run(50); await tapBtn(app, '#rcBtn');
  assert.deepEqual(said(app), ['down:right']);
  await swipe(app, [[50, 50]], [[150, 100]], 200);
  await app.run(600); await app.tap(100, 100);
  await app.tap(100, 400);
  await app.touch('touchstart', [[100, 400]]); await app.run(500); await slide(app, [[100, 400]], [[200, 400]], 200); await app.touch('touchend');
  await app.touch('touchstart', [[100, 100]]); await app.run(700); await app.touch('touchend');
  assert.deepEqual(said(app).filter(x => /:/.test(x)), ['down:right']);
  assert.ok(app.sent('rel').length && app.sent('move').length);
});

test('75: a drag and Left held together: the button stays down until both have let go, in either order', async () => {
  for (const mode of ['pad', 'direct']) for (const fingerFirst of [true, false]) {
    const app = await launch({ storage: { mode } }), y = mode === 'pad' ? 400 : 100;
    await app.touch('touchstart', [[100, y]]); if (mode === 'pad') await app.run(450);
    await slide(app, [[100, y]], [[200, y]], 200);
    assert.deepEqual(pressed(app), ['left']);
    await btn(app, '#lcBtn', 'pointerdown'); await app.run(300);
    if (fingerFirst) await app.touch('touchend'); else await btn(app, '#lcBtn', 'pointerup');
    assert.deepEqual(pressed(app), ['left']);
    if (fingerFirst) await btn(app, '#lcBtn', 'pointerup'); else await app.touch('touchend');
    assert.deepEqual(pressed(app), []);
    assert.equal(app.sent('down').length, 1); assert.equal(app.sent('up').length, 1);
  }
});

test('a tap on Left in the middle of a drag does not drop what is dragged', async () => {
  const app = await pad();
  await app.touch('touchstart', [[100, 400]]); await app.run(450); await slide(app, [[100, 400]], [[200, 400]], 200);
  await tapBtn(app, '#lcBtn'); await app.run(100); await slide(app, [[200, 400]], [[250, 400]], 400);
  assert.deepEqual(pressed(app), ['left']);
  await app.touch('touchend');
  assert.deepEqual(pressed(app), []);
});

test('74: Keys > Right or Double on a held button lets go of it, and the page knows', async () => {
  const app = await launch();
  await tapBtn(app, '#rcBtn'); await app.run(50); await tapBtn(app, '#rcBtn');
  app.$('[data-click="right"]').click();
  assert.deepEqual(said(app), ['down:right', 'up:right']);
  assert.equal(app.get('heldRight'), false);
  app.$('#holdBtn').click(); app.$('[data-click="double"]').click();
  assert.deepEqual(said(app), ['down:right', 'up:right', 'down:left', 'up:left']);
  app.$('[data-click="double"]').click(); app.$('[data-click="right"]').click();
  assert.deepEqual(app.sent('click').map(m => m.b), ['left', 'left', 'right']);
});

// ------------------------------------------------------------ 71, 82: the press on the picture waits a moment
test('71: two fingers landing slightly apart scroll without pressing', async () => {
  const app = await launch();
  await app.touch('touchstart', [[100, 150]]); await app.run(12); await app.touch('touchmove', [[100, 138]]); await app.run(10);
  await app.touch('touchstart', [[100, 138], [160, 140]]); await slide(app, [[100, 138], [160, 140]], [[100, 60], [160, 62]], 80);
  await app.touch('touchend');
  assert.deepEqual(said(app).filter(x => /:/.test(x)), []);
  assert.ok(app.sent('scroll').length);
});

test('71: a quick swipe and a finger that moves and then rests both drag', async () => {
  const app = await launch();
  await swipe(app, [[100, 100]], [[160, 100]], 48);
  assert.deepEqual(said(app), ['down:left', 'move', 'up:left']);
  assert.ok(Math.abs(app.sent('down')[0].x - 100 / 390) < 1e-6 && Math.abs(app.sent('move').at(-1).x - 160 / 390) < 1e-6);
  await app.touch('touchstart', [[100, 100]]); await app.run(16); await app.touch('touchmove', [[130, 100]]);
  await app.run(1000);
  assert.deepEqual(pressed(app), ['left']);
  assert.equal(app.sent('click').length, 0, 'and it is no long press');
  assert.ok(Math.abs(app.sent('move').at(-1).x - 130 / 390) < 1e-6);
  await app.touch('touchend');
});

test("82: a swipe from the phone's bottom edge that the phone takes away presses nothing", async () => {
  const app = await launch();
  await app.turn(844, 390); app.$('#hideBtn').click(); await app.run(400);
  await app.touch('touchstart', [[400, 380]]); await slide(app, [[400, 380]], [[400, 300]], 100); await app.touch('touchcancel');
  assert.deepEqual(said(app), []);
  await swipe(app, [[400, 380]], [[400, 300]], 400);
  assert.deepEqual(said(app), ['down:left', 'move', 'up:left'], 'a drag from there still works');
});

// ------------------------------------------------------------ 32, 65, 80: two fingers
test('65/80: a pinch zooms from where it is, whichever finger does the work, and never scrolls', async () => {
  for (const to of [[[100, 100], [270, 100]], [[90, 100], [210, 100]], [[80, 100], [210, 100]], [[40, 100], [210, 100]]]) {
    const app = await launch();
    let step = 1, was = 1;
    await app.touch('touchstart', [[100, 100], [150, 100]]);
    for (let i = 1; i <= 30; i++) {
      await app.run(16);
      await app.touch('touchmove', [[100, 100], [150, 100]].map(([x, y], f) => [x + (to[f][0] - x) * i / 30, y]));
      const z = app.get('zoom'); step = Math.max(step, z / was); was = z;
    }
    await app.touch('touchend');
    assert.ok(was > 1.15, `zoom ${was}`);
    assert.ok(step < 1.13, `largest step ${step}`);
    assert.deepEqual(said(app), []);
  }
});

test('65: side by side fingers scroll, and pinching in with nothing to zoom out of does nothing', async () => {
  const app = await launch();
  await swipe(app, [[100, 100], [160, 105]], [[104, 190], [158, 200]], 200);
  assert.equal(app.get('zoom'), 1);
  assert.ok(app.sent('scroll').length > 5);
  await app.run(2000);
  const n = all(app).length;
  await swipe(app, [[100, 100], [250, 100]], [[150, 100], [200, 100]], 200);
  assert.equal(all(app).length, n, 'no right-click either');
});

test('80: a two-finger pan of a zoomed picture starts without a jump', async () => {
  const app = await launch();
  await zoomIn(app);
  await app.touch('touchstart', [[150, 200], [200, 200]]);
  let was = app.get('panX'), step = 0;
  for (let i = 1; i <= 20; i++) {
    await app.run(16); await app.touch('touchmove', [[150 + i * 3, 200], [200 + i * 3, 200]]);
    const x = app.get('panX'); step = Math.max(step, Math.abs(x - was)); was = x;
  }
  assert.ok(step > 2 && step < 3.5, `${step}`);
  await app.touch('touchend');
});

test('32: in Tap mode two fingers scroll what is under them; not in Trackpad mode, beside the picture or with a button held', async () => {
  const app = await launch();
  await swipe(app, [[270, 100], [330, 100]], [[270, 180], [330, 180]], 300);
  assert.deepEqual(said(app), ['move', 'scroll']);
  assert.equal(app.sent('move').length, 1);
  assert.ok(Math.abs(app.sent('move')[0].x - 300 / 390) < 1e-6);
  let n = all(app).length;
  await app.run(2000); await swipe(app, [[100, 400], [160, 400]], [[100, 480], [160, 480]], 1000);
  assert.deepEqual(said(app, n), ['scroll']);
  app.$('#holdBtn').click(); n = all(app).length;
  await swipe(app, [[270, 100], [330, 100]], [[270, 180], [330, 180]], 1000);
  assert.deepEqual(said(app, n), ['scroll']);
  const p = await pad();
  await swipe(p, [[270, 100], [330, 100]], [[270, 180], [330, 180]], 300);
  assert.deepEqual(said(p), ['scroll']);
});

// ------------------------------------------------------------ 109, 79: the zoomed view
test('the PC hears how wide its screen is shown: upright, zoomed and turned', async () => {
  const app = await launch(), seen = () => app.sent('seen').map(m => m.w), wide = () => Math.ceil(app.get('geom().pw') * 3);
  assert.deepEqual(seen(), [1170], 'said once, at the start');
  await app.run(400); assert.equal(seen().length, 1);
  await zoomIn(app, 1.4, -1); await app.run(300); assert.equal(seen().at(-1), wide()); assert.ok(wide() > 1170);
  const n = seen().length; await app.turn(844, 390); await app.run(600);
  assert.ok(seen().length > n, 'turned: said again'); assert.equal(seen().at(-1), wide()); assert.ok(wide() > 1280, 'on its side the screen is shown wider');
});
test('zooming out upright: the PC hears the narrow width before it is asked for the whole screen, and never a zoomed one', async () => {
  const app = await launch(), told = n => app.sent().filter(m => m.t === 'seen' || m.t === 'view').slice(n);
  const near = m => m.t === 'view' && m.w < 1;
  await zoomIn(app, 3, -1);
  assert.deepEqual(told(0).filter(m => m.t === 'seen').map(m => m.w), [1170], 'zoomed in close the picture is as wide as it gets, whatever is said: nothing new');
  assert.ok(near(told(0).at(-1)));
  for (const way of ['fit', 'pinch']) {
    const n = told(0).length;
    if (way === 'fit') app.$('#fitBtn').click();
    else for (const z of [2.6, 2, 1.5, 1.2, 1]) { app.get(`zoom = ${z}; refresh()`); await app.run(30); }
    await app.run(400);
    const now = told(n);
    assert.ok(now.some(m => m.t === 'view' && m.w === 1), way);
    assert.ok(now.every(m => m.t !== 'seen' || m.w <= 1170), `${way}: ${JSON.stringify(now)}`);
    await zoomIn(app, 3, -1);
  }
  await zoomIn(app, 1.5, -1);
  const last = told(0);
  assert.ok(last.findLast(m => m.t === 'seen').w > 1280, 'a little zoomed in the whole screen is shown wider');
});
test('109: moving around zoomed in moves the sharp part along instead of asking for the whole screen', async () => {
  const app = await launch();
  await zoomIn(app, 4, -1);
  const first = app.sent('view').at(-1), n = app.sent('view').length;
  assert.ok(first.w < 1);
  await app.touch('touchstart', [[300, 200], [350, 200]]);
  for (let i = 1; i <= 100; i++) {
    await app.run(16); await app.touch('touchmove', [[300 - i * 5, 200], [350 - i * 5, 200]]);
    const v = app.get('visibleRect()'), s = app.sent('view').at(-1);
    assert.ok(v.x0 >= s.x - 0.02 && v.x1 <= s.x + s.w + 0.02, `step ${i}: the view has left what was asked for`);
  }
  await app.touch('touchend'); await app.run(400);
  const views = app.sent('view').slice(n);
  assert.ok(views.length > 2 && views.every(v => v.w === first.w && v.h === first.h), 'always the same size');
  for (let i = 1; i < views.length; i++) assert.ok(views[i].at - views[i - 1].at >= 60, 'not too often');
  const v = app.get('visibleRect()'), s = views.at(-1);
  assert.ok(Math.abs((v.x0 + v.x1) / 2 - (s.x + s.w / 2)) < 0.01, 'and centred in the end');
});

test('79: turning the phone keeps the middle of the zoomed view, there and back', async () => {
  const app = await launch();
  const middle = () => app.get('(v => (v.x0 + v.x1) / 2)(visibleRect())');
  await zoomIn(app, 3, -0.03);
  const was = middle();
  for (const [w, h] of [[844, 844], [844, 390], [390, 390], [390, 844]]) {   // the new width first, the height a moment later
    await app.turn(w, h); await app.run(50);
    assert.ok(Math.abs(middle() - was) < 0.03, `${w} x ${h}: ${middle()} instead of ${was}`);
  }
});

// ------------------------------------------------------------ 28/68, 81, 83: nothing stays pressed
test('28/68: Hold cannot be switched on without a connection, and a new one starts with nothing held', async () => {
  const app = await launch();
  app.pc.up = false; app.ws.end(1006); await app.run(100);
  app.$('#holdBtn').click();
  assert.equal(app.get('held'), false);
  await tapBtn(app, '#lcBtn'); await app.run(50); await tapBtn(app, '#lcBtn');
  assert.equal(app.get('held'), false);
  await btn(app, '#lcBtn', 'pointerdown'); await app.run(400); await btn(app, '#lcBtn', 'pointerup');
  app.get('held = true');   // however it came about
  app.pc.up = true; await app.run(8000);
  assert.equal(app.get('held'), false);
  await app.tap(100, 100);
  assert.deepEqual(said(app), ['click:left']);
});

test('81: a drag cut off by a lost connection or let go of by the PC does not go on as something else', async () => {
  for (const mode of ['pad', 'direct']) for (const how of ['lost', 'released', 'left', 'swap']) {
    const app = await launch({ storage: { mode } }), y = mode === 'pad' ? 400 : 100;
    await app.touch('touchstart', [[100, y]]); if (mode === 'pad') await app.run(450);
    await slide(app, [[100, y]], [[200, y]], 200);
    assert.deepEqual(pressed(app), ['left']);
    await app.run(20);
    const n = all(app).length;
    if (how === 'lost') { app.ws.end(1006); await app.run(3000); assert.equal(app.all('/ws').length, 2); }
    else if (how === 'swap') { app.get('connect()'); await app.run(500); }
    else { app.ws.recv({ t: 'released', ...(how === 'left' ? { b: 'left' } : {}) }); assert.match(app.status, /let go/i); }
    assert.doesNotMatch(app.status, /Drag/);
    await slide(app, [[200, y]], [[250, y]], 200); await app.touch('touchend');
    const rest = all(app).slice(/lost|swap/.test(how) ? 0 : n);
    assert.deepEqual(rest, [], `${mode}, ${how}`);
  }
});

test('81: the same for a computer mouse', async () => {
  const app = await launch();
  await app.fire('#cv', 'mousedown', { button: 0, clientX: 100, clientY: 100 });
  app.ws.end(1006); await app.run(3000);
  await app.fire('#cv', 'mousemove', { clientX: 150, clientY: 100 }); await app.fire('window', 'mouseup', { button: 0 }); await app.run(50);
  assert.deepEqual(said(app), []);
});

test('83: turning the phone sideways in Tap mode lets go of Right, which has no button there', async () => {
  const app = await launch();
  await tapBtn(app, '#rcBtn'); await app.run(50); await tapBtn(app, '#rcBtn');
  await app.turn(844, 390); await app.run(400);
  assert.deepEqual(pressed(app), []);
  assert.equal(app.get('heldRight'), false);
  const p = await pad();
  await tapBtn(p, '#rcBtn'); await p.run(50); await tapBtn(p, '#rcBtn');
  await p.turn(844, 390); await p.run(400);
  assert.deepEqual(pressed(p), ['right'], 'in Trackpad mode the button is still there, and so is the hold');
});

test('every gesture lets go when the phone takes the touch, turns, opens a sheet, leaves the page or loses the focus', async () => {
  const ways = {
    cancel: app => app.touch('touchcancel'), turn: app => app.turn(844, 390), sheet: app => app.press('#keysBtn'), hide: app => app.hide(), blur: app => app.fire('window', 'blur'),
  };
  for (const [name, way] of Object.entries(ways)) for (const mode of ['pad', 'direct']) for (const thumb of [false, true]) {
    if (thumb && name === 'sheet') continue;   // that finger is on the button, not on the stage: it lets go when it lifts
    const app = await launch({ storage: { mode } }), y = mode === 'pad' ? 400 : 100, what = `${name}, ${mode}, thumb: ${thumb}`;
    if (thumb) { await btn(app, '#lcBtn', 'pointerdown'); await app.run(300); }
    await app.touch('touchstart', [[100, y]]); if (mode === 'pad') await app.run(450);
    await slide(app, [[100, y]], [[200, y]], 200);
    assert.deepEqual(pressed(app), ['left'], what);
    await way(app); await app.run(400);
    if (thumb && (name === 'cancel' || (name === 'turn' && mode === 'pad'))) await btn(app, '#lcBtn', 'pointerup');
    assert.deepEqual(pressed(app), [], what);
    const n = all(app).length;
    if (name !== 'cancel') { await slide(app, [[200, y]], [[250, y]], 200); await app.touch('touchend'); await app.run(400); }
    assert.deepEqual(all(app).slice(n), [], `${what}: the finger that is left does nothing`);
  }
});

test('the same for a finger that has not pressed anything yet', async () => {
  for (const way of [a => a.touch('touchcancel'), a => a.turn(844, 390), async a => a.$('#keysBtn').click(), a => a.hide(), a => a.fire('window', 'blur')]) {
    const app = await launch();
    await app.touch('touchstart', [[100, 100]]); await app.run(16); await app.touch('touchmove', [[120, 100]]);   // waiting to press
    await way(app); await app.run(1000); await app.touch('touchend'); await app.run(500);
    assert.deepEqual(said(app), []);
  }
});

// ------------------------------------------------------------ 85
test('85: a page zoomed in a Safari tab is not taken for an open keyboard; its pinch is blocked while the PC is shown', async () => {
  const app = await launch({ standalone: false });
  Object.assign(app.globals.visualViewport, { scale: 1.5, width: 260, height: 563 });
  await app.fire('window', 'resize');
  assert.equal(app.$('html').classList.contains('kbUp'), false);
  assert.equal((await app.fire('#dock', 'gesturestart')).defaultPrevented, true);
  const out = await launch({ signedIn: false });
  assert.equal((await out.fire('#login', 'gesturestart')).defaultPrevented, false);
});

test('the Fit button: only while zoomed in, one tap brings the whole screen back and clicks nothing', async () => {
  const app = await launch(); assert.equal(app.$('#fitView').hidden, true);
  await zoomIn(app, 3, 1, 1); assert.equal(app.$('#fitView').hidden, false); assert.ok(app.$('html').classList.contains('zoomed'));
  const n = all(app).length; await app.press('#fitView'); await app.run(600);
  assert.deepEqual([...app.get('[zoom, panX, panY]')], [1, 0, 0]); assert.equal(app.$('#fitView').hidden, true); assert.ok(!app.$('html').classList.contains('zoomed'));
  assert.deepEqual(all(app).slice(n).filter(m => /click|down|move|scroll/.test(m.t)), []);
  await zoomIn(app, 2); await app.press('#moreBtn'); await app.press('#fitBtn'); await app.run(600); assert.equal(app.$('#fitView').hidden, true, 'the one in Settings too');
});

// ------------------------------------------------------------ Touch: one switch for what a finger on the picture does
test('Touch is a switch with one name; each press says what it does now, and Settings shows the same', async () => {
  const app = await launch(), b = app.$('#modeBtn'), name = () => b.querySelector('span').textContent;
  const lit = () => [b.classList.contains('on'), b.getAttribute('aria-pressed')], row = () => app.document.querySelectorAll('#touchSeg button').filter(x => x.classList.contains('on')).map(x => x.textContent);
  assert.equal(name(), 'Touch'); assert.deepEqual(lit(), [true, 'true'], 'as before, a new phone clicks where it touches'); assert.deepEqual(row(), ['Clicks there']);
  await app.press('#modeBtn'); await app.run(20);
  assert.equal(name(), 'Touch'); assert.deepEqual(lit(), [false, 'false']); assert.equal(app.status, 'The picture is a trackpad now'); assert.deepEqual(row(), ['Moves the pointer']); assert.equal(app.storage.get('mode'), 'pad');
  await app.press('#modeBtn'); await app.run(20); assert.equal(app.status, 'Touch the picture to click there'); assert.equal(app.storage.get('mode'), 'direct');
  await app.press('#moreBtn'); await app.press('#touchSeg [data-touch="pad"]'); await app.run(20);
  assert.equal(app.get('mode'), 'pad'); assert.deepEqual(lit(), [false, 'false']); assert.equal(app.storage.get('mode'), 'pad');
  assert.equal((await launch({ storage: { mode: 'pad' } })).get('mode'), 'pad', 'what was chosen before the update stays');
});
