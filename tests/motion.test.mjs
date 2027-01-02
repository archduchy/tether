// The look and the motion (static/motion.js, app.css): what opens and closes, that the page never waits for it, that it
// leaves nothing behind, and the settings that came with it. motion.js runs here for real, on an animation that keeps time.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { launch as plain, STATIC } from './harness.mjs';

const read = f => fs.readFileSync(path.join(STATIC, f), 'utf8');
const runs = new Map();   // app -> the animations that are running
// app.js with motion.js in front, as index.html loads them
async function launch(opt = {}) {
  const app = await plain({ ...opt, src: read('motion.js') + '\n' + read('app.js'), before: a => {
    const live = new Set(), all = [];
    runs.set(a, { live, all });
    const proto = Object.getPrototypeOf(a.document.createElement('i')), was = proto.animate;
    proto.animate = function (frames, o) {
      if (this.app !== a) return was.call(this, frames, o);
      const at = a.clock.now, run = { el: this, frames, ...o, onfinish: null };
      run.cancel = () => { live.delete(run); a.clock.drop(timer); };
      run.effect = { getComputedTiming: () => ({ progress: Math.min(1, (a.clock.now - at) / o.duration) }) };
      const timer = a.clock.add(() => run.onfinish && run.onfinish(), o.duration);
      live.add(run); all.push(run);
      return run;
    };
    if (opt.reduced) a.prefers = { 'prefers-reduced-motion:reduce': true };
    if (opt.before) opt.before(a);
  } });
  return app;
}
const of = (app, id) => [...runs.get(app).live].filter(r => r.el.id === id);
const count = app => runs.get(app).live.size;
const made = app => runs.get(app).all.length;
// Nothing that motion.js puts on an element may be left once it stands still
function clean(app, what = '') {
  assert.equal(count(app), 0, what + ': nothing runs');
  assert.equal(app.get('Motion.running()'), 0, what + ': nothing is remembered');
  for (const id of ['keys', 'more', 'help', 'install', 'dock', 'strip', 'clicks', 'showBar', 'veil', 'statusPill', 'toast', 'lockMark', 'fitView']) {
    const n = app.$('#' + id);
    assert.ok(!n.classList.contains('m-closing') && !n.inert, `${what}: ${id} takes touches again`);
    assert.equal(n.style.right + n.style.bottom, '', `${what}: ${id} is not pinned`);
    assert.equal(n.style.clipPath + n.style.opacity + n.style.transform, '', `${what}: ${id} has no leftovers`);
    assert.equal(n.hidden, !app.get(`Motion.isOn($('${id}'))`), `${what}: ${id} is what it says`);
  }
}

test('signing in: connected at once, the card closes over the picture and is gone after it', async () => {
  const app = await launch({ signedIn: false, connect: false, storage: { stats: '1' } });
  await app.run(1000);
  assert.ok(app.onLogin); assert.equal(count(app), 0);
  await app.type('#pin', '12345678'); await app.press('#loginBtn'); await app.run(10);
  assert.ok(!app.$('#view').hidden); assert.equal(app.all('/ws').length, 1, 'the connection does not wait for the card');
  assert.ok(app.$('#login').classList.contains('m-top'), 'the card takes no touches any more');
  await app.run(1500);
  assert.ok(app.$('#login').hidden); assert.ok(!app.$('#login').classList.contains('m-top'));
  assert.equal(app.veil, null); clean(app, 'signed in');
  app.get("showLogin('Signed out.')");
  assert.ok(app.onLogin && app.$('#view').hidden, 'the picture is covered at once');
  assert.ok(!app.$('.signin').hidden); assert.ok(!app.$('#veil').hidden);
  await app.run(1000); assert.equal(count(app), 0);
});

