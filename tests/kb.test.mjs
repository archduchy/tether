// Typing, layout and accessibility. The numbers are those in docs/findings-page-kb.md.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { launch, STATIC } from './harness.mjs';

const PAD = '    ';
const INPUT = ['key', 'combo', 'text', 'click', 'down', 'up'];
const said = (app, from = 0) => app.ws.sent.filter(m => INPUT.includes(m.t)).slice(from)
  .map(m => (m.t === 'text' ? `text:${m.s}` : m.t === 'combo' ? m.keys.join('+') : m.t === 'key' ? m.key : `${m.t}:${m.b}`));
// What a text field on the PC would hold after everything that was sent, its caret always at the end
function pcText(app, start = '') {
  let s = Array.from(start);
  for (const m of app.ws.sent) {
    if (m.t === 'text') s.push(...m.s);
    else if (m.t === 'key' && m.key === 'backspace') s.pop();
    else if (m.t === 'key' && m.key === 'enter') s.push('\n');
  }
  return s.join('');
}
const box = app => app.$('#kb').value;
async function typing(opt) { const app = await launch(opt); await app.press('#typeBtn'); await app.run(50); return app; }
// The phone's keyboard changes the text box: what it held becomes f(what it held)
async function edit(app, f) { const kb = app.$('#kb'); kb.value = f(kb.value); await app.fire(kb, 'input', { isComposing: false }); }
const add = (app, s) => edit(app, v => v + s);
// A swiped word or a dictated phrase: iOS puts the space in front unless there is one already
const swipeWord = (app, w) => edit(app, v => v + (/\s$/.test(v) ? '' : ' ') + w);
const keydown = (app, key, more = {}) => app.fire('#kb', 'keydown', { key, code: '', shiftKey: false, ctrlKey: false, altKey: false, metaKey: false, ...more });
const cssVar = (app, k) => app.get(`root.style.getPropertyValue('${k}')`);
const vvp = app => app.globals.visualViewport;
async function keyboard(app, height, more = {}) { Object.assign(vvp(app), { height, ...more }); await app.fire(vvp(app), 'resize'); }
const mac = 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X)', win = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140', android = 'Mozilla/5.0 (Linux; Android 16) Chrome/140';

test('sideways, the phone keyboard asks for no narrower picture', async () => {
  const app = await launch({ width: 844, height: 390 });
  await app.run(400); const was = app.sent('seen').length, wide = app.get('geom().pw');
  await app.press('#typeBtn'); await keyboard(app, 190); await app.run(400);
  assert.ok(app.get('geom().pw') < wide, 'the screen is shown smaller above the keyboard');
  assert.equal(app.sent('seen').length, was);
});

// ------------------------------------------------------------ 88, 39: armed keys with signs
test('88, 39: an armed Ctrl goes with signs, not just with letters', async () => {
  const app = await typing();
  for (const [typed, keys] of [['-', 'ctrl+-'], ['/', 'ctrl+/'], ['A', 'ctrl+a'], ['1', 'ctrl+1'], [' ', 'ctrl+space']]) {
    const n = said(app).length;
    await app.press('#strip [data-mod="ctrl"]'); await add(app, typed);
    assert.deepEqual(said(app, n), [keys]);
    assert.equal(app.get('mods.size'), 0);
  }
  await app.press('#strip [data-mod="ctrl"]'); await add(app, '+');
  assert.deepEqual(app.sent('combo').at(-1).keys, ['ctrl', '+'], 'the plus is a key of its own');
  await app.press('#strip [data-mod="win"]'); await add(app, '’');
  assert.deepEqual(app.sent('combo').at(-1).keys, ['win', "'"], "iOS's curly quote is the ' key");
});
test('88: a character no key has is not typed plainly; Ctrl stays armed and the page says so', async () => {
  const app = await typing();
  await app.press('#strip [data-mod="ctrl"]'); await add(app, 'é');
  assert.deepEqual(said(app), []);
  assert.equal(app.get('mods.size'), 1);
  assert.match(app.status, /Ctrl .*é/);
  await add(app, 'c');
  assert.deepEqual(said(app), ['ctrl+c']);
});
test('an armed key takes the first character of an inserted word only', async () => {
  const app = await typing();
  await add(app, 'one'); await app.press('#strip [data-mod="shift"]'); await swipeWord(app, 'two');
  assert.deepEqual(said(app), ['text:one', 'shift+t', 'text:wo']);
});

