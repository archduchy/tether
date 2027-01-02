// The page's connection, video decoding, sound and sign-in. The numbers are those in docs/findings-page-conn.md.
import test from 'node:test';
import assert from 'node:assert/strict';
import { launch, picture, VCONF } from './harness.mjs';

const chunk = new Int16Array(960 * 2).buffer;   // 20 ms of sound
const RECONNECTING = /reconnecting/i;

test('a normal visit: connects, shows the picture, answers every frame', async () => {
  const app = await launch();
  assert.equal(app.all('/ws').length, 1);
  assert.equal(app.veil, null);
  assert.equal(app.status, '');
  assert.equal(app.drawn.length, 1);
  assert.equal(app.sent('ack').length, 1);
  assert.equal(app.get('meta.codec'), 'h264');
});

// ------------------------------------------------------------ waking up
test('54/112: a connection that died in its sleep is marked within a second and replaced within about two', async () => {
  const app = await launch();
  await app.hide(); await app.run(100);
  app.pc.up = false; await app.freeze(180000);
  await app.show();
  assert.ok(app.sent('ping').at(-1).at === app.clock.now, 'asks for an answer at once');
  assert.equal(app.sent('keyframe').length, 1);
  await app.run(900);
  assert.match(app.status, RECONNECTING);
  assert.equal(app.state, 'wait');
  app.pc.up = true;              // the PC is there; only the old connection is dead
  app.all('/ws')[0].answer = () => {};
  await app.run(1300);
  assert.equal(app.all('/ws').length, 2);
  await app.run(200);
  assert.equal(app.status, '');
});

test('54: when the close arrives just after waking, the new connection starts at once, and only once', async () => {
  const app = await launch();
  await app.hide(); app.pc.up = false; await app.freeze(60000); await app.show();
  await app.run(100); app.ws.end(1006); await app.run(20);
  assert.equal(app.all('/ws').length, 2);
  app.ws.end(1006); await app.run(1000);
  assert.equal(app.all('/ws').length, 2, 'a PC that is off is not hammered');
  await app.run(600);
  assert.equal(app.all('/ws').length, 3);
});

test('54: a socket that is closed already on waking (no close event yet) is replaced at once', async () => {
  const app = await launch();
  await app.hide(); await app.freeze(60000);
  app.ws.readyState = 3; await app.show(); await app.run(20);
  assert.equal(app.all('/ws').length, 2);
});

test('54: messages left over from before the sleep prove nothing', async () => {
  const app = await launch();
  await app.hide(); app.pc.up = false; await app.freeze(60000); await app.show();
  const old = app.ws;
  old.recv({ t: 'pong', n: 1100 }); old.recv(VCONF); old.recv(picture(1));   // were in the phone's buffer
  await app.run(900);
  assert.match(app.status, RECONNECTING);
  await app.run(1300);
  assert.notEqual(app.ws, old);
});

test('54: a connection that survived stays, gets a new picture and shows no message', async () => {
  const app = await launch();
  await app.hide(); await app.freeze(5000); await app.show();
  const seen = new Set();
  const before = app.drawn.length;
  for (let i = 0; i < 40; i++) { await app.run(100); seen.add(app.status); }
  assert.deepEqual([...seen], ['']);
  assert.equal(app.all('/ws').length, 1);
  assert.ok(app.drawn.length > before);
});

test('54: an answer without a new picture still reads as reconnecting, until the picture comes', async () => {
  const app = await launch();
  await app.hide(); app.pc.auto = false; await app.freeze(5000); await app.show();
  await app.run(1000);
  assert.match(app.status, RECONNECTING);
  await app.run(3000);
  assert.equal(app.all('/ws').length, 1, 'the connection is alive: it stays');
  app.ws.recv(VCONF); app.ws.recv(picture(1)); await app.run(50);
  assert.equal(app.status, '');
});

test('waking up without being told (no visibility event) is noticed', async () => {
  const app = await launch();
  app.pc.up = false; await app.freeze(60000);
  await app.run(1800);
  assert.match(app.status, RECONNECTING);
  await app.run(1500);
  assert.equal(app.all('/ws').length, 2);
});

test('a reconnect keeps saying so until its first picture', async () => {
  const app = await launch();
  app.pc.auto = false;
  app.ws.end(1006); await app.run(1600);
  assert.equal(app.ws.readyState, 1);
  await app.run(1500);
  assert.equal(app.status, 'Connecting…');
  app.ws.recv(picture(0)); await app.run(50);
  assert.equal(app.status, '');
});

test('a notice never covers up that the connection is gone', async () => {
  const app = await launch();
  app.get("notify('Something')");
  assert.equal(app.status, 'Something');
  app.pc.up = false; app.ws.end(1006); await app.run(1100);
  assert.equal(app.status, 'Not connected. Trying again…');
});