test('signing out while the sign-in card is still closing leaves a sign-in page that works', async () => {
  const app = await launch({ signedIn: false, connect: false });
  await app.run(1000);
  await app.type('#pin', '12345678'); await app.press('#loginBtn'); await app.run(60);
  app.get("showLogin('Signed out.')"); await app.run(1000);
  assert.ok(app.onLogin); assert.ok(!app.$('#login').classList.contains('m-top'));
  const card = app.$('.signin');
  assert.ok(!card.hidden && !card.inert && !card.classList.contains('m-closing'));
  assert.equal(count(app), 0);
});

test('a sheet opens and closes, and leaves nothing behind however it is interrupted', async () => {
  const app = await launch();
  await app.run(1000); clean(app, 'start');
  await app.press('#keysBtn');
  assert.ok(!app.$('#keys').hidden); assert.equal(of(app, 'keys').length, 1);
  await app.run(600); clean(app, 'open');
  await app.press('#keys [data-close]');
  assert.equal(app.get('sheet'), '', 'closed for the page at once');
  assert.ok(app.$('#keys').inert && app.$('#keys').classList.contains('m-closing'), 'and for fingers');
  await app.run(600); assert.ok(app.$('#keys').hidden); clean(app, 'closed');
  for (const gap of [0, 30, 120, 200, 260]) {   // faster than it can move
    for (const id of ['keysBtn', 'keysBtn', 'moreBtn', 'keysBtn', 'moreBtn', 'moreBtn', 'moreBtn']) { app.$('#' + id).click(); await app.run(gap); }
    assert.ok([...runs.get(app).live].every(r => of(app, r.el.id).length <= 1 || !r.el.id), 'one run an element');
    await app.run(1000);
    assert.equal(app.get('sheet'), 'more');
    assert.deepEqual(['keys', 'more', 'help'].map(id => app.$('#' + id).hidden), [true, false, true], `gap ${gap}`);
    clean(app, 'gap ' + gap);
    app.$('#moreBtn').click(); await app.run(1000); clean(app, 'gap closed ' + gap);
  }
});

