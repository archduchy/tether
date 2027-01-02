// static/extras.js: Send, Windows, the keys of the program in front and the PC buttons, against a stub of the /pc routes.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { launch as plain, STATIC } from './harness.mjs';

const read = f => fs.readFileSync(path.join(STATIC, f), 'utf8');
const RECT = { x: 0.25, y: 0.25, w: 0.5, h: 0.5 };
const WINDOWS = [
  { id: 11, title: '<b>main.py</b> - project', app: 'editor', name: 'VS Code', active: true, min: false },
  { id: 22, title: 'Inbox', app: 'browser', name: 'Chrome', active: false, min: true },
];
// An upload that the test moves along by hand
class Xhr {
  static all = [];
  constructor() { this.upload = {}; this.head = {}; this.status = 0; this.responseText = ''; Xhr.all.push(this); }
  open(method, url) { Object.assign(this, { method, url }); }
  setRequestHeader(k, v) { this.head[k] = v; }
  send(body) { this.body = body; }
  abort() { this.aborted = true; if (this.onabort) this.onabort(); }
  progress(loaded) { this.upload.onprogress({ loaded }); }
  answer(status, body) { this.status = status; this.responseText = JSON.stringify(body); this.onload(); }
}
// asked: every /pc request. pc: other answers than the usual ones
async function launch({ pc = {}, meta = { pc: true }, ...opt } = {}) {
  Xhr.all = [];
  const asked = [], answers = {
    'clipboard/get': { text: 'from <i>the</i> PC', cut: false }, 'clipboard/set': { ok: true }, windows: { windows: WINDOWS }, window: { ok: true },
    'front-rect': RECT, power: { ok: true }, screenshot: { png: true }, 'open-folder': { ok: true }, ...pc };
  const routes = { ...opt.routes };
  for (const name of Object.keys(answers)) routes['pc/' + name] = async req => {
    asked.push({ name, body: req.json, app });
    const a = answers[name]; return typeof a === 'function' ? a(req.json) : a;
  };
  let app;
  app = await plain({ ...opt, routes, pc: { meta }, XMLHttpRequest: Xhr, src: read('app.js') + '\n' + read('extras.js'), before: a => {
    a.globals.File = class { constructor(parts, name, o = {}) { Object.assign(this, { parts, name, type: o.type }); } };
    if (opt.before) opt.before(a);
  } });
  await app.run(50);
  app.asked = asked; app.last = name => asked.filter(q => q.name === name).at(-1);
  return app;
}
const err = (error, status = 409) => ({ status, body: { error } });
const front = (app, kind, name) => app.get(`front = ${JSON.stringify({ t: 'front', app: kind, name })}; extras.front()`);
const label = (app, id) => app.$(id).querySelector('span').textContent;
async function choose(app, ...files) { app.$('#fileIn').files = files.map(([name, size]) => ({ name, size })); app.$('#fileIn').onchange(); await app.run(10); }
const bodyOf = app => app.last('clipboard/set').body;

// ------------------------------------------------------------ what is there at all
test('nothing of it shows when the PC has none of it; view only leaves the screenshot', async () => {
  const none = await launch({ meta: {} });
  for (const id of ['#sendBtn', '#winBtn', '#powerGroup', '#appKeys']) assert.equal(none.$(id).hidden, true, id);
  const view = await launch({ meta: { pc: false, ro: true } });
  front(view, 'browser', 'Chrome');
  for (const id of ['#winBtn', '#powerGroup', '#appKeys', '#textGroup', '#clipBtn', '#fileGroup']) assert.equal(view.$(id).hidden, true, id);
  assert.equal(view.$('#sendBtn').hidden, false); assert.equal(label(view, '#sendBtn'), 'Capture');
  await view.press('#sendBtn'); await view.press('#shotBtn'); await view.run(20);
  assert.equal(view.$('#shotOut').hidden, false);
});
test('seven buttons in the dock, each with a name', async () => {
  const app = await launch();
  const tools = app.document.querySelectorAll('#dock .tool').filter(b => !b.hidden);
  assert.deepEqual(tools.map(b => b.querySelector('span').textContent), ['Touch', 'Type', 'Keys', 'Send', 'Sound', 'Settings', 'Hide bar']);
  await app.press('#sendBtn');
  assert.equal(app.get('sheet'), 'send'); assert.equal(app.$('#sendBtn').getAttribute('aria-expanded'), 'true');
});