// ------------------------------------------------------------ while the PC is gone: nothing vanishes silently, nothing comes out later
const LATE = ['key', 'combo', 'text', 'click', 'down', 'scroll'];
const inputs = app => app.all('/ws').flatMap(s => s.sent).filter(m => LATE.includes(m.t)).map(m => m.t);
const goneNote = app => (app.$('#goneNote').shown ? app.$('#goneNote').textContent : '');
const MISSED = "That didn't reach the PC and won't be sent later";

test('pressed while the PC is gone: a message each time, and nothing of it goes out when the PC is back', async () => {
  const app = await launch({ storage: { mode: 'direct' } });
  await app.press('#keysBtn'); await app.run(500);
  app.pc.up = false; app.ws.end(1006); await app.run(500);
  const presses = { Esc: () => app.press('#keys [data-k="esc"]'), 'held Backspace': () => app.press('#keys [data-k="backspace"]', 900), Ctrl: () => app.press('#keys [data-mod="ctrl"]'),
    Hold: () => app.press('#holdBtn'), 'right click': () => app.press('[data-click="right"]'), Left: () => app.press('#lcBtn') };
  for (const [name, press] of Object.entries(presses)) {
    app.get("noticeUntil = 0; updateStatus()"); assert.equal(goneNote(app), '', name);
    await press(); await app.run(400);
    assert.equal(goneNote(app), MISSED, name);
  }
  assert.equal(app.get('mods.size'), 0, 'Ctrl must not wait for the next key either'); assert.equal(app.get('held'), false);
  app.pc.up = true; await app.run(30000);
  assert.equal(app.ws.readyState, 1); assert.deepEqual(inputs(app), []);
  await app.press('#keys [data-k="esc"]'); assert.deepEqual(inputs(app), ['key'], 'and now it works again');
});

test('a tap on the picture and words from the phone keyboard are refused the same way', async () => {
  const app = await launch({ storage: { mode: 'direct' } });
  await app.press('#typeBtn'); app.pc.up = false; app.ws.end(1006); await app.run(500);
  const kb = app.$('#kb'); kb.value += 'secret'; await app.fire(kb, 'input', { data: 'secret' }); await app.run(20);
  assert.equal(goneNote(app), MISSED); assert.equal(kb.value, '    ', 'or a correction would delete on the PC what never got there');
  await app.fire(kb, 'keydown', { key: 'Enter' }); kb.blur();
  app.get("noticeUntil = 0; updateStatus()");
  await app.tap(200, 60); await app.run(400); assert.equal(goneNote(app), MISSED);
  app.pc.up = true; await app.run(30000); assert.deepEqual(inputs(app), []);
});

test('an unanswered connection after waking up refuses presses too, and nothing is written into it', async () => {
  const app = await launch(); await app.press('#keysBtn'); await app.run(300);
  await app.hide(); app.pc.up = false; await app.freeze(60000); await app.show(); await app.run(900);
  assert.equal(app.ws.readyState, 1); await app.press('#keys [data-k="esc"]');
  assert.deepEqual(inputs(app), []); assert.equal(goneNote(app), MISSED);
});

test('what was pressed just before the connection broke: the page says it may not have arrived', async () => {
  const app = await launch(); await app.press('#keysBtn'); await app.run(3000);
  app.pc.up = false; await app.press('#keys [data-k="esc"]'); await app.run(7000);
  assert.equal(goneNote(app), 'What you pressed last may not have reached the PC');
  const calm = await launch(); await calm.press('#keysBtn'); await calm.press('#keys [data-k="esc"]'); await calm.run(5000);
  calm.pc.up = false; calm.ws.end(1006); await calm.run(700); assert.equal(goneNote(calm), '', 'the PC has answered since');
});

test('what needs the PC is dim, Try now tries at once, and after 15 s the page asks what to look at', async () => {
  const app = await launch(); await app.press('#keysBtn'); await app.run(300);
  const gone = () => app.$('html').classList.contains('gone'), esc = app.$('#keys [data-k="esc"]');
  assert.ok(!gone() && app.$('#tryBtn').hidden);
  app.pc.up = false; app.ws.end(1006); await app.run(100); assert.ok(!gone(), 'not for the blink of an eye');
  await app.run(600); assert.ok(gone() && !app.$('#tryBtn').hidden); assert.equal(esc.getAttribute('aria-disabled'), 'true');
  assert.equal(app.status, 'Not connected. Trying again…'); assert.equal(goneNote(app), '');
  await app.run(13000); assert.equal(goneNote(app), ''); await app.run(2500);
  assert.equal(goneNote(app), 'Is the PC on and Tether turned on?'); assert.equal(app.status, 'Not connected. Trying again…');
  await app.run(20000);   // it waits up to 10 s between two attempts by now
  app.get("clearTimeout(retryTimer); retryTimer = setTimeout(() => {}, 1e6)");
  const n = app.all('/ws').length; app.pc.up = true; await app.press('#tryBtn'); await app.run(300);
  assert.equal(app.all('/ws').length, n + 1); assert.equal(app.status, ''); assert.ok(!gone() && app.$('#tryBtn').hidden); assert.equal(goneNote(app), ''); assert.equal(esc.getAttribute('aria-disabled'), null);
});

