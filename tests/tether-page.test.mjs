// The PC window's page (tether/page) without the window: words and safety in Node, everything else in a headless Chrome
// with a temp profile of its own, started by the first case that needs it. Python's side is a stand-in; PIN, key and
// addresses are made up here.
//   node --test tests/tether-page.test.mjs
//   node --test --test-name-pattern="^Node:" tests/tether-page.test.mjs     only the cases without a browser
//   TETHER_SHOTS=<folder> node --test tests/tether-page.test.mjs     also leaves pictures of the screens there
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url)), PAGE = path.join(HERE, '..', 'tether', 'page');
const read = (n) => fs.readFileSync(path.join(PAGE, n), 'utf8');
const VENV = [path.join(HERE, '..', '..', '.venv', 'Scripts', 'python.exe'), path.join(HERE, '..', '.venv', 'Scripts', 'python.exe')].find((p) => fs.existsSync(p));
const CHROME = ['C:/Program Files/Google/Chrome/Application/chrome.exe'].find((p) => fs.existsSync(p));
const SHOTS = process.env.TETHER_SHOTS || '';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function py(code, input) { // text or bytes in, text out; nothing on the command line but the code
  const r = spawnSync(VENV, ['-c', code], { input, windowsHide: true, maxBuffer: 1 << 26 });
  assert.equal(r.status, 0, String(r.stderr)); return String(r.stdout).trim();
}

// what only Python knows: the question of tether/consent.py, and the phone page's steps
const FROM_PY = JSON.parse(py(`import sys,json\nsys.path.insert(0,${JSON.stringify(path.join(HERE, '..'))})\nsys.dont_write_bytecode=True\nfrom tether import window as w, consent as c\nprint(json.dumps({"steps":w.phone_steps(),"ask":{"text":c.TEXT,"yes":c.YES,"no":c.NO}}))`));