// ------------------------------------------------------------ text to the PC
test('Send: paste, paste with Enter, clipboard only; the box empties once the PC has it', async () => {
  const app = await launch(); await app.press('#sendBtn');
  assert.equal(app.$('#pasteBtn').disabled, true);
  for (const [id, paste, enter] of [['#pasteBtn', true, false], ['#pasteEnterBtn', true, true], ['#putBtn', false, false]]) {
    await app.type('#sendBox', 'hello'); assert.equal(app.$(id).disabled, false);
    await app.press(id); await app.run(20);
    assert.deepEqual({ ...bodyOf(app) }, { text: 'hello', paste, enter });
    assert.equal(app.$('#sendBox').value, ''); assert.equal(app.$(id).disabled, true);
  }
});
test('Send: curly quotes become straight ones in code, and stay in a letter', async () => {
  const app = await launch(); await app.press('#sendBtn');
  for (const [kind, name, want] of [['terminal', 'Terminal', '"a"'], ['browser', 'Chrome', '“a”']]) {
    front(app, kind, name); await app.type('#sendBox', '“a”'); await app.press('#pasteBtn'); await app.run(20);
    assert.equal(bodyOf(app).text, want, kind);
  }
});
test('Send: the draft outlives an error, a lost connection and a restarted PC, is never stored, and goes at sign-out', async () => {
  let answer = err('locked');
  const app = await launch({ pc: { 'clipboard/set': () => answer }, routes: { logout: {} } });
  await app.press('#sendBtn'); await app.type('#sendBox', 'my draft'); await app.press('#pasteBtn'); await app.run(20);
  assert.equal(app.$('#sendBox').value, 'my draft'); assert.match(app.status, /locked/i);
  app.get('drop(ws)'); await app.run(3000);
  assert.equal(app.$('#sendBox').value, 'my draft');
  app.get("showLogin('Signed out.')"); await app.run(1000);
  assert.equal(app.$('#sendBox').value, 'my draft', 'the PC was only restarted');
  assert.ok(![...app.get('[...mem.values()]'), app.get('JSON.stringify(localStorage)') || ''].join().includes('my draft'));
  app.get('extras.signedOut(true)');
  assert.equal(app.$('#sendBox').value, '');
});
test('401 leads to the sign-in page, a dead network says so', async () => {
  const app = await launch({ pc: { 'clipboard/get': err('sign_in', 401) } });
  await app.press('#sendBtn'); await app.press('#clipBtn'); await app.run(50);
  assert.ok(app.onLogin); assert.equal(app.$('#clipOut').hidden, true);
  const off = await launch({ pc: { 'clipboard/get': () => { throw new Error('no network'); } } });
  await off.press('#sendBtn'); await off.press('#clipBtn'); await off.run(50);
  assert.match(off.status, /Cannot reach the PC/);
});
test('Send says which way: two heads, whole names on the buttons, and no old name of Tether', async () => {
  const app = await launch(); await app.press('#sendBtn');
  assert.equal(app.$('#sendTitle').textContent, 'Send and get');
  assert.deepEqual(app.document.querySelectorAll('#send h3').filter(h => h.shown).map(h => h.textContent), ['To the PC', 'From the PC']);
  const at = id => app.document.querySelectorAll('#send .group, #send button').findIndex(n => n.id === id);
  assert.ok(at('fileBtn') < at('clipBtn'), 'files go to the PC: above what comes from it');
  assert.deepEqual(['#fileBtn', '#folderBtn', '#fromBtn'].map(b => app.$(b).textContent), ['Choose photos or files', 'Open the folder on the PC', 'Paste from iPhone']);
  assert.match(app.$('#fileGroup .note').textContent, /Tether's folder in Downloads on the PC/); assert.doesNotMatch(app.$('#send').textContent, /PhoneRemote/);
  await app.press('#keysBtn'); await app.press('#winBtn'); await app.run(50);
  assert.equal(app.document.querySelectorAll('#winList .cap use')[0].getAttribute('href'), '#i-zoom');
});
test('Keys stand in the order of use', async () => {
  const app = await launch(); front(app, 'browser', 'Chrome'); await app.press('#keysBtn');
  assert.deepEqual(app.document.querySelectorAll('#keys h3').filter(h => h.shown).map(h => h.textContent),
    ['Keys', 'Move', 'Add to the next key or tap', 'Chrome', 'Your shortcuts', 'Shortcuts', 'Sound and media', 'F keys', 'Mouse']);
  assert.deepEqual(app.document.querySelectorAll('#keys .row.n5 [data-k]').map(b => b.dataset.k), ['esc', 'enter', 'tab', 'backspace', 'delete']);
});
test('while the PC is gone Send, Windows and Lock do nothing but say so, now and later; what is written stays', async () => {
  const MISSED = "That didn't reach the PC and won't be sent later", app = await launch(), note = () => (app.$('#goneNote').shown ? app.$('#goneNote').textContent : '');
  await app.press('#sendBtn'); await app.type('#sendBox', 'hello'); await choose(app, ['a.jpg', 10]);
  Xhr.all[0].onerror(); await app.run(10);   // the PC was still there: it can be sent again by hand
  app.pc.up = false; app.ws.end(1006); await app.run(500);
  const n = app.asked.length;
  let picked = 0; app.$('#fileIn').click = () => { picked++; };
  const try1 = async (b, times = 1) => { app.get('noticeUntil = 0; updateStatus()'); for (let i = 0; i < times; i++) { await app.press(b); await app.run(500); } assert.equal(note(), MISSED, b); };
  for (const b of ['#pasteBtn', '#pasteEnterBtn', '#putBtn', '#fromBtn', '#clipBtn', '#shotBtn', '#folderBtn', '#fileBtn', '#fileList button']) await try1(b);
  await app.press('#keysBtn'); await try1('#winBtn'); assert.equal(app.get('sheet'), 'keys');
  await app.press('#moreBtn'); await try1('[data-power="lock"]', 2);
  assert.equal(app.$('#sendBox').value, 'hello'); assert.equal(picked, 0);
  app.pc.up = true; await app.run(30000);
  assert.equal(app.ws.readyState, 1); assert.deepEqual(app.asked.slice(n).map(q => q.name), []); assert.equal(Xhr.all.length, 1);
});
test('writing in Send: the bars make room, the sheet lies on the phone keyboard', async () => {
  const app = await launch({ width: 393, height: 852 });
  await app.press('#sendBtn'); app.$('#sendBox').focus();
  Object.assign(app.globals.visualViewport, { height: 517, offsetTop: 0 }); app.get('layout()'); await app.run(50);
  assert.equal(app.$('#dock').hidden, true); assert.equal(app.$('#clicks').hidden, true);
  assert.equal(app.$('html').style.getPropertyValue('--bottom'), '335px');
  assert.equal(app.get('sheet'), 'send');
  app.$('#sendBox').blur(); app.globals.visualViewport.height = 852; app.get('layout()'); await app.run(50);
  assert.equal(app.$('#dock').hidden, false);
});

// ------------------------------------------------------------ from the PC
test('clipboard: shown as text, copied inside a second tap, gone when Send closes', async () => {
  const app = await launch(); let inTap = null;
  const was = app.globals.navigator.clipboard.writeText;
  app.globals.navigator.clipboard.writeText = t => { inTap = app.tapping; return was(t); };
  await app.press('#sendBtn'); await app.press('#clipBtn'); await app.run(20);
  assert.equal(app.$('#clipText').textContent, 'from <i>the</i> PC'); assert.equal(app.$('#clipText').children.length, 0);
  assert.equal(app.copied, undefined, 'nothing is copied outside a tap');
  await app.press('#copyBtn'); await app.run(20);
  assert.ok(inTap, 'inside the tap'); assert.equal(app.copied, 'from <i>the</i> PC');
  await app.press('#send [data-close]'); await app.run(1000);
  assert.equal(app.$('#clipText').textContent, ''); assert.equal(app.$('#clipOut').hidden, true);
});
test('clipboard: without the clipboard API (http) there is no Copy button but a hint; empty and cut say so', async () => {
  let answer = { text: 'abc', cut: true };
  const app = await launch({ pc: { 'clipboard/get': () => answer }, before: a => { delete a.globals.navigator.clipboard; } });
  await app.press('#sendBtn'); await app.press('#clipBtn'); await app.run(20);
  assert.equal(app.$('#copyBtn').hidden, true); assert.match(app.$('#clipNote').textContent, /first 100,000.*Touch and hold/);
  answer = { text: '', cut: false }; await app.press('#clipBtn'); await app.run(20);
  assert.match(app.$('#clipNote').textContent, /no text/i); assert.equal(app.$('#clipText').hidden, true);
});
test('Get clipboard and Screenshot say that they are at it, and their old word comes back, also after an error', async () => {
  let give, fail; const app = await launch({ pc: { 'clipboard/get': () => new Promise(r => { give = r; }), screenshot: () => new Promise((r, j) => { fail = j; }) } });
  await app.press('#sendBtn'); await app.press('#clipBtn'); await app.run(20); assert.equal(label(app, '#clipBtn'), 'Getting…');
  give({ text: 'x', cut: false }); await app.run(20); assert.equal(label(app, '#clipBtn'), 'Get clipboard');
  await app.press('#shotBtn'); await app.run(20); assert.equal(label(app, '#shotBtn'), 'Getting…');
  fail(new Error('no network')); await app.run(20); assert.equal(label(app, '#shotBtn'), 'Screenshot'); assert.match(app.status, /Cannot reach the PC/);
});
test('clipboard and screenshot take turns; a picture that is asked away before it is ready does not come', async () => {
  const app = await launch(); let ready; const hidden = () => ['#clipOut', '#shotOut'].map(q => app.$(q).hidden);
  await app.press('#sendBtn');
  for (let i = 0; i < 2; i++) {
    await app.press('#clipBtn'); await app.run(600); assert.deepEqual(hidden(), [false, true]);
    await app.press('#shotBtn'); await app.run(600); assert.deepEqual(hidden(), [true, false]);
  }
  app.$('#shotPic').decode = () => new Promise((r, j) => { ready = j; });
  await app.press('#shotBtn'); await app.run(20); assert.deepEqual(hidden(), [true, true], 'waits for its height');
  await app.press('#clipBtn'); await app.run(20); app.globals.URL.createObjectURL = () => 'blob:y'; ready(new Error('EncodingError')); await app.run(600);
  assert.deepEqual(hidden(), [false, true]);
});
test('an answer that comes after Send was closed is thrown away', async () => {
  let give; const app = await launch({ pc: { 'clipboard/get': () => new Promise(r => { give = r; }) } });
  await app.press('#sendBtn'); await app.press('#clipBtn'); await app.press('#send [data-close]'); await app.run(1000);
  give({ text: 'late', cut: false }); await app.run(50);
  assert.equal(app.$('#clipText').textContent, ''); assert.equal(app.$('#clipOut').hidden, true);
});
test('screenshot: fetched and shown first, shared inside the next tap', async () => {
  const shared = []; let app;
  app = await launch({ before: a => Object.assign(a.globals.navigator, { canShare: () => true, share: async d => { shared.push([a.tapping, d.files[0].name]); } }) });
  await app.press('#sendBtn'); await app.press('#shotBtn'); await app.run(20);
  assert.equal(app.last('screenshot').body.mon, 0); assert.equal(shared.length, 0);
  assert.equal(app.$('#shotPic').src, 'blob:x');
  await app.press('#shareBtn');
  assert.ok(shared[0][0], 'inside the tap'); assert.match(shared[0][1], /^PC \d{4}-\d\d-\d\d \d{1,2}\.\d\d\.\d\d [AP]M\.png$/);
  const old = await launch(); await old.press('#sendBtn'); await old.press('#shotBtn'); await old.run(20);
  assert.equal(old.$('#shareBtn').textContent, 'Save picture'); assert.match(old.$('#shotNote').textContent, /touch and hold/);
});

// ------------------------------------------------------------ files
test('files go one after another, with progress on the row and on the dock button', async () => {
  const app = await launch(); await app.press('#sendBtn');
  await choose(app, ['a b.jpg', 1000], ['Ünï\ud800.txt', 3000]);
  assert.equal(Xhr.all.length, 1, 'one at a time');
  const [one] = Xhr.all;
  assert.equal(one.url, 'pc/upload'); assert.equal(one.head['X-File-Name'], 'a%20b.jpg');
  one.progress(500);
  assert.equal(label(app, '#sendBtn'), '12%'); assert.equal(app.$('#fileList [role="progressbar"]').getAttribute('aria-valuenow'), '50');
  await app.press('#send [data-close]'); one.answer(200, { name: 'a b.jpg', size: 1000 }); await app.run(10);
  assert.equal(Xhr.all.length, 2, 'the next one goes with the sheet closed');
  assert.equal(decodeURIComponent(Xhr.all[1].head['X-File-Name']), 'Ünï_.txt', 'half an emoji does not stop it');
  Xhr.all[1].answer(200, {}); await app.run(10);
  assert.equal(label(app, '#sendBtn'), 'Send'); assert.match(app.status, /2 files are on the PC/);
});
test('files: stop one, send it again, too large ones are not even tried', async () => {
  const app = await launch(); await app.press('#sendBtn');
  await choose(app, ['a', 1000], ['b', 1000], ['big', 3 * 1024 ** 3]);
  const row = i => app.document.querySelectorAll('#fileList li')[i];
  await app.press(row(0).querySelector('button')); await app.run(10);
  assert.ok(Xhr.all[0].aborted); assert.equal(row(0).querySelector('small').textContent, 'Stopped');
  assert.equal(Xhr.all.length, 2); Xhr.all[1].answer(507, { error: 'disk_full' }); await app.run(10);
  assert.match(row(1).querySelector('small').textContent, /disk is full/); assert.match(row(2).querySelector('small').textContent, /Larger than 2 GB/);
  assert.equal(Xhr.all.length, 2); assert.match(app.status, /2 of 2 files did not arrive/);
  await app.run(400); await app.press(row(0).querySelector('button')); await app.run(10);
  assert.equal(Xhr.all.length, 3); assert.equal(Xhr.all[2].body.name, 'a');
  Xhr.all[2].answer(200, {}); await app.run(10); assert.match(app.status, /a is on the PC/);
});
test('files: one without the "from the internet" mark, and a piece left behind, are said', async () => {
  const app = await launch(); await app.press('#sendBtn'); await choose(app, ['a', 1000]);
  Xhr.all[0].answer(200, { name: 'a', size: 1000, unmarked: true }); await app.run(10);
  assert.match(app.status, /a is on the PC\. .*mark/); assert.match(app.$('#fileList small').textContent, /On the PC, 1 KB\. .*mark/);
  await choose(app, ['b', 1000]); Xhr.all[1].answer(507, { error: 'disk_full', left: true }); await app.run(10);
  assert.match(app.$('#fileList small').textContent, /disk is full\. A piece of it is still on the PC/);
  await app.run(400); await app.press('#fileList button'); await app.run(10); Xhr.all[2].answer(200, {}); await app.run(10);
  assert.equal(app.$('#fileList small').textContent, 'On the PC, 1 KB');
});
test('files: a double tap on Stop stops, and does not send it again', async () => {
  const app = await launch(); await app.press('#sendBtn'); await choose(app, ['a', 1000]);
  const b = app.$('#fileList button');
  await app.press(b); await app.run(40); await app.press(b); await app.run(10);
  assert.equal(Xhr.all.length, 1); assert.equal(app.$('#fileList small').textContent, 'Stopped');
  await app.run(400); await app.press(b); await app.run(10); assert.equal(Xhr.all.length, 2);
  await app.run(400); Xhr.all[1].answer(429, { error: 'busy' }); await app.run(20);   // tried again by itself: Stop works at once
  await app.press(b); await app.run(3000);
  assert.equal(Xhr.all.length, 2); assert.equal(app.$('#fileList small').textContent, 'Stopped');
});
test('files: a busy PC and lost Wi-Fi are waited for, a silent one is given up', async () => {
  const app = await launch(); await app.press('#sendBtn'); await choose(app, ['a', 1000]);
  Xhr.all[0].answer(429, { error: 'busy' }); await app.run(100); assert.equal(Xhr.all.length, 1);
  await app.run(2100); assert.equal(Xhr.all.length, 2, 'asked again');
  app.get('var realOnline = ws; ws = null'); Xhr.all[1].onerror(); app.get('ws = realOnline'); await app.run(2100);
  assert.equal(Xhr.all.length, 3, 'the network was gone, not the file');
  await app.run(61000); assert.ok(Xhr.all[2].aborted); assert.match(app.$('#fileList small').textContent, /broke off/);
});
test('files: signing out stops them; they can be sent again, but not after a sign-out by hand', async () => {
  const app = await launch(); await app.press('#sendBtn'); await choose(app, ['a', 1000], ['b', 1000]);
  app.get("showLogin('Signed out.')"); await app.run(1000);
  assert.ok(Xhr.all[0].aborted); assert.equal(Xhr.all.length, 1); assert.equal(app.$('#fileList').children.length, 2);
  app.get('extras.signedOut(true)'); assert.equal(app.$('#fileList').children.length, 0);
});

// ------------------------------------------------------------ windows
test('Windows: listed as text; a tap raises one and closes the sheet', async () => {
  const app = await launch(); await app.press('#keysBtn'); await app.press('#winBtn'); await app.run(500);
  assert.equal(app.get('sheet'), 'windows'); assert.equal(app.$('#winNote').hidden, true);
  const names = app.document.querySelectorAll('#winList .win');
  assert.deepEqual(names.map(b => b.querySelector('b').textContent), ['<b>main.py</b> - project', 'Inbox']);
  assert.deepEqual(names.map(b => b.querySelector('small').textContent), ['VS Code · in front', 'Chrome · minimised']);
  await app.press(names[1]); await app.run(20);
  assert.equal(app.last('window').body.id, 22); assert.equal(app.get('sheet'), ''); assert.equal(app.last('front-rect'), undefined);
});
test('Windows: refused by Windows, the sheet stays; the list follows the program in front', async () => {
  let list = WINDOWS; const app = await launch({ pc: { window: { ok: false }, windows: () => ({ windows: list }) } });
  await app.press('#keysBtn'); await app.press('#winBtn'); await app.run(500);
  await app.press('#winList .win'); await app.run(20);
  assert.equal(app.get('sheet'), 'windows'); assert.match(app.status, /did not bring it/);
  list = [WINDOWS[1]]; front(app, 'browser', 'Chrome'); await app.run(260);
  assert.equal(app.document.querySelectorAll('#winList li').length, 1);
  const n = app.asked.filter(q => q.name === 'window').length;
  await app.press('#winList .win'); assert.equal(app.asked.filter(q => q.name === 'window').length, n, 'the row under the finger had just changed');
  await app.run(400); await app.press('#winList .win'); await app.run(10); assert.equal(app.last('window').body.id, 22);
});
test('a late answer closes its own sheet, not the one opened meanwhile', async () => {
  const slow = value => () => new Promise(done => { answer = () => done(value); }); let answer;
  for (const [route, value, open, button] of [['window', { ok: true }, 'windows', '#winList .win'], ['window', { ok: true }, 'windows', '#winList .cap'],
    ['front-rect', RECT, 'windows', '#lookBtn'], ['open-folder', { ok: true }, 'send', '#folderBtn']]) {
    const app = await launch({ pc: { [route]: slow(value) } });
    app.get(`showSheet('${open}')`); await app.run(500);
    await app.press(button); await app.run(500);
    await app.press('#keysBtn'); await app.run(300); assert.equal(app.get('sheet'), 'keys');
    answer(); await app.run(500);
    assert.equal(app.get('sheet'), 'keys', button);
    app.get(`showSheet('${open}')`); await app.run(900); await app.press(button); await app.run(50); answer(); await app.run(500);
    assert.equal(app.get('sheet'), '', button);
  }
});
test('Zoom to window: it fills the stage and is in its middle', async () => {
  const app = await launch({ width: 852, height: 393 });
  await app.press('#keysBtn'); await app.press('#winBtn'); await app.run(500);
  await app.press('#winList .cap'); await app.run(500);
  const g = app.get('(() => { const g = geom(); return { ...g, zoom, SW, SH }; })()');
  assert.ok(Math.abs(g.ox + 0.5 * g.pw - g.SW / 2) < 1 && Math.abs(g.oy + 0.5 * g.ph - g.SH / 2) < 1);
  assert.ok(RECT.w * g.pw <= g.SW + 1 && RECT.h * g.ph <= g.SH + 1); assert.ok(Math.abs(g.zoom - 2) < 0.01);
  assert.equal(app.get('sheet'), '');
});
test('Zoom to window: on another screen, that screen first', async () => {
  const app = await launch({ meta: { pc: true, count: 2, mon: 0 }, pc: { 'front-rect': b => (b.mon === 1 ? RECT : err('elsewhere')) } });
  await app.press('#keysBtn'); await app.press('#winBtn'); await app.run(500); await app.press('#lookBtn'); await app.run(20);
  assert.equal(app.sent('monitor').at(-1).i, 1); assert.equal(app.get('zoom'), 1); assert.match(app.status, /screen 2/);
  app.get('onMeta({ ...meta, mon: 1 })'); assert.ok(app.get('zoom') > 1.5);
  const none = await launch({ pc: { 'front-rect': err('elsewhere') } });
  await none.press('#keysBtn'); await none.press('#winBtn'); await none.run(500); await none.press('#lookBtn'); await none.run(20);
  assert.match(none.status, /No window in front/);
});

// ------------------------------------------------------------ keys of the program in front
test('Keys follow the program in front', async () => {
  const app = await launch();
  const names = () => app.document.querySelectorAll('#appRow .cap').map(b => b.textContent);
  front(app, 'studio', 'Roblox Studio'); assert.equal(app.$('#appName').textContent, 'Roblox Studio'); assert.equal(app.$('#appKeys').hidden, false);
  await app.press('#keysBtn'); await app.press('#appRow [data-k="shift+f5"]');
  assert.deepEqual([...app.sent('combo').at(-1).keys], ['shift', 'f5']);
  front(app, 'browser', 'Chrome'); assert.ok(names().includes('Reopen tab'));
  const tabs = app.document.querySelectorAll('#appRow .cap').filter(b => b.querySelector('use')).map(b => [b.textContent, b.getAttribute('aria-label'), b.querySelector('use').getAttribute('href')]);
  assert.deepEqual(tabs, [['Tab', 'Tab, previous', '#i-back'], ['Tab', 'Tab, next', '#i-next']]);
  const n = app.sent('combo').length;
  await app.press('#appRow [data-k="ctrl+w"]'); assert.equal(app.sent('combo').length, n, 'the keys changed under the finger');
  await app.run(400); await app.press('#appRow [data-k="ctrl+w"]'); assert.equal(app.sent('combo').length, n + 1);
  front(app, 'terminal', 'WezTerm'); assert.equal(app.$('#appName').textContent, 'WezTerm'); assert.ok(names().includes('Stop'));
  front(app, 'other', '<b>x</b>'); assert.equal(app.$('#appKeys').hidden, true); assert.equal(names().length, 0);
});
// The key names server.py can press
function pcKeys() {
  const py = fs.readFileSync(path.join(STATIC, '..', 'server.py'), 'utf8');
  const vk = new Set([...py.slice(py.indexOf('VK = {'), py.indexOf('EXTENDED =')).matchAll(/"(\w+)": 0x/g)].map(m => m[1]));
  for (let i = 1; i <= 12; i++) vk.add('f' + i);
  return k => vk.has(k) || /^[a-z0-9]$/.test(k);
}
test('every key in the sets is one the PC knows', async () => {
  const knows = pcKeys(), src = read('extras.js'), bad = [];
  let n = 0;
  for (const [, text] of src.slice(src.indexOf('const WEB = '), src.indexOf('const setFor')).matchAll(/'([^'\n]+ [^'\n]+)'/g)) {
    if (!text.includes('|')) continue;
    for (const p of text.split('|').filter(Boolean)) for (const k of p.slice(p.lastIndexOf(' ') + 1).split('+')) { n++; if (!knows(k)) bad.push(p); }
  }
  assert.ok(n > 150, 'they were found'); assert.deepEqual(bad, []);
});
const trackKeys = pcKeys();
test('every key on a button of the page is one the PC knows', async () => {
  const names = [...read('index.html').matchAll(/data-k="([^"]+)"/g)].flatMap(m => m[1].split('+'));
  assert.deepEqual(names.filter(k => !trackKeys(k)), []);
});
test('every set has 6 to 10 keys, none twice', async () => {
  const app = await launch(), src = read('extras.js');
  for (const [, name] of src.slice(src.indexOf('const KEYS = {'), src.indexOf('const setFor')).matchAll(/^\s+'([^']+)':|', '([^']+)':/gm)) {
    if (!name) continue;
    front(app, /Terminal/.test(name) ? 'terminal' : 'x', name);
    const b = app.document.querySelectorAll('#appRow .cap'), keys = b.map(x => x.dataset.k);
    assert.ok(b.length >= 6 && b.length <= 10, `${name}: ${b.length}`); assert.equal(new Set(keys).size, keys.length, name);
  }
});