test('an attempt under way is not thrown away by Try now, and signing out takes the line with it', async () => {
  const app = await launch(); app.pc.up = false; app.ws.end(1006); await app.run(1600);
  const n = app.all('/ws').length; assert.equal(app.ws.readyState, 0); await app.press('#tryBtn'); await app.press('#tryBtn'); assert.equal(app.all('/ws').length, n);
  app.pc.up = true; await app.run(8000); app.pc.up = false; app.ws.end(1006); await app.run(600);
  app.get("showLogin('')"); assert.ok(app.$('#tryBtn').hidden); assert.ok(!app.$('html').classList.contains('gone'));
});

test('53/113: an attempt that hangs is given up and tried again', async () => {
  const app = await launch();
  app.pc.up = false; app.ws.end(1006);
  await app.run(1600);
  assert.equal(app.all('/ws').length, 2);
  await app.run(8500);
  assert.equal(app.all('/ws').length, 3);
  assert.ok(app.all('/ws')[1].closedByPage);
});

test('53/113: waking up or getting the network back starts a hanging attempt afresh', async () => {
  for (const how of ['show', 'online']) {
    const app = await launch();
    app.pc.up = false; app.ws.end(1006); await app.run(3000);
    const n = app.all('/ws').length;
    app.pc.up = true;
    if (how === 'show') { await app.hide(); await app.show(); } else await app.fire('window', 'online');
    assert.equal(app.all('/ws').length, n + 1, how);
    await app.run(100);
    assert.equal(app.status, '', how);
  }
});

test('waking with the sign-in page up only because the PC was unreachable: asks again and goes in', async () => {
  const app = await launch({ pc: { up: false } });
  assert.equal(app.onLogin, true);
  app.pc.up = true; await app.hide(); await app.show(); await app.run(300);
  assert.equal(app.onLogin, false);
  assert.equal(app.veil, null);
});

// ------------------------------------------------------------ the address
test('29: every connection of one page names the same random page id', async () => {
  const app = await launch(), other = await launch();
  const id = app.ws.params.page;
  assert.match(id, /^[A-Za-z0-9_-]{16,40}$/);
  app.ws.end(1006); await app.run(1700);
  assert.equal(app.ws.params.page, id);
  assert.notEqual(other.ws.params.page, id);
});

const MONS = { count: 3 };
test('26: a reconnect asks for the chosen screen, and so does the next start of the app', async () => {
  const app = await launch({ pc: { meta: MONS } });
  assert.equal(app.ws.params.mon, undefined);
  await app.press(app.$('#monSeg').children[2]);
  await app.run(50);
  assert.equal(app.get('meta.mon'), 2);
  app.get('zoom = 2; refresh()'); await app.run(300);
  app.ws.end(1006); await app.run(1700);
  assert.equal(app.ws.params.mon, '2');
  assert.equal(app.get('meta.mon'), 2);
  assert.equal(app.get('zoom'), 2, 'the zoom survives');
  assert.equal(app.sent('monitor').length, 0);
  assert.equal(app.storage.get('mon'), '2');
});

test('26: a PC that does not read the address is told once', async () => {
  const app = await launch({ storage: { mon: 2 }, pc: { meta: MONS, knows: [] } });
  assert.deepEqual(app.sent('monitor').map(m => m.i), [2]);
  assert.equal(app.get('meta.mon'), 2);
  await app.run(3000);
  assert.equal(app.sent('monitor').length, 1);
});

test('26: a screen that is gone is forgotten; a screen list that changes while running is shown', async () => {
  const app = await launch({ storage: { mon: 5 }, pc: { meta: MONS } });
  assert.equal(app.get('meta.mon'), 0);
  assert.equal(app.get('wantMon'), 0);
  assert.equal(app.sent('monitor').length, 0);
  app.ws.recv(app.ws.meta({ count: 2, mons: [{ w: 1920, h: 1080 }, { w: 800, h: 600 }], pc: true }));
  assert.equal(app.$('#monSeg').children.length, 2);
});

test('26: choosing another screen and going straight back really goes back', async () => {
  const app = await launch({ pc: { meta: MONS, latency: 100 } });
  await app.run(1000);
  await app.press(app.$('#monSeg').children[1], 5);
  await app.press(app.$('#monSeg').children[0], 5);
  await app.run(500);
  assert.equal(app.get('meta.mon'), 0);
});