// ------------------------------------------------------------ 90: the text box keeps what was typed
test('90: swiped words and dictated phrases keep their spaces', async () => {
  const app = await typing();
  await swipeWord(app, 'hello'); await swipeWord(app, 'world'); await swipeWord(app, 'and more');
  assert.equal(pcText(app), 'hello world and more');
  await add(app, ' ');
  await edit(app, v => v.slice(0, -1) + '. ');   // the second tap on the space bar
  assert.equal(pcText(app), 'hello world and more. ');
});
test('90: iOS correcting what it just wrote arrives as it stands on the phone', async () => {
  const app = await typing();
  await add(app, 'I have too dogs');
  await edit(app, v => v.replace('too', 'two'));   // in the middle
  assert.equal(pcText(app, 'x'), 'xI have two dogs');
  await edit(app, v => v.replace('dogs', '🐕🐕')); await edit(app, v => v.replace(/🐕$/u, ''));
  assert.equal(pcText(app, 'x'), 'xI have two 🐕');
});
test('90: Backspace in an empty box still deletes on the PC, one character at a time', async () => {
  const app = await typing();
  for (let i = 0; i < 6; i++) await edit(app, v => v.slice(0, -1));   // a phone keyboard that sends no keydown
  assert.deepEqual(said(app), Array(6).fill('backspace'));
  assert.equal(box(app), PAD);
  const e = await keydown(app, 'Backspace', { keyCode: 8 });
  assert.equal(e.defaultPrevented, true);
  assert.equal(said(app).length, 7);
});
test('90: with text in the box Backspace is left to the phone, which takes back a swiped word at once', async () => {
  const app = await typing();
  await swipeWord(app, 'hello'); await swipeWord(app, 'world');
  const e = await keydown(app, 'Backspace', { keyCode: 8 });
  assert.equal(e.defaultPrevented, false);
  assert.equal(pcText(app), 'hello world');
  await edit(app, v => v.replace(/ world$/, ''));
  assert.equal(pcText(app), 'hello');
  await swipeWord(app, 'you');
  assert.equal(pcText(app), 'hello you');
});
test('90: typing or deleting in front of the text (the caret slid there) does no harm', async () => {
  const app = await typing();
  await add(app, 'bc');
  await edit(app, () => '  a  bc');   // among the hidden spaces
  assert.equal(pcText(app, 'xyz'), 'xyzabc');
  assert.equal(box(app), PAD + 'abc');
  assert.equal(app.$('#kb').selectionStart, 5, 'the caret stays behind what was typed');
  await edit(app, v => v.slice(1));    // Backspace in front of it all: one character of what was there before
  assert.equal(pcText(app, 'xyz'), 'xyabc');
  await edit(app, () => 'new');        // everything replaced, the hidden spaces too
  assert.equal(pcText(app, 'xyz'), 'xynew');
});
test('90: once the PC\'s caret may have moved, nothing before it is touched any more', async () => {
  const app = await typing();
  const moves = {
    arrow: () => app.press('#strip [data-k="left"]'), esc: () => app.press('#strip [data-k="esc"]'),
    tap: () => app.tap(195, 60), enter: () => keydown(app, 'Enter', { keyCode: 13 }), 'pasted Enter': () => add(app, '\n'),
    'armed Ctrl': async () => { await app.press('#strip [data-mod="ctrl"]'); await add(app, 'v'); },
    reconnect: async () => { app.ws.end(); await app.run(3000); },
  };
  for (const [name, move] of Object.entries(moves)) {
    await add(app, 'word'); assert.equal(box(app), PAD + 'word', name);
    await move();
    assert.equal(box(app), PAD, name);
    await app.run(700);
  }
});
test('90: volume and play keys leave the text alone; a scroll and a pointer move too', async () => {
  const app = await typing();
  await add(app, 'word');
  app.get("sendKey('volup'); sendKey('playpause'); send({ t: 'scroll', dx: 0, dy: 40 }); send(ptr({ t: 'rel', dx: 1, dy: 1 }))");
  assert.equal(box(app), PAD + 'word');
});
test('90: nothing typed stays in the box after the keyboard closes', async () => {
  const app = await typing();
  await add(app, 'secret'); await app.press('#doneBtn');
  assert.equal(box(app).trim(), '');
  await app.press('#typeBtn'); await add(app, 'x');
  assert.equal(pcText(app), 'secretx');
});
test('90: a long text is shortened to its last words', async () => {
  const app = await typing();
  let all = '';
  for (let i = 0; i < 300; i++) { const w = `word${i}`; await swipeWord(app, w); all += (all ? ' ' : '') + w; assert.ok(box(app).length < 640); }
  assert.equal(pcText(app), all);
  assert.match(box(app), /^ {4}word\d+ /);
});
test('90: "--" stays "--" when iOS makes a dash of it, in one step or in two', async () => {
  const app = await typing();
  await add(app, 'git log -'); await edit(app, v => v.slice(0, -1) + '—'); await add(app, 'all ');
  assert.equal(pcText(app), 'git log --all ');
  await add(app, '-'); await edit(app, v => v.slice(0, -1)); await add(app, '—'); await add(app, 'oneline');
  assert.equal(pcText(app), 'git log --all --oneline');
  await app.run(500); await add(app, ' —');   // a real one, from the long press on "-"
  assert.equal(pcText(app), 'git log --all --oneline —');
});
test('90: a word being composed goes out before the key that ends it', async () => {
  const app = await typing(), kb = app.$('#kb');
  await app.fire(kb, 'compositionstart'); kb.value += 'にほん'; await app.fire(kb, 'input', { isComposing: true });
  assert.deepEqual(said(app), []);
  await app.press('#strip [data-k="right"]');
  assert.deepEqual(said(app), ['text:にほん', 'right']);
  await app.fire(kb, 'compositionend');
  assert.deepEqual(said(app), ['text:にほん', 'right'], 'once');
});

