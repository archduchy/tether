import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { launch as plain, STATIC } from './harness.mjs';

const read = f => fs.readFileSync(path.join(STATIC, f), 'utf8');
const EVIL = '<img src=x onerror=alert(1)>';
const NOW = Date.UTC(2026, 11, 24, 12);   // the harness's clock
const pic = (id, more = {}) => ({ id, label: 'Version ' + id, about: '', film: false, sound: false, width: 1200, height: 800, small: true, verdict: '', notes: [], marks: [], ...more });
function boards() {
  return [
    { id: 'b1', project: 'Game', title: 'Menu ' + EVIL, question: 'Which one? ' + EVIL, made: NOW - 6e4, changed: NOW - 6e4, done: false, notes: [],
      items: [pic('1'), pic('2', { label: EVIL, about: 'warmer' }), pic('3', { film: true, sound: true, small: false })] },
    { id: 'b2', project: 'Logo', title: 'One picture', question: 'Good?', made: NOW - 864e5, changed: NOW - 864e5, done: false, notes: [], items: [pic('1')] },
    { id: 'b3', project: 'Game', title: 'Old one', question: 'Hm?', made: NOW - 9e8, changed: NOW - 4e8, done: true, notes: [{ n: 1, t: 1, words: 'nice' }], items: [pic('1', { verdict: 'yes' }), pic('2', { verdict: 'no' })] },
  ];
}
const no = (error, status, text) => ({ status, body: { error, ...(text ? { text } : {}) } });
async function launch({ on = true, ro = false, list = boards(), pc = {}, ...opt } = {}) {
  const asked = [], store = { on, rev: 5, list, n: 100, hold: null };
  const judged = b => b.items.filter(i => i.verdict).length;
  const full = b => JSON.parse(JSON.stringify({ ...b, judged: judged(b), last: b.last || 0 }));
  const short = b => ({ id: b.id, project: b.project, title: b.title, question: b.question, made: b.made, changed: b.changed, judged: judged(b), done: b.done, count: b.items.length,
    votes: Object.fromEntries(['yes', 'no', 'maybe'].map(v => [v, b.items.filter(i => i.verdict === v).length])),
    pictures: b.items.slice(0, 4).map(i => ({ item: i.id, film: i.film, small: i.small, verdict: i.verdict })), said: b.notes[0] ? b.notes[0].words : '' });
  const change = f => q => { const b = store.list.find(x => x.id === q.id); f(b, q); b.last = ++store.n; store.rev++; return { rev: store.rev, board: full(b) }; };
  const about = (b, id) => (id ? b.items.find(i => i.id === id) : b);
  const answers = {
    state: () => (store.on ? { on: true, rev: store.rev, open: store.list.filter(b => !b.done).length } : { on: false }),
    boards: () => ({ rev: store.rev, boards: store.list.map(short) }),
    board: q => { const b = store.list.find(x => x.id === q.id); return b ? { rev: store.rev, board: full(b) } : no('refused', 409, 'There is no board ' + q.id + '.'); },
    picture: q => ({ blob: `${q.id}/${q.item}/${q.small}` }),
    judge: change((b, q) => { about(b, q.item).verdict = q.verdict; }),
    say: change((b, q) => about(b, q.about).notes.push({ n: store.n + 1, t: NOW, words: q.words })),
    remove: change((b, q) => { for (const x of [b, ...b.items]) { x.notes = x.notes.filter(t => t.n !== q.n); if (x.marks) x.marks = x.marks.filter(t => t.n !== q.n); } }),
    undo: change(() => {}), done: change(b => { b.done = true; b.changed = NOW; }), ...pc };
  const routes = {};
  let app;
  for (const name of Object.keys(answers)) routes['pc/taste/' + name] = async req => {
    asked.push({ name, body: req.json, method: req.method });
    if (store.hold) await store.hold;
    return answers[name](req.json, store);
  };
  app = await plain({ ...opt, routes, pc: { meta: { pc: !ro, ro } }, src: ['app.js', 'extras.js', 'taste.js'].map(read).join('\n'), before: a => {
    a.urls = new Set(); let n = 0;
    a.globals.URL = Object.assign(URL, { createObjectURL: b => { const u = `blob:${++n}:${b.blob}`; a.urls.add(u); return u; }, revokeObjectURL: u => { a.urls.delete(u); } });
    if (opt.before) opt.before(a);
  } });
  await app.run(50);
  app.asked = asked; app.store = store; app.names = () => asked.map(q => q.name);
  app.wrote = () => asked.filter(q => !['state', 'boards', 'board', 'picture'].includes(q.name)).map(q => [q.name, q.body]);
  app.cards = () => app.document.querySelectorAll('.t-board');
  app.enter = async () => { if (!app.$('#tasteBtn').hidden) return app.press('#tasteBtn'); await app.press('#moreBtn'); await app.press('#tasteRow'); };
  app.open = async (k = 0) => { await app.enter(); await app.run(100); if (k !== null) { await app.press(app.cards()[k]); await app.run(200); } };
  app.at = () => app.document.querySelectorAll('.t-thumb').findIndex(t => t.getAttribute('aria-current') === 'true');
  app.lit = () => app.document.querySelectorAll('#tasteVotes button').filter(b => b.getAttribute('aria-pressed') === 'true').map(b => b.dataset.v);
  app.finger = (type, x, y, id = 1) => app.fire('#tasteStage', type, { pointerId: id, pointerType: 'touch', button: 0, clientX: x, clientY: y });
  app.swipe = async (from, to) => { await app.finger('pointerdown', from, 20); for (let i = 1; i <= 4; i++) { await app.run(16); await app.finger('pointermove', from + (to - from) * i / 4, 20); } await app.finger('pointerup', to, 20); await app.run(50); };
  return app;
}
const text = (app, sel) => app.$(sel).textContent;
const toast = app => app.get('notice');