// ------------------------------------------------------------ this PC
test('Lock, Screens off, Sleep: only after a second, separate tap', async () => {
  const app = await launch(); await app.press('#moreBtn');
  const lock = '[data-power="lock"]', n = () => app.asked.filter(q => q.name === 'power').length;
  await app.press(lock); assert.equal(n(), 0); assert.equal(label(app, lock), 'Tap again'); assert.match(app.$('#powerNote').textContent, /cannot unlock/);
  await app.press(lock); assert.equal(n(), 0, 'a double tap is not a confirmation');
  await app.run(400); await app.press('[data-power="sleep"]'); assert.equal(n(), 0, 'another button starts over'); assert.equal(label(app, lock), 'Lock');
  await app.run(4100); assert.equal(label(app, '[data-power="sleep"]'), 'Sleep'); await app.press('[data-power="sleep"]'); assert.equal(n(), 0, 'too late');
  await app.press('#more [data-close]'); await app.press('#moreBtn'); await app.press('[data-power="sleep"]'); assert.equal(n(), 0, 'closing disarms');
  await app.run(400); await app.press('[data-power="sleep"]'); await app.run(20); assert.equal(n(), 1); assert.equal(app.last('power').body.do, 'sleep');
});
test('previous and next track', async () => {
  const app = await launch(); await app.press('#keysBtn');
  for (const k of ['prevtrack', 'nexttrack']) {
    assert.ok(app.$(`#keys [data-k="${k}"]`).getAttribute('aria-label')); await app.press(`#keys [data-k="${k}"]`);
    assert.equal(app.sent('key').at(-1).key, k);
  }
});
test('extras.js comes last in the page and is handed out; text of the PC never becomes HTML', () => {
  assert.match(read('index.html'), /app\.js"><\/script>\s*<script src="extras\.js"><\/script>/);
  assert.match(fs.readFileSync(path.join(STATIC, '..', 'server.py'), 'utf8'), /PUBLIC_FILES = \{[^}]*"extras\.js"/);
  assert.doesNotMatch(read('extras.js'), /innerHTML|insertAdjacentHTML|outerHTML|localStorage/);
  assert.deepEqual(read('extras.js').match(/store\([^,]*/g), ["store('own'"], 'only the own shortcut buttons are kept on the phone');
});

// ------------------------------------------------------------ own shortcut buttons
const ownRow = app => app.$('#ownRow').querySelectorAll('button').map(b => [b.textContent, b.dataset.k]);
async function make(app, mods, key, name = '') {
  if (app.get('sheet') !== 'own') await app.press('#ownBtn');
  for (const m of mods) await app.press(`[data-own="${m}"]`);
  app.$('#ownKey').value = key; await app.fire('#ownKey', 'change'); app.$('#ownName').value = name;
}
test('own shortcuts: choose keys, name it, press it, take it away; kept on the phone only', async () => {
  const app = await launch(); await app.press('#keysBtn');
  assert.equal(app.$('#ownGroup').hidden, false); assert.deepEqual(ownRow(app), []);
  await app.press('#ownBtn'); assert.equal(app.get('sheet'), 'own'); assert.equal(app.$('#ownAdd').disabled, true);
  await make(app, ['shift', 'ctrl'], 't', '  <b>Tab back</b>  '); assert.match(app.$('#ownNote').textContent, /Presses Ctrl\+Shift\+T\./);
  await app.press('#ownAdd'); assert.equal(app.get('sheet'), 'keys');
  assert.deepEqual(ownRow(app), [['<b>Tab back</b>'.slice(0, 14), 'ctrl+shift+t']]); assert.equal(app.$('#ownRow').querySelectorAll('b').length, 0);
  const before = app.asked.length; await app.press('#ownRow button');
  assert.deepEqual([...app.sent('combo').at(-1).keys], ['ctrl', 'shift', 't']); assert.equal(app.asked.length, before, 'nothing of it goes to the PC but the keys');
  await make(app, [], 'f5'); await app.press('#ownAdd'); await app.run(500); await app.press('#ownRow button:not([data-k*="+"])'); assert.equal(app.sent('key').at(-1).key, 'f5');
  assert.deepEqual(JSON.parse(app.get("load('own')")).map(o => o.keys), ['ctrl+shift+t', 'f5']);
  await app.press('#ownBtn'); await app.run(500); const rm = () => app.$('#ownList').querySelector('button');
  rm().click(); rm().click(); assert.deepEqual(ownRow(app).map(o => o[1]), ['f5'], 'a second tap right after it does not take the next one too');
  await app.run(500); rm().click(); assert.deepEqual(ownRow(app), []); assert.equal(app.$('#ownHave').hidden, true); assert.equal(app.get("load('own')"), '[]');
});
test('own shortcuts: a sign key goes out as a combination, alone too, for the PC to find in its layout', async () => {
  const app = await launch(); await app.press('#keysBtn');
  await make(app, ['ctrl'], '/'); assert.match(app.$('#ownNote').textContent, /Presses Ctrl\+\/\./); await app.press('#ownAdd'); await app.run(500);
  await app.press('#ownRow button'); assert.deepEqual([...app.sent('combo').at(-1).keys], ['ctrl', '/']);
  const again = await launch({ storage: { own: '[{"name":"Zoom","keys":"ctrl+="},{"name":"Cut","keys":"["}]' } }); assert.deepEqual(ownRow(again).map(o => o[1]), ['ctrl+=', '[']);
});
test('own shortcuts: twelve at most, none twice, and not what Windows takes only from a real keyboard', async () => {
  const app = await launch(); await app.press('#keysBtn');
  for (let i = 1; i <= 12; i++) { await make(app, [], 'f' + i); await app.press('#ownAdd'); }
  assert.equal(ownRow(app).length, 12); await make(app, [], 'a'); assert.equal(app.$('#ownAdd').disabled, true); assert.match(app.$('#ownNote').textContent, /all 12/);
  app.$('#ownAdd').onclick(); assert.equal(ownRow(app).length, 12);
  await app.run(500); app.$('#ownList').querySelector('button').click();
  await make(app, [], 'f2'); assert.equal(app.$('#ownAdd').disabled, true); assert.match(app.$('#ownNote').textContent, /already/);
  await make(app, ['ctrl', 'alt'], 'delete'); assert.equal(app.$('#ownAdd').disabled, true); assert.match(app.$('#ownNote').textContent, /real keyboard/);
});
test('own shortcuts: only keys the PC knows; damaged or made-up entries in the storage are left out', async () => {
  const good = { name: 'Good', keys: 'ctrl+alt+k' };
  const own = JSON.stringify([good, null, 5, {}, { name: 'x' }, { name: '', keys: 'a' }, { name: 'cmd', keys: 'calc.exe' }, { name: 'text', keys: 'hello' }, { name: 'p', keys: 'toString' }, { name: 'o', keys: 'alt+ctrl+k' }, { name: 'd', keys: 'ctrl+ctrl+k' }, { name: 'm', keys: 'ctrl' }, { name: 'l', keys: ['a'] }]);
  assert.deepEqual(ownRow(await launch({ storage: { own } })), [['Good', 'ctrl+alt+k']]);
  for (const bad of ['{', 'null', '{"a":1}', '"x"']) assert.deepEqual(ownRow(await launch({ storage: { own: bad } })), [], bad);
  assert.equal(ownRow(await launch({ storage: { own: JSON.stringify(Array(40).fill(good)) } })).length, 12);
  const app = await launch(), keys = app.$('#ownKey').querySelectorAll('option').map(o => o.value).filter(Boolean);
  const server = fs.readFileSync(path.join(STATIC, '..', 'server.py'), 'utf8').match(/^VK = \{[\s\S]*?\}/m)[0];
  for (const k of ['/', '-', '=', '[', ']']) assert.ok(keys.includes(k), k);
  for (const k of keys) assert.ok(/^([a-z0-9]|f\d+|[-/=[\];',.\\`])$/.test(k) || server.includes(`"${k}"`), k);
});
test('own shortcuts are not there when the PC only lets the phone watch', async () => {
  const app = await launch({ meta: { pc: false, ro: true }, storage: { own: '[{"name":"A","keys":"a"}]' } }); assert.equal(app.$('#ownGroup').hidden, true);
});

test('a request says when it was made and by which page; one that came too late is told', async () => {
  const app = await launch({ pc: { power: err('late') } }); await app.press('#moreBtn'); await app.run(600);
  await app.press('[data-power="lock"]'); await app.run(600); await app.press('[data-power="lock"]'); await app.run(50);
  const req = app.requests.filter(r => r.url === 'pc/power').at(-1), [page, era, at] = req.headers['X-Page-Time'].split('.');
  assert.equal(page, app.ws.params.page); assert.equal(era, '0'); assert.equal(Number(at), req.at);
  assert.equal(app.status, "That reached the PC too late, so it wasn't done. Try again.");
});