// ------------------------------------------------------------ 40, 89, 100: a real keyboard
test('40, 89: a hardware keyboard\'s shortcuts keep Shift, Alt and Ctrl', async () => {
  const app = await typing({ userAgent: win });
  const cases = [
    ['z', { code: 'KeyZ', metaKey: true }, 'ctrl+z'], ['Z', { code: 'KeyZ', metaKey: true, shiftKey: true }, 'ctrl+shift+z'],
    ['T', { code: 'KeyT', ctrlKey: true, shiftKey: true }, 'ctrl+shift+t'], ['!', { code: 'Digit1', ctrlKey: true, shiftKey: true }, 'ctrl+shift+1'],
    ['Ω', { code: 'KeyZ', ctrlKey: true, altKey: true }, 'ctrl+alt+z'], [' ', { code: 'Space', ctrlKey: true }, 'ctrl+space'],
    ['Tab', { shiftKey: true }, 'shift+tab'], ['ArrowRight', { shiftKey: true }, 'shift+right'], ['ArrowLeft', { ctrlKey: true }, 'ctrl+left'],
    ['ArrowLeft', { altKey: true }, 'alt+left'], ['Backspace', { ctrlKey: true }, 'ctrl+backspace'], ['ArrowUp', {}, 'up'],
    ['-', { code: 'Minus', ctrlKey: true }, 'ctrl+-'], ['+', { code: 'Equal', ctrlKey: true, shiftKey: true }, 'ctrl++'],
  ];
  for (const [key, more, want] of cases) {
    const n = said(app).length, e = await keydown(app, key, more);
    assert.deepEqual(said(app, n), [want]);
    assert.equal(e.defaultPrevented, true);
  }
  for (const [key, more] of [['A', { code: 'KeyA', shiftKey: true }], ['å', { code: 'KeyA', altKey: true }], ['Control', { ctrlKey: true }],
    ['@', { code: 'KeyQ', ctrlKey: true, altKey: true, getModifierState: k => k === 'AltGraph' }]]) {
    const n = said(app).length, e = await keydown(app, key, more);
    assert.deepEqual(said(app, n), [], `${key} is text`);
    assert.equal(e.defaultPrevented, false);
  }
});
test('89: Option moves by words on an Apple keyboard', async () => {
  const app = await typing({ userAgent: mac });
  await keydown(app, 'ArrowLeft', { altKey: true }); await keydown(app, 'ArrowRight', { altKey: true, shiftKey: true }); await keydown(app, 'Backspace', { altKey: true });
  assert.deepEqual(said(app), ['ctrl+left', 'ctrl+shift+right', 'ctrl+backspace']);
});
test('89: Shift+Enter counts with a real Shift key, not with the phone keyboard\'s', async () => {
  const app = await typing();
  await keydown(app, 'Enter', { shiftKey: true });
  await keydown(app, 'Shift', { shiftKey: true }); await keydown(app, 'Enter', { shiftKey: true });
  await app.fire('#kb', 'keyup', { key: 'Shift' }); await keydown(app, 'Enter', { shiftKey: true });
  assert.deepEqual(said(app), ['enter', 'shift+enter', 'enter']);
});
test('89: an armed key on the strip goes along with a real one', async () => {
  const app = await typing();
  await app.press('#strip [data-mod="alt"]'); await keydown(app, 'Tab', { shiftKey: true }); await keydown(app, 'Tab');
  assert.deepEqual(said(app), ['alt+shift+tab', 'tab']);
});
test('100: the Enter that confirms a word is not pressed on the PC', async () => {
  const app = await typing(), kb = app.$('#kb');
  await app.fire(kb, 'compositionstart'); kb.value += '日本'; await app.fire(kb, 'compositionend');
  await keydown(app, 'Enter', { keyCode: 229 });
  assert.deepEqual(said(app), ['text:日本']);
  await keydown(app, 'Enter', { keyCode: 13 });
  assert.deepEqual(said(app), ['text:日本', 'enter']);
});