// ------------------------------------------------------------ pause
test('111: a hidden page pauses the video, a shown one resumes it and gets a key frame', async () => {
  const app = await launch();
  await app.hide();
  assert.deepEqual(app.sent('pause').map(m => m.on), [true]);
  assert.equal(app.types().at(-1), 'pause', 'after the buttons were let go');
  await app.run(3000);
  assert.equal(app.all('/ws').length, 1);
  await app.show();
  assert.deepEqual(app.sent('pause').map(m => m.on), [true, false]);
});

test('111: a page that reconnects while hidden pauses the new connection too', async () => {
  const app = await launch();
  await app.hide(); app.ws.end(1006); await app.run(1700);
  assert.equal(app.all('/ws').length, 2);
  assert.deepEqual(app.sent('pause').map(m => m.on), [true]);
});

test('111: a hidden page whose timers run once a minute does not take its own silence for a dead connection', async () => {
  const app = await launch();
  await app.hide();
  for (let i = 0; i < 4; i++) { await app.freeze(60000); await app.run(50); }
  assert.equal(app.all('/ws').length, 1);
});

// ------------------------------------------------------------ the decoder
test('56: decoder errors while hidden or just after waking do not cost H.264', async () => {
  const app = await launch({ pc: { knows: [] } });
  await app.hide();
  app.video.mode = 'error';
  for (let i = 0; i < 6; i++) { app.ws.recv(VCONF); app.ws.recv(picture(1)); await app.run(50); }
  assert.equal(app.get('h264'), true);
  assert.equal(app.sent('keyframe').length, 0, 'hidden: does not ask for frames that would fail too');
  await app.show(); await app.run(500);
  assert.equal(app.get('h264'), true);
  app.video.mode = 'ok'; await app.run(1000);
  app.ws.show(1); await app.run(100);
  assert.equal(app.status, '');
  assert.ok(app.get('frame instanceof VideoFrame'));
});

test('56: errors in the foreground do switch to JPEG, and the next connection tries H.264 again', async () => {
  const app = await launch();
  app.video.mode = 'error';
  app.ws.show(1); await app.run(500);
  assert.equal(app.get('h264'), false);
  assert.equal(app.sent('codec').at(-1).v, 'jpeg');
  app.video.mode = 'ok';
  app.ws.end(1006); await app.run(1700);
  assert.equal(app.sent('codec')[0].v, 'h264');
  assert.ok(app.get('frame instanceof VideoFrame'));
});

test('56: a phone that cannot configure the decoder, or not draw its pictures, stays on JPEG', async () => {
  const a = await launch({ before: app => { app.video.configureFails = true; } });
  await a.run(500);
  assert.equal(a.get('h264'), false);
  a.ws.end(1006); await a.run(1700);
  assert.equal(a.sent('codec')[0].v, 'jpeg');
  const b = await launch({ before: app => { app.video.drawFails = img => img instanceof app.VideoFrame; } });
  await b.run(500);
  assert.equal(b.get('h264'), false);
  b.ws.end(1006); await b.run(1700);
  assert.equal(b.sent('codec')[0].v, 'jpeg');
});

test('56: an old picture the phone took back during the sleep does not cost H.264 either', async () => {
  const app = await launch();
  await app.hide(); await app.freeze(60000);
  app.pc.latency = 100;
  const old = app.get('frame');
  app.video.drawFails = img => img === old;
  await app.show(); await app.run(1000);
  assert.equal(app.get('h264'), true);
  assert.notEqual(app.get('frame'), old);
});

test('55: a decoder that takes frames and shows nothing is replaced, and ends in JPEG if it never works', async () => {
  const app = await launch();
  app.video.mode = 'mute';
  const n = app.decoders.length;
  for (let i = 0; i < 40; i++) { app.ws.show(2); await app.run(100); }
  assert.ok(app.decoders.length > n, 'replaced');
  for (let i = 0; i < 100 && app.get('h264'); i++) { app.ws.show(2); await app.run(100); }
  assert.equal(app.get('h264'), false);
  await app.run(100);
  assert.ok(app.drawn.at(-1).img.width, 'JPEG pictures are shown');
});

test('55: a decoder that hangs with a full queue ends in JPEG', async () => {
  const app = await launch();
  app.video.mode = 'hang';
  for (let i = 0; i < 100 && app.get('h264'); i++) { app.ws.show(2); await app.run(100); }
  assert.equal(app.get('h264'), false);
});

test('55: a few frames held back on a still screen are normal', async () => {
  const app = await launch();
  app.video.mode = 'mute';
  const n = app.decoders.length;
  for (let i = 0; i < 4; i++) { app.ws.show(2); await app.run(20); }
  await app.run(10000);
  assert.equal(app.decoders.length, n);
});

test('every frame is answered exactly once, whatever the decoder does', async () => {
  for (const mode of ['ok', 'mute', 'error', 'hang']) {
    const app = await launch({ pc: { auto: false } });
    app.video.mode = mode;
    for (let i = 0; i < 9; i++) { app.ws.recv(VCONF); app.ws.recv(picture(1)); await app.run(20); }
    await app.run(9000);
    assert.equal(app.sent('ack').length, 9, mode);
  }
});