test('without Overarch 2.0.0 nothing of it shows, and the rest works', async () => {
  for (const opt of [{ on: false }, { pc: { state: () => no('not found', 404) } }]) {
    const app = await launch(opt);
    assert.equal(app.$('#tasteBtn').hidden, true); assert.equal(app.$('#tasteRow').hidden, true); assert.equal(app.$('#taste').hidden, true);
    assert.deepEqual([...new Set(app.names())], ['state']);
    await app.press('#moreBtn'); assert.equal(app.get('sheet'), 'more');
    app.store.on = true; await app.run(61000);   // Overarch was updated meanwhile
    assert.equal(app.$('#tasteRow').hidden, !!opt.pc);
  }
});
test('the way in says how many boards wait, and asks seldom', async () => {
  const app = await launch();
  assert.equal(app.$('#tasteBtn').hidden, false); assert.equal(text(app, '#tasteNum'), '2');
  assert.equal(app.$('#tasteBtn').getAttribute('aria-label'), 'Taste, 2 boards to look at'); assert.equal(text(app, '#tasteNote'), '2 boards to look at');
  const was = app.asked.length; await app.run(60000);
  assert.ok(app.asked.length - was <= 3, 'three small questions a minute at most');
  app.store.list.forEach(b => { b.done = true; }); app.store.rev++; await app.run(20100);
  assert.equal(app.$('#tasteBtn').hidden, true, 'nothing waits: the bar has its room back'); assert.equal(app.$('html').classList.contains('t-eight'), false);
  assert.equal(app.$('#tasteRow').hidden, false, 'Settings keeps the way in');
  app.store.list[0].done = false; app.store.rev++; await app.run(20100);
  assert.equal(app.$('#tasteBtn').hidden, false); assert.equal(text(app, '#tasteNum'), '1');
  await app.hide(); const n = app.asked.length; await app.run(120000); assert.equal(app.asked.length, n, 'nothing while the phone is in the pocket');
});
test('Settings has a way in too (a small phone has no room in the dock), and the settings close', async () => {
  const app = await launch(); await app.press('#moreBtn'); await app.press('#tasteRow'); await app.run(100);
  assert.equal(app.get('sheet'), ''); assert.equal(app.$('#taste').hidden, false); assert.equal(app.cards().length, 3);
});
test('the list: what waits, then what is done; texts of a board never become HTML', async () => {
  const app = await launch(); await app.open(null);
  assert.deepEqual(app.cards().map(c => c.querySelector('b').textContent), ['Menu ' + EVIL, 'One picture', 'Old one']);
  const [a, b, c] = app.cards();
  assert.match(a.textContent, /3 pictures/); assert.match(a.querySelector('small').textContent, /^Game · Today \d+:\d\d (AM|PM)$/);
  assert.match(b.querySelector('small').textContent, /^Logo · Yesterday \d+:\d\d (AM|PM)$/); assert.match(b.textContent, /1 picture$/);
  assert.match(c.textContent, /“nice”/); assert.match(c.querySelector('small').textContent, /^Game · Dec \d+, \d+:\d\d (AM|PM)$/); assert.match(c.textContent, /1 yes1 no$/);
  assert.equal(a.querySelectorAll('img').length, 2, 'the two small pictures; the film without one is a sign'); assert.ok(a.querySelector('use[href="#i-video"]'));
  assert.ok(app.asked.filter(q => q.name === 'picture').every(q => q.body.small === true && Object.keys(q.body).length === 3));
  assert.doesNotMatch(read('taste.js'), /innerHTML|insertAdjacentHTML|outerHTML|document\.write|localStorage|sessionStorage|\bstore\(/);
});
test('nothing there yet, and nothing that waits', async () => {
  const app = await launch({ list: [] }); await app.open(null);
  assert.equal(text(app, '#tasteList'), 'No pictures to look at yet.');
  const list = Array.from({ length: 12 }, (_, k) => ({ ...boards()[2], id: 'd' + k })), two = await launch({ list }); await two.open(null);
  assert.match(text(two, '#tasteList'), /^Nothing waits for you\.Done/); assert.equal(two.cards().length, 9);
  await two.press('#tasteList .action'); assert.equal(two.cards().length, 12);
});
test('a board: nothing is chosen for him; a tap answers, another changes it, the same one takes it back', async () => {
  const app = await launch(); await app.open();
  assert.equal(app.$('#tasteBoard').hidden, false); assert.equal(text(app, '#tasteAsk'), 'Which one? ' + EVIL); assert.equal(text(app, '#tasteName'), '1 of 3 · Version 1');
  assert.deepEqual(app.lit(), []); assert.deepEqual(app.wrote(), []);
  assert.deepEqual(app.document.querySelectorAll('#tasteVotes button').map(b => b.textContent), ['Yes', 'No', 'Maybe']);
  await app.press('#tasteVotes [data-v="yes"]'); await app.run(50); assert.deepEqual(app.lit(), ['yes']);
  await app.press('#tasteVotes [data-v="maybe"]'); await app.run(50); assert.deepEqual(app.lit(), ['maybe']);
  assert.equal(app.document.querySelectorAll('.t-thumb i')[0].textContent, '?');
  await app.press('#tasteVotes [data-v="maybe"]'); await app.run(50); assert.deepEqual(app.lit(), []);
  assert.deepEqual(app.wrote(), ['yes', 'maybe', ''].map(verdict => ['judge', { id: 'b1', item: '1', verdict }]));
});
test('looking alone answers nothing', async () => {
  const app = await launch(); await app.open();
  await app.press('#tasteNext'); await app.press('#tasteNext'); await app.press('#tastePrev'); await app.swipe(80, 10); await app.press('#tasteBack'); await app.press('#tasteClose'); await app.run(5000);
  assert.deepEqual(app.wrote(), []);
});
test('a quick second tap does not turn the answer round', async () => {
  const app = await launch(); await app.open(); let go; app.store.hold = new Promise(done => { go = done; });
  await app.press('#tasteVotes [data-v="no"]'); await app.press('#tasteVotes [data-v="no"]'); app.store.hold = null; go(); await app.run(50);
  assert.deepEqual(app.lit(), ['no']); assert.equal(app.wrote().length, 1);
});
test('an answer that could not be kept is said, and nothing lights up', async () => {
  const app = await launch({ pc: { judge: () => no('refused', 409, 'This board is damaged.') } }); await app.open();
  await app.press('#tasteVotes [data-v="yes"]'); await app.run(50);
  assert.equal(toast(app), 'Not saved: This board is damaged.'); assert.deepEqual(app.lit(), []);
  app.pc.up = false; await app.press('#tasteVotes [data-v="no"]'); await app.run(50); assert.equal(toast(app), 'Not saved: Cannot reach the PC'); assert.deepEqual(app.lit(), []);
});
test('swipe, buttons and small pictures turn to the next one; the ends hold', async () => {
  const app = await launch(); await app.open();
  await app.swipe(90, 20); assert.equal(app.at(), 1); assert.equal(text(app, '#tasteName'), '2 of 3 · ' + EVIL); assert.equal(text(app, '#tasteAbout'), 'warmer');
  await app.swipe(20, 90); assert.equal(app.at(), 0); await app.swipe(20, 90); assert.equal(app.at(), 0);
  assert.equal(app.$('#tastePrev').disabled, true);
  await app.press('#tasteNext'); assert.equal(app.at(), 1);
  await app.press(app.document.querySelectorAll('.t-thumb')[2]); assert.equal(app.at(), 2); assert.equal(app.$('#tasteNext').disabled, true);
  await app.finger('pointerdown', 50, 5); await app.run(400); await app.finger('pointermove', 52, 40); await app.finger('pointerup', 52, 40); assert.equal(app.at(), 2, 'up and down is no turn');
  await app.press('#tasteVotes [data-v="yes"]'); await app.run(50); assert.equal(app.wrote()[0][1].item, '3', 'the answer is for the picture he sees');
});
test('two fingers zoom, one moves the zoomed picture, two quick taps go back', async () => {
  const app = await launch(); await app.open(); const at = () => app.document.querySelector('.t-pic').style.transform;
  assert.equal(at(), '');
  await app.finger('pointerdown', 40, 22, 1); await app.finger('pointerdown', 60, 22, 2); await app.finger('pointermove', 20, 22, 1); await app.finger('pointermove', 80, 22, 2);
  assert.match(at(), /scale\(3\.000\)/);
  await app.finger('pointerup', 80, 22, 2); await app.finger('pointermove', 5, 22, 1); await app.finger('pointerup', 5, 22, 1);
  assert.equal(app.at(), 0, 'a zoomed picture moves, it does not turn'); assert.match(at(), /scale\(3\.000\)/);
  await app.run(500);
  for (let i = 0; i < 2; i++) { await app.finger('pointerdown', 50, 20); await app.run(50); await app.finger('pointerup', 50, 20); await app.run(80); }
  assert.equal(at(), '');
  for (let i = 0; i < 2; i++) { await app.finger('pointerdown', 50, 20); await app.run(50); await app.finger('pointerup', 50, 20); await app.run(80); }
  assert.match(at(), /scale\(2\.500\)/); await app.press('#tasteNext'); await app.press('#tastePrev'); assert.equal(at(), '', 'the next picture starts whole');
});
test('words: Save or Enter; what is typed stays with its picture; one line can be taken away', async () => {
  const app = await launch(); await app.open(); assert.equal(app.$('#tasteSave').disabled, true);
  assert.equal(app.$('#tasteField').getAttribute('aria-label'), 'Say something about Version 1');
  await app.type('#tasteField', ' too ' + EVIL + ' '); assert.equal(app.$('#tasteSave').disabled, false);
  await app.press('#tasteNext'); assert.equal(app.$('#tasteField').value, ''); await app.press('#tastePrev'); assert.equal(app.$('#tasteField').value, ' too ' + EVIL + ' ');
  await app.fire('#tasteForm', 'submit'); await app.run(50);
  assert.deepEqual(app.wrote(), [['say', { id: 'b1', about: '1', words: 'too ' + EVIL }]]); assert.equal(app.$('#tasteField').value, ''); assert.equal(text(app, '#tasteSaid'), 'too ' + EVIL);
  await app.type('#tasteAllField', 'all dark'); const composing = await app.fire('#tasteAllField', 'keydown', { key: 'Enter', isComposing: true }); assert.equal(composing.defaultPrevented, false);
  await app.fire('#tasteAllField', 'keydown', { key: 'Enter' }); await app.run(50); assert.deepEqual(app.wrote().at(-1), ['say', { id: 'b1', about: '', words: 'all dark' }]); assert.equal(text(app, '#tasteAllSaid'), 'all dark');
  await app.press('#tasteSaid button'); await app.run(50); assert.equal(app.wrote().at(-1)[0], 'remove'); assert.equal(text(app, '#tasteSaid'), '');
  assert.deepEqual(app.lit(), [], 'words are no verdict'); assert.equal(app.$('#tasteField').getAttribute('maxlength'), '2000');
});
test('a tap on a button leaves the phone keyboard up, so the button stays where it is', async () => {
  const app = await launch(); await app.open(); await app.press('#tasteField'); await app.type('#tasteField', 'x');
  await app.press('#tasteSave'); assert.equal(app.document.activeElement, app.$('#tasteField')); await app.press('#tasteVotes [data-v="no"]'); await app.run(50);
  assert.equal(app.document.activeElement, app.$('#tasteField')); assert.deepEqual(app.lit(), ['no']);
});
test('words that could not be kept stay in the box', async () => {
  const app = await launch(); await app.open(); await app.type('#tasteField', 'keep me'); app.pc.up = false;
  await app.fire('#tasteForm', 'submit'); await app.run(50); assert.equal(app.$('#tasteField').value, 'keep me'); assert.equal(toast(app), 'Not saved: Cannot reach the PC');
});
test('Undo names the newest line he sees when its turn comes', async () => {
  const app = await launch(); await app.open(); assert.equal(app.$('#tasteUndo').disabled, true); await app.press('#tasteVotes [data-v="yes"]'); await app.run(50);
  let go; app.store.hold = new Promise(r => { go = r; }); const first = app.store.list[0].last;
  await app.press('#tasteVotes [data-v="no"]'); await app.press('#tasteUndo'); await app.run(50); assert.deepEqual(app.wrote().map(q => q[0]), ['judge', 'judge']);   // it waits for the "no"
  app.store.hold = null; go(); await app.run(100); const w = app.wrote().at(-1); assert.equal(w[0], 'undo'); assert.deepEqual(w[1], { id: app.store.list[0].id, n: first + 1 });
  app.routes['pc/taste/undo'] = no('refused', 409, 'This board changed meanwhile.'); await app.press('#tasteUndo'); await app.run(100); assert.match(toast(app), /This board changed meanwhile/);
});
test('Done keeps what was typed first, goes back to the list, and the board can still be looked at and changed', async () => {
  const app = await launch(); await app.open(); await app.type('#tasteField', 'one'); await app.press('#tasteNext'); await app.type('#tasteAllField', 'whole');
  await app.press('#tasteDone'); await app.run(100);
  assert.deepEqual(app.wrote().map(([n, b]) => [n, b.about, b.words]), [['say', '1', 'one'], ['say', '', 'whole'], ['done', undefined, undefined]]);
  assert.equal(app.$('#tasteBoard').hidden, true); assert.equal(app.cards()[0].querySelector('b').textContent, 'One picture'); assert.equal(app.cards().length, 3);
  await app.press(app.cards().find(c => /Menu/.test(c.textContent))); await app.run(100); await app.press('#tasteVotes [data-v="yes"]'); await app.run(50); assert.deepEqual(app.lit(), ['yes']);
});
test('a board with one picture: no strip, no "all of them"', async () => {
  const app = await launch(); await app.open(1); assert.ok(app.$('#tasteBoard').classList.contains('t-one')); assert.equal(app.$('#tasteWhole').hidden, true); assert.equal(app.$('#tasteField').getAttribute('aria-label'), 'Say something about it');
});
test('marks made at the PC show as numbered places', async () => {
  const list = boards(); list[0].items[0].marks = [{ x: 0.1, y: 0.2, w: 0.3, h: 0.4, words: 'this', n: 7, t: 1 }, { x: 0, y: 0, w: 0.1, h: 0.1, words: '', n: 8, t: 1 }];
  const app = await launch({ list }); await app.open(); const s = app.document.querySelectorAll('.t-spot');
  assert.equal(s.length, 2); assert.equal(s[0].style.left, '10%'); assert.equal(text(app, '#tasteSaid'), '1this2Marked');
});
test('what is said at the PC meanwhile shows up, without touching what he is writing', async () => {
  const app = await launch(); await app.open(); await app.type('#tasteField', 'half a sen');
  app.store.list[0].items[0].verdict = 'maybe'; app.store.rev++; await app.run(4200);
  assert.deepEqual(app.lit(), ['maybe']); assert.equal(app.$('#tasteField').value, 'half a sen');
});
test('large pictures: only those next to him are kept, and all are let go of at the end', async () => {
  const list = boards(); list[0].items = Array.from({ length: 24 }, (_, k) => pic(String(k + 1)));
  const app = await launch({ list }); await app.open();
  const large = () => [...app.urls].filter(u => u.endsWith('/false')).length;
  assert.equal(large(), 2); for (let i = 0; i < 12; i++) { await app.press('#tasteNext'); await app.run(60); } assert.ok(large() <= 5, large() + ' large ones');
  await app.press('#tasteClose'); await app.run(600); assert.equal(app.urls.size, 0); assert.equal(app.$('#taste').hidden, true);
});
test('a picture that does not come: said, and tried again; the others are not held up', async () => {
  let bad = true; const app = await launch({ pc: { picture: q => (bad && q.item === '1' && !q.small ? no('refused', 409, 'x') : { blob: 'ok' }) } }); await app.open();
  assert.match(text(app, '.t-gone'), /Could not be shown/); bad = false; await app.press('.t-gone button'); await app.run(50);
  assert.equal(app.$('.t-gone'), null); assert.ok(app.document.querySelector('.t-pic img[draggable]') || app.document.querySelector('.t-pic').querySelectorAll('img').length);
});
test('a film plays without sound, a tap stops it, Sound turns it on; with Reduce motion it waits', async () => {
  const app = await launch(); await app.open(); await app.press('#tasteNext'); await app.press('#tasteNext'); await app.run(50);
  const v = app.document.querySelector('.t-pic video'); assert.equal(v.paused, false); assert.equal(v.muted, true);
  await app.finger('pointerdown', 50, 20); await app.finger('pointerup', 50, 20); assert.equal(v.paused, true);
  await app.press('#tasteSound'); assert.equal(v.muted, false); assert.equal(v.paused, false); assert.equal(app.$('#tasteSound').getAttribute('aria-pressed'), 'true');
  await app.press('#tastePrev'); assert.equal(v.paused, true); assert.equal(v.muted, true);
  const still = await launch({ storage: { still: '1' } }); await still.open(); await still.press('#tasteNext'); await still.press('#tasteNext'); await still.run(50); assert.equal(still.document.querySelector('.t-pic video').paused, true);
});
test('view only: he sees everything and can answer nothing', async () => {
  const list = boards(); list[0].notes = [{ n: 3, t: 1, words: 'x' }];
  const app = await launch({ ro: true, list }); await app.open();
  assert.ok(app.document.querySelectorAll('#tasteVotes button').every(b => b.disabled)); for (const id of ['#tasteForm', '#tasteAllForm', '.t-end']) assert.equal(app.$(id).hidden, true, id);
  assert.equal(app.document.querySelectorAll('#tasteAllSaid button').length, 0);
});
test('the picture of the PC goes on, and no touch or key in Taste reaches it', async () => {
  const app = await launch(), ws = app.ws, was = app.drawn.length; await app.open(); const seen = () => ws.sent.filter(m => !['ping', 'pong', 'ack'].includes(m.t)).map(m => m.t), n = seen().join();
  await app.swipe(90, 20); await app.type('#tasteField', 'hello'); await app.fire('#tasteField', 'keydown', { key: 'a' }); ws.show(2); await app.run(200);
  assert.equal(app.ws, ws); assert.equal(ws.readyState, 1); assert.equal(seen().join(), n); assert.ok(app.drawn.length > was);
});
test('signed out: everything of it goes; an answer that comes later is thrown away', async () => {
  const app = await launch(); await app.open(); await app.type('#tasteField', 'half');
  app.store.hold = Promise.resolve(); app.routes['pc/taste/judge'] = no('sign_in', 401); await app.press('#tasteVotes [data-v="yes"]'); await app.run(600);
  assert.equal(app.onLogin, true); assert.equal(app.$('#taste').hidden, true); assert.equal(app.urls.size, 0); assert.equal(app.cards().length, 0); assert.equal(text(app, '#tasteName'), ''); assert.equal(app.$('#tasteField').value, '');
  const n = app.asked.length; await app.run(30000); assert.equal(app.asked.length, n);
});
test('a look for changes that fails is said once, and again only after one that worked; closed it stays quiet', async () => {
  const app = await launch(); await app.open(); app.pc.up = false; await app.run(4200); assert.match(toast(app), /^Can\u2019t look for changes: Cannot reach the PC/);
  assert.ok(app.warnings.some(w => w[0] === 'Taste:'));
  const until = app.get('noticeUntil'); await app.run(8400); assert.equal(app.get('noticeUntil'), until);
  app.pc.up = true; await app.run(4200); app.pc.up = false; await app.run(4200); assert.ok(app.get('noticeUntil') > until);
  const shut = await launch(); shut.pc.up = false; await shut.run(41000); assert.doesNotMatch(toast(shut), /changes/);
});
test('a board that is gone: said, and he stays in the list; the list that does not come can be tried again', async () => {
  const app = await launch(); await app.open(null); app.store.list.shift(); await app.press(app.cards()[0]); await app.run(50);
  assert.equal(toast(app), 'Could not open it: There is no board b1.'); assert.equal(app.$('#tasteBoard').hidden, true);
  const off = await launch(); off.pc.up = false; await off.press('#tasteBtn'); await off.run(50); assert.match(text(off, '#tasteList'), /Could not open it: Cannot reach the PC/);
  off.pc.up = true; await off.press('#tasteList .action'); await off.run(50); assert.equal(off.cards().length, 3);
});
test('the page: taste.js comes last, both files are handed out, sixteen-pixel fields, every control has a name', () => {
  assert.match(read('index.html'), /extras\.js"><\/script>\s*<script src="taste\.js"><\/script>/); assert.match(read('index.html'), /app\.css">\s*<link rel="stylesheet" href="taste\.css">/);
  const server = fs.readFileSync(path.join(STATIC, '..', 'server.py'), 'utf8'); for (const f of ['taste.js', 'taste.css']) assert.match(server, new RegExp(`PUBLIC_FILES = \\{[^}]*"${f.replace('.', '\\.')}"`));
  assert.match(read('app.css'), /\.box \{[^}]*font:[^;]*16px|\.box[^{]*\{[^}]*font-size:16px/); assert.doesNotMatch(read('taste.css'), /url\(|@import|backdrop-filter:\s*\w+\(/);
});