// ---- made-up data
const LINK = 'https://192.168.1.24:8765/#k=TESTkeyTESTkeyTESTkeyTESTkeyTESTkeyTESTkey1';
const FINGER = Array.from({ length: 32 }, (_, i) => (i * 7 + 3).toString(16).padStart(2, '0')).join(':');
const QR = JSON.parse(py('import sys,json,qrcode\nq=qrcode.QRCode(border=0)\nq.add_data(sys.stdin.read())\nq.make()\nprint(json.dumps(["".join("1" if c else "0" for c in r) for r in q.get_matrix()]))', LINK));
const noon = new Date(); noon.setHours(0, 5, 0, 0);
const OFF = { status: 'off', codes: null, net: null, phones: [], away: 0, fail: null, others: [], version: '1.0.0', name: 'Zebra' };
const CODES = { pin: '48210735', digits: 8, url: 'https://192.168.1.24:8765', qr: QR, finger: FINGER, port: 8765, movedFrom: null, ip: '192.168.1.24', viewOnly: false };
const ON = { ...OFF, status: 'on', codes: CODES, net: { ok: true, why: '', name: 'Example Wi-Fi' } };
const IPHONE = { id: 'a1', name: 'iPhone', ip: '192.168.1.31', since: noon.getTime() / 1000, watching: true };
const GONE = { id: 'd4', name: 'iPhone', ip: '192.168.1.40', since: noon.getTime() / 1000 };
const IPAD = { id: 'b2', name: 'iPad', ip: '192.168.1.32', since: noon.getTime() / 1000 - 86400, watching: false };
const at = (days) => { const d = new Date(noon.getTime() - days * 864e5), two = (n) => String(n).padStart(2, '0'); return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} 12:05 AM`; };

// ---- Node
test('Node: the page takes nothing from outside and puts nothing in as markup', () => {
  const js = read('tether.js'), html = read('index.html'), css = read('tether.css');
  assert.doesNotMatch(js, /innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|DOMParser/);
  assert.doesNotMatch(js, /fetch\(|XMLHttpRequest|WebSocket|localStorage|sessionStorage|console\.|navigator\.clipboard|location/);
  assert.doesNotMatch(html + css, /(src|href)=|url\(|@import/);
  assert.ok(html.includes(`content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"`));
});
test('Node: the name is written nowhere in the page', () => {
  for (const f of ['index.html', 'tether.css', 'tether.js']) assert.doesNotMatch(read(f).replace(/window\.tether|tether\.(css|js)/g, ''), /\bTether\b/, f);
});
test('Node: each place Python fills is there once', () => {
  const html = read('index.html');
  for (const k of ['/*SUITE_CSS*/', '/*CSS*/', '/*SUITE_ICONS*/', '/*SUITE_JS*/', '/*DATA*/null', '/*ASK*/null', '<!--STEPS-->', '/*EXTRA*/', '/*JS*/', 'THEME']) assert.equal(html.split(k).length, 2, k);
});
test('Node: every icon is Lucide, as it is drawn there; the page draws none itself', () => {
  const names = new Set([...read('icons.js').matchAll(/^  (\w+): \[/gm)].map((m) => m[1]));
  for (const [, n] of read('index.html').matchAll(/data-ic="(\w+)"/g)) assert.ok(names.has(n), n);
  assert.ok(['phone', 'tablet', 'monitor', 'power'].every((n) => names.has(n))); assert.doesNotMatch(read('tether.js'), /<svg|createElementNS|[' ][Mm]\d+[ .\d]/);
});
test('Node: the colours are the kit\u2019s own', () => {
  assert.doesNotMatch(read('tether.css').replace(/background:#fff/, ''), /#[0-9a-f]{3,8}\b|rgba?\(|cubic-bezier|@keyframes|\.(tbar|lights|toast|veil|menu)\b[^,{]*\{/i); // #fff: the QR code's paper
});

// ---- Chrome
const API = `window.calls=[];window.answer={};window.pywebview={api:{}};
for(const n of ['state','turn_on','turn_off','disconnect','disconnect_all','copy','agree','decline','open_folder','win_theme','win_motion','win_frame','win_fullscreen','win_min','win_zoom','win_close','win_drag','win_state','quit','win_edit','win_size','win_stay','win_startup','win_parts'])
 window.pywebview.api[n]=(...a)=>{window.calls.push([n,...a]);const r=window.answer[n];return typeof r==='function'?r(...a):Promise.resolve(r===undefined?(n==='state'?null:n==='win_state'?{max:false,fullscreen:false,hidden:false}:{ok:true}):r)};
window.errs=[];addEventListener('error',(e)=>errs.push(String(e.message)));addEventListener('unhandledrejection',(e)=>errs.push(String(e.reason)));
addEventListener('securitypolicyviolation',(e)=>errs.push('CSP '+e.violatedDirective));`;
let proc, ws, S, dir, id = 0; const waits = new Map();
const send = (method, params = {}, sessionId = S) => new Promise((r, j) => { waits.set(++id, [r, j]); ws.send(JSON.stringify({ id, method, params, sessionId })); });
const ev = async (fn, ...a) => {
  const src = typeof fn === 'function' ? `(${fn})(${a.map((x) => JSON.stringify(x)).join(',')})` : fn;
  const r = await send('Runtime.evaluate', { expression: src, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
  return r.result.value;
};
const show = (s) => ev((x) => window.tether.show(x), s);
const text = (sel) => ev((q) => document.querySelector(q).innerText.replace(/\s+/g, ' ').trim(), sel);
const calls = () => ev('window.calls.splice(0).filter(c=>!["state","win_state","win_parts"].includes(c[0]))');
const click = (sel) => ev((q) => document.querySelector(q).click(), sel);
async function key(k, mod = 0) {
  const code = { Enter: 13, Escape: 27, Tab: 9, ' ': 32, F11: 122 }[k], extra = k === 'Enter' ? { text: '\r' } : k === ' ' ? { text: ' ' } : {};
  await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code: k === ' ' ? 'Space' : k, windowsVirtualKeyCode: code, modifiers: mod, ...extra });
  await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code: k === ' ' ? 'Space' : k, windowsVirtualKeyCode: code, modifiers: mod });
}
const media = (o) => send('Emulation.setEmulatedMedia', { features: Object.entries(o).map(([name, value]) => ({ name, value })) });
async function open(state = null, { w = 400, h = 760, dpr = 1, theme = 'dark', calm = true } = {}) {
  await start();
  await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: dpr, mobile: false });
  await media({ 'prefers-reduced-motion': calm ? 'reduce' : 'no-preference' });
  const parts = { '/*SUITE_CSS*/': read('suite.css'), '/*SUITE_ICONS*/': read('icons.js'), '/*SUITE_JS*/': read('suite.js'), '/*CSS*/': read('tether.css'), '/*DATA*/null': JSON.stringify(state).replace(/</g, '\\u003c'), '/*EXTRA*/': API, '<!--STEPS-->': FROM_PY.steps, '/*ASK*/null': JSON.stringify(FROM_PY.ask), '/*JS*/': read('tether.js'), THEME: theme };
  const html = read('index.html').replace(/\/\*(?:SUITE_CSS|SUITE_ICONS|SUITE_JS|DEVICES|CSS|EXTRA|JS)\*\/|\/\*(?:DATA|ASK)\*\/null|<!--STEPS-->|THEME/g, (m) => parts[m]); // as window.py build_page()
  const f = path.join(dir, 'page.html'); fs.writeFileSync(f, html);
  await send('Page.navigate', { url: pathToFileURL(f).href });
  for (let i = 0; i < 100; i++) { await sleep(40); if (await ev('document.readyState==="complete"&&!!window.tether&&!!window.calls').catch(() => false)) break; }
  assert.ok(await ev('document.readyState==="complete"&&!!window.tether&&!!window.calls'), 'the page did not load');
  await sleep(60);
}
async function shot(name) {
  const { data } = await send('Page.captureScreenshot', { format: 'png' }); const b = Buffer.from(data, 'base64');
  if (SHOTS && name) fs.writeFileSync(path.join(SHOTS, name + '.png'), b);
  return b;
}
const grey = (png, b) => Number(py(`import sys,cv2,numpy as n\ni=cv2.imdecode(n.frombuffer(sys.stdin.buffer.read(),n.uint8),0)[${b[1]}:${b[1] + b[2]},${b[0]}:${b[0] + b[2]}]\nprint(int(((i>4)&(i<251)).sum()))`, png));
// The whole window as a phone's camera sees it: turned, larger, a little soft. Every view must read the same.
// A view counts as read when either of OpenCV's two detectors reads it.
const decode = (png) => JSON.parse(py(`import sys,cv2,json,numpy as n
i=cv2.imdecode(n.frombuffer(sys.stdin.buffer.read(),n.uint8),1); h,w=i.shape[:2]; out=[]
for a in (-15,-6,0,6,15):
  for s in (1.3,1.9):
    M=cv2.getRotationMatrix2D((w/2,h/2),a,s); M[0,2]+=w*(s-.6)/2; M[1,2]+=h*(s-.6)/2
    v=cv2.GaussianBlur(cv2.warpAffine(i,M,(int(w*(s+.4)),int(h*(s+.4))),borderValue=(40,40,40)),(3,3),0)
    out.append(cv2.QRCodeDetector().detectAndDecode(v)[0] or cv2.QRCodeDetectorAruco().detectAndDecode(v)[0])
print(json.dumps(out))`, png));

let started = null; const start = () => (started ||= launch());
async function launch() {
  assert.ok(CHROME && VENV, 'needs Chrome and the .venv');
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tether-page-'));
  proc = spawn(CHROME, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + path.join(dir, 'profile'), '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync', '--disable-background-networking', '--disable-gpu', '--mute-audio', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'], windowsHide: true });
  const url = await new Promise((r, j) => { let b = ''; const t = setTimeout(() => j(new Error('Chrome did not start')), 30000); proc.stderr.on('data', (d) => { b += d; const m = /DevTools listening on (ws:\S+)/.exec(b); if (m) { clearTimeout(t); r(m[1]); } }); });
  ws = new WebSocket(url); await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
  ws.onmessage = (e) => { const m = JSON.parse(e.data), w = waits.get(m.id); if (w) { waits.delete(m.id); m.error ? w[1](new Error(m.error.message)) : w[0](m.result); } };
  const { targetId } = await send('Target.createTarget', { url: 'about:blank' }, undefined);
  S = (await send('Target.attachToTarget', { targetId, flatten: true }, undefined)).sessionId;
  await send('Page.enable'); await send('Runtime.enable'); await send('Emulation.setFocusEmulationEnabled', { enabled: true });
}
after(async () => {
  // this Chrome with all its processes at once: asked to close, some of them write their profile again seconds later
  if (proc && proc.exitCode === null) spawnSync('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
  // Windows lets go of the last files some seconds later
  let why = null; const end = Date.now() + 60000;
  while (dir && fs.existsSync(dir) && Date.now() < end) { await fs.promises.rm(dir, { recursive: true, force: true }).then(() => { why = null; }, (e) => { why = e.code; }); await sleep(300); }
  assert.equal(why, null, 'its temp folder stays behind');
});
const clean = async () => assert.deepEqual(await ev('window.errs'), []);

test('off: name, one large button, one line; no codes', async () => {
  await open(OFF);
  assert.equal(await text('h1'), 'Zebra is off'); assert.equal(await ev('document.title'), 'Zebra', 'the name alone: the kit puts it into its own words');
  assert.doesNotMatch(await text('.tbar'), /\d/); // no version
  assert.match(await text('#offcard'), /^Turn on Your phone can.t connect while this is off\.$/);
  assert.ok(await ev('document.querySelector("#on").offsetHeight>=64&&!document.querySelector("#onview").offsetHeight&&!document.querySelector("#foot").offsetHeight'));
  await clean();
});
test('turn on: busy at once, calls once, then on; focus follows; said aloud', async () => {
  await open(OFF);
  await ev('document.querySelector("#on").focus()'); await key('Enter'); await key('Enter');
  assert.equal(await text('#on'), 'Starting…'); assert.deepEqual(await calls(), [['turn_on']]);
  await show({ ...OFF, status: 'starting' }); assert.equal(await text('h1'), 'Zebra is starting');
  await click('#cancel'); assert.equal(await text('#on'), 'Turning off…'); assert.deepEqual(await calls(), [['turn_off']]); await show({ ...OFF, status: 'stopping' }); assert.ok(await ev('document.querySelector("#cancel").hidden')); await show(OFF); await show({ ...OFF, status: 'starting' });
  await show(ON);
  assert.equal(await text('h1'), 'Zebra is on'); assert.equal(await text('#badge'), 'On');
  assert.equal(await ev('document.activeElement.id'), 'head');
  assert.match(await text('#say'), /Zebra is on\. The PIN and QR code are on the screen\./);
  assert.ok(!(await ev('document.querySelector("#say").textContent+document.title')).includes('4821'));
  await clean();
});
test('a turn on that fails goes back to off and says so', async () => {
  await open(OFF); await ev('window.answer.turn_on={ok:false}'); await click('#on'); await sleep(80);
  assert.equal(await text('#on'), 'Turn on'); assert.equal(await text('.toast'), 'Could not turn on, try again');
});
test('on: PIN in two groups, address, network, copy', async () => {
  await open(ON);
  assert.deepEqual(await ev('[...document.querySelectorAll("#pin .g")].map(n=>n.textContent)'), ['4821', '0735']);
  assert.equal(await ev('document.querySelector("#pin .sr").textContent'), '4 8 2 1, 0 7 3 5');
  assert.equal(await text('#url'), CODES.url); assert.match(await text('#nethint'), /Example Wi-Fi/);
  await click('#copypin'); await click('#copyurl'); await sleep(50);
  assert.deepEqual(await calls(), [['copy', 'pin'], ['copy', 'address']]); assert.equal(await text('#copypin'), 'Copied');
  await sleep(1900); assert.equal(await text('#copypin'), 'Copy');
  assert.ok(!(await ev('document.documentElement.outerHTML')).includes('TESTkey')); await clean();
});
test('the QR code on the screen decodes, in every size and both looks', async () => {
  for (const [w, h, dpr, theme] of [[400, 760, 1, 'dark'], [400, 620, 1, 'light'], [340, 420, 1, 'dark'], [340, 420, 1.25, 'dark'], [400, 620, 1.5, 'light'], [400, 620, 1.25, 'light'], [433, 640, 1.75, 'dark'], [1000, 700, 2, 'dark']]) {
    await open(ON, { w, h, dpr, theme });
    const where = `${w}x${h}@${dpr} ${theme}`;
    assert.deepEqual(decode(await shot(`on-${w}-${dpr}-${theme}`)), Array(10).fill(LINK), where);
    const q = await ev(`(()=>{const c=document.querySelector('#qr'),r=c.getBoundingClientRect(),n=${QR.length + 8},m=c.width/n,g=c.getContext('2d'),d=(x,y)=>g.getImageData(x*m+1,y*m+1,1,1).data[0];
      return {css:r.width,whole:Number.isInteger(m),exact:Math.abs(r.width*devicePixelRatio-c.width)<.01,white:[0,1,2,3].every(i=>d(i,i)===255&&d(n-1-i,n-1-i)===255&&d(i,10)===255),dark:d(4,4)===0,inside:r.right<=innerWidth&&r.left>=0,box:[r.left+4*m/devicePixelRatio,r.top+4*m/devicePixelRatio,c.width/devicePixelRatio-8*m/devicePixelRatio].map(v=>Math.round(v*devicePixelRatio))}})()`);
    assert.equal(grey(await shot(), q.box), 0, where + ': every square on whole pixels');
    assert.ok(q.whole && q.exact && q.white && q.dark && q.inside && q.css >= 150, where + JSON.stringify(q));
  }
});
test('nothing is cut or runs off sideways from 340 x 420 up', async () => {
  const many = { ...ON, others: [{ port: 8765 }], codes: { ...CODES, port: 8766, movedFrom: 8765, viewOnly: true }, net: { ok: false, why: 'not_home', name: 'Ethernet 3' }, phones: [IPHONE, IPAD, { ...IPHONE, id: 'c', name: 'W'.repeat(60) }], away: 1, absent: [GONE], guard: { unread: true, outside: '203.0.113.200' } };
  for (const [w, h] of [[340, 420], [400, 760], [700, 500], [1400, 900]]) for (const st of [many, OFF, { ...OFF, fail: { why: 'libraries', text: 'aiohttp, av, dxcam' } }]) {
    await open(st, { w, h }); if (st.codes) { await click('#helpbtn'); await click('#another'); } await sleep(30);
    const bad = await ev(`[...document.querySelectorAll('main *,footer *')].filter(n=>{if(!n.getClientRects().length||n.closest('.sr')||n.closest('svg'))return false;const r=n.getBoundingClientRect();return r.left<-.5||r.right>innerWidth+.5||(getComputedStyle(n).display!=='inline'&&n.scrollWidth>n.clientWidth+1&&n.clientWidth>0)}).map(n=>n.tagName+'.'+n.id+n.className)`);
    assert.deepEqual(bad, [], `${w}x${h}`); assert.ok(await ev('document.querySelector("main").scrollWidth<=document.querySelector("main").clientWidth'));
    if (st.codes) assert.ok(await ev('(()=>{const r=document.querySelector("#off").getBoundingClientRect();return r.bottom<=innerHeight&&r.height>=31})()'), 'Turn off always in sight');
    if (w === 340) await shot(st === many ? 'full-340' : 'off-340' + (st.fail ? '-fail' : ''));
  }
});
test('turning off takes the codes out of the page', async () => {
  for (const status of ['stopping', 'off', 'starting']) {
    await open(ON); await show({ ...ON, phones: [IPHONE] }); await show({ ...OFF, status });
    const h = await ev('document.documentElement.outerHTML+document.body.innerText+document.title');
    for (const x of ['4821', '0735', '4 8 2 1', '192.168.1', '8765', '17 1E']) assert.ok(!h.replace(/<script[\s\S]*?<\/script>/g, '').includes(x), status + ' ' + x);
    assert.deepEqual(await ev('[document.querySelector("#qr").width,document.querySelector("#qr")._rows]'), [0, '']);
  }
  await open(ON); await show({ ...ON, status: 'off' }); assert.equal(await text('#pin'), '', 'codes that come with "off" are not drawn'); await clean();
});
test('phones: rows, times, disconnect one and all, a new PIN', async () => {
  await open(ON); assert.match(await text('#phonecard'), /No phone is connected yet/);
  await show({ ...ON, phones: [IPHONE, IPAD] });
  const t = await ev('document.querySelector("#phones").innerText.replace(/\\u00a0/g," ")');
  assert.ok(/iPhone 192\.168\.3\.31\s+Watching since /.test(t) && t.includes('Watching since ' + at(0)) && t.includes('Connected since ' + at(1)), t);
  assert.match(await text('#say'), /iPhone connected\. iPad connected\./); assert.equal(await text('#phoneh'), '2 connected'); assert.equal(await text('#badge'), 'On · 2 connected'); assert.ok(await ev('document.querySelector("#nethint").hidden'));
  await ev('document.querySelector("#phones button").focus()'); await key(' '); await sleep(50);
  assert.deepEqual(await calls(), [['disconnect', 'a1']]);
  await show({ ...ON, phones: [IPAD], codes: { ...CODES, pin: '11112222' } });
  assert.equal(await text('.toast'), 'iPhone disconnected, PIN and QR code are new');
  assert.equal(await ev('document.activeElement.getAttribute("aria-label")'), 'Disconnect iPad at 192.168.1.32');
  await click('#another'); await sleep(40); assert.match(await text('#pin'), /1111 2222/);
  await show({ ...ON, phones: [IPHONE, IPAD] }); await click('#alloff'); assert.deepEqual(await calls(), [['disconnect_all']]);
  await clean();
});
test('what matters is in sight without scrolling', async () => {
  const seen = (sel) => ev((q) => { const r = document.querySelector(q).getBoundingClientRect(), m = document.querySelector('main').getBoundingClientRect(); return r.height > 0 && r.top >= m.top && r.bottom <= m.bottom + .5; }, sel);
  const warned = { ...ON, codes: { ...CODES, url: 'http://192.168.1.24:8765' }, net: { ok: false, why: 'no_wifi', name: null } };
  for (const [w, h, st, want] of [
    [340, 420, warned, ['#qr', '#pin', '#copypin']],
    [340, 420, ON, ['#qr', '#pin', '#copypin']],
    [400, 620, warned, ['#qr', '#pin', '#url', '.notice']],
    [340, 420, { ...ON, phones: [IPHONE] }, ['#another', '#phoneh', '#phones li', '#phones button']],
    [400, 620, { ...warned, phones: [IPHONE] }, ['#another', '.notice:nth-child(2)', '#phones li']],
    [400, 760, { ...ON, phones: [IPHONE, IPAD, { ...IPHONE, id: 'c3' }] }, ['#another', '#helpbtn', '#phones li:nth-child(3)', '#newcodes']],
    [400, 760, warned, ['#url', '.notice:nth-child(2)', '#helpbtn']],
  ]) {
    await open(st, { w, h });
    assert.deepEqual(await ev('[...document.querySelectorAll("#phones .nobr")].filter(n=>n.getClientRects().length>1).map(n=>n.textContent)'), [], 'a date breaks');
    const side = await ev('(()=>{const r=document.querySelector("#codecard").getBoundingClientRect();return [r.width,r.left,innerWidth-r.right].map(Math.round)})()');
    assert.ok(side[0] > 300 && Math.abs(side[1] - side[2]) <= 1, 'left and right margin differ: ' + side);
    await shot(`sight-${w}x${h}-${want.length}-${st.phones.length}`);
    for (const x of want) assert.ok(await seen(x), `${w}x${h} ${x} ` + await ev('JSON.stringify([...document.querySelectorAll("#codecard,#qr,#url,.notice,#phones li,#newcodes,main")].map(n=>[n.id||n.className||n.tagName,Math.round(n.getBoundingClientRect().top),Math.round(n.getBoundingClientRect().bottom)]))'));
  }
});
test('no network: a line instead of a code that leads nowhere, and the code once there is one', async () => {
  const none = { ...ON, net: { ok: false, why: 'none', name: null } };
  await open(OFF); await show(none);
  assert.match(await text('#codehint'), /appears here once this PC is on a network/); assert.match(await text('#notes'), /no network connection/);
  assert.ok(await ev('["#codes",".addr"].every(q=>!document.querySelector(q).getClientRects().length)')); assert.doesNotMatch(await text('#say'), /PIN/);
  await show(ON); assert.deepEqual(decode(await shot()), Array(10).fill(LINK)); assert.equal(await text('#url'), CODES.url);
  await show(none); assert.ok(await ev('!document.querySelector("#codes").getClientRects().length')); await show(ON); assert.deepEqual(decode(await shot()), Array(10).fill(LINK)); await clean();
});
test('a phone that is signed in but away stands there in grey, with a Disconnect of its own', async () => {
  await open({ ...ON, away: 1, absent: [GONE] });
  assert.equal(await text('#nophone'), 'No phone is connected right now.'); assert.match(await text('#away'), /^One phone is still signed in and can come back without the PIN\.$/);
  assert.ok((await ev('document.querySelector("#phones li.gone").innerText.replace(/\\s+/g," ")')).startsWith('iPhone 192.168.1.40 Away since ' + at(0)));
  assert.ok(await ev('document.querySelector("#alloff").hidden'), 'one phone has its own button'); assert.ok(await ev('!document.querySelector("#newcodes").hidden'));
  await click('#phones li.gone button'); assert.deepEqual(await calls(), [['disconnect', 'd4']]);
  await show({ ...ON, away: 1, absent: [GONE], phones: [IPHONE] });
  assert.deepEqual(await ev('[...document.querySelectorAll("#phones li")].map(n=>n.classList.contains("gone"))'), [false, true], 'those that are here come first');
  assert.equal(await text('#alloff'), 'Disconnect all, also those away'); await click('#alloff'); assert.deepEqual(await calls(), [['disconnect_all']]);
  await show({ ...ON, phones: [IPHONE, { ...GONE, watching: true }] }); assert.equal(await ev('document.querySelectorAll("#phones li.gone").length'), 0); assert.match(await text('#say'), /^iPhone connected\.$/, 'it is back'); assert.equal(await text('#alloff'), 'Disconnect all');
  await show({ ...ON, away: 2, absent: [GONE, { ...GONE, id: 'e5', ip: '192.168.1.41' }], phones: [IPHONE] }); assert.match(await text('#away'), /^2 more phones are still/);
  await show(ON); assert.ok(await ev('document.querySelector("#away").hidden&&document.querySelector("#alloff").hidden&&document.querySelector("#newcodes").hidden')); assert.match(await text('#nophone'), /yet/);
  await show({ ...ON, phones: [IPHONE] }); assert.ok(await ev('document.querySelector("#alloff").hidden'), 'one phone has its own button'); await clean();
});
test('with a phone connected the codes are one line that opens them again', async () => {
  const there = (q) => ev((x) => document.querySelector(x).getClientRects().length > 0, q);
  await open(ON); assert.deepEqual([await there('#qr'), await there('#another')], [true, false]);
  await ev('document.querySelector("#copypin").focus()'); await show({ ...ON, phones: [IPHONE] });
  assert.deepEqual([await there('#qr'), await there('#pin'), await there('#another')], [false, false, true]); assert.equal(await text('#another'), 'Connect another phone');
  assert.equal(await ev('document.activeElement.id'), 'another', 'the keyboard stays where it was'); assert.ok(await there('#off'));
  await click('#another'); assert.equal(await ev('document.querySelector("#another").getAttribute("aria-expanded")'), 'true'); assert.deepEqual(decode(await shot()), Array(10).fill(LINK));
  await show({ ...ON, phones: [{ ...IPHONE, watching: false }, IPAD] }); assert.ok(await there('#qr'), 'news about phones leaves it open');
  await click('#another'); await sleep(60); assert.equal(await there('#qr'), false);
  await show(ON); assert.deepEqual([await there('#qr'), await there('#another')], [true, false]); assert.deepEqual(decode(await shot()), Array(10).fill(LINK));
  await show({ ...ON, phones: [IPHONE] }); assert.equal(await there('#qr'), false, 'and folded again for the next phone'); await clean();
});
test('who may come in: a PC that can\u2019t read its networks says so, and so does a stranger at the door', async () => {
  await open({ ...ON, guard: { unread: false, outside: null } }); assert.equal(await text('#notes'), '');
  await show({ ...ON, guard: { unread: true, outside: null } }); assert.match(await text('#notes'), /didn.t say which networks this PC is on.*192\.168.*It keeps looking/);
  await show({ ...ON, guard: { unread: false, outside: '203.0.113.9' } }); assert.match(await text('#notes'), /outside your home network \(203\.0\.113\.9\).*turned away.*router.*port 8765/);
  await show(OFF); assert.equal(await text('#notes'), ''); await clean();
});
test('before the first time: the question with its words, and only a yes turns it on', async () => {
  const asks = () => ev('!!document.querySelector(".veil:not(.leaving) #agree")');
  for (const [w, h] of [[340, 420], [400, 760], [227, 280]]) {
    await open(OFF, { w, h }); await ev('void(window.answer.turn_on={ok:false},window.answer.state={...' + JSON.stringify(OFF) + ',ask:true})');
    await click('#on'); await sleep(60); assert.ok(await asks()); assert.deepEqual(await calls(), [['turn_on']]); assert.equal(await ev('document.querySelectorAll(".toast").length'), 0, 'no error');
    assert.equal(await text('#agreep'), 'Use Tether only on a PC that nobody but you uses, or when everybody who uses it knows that Tether is on and has said yes. Owning the PC is not enough. Watching somebody without their knowledge is a crime in many countries.');
    assert.equal(await text('#agreeyes'), 'Nobody else uses this PC, or everybody who does has agreed'); assert.equal(await ev('document.activeElement.id'), 'agreeno', 'an Enter too much is no yes'); await sleep(450); await shot(`agree-${w}`);
    assert.ok(await ev('[...document.querySelectorAll("#agree,#agree *")].every(n=>{const r=n.getBoundingClientRect();return r.left>=-.5&&r.right<=innerWidth+.5})&&document.querySelector("#agree").getBoundingClientRect().bottom<=innerHeight'), `${w}x${h}`);
    assert.ok(await ev('document.querySelector("#agree .body").clientHeight>=58'), `${w}x${h}: at least two lines of the text`);
    await key('Escape'); await sleep(40); assert.equal(await asks(), false); assert.deepEqual(await calls(), [['decline']]);
    await show(OFF); await show({ ...OFF, ask: true }); await click('#agreeno'); await sleep(40); assert.deepEqual(await calls(), [['decline']]); await show(OFF);
    await show({ ...OFF, ask: true }); await ev('void(window.answer.agree={ok:false})'); await click('#agreeyes'); await sleep(40); assert.deepEqual(await calls(), [['agree']]); assert.ok(await asks()); assert.match(await text('.toast'), /Could not keep your answer/);
    await ev('void(window.answer.agree={ok:true})'); await click('#agreeyes'); await sleep(40); assert.deepEqual(await calls(), [['agree']]); await show({ ...OFF, status: 'starting' }); await sleep(40); assert.equal(await asks(), false); assert.deepEqual(await calls(), [], 'a yes is not followed by a no'); await clean();
  }
});
test('a message covers no button and makes way for the question', async () => {
  for (const [w, h] of [[340, 420], [400, 760]]) {
    await open({ ...ON, phones: [IPHONE, IPAD] }, { w, h }); await click('#another'); await sleep(50); await click('#alloff'); await sleep(50);
    assert.deepEqual(await ev('(()=>{const t=document.querySelector(".toast").getBoundingClientRect();return ["#copypin","#copyurl","#off","#qr"].filter(q=>{const r=document.querySelector(q).getBoundingClientRect();return t.height<1||(r.top<t.bottom&&r.bottom>t.top&&r.left<t.right&&r.right>t.left)})})()'), [], `${w}x${h}`);
    await ev('window.tether.askClose(["iPhone"])'); await sleep(50); assert.ok(await ev('!document.querySelector(".toast")&&!!document.querySelector("#ask")'));
  }
});
test('phone rows stay short in a narrow window', async () => {
  await open({ ...ON, phones: [IPHONE, { ...IPHONE, id: 'x', name: 'Android', ip: '192.168.103.131' }] }, { w: 340, h: 420 });
  assert.deepEqual(await ev('[...document.querySelectorAll("#phones .grow")].map(n=>n.innerText.replace(/\\u00a0/g," ").split(/\\n+/).map(x=>x.trim()))'), [['iPhone', '192.168.1.31', at(0)], ['Android', '192.168.103.131', at(0)]]);
  assert.ok(await ev('[...document.querySelectorAll("#phones li")].every(n=>n.offsetHeight<=76)'));
});
test('title bar: 42 px, the drawn logo in the middle, nothing touches at 340, no version', async () => {
  for (const theme of ['dark', 'light']) for (const w of [340, 400, 1000]) {
    await open(OFF, { w, h: 420, theme }); const where = `${w} ${theme}`;
    assert.deepEqual(await ev('[...document.querySelectorAll(".wlogo svg")].map(n=>n.getBoundingClientRect()).map(r=>[Math.round(r.height),Math.round(r.width)])'), [[16, 16], [15, 55]], where);
    const b = await ev('(()=>{const r=q=>{const x=document.querySelector(q).getBoundingClientRect();return [x.left,x.right,x.height]};return {bar:r(".chrome"),gear:r("#gear"),logo:r(".wlogo"),full:r("#wfull"),lights:r(".lights")}})()');
    assert.equal(b.bar[2], 42, where); assert.ok(Math.abs((b.logo[0] + b.logo[1]) / 2 - w / 2) <= 1, where);
    assert.ok(b.gear[0] >= 8 && b.gear[1] + 6 <= b.logo[0] && b.logo[1] + 6 <= b.full[0] && b.full[1] + 8 === b.lights[0] && b.lights[1] <= w - 8, where + JSON.stringify(b));
  }
  await clean();
});
test('Settings: theme and motion, fits at 340 x 420, and the page behind it is up to date again', async () => {
  for (const [w, h] of [[340, 420], [400, 760]]) {
    await open({ ...ON, phones: [IPHONE] }, { w, h }); await click('#gear'); await sleep(30); await shot(`settings-${w}`);
    assert.equal(await text('main'), (await text('main')).replace(/PIN|4821/g, '')); assert.ok(await ev('!document.querySelector("#foot").offsetHeight&&document.querySelector("#gear").classList.contains("on")'));
    const bad = await ev(`[...document.querySelectorAll('main *')].filter(n=>{if(!n.getClientRects().length||n.closest('svg'))return false;const r=n.getBoundingClientRect();return r.left<-.5||r.right>innerWidth+.5||(getComputedStyle(n).display!=='inline'&&n.scrollWidth>n.clientWidth+1&&n.clientWidth>0)}).map(n=>n.tagName+'.'+n.className)`);
    assert.deepEqual(bad, [], `${w}x${h}`); assert.equal(await text('.seg .on'), 'Dark');
    await click('.seg [data-v=light]'); assert.equal(await ev('document.documentElement.className'), 'light'); await click('.switch'); assert.ok(await ev('document.documentElement.classList.contains("oa-reduced")'));
    assert.deepEqual(await calls(), [['win_theme', 'light'], ['win_motion', true]]);
    const next = { ...ON, codes: { ...CODES, pin: '55556666', qr: QR.map((r) => [...r].reverse().join('')) }, phones: [IPHONE, IPAD] };
    await show(next); assert.ok(await ev('!document.querySelector("#onview").getClientRects().length&&!document.querySelector("#foot").offsetHeight'), 'a new state leaves Settings open');
    assert.ok(await ev('document.documentElement.classList.contains("light")'));
    await key('Escape'); await sleep(30); await click('#another'); await sleep(40); assert.match(await text('#pin'), /5555 6666/); assert.ok(await ev('document.querySelector("#foot").offsetHeight>0'));
    assert.equal(await ev('document.querySelector("#qr")._rows'), next.codes.qr.join('')); assert.ok(await ev('document.querySelector("#qr").getBoundingClientRect().width>=150'));
    await click('#gear'); await show(OFF); await click('#gear'); await sleep(30); assert.equal(await text('h1'), 'Zebra is off'); assert.ok(await ev('!document.querySelector("#foot").offsetHeight')); await calls();
  }
  await open(OFF, { theme: 'light' }); await click('#gear'); await sleep(30); assert.equal(await text('.seg .on'), 'Light'); await clean();
});
test('Settings: the bar with Turn off closes and opens with it, and stays right when that is cut short', async () => {
  const foot = () => ev('(()=>{const f=document.querySelector("#foot");return [f.offsetHeight>0,f.getAnimations().length>0]})()');
  await open(ON, { calm: false }); assert.deepEqual(await foot(), [true, false]);
  await click('#gear'); assert.deepEqual(await foot(), [true, true], 'still closing'); await sleep(500); assert.deepEqual(await foot(), [false, false]);
  await click('#gear'); assert.deepEqual(await foot(), [true, true], 'opening'); await sleep(700); assert.deepEqual(await foot(), [true, false]);
  await click('#gear'); await click('#gear'); await sleep(700); assert.deepEqual(await foot(), [true, false], 'back before it was shut');
  assert.equal(await ev('document.querySelector("#foot").style.clipPath'), '');
  await click('#gear'); await show(OFF); await sleep(500); await click('#gear'); await sleep(700); assert.deepEqual(await foot(), [false, false], 'turned off meanwhile');
  await show(ON); await sleep(700); assert.deepEqual(await foot(), [true, false]); await clean();
});
test('words from outside stay words', async () => {
  const x = '<img src=x onerror=errs.push(1)><b>hi</b>';
  await open({ ...ON, name: x, version: x, net: { ok: false, why: 'not_home', name: x }, codes: { ...CODES, url: x, pin: x, finger: x }, phones: [{ ...IPHONE, name: x, ip: x }] });
  await show({ ...OFF, name: x, fail: { why: x, text: x } }); await ev((n) => window.tether.askClose([n]), x);
  assert.equal(await ev('document.querySelectorAll("img").length'), 0); await clean();
});
test('odd or missing data never breaks the page', async () => {
  await open(null);
  for (const s of [null, 5, {}, { status: 'boo' }, { status: 'on' }, { status: 'on', codes: {}, phones: [null, 3, {}], others: [null, {}], net: 'x', fail: 7 }, { ...ON, codes: { ...CODES, qr: ['10', '1'] } }, { ...ON, phones: [{ id: 'z', since: 'soon' }] }]) await show(s);
  await show({ ...ON, codes: { ...CODES, qr: null } }); assert.match(await text('#qrbox'), /Type the address and the PIN instead/);
  await show(ON); assert.equal(await text('#url'), CODES.url); await clean();
});
test('every problem is one plain sentence with what to do', async () => {
  await open(OFF);
  for (const [why, re] of [['no_screen', /Unlock the PC/], ['ports', /Close one of them/], ['libraries', /Start PhoneRemote\.bat/], ['certificate', /certificate/], ['cert_place', /another app.*double-click its shortcut in its folder\..*Open the folder$/], ['cert_read', /Nothing was replaced\. Restart the PC/]]) {
    await show({ ...OFF, fail: { why, text: '' } }); assert.match(await text('#notes'), re);
  }
  await show({ ...OFF, fail: { why: 'other', text: 'It stopped by itself.' } }); assert.equal(await text('#notes'), 'It stopped by itself.');
  await show({ ...OFF, fail: { why: 'constructor', text: '' } }); assert.match(await text('#notes'), /Turn it on again/);
  await show({ ...OFF, status: 'starting', fail: { why: 'ports', text: '' } }); assert.equal(await text('#notes'), '');
  await show({ ...OFF, others: [{ port: 8765 }] }); assert.equal(await text('#notes'), 'Zebra is already running in another window (port 8765). I left it alone.');
  await show({ ...OFF, name: '', others: [{ port: 8765 }] }); assert.match(await text('#notes'), /^Another copy is already running/);
  await show({ ...ON, codes: { ...CODES, port: 8766, movedFrom: 8765 } }); assert.match(await text('#notes'), /Port 8765 is used by another program, so this runs on port 8766\..*Firewall/);
  for (const [why, re] of [['none', /no network connection/], ['no_wifi', /Wi-Fi isn.t connected, so this is its cable.s address/], ['not_home', /network “Example Wi-Fi”/], ['loopback', /only works on this PC/]]) { await show({ ...ON, net: { ok: false, why, name: 'Example Wi-Fi' } }); assert.match(await text('#notes'), re); }
  await show({ ...ON, codes: { ...CODES, url: 'http://192.168.1.24:8765' } }); assert.match(await text('#notes'), /not encrypted/);
  await click('#helpbtn'); assert.doesNotMatch(await text('#help'), /certificate|Show Details/i);
  await show({ ...ON, codes: { ...CODES, viewOnly: true } }); assert.match(await text('#viewonly'), /can watch but not control/); await clean();
});
test('first-time help folds out with the whole fingerprint', async () => {
  await open(ON); assert.ok(await ev('document.querySelector("#help").hidden')); await click('#helpbtn');
  assert.equal(await ev('document.querySelector("#helpbtn").getAttribute("aria-expanded")'), 'true');
  assert.equal((await text('#finger')).replace(/ /g, ':').toLowerCase(), FINGER); assert.match(await text('#help'), /Show Details/);
  await click('#helpbtn'); await sleep(60); assert.ok(await ev('document.querySelector("#help").hidden'));
});
test('a replaced certificate is said, and only where there is one', async () => {
  await open({ ...ON, codes: { ...CODES, newCa: true } }); assert.match(await text('#notes'), /new certificate.*Stop the warning for good/); await click('#helpbtn'); assert.match(await text('#help'), /Stop the warning for good/i);
  await show(ON); assert.equal(await text('#notes'), ''); await show({ ...ON, codes: { ...CODES, newCa: 'yes' } }); assert.equal(await text('#notes'), '');
  await show({ ...ON, codes: { ...CODES, newCa: true, url: 'http://192.168.1.24:8765' } }); assert.doesNotMatch(await text('#notes'), /certificate/); await clean();
});
test('the help: two steps to go on, and the phone\u2019s own six to stop the warning', async () => {
  await open(ON); assert.equal(await text('#helpbtn'), 'First time with an iPhone? It warns once; here is how to go on.'); await click('#helpbtn'); const t = await text('#help');
  assert.match(t, /^Just connect Scan the code\..*Show Details.*visit this website.*Stop the warning for good .*old name, PhoneRemote\. Remove the old one\..*Download\..*Compare\..*on your PC's screen\. If it isn't, don't install it\. [0-9A-F ]+ Install\..*Turn on trust\..*Check\..*Still a warning\?.*VPN|^Just connect.*Don't tap past the warning, and don't enter your PIN/is);
  assert.doesNotMatch(t, /README|scan the code yet|Tether window/i); assert.match(t, /Firewall & network protection.*Private beside Python/);
  const phone = fs.readFileSync(path.join(HERE, '..', 'static', 'index.html'), 'utf8').match(/<ol class="steps">[\s\S]*?<\/ol>/)[0].replace(/<!--(phone|finger)-->[\s\S]*?<!--\/\1-->/g, '').replace(/<[^>]*>/g, '').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/\s+/g, ' ').trim();
  assert.equal(await ev('(()=>{const o=document.querySelectorAll("#help ol")[1].cloneNode(true);o.querySelector("#finger").remove();return o.textContent.replace(/\\s+/g," ").trim()})()'), phone, 'word for word what the phone shows'); assert.equal(await ev('document.querySelectorAll("#help ol")[1].children.length'), 6);
  assert.deepEqual(await ev('[...document.querySelectorAll("#finger span")].map(n=>n.textContent.trim().split(" ").length)'), [8, 8, 8, 8]); await clean();
});
test('a missing part: what to do, and a button that opens the folder', async () => {
  await open({ ...OFF, fail: { why: 'libraries', text: 'aiohttp' } }); assert.match(await text('#notes'), /Run its start file once.*Open the folder$/); await click('#notes .btn'); assert.deepEqual(await calls(), [['open_folder']]);
  await ev('void(window.answer.open_folder={ok:false})'); await click('#notes .btn'); await sleep(40); assert.match(await text('.toast'), /Could not open the folder/);
  await show({ ...OFF, fail: { why: 'no_screen', text: '' } }); assert.equal(await ev('document.querySelectorAll("#notes .btn").length'), 0); await clean();
});
test('closing asks here: Escape or a press beside it keeps it on, yes turns off and then closes', async () => {
  await open({ ...ON, phones: [IPHONE] });
  await click('#wclose'); assert.deepEqual(await calls(), [['win_close']]);
  assert.equal(await ev('window.tether.askClose(["iPhone"])'), true);
  assert.equal(await text('#askp'), 'Your iPhone is connected.'); assert.equal(await text('#askyes'), 'Turn off and close'); await sleep(200); await shot('ask');
  await key('Escape'); await sleep(30); assert.equal(await ev('!!document.querySelector("#ask")'), false); assert.deepEqual(await calls(), []);
  for (const how of ['document.querySelector(".veil").dispatchEvent(new MouseEvent("mousedown",{bubbles:true}))', 'document.querySelector("#ask .chead .btn").click()', 'document.querySelector("#askno").click()']) {
    await ev('window.tether.askClose(["iPhone"])'); assert.equal(await ev('document.activeElement.id'), 'askno', 'never on the red one'); await ev(how); await sleep(30); assert.equal(await ev('!!document.querySelector("#ask")'), false, how);
  }
  assert.deepEqual(await calls(), []);
  for (const [n, t] of [[['iPhone', 'iPhone'], '2 iPhones are connected.'], [['iPhone', 'iPhone', 'iPad'], '2 iPhones and an iPad are connected.'], [['Browser'], 'A browser is connected.'], [['Android', 'iPad'], 'An Android phone and an iPad are connected.'], [[], 'A phone is connected.']]) { await ev((x) => window.tether.askClose(x), n); assert.equal(await text('#askp'), t); }
  await ev('document.querySelector("#askyes").focus()'); await key('Enter'); await sleep(50); assert.deepEqual(await calls(), [['turn_off']]); assert.equal(await text('#askyes'), 'Turning off…');
  await key('Escape'); await sleep(30); assert.ok(await ev('!!document.querySelector("#ask")'));
  await show({ ...OFF, status: 'stopping' }); await sleep(30); assert.deepEqual(await calls(), []);
  await show(OFF); await sleep(50); assert.deepEqual(await calls(), [['quit']], 'for good: win_close might only put the window away'); await clean();
});
test('Settings with the icon beside the clock: stay, start with Windows and text size are there, small windows included', async () => {
  for (const [w, h] of [[340, 420], [227, 280]]) {
    await open(ON, { w, h }); await ev('void(window.answer.win_parts={stay:true,startup:{on:false,blocked:false},size:100})'); await ev('void dispatchEvent(new Event("pywebviewready"))'); await click('#gear'); await sleep(80); await click('#gear'); await sleep(30); await click('#gear'); await sleep(80);
    const sw = (n) => `document.querySelector('.switch[aria-label="${n}"]')`;
    assert.deepEqual(await ev(`[${sw('Stay beside the clock when closed')},${sw('Start with Windows')}].map(n=>n&&n.getAttribute('aria-checked'))`), ['true', 'false'], 'off until it is switched on');
    await calls(); await ev(sw('Start with Windows') + '.click()'); await sleep(40); assert.deepEqual(await calls(), [['win_startup', true]]);
    await ev(sw('Stay beside the clock when closed') + '.click()'); await sleep(40); assert.deepEqual(await calls(), [['win_stay', false]]);
    assert.deepEqual(await ev('[...document.querySelectorAll("main *")].filter(n=>n.getClientRects().length&&n.getBoundingClientRect().right>innerWidth+.5).map(n=>n.className+" "+n.innerText)'), [], `${w}`); await shot(`settings-parts-${w}`);
  }
  await clean();
});
test('Show the QR code from the icon: Settings goes, the code is in sight', async () => {
  await open({ ...ON, phones: [IPHONE] }, { w: 340, h: 420 }); await ev('document.querySelector("#scroller").scrollTop=400'); await click('#gear'); await sleep(30);
  await ev('window.tether.codes()'); await sleep(60);
  assert.ok(await ev('(()=>{const r=document.querySelector("#qr").getBoundingClientRect();return r.width>=150&&r.top>=42&&r.bottom<=innerHeight})()')); assert.ok(await ev('!document.querySelector("#gear").classList.contains("on")')); await clean();
});
test('the PIN is never copied as plain text: any copy that touches it goes through Python, other text is left alone', async () => {
  await open(ON); await ev('window.took=[];document.addEventListener("copy",(e)=>took.push(e.defaultPrevented))');
  const mark = (a, b = a) => ev(`(()=>{const r=document.createRange();r.setStartBefore(document.querySelector('${a}'));r.setEndAfter(document.querySelector('${b}'));const s=getSelection();s.removeAllRanges();s.addRange(r);document.dispatchEvent(new ClipboardEvent('copy',{bubbles:true,cancelable:true}))})()`);
  await mark('#pin'); await mark('#pin .g'); await mark('#pin', '#url'); await sleep(60);
  assert.deepEqual(await ev('took.splice(0)'), [true, true, true]); assert.ok((await calls()).every((c) => c[0] === 'copy' && c[1] === 'pin'));
  await mark('#url'); await sleep(60); assert.deepEqual(await ev('took'), [false]); assert.deepEqual(await calls(), []); await clean();
});
test('large text (150 %): the window as small as it gets still shows a code that decodes, and nothing runs off', async () => {
  for (const [w, h, dpr] of [[227, 280, 1.5], [267, 507, 1.5], [272, 336, 1.25], [227, 280, 1.875]]) {
    await open({ ...ON, phones: [IPHONE] }, { w, h, dpr }); const where = `${w}x${h}@${dpr}`; await click('#another'); await sleep(40); await shot('large-' + w);
    const bad = await ev(`[...document.querySelectorAll('main *,footer *,.chrome *')].filter(n=>{if(!n.getClientRects().length||n.closest('.sr')||n.closest('svg'))return false;const r=n.getBoundingClientRect();return r.left<-.5||r.right>innerWidth+.5||(getComputedStyle(n).display!=='inline'&&!n.matches('.lights button')&&n.scrollWidth>n.clientWidth+1&&n.clientWidth>0)}).map(n=>n.tagName+'.'+n.id+n.className+' '+n.innerText.slice(0,60)+n.scrollWidth+'/'+n.clientWidth)`);
    assert.deepEqual(bad, [], where); await ev('document.querySelector("#qr").scrollIntoView({block:"center"})'); await sleep(40);
    const seen = decode(await shot()); assert.deepEqual(seen.flatMap((x, i) => x === LINK ? [] : [`view ${i}: ${x ? 'something else' : 'nothing'}`]), [], where);
  }
  await clean();
});
test('the question fits at 340 x 420 and 400 wide', async () => {
  for (const [w, h] of [[340, 420], [400, 760]]) {
    await open({ ...ON, phones: [IPHONE, IPAD] }, { w, h }); await ev('window.tether.askClose(["iPhone","iPhone","iPad"])'); await shot(`ask-${w}`);
    const r = await ev('["#ask","#ask .chead .btn","#askp","#askno","#askyes"].map(q=>{const x=document.querySelector(q).getBoundingClientRect();return [x.left,x.top,x.right,x.bottom]})');
    for (const x of r) assert.ok(x[0] >= 0 && x[1] >= 0 && x[2] <= w && x[3] <= h, `${w}x${h} ${JSON.stringify(r)}`);
    assert.ok(Math.abs(r[0][1] - h * 0.09) <= 1, 'near the top'); assert.ok(r[3][2] <= r[4][0] || r[3][3] <= r[4][1], 'the two buttons');
  }
});
test('a late answer to "state" never puts old codes back', async () => {
  await open(ON); await ev('void(window.answer.state=()=>new Promise(r=>{window.late=r}))'); await ev('void dispatchEvent(new Event("focus"))');
  await show(OFF); await ev((s) => window.late(s), ON); await sleep(40); assert.equal(await text('h1'), 'Zebra is off'); assert.equal(await ev('document.querySelector("#pin").textContent'), '');
});
test('the window buttons, full screen and dragging', async () => {
  await open(OFF);
  await click('#wmin'); await click('#wzoom'); await click('#wfull'); await key('F11'); await sleep(50); assert.deepEqual(await calls(), [['win_min'], ['win_zoom'], ['win_fullscreen'], ['win_fullscreen']]);
  await ev('void(window.answer.win_state={max:false,fullscreen:true,hidden:false},dispatchEvent(new Event("resize")))'); await sleep(50); await key('Escape'); await sleep(50); assert.deepEqual(await calls(), [['win_fullscreen']]);
  await ev('void(window.answer.win_state={max:false,fullscreen:false,hidden:false},dispatchEvent(new Event("resize")))'); await sleep(200);
  await ev('(()=>{const b=document.querySelector(".tbar"),m=(t,x)=>b.dispatchEvent(new MouseEvent(t,{bubbles:true,button:0,screenX:x,screenY:5}));m("mousedown",5);m("mousemove",7);m("mousemove",20);m("mouseup",20)})()');
  assert.deepEqual(await calls(), [['win_drag', 'move']]);
});
test('text is readable in both looks (4.5 : 1) and every control has a name', async () => {
  for (const theme of ['dark', 'light']) for (const st of [{ ...ON, phones: [IPHONE, IPAD], others: [{ port: 1 }], away: 1, net: { ok: false, why: 'no_wifi' } }, { ...OFF, fail: { why: 'libraries', text: 'aiohttp' } }, { ...OFF, status: 'starting' }]) {
    await open(st, { theme }); if (st.codes) await click('#helpbtn');
    const r = await ev(() => {
      const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
      const over = (cs) => { cv.fillStyle = '#000'; cv.fillRect(0, 0, 1, 1); for (const c of cs) { cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); } return [...cv.getImageData(0, 0, 1, 1).data].slice(0, 3); };
      const lum = (c) => { const [a, b, d] = c.map((v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * a + .7152 * b + .0722 * d; };
      const low = [];
      for (const n of document.querySelectorAll('body *')) {
        if (!n.getClientRects().length || n.closest('.sr,svg,script') || ![...n.childNodes].some((c) => c.nodeType === 3 && c.data.trim())) continue;
        const bg = []; for (let p = n; p; p = p.parentElement) bg.unshift(getComputedStyle(p).backgroundColor);
        const a = lum(over(bg)), b = lum(over([...bg, getComputedStyle(n).color])), k = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
        if (k < 4.5) low.push(n.tagName + '#' + n.id + '.' + n.className + ' ' + k.toFixed(2));
      }
      return { low, nameless: [...document.querySelectorAll('button')].filter((b) => !(b.getAttribute('aria-label') || b.textContent.trim())).map((b) => b.id) };
    });
    assert.deepEqual(r, { low: [], nameless: [] }, theme + ' ' + st.status);
  }
});
test('keyboard: Tab reaches every control in order', async () => {
  for (const codes of [[], ['copypin', 'copyurl']]) {
    await open({ ...ON, phones: [IPHONE, IPAD] }); if (codes.length) { await click('#another'); await sleep(40); }
    const want = ['gear', 'another', ...codes, 'helpbtn', 'alloff', 'Disconnect', 'Disconnect', 'off'], seen = [];
    for (let i = 0; i < want.length + 1; i++) { await key('Tab'); seen.push(await ev('document.activeElement.id||document.activeElement.textContent')); }
    assert.deepEqual(seen.filter((x) => x !== 'scroller').slice(0, want.length), want);
  }
});
test('motion: the family curve, at most 480 ms, at most 40 px away, nothing left over; none with reduced motion', async () => {
  await open(OFF, { calm: false });
  const runs = `document.getAnimations().filter(a=>!(a instanceof CSSAnimation||a instanceof CSSTransition)).map(a=>{const t=a.effect.getTiming();return {ms:t.duration,ease:t.easing}})`;
  const all = [];
  await show(ON); all.push(...await ev(runs)); await sleep(700);
  await show({ ...ON, phones: [IPHONE] }); all.push(...await ev(runs)); await sleep(500);
  await click('#helpbtn'); all.push(...await ev(runs)); await sleep(500); await click('#helpbtn'); await sleep(450);
  assert.ok(await ev('document.querySelector("#help").hidden')); await ev('window.tether.askClose(["iPhone"])'); all.push(...await ev(runs)); await sleep(600); await key('Escape');
  await show(OFF); all.push(...await ev(runs)); await sleep(700);
  assert.ok(all.length >= 6, String(all.length)); for (const r of all) assert.ok(r.ms <= 480 && /cubic-bezier\(0?\.35, 0, 0?\.15, 1\)|linear/.test(r.ease), JSON.stringify(r));
  assert.deepEqual(await ev(runs), []); assert.equal(await ev('getComputedStyle(document.querySelector("#offcard")).clipPath'), 'none');
  await media({ 'prefers-reduced-motion': 'reduce' }); await show(ON);
  assert.ok((await ev(runs)).every((r) => r.ms <= 120)); assert.ok(await ev('document.getAnimations().every(a=>!a.effect.getKeyframes().some(k=>k.clipPath||k.translate||k.transform))')); await clean();
});
test('pictures of the main screens', { skip: !SHOTS }, async () => {
  for (const theme of ['dark', 'light']) {
    await open(OFF, { theme }); fs.copyFileSync(path.join(dir, 'page.html'), path.join(SHOTS, `page-${theme}.html`)); await shot('off-' + theme); // the page itself: for kit/check/compare.mjs
    await open({ ...OFF, status: 'starting' }, { theme }); await shot('starting-' + theme);
    await open({ ...ON, phones: [IPHONE] }, { theme }); await shot('on-' + theme); await click('#helpbtn'); await ev('document.querySelector("#helpcard").scrollIntoView()'); await shot('help-' + theme); await ev('document.querySelector("#scroller").scrollTop=99999'); await shot('help-end-' + theme);
    await open({ ...ON, codes: { ...CODES, newCa: true } }, { theme }); await shot('newca-' + theme); await open({ ...OFF, fail: { why: 'cert_place', text: '' } }, { theme }); await shot('certplace-' + theme);
    await open({ ...ON, phones: [IPHONE, IPAD] }, { theme, w: 1000, h: 700 }); await shot('wide-' + theme);
    for (const [w, h] of [[400, 700], [340, 420]]) {
      const o = { theme, w, h }, on = { ...ON, phones: [IPHONE] }, at = async (n) => { await sleep(700); await shot(`${n}-${w}-${theme}`); };
      await open(on, o); await at('on'); await click('#gear'); await at('set');
      await open(on, o); await ev('window.tether.askClose(["iPhone"])'); await at('question');
      await open(on, o); await ev('window.answer.disconnect_all={ok:false}'); await click('#alloff'); await at('toast');
    }
  }
});