test('59: a JPEG that finishes decoding late does not replace a newer H.264 picture', async () => {
  const app = await launch({ pc: { auto: false }, before: a => { a.jpeg.delay = 300; } });
  app.ws.recv(picture(0)); app.ws.recv(VCONF); app.ws.recv(picture(1));
  await app.run(100);
  assert.ok(app.get('frame instanceof VideoFrame'));
  await app.run(500);
  assert.ok(app.get('frame instanceof VideoFrame'));
  assert.equal(app.bitmaps[0].closed, true);
  assert.equal(app.sent('ack').length, 2);
  app.ws.recv(picture(0)); await app.run(400);   // the PC itself went back to JPEG: that one is newer
  assert.equal(app.get('frame'), app.bitmaps[1]);
});

test('59: a JPEG that never finishes decoding does not block the next connection', async () => {
  const app = await launch({ h264: false });
  app.jpeg.delay = 1e9; app.ws.show(); await app.run(10);
  app.jpeg.delay = 1; app.ws.end(1006); await app.run(1700);
  assert.equal(app.status, '');
  assert.equal(app.get('frame'), app.bitmaps.at(-1));
});

// ------------------------------------------------------------ messages from the PC
test('18: a locked PC is said until the screen is back, and a reconnect starts clean', async () => {
  const app = await launch();
  app.ws.recv({ t: 'capture', ok: false, why: 'locked' }); await app.run(8000);
  assert.equal(app.status, 'The PC is locked or asking for permission');
  assert.equal(app.state, 'wait');
  app.ws.recv({ t: 'capture', ok: false, why: 'error' });
  assert.equal(app.status, "The PC can't show its screen right now");
  app.ws.recv({ t: 'capture', ok: true }); await app.run(50);
  assert.equal(app.status, '');
  assert.equal(app.sent('keyframe').length, 1, 'the picture on the page may be old');
  app.ws.recv({ t: 'capture', ok: false }); app.ws.end(1006); await app.run(1700);
  assert.equal(app.status, '');
});

test('18: a PC that is locked when the phone connects: the message stands in for the picture', async () => {
  const app = await launch({ pc: { auto: false } });
  assert.equal(app.veil, 'Connecting…');
  app.ws.recv({ t: 'capture', ok: false, why: 'locked' });   // before "meta"
  assert.equal(app.veil, 'The PC is locked or asking for permission');
  await app.run(3000);
  assert.equal(app.veil, 'The PC is locked or asking for permission');
  app.ws.recv({ t: 'capture', ok: true });
  assert.equal(app.veil, 'Connecting…');
});

test('released: names one button or all; unknown messages are ignored', async () => {
  const app = await launch();
  app.get('held = heldRight = true; updateBar()');
  app.ws.recv({ t: 'released', b: 'right' });
  assert.deepEqual([app.get('held'), app.get('heldRight')], [true, false]);
  app.ws.recv({ t: 'released' });
  assert.equal(app.get('held'), false);
  assert.match(app.status, /The PC let go of the held button/, 'the PC sends this for a lost screen and for Lock too, not only when the phone went quiet');
  app.ws.recv({ t: 'front', app: 'studio', name: 'Roblox Studio' });
  app.ws.recv({ t: 'something new' }); app.ws.recv('not json');
  await app.run(10);
});

// ------------------------------------------------------------ sign-in
test('63: after the PC restarted with another PIN, the page asks how long it is', async () => {
  const app = await launch({ routes: { 'api/check': { ok: true, digits: 8 } } });
  app.routes['api/check'] = { ok: false, digits: 0 }; app.routes.login = { status: 401, body: { error: 'wrong' } };
  app.ws.end(4001); await app.run(50);
  assert.equal(app.onLogin, true);
  await app.type('#pin', '48210735'); await app.run(50);
  assert.equal(app.requests.filter(r => r.url === 'login').length, 0);
});

test('a PC that fails at the sign-in, or refuses the page, is no wrong PIN', async () => {
  for (const [status, words] of [[500, "The PC didn't get that, try again."], [403, 'The PC refused this page. Reload it.']]) {
    const app = await launch({ signedIn: false, routes: { login: { status, body: {} } } });
    await app.type('#pin', '12345678'); await app.press('#loginBtn'); await app.run(50);
    assert.equal(app.message, words);
    assert.equal(app.$('#pin').value, '12345678');
    assert.equal(app.$('#pin').classList.contains('shake'), false);
  }
});
test('pictures that can not be shown are said, once, and the connection goes on', async () => {
  for (const [before, said] of [[true, a => a.status], [false, a => a.veil || '']]) {   // with a picture up, and before the first one
    const app = await launch({ pc: { auto: false }, h264: false });
    if (before) { app.ws.show(); await app.run(20); }
    assert.equal(app.veil === null, before);
    app.jpeg.fails = true;
    const n = app.sent('ack').length;
    for (let i = 0; i < 2; i++) { app.ws.show(); await app.run(20); }
    assert.doesNotMatch(said(app), /could not be shown/);
    app.ws.show(); await app.run(20);
    assert.match(said(app), /The picture could not be shown/);
    assert.equal(app.sent('ack').length, n + 3);
    assert.equal(app.warnings.filter(w => w[0] === 'picture:').length, 3);
    app.jpeg.fails = false; app.ws.show(); await app.run(7000);
    assert.equal(app.veil, null);
    assert.equal(app.status, '');
  }
});