test('a reversed sheet starts from where it is', async () => {
  const app = await launch(); await app.run(1000);
  app.rects.keys = { x: 8, y: 400, w: 374, h: 380 }; app.rects.keysBtn = { x: 140, y: 790, w: 70, h: 46 };
  app.$('#keysBtn').click(); await app.run(160);
  const top = r => parseFloat(/inset\(([-\d.]+)px/.exec(r.frames[0].clipPath)[1]);
  const start = top(of(app, 'keys')[0]);
  app.$('#keysBtn').click();
  const back = top(of(app, 'keys')[0]);
  assert.ok(back > 0 && back < start, `${back} lies between open (0) and ${start}`);
  await app.run(1000); clean(app);
});

test('turning the phone, hiding the page and a missed end all put everything at rest', async () => {
  const app = await launch(); await app.run(1000);
  await app.press('#moreBtn'); assert.ok(count(app) > 0);
  await app.turn(844, 390); clean(app, 'turned');
  await app.run(1000); await app.press('#modeBtn'); await app.run(1000);
  app.$('#moreBtn').click(); app.$('#hideBtn').click(); await app.turn(390, 844); clean(app, 'turned while closing');
  assert.ok(app.$('#dock').hidden && !app.$('#showBar').hidden);
  await app.press('#showBar'); await app.run(1000);
  app.$('#moreBtn').click(); await app.run(20); await app.hide(); clean(app, 'hidden');
  await app.show(); await app.run(1000);
  // Safari sometimes never says that an animation ended
  app.$('#moreBtn').click();
  for (const r of runs.get(app).live) Object.defineProperty(r, 'onfinish', { value: null });
  await app.run(1000); clean(app, 'watchdog'); assert.ok(app.$('#more').hidden);
});

test('no input waits: a key goes out while things move, and a touch on a half open sheet reaches nothing', async () => {
  const app = await launch(); await app.run(1000);
  app.$('#keysBtn').click(); assert.ok(count(app) > 0);
  await app.press('[data-k="esc"]', 0);
  assert.deepEqual(app.sent('key').map(m => m.key), ['esc'], 'the sheet works while it opens');
  await app.run(1000); app.$('#keysBtn').click();
  await app.tap(200, 100, 10);
  assert.equal(app.sent('click').length, 1, 'a closing sheet is not in the way of the picture');
  await app.run(1000);
  app.rects.more = { x: 8, y: 300, w: 374, h: 400 };
  app.$('#moreBtn').click(); await app.run(30);
  await app.touch('touchstart', [[200, 500]]); clean(app, 'the rest of the opening is skipped'); await app.touch('touchend');
  await app.fire('#cv', 'mousedown', { button: 0, clientX: 200, clientY: 500 });
  assert.equal(app.sent('click').length, 1, 'that touch was not for the PC');
  assert.equal(app.get('sheet'), '', 'the next press on the picture closes it');
  await app.run(1000); await app.tap(200, 100);
  assert.equal(app.sent('click').length, 2);
});

test('a second finger on an opening sheet lets go of what the first one drags', async () => {
  const app = await launch(); await app.run(1000);
  await app.touch('touchstart', [[200, 50]]); await app.run(100); await app.touch('touchmove', [[200, 90]]); await app.run(100);
  assert.equal(app.sent('down').length, 1);
  app.rects.lockMark = { x: 0, y: 300, w: 390, h: 300 };
  app.get("Motion.open($('lockMark'), 'mid')");
  await app.touch('touchstart', [[200, 90], [200, 400]]);
  assert.equal(app.sent('up').length, 1);
  await app.touch('touchend'); await app.run(1000); assert.equal(app.sent('up').length, 1); assert.equal(app.get('gs'), null);
});

test('layout does not depend on the motion: the stage gets its final size at once', async () => {
  const app = await launch({ height: 852, width: 393 }); await app.run(1000);
  const size = () => ['--bottom', '--right', '--cb', '--clk', '--kb'].map(k => app.document.documentElement.style.getPropertyValue(k)).join();
  for (const step of ['setDockHidden(true)', 'setDockHidden(false)', 'kb.focus()', 'kb.blur()']) {
    app.get(step); const now = size(), box = [app.get('SW'), app.get('SH')].join();
    assert.ok(count(app) > 0, step + ' moves');
    await app.run(1500); assert.equal(size(), now, step); assert.equal([app.get('SW'), app.get('SH')].join(), box, step);
    clean(app, step);
  }
});

test('Reduce Motion: openings fade shortly, closings and glides are left out', async () => {
  const app = await launch({ reduced: true }); await app.run(1000);
  app.$('#moreBtn').click();
  const [r] = of(app, 'more');
  assert.equal(r.duration, 120); assert.deepEqual(JSON.parse(JSON.stringify(r.frames)), [{ opacity: 0 }, { opacity: 1 }]);
  await app.run(500);
  const n = made(app);
  app.$('[data-q="low"]').click(); app.$('[data-accent="pink"]').click(); assert.equal(made(app), n, 'no pill, no pop');
  app.$('#moreBtn').click(); assert.ok(app.$('#more').hidden, 'gone at once'); assert.equal(made(app), n);
  clean(app);
});

test('Settings > Reduce motion does what the phone\'s own setting does, and is kept', async () => {
  const app = await launch(), root = app.document.documentElement; await app.run(1000);
  app.$('#moreBtn').click(); assert.equal(of(app, 'more')[0].duration, 440); await app.run(1000);
  app.$('#stillBtn').click(); assert.ok(root.classList.contains('still')); assert.equal(app.$('#stillBtn').getAttribute('aria-checked'), 'true');
  app.$('#moreBtn').click(); assert.ok(app.$('#more').hidden, 'gone at once');
  const next = await launch({ storage: Object.fromEntries(app.storage) }); await next.run(1000);
  next.$('#moreBtn').click(); assert.equal(of(next, 'more')[0].duration, 120); assert.ok(next.document.documentElement.classList.contains('still'));
  await next.run(500); next.$('#stillBtn').click(); assert.equal(next.storage.get('still'), '0'); assert.ok(!next.document.documentElement.classList.contains('still'));
  assert.match(css(), /:root\.still \*, :root\.still \*::before, :root\.still \*::after \{ animation:none !important; transition:none !important; \}/);
});

test('the pill of a segment glides to a new choice, and only then', async () => {
  const app = await launch(); await app.run(1000);
  app.$('#moreBtn').click(); await app.run(1000);
  const seg = app.$('#qualSeg'), pills = () => runs.get(app).all.filter(r => r.el.className === 'lens').length;
  assert.equal(seg.querySelectorAll('.lens').length, 1); assert.equal(pills(), 0, 'it is simply there when the sheet opens');
  seg.querySelectorAll('button').forEach((b, i) => { Object.defineProperties(b, { offsetLeft: { value: 2 + 60 * i }, offsetTop: { value: 2 } }); });
  app.get('lenses(true)');
  app.$('[data-q="max"]').click();
  assert.equal(pills(), 1);
  const [a, m, b] = runs.get(app).all.at(-1).frames.map(f => [parseFloat(/\(([\d.]+)/.exec(f.transform)[1]), parseFloat(f.width)]);
  assert.ok(m[0] + m[1] - a[0] - a[1] > m[0] - a[0], 'the front edge runs ahead'); assert.equal(b[0], 242);
  await app.run(1000);
  for (let i = 0; i < 5; i++) { app.ws.recv(app.ws.meta({ q: 'max', lv: i % 2 ? 'low' : 'med' })); await app.run(100); }
  assert.equal(pills(), 1, 'news from the PC moves nothing');
  assert.equal(seg.querySelectorAll('.lens').length, 1);
});

test('the number of screens is right with the pill among them', async () => {
  const app = await launch({ pc: { meta: { count: 3 } } }); await app.run(1000);
  app.$('#moreBtn').click(); await app.run(1000);
  for (let i = 0; i < 3; i++) { app.ws.recv(app.ws.meta({ count: 3, lv: String(i) })); await app.run(50); }
  assert.equal(app.document.querySelectorAll('#monSeg button').length, 3);
  assert.equal(app.document.querySelectorAll('#monSeg .lens').length, 1);
  app.ws.recv(app.ws.meta({ count: 2 })); await app.run(500);
  assert.equal(app.document.querySelectorAll('#monSeg button').length, 2);
});

test('toasts: one at a time, next to the pill, gone by themselves; trouble comes first', async () => {
  const app = await launch({ storage: { stats: '1' } }); await app.run(1500);
  const toast = app.$('#toast'), pill = app.$('#statusPill');
  assert.match(pill.textContent, /fps/); assert.ok(toast.hidden);
  app.get("notify('Saved', 'ok')");
  assert.equal(toast.textContent, 'Saved'); assert.ok(toast.classList.contains('ok')); assert.match(pill.textContent, /fps/, 'the numbers stay');
  app.get("notify('Refused', 'error')");
  assert.equal(toast.textContent, 'Refused'); assert.ok(!toast.classList.contains('ok') && toast.classList.contains('error'));
  assert.equal(of(app, 'toast').length, 1, 'new words just change');
  await app.run(6400); assert.ok(!toast.hidden, 'what went wrong stays longer'); await app.run(700);
  assert.ok(toast.hidden); assert.equal(toast.textContent, ''); clean(app, 'toast');
  app.get("notify('Saved', 'ok')"); await app.run(3390); assert.equal(app.get("Motion.isOn($('toast'))"), true);
  await app.run(500); assert.ok(toast.hidden);
  app.get("notify('Saved', 'ok')"); app.pc.up = false; app.ws.end();
  assert.equal(app.get("Motion.isOn($('toast'))"), false); assert.equal(pill.textContent, 'Not connected. Trying again…'); assert.equal(app.state, 'wait');
});

test('the scroll strip lights up under a thumb, and only then', async () => {
  const app = await launch({ width: 393, height: 852 }); await app.run(1000);
  const strip = app.$('#scrollStrip'), on = () => strip.classList.contains('on');
  assert.ok(!strip.hidden && !on());
  await app.touch('touchstart', [[380, 500]]); assert.ok(on());
  await app.touch('touchmove', [[380, 540]]); await app.touch('touchend'); assert.ok(!on());
  await app.touch('touchstart', [[380, 500]]); await app.touch('touchcancel'); assert.ok(!on());
  await app.touch('touchstart', [[380, 500]]); await app.hide(); assert.ok(!on());
});

test('Settings: speeds, direction, Lock view and its mark', async () => {
  const app = await launch({ storage: { scrollSpeed: '1.25' } }); await app.run(1000);
  const lit = id => app.document.querySelectorAll(`#${id} button.on`).map(b => b.textContent).join();
  await app.press('#moreBtn'); await app.run(500);
  assert.equal(lit('ptrSeg'), '1×'); assert.equal(lit('scrSeg'), '', 'a speed that is none of these is kept, and none is lit');
  assert.equal(app.document.querySelectorAll('#scrSeg .lens').length, 0); assert.equal(lit('dirSeg'), 'With the finger');
  await app.press('#ptrSeg [data-ptr="0.75"]'); await app.press('#scrSeg [data-scr="2"]'); await app.press('#dirSeg [data-dir="reverse"]');
  assert.deepEqual([app.get('ptrSpeed'), app.get('scrollSpeed'), app.get('scrollDir')], [0.75, 2, 'reverse']);
  assert.deepEqual(['ptrSpeed', 'scrollSpeed', 'scrollDir'].map(k => app.storage.get(k)), ['0.75', '2', 'reverse']);
  assert.deepEqual(['ptrSeg', 'scrSeg', 'dirSeg'].map(lit), ['0.75×', '2×', 'Reversed']);
  const mark = app.$('#lockMark'); assert.ok(mark.hidden);
  await app.press('#lockBtn'); await app.run(500);
  assert.ok(app.get('lockView') && !mark.hidden); assert.equal(app.$('#lockBtn').getAttribute('aria-checked'), 'true');
  await app.press('#lockBtn'); assert.equal(app.storage.get('lockView'), '0'); await app.run(500); assert.ok(mark.hidden);
  for (const id of ['ptrSeg', 'scrSeg', 'dirSeg']) assert.ok(app.$('#' + app.$('#' + id).getAttribute('aria-labelledby')).textContent);
});

test('the theme and the accent are kept, and an old accent becomes blue', async () => {
  for (const [stored, want] of [[null, undefined], ['mint', undefined], ['rose', undefined], ['blue', undefined], ['violet', 'violet'], ['slate', 'slate']]) {
    const app = await launch({ storage: stored ? { accent: stored } : {} }), root = app.document.documentElement;
    assert.equal(root.dataset.accent, want, String(stored)); assert.ok(!root.classList.contains('light'));
    assert.equal(app.document.querySelectorAll('#accentSeg .on').map(b => b.dataset.accent).join(), want || 'blue');
  }
  const app = await launch(), root = app.document.documentElement;
  const lit = a => a.document.querySelectorAll('#themeSeg button.on').map(b => b.textContent).join();
  await app.press('#moreBtn'); assert.equal(lit(app), 'Dark'); await app.press('#themeSeg [data-theme="light"]'); await app.press('#accentSeg [data-accent="ocean"]');
  assert.ok(root.classList.contains('light')); assert.equal(root.dataset.accent, 'ocean');
  assert.equal(app.storage.get('theme'), 'light'); assert.equal(lit(app), 'Light');
  const next = await launch({ storage: Object.fromEntries(app.storage) });
  assert.ok(next.document.documentElement.classList.contains('light')); assert.equal(next.document.documentElement.dataset.accent, 'ocean');
  await next.press('#moreBtn'); await next.press('#accentSeg [data-accent="blue"]'); await next.press('#themeSeg [data-theme="dark"]');
  assert.equal(next.document.documentElement.dataset.accent, undefined); assert.ok(!next.document.documentElement.classList.contains('light'));
});

test('without motion.js the page works, unanimated', async () => {
  const app = await plain(); await app.run(500);
  await app.press('#moreBtn'); assert.ok(!app.$('#more').hidden);
  await app.press('#helpBtn'); assert.ok(app.$('#more').hidden && !app.$('#help').hidden);
  await app.press('#lockBtn'); assert.ok(!app.$('#lockMark').hidden);
  await app.press('#help [data-close]'); assert.ok(app.$('#help').hidden); assert.equal(app.get('sheet'), '');
});

// ------------------------------------------------------------ the style sheet
const css = () => read('app.css').replace(/\/\*[\s\S]*?\*\//g, '');
test('no focus ring after a touch, one after Tab', async () => {
  const app = await launch(), touched = () => app.$('html').classList.contains('bym');
  await app.press('#moreBtn'); await app.press('#more [data-close]'); await app.run(500);
  assert.equal(touched(), true);
  await app.fire('document', 'keydown', { key: 'a' }); assert.equal(touched(), true);
  await app.fire('document', 'keydown', { key: 'Tab' }); assert.equal(touched(), false);
  assert.match(css(), /:root\.bym :is\(button, a, summary\):focus-visible \{ outline:0; \}/);
});
test('app.css: nothing blurs the picture, every token exists, motion can be switched off', () => {
  const t = css();
  assert.doesNotMatch(t, /backdrop-filter/); assert.doesNotMatch(t, /url\(/, 'the CSP allows no data: pictures');
  const made = new Set([...t.matchAll(/(--[\w-]+)\s*:/g)].map(m => m[1]));
  for (const [, v] of t.matchAll(/var\((--[\w-]+)/g)) assert.ok(made.has(v), v);
  assert.match(t.slice(t.indexOf('prefers-reduced-motion')), /animation:none !important; transition:none !important/);
  assert.match(t, /@media \(hover:hover\)/); assert.doesNotMatch(t.split('@media')[0], /:hover/, 'or a phone leaves a tapped button lit');
});
test('app.css: text can be read in both themes and all accents', () => {
  const t = css(), dark = {}, light = {};
  for (const [, sel, body] of t.matchAll(/(:root|:root\.light)\s*\{([^{}]*)\}/g)) for (const m of body.matchAll(/(--[\w-]+):(#[0-9a-f]{3,6})\b/g)) (sel === ':root' ? dark : light)[m[1]] = m[2];
  const lum = h => { const c = h.length === 4 ? [...h.slice(1)].map(x => x + x) : h.slice(1).match(/../g);
    const [r, g, b] = c.map(x => parseInt(x, 16) / 255).map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
  for (const [name, c] of [['dark', dark], ['light', { ...dark, ...light }]]) for (const bg of ['--card', '--canvas', '--bar'])
    for (const fg of ['--ink', '--ink2', '--mute', '--badfg', '--warnfg', '--okfg']) assert.ok(ratio(c[fg], c[bg]) >= 4.5, `${name} ${fg} on ${bg}: ${ratio(c[fg], c[bg]).toFixed(2)}`);
  for (const [name, c] of [['dark', dark['--btn']], ['light', light['--btn']]]) assert.ok(ratio('#ffffff', c) >= 4.5, `white on the button, ${name} ${c}: ${ratio('#ffffff', c).toFixed(2)}`);
  // the button has the accent's own colour, or the one a rule after it names for the dark theme
  const own = Object.fromEntries([...t.matchAll(/:root\[data-accent="(\w+)"\]:not\(\.light\)\s*\{\s*--btn:(#\w+)/g)].map(m => [m[1], m[2]])), seen = new Set();
  for (const m of t.matchAll(/(:is\(\.light, \.light \*\))?\[data-accent="(\w+)"\]\s*\{\s*--blue:(#\w+)/g)) { const c = !m[1] && own[m[2]] || m[3]; seen.add(m[2] + (m[1] ? ' light' : ' dark')); assert.ok(ratio('#ffffff', c) >= 4.5, `white on ${m[2]} ${c}: ${ratio('#ffffff', c).toFixed(2)}`); }
  assert.equal(seen.size, 10); assert.match(t, /:root\[data-accent\] \{ --btn:var\(--blue\)/);
  for (const f of ['app.css', 'taste.css']) for (const m of read(f).matchAll(/\{[^{}]*color:#fff[^{}]*\}/g)) assert.doesNotMatch(m[0], /background(-color)?:var\(--blue\)/, f + ': white text lies on --btn, not on --blue');
});
test('the look is set in the head, as app.js sets it', () => {
  assert.ok(/<script src="look\.js"><\/script>[\s\S]*<\/head>/.test(read('index.html')));
  const run = kept => { const cls = new Set(), root = { classList: { add: c => cls.add(c) }, dataset: {} };
    vm.runInNewContext(read('look.js'), { document: { documentElement: root }, localStorage: { getItem: k => kept[k] ?? null } }); return [[...cls].join(' '), root.dataset.accent]; };
  assert.deepEqual(run({}), ['', undefined]); assert.deepEqual(run({ theme: 'dark', still: '0', accent: 'mint' }), ['', undefined]);
  assert.deepEqual(run({ theme: 'light', still: '1', accent: 'ocean' }), ['light still', 'ocean']);
  const kept = /ACCENTS = \[([^\]]*)\]/.exec(read('app.js'))[1].replace(/[' ]/g, '').split(','); for (const a of kept) assert.equal(run({ accent: a })[1], a);
});
test('icons: Lucide only, every one that is used is there', () => {
  const made = [], node = () => ({ at: {}, kids: [], setAttribute(k, v) { this.at[k] = v; }, appendChild(n) { this.kids.push(n); } });
  const window = {}, sprite = { appendChild: s => made.push(s) };
  vm.runInNewContext(read('icons.js') + '\n' + read('icons-phone.js'), { window, document: { getElementById: id => (id === 'sprite' ? sprite : null), createElementNS: node } });
  const ids = made.map(s => s.at.id); assert.equal(new Set(ids).size, ids.length); assert.ok(made.every(s => s.kids.length && s.kids.every(p => p.at.d)));
  const html = read('index.html'), app = read('app.js'), extra = read('extras.js') + '\n' + read('taste.js'), used = new Set([...(html + app).matchAll(/#i-(\w+)/g)].map(m => m[1]));
  for (const m of (app + extra).matchAll(/(?:setIcon\(\$\('\w+'\),|\bicon\(|const kind = again)([^;]*)/g)) for (const q of m[1].split(')')[0].matchAll(/(?:^|[?:]) ?'(\w+)'/g)) used.add(q[1]);
  for (const m of /const SIGN = \{([^}]*)\}/.exec(extra)[1].matchAll(/'(\w+)'/g)) used.add(m[1]);
  for (const n of ['gear', 'chevup', 'refresh', 'x', 'shot', 'unfull', 'pad', 'warn', 'taste', 'undo', 'video', 'play', 'mute']) assert.ok(used.has(n), n + ' is looked for');
  for (const n of used) assert.ok(ids.includes('i-' + n), n);
  assert.doesNotMatch(html, /id="i-/, 'no drawn ones in the page'); for (const f of ['icons.js', 'icons-phone.js']) assert.match(read(f), /Lucide[\s\S]*ISC License/);
  assert.match(html, /id="sprite"[\s\S]*<script src="icons\.js"><\/script>\s*<script src="icons-phone\.js"><\/script>/);
});
test('index.html loads motion.js before app.js, and the server hands it out', () => {
  assert.match(read('index.html'), /<script src="motion\.js"><\/script>\s*<script src="app\.js">/);
  assert.match(fs.readFileSync(path.join(STATIC, '..', 'server.py'), 'utf8'), /PUBLIC_FILES = \{[^}]*"motion\.js"/);
  assert.doesNotMatch(read('index.html'), /\sstyle=|<style|\son\w+=/, 'the CSP blocks inline style and script');
});