// ------------------------------------------------------------ 94: repeating keys
test('94: Shift goes with every repeat of a held arrow', async () => {
  const app = await launch();
  await app.press('#keysBtn'); await app.press('#keys [data-mod="shift"]');
  await app.press('#keys [data-k="right"]', 700);
  const s = said(app);
  assert.ok(s.length > 3);
  assert.deepEqual([...new Set(s)], ['shift+right']);
  assert.equal(app.get('mods.size'), 0);
  await app.press('#keys [data-k="right"]');
  assert.equal(said(app).at(-1), 'right');
});

// ------------------------------------------------------------ 86, 87, 93, 96, 97, 91: layout with the keyboard up
test('86: a sheet is never taller than the stage, which begins below the clock', async () => {
  const app = await launch({ width: 393, height: 852 });
  app.rects.stage = { x: 0, y: 93, w: 393, h: 852 - 93 - 57 - 50 };
  app.get('layout()');
  assert.equal(cssVar(app, '--avail'), `${852 - 93 - 57 - 50 - 16}px`);
  await app.press('#typeBtn');
  app.rects.stage = { x: 0, y: 93, w: 393, h: 517 - 93 - 50 };
  await keyboard(app, 517);
  assert.equal(cssVar(app, '--kb'), '335px');
  assert.equal(cssVar(app, '--avail'), `${517 - 93 - 50 - 16}px`);
});
test('87: when the phone pushes the page up, the picture moves down with what is visible', async () => {
  const app = await typing(), rolled = [];
  app.globals.scrollTo = (x, y) => rolled.push([x, y]);
  await keyboard(app, 500, { offsetTop: 120 });
  assert.equal(cssVar(app, '--vtop'), '120px');
  assert.equal(cssVar(app, '--kb'), `${844 - 500 - 120}px`);
  await app.press('#doneBtn');
  assert.deepEqual([cssVar(app, '--vtop'), cssVar(app, '--kb')], ['0px', '0px']);
  assert.ok(rolled.length > 0 && rolled.every(p => p[0] === 0 && p[1] === 0), 'and is put back when the keyboard closes');
});
test('96: only a text box can have a keyboard under it, and zooming the page does not count as one', async () => {
  const app = await launch();
  await keyboard(app, 500);
  assert.equal(app.$('html').classList.contains('kbUp'), false);
  await keyboard(app, 844); await app.press('#typeBtn');
  await keyboard(app, 844 / 1.5, { scale: 1.5, offsetTop: 40 });
  assert.equal(app.$('html').classList.contains('kbUp'), false);
  assert.equal(cssVar(app, '--vtop'), '0px');
  await keyboard(app, 510 / 1.5, { scale: 1.5, offsetTop: 40 });
  assert.equal(cssVar(app, '--kb'), '334px');
});
test('the keyboard of another text box on the page gets its room too', async () => {
  const app = await launch();
  app.get("{ const t = document.createElement('textarea'); t.id = 'other'; $('more').appendChild(t); }");
  app.$('#other').focus(); await keyboard(app, 500);
  assert.equal(cssVar(app, '--kb'), '344px');
  assert.equal(app.$('#strip').hidden, true);
  app.$('#other').blur();
  assert.equal(cssVar(app, '--kb'), '0px');
});
test('93: the strip is measured with the keyboard height it gets', async () => {
  const app = await typing();
  const real = app.rectOf, seen = [];
  app.rectOf = el => { if (el.id === 'strip') seen.push(cssVar(app, '--kb')); return real(el); };
  await keyboard(app, 500);
  assert.equal(seen[0], '344px');
});
test('97: turning the phone while typing does not close the keyboard; Android\'s back button does', async () => {
  const app = await typing({ userAgent: android, width: 852, height: 393 });
  await keyboard(app, 170); await app.run(2000);
  Object.assign(app.globals, { innerWidth: 393, innerHeight: 852 });
  await keyboard(app, 170, { width: 393 }); await app.run(150); await keyboard(app, 517);
  assert.equal(app.get('typing'), true);
  await app.run(2000); await keyboard(app, 852);
  assert.equal(app.get('typing'), false);
});
test('91: sideways, More keys closes the phone keyboard first, but not for a real keyboard', async () => {
  const app = await typing({ width: 852, height: 393 });
  await app.press('#stripKeys');
  assert.equal(app.get('typing'), true, 'a real keyboard: there is room');
  await app.press('#stripKeys');
  await keyboard(app, 180); await app.press('#strip [data-mod="ctrl"]'); await app.press('#stripKeys');
  assert.equal(app.get('typing'), false);
  assert.equal(app.$('#keys').hidden, false);
  assert.equal(app.get('mods.has("ctrl")'), true);
});