test('6: a request the PC could not read is no wrong PIN', async () => {
  const app = await launch({ signedIn: false, routes: { login: { status: 400, body: { error: 'unreadable' } } } });
  await app.type('#pin', '12345678'); await app.press('#loginBtn'); await app.run(50);
  assert.equal(app.message, "The PC didn't get that, try again.");
  assert.equal(app.$('#pin').value, '12345678');
  assert.equal(app.$('#pin').classList.contains('shake'), false);
  app.routes.login = { status: 401, body: { error: 'wrong' } };
  await app.press('#loginBtn'); await app.run(50);
  assert.equal(app.message, 'Wrong PIN.');
  assert.equal(app.$('#pin').value, '');
  assert.equal(app.$('#pin').classList.contains('shake'), true);
});

test('6: a QR key is sent again by itself, twice at most', async () => {
  for (const [error, status] of [['busy', 429], ['unreadable', 400]]) {
    const hash = '#k=abcdefghijklmnop1234', tries = a => a.requests.filter(r => r.url === 'login');
    let n = 0;
    const ok = await launch({ signedIn: false, hash, routes: { login: () => (++n < 3 ? { status, body: { error } } : { ok: true }) } });
    await ok.run(3000);
    assert.equal(tries(ok).length, 3, error);
    assert.equal(ok.onLogin, false, error);
    assert.equal(tries(ok)[2].json.key, 'abcdefghijklmnop1234');
    const no = await launch({ signedIn: false, hash, routes: { login: { status, body: { error } } } });
    await no.run(10000);
    assert.equal(tries(no).length, 3, error);
    assert.match(no.message, /Scan the QR code/);
  }
});

test('a wrong QR key is not sent twice', async () => {
  const app = await launch({ signedIn: false, hash: '#k=abcdefghijklmnop1234', routes: { login: { status: 401, body: { error: 'wrong' } } } });
  await app.run(3000);
  assert.equal(app.requests.filter(r => r.url === 'login').length, 1);
  assert.match(app.message, /out of date/);
});

test('1: signing out leaves the page even when the PC does not close the connection', async () => {
  const app = await launch();
  await app.press('#logoutBtn'); await app.run(100);
  assert.equal(app.onLogin, true);
  assert.ok(app.ws.closedByPage);
  assert.ok(app.decoder.state === 'closed', 'no decoder stays behind');
  assert.equal(app.get('frame'), null);
});

test('99: choices survive a reconnect when storage is blocked or full', async () => {
  for (const kind of ['blocked', 'full']) {
    const app = await launch(kind === 'blocked' ? { storage: 'blocked' } : { storage: { quality: 'high', fps: 60 } });
    app.storageFull = true;
    await app.press('[data-q="low"]'); await app.press('[data-fps="30"]');
    app.ws.end(1006); await app.run(1700);
    assert.equal(app.sent('quality')[0].v, 'low', kind);
    assert.equal(app.sent('fps')[0].v, 30, kind);
  }
});

// ------------------------------------------------------------ keeping the phone awake
test('60: the keep-awake video loads again after a failed load', async () => {
  const app = await launch({ wakeLock: false });
  const video = app.$('video') || (await app.press('#modeBtn'), app.$('video'));
  video.pause(); video.loaded = false; app.pc.up = false;
  await app.press('#modeBtn');
  assert.ok(video.error);
  app.pc.up = true; await app.press('#modeBtn');
  assert.equal(video.paused, false);
});

test('61: the phone may sleep when the PC has been away for 2 minutes, until a tap or the PC', async () => {
  const app = await launch();
  await app.press('#modeBtn');
  assert.equal(app.awake(), true);
  app.pc.up = false; app.ws.end(1006);
  await app.run(100000);
  assert.equal(app.awake(), true);
  await app.run(30000);
  assert.equal(app.awake(), false);
  await app.run(30000);
  assert.equal(app.awake(), false);
  await app.press('#modeBtn');
  assert.equal(app.awake(), true, 'someone is there');
  await app.run(125000);
  assert.equal(app.awake(), false);
  app.pc.up = true; await app.run(17000);
  assert.equal(app.awake(), true, 'the PC is back');
});

// ------------------------------------------------------------ sound
async function listening(opt = {}) {
  const app = await launch({ ...opt, storage: { sound: 1, ...opt.storage } });
  await app.tap(100, 600); await app.run(50);
  assert.equal(app.sound.state, 'running');
  return app;
}
const lag = app => app.get('playAt') - app.sound.currentTime;
async function play(app, seconds) { for (let i = 0; i < seconds * 50; i++) { app.aws.recv(chunk); await app.run(20); } }
async function stall(app, seconds) { await app.run(seconds * 1000); for (let i = 0; i < seconds * 50; i++) app.aws.recv(chunk); }
function overlap(app) {   // the longest two chunks that are both heard overlap, in seconds
  const s = app.sound.sources.filter(x => !x.stopped).sort((a, b) => a.at - b.at);
  return Math.max(0, ...s.slice(1).map((x, i) => s[i].end - x.at));
}

test('45/114: the lag left by Wi-Fi stalls is worked off while the sound goes on', async () => {
  const app = await listening();
  await play(app, 2);
  assert.ok(lag(app) < 0.14, `at the start ${lag(app)}`);
  for (let i = 0; i < 3; i++) { await stall(app, 0.4); await play(app, 1); }
  assert.ok(lag(app) > 0.25, `after the stalls ${lag(app)}`);
  await play(app, 20);
  assert.ok(lag(app) < 0.31, `after 20 s ${lag(app)}`);
  await play(app, 220);
  assert.ok(lag(app) < 0.16, `after 4 minutes ${lag(app)}`);
  assert.ok(app.sound.sources.every(s => s.playbackRate.value <= 1.02));
  assert.ok(overlap(app) < 0.001, `overlap ${overlap(app)}`);
  const s = app.sound.sources;
  assert.ok(s.slice(-9000).every((x, i, a) => !i || x.at - a[i - 1].end < 0.001), 'no gaps either');
});

test('50: short silences are no Wi-Fi trouble once the PC marks them; a late delivery is, however long', async () => {
  const app = await listening();
  for (let i = 0; i < 5; i++) { await play(app, 0.2); app.aws.recv({ t: 'quiet' }); await app.run(350); }
  assert.ok(app.get('lead') < 0.101, `${app.get('lead')}`);
  await play(app, 0.5); await stall(app, 0.8);
  assert.ok(app.get('lead') > 0.14);
  assert.ok(overlap(app) < 0.001);
});

test('50: a PC that sends no marks is judged as before', async () => {
  const app = await listening();
  await play(app, 0.5); await app.run(300); await play(app, 0.5);
  assert.ok(app.get('lead') > 0.14);
  await app.run(3000); await play(app, 0.5);
  assert.ok(app.get('lead') < 0.16);
});

test('46: after an interruption the lit Sound button brings the sound back, and so does any tap', async () => {
  for (const how of ['#soundBtn', '#modeBtn', 'state', 'wake']) {
    const app = await listening();
    app.audio.needsTap = true; app.audio.interrupted = true;
    app.sound.become('interrupted'); await app.run(3000);
    app.audio.interrupted = false;
    if (how === 'state') { app.audio.needsTap = false; app.sound.become('suspended'); }
    else if (how === 'wake') { await app.hide(); app.audio.needsTap = false; await app.show(); }
    else await app.press(how);
    await app.run(100);
    assert.equal(app.sound.state, 'running', how);
    assert.equal(app.get('wantSound'), true, how);
  }
});

test('46: the Sound button still switches off, also when the phone refuses to play', async () => {
  const app = await listening();
  await app.press('#soundBtn'); await app.run(50);
  assert.equal(app.get('wantSound'), false);
  assert.equal(app.sound.state, 'suspended');
  await app.press('#soundBtn'); await app.run(6000);
  app.audio.interrupted = true; app.sound.become('interrupted');
  await app.press('#soundBtn'); await app.run(300);
  assert.equal(app.get('wantSound'), true);
  await app.press('#soundBtn');
  assert.equal(app.get('wantSound'), false);
});

test('46: sound saved as on: Connect starts it; without a tap the page says one is needed', async () => {
  const a = await launch({ signedIn: false, storage: { sound: 1 }, before: app => { app.audio.needsTap = true; } });
  await a.type('#pin', '1234567'); await a.press('#loginBtn'); await a.run(300);
  assert.equal(a.sound.state, 'running');
  assert.equal(a.aws.readyState, 1);
  assert.equal(a.all('/audio').length, 1);
  const b = await launch({ storage: { sound: 1 }, before: app => { app.audio.needsTap = true; } });
  await b.run(2000);
  assert.equal(b.status, 'Tap the screen for sound');
  await b.tap(100, 100); await b.run(100);
  assert.equal(b.sound.state, 'running');
});