// ------------------------------------------------------------ zoomed in: the place that is typed in
async function tapThenType(app, x, y) {
  app.get('zoom = 4; panX = panY = 0; refresh()'); await app.run(300);
  await app.tap(x, y);
  const c = app.sent('click').at(-1);
  await app.run(600); await app.press('#typeBtn'); await keyboard(app, 500);
  const g = app.get('(() => { const g = geom(); return { ...g, SW, SH, zoom }; })()');
  return { x: g.ox + c.x * g.pw, y: g.oy + c.y * g.ph, W: g.SW, H: g.SH };
}
test('typing zoomed in keeps the place tapped last in sight, and closing the keyboard restores the view', async () => {
  const app = await launch({ height: 900 });
  const at = await tapThenType(app, 60, 700);
  assert.ok(at.y > 0 && at.y < at.H * 0.8 && at.x > 0 && at.x < at.W, `at ${at.x}, ${at.y} of ${at.W} x ${at.H}`);
  await app.press('#doneBtn'); await keyboard(app, 900);
  assert.ok(Math.abs(app.get('panX')) < 2 && Math.abs(app.get('panY')) < 2, 'as it was before');
});
test('a view that was moved away from the place tapped last is left where it is', async () => {
  const app = await launch({ height: 900 });
  app.get('zoom = 8; panX = panY = 0; refresh()'); await app.run(300); await app.tap(200, 700);
  await app.run(300); app.get('panY = 1e4; refresh()'); await app.run(300);
  assert.ok(app.get('typeAt.y > visibleRect().y1'), 'out of sight');
  const mid = app.get('(v => (v.y0 + v.y1) / 2)(visibleRect())');
  await app.press('#typeBtn'); await keyboard(app, 500);
  assert.ok(Math.abs(app.get('(v => (v.y0 + v.y1) / 2)(visibleRect())') - mid) < 0.01);
});

// ------------------------------------------------------------ 95, 98, 7
test('95: Hold comes first, so a full status line cannot cut it off', async () => {
  const app = await launch({ storage: { stats: 1 } });
  app.get("setHold('left', true)"); await app.run(1100);
  assert.match(app.status, /^Hold · \d+ fps/);
});
test('98, 7: a PIN the owner chose gets the full keyboard, the PC\'s own the number pad', async () => {
  const own = await launch({ signedIn: false, routes: { 'api/check': { ok: false, digits: 0 } } });
  assert.equal(own.$('#pin').inputMode, 'text');
  const eight = await launch({ signedIn: false, routes: { 'api/check': { ok: false, digits: 8 } } });
  assert.equal(eight.$('#pin').inputMode, 'numeric');
  assert.equal(own.$('#pin').getAttribute('maxlength'), '256');
});

// ------------------------------------------------------------ 101, 103: without a finger, without eyes
test('101: Left and Right work from the keyboard and a screen reader, and a tap still clicks once', async () => {
  const app = await launch({ storage: { mode: 'pad' } });
  await app.fire('#rcBtn', 'click', { detail: 0 });
  assert.deepEqual(said(app), ['click:right']);
  await app.fire('#lcBtn', 'pointerdown', { pointerId: 1, pointerType: 'touch', button: 0 }); await app.run(50);
  await app.fire('#lcBtn', 'pointerup', { pointerId: 1, pointerType: 'touch', button: 0 }); await app.fire('#lcBtn', 'click', { detail: 0 });
  await app.run(1000);
  assert.deepEqual(said(app), ['click:right', 'click:left']);
  app.get("setHold('left', true)"); await app.fire('#lcBtn', 'click', { detail: 0 });
  assert.deepEqual(said(app).slice(2), ['down:left', 'up:left']);
});
test('103: names, groups and states for screen readers', async () => {
  const app = await launch();
  for (const id of ['clicks', 'strip', 'monSeg', 'qualSeg', 'fpsSeg', 'accentSeg']) {
    const el = app.$('#' + id), by = el.getAttribute('aria-labelledby');
    assert.equal(el.getAttribute('role'), 'group', id);
    assert.ok(by ? app.$('#' + by).textContent : el.getAttribute('aria-label'), id);
  }
  for (const b of app.document.querySelectorAll('[data-mod]')) assert.equal(b.getAttribute('aria-pressed'), 'false');
  assert.equal(app.$('#veilText').getAttribute('role'), 'status');
  const open = () => ['keysBtn', 'moreBtn', 'stripKeys'].map(id => app.$('#' + id).getAttribute('aria-expanded'));
  assert.deepEqual(open(), ['false', 'false', 'false']);
  await app.press('#keysBtn'); assert.deepEqual(open(), ['true', 'false', 'true']);
  assert.equal(app.document.activeElement, app.$('#keys'), 'the reader goes on in the sheet');
  await app.press('#keys [data-close]'); assert.deepEqual(open(), ['false', 'false', 'false']);
  assert.equal(app.document.activeElement, app.$('#keysBtn'), 'and back at the button');
  await app.press('#moreBtn'); await app.press('#helpBtn'); assert.deepEqual(open(), ['false', 'true', 'false']);
  await app.press('#typeBtn'); await app.press('#stripKeys');
  assert.equal(app.document.activeElement, app.$('#kb'), 'not while typing: the phone keyboard would close');
});
test('103: the numbers of Stats are not read out every second, messages are', async () => {
  const app = await launch(), live = () => app.$('#status').getAttribute('aria-live');
  app.get("notify('hello')"); assert.equal(live(), 'polite');
  await app.press('#moreBtn'); await app.press('#statsBtn'); await app.run(6000);
  assert.match(app.status, /fps/); assert.equal(live(), 'off');
  app.get("notify('hello')"); assert.equal(live(), 'polite');
});