test('47: nothing queued before an interruption or a pause plays on top of the new sound', async () => {
  const app = await listening();
  await play(app, 1); await stall(app, 0.4);   // a full queue
  app.sound.become('interrupted'); app.aws.recv(chunk);
  await app.run(2000); await play(app, 0.5);
  assert.ok(overlap(app) < 0.001, `${overlap(app)}`);
  await app.press('#soundBtn'); await app.run(5000); await app.press('#soundBtn'); await app.run(50);
  await play(app, 0.5);
  assert.ok(overlap(app) < 0.001, `${overlap(app)}`);
});

test('48: a sound socket opened while the PC was away does not block the sound afterwards', async () => {
  const app = await listening();
  app.pc.up = false; app.ws.end(1006); await app.run(200);
  await app.tap(100, 100); await app.run(1000);
  app.pc.up = true; await app.run(8000);
  assert.equal(app.ws.readyState, 1);
  assert.equal(app.aws.readyState, 1);
  assert.ok(app.aws.madeAt >= app.ws.openedAt);
  assert.equal(app.get('aws.readyState'), 1);
});

test('49: Sound off and on again at once plays', async () => {
  const app = await listening();
  app.audio.suspendDelay = 300;
  await app.press('#soundBtn', 5); await app.press('#soundBtn', 5); await app.run(1000);
  assert.equal(app.get('wantSound'), true);
  assert.equal(app.sound.state, 'running');
});

test('51/115: the sound engine stops with the session, with 4002, and after some seconds without the PC', async () => {
  const a = await listening();
  a.ws.end(4001); await a.run(100);
  assert.equal(a.sound.state, 'suspended');
  assert.equal(a.get('wantSound'), true);
  const b = await listening();
  b.aws.end(4002); await b.run(100);
  assert.equal(b.sound.state, 'suspended');
  assert.deepEqual([b.get('wantSound'), b.get("load('sound')")], [false, '1'], 'off for now, but on again at the next launch');
  const c = await listening();
  c.pc.up = false; c.ws.end(1006); await c.run(3000);
  assert.equal(c.sound.state, 'running', 'a hiccup does not stop it');
  await c.run(5000);
  assert.equal(c.sound.state, 'suspended');
  c.pc.up = true; await c.run(8000);
  assert.equal(c.sound.state, 'running');
  assert.equal(c.aws.readyState, 1);
});

// ------------------------------------------------------------ when it was pressed: the PC leaves out what comes late
test('every press and every ping says when it was, on the page\'s own clock; letting go and moving need not', async () => {
  const app = await launch({ storage: { mode: 'direct' } }); await app.press('#keysBtn'); await app.run(300);
  const at = app.clock.now; await app.press('#keys [data-k="esc"]');
  const key = app.sent('key').at(-1); assert.ok(key.pt >= at && key.pt <= app.clock.now, String(key.pt)); assert.equal(key.e, 0);
  await app.press('#holdBtn'); await app.press('#holdBtn'); await app.run(50);
  assert.ok(app.sent('down').at(-1).pt > key.pt); assert.equal(app.sent('up').at(-1).pt, undefined);
  app.get("sendText('hi'); sendKeys(['ctrl', 'c']); send({ t: 'scroll', dy: 5, dx: 0 })");
  for (const t of ['text', 'combo', 'scroll']) assert.equal(app.sent(t).at(-1).pt, app.clock.now, t);
  await app.run(2100); const ping = app.sent('ping').at(-1); assert.equal(ping.n, ping.at); assert.equal(ping.e, 0);
});

test('a clock that stood still while the phone slept begins a new era, one that ran on does not', async () => {
  const app = await launch(), eras = () => app.sent('ping').map(m => m.e);
  await app.hide(); await app.freeze(600000); await app.show(); await app.run(50); assert.equal(eras().at(-1), 0);
  await app.hide(); app.clock.wall += 600000; await app.show(); await app.run(50);   // Date went on, performance.now() didn't
  assert.equal(eras().at(-1), 1, 'the ping on waking says so already');
  for (let i = 0; i < 4; i++) { app.clock.wall += 200; await app.run(2000); }
  assert.equal(eras().at(-1), 2, 'small steps add up'); await app.run(6000); assert.equal(eras().at(-1), 2);
  app.clock.wall += 3000; app.get("sendKeys(['a'])"); assert.equal(app.sent('key').at(-1).e, 3, 'a press notices it too');
});

test('the PC refused something that came late: the page says so and forgets what its text box holds', async () => {
  const app = await launch(); await app.press('#typeBtn'); await app.run(300);
  const kb = app.$('#kb'); kb.value += 'word'; await app.fire(kb, 'input', { data: 'word' }); await app.run(20); assert.equal(app.sent('text').length, 1);
  app.ws.recv({ t: 'late' }); await app.run(20);
  assert.equal(app.status, "That reached the PC too late, so it wasn't done"); assert.equal(kb.value, '    ');
  kb.value = '   '; await app.fire(kb, 'input', {}); assert.equal(app.sent('key').filter(m => m.key === 'backspace').length, 1, 'not one for each letter that never got there');
});