// ------------------------------------------------------------ the style sheet: what must survive a restyling
// The last value a selector gets, outside @media blocks
function css(sel, prop) {
  const text = fs.readFileSync(path.join(STATIC, 'app.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').split(/@media/)[0];
  let v;
  for (const [, sels, body] of text.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    if (!sels.split(',').some(s => s.trim() === sel)) continue;
    for (const d of body.split(';')) { const i = d.indexOf(':'); if (d.slice(0, i).trim() === prop) v = d.slice(i + 1).trim(); }
  }
  return v;
}
test('87, 91, 92, 93, 96: safe areas, the pushed page and page gestures in app.css', () => {
  assert.match(css('#stage', 'top'), /--vtop/);
  assert.match(css('#top', 'top'), /--vtop/);
  assert.match(css('.rail .sheet', 'top'), /--vtop/);
  assert.match(css('#stage', 'right'), /max\(var\(--right\), var\(--sr\)\)/);
  assert.match(css('.rail .sheet', 'right'), /max\(var\(--right\), var\(--sr\)\)/);
  assert.match(css('#strip', 'padding'), /max\(0px, var\(--sb\) - var\(--kb\)\)/);
  for (const [sel, want] of [['#dock', 'none'], ['.tool', 'none'], ['#clicks', 'none'], ['#strip', 'pan-x'], ['#strip .cap', 'pan-x'], ['.sheet', 'pan-y']])
    assert.equal(css(sel, 'touch-action'), want, sel);
  assert.equal(css('#kb', 'top'), '0');
});
test('upright, Keys and Settings leave the picture in sight, and the help folds open under short heads', async () => {
  assert.ok(parseFloat(/min\((\d+)vh/.exec(css('.sheet', 'max-height'))[1]) <= 55);
  const app = await launch();
  for (const id of ['#keys', '#more', '#send']) assert.ok(!app.$(id).classList.contains('tall'), id);
  const folds = app.document.querySelectorAll('#help details');
  assert.deepEqual(folds.map(d => d.querySelector('summary').textContent), ['Touching the picture', 'Trackpad', 'Keys', 'Sending and getting', 'Sound', 'Trouble']);
  assert.deepEqual(folds.map(d => d.hasAttribute('open')), [true, false, false, false, false, false]);
});
test('102: what a thumb has to hit is 44 px', () => {
  const tall = sel => Math.max(...['height', 'min-height'].map(p => parseFloat(css(sel, p)) || 0));
  for (const sel of ['.cap', '.seg button', '.swatches button']) assert.ok(tall(sel) >= 44, sel);
  for (const sel of ['.close::after', '#strip .cap::after']) assert.match(css(sel, 'inset') || '', /^-\d/, sel);
});
