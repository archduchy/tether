'use strict';
// PhoneRemote's phone page. Sections: sign-in, keep-awake, connection, video, pointer, sound, status, layout and
// drawing, touch gestures, keyboard, bars and sheets.
const $ = id => document.getElementById(id);
const root = document.documentElement;
const cv = $('cv'), ctx = cv.getContext('2d', { alpha: false }), kb = $('kb');
const mem = new Map();   // what was chosen on this visit: storage that is blocked or full must not undo it at a reconnect
const load = k => { if (mem.has(k)) return mem.get(k); try { return localStorage.getItem(k); } catch (e) { console.warn('storage:', e); return null; } };
const store = (k, v) => { mem.set(k, String(v)); try { localStorage.setItem(k, v); } catch (e) { console.warn('storage:', e); } };
const clamp = (v, a, b) => Math.min(Math.max(v, a), b);
const FULL = { x: 0, y: 0, w: 1, h: 1 };   // the whole PC screen, as fractions of it

let ws = null, chain = Promise.resolve(), badPics = 0;   // badPics: pictures in a row that could not be shown
let frame = null, frameRect = FULL, frameW = 16, frameH = 9;   // the newest picture and the part of the screen it shows
let meta = { w: 1920, h: 1080, mon: 0, count: 1, q: load('quality') || 'auto', lv: '' };
let bytesIn = 0, frames = 0, rtt = null;
let mode = load('mode') || 'direct';
let zoom = 1, panX = 0, panY = 0, dpr = 1;
let SX = 0, SY = 0, SW = 1, SH = 1;   // the stage (the space the bars leave free): where it is and its size, CSS pixels
let held = false;                     // Keys > Hold, or the trackpad's Left button: the left mouse button stays down
let heldRight = false;                // the trackpad's Right button, held by a double tap or a resting finger
let heldMid = false;                  // the Middle button beside them, or Keys > Hold middle
let midMods = [];                     // the keys it was pressed with
const mods = new Set();               // Ctrl, Alt, Shift, Win: armed for the next key, click, drag or scroll
const kept = new Set();               // those of them that stay on until they are tapped again
// How the pointer and scrolling feel, chosen on this phone. Settings changes them through the four functions below.
const factor = k => { const v = parseFloat(load(k)); return v >= 0.25 && v <= 4 ? v : 1; };
let ptrSpeed = factor('ptrSpeed'), scrollSpeed = factor('scrollSpeed');   // 1 = normal
let scrollDir = load('scrollDir') === 'reverse' ? 'reverse' : 'natural';   // natural: the page goes where the finger goes
let lockView = load('lockView') === '1';   // two fingers only ever scroll: no zoom or pan by accident
function setPtrSpeed(v) { store('ptrSpeed', clamp(+v || 1, 0.25, 4)); ptrSpeed = factor('ptrSpeed'); updateBar(); }
function setScrollSpeed(v) { store('scrollSpeed', clamp(+v || 1, 0.25, 4)); scrollSpeed = factor('scrollSpeed'); updateBar(); }
function setScrollDir(v) { scrollDir = v === 'reverse' ? 'reverse' : 'natural'; store('scrollDir', scrollDir); updateBar(); }
function setLockView(v) { lockView = !!v; store('lockView', lockView ? '1' : '0'); updateBar(); }
// The look, before anything is drawn (the CSP allows no script in the page itself). Blue is the style sheet's own accent,
// and what any other stored name means.
const ACCENTS = ['violet', 'pink', 'ocean', 'slate'];
function setAccent(a) { if (ACCENTS.includes(a)) root.dataset.accent = a; else delete root.dataset.accent; }
function setTheme(light) { root.classList.toggle('light', light); }
setAccent(load('accent')); setTheme(load('theme') === 'light');   // look.js has done the same before the first paint
// motion.js opens and closes things. Without it (it failed to load) they are simply there and gone.
const M = window.Motion || (() => {
  console.warn('motion.js did not load');
  const on = n => { n.hidden = false; }, off = (n, to, end) => { n.hidden = true; if (end) end(); }, none = () => {};
  return { T: {}, quiet: false, isOn: n => !n.hidden, open: on, close: off, swap: (a, b) => { off(a); on(b); },
    show: (n, yes, f, dur, end) => (yes ? on(n) : n.hidden || off(n, f, end)), lens: none, pop: none, settle: none, covers: () => false };
})();
function setStill(on) { M.still = on; root.classList.toggle('still', on); }   // the page without its motion, also where the phone's own setting is off
setStill(load('still') === '1');

// extras.js (Send, Windows, the keys of the program in front, the PC buttons) loads after this file and puts its own
// functions in here. Without it these do nothing.
const extras = { meta() {}, front() {}, sheet() {}, signedOut() {} }, noFront = extras.front;
addEventListener('load', () => { if (extras.front === noFront) console.warn('extras.js did not load'); });
let front = null;   // the program in front on the PC, as it last said: {app, name}

// ------------------------------------------------------------ sign-in
let pinDigits = 0;   // 8 while the PC uses its random PIN: the page then signs in at the 8th digit
function takeKey() {
  // The QR code's address ends in #k=<key>. Browsers never send that part anywhere; it goes to /login once and is
  // taken out of the address bar and the history at once.
  const m = /[#&]k=([A-Za-z0-9_-]{16,64})/.exec(location.hash);
  if (location.hash) { try { history.replaceState(null, '', location.pathname + location.search); } catch (e) { console.warn('address bar:', e); } }
  return m ? m[1] : '';
}
let qrKey = '';          // the QR code's key until the PC has answered it: it is no longer in the address bar
let unreached = false;   // the sign-in page is up because the PC didn't answer: asked again when the phone comes back
async function boot() {
  qrKey = takeKey();
  h264 = await h264Supported();
  checkIn();
}
async function checkIn() {   // is this phone signed in already? If not, what does the PC expect?
  let j;
  try { j = await (await fetch('api/check', { cache: 'no-store' })).json(); }
  catch (e) {
    if (!unreached && $('view').hidden) showLogin('Cannot reach the PC. Is Tether turned on?');
    unreached = true;
    return;
  }
  if (!$('view').hidden || signingIn) return;   // signed in while this was on its way
  pinKind(j.digits); showFinger(j.finger);
  const again = unreached;
  unreached = false;
  if (j.ok) { qrKey = ''; return start(); }
  if (again) $('loginMsg').textContent = ''; else showLogin('');   // asked again: a PIN being typed stays
  if (qrKey) { const key = qrKey; qrKey = ''; doLogin({ key }); }
}
async function askDigits() {   // the PC program may have been restarted with another kind of PIN
  pinDigits = 0;
  try { pinKind((await (await fetch('api/check', { cache: 'no-store' })).json()).digits); } catch (e) { console.warn('PIN kind:', e); }
}
function pinKind(digits) {
  pinDigits = digits || 0;
  $('pin').inputMode = pinDigits ? 'numeric' : 'text';
}
function showLogin(msg, keepPin) {
  M.settle();   // also the card, if it is still closing
  const card = $('login').querySelector('.signin'), closed = $('login').hidden;
  $('view').hidden = true; $('login').hidden = false; $('login').classList.remove('m-top'); $('loginMsg').textContent = msg || '';
  if (closed) M.open(card, 'whole', M.T.warp);
  napping = false; offlineSince = null; noticeGone = false; capture = ''; drawGone();
  letSleep(); stopAudio(); closeSheets(); stopRepeat(); forget(); extras.signedOut();   // sound stays chosen: the next sign-in brings it back
  if (document.activeElement === kb) kb.blur();
  if (ws) { const s = ws; ws = null; resetDecoder(s); s.close(); }
  // The PC's picture doesn't outlive the session, on screen or in memory: the next sign-in starts from the veil
  if (frame && frame.close) frame.close();
  frame = null; M.show($('veil'), true); draw();
  if (!keepPin) $('pin').value = '';
  $('pin').focus();
}
let signingIn = false;   // a double tap on Connect must not sign in (and connect) twice
async function doLogin(cred) {
  if (signingIn) return;
  if (!cred) {
    const pin = $('pin').value.trim();
    if (!pin) return;
    cred = { pin };
    if (wantSound) unlockSound();   // this tap (or key press) is what iOS needs before the page may play sound
  }
  signingIn = true;
  $('loginMsg').textContent = '';
  $('loginBtn').classList.add('busy'); $('loginBtn').textContent = 'Connecting…';
  try {
    let r, j, unread;
    for (let left = cred.key ? 2 : 0; ; left--) {
      r = await fetch('login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cred) });
      if (r.ok) { unreached = false; return start(); }
      j = await r.json().catch(e => { console.warn('sign-in answer:', e); return {}; });
      // The PC never got to compare it (too busy, or it arrived broken). A PIN is still in its box; a QR key can't be
      // entered again, so it goes out again by itself, twice at most.
      unread = j.error === 'unreadable' || j.error === 'busy';
      if (!unread || left <= 0) break;
      await new Promise(done => setTimeout(done, 700));
    }
    if (unread || ![401, 403, 429].includes(r.status)) return showLogin((j.error === 'busy' ? 'Busy, try again.' : "The PC didn't get that, try again.") +
      (cred.key ? ' Scan the QR code, or enter the PIN.' : ''), true);
    if (r.status === 403) return showLogin('The PC refused this page. Reload it.', true);
    if (!cred.key) shakePin();
    showLogin(r.status === 429 ? `Too many wrong tries. Wait ${j.wait || 60} s.`
      : cred.key ? 'That QR code is out of date. Scan the one on the PC now, or enter the PIN.' : 'Wrong PIN.');
  } catch (e) {
    unreached = true;
    if (cred.key) qrKey = cred.key;
    showLogin('Cannot reach the PC.', true);
  }
  finally { signingIn = false; $('loginBtn').classList.remove('busy'); $('loginBtn').textContent = 'Connect'; }
}
function shakePin() { $('pin').classList.add('shake'); }   // a red edge until the next digit
$('pin').addEventListener('input', () => {
  const v = $('pin').value;
  $('pin').classList.remove('shake');
  if (pinDigits && v.length === pinDigits && /^\d+$/.test(v)) doLogin();
});
$('pin').addEventListener('keydown', e => { if (e.key === 'Enter') doLogin(); });
$('loginBtn').onclick = () => doLogin();
$('certBtn').hidden = location.protocol !== 'https:';
$('certBtn').onclick = () => {
  const on = !M.isOn($('certSteps'));
  $('certBtn').setAttribute('aria-expanded', on);
  M.show($('certSteps'), on, $('certBtn'));
};
// The steps start with a download that only Safari itself is known to hand to Settings. In a home-screen app or another
// browser on an iPhone the page therefore says where to go, and shows no steps that may lead nowhere.
// It can't tell whether the certificate is trusted: Safari gives a page no way to know, so it doesn't guess.
const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
const inSafari = /Version\/[\d.]+.* Safari\//.test(navigator.userAgent) && !/(CriOS|FxiOS|EdgiOS|OPT|OPiOS|GSA|DuckDuckGo|Ddg|YaBrowser)\//.test(navigator.userAgent);
if (apple && (navigator.standalone === true || !inSafari)) {
  $('certSafari').hidden = false; $('certHow').hidden = true;
  $('certWhere').textContent = navigator.standalone === true ? 'This is the home-screen app.' : 'This is another browser.';
  $('certUrl').textContent = location.protocol + '//' + location.host;
}
function showFinger(hex) {   // in rows of 8 pairs, as in the PC window
  if (!/^[0-9A-F]{64}$/.test(hex || '')) return;
  const box = $('certFinger'); box.textContent = '';
  for (const row of hex.match(/.{16}/g)) {
    const line = document.createElement('span');
    line.textContent = row.match(/../g).join(' ') + ' ';
    box.appendChild(line);
  }
}
if (location.protocol !== 'https:') {   // --http: say so, the PIN and the screen cross the Wi-Fi in the clear
  $('safety').classList.add('open');
  $('safety').querySelector('use').setAttribute('href', '#i-warn');
  $('safetyText').textContent = 'Plain HTTP: not encrypted';
}

// ------------------------------------------------------------ keep the phone awake
// A screen wake lock does it wherever it's allowed. Where it isn't (plain HTTP, Low Power Mode, iOS before 16.4,
// Home Screen apps before iOS 18.4) a tiny video does the job. iOS only stays awake for a video with a sound track,
// unmuted and not set to loop, so that's what it is, restarting itself. It's silent, but it can pause music the
// phone was playing, so it only runs where the lock can't.
// The browser lets both go while the page is hidden; they come back when it's shown.
const lockIsHollow = (m => !!m && navigator.standalone === true && (+m[1] < 18 || (+m[1] === 18 && +m[2] < 4)))(
  navigator.userAgent.match(/OS (\d+)_(\d+)/));   // those Home Screen apps get a lock that does nothing
let wakeLock = null, wakeLockGot = 0, lockRefused = false, awakeVideo = null;
function playAwakeVideo() {
  if (!awakeVideo) {
    awakeVideo = document.createElement('video');
    awakeVideo.playsInline = true; awakeVideo.setAttribute('playsinline', ''); awakeVideo.disableRemotePlayback = true;
    awakeVideo.style.cssText = 'position:fixed;left:0;top:0;width:1px;height:1px;opacity:.01;pointer-events:none';
    awakeVideo.src = 'awake.mp4?v=2';
    awakeVideo.addEventListener('timeupdate', () => { if (awakeVideo.currentTime > 5) awakeVideo.currentTime = 0; });
    document.body.appendChild(awakeVideo);
  }
  if (awakeVideo.error) awakeVideo.load();   // it failed to load while the PC was away, and play() alone never tries again
  if (awakeVideo.paused) awakeVideo.play().catch(e => console.warn('keep awake:', e));   // not allowed before a tap: the next one retries
}
let napping = false;   // the PC has been away for minutes: the phone may switch its screen off until a tap or a connection
function keepAwake(tap) {
  if ($('view').hidden || document.hidden) return;
  if (napping) {
    if (!tap) return;
    napping = false; offlineSince = performance.now();   // someone is there: another 2 minutes
  }
  if (!navigator.wakeLock || lockIsHollow || lockRefused) playAwakeVideo();
  if (!navigator.wakeLock || wakeLock) return;
  wakeLock = 'asking';
  navigator.wakeLock.request('screen').then(l => {
    if ($('view').hidden || napping) { wakeLock = null; return l.release(); }   // signed out while asking, or gave up
    wakeLock = l; wakeLockGot = performance.now(); lockRefused = false;
    if (awakeVideo && !lockIsHollow) awakeVideo.pause();
    l.addEventListener('release', () => {
      wakeLock = null;
      if (performance.now() - wakeLockGot > 1000) keepAwake();   // skipped while hidden; let go at once: wait for a tap
    });
  }).catch(e => {   // before a tap this says nothing; refused on a tap, the video takes over until a lock comes
    console.warn('keep awake:', e);
    wakeLock = null;
    if (tap) { lockRefused = true; playAwakeVideo(); }
  });
}
function letSleep() {
  if (awakeVideo) awakeVideo.pause();
  if (wakeLock && wakeLock !== 'asking') { const l = wakeLock; wakeLock = null; l.release().catch(e => console.warn('keep awake:', e)); }
}
// A tap is what the browser needs before it allows either, so every tap re-checks them (touchend counts, touchstart doesn't)
document.addEventListener('touchend', keepAwake, { capture: true, passive: true });
document.addEventListener('click', keepAwake, { capture: true });
function start() {
  const login = $('login'), closing = !login.hidden;
  $('view').hidden = false;
  const still = M.quiet;
  M.quiet = true; layout(); updateBar(); M.quiet = still;   // the bars were there all along, behind the sign-in page
  connect(); keepAwake();
  if (!closing) return;
  $('pin').blur();
  login.classList.add('m-top');   // from here on it takes no touches: the page under it already works
  M.close(login.querySelector('.signin'), 'mid', () => { login.hidden = true; login.classList.remove('m-top'); });
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    if ($('view').hidden) return;
    // Leaving the page: nothing may keep running on the PC. (If this message doesn't get out, the PC lets go of a
    // held button by itself a few seconds after the phone goes quiet.)
    letGo();
    if (held) { held = false; send(ptr({ t: 'up', b: 'left' })); updateBar(); updateStatus(); }
    if (heldRight) { heldRight = false; send(ptr({ t: 'up', b: 'right' })); updateBar(); updateStatus(); }
    if (heldMid) { heldMid = false; send(ptr({ t: 'up', b: 'middle' })); updateBar(); updateStatus(); }
    raw({ t: 'pause', on: true });   // no pictures for a page nobody sees (this page may keep running, e.g. while it plays sound)
    clearTimeout(checkTimer);
    return;
  }
  wake();
});
addEventListener('pageshow', e => { if (e.persisted) wake(); });
addEventListener('online', () => {   // the phone is back on a network: don't sit out a wait or a hopeless attempt
  if (document.hidden) return;       // wake() does it
  if (!$('view').hidden) checkLink(); else if (unreached) checkIn();
});
let shownAt = -1e9;   // when the page last came back to the screen
// The phone takes video decoders and pictures away from a page it hides, and may need a moment to give them back:
// what fails meanwhile says nothing about this phone and H.264.
const settling = () => document.hidden || performance.now() - shownAt < 2000;
function wake() {   // the page is on the screen again, after a second or a night
  if (document.hidden) return;
  ticked = Date.now();
  if ($('view').hidden) { if (unreached) checkIn(); return; }
  shownAt = performance.now();
  napping = false;
  if (offlineSince !== null) offlineSince = shownAt;
  keepAwake();   // the browser dropped the lock
  vErrors = 0; vMoved = vFedAt = shownAt;
  if (audioOn) resumeSound();
  checkLink(); redraw(); soundHint();
}

// ------------------------------------------------------------ connection
let moveQ = null;
function raw(m) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(m)); }
function flush() { if (moveQ) { const m = moveQ; moveQ = null; raw(m); } }
const PRESS = /^(key|combo|text|click|down|scroll)$/;
let pressedAt = -1e9;   // when something was last pressed that went out
const cutOff = () => offlineSince !== null || !online() || (unsure && performance.now() - oldSince > 650);
// The PC doesn't carry out what was under way for too long: presses still in the phone when the Wi-Fi drops come out when
// it is back. So each of them says when it was. This clock stands still while some phones sleep: then a new era begins.
let era = 0, clockGap = Date.now() - performance.now();
function pageTime() {
  const now = performance.now(), gap = Date.now() - now;
  if (Math.abs(gap - clockGap) > 500) { clockGap = gap; era++; }
  return Math.round(now);
}
const pressTime = () => { const at = pageTime(); return `${pageId}.${era}.${at}`; };   // for the /pc requests
function onLate() {   // the PC refused it for that
  caretMoved();   // the phone's text box holds what never got there
  notify("That reached the PC too late, so it wasn't done", 'warn');
}
function missed() { notify("That didn't reach the PC and won't be sent later", 'warn', true); }
function send(m) {
  if (PRESS.test(m.t)) {
    if (cutOff()) { if (m.t !== 'scroll') missed(); return; }
    if (m.t !== 'scroll') pressedAt = performance.now();
    m.pt = pageTime(); m.e = era;
  }
  if (tapWait.size && /^(key|combo|text|scroll)$/.test(m.t)) commitClicks();   // ptr() does it for the pointer messages
  if (/^(click|down|scroll)$/.test(m.t)) withMods(m);
  caretCheck(m);
  flush(); raw(m);
}
const online = () => !!ws && ws.readyState === 1;
function queueMove(m) {   // pointer moves go at most once per animation frame
  if (!moveQ) requestAnimationFrame(flush);
  moveQ = m;
}
const wsUrl = path => (location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + path;
const ACK = '{"t":"ack"}';

// Made once per page load and sent along with every connection: the PC then drops this page's older connection at
// once, so taps stuck in a dead one can't come out seconds later. Kept here only: a duplicated tab copies sessionStorage.
const pageId = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
let wantMon = /^\d+$/.test(load('mon') || '') ? Number(load('mon')) : null;   // the screen chosen on this phone; null: never chose
let metaSeen = false;   // this connection has said which screen it shows

const GONE = 'Not connected. Trying again…';
let retryTimer = null, retryDelay = 1500, lastData = 0;
let connectAt = 0, connectTimer = null;
let offlineSince = null;            // when the PC was lost; null while it is there
let capture = '';                   // why the PC can't show its screen just now (locked, asking for permission)
// The picture on the page counts as old from the moment a connection starts or the phone wakes up until a new one
// is shown. The status line says so (after a short grace on waking: usually the new picture is there before it).
let fresh = false, oldSince = -1e9;
let unsure = false, provenBy = 0, backAt = -1e9, quick = false, checkTimer = null;
function checkLink() {   // the phone was asleep or off the network: is the connection still there?
  const now = performance.now();
  retryDelay = 1500; backAt = now; quick = true;
  if (retryTimer || !ws || (ws.readyState === 0 && now - connectAt > 1000)) return connect();
  if (ws.readyState > 1) return lost(ws, 1006);   // closed, only the browser hasn't said so yet
  if (ws.readyState === 0) return;
  // It says it is open, which a dead one does too. Ask for an answer and a new picture. What is still lying around
  // from before the sleep proves nothing: only the answer to this ping does, or anything that comes a second later.
  const sock = ws;
  lastData = now; unsure = true; fresh = false; oldSince = now; statusText = 'Reconnecting…';
  raw({ t: 'pause', on: false }); raw({ t: 'keyframe' });   // the second is for a PC that doesn't know the first
  ping(); provenBy = pingN;
  clearTimeout(checkTimer);
  checkTimer = setTimeout(() => {
    updateStatus();
    // 2 s in all: the phone's Wi-Fi needs a moment to wake up too
    checkTimer = setTimeout(() => { if (ws === sock && unsure && !document.hidden) drop(sock); }, 1300);
  }, 700);
}
function proven() { if (unsure) { unsure = false; updateStatus(); } }
function connect() {
  setStatus(offlineSince === null ? 'Connecting…' : GONE);
  if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  clearTimeout(connectTimer); clearTimeout(checkTimer);
  if (h264Later) { h264 = true; h264Later = false; }
  const old = ws;
  const sock = new WebSocket(wsUrl('/ws?page=' + pageId + (wantMon === null ? '' : '&mon=' + wantMon)));
  sock.binaryType = 'arraybuffer';
  ws = sock;
  if (vdec && vdec.state !== 'closed') vdec.close();
  if (old) old.close();   // one connection at a time: the old one would hold a stream (and a GPU encoder) on the PC
  vdec = null; vconf = ''; vPending = 0; vFed = 0; vErrors = 0; vNeedKey = true; vRects.clear();
  shownN = 0; chain = Promise.resolve();   // a JPEG that never finishes decoding must not hold up the new connection's
  capture = ''; metaSeen = false; unsure = false; fresh = false; oldSince = -1e9;
  // An attempt whose packets go nowhere (PC asleep, phone not on Wi-Fi yet) can hang for a minute or more
  connectAt = performance.now();
  connectTimer = setTimeout(() => { if (ws === sock && sock.readyState === 0) drop(sock); }, 5000);
  let arrived = 0;   // numbers the pictures as they come in
  sock.onopen = () => {
    if (ws !== sock) return;
    clearTimeout(connectTimer);
    retryDelay = 1500; lastData = performance.now(); offlineSince = null; noticeGone = false;
    if (napping) { napping = false; keepAwake(); }
    forget();   // it holds no button either, whatever was tapped while there was no connection
    pend = []; sentView = FULL; rtt = null;   // a new connection starts from the whole screen and no unanswered moves
    send({ t: 'codec', v: h264 ? 'h264' : 'jpeg' });
    send({ t: 'quality', v: load('quality') || 'auto' });
    sentSeen = 0; sendSeen();
    send({ t: 'fps', v: Number(load('fps')) || 60 });
    if (document.hidden) raw({ t: 'pause', on: true });
    setStatus('Connecting…'); ping(); viewChanged(); drawGone();
    // A sound socket opened while the PC was away may hang for a long time: don't let it stand in for a working one
    if (aws && aws.readyState !== 1) { const a = aws; aws = null; a.close(); }
    if (wantSound && actx) startAudio();
    soundHint();
  };
  sock.onmessage = e => {
    if (ws !== sock) return;
    lastData = performance.now();
    if (unsure && lastData - backAt > 1000) proven();
    if (typeof e.data === 'string') {
      let m;
      try { m = JSON.parse(e.data); } catch (err) { console.warn('bad message', err); return; }
      if (m.t === 'cur') onCursor(m);
      else if (m.t === 'pong') { if (m.n >= provenBy) proven(); const d = performance.now() - m.n; if (d >= 0 && d < 60000) rtt = rtt === null ? d : rtt * 0.7 + d * 0.3; }
      else if (m.t === 'meta') onMeta(m);
      else if (m.t === 'vconf' && h264) configureDecoder(m, sock);
      else if (m.t === 'capture') onCapture(m);
      else if (m.t === 'released') onReleased(m);
      else if (m.t === 'late') onLate();
      else if (m.t === 'front') { front = m; extras.front(); }
      return;
    }
    bytesIn += e.data.byteLength;
    if (e.data.byteLength < 10) return sock.send(ACK);
    // 1 byte: what it is. 4 x 16 bits: the part of the screen it shows (left, top, right, bottom; 65535 = far edge).
    const dv = new DataView(e.data), kind = dv.getUint8(0);
    const x0 = dv.getUint16(1) / 65535, y0 = dv.getUint16(3) / 65535;
    const rect = { x: x0, y: y0, w: dv.getUint16(5) / 65535 - x0, h: dv.getUint16(7) / 65535 - y0 };
    const body = new Uint8Array(e.data, 9), n = ++arrived;
    if (kind !== 0) return h264 ? decodeH264(kind === 1, body, rect, sock, n) : sock.send(ACK);
    const blob = new Blob([body], { type: 'image/jpeg' });
    chain = chain.then(async () => {
      try {
        const img = await decodeJpeg(blob);
        if (ws === sock) showFrame(img, img.width, img.height, rect, n); else if (img.close) img.close();
        badPics = 0;
      } catch (err) {
        console.warn('picture:', err);
        if (++badPics === 3) {
          if (fresh) notify('The picture could not be shown', 'error');
          else { statusText = 'The picture could not be shown'; updateStatus(); }   // none yet: the veil says it
        }
      }
      if (sock.readyState === 1) sock.send(ACK);
    });
  };
  sock.onclose = e => lost(sock, e.code);
}
function onCapture(m) {   // the lock screen and Windows' permission prompts can't be captured: the picture stands still
  const was = capture;
  capture = m.ok === false ? (m.why === 'error' ? "The PC can't show its screen right now" : 'The PC is locked or asking for permission') : '';
  if (was && !capture) raw({ t: 'keyframe' });   // the picture on the page is from before
  if (capture) dropKept();   // the lock screen: nobody can see what a key that is still on would do
  if (was !== capture) updateStatus();
}
function onReleased(m) {   // the PC let go of a button; without a name: of all of them
  const l = !m.b || m.b === 'left', r = !m.b || m.b === 'right', mid = !m.b || m.b === 'middle';
  const drag = l && gs && (gs.pressed || gs.armed), pressed = drag && gs.pressed;
  const mouse = m.b ? mouseDown.has(m.b) : mouseDown.size > 0;
  const was = (l && held) || (r && heldRight) || (mid && heldMid) || pressed || mouse;
  if (l) held = false;
  if (r) heldRight = false;
  if (mid) heldMid = false;
  if (m.b) mouseDown.delete(m.b); else mouseDown.clear();
  if (drag) dropGesture();   // the finger must come down again to drag: going on would only move the pointer
  if (!was) return updateStatus();
  updateBar(); notify(m.b ? `The PC let go of the ${m.b} button` : 'The PC let go of the held button', 'warn');
}
function onMeta(m) {
  const first = !meta.t, sized = m.w !== meta.w || m.h !== meta.h || m.mon !== meta.mon;
  meta = m;
  // Another screen or resolution: the old zoom means nothing there. The PC may still be sending the old part of the
  // screen, so the next view goes out whatever it is (sentView = null).
  if (sized) { zoom = 1; panX = panY = 0; sentView = null; typeAt = null; showFit(); }
  if (wantMon !== null && wantMon >= m.count) wantMon = m.mon;   // that screen is gone
  else if (!metaSeen && wantMon !== null && wantMon !== m.mon) raw({ t: 'monitor', i: wantMon });   // the PC didn't read the address
  metaSeen = true;
  if (first && m.ro) notify('View only: the PC ignores taps and keys', 'warn');
  updateBar(); refresh(); extras.meta();
}
function lost(sock, code) {   // the connection ended (or went silent): reconnect, waiting longer each time
  if (ws !== sock || retryTimer) return;
  clearTimeout(connectTimer); clearTimeout(checkTimer);
  resetDecoder(sock);
  stopRepeat();
  // The PC let go of the held button when the connection dropped; pressing it again later could start a drag
  // wherever the PC's pointer has moved to since.
  forget();
  // The sound socket only listens, so it would never notice a dead connection itself: drop it too, and the
  // reconnect starts it afresh.
  if (aws) { const a = aws; aws = null; a.close(); }
  if (code === 4001) { showLogin('Signed out. Enter the PIN again.'); askDigits(); return; }
  if (offlineSince === null) { offlineSince = performance.now(); setTimeout(updateStatus, GONE_MS); }
  setStatus(GONE);
  $('tryBtn').classList.remove('busy');
  if (pressedAt > lastData) { pressedAt = -1e9; notify('What you pressed last may not have reached the PC', 'warn', true); }
  // Lost just after the phone woke up: that connection died in its sleep, so the first new attempt doesn't wait
  const now = quick && performance.now() - backAt < 3000;
  quick = false;
  retryTimer = setTimeout(() => { retryTimer = null; if (ws === sock) connect(); }, now ? 0 : retryDelay);
  if (!now) retryDelay = Math.min(retryDelay * 2, 10000);
}
function drop(sock) { lost(sock, 1006); sock.close(); }   // dead, but the browser hasn't noticed
$('tryBtn').onclick = () => {
  retryDelay = 1500; $('tryBtn').classList.add('busy');   // until this attempt has an end
  if (retryTimer || !ws || ws.readyState !== 0 || performance.now() - connectAt > 1000) connect();
};
// The heartbeat: a ping every 2 s, which the PC answers at once (that's also how the delay in Stats is measured).
// While the picture stands still nothing else is sent, so silence for 6 s means a dead connection the phone hasn't
// noticed yet (Wi-Fi dropped, walked out of range), which can otherwise take minutes to time out.
let pingN = 0;
function ping() { pingN = pageTime(); raw({ t: 'ping', n: pingN, e: era }); }
setInterval(ping, 2000);
let ticked = Date.now();
setInterval(() => {
  const now = performance.now(), stopped = Date.now() - ticked > 4000;
  ticked = Date.now();
  if (stopped) {   // the page itself stood still, so the silence was its own
    if (!document.hidden) return wake();   // woken up without being told (a home-screen app isn't always)
    lastData = now;
  }
  if (ws && ws.readyState === 1 && now - lastData > 6000) drop(ws);
  if (offlineSince === null) return;
  // No PC for a while. A silent sound engine only costs battery (but hidden, it may be all that keeps the page
  // running, so it gets longer), and after 2 minutes the phone's screen needn't stay lit for this.
  if (audioOn && now - offlineSince > (document.hidden ? 120000 : 5000)) parkSound();
  if (!napping && now - offlineSince > 120000) { napping = true; letSleep(); }
}, 1000);

// ------------------------------------------------------------ video
function decodeJpeg(blob) {
  if (window.createImageBitmap) return createImageBitmap(blob);
  return new Promise((res, rej) => {
    const img = new Image(), url = URL.createObjectURL(blob);
    img.onload = () => { URL.revokeObjectURL(url); res(img); };
    img.onerror = e => { URL.revokeObjectURL(url); rej(e); };
    img.src = url;
  });
}
let shownN = 0;          // the number of the picture on the page
let frameDrawn = false;   // that picture has made it onto the canvas
function showFrame(img, w, h, rect, n = shownN) {   // no number: taken for the newest
  // JPEGs are decoded on the side, so one can come out after an H.264 picture that was sent later
  if (n < shownN) { if (img.close) img.close(); return; }
  shownN = n;
  if (frame && frame.close) frame.close();
  frame = img; frameW = w; frameH = h; frameRect = rect; frameDrawn = false; frames++; redraw();
  if (!fresh || M.isOn($('veil'))) { fresh = true; M.show($('veil'), false, 'mid'); updateStatus(); }
}

// H.264 through WebCodecs (hardware decoding; much sharper than JPEG for the same bandwidth).
// The PC sends a decoder config before every key frame, then length-prefixed frames.
const b64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
let h264 = false, vdec = null, vconf = '', vPending = 0, vNeedKey = true, vTs = 0, vErrors = 0, vMoved = 0;
let vFed = 0, vFedAt = 0;   // frames given to the decoder since the last picture came out, and when the first of them went in
let h264Later = false;      // on JPEG only because the decoder kept failing: the next connection tries H.264 again
const vRects = new Map();   // frame timestamp -> which part of the screen that frame shows and its number, until it comes out decoded
async function h264Supported() {
  if (!window.VideoDecoder || !window.EncodedVideoChunk) return false;
  try { return (await VideoDecoder.isConfigSupported({ codec: 'avc1.640033' })).supported === true; }
  catch (e) { return false; }
}
function resetDecoder(sock) {   // drop the decoder and return the credits of frames it will never show
  if (vdec && vdec.state !== 'closed') vdec.close();
  vdec = null; vconf = ''; vFed = 0; vRects.clear();
  for (; vPending > 0; vPending--) if (sock.readyState === 1) sock.send(ACK);
}
function restartDecoder(sock) {   // start over from a fresh key frame
  resetDecoder(sock); vNeedKey = true;
  if (sock.readyState === 1 && !document.hidden) sock.send('{"t":"keyframe"}');   // hidden: wake() asks for one
}
function decoderFailed(sock) {   // three times in a row without a picture in between: this phone can't do it
  if (!settling() && ++vErrors >= 3) return fallBackToJpeg(true);
  restartDecoder(sock);
}
// A frame's credit goes back once the decoder has taken it off its queue, not when it comes out: some decoders
// hold a few frames before showing the first, and with only 3 credits that would stall the stream for good.
function releaseTaken(d, sock) {
  if (vdec !== d) return;
  for (; vPending > d.decodeQueueSize; vPending--) if (sock.readyState === 1) sock.send(ACK);
  vMoved = performance.now();
}
function configureDecoder(m, sock) {
  if (vdec && vdec.state === 'configured' && vconf === m.codec + m.desc) return;
  resetDecoder(sock);
  const d = new VideoDecoder({
    output: f => {
      if (vdec !== d) return f.close();
      vErrors = 0; vFed = 0;
      const { rect, n } = vRects.get(f.timestamp) || { rect: FULL };
      vRects.delete(f.timestamp);
      showFrame(f, f.displayWidth, f.displayHeight, rect, n);
      releaseTaken(d, sock);
    },
    error: err => {
      if (vdec !== d) return;
      console.warn('H.264 decoder:', err);
      // The browser takes decoders back from pages in the background: that's not this phone failing at H.264
      if (err.name === 'QuotaExceededError') restartDecoder(sock); else decoderFailed(sock);
    },
  });
  d.addEventListener('dequeue', () => releaseTaken(d, sock));
  try {
    d.configure({ codec: m.codec, description: b64(m.desc), optimizeForLatency: true });
  } catch (err) {   // this browser can't take this stream at all
    console.warn('H.264 configure:', err);
    if (d.state !== 'closed') d.close();
    if (settling()) { vNeedKey = true; setTimeout(() => { if (ws === sock && !vdec) restartDecoder(sock); }, 1000); return; }
    return fallBackToJpeg(false);
  }
  vdec = d; vconf = m.codec + m.desc; vNeedKey = true;
}
function decodeH264(key, data, rect, sock, n) {
  if (vdec && vdec.state === 'closed') restartDecoder(sock);   // closed under us (e.g. the phone was locked)
  if (!vdec || vdec.state !== 'configured' || (vNeedKey && !key)) { sock.send(ACK); return; }   // wait for a key frame
  if (vPending === 0) vMoved = performance.now();
  if (vFed++ === 0) vFedAt = performance.now();
  vNeedKey = false; vPending++;
  vTs += 16667;
  if (vRects.size > 120) vRects.clear();   // frames the decoder swallowed without showing
  vRects.set(vTs, { rect, n });
  try {
    vdec.decode(new EncodedVideoChunk({ type: key ? 'key' : 'delta', timestamp: vTs, data }));
  } catch (err) {
    console.warn('H.264 decode:', err);
    decoderFailed(sock);
  }
  if (vdec) releaseTaken(vdec, sock);
}
// A decoder that sits on frames for over a second (suspended, stuck) gets replaced, and so does one that takes them
// and never shows anything. A few without a picture are normal: some decoders hold that many back.
setInterval(() => {
  if (!h264 || !ws || !vdec || document.hidden) return;
  const now = performance.now();
  if ((vPending > 0 && now - vMoved > 1500) || (vFed > 5 && now - vFedAt > 1500)) decoderFailed(ws);
}, 1000);
function fallBackToJpeg(later) {   // later: try H.264 again on the next connection; otherwise JPEG for this whole visit
  if (!h264) return;
  h264 = false; h264Later = later;
  if (ws) { resetDecoder(ws); send({ t: 'codec', v: 'jpeg' }); }
}

// ------------------------------------------------------------ the PC's mouse pointer
// It isn't in the video. The PC reports where it is and what it looks like ("cur"), and the page draws it on top.
// Every pointer message the phone sends is numbered, and "cur" names the last number the PC has acted on; whatever
// was sent after that is added on top here, so the pointer moves with the finger, not one round trip later.
const CUR_ICON = { arrow: 'arrow', text: 'text', hand: 'hand', ew: 'size', ns: 'size', nwse: 'size', nesw: 'size',
  move: 'move', cross: 'cross', wait: 'wait', no: 'no' };
const cur = { x: 0.5, y: 0.5, k: 'arrow', s: 0, known: false };
let seq = 0, pend = [];
let curHidden = null;   // "Hide mouse pointer": where the pointer was when it was hidden; null while it shows
function ptr(m, guess) {   // number a pointer message; guess = where it will leave the pointer: {x, y} or {dx, dy}
  if (tapWait.size) commitClicks();   // before this message gets its number: they are sent in that order
  m.s = seq = seq % 0x7FFFFFFF + 1;
  if (guess && !meta.ro) {   // view only: the PC won't move its pointer, so don't draw it as if it had
    guess.s = seq; guess.t = performance.now();
    pend.push(guess);
    if (pend.length > 240) pend.shift();
    if (curHidden) { curHidden = null; updateBar(); }
    placeCursor();
  }
  return m;
}
function onCursor(m) {
  if (typeof m.x !== 'number' || typeof m.y !== 'number') return;
  if (curHidden && (Math.abs(m.x - curHidden.x) > 2e-4 || Math.abs(m.y - curHidden.y) > 2e-4)) { curHidden = null; updateBar(); }
  cur.x = m.x; cur.y = m.y; cur.k = CUR_ICON[m.k] ? m.k : (m.k === 'none' ? 'none' : 'arrow'); cur.s = m.s | 0; cur.known = true;
  pend = pend.filter(p => p.s > cur.s);
  placeCursor();
}
function pointerPos() {
  let x = cur.x, y = cur.y;
  const now = performance.now();
  for (const p of pend) {
    if (now - p.t > 1000) continue;   // never answered (the PC refused it, or a hiccup): stop counting on it
    if (p.dx === undefined) { x = p.x; y = p.y; }
    else { x += p.dx / Math.max(meta.w - 1, 1); y += p.dy / Math.max(meta.h - 1, 1); }
    if (meta.count < 2) { x = clamp(x, 0, 1); y = clamp(y, 0, 1); }   // one screen: the pointer stops at its edges
  }
  return { x, y };
}
let curPending = false, curDrawn = '';
function placeCursor() {
  if (curPending) return;
  curPending = true;
  requestAnimationFrame(() => { curPending = false; drawCursor(); });
}
function drawCursor() {
  const el = $('cur'), p = pointerPos();
  const show = cur.known && cur.k !== 'none' && !curHidden && !!frame && p.x >= 0 && p.x <= 1 && p.y >= 0 && p.y <= 1;
  if (el.hidden === show) el.hidden = !show;
  if (!show) { curDrawn = ''; return; }
  if (el.dataset.k !== cur.k) { el.dataset.k = cur.k; $('curUse').setAttribute('href', '#c-' + CUR_ICON[cur.k]); }
  const g = geom();
  const t = `translate3d(${(g.ox + p.x * g.pw).toFixed(1)}px,${(g.oy + p.y * g.ph).toFixed(1)}px,0) scale(${clamp(g.s * 1.1, 1, 2.4).toFixed(2)})`;
  if (t !== curDrawn) { curDrawn = t; el.style.transform = t; }
}
function toSight(p, margin) {   // how far the view must move to show p, at least this part of the stage from its edges
  const g = geom(), x = g.ox + p.x * g.pw, y = g.oy + p.y * g.ph, mx = SW * margin, my = SH * margin;
  return { x: x < mx ? mx - x : x > SW - mx ? SW - mx - x : 0, y: y < my ? my - y : y > SH - my ? SH - my - y : 0 };
}
function followPointer() {   // zoomed in, working the pointer like a trackpad: the view moves along to keep it in sight
  if (zoom <= 1.01) return;
  const d = toSight(pointerPos(), 0.14);
  if (!d.x && !d.y) return;
  panX += d.x; panY += d.y; refresh();
}

// ------------------------------------------------------------ PC sound
// 20 ms chunks of 16-bit PCM, each scheduled right after the previous one. The buffer starts at ~100 ms. Each time
// the Wi-Fi delivers late and the sound runs dry it grows by 50 ms (250 ms at most), and it shrinks again after a
// calm minute. What a late burst leaves in the queue on top of that is played off 2 % fast, which nobody hears;
// dropping chunks would click. The PC sends nothing while it is silent, and says {"t":"quiet"} when a sound has ended
// (a PC that doesn't: a gap under half a second counts as late delivery).
let actx = null, aws = null, playAt = 0, lead = 0.1, dryAt = 0;
let fast = false, least = Infinity, leastSince = 0;   // the shortest the queue has been lately
const queued = new Set();    // chunks handed to the phone that haven't finished playing
let audioOn = false;         // the sound engine should be running (it is parked while there is nothing to play)
let wantSound = load('sound') === '1';
const soundPlaying = () => !!actx && actx.state === 'running';
function resumeSound() { try { Promise.resolve(actx.resume()).catch(e => console.warn('sound:', e)); } catch (e) { console.warn('sound:', e); } }   // may need a tap: the next one retries
function unlockSound() {   // must first run inside a tap, or iOS keeps the audio context muted
  if (!actx) {
    try { if (navigator.audioSession) navigator.audioSession.type = 'playback'; } catch (e) { console.warn('sound:', e); }   // iOS: play even on silent
    actx = new (window.AudioContext || window.webkitAudioContext)();
    // A call, Siri or another app stopped it. Once that is over it may stay stopped unless asked.
    actx.onstatechange = () => { if (audioOn && !soundPlaying()) resumeSound(); };
  }
  audioOn = true;
  resumeSound();   // even if it says it is running: a suspend() may still be on its way
}
function flushSound() {   // forget what is queued: played later, it would come on top of the new sound
  for (const src of queued) { try { src.stop(); } catch (e) { console.warn('sound:', e); } }
  queued.clear(); playAt = 0; fast = false;
}
function parkSound() {
  audioOn = false; flushSound();
  if (!actx) return;
  try {   // if sound is wanted again before this is done, the resume() may have come too early
    Promise.resolve(actx.suspend()).catch(e => console.warn('sound:', e)).then(() => { if (audioOn) resumeSound(); });
  } catch (e) { console.warn('sound:', e); }
}
function startAudio() {
  unlockSound();
  if (aws || !ws || ws.readyState !== 1) return;   // no connection: its onopen starts the sound
  const sock = new WebSocket(wsUrl('/audio'));
  sock.binaryType = 'arraybuffer';
  aws = sock;
  let rate = 48000, ch = 2, quiet = false, marks = false;   // marks: this PC says when a sound has ended
  sock.onmessage = e => {
    if (aws !== sock) return;
    if (typeof e.data === 'string') {
      const m = JSON.parse(e.data);
      if (m.t === 'audio') { rate = m.rate; ch = m.ch; }
      else if (m.t === 'quiet') quiet = marks = true;
      return;
    }
    // While iOS has the sound paused (a call, Siri, another app) the clock stands still: queuing chunks then
    // would play them all at once, stacked and loud, when it resumes.
    if (!soundPlaying()) return flushSound();
    const now = actx.currentTime, ended = quiet;
    quiet = false;
    if (now - dryAt > 60 && lead > 0.1) { lead = Math.max(0.1, lead - 0.05); dryAt = now; }
    if (playAt < now + 0.01) {                      // nothing queued: (re)start with `lead` of buffer
      if (playAt && (marks ? !ended : now - playAt < 0.5)) { lead = Math.min(0.25, lead + 0.05); dryAt = now; }   // ran dry mid-sound
      playAt = now + lead; fast = false; least = Infinity; leastSince = now;
    } else if (playAt > now + lead + 0.15) return;  // a burst after a Wi-Fi stall: drop it rather than overlap or lag
    const ahead = playAt - now;
    least = Math.min(least, ahead);
    if (fast && ahead < lead + 0.01) fast = false;
    if (now - leastSince > 2.5) { if (least > lead + 0.04) fast = true; least = Infinity; leastSince = now; }
    const pcm = new Int16Array(e.data), n = Math.floor(pcm.length / ch);
    if (!n) return;
    const buf = actx.createBuffer(ch, n, rate);
    for (let c = 0; c < ch; c++) {
      const d = buf.getChannelData(c);
      for (let i = 0; i < n; i++) d[i] = pcm[i * ch + c] / 32768;
    }
    const src = actx.createBufferSource(), speed = fast ? 1.02 : 1;
    src.buffer = buf; src.connect(actx.destination);
    if (fast) src.playbackRate.value = speed;
    queued.add(src); src.onended = () => queued.delete(src);
    src.start(playAt);
    playAt += buf.duration / speed;
  };
  sock.onclose = e => {
    if (aws !== sock) return;
    aws = null;
    if (e.code === 4002) { wantSound = false; parkSound(); updateBar(); notify('PC sound unavailable', 'error'); return; }   // not stored: by the next launch the speaker may be back
    if (wantSound) setTimeout(() => { if (wantSound && !aws && ws && ws.readyState === 1) startAudio(); }, 1500);
  };
}
function stopAudio() {   // leaves wantSound alone
  if (aws) { const s = aws; aws = null; s.close(); }
  parkSound();
}
// Any tap brings wanted sound back, not just one on the picture. The Sound button has its own say: started here
// first, its click would find the sound playing and switch it off. On the sign-in page Connect does it (doLogin).
function soundTap(e) {
  if (!wantSound || $('view').hidden || meta.audio === false || (soundPlaying() && aws)) return;
  if (e.target.closest && e.target.closest('#soundBtn')) return;
  startAudio();
}
document.addEventListener('touchend', soundTap, { capture: true, passive: true });
document.addEventListener('click', soundTap, { capture: true });
let hintTimer = null;
function soundHint() {   // sound is on, but the phone waits for a tap before it plays any (the page was reloaded, a call)
  clearTimeout(hintTimer);
  if (wantSound) hintTimer = setTimeout(() => {
    if (wantSound && !soundPlaying() && !document.hidden && meta.audio !== false && ws && ws.readyState === 1) notify('Tap the screen for sound', 'warn');
  }, 1500);
}

// ------------------------------------------------------------ status line
// Two things in one place for screen readers (#status). The pill on the picture: connection messages and a held button
// always, the fps / Mbps / delay readout only with Stats on (off by default). And a toast: what an action did.
let statusText = '', notice = '', noticeKind = '', noticeUntil = 0, noticeTimer = null;
let noticeGone = false;   // it is about the lost connection, and stands next to Try now
let showStats = load('stats') === '1';
function say(el, t) {   // new words just change; the element opens and closes around them, and is empty once it is gone
  const on = !!t && !$('status').hidden;
  if (t && el.textContent !== t) el.textContent = t;
  M.show(el, on, 'pill', M.T.warp, () => { el.textContent = ''; });
  if (el.hidden) el.textContent = '';
}
function showStatus(t, state, live = 'polite') {
  const s = $('status'), p = $('statusPill'), n = $('toast');
  const told = !trouble() && !noticeGone && performance.now() < noticeUntil;   // what is wrong comes before anything else there is to say
  if (told) live = 'polite';
  if (s.getAttribute('aria-live') !== live) s.setAttribute('aria-live', live);
  p.setAttribute('aria-hidden', told && showStats);   // only the notice is new, not the numbers next to it
  s.dataset.state = state || 'ok';
  s.hidden = M.isOn($('veil')) && !goneShown;   // until the first picture, the veil says it instead
  say(p, t);
  if (told) n.className = 'toast ' + noticeKind;
  say(n, told ? notice : '');
}
function setVeil(t) { const v = $('veilText'); if (v.textContent !== t) v.textContent = t; }   // read out at every change
function setStatus(t) { statusText = t; setVeil(t); showStatus(t, 'wait'); }
function notify(t, kind = '', gone = offlineSince !== null) {   // kind: 'ok', 'warn', 'error' or nothing. What went wrong stays longer
  const ms = /warn|error/.test(kind) ? 6500 : 3400;
  notice = t; noticeGone = gone; noticeKind = kind; noticeUntil = performance.now() + ms;
  clearTimeout(noticeTimer); noticeTimer = setTimeout(updateStatus, ms + 20);
  updateStatus();
}
// While the PC is gone: a button to try at once, and under it what didn't get there or, after a while, what to look at.
// What needs the PC is dim then (app.css) and answers a press with that line only. Not for the blink of an eye.
const GONE_MS = 400, HINT_MS = 15000;
const NEEDS_PC = '[data-k], [data-mod], [data-click], [data-power], #holdBtn, #holdMidBtn, .clk, #typeBtn, #winBtn, #lookBtn, #winList button, ' +
  '#pasteBtn, #pasteEnterBtn, #putBtn, #fromBtn, #stripPaste, #clipBtn, #shotBtn, #fileBtn, #folderBtn';
let goneShown = false;
function drawGone() {
  const now = performance.now(), told = noticeGone && now < noticeUntil;
  const on = (offlineSince !== null && now - offlineSince >= GONE_MS) || (told && cutOff());
  const t = !on ? '' : told ? notice : offlineSince !== null && now - offlineSince >= HINT_MS ? 'Is the PC on and Tether turned on?' : '';
  if ($('goneNote').textContent !== t) $('goneNote').textContent = t;
  $('goneNote').hidden = !t;
  if (on === goneShown) return;
  goneShown = on;
  $('tryBtn').hidden = !on; $('tryBtn').classList.remove('busy');
  root.classList.toggle('gone', on);
  for (const b of document.querySelectorAll(NEEDS_PC)) { if (on) b.setAttribute('aria-disabled', 'true'); else b.removeAttribute('aria-disabled'); }
}
$('view').addEventListener('click', e => {
  if (!cutOff() || !e.target.closest || !e.target.closest(NEEDS_PC)) return;
  e.stopPropagation(); e.preventDefault(); missed();
}, true);
function trouble() {   // what is wrong with the picture on the page; '' while it is live
  if (!ws || ws.readyState !== 1 || retryTimer) return statusText;
  const old = performance.now() - oldSince > 650;   // the check comes at 700, and timers may be a little early
  if (unsure && old) return statusText;
  return capture || (!fresh && old ? statusText : '');
}
let shownFps = 0, shownMbps = '0.0';
function updateStatus() {
  // A button that is being held down stays on screen even with the toolbar hidden
  const flag = held ? 'Hold' : heldRight ? 'Hold right' : heldMid ? 'Hold middle' : gs && (gs.armed || gs.kind === 'paddrag') ? 'Drag' : '';
  const bad = trouble();
  drawGone();
  scrollStrip.classList.toggle('on', !!gs && gs.kind === 'strip');
  if (bad) { setVeil(bad); showStatus(bad, 'wait'); }
  else {
    const stats = showStats ? `${shownFps} fps · ${shownMbps} Mbps · ${meta.codec === 'h264' ? 'H.264' : 'JPEG'} · ${frameW}×${frameH}` +
      (rtt === null ? '' : ` · ${Math.round(rtt)} ms`) : '';
    // The flag comes first: the pill cuts off what doesn't fit. The numbers change every second: not to be read out.
    showStatus([flag, stats].filter(Boolean).join(' · '), flag ? 'hold' : 'ok', showStats ? 'off' : 'polite');
  }
}
setInterval(() => { shownFps = frames; shownMbps = (bytesIn * 8 / 1e6).toFixed(1); frames = 0; bytesIn = 0; updateStatus(); }, 1000);

// ------------------------------------------------------------ layout and drawing
// Upright, the dock runs along the bottom, the picture sits at the top and the space between is a trackpad.
// Sideways on a phone the dock becomes a rail on the right, in the space a 16:9 picture leaves free anyway.
// While the phone keyboard is up, a row of PC keys takes the dock's place.
const railMQ = matchMedia('(orientation: landscape) and (max-height: 520px)');
const PAD_MIN = 96;       // free height under the picture (CSS px) before it is shown as a trackpad
let typing = false, dockHidden = false;
let laidW = 0, kbSeen = false;   // the page's width at the last layout; the phone keyboard has come up under the strip
let viewAt = null;       // the point of the PC's screen to keep in the middle while the phone is being turned
let typeAt = null;       // where the last click on the PC went: most likely the place that is being typed in
function writing() {     // a text box has the focus, so the phone keyboard may be up
  const el = document.activeElement;
  return !!el && /^(INPUT|TEXTAREA)$/.test(el.tagName) && $('view').contains(el);
}
function layout() {
  const vv = window.visualViewport, zoomed = !!vv && vv.scale > 1.01, keys = writing() && !!vv;
  // The iPhone keyboard covers the bottom of the page without resizing it: this is by how much. (A page zoomed in a
  // Safari tab has a smaller viewport too: that is no keyboard.) The phone may also push the page up while its
  // keyboard is there; then the picture moves down by as much, or its top would be out of sight.
  const covered = keys ? Math.max(0, Math.round(innerHeight - vv.height * (zoomed ? vv.scale : 1) - (zoomed ? 0 : vv.offsetTop))) : 0;
  const pushed = keys && !zoomed ? Math.max(0, Math.round(vv.offsetTop)) : 0;
  const boxed = !typing && covered > 0;   // the keyboard is up for a sheet's own text box: the bars are behind it, their room is the sheet's
  const rail = railMQ.matches;
  // Turned: the phone animates that itself. What still moves here ends at once, and the bars are simply in their new place.
  const turned = rail !== root.classList.contains('rail') || innerWidth !== laidW, still = M.quiet;
  laidW = innerWidth;
  if (turned) { M.settle(); M.quiet = true; }
  root.classList.toggle('rail', rail);
  root.classList.toggle('kbUp', covered > 0);
  // Only the look of a bar opens and closes: its box is there, or doesn't count any more, from this line on
  M.show($('strip'), typing, 'bottom');
  M.show($('dock'), !dockHidden && !typing && !boxed, rail ? 'right' : 'bottom');
  M.show($('showBar'), dockHidden && !typing, 'mid');
  scrollStrip.classList.toggle('short', dockHidden && !typing);
  // Before the strip is measured: its padding depends on it
  root.style.setProperty('--kb', covered + 'px');
  root.style.setProperty('--vtop', pushed + 'px');
  const risen = typing && covered > 0;
  if (risen && !kbSeen) M.open($('strip'), 'bottom');   // the keyboard has just lifted it: it comes out of its edge
  kbSeen = risen;
  let bottom = covered, right = 0;
  if (typing) bottom += $('strip').offsetHeight;
  else if (!dockHidden && !boxed) { if (rail) right = $('dock').offsetWidth; else bottom += $('dock').offsetHeight; }
  // The trackpad's Left and Right buttons sit on top of whatever is at the bottom. Upright there is always a
  // trackpad under the picture; sideways they only show while Touch is off, where they take a strip off the picture.
  // Hiding the toolbar (full screen) hides them too.
  const clicks = $('clicks'), showClicks = !typing && !boxed && !dockHidden && (mode === 'pad' || !rail);
  M.show(clicks, showClicks, 'bottom');
  M.quiet = still;
  if (!showClicks) liftButtons();   // a finger resting on one can't let go of it any more
  if (rail && mode === 'direct' && heldRight) setHold('right', false);   // nothing on the screen could, from here on
  if (showClicks) clicks.classList.toggle('edge', bottom === 0);   // closing, it keeps its shape
  root.style.setProperty('--cb', bottom + 'px');
  const clicksH = showClicks ? clicks.offsetHeight : 0;
  root.style.setProperty('--clk', clicksH + 'px');
  bottom += clicksH;
  root.style.setProperty('--bottom', bottom + 'px');
  root.style.setProperty('--right', right + 'px');
  const r = $('stage').getBoundingClientRect();
  // Sheets never grow past the stage: above it is the clock (and iOS 26's blurred band), below it are the bars
  root.style.setProperty('--avail', Math.max(100, Math.round(r.height) - 16) + 'px');
  const wide = Math.abs(r.width - SW) > 0.5 || Math.abs(r.left - SX) > 0.5;
  const moved = wide || Math.abs(r.height - SH) > 0.5 || Math.abs(r.top - SY) > 0.5;
  let keep = null;   // zoomed in, the place that is being typed in stays in sight when the keyboard takes its space
  if (moved) {
    if (typing && typeAt && zoom > 1.01) {   // not if it was out of sight before: the view was moved away from it
      const v = visibleRect();
      if (typeAt.x >= v.x0 && typeAt.x <= v.x1 && typeAt.y >= v.y0 && typeAt.y <= v.y1) keep = typeAt;
    }
    // Turned, or the bars changed. Under a finger on the picture there is now something else; a trackpad slide only
    // ends when the phone was turned.
    if (gs && (wide || (!gs.pad && gs.kind !== 'two'))) endGesture();
    lastTap = null;
    // Zoomed in, the middle of the view stays the middle. A turn arrives in several steps, so what counts is where
    // it was before the first of them (viewAt is forgotten when the view is moved by hand).
    if (zoom > 1.01 && !viewAt) { const v = visibleRect(); viewAt = { x: (v.x0 + v.x1) / 2, y: (v.y0 + v.y1) / 2 }; }
  }
  SX = r.left; SY = r.top; SW = Math.max(1, r.width); SH = Math.max(1, r.height);
  dpr = window.devicePixelRatio || 1;
  const w = Math.max(1, Math.round(SW * dpr)), h = Math.max(1, Math.round(SH * dpr));
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; painted = ''; }
  if (moved && zoom > 1.01) {
    panX = panY = 0;
    const g = geom();
    panX = SW / 2 - (g.ox + viewAt.x * g.pw); panY = SH / 2 - (g.oy + viewAt.y * g.ph);
    clampPan();
    if (keep) { const d = toSight(keep, 0.25); panX += d.x; panY += d.y; }
  }
  clampPan(); draw(); viewChanged();
  if (turned && sheet) lenses(true);
}
addEventListener('resize', layout);
if (railMQ.addEventListener) railMQ.addEventListener('change', layout);
if (window.visualViewport) {
  visualViewport.addEventListener('resize', () => { layout(); watchKeyboard(); unpush(); });
  visualViewport.addEventListener('scroll', layout);
}
// The events above can come before the page has its new shape: an iPhone that is turned sideways or goes full
// screen reports the new width first and the new height a moment later, with no second event. The picture would
// then stay drawn for the old shape and be shown squashed. So the stage itself is watched: whenever its box really
// changes, lay out again. The once-a-second check is for a browser that tells nobody at all.
if (window.ResizeObserver) new ResizeObserver(() => layout()).observe($('stage'));
addEventListener('orientationchange', () => setTimeout(layout, 300));
setInterval(() => {
  if ($('view').hidden || document.hidden) return;
  const r = $('stage').getBoundingClientRect(), off = (a, b) => Math.abs(a - b) > 0.5;
  if (off(r.width, SW) || off(r.height, SH) || off(r.left, SX) || off(r.top, SY) ||
      railMQ.matches !== root.classList.contains('rail')) layout();
}, 1000);

const fitScale = () => Math.min(SW / meta.w, SH / meta.h);
function geom() {   // where the PC's screen sits on the stage: s = CSS pixels per PC pixel
  const fit = fitScale(), s = fit * zoom, pw = meta.w * s, ph = meta.h * s;
  const top = SH - meta.h * fit >= PAD_MIN;   // room for a trackpad underneath: the picture goes to the top
  return { s, pw, ph,
    ox: pw <= SW ? (SW - pw) / 2 : (SW - pw) / 2 + panX,
    oy: ph <= SH ? (top ? 0 : (SH - ph) / 2) : (SH - ph) / 2 + panY };
}
function clampPan() {   // a zoomed picture keeps covering the stage: it can't be pushed off screen
  const s = fitScale() * zoom;
  const mx = Math.max(0, (meta.w * s - SW) / 2), my = Math.max(0, (meta.h * s - SH) / 2);
  panX = clamp(panX, -mx, mx); panY = clamp(panY, -my, my);
}
// One-thumb scrolling: a strip along the right edge of the upright trackpad. Only its place is set here; it takes no
// touches itself (the canvas looks where a finger lands), so two fingers near the edge still scroll as two.
const STRIP_W = 44;   // as in app.css
const scrollStrip = $('scrollStrip');
let stripTop = 0;
const onStrip = p => !scrollStrip.hidden && p.x >= SX + SW - STRIP_W && p.y >= SY + stripTop;
let painted = '', padDrawn = '';   // what the last draw did: the black around the picture is only repainted when it moves
function draw() {
  const g = frame ? geom() : null, r = frameRect;
  const shape = g ? [cv.width, cv.height, g.ox, g.oy, g.s, r.x, r.y, r.w, r.h].join() : 'empty';
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  if (shape !== painted) { ctx.fillStyle = '#000'; ctx.fillRect(0, 0, cv.width, cv.height); painted = shape; }
  if (g) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.imageSmoothingQuality = 'medium';
    try {
      ctx.drawImage(frame, g.ox + r.x * g.pw, g.oy + r.y * g.ph, r.w * g.pw, r.h * g.ph);
      frameDrawn = true;
    } catch (e) {
      console.warn('draw:', e);
      // This phone can decode H.264 but not draw it: JPEG then. A picture that did draw before was taken away while
      // the page was hidden (a new one is on its way), and one just after waking up gets a second chance.
      if (!frameDrawn && window.VideoFrame && frame instanceof VideoFrame) {
        clearTimeout(drawAgain);
        if (settling()) drawAgain = setTimeout(redraw, 2100); else fallBackToJpeg(false);
      }
    }
  }
  // The trackpad hint fills whatever the picture leaves free underneath
  const pad = $('pad'), top = g ? Math.round(g.oy + g.ph) : 0, free = SH - top;
  const padNow = g && zoom <= 1.01 && free >= PAD_MIN ? top + ',' + Math.round(free) : '';
  if (padNow !== padDrawn) {
    padDrawn = padNow; pad.hidden = !padNow;
    if (padNow) { pad.style.top = top + 'px'; pad.style.height = Math.round(free) + 'px'; pad.classList.toggle('small', free < 170); }
    if (padNow) { stripTop = top; scrollStrip.style.top = pad.style.top; scrollStrip.style.height = pad.style.height; }
  }
  const strip = !!padNow && !root.classList.contains('rail');
  if (scrollStrip.hidden === strip) scrollStrip.hidden = !strip;
  drawCursor();
}
let drawPending = false, drawAgain = null;
function redraw() {
  if (drawPending) return;
  drawPending = true;
  requestAnimationFrame(() => { drawPending = false; draw(); });
}
function showFit() { const on = zoom > 1.01; root.classList.toggle('zoomed', on); M.show($('fitView'), on, 'mid'); }
function refresh() {   // after the zoom or the pan changed
  viewAt = null; showFit();
  lastTap = null;      // a tap before the picture moved is no first half of a double-click after it
  clampPan(); redraw(); viewChanged();
}
function norm(x, y) {   // a point on the page -> 0..1 on the PC screen
  const g = geom();
  return { x: (x - SX - g.ox) / g.pw, y: (y - SY - g.oy) / g.ph };
}
const inside = q => q.x >= 0 && q.x <= 1 && q.y >= 0 && q.y <= 1;

// Sharp zoom. Zoomed in, the phone tells the PC which part of the screen it is looking at, and the PC sends just
// that part (plus a margin for panning) instead of the whole screen scaled down. While the view is being moved, the
// part moves along, before its edge comes into sight. While it is being zoomed and leaves what was asked for, the
// phone asks for the whole screen (soft but complete), then for the exact part once things settle.
let sentView = FULL, viewTimer = null, viewSentAt = 0;
function visibleRect() {
  const g = geom();
  return { x0: clamp(-g.ox / g.pw, 0, 1), y0: clamp(-g.oy / g.ph, 0, 1), x1: clamp((SW - g.ox) / g.pw, 0, 1), y1: clamp((SH - g.oy) / g.ph, 0, 1) };
}
function wantedView() {
  if (zoom <= 1.01) return FULL;
  const v = visibleRect();
  const w = Math.min(1, (v.x1 - v.x0) * 1.6), h = Math.min(1, (v.y1 - v.y0) * 1.6);
  if (w > 0.85 && h > 0.85) return FULL;
  return { x: clamp((v.x0 + v.x1) / 2 - w / 2, 0, 1 - w), y: clamp((v.y0 + v.y1) / 2 - h / 2, 0, 1 - h), w, h };
}
function sendView(v) {
  const o = sentView;
  if (o && Math.abs(v.x - o.x) < 0.004 && Math.abs(v.y - o.y) < 0.004 && Math.abs(v.w - o.w) < 0.004 && Math.abs(v.h - o.h) < 0.004) return;
  sentView = v; viewSentAt = performance.now();
  raw({ t: 'view', x: +v.x.toFixed(4), y: +v.y.toFixed(4), w: +v.w.toFixed(4), h: +v.h.toFixed(4) });
}
// How many of the phone's own pixels wide the whole PC screen is here. Upright that is far fewer than the picture could
// have, and the PC then sends a narrower one. It counts only while the whole screen is asked for, so it is said before
// that and not while a part is: each other width takes the PC a new encoder. by: how far to count the zoom out of it.
let sentSeen = 0;
function sendSeen(by = 1) {
  const w = Math.max(1, Math.ceil(geom().pw / by * (window.devicePixelRatio || 1) - 0.01));
  if (typing && w < sentSeen) return;   // only the keyboard makes it smaller, and not for long
  if (w !== sentSeen) { sentSeen = w; raw({ t: 'seen', w }); }
}
function viewChanged() {
  if (!online()) return;
  clearTimeout(viewTimer);
  const v = visibleRect(), o = sentView, e = 0.002, want = wantedView();
  if (o && o !== FULL) {
    if (want !== FULL && Math.abs(want.w - o.w) < 0.004 && Math.abs(want.h - o.h) < 0.004) {
      // Only moved. Exactly the same size as before, so the PC can go on with the same encoder.
      const part = { x: clamp((v.x0 + v.x1 - o.w) / 2, 0, 1 - o.w), y: clamp((v.y0 + v.y1 - o.h) / 2, 0, 1 - o.h), w: o.w, h: o.h };
      const mx = (o.w - v.x1 + v.x0) / 6, my = (o.h - v.y1 + v.y0) / 6;   // a third of the margin on each side
      const near = (o.x > e && v.x0 - o.x < mx) || (o.x + o.w < 1 - e && o.x + o.w - v.x1 < mx) ||
        (o.y > e && v.y0 - o.y < my) || (o.y + o.h < 1 - e && o.y + o.h - v.y1 < my);
      const wait = near ? 70 - (performance.now() - viewSentAt) : 160;
      if (wait <= 0) sendView(part); else viewTimer = setTimeout(() => sendView(part), wait);
      return;
    }
    if (v.x0 < o.x - e || v.y0 < o.y - e || v.x1 > o.x + o.w + e || v.y1 > o.y + o.h + e) { sendSeen(zoom); sendView(FULL); }   // on the way out; where it ends is said below
  }
  viewTimer = setTimeout(() => { const now = wantedView(); if (now === FULL) sendSeen(); sendView(now); }, 160);
}

// ------------------------------------------------------------ touch gestures
// One finger on the picture works the PC directly while Touch is on. One finger anywhere while it is off, or on the
// empty space around the picture in either mode, works like a laptop trackpad. Two fingers scroll, zoom and pan.
let gs = null;                 // current gesture
let accX = 0, accY = 0, scrX = 0, scrY = 0;
// Only fingers on the stage count: a thumb resting on the dock mustn't turn a tap into a two-finger one.
const pts = e => Array.from(e.targetTouches, t => ({ x: t.clientX, y: t.clientY }));
const mid = p => ({ x: (p[0].x + p[1].x) / 2, y: (p[0].y + p[1].y) / 2 });
const dist = p => Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y);
const buzz = () => { try { navigator.vibrate && navigator.vibrate(25); } catch (e) { console.warn('vibrate:', e); } };
const holding = () => held || heldRight || heldMid;
const isDown = b => (b === 'left' ? held : b === 'right' ? heldRight : heldMid);
// A long press has worked: a ring around the fingertip, wide enough to be seen beside it. iPhones don't buzz for a page.
let ringTimer = 0;
function ringAt(x, y) {
  const r = $('ring');
  r.style.left = x - SX + 'px'; r.style.top = y - SY + 'px';
  r.hidden = true; r.getBoundingClientRect(); r.hidden = false;   // its opening starts afresh
  clearTimeout(ringTimer); ringTimer = setTimeout(() => { r.hidden = true; }, 520);
}

// A tap on Left, Middle or Right waits a moment for a second tap (see clickButton). Nothing else may reach the PC before it:
// the click would land wherever the pointer has moved to by then.
const tapWait = new Map();     // 'left', 'middle' or 'right' -> its timer
function commitClicks() {
  const due = [...tapWait];
  tapWait.clear();             // first: ptr() calls this too
  for (const [b, timer] of due) {
    clearTimeout(timer);
    if (!(b === 'left' && gs && gs.pressed)) send(ptr({ t: 'click', b }));   // not in the middle of a drag: it would drop it
  }
}
function dropClicks() { for (const timer of tapWait.values()) clearTimeout(timer); tapWait.clear(); }

function setHold(b, on) {   // keep a mouse button down, or let go of it. False: not possible, there is no connection
  if (isDown(b) === on) return true;
  if (on && cutOff()) { missed(); return false; }
  if (b === 'left') held = on; else if (b === 'right') heldRight = on; else { commitClicks(); scrollOver(); heldMid = on; midMods = on ? pointerMods() : []; }
  // A drag that pressed the left button itself keeps it down until its finger lifts, whatever Hold does meanwhile
  if (!(b === 'left' && gs && gs.pressed)) send(ptr({ t: on ? 'down' : 'up', b }));
  updateBar(); updateStatus();
  return true;
}

function dropGesture() {   // the finger that is down does nothing more until it is lifted; sends nothing
  if (!gs) return;
  clearTimeout(gs.timer); clearTimeout(gs.lateTimer);
  gs = { kind: 'done' };
}
function endDrag() {   // let go of a button this gesture pressed
  if (!gs) return;
  clearTimeout(gs.timer); clearTimeout(gs.lateTimer);
  if (gs.pressed && !held) send(ptr({ t: 'up', b: 'left' }));
  gs.pressed = gs.armed = false;
  if (gs.kind === 'drag' || gs.kind === 'paddrag') gs.kind = 'done';
}
function endGesture() {   // something else took over (the phone was turned, a sheet opened): let go, wait for a new touch
  if (!gs) return;
  flush(); endDrag(); dropGesture(); updateStatus();
}
function letGo() {   // the page lost the screen or the focus: nothing it pressed or started may carry on at the PC
  stopRepeat(); stopMomentum(); dropClicks(); dropKept();
  if (gs) { flush(); endDrag(); gs = null; updateStatus(); }
  liftButtons();
  for (const b of mouseDown) send(ptr({ t: 'up', b }));   // a mouse button whose mouseup went to another window
  mouseDown.clear();
}
function forget() {   // the connection is gone, and with it every button the PC held down for this page
  stopMomentum(); dropClicks(); dropKept(); mouseDown.clear();
  if (!composing) resetKb();   // what was typed meanwhile never got there
  if (holding()) { held = heldRight = heldMid = false; updateBar(); }
  liftButtons();
  // A finger sliding on the trackpad or zooming may go on. A drag can't: there is nothing left to drag with.
  if (gs && gs.kind !== 'pad' && gs.kind !== 'two') dropGesture();
}
let lastTap = null;            // for double-clicks

// A flicked two-finger scroll keeps going and slows down, like on the phone itself. Any touch stops it.
let momentum = null;
function stopMomentum() { if (momentum) { cancelAnimationFrame(momentum.raf); momentum = null; } }
function startMomentum(vx, vy) {   // wheel units per millisecond
  stopMomentum();
  const m = momentum = { vx, vy, ax: 0, ay: 0, last: performance.now(), raf: 0 };
  const step = now => {
    if (momentum !== m) return;
    const dt = Math.min(now - m.last, 50); m.last = now;
    const k = Math.exp(-dt / 325);
    m.ax += m.vx * dt; m.ay += m.vy * dt; m.vx *= k; m.vy *= k;
    const sx = Math.trunc(m.ax), sy = Math.trunc(m.ay);
    if (sx || sy) { send({ t: 'scroll', dx: sx, dy: sy }); m.ax -= sx; m.ay -= sy; }
    if (Math.hypot(m.vx, m.vy) < 0.12 || !ws || ws.readyState !== 1) { momentum = null; return; }
    m.raf = requestAnimationFrame(step);
  };
  m.raf = requestAnimationFrame(step);
}

// Scrolling, for two fingers and for the strip: 4 wheel units per CSS pixel. s keeps the speed for the flick.
function scrollStep(s, dx, dy, now) {
  const k = 4 * scrollSpeed * (scrollDir === 'reverse' ? -1 : 1), dt = Math.max(now - s.lt, 1);
  dx *= -k; dy *= k;
  s.vx = s.vx * 0.7 + dx / dt * 0.3; s.vy = s.vy * 0.7 + dy / dt * 0.3;
  scrX += dx; scrY += dy;
  const sx = Math.trunc(scrX), sy = Math.trunc(scrY);
  if (sy || sx) { send({ t: 'scroll', dy: sy, dx: sx }); scrY -= sy; scrX -= sx; }
}
function flick(s, now) {
  if (now - s.lt < 80 && Math.hypot(s.vx, s.vy) > 1.2 * scrollSpeed) startMomentum(s.vx, s.vy);
}

// Trackpad speed: PC pixels per CSS pixel, for a finger going v CSS pixels a second. Quick fingers keep the full
// speed. Below 400 a second it eases down to under a third, about one PC pixel per CSS pixel, for small targets.
function gain(v) {
  const t = clamp((v - 40) / 360, 0, 1), ease = t * t * (3 - 2 * t);
  return Math.max(1, meta.w / Math.max(SW, 1) * 0.55) * (1 + Math.min(v / 1000, 2.5) * 0.9) * (0.3 + 0.7 * ease) * ptrSpeed;
}
function pace(x, y, now) {   // how fast the finger goes, smoothed over the last 2 or 3 moves
  const dt = Math.max(now - gs.pt, 1), v = Math.hypot(x - gs.px, y - gs.py) / dt * 1000;
  gs.v = gs.v === null ? v : gs.v + (v - gs.v) * (1 - Math.exp(-dt / 25));
  gs.px = x; gs.py = y; gs.pt = now;
}
// A fingertip rolls a little as it leaves the glass, which would shift a carefully aimed pointer. So slow moves go
// out 45 ms late, and what is still waiting when the finger lifts is never sent. Quick ones go at once.
const LIFT_MS = 45, LIFT_SPEED = 120;
function steady(run) {
  const g0 = gs, now = performance.now();
  if (g0.v >= LIFT_SPEED) { catchUp(g0, Infinity); return run(); }
  g0.late.push({ at: now, run });
  if (g0.late.length > 1) return;
  clearTimeout(g0.lateTimer);
  g0.lateTimer = setTimeout(() => { if (gs === g0) catchUp(g0, performance.now()); }, LIFT_MS);
}
function catchUp(g0, now) {   // send the moves that have waited long enough
  clearTimeout(g0.lateTimer);
  while (g0.late.length && g0.late[0].at <= now - LIFT_MS) g0.late.shift().run();
  if (g0.late.length) g0.lateTimer = setTimeout(() => { if (gs === g0) catchUp(g0, performance.now()); }, g0.late[0].at + LIFT_MS - now);
}
function movePointer(dx, dy) {   // PC pixels, fractions included
  accX += dx; accY += dy;
  const ix = Math.trunc(accX), iy = Math.trunc(accY);
  if (!ix && !iy) return;
  accX -= ix; accY -= iy;
  pressNow();
  send(ptr({ t: 'rel', dx: ix, dy: iy }, { dx: ix, dy: iy }));
  followPointer();
}

// Dragging on the picture. The press waits a moment (see touchmove), so it is made up for here.
function startDrag() {
  const q = norm(gs.sx, gs.sy), at = { x: q.x, y: q.y }, press = !holding();
  if (onlyMid()) {
    // The middle button turns or slides the view of a 3D program by how far the pointer goes: jumping to the finger
    // with it down would throw the view about. So up, and down again at the finger, with the same keys.
    if (pointerMods().length) midMods = pointerMods();
    send(ptr({ t: 'up', b: 'middle' }));
    send(ptr({ t: 'down', b: 'middle', ...at, ...(midMods.length && { mods: midMods }) }, { ...at }));
    spendMods(pointerMods());
  } else send(ptr(press ? { t: 'down', b: 'left', ...at } : { t: 'move', ...at }, { ...at }));
  gs.kind = 'drag'; gs.pressed = press;
  dragTo(gs.px, gs.py);
}
const onlyMid = () => heldMid && !held && !heldRight;
function dragTo(x, y) {
  const q = norm(x, y), cx = clamp(q.x, 0, 1), cy = clamp(q.y, 0, 1);
  queueMove(ptr({ t: 'move', x: cx, y: cy }, { x: cx, y: cy }));
}
// Zoomed in, a drag held near the edge of the stage takes the view along, faster the closer it gets.
const EDGE = 40, EDGE_SPEED = 600;   // CSS pixels; CSS pixels a second
let edgeRaf = 0, edgeAt = 0;
function edgePull() {   // -1..1 each way; null: nothing to do
  if (!gs || gs.kind !== 'drag' || zoom <= 1.01 || lockView) return null;
  // Not for a finger that only came down there: it has to have gone towards that edge
  const pull = (at, from, size) => (at < EDGE && at < from - 12 ? -Math.min(1, (EDGE - at) / EDGE)
    : at > size - EDGE && at > from + 12 ? Math.min(1, (at - size + EDGE) / EDGE) : 0);
  const x = pull(gs.px - SX, gs.sx - SX, SW), y = pull(gs.py - SY, gs.sy - SY, SH);
  return x || y ? { x, y } : null;
}
function edgePan() {
  if (edgeRaf || !edgePull()) return;
  edgeAt = performance.now();
  edgeRaf = requestAnimationFrame(edgeStep);
}
function edgeStep(now) {
  edgeRaf = 0;
  const p = edgePull();
  if (!p) return;
  const d = clamp(now - edgeAt, 1, 50) / 1000 * EDGE_SPEED, x = panX, y = panY;
  edgeAt = now;
  panX -= p.x * d; panY -= p.y * d;
  clampPan();
  if (panX === x && panY === y) return;   // the end of the PC's screen
  refresh();
  gs.late.length = 0; dragTo(gs.px, gs.py);
  edgeRaf = requestAnimationFrame(edgeStep);
}

const SLOP = 8;                // CSS pixels a finger may wobble and still count as a tap
const PINCH_WAIT = 70;         // ms a press on the picture waits: a second finger may be about to land
const EDGE_WAIT = 150;         // the same at the phone's top and bottom edges, where a swipe may be meant for the phone
const sheetOpen = () => !!sheet;
// A sheet or bar that is still opening lets a touch through where it hasn't got to yet. That touch was meant for it, or
// for nothing: it must not click at the PC. The rest of the opening is skipped, so the next one lands.
function onOpening(x, y) { if (!M.covers(x, y)) return false; M.settle(); return true; }

cv.addEventListener('touchstart', e => {
  e.preventDefault();
  const p = pts(e), now = performance.now();
  if (onOpening(p[p.length - 1].x, p[p.length - 1].y)) { stopMomentum(); endDrag(); gs = { kind: 'done' }; return; }
  // A finger that stops a gliding scroll or closes a sheet presses nothing at the PC: a tap is no click, a rest no
  // right-click, a slide no drag (unless Hold is on, which is what it was put on for). The second finger of a
  // two-finger tap comes after the first has done that, so it asks the first.
  const quiet = !!momentum || sheetOpen() || (p.length > 1 && !!gs && !!gs.quiet);
  closeSheets(); stopMomentum();
  if (p.length === 1) scrollOver();
  endDrag();   // a drag whose finger was lifted off the stage never got its touchend here
  if (!frame) { gs = { kind: 'done' }; return; }   // nobody can see what they would hit
  if (p.length === 1) {
    const { x, y } = p[0], strip = onStrip(p[0]);
    const pad = strip || mode === 'pad' || !inside(norm(x, y));
    const g0 = gs = { kind: strip ? 'strip' : 'pending', pad, quiet, armed: false, pressed: false, sx: x, sy: y, lx: x, ly: y, lt: now, t0: now,
                      px: x, py: y, pt: now, v: null, far: 0, slow: false, late: [], lateTimer: 0, timer: 0, vx: 0, vy: 0, on: false,
                      wait: y < 20 || y > innerHeight - 20 ? EDGE_WAIT : PINCH_WAIT };
    if (strip) scrX = scrY = 0;
    else g0.timer = setTimeout(() => {   // the finger has stayed put
      if (gs !== g0 || g0.kind !== 'pending' || holding()) return;   // a click or a press would let go of what is held
      if (g0.pad) {   // trackpad: armed for a drag; the button only goes down once the finger slides
        if (g0.far > 3) g0.slow = true;   // it hasn't stayed put, it is only slow
        else if (!g0.quiet) { g0.armed = true; buzz(); ringAt(g0.px, g0.py); updateStatus(); }
      } else if (!g0.quiet) {   // on the picture: right-click there
        const q = norm(g0.sx, g0.sy);
        send(ptr({ t: 'click', b: 'right', x: q.x, y: q.y }, { x: q.x, y: q.y })); buzz(); ringAt(g0.sx, g0.sy);
        g0.kind = 'done';
      }
    }, pad ? 400 : 550);
  } else if (p.length === 2) {
    const m = mid(p);
    gs = { kind: 'two', quiet, d0: dist(p), dStart: dist(p), m0: m, lm: m, zoom0: zoom, t0: now, lt: now, vx: 0, vy: 0, sub: null, moved: false, P: null };
    scrX = scrY = 0;
  } else {
    gs = { kind: 'done' };
  }
  updateStatus();
}, { passive: false });

function oneFinger(x, y, now) {
  pace(x, y, now);
  if (gs.kind === 'pending') {
    const far = Math.hypot(x - gs.sx, y - gs.sy), age = now - gs.t0;
    gs.far = Math.max(gs.far, far);
    // On the trackpad a slow finger may start earlier: 200 ms after landing, 4 pixels are no wobbly tap any more
    const slop = gs.pad && !gs.armed && (gs.slow || (far >= 4 && age >= 200)) ? far : SLOP;
    if (far < slop && !gs.swipe) return;
    if (!gs.pad) {
      if (gs.quiet && !holding()) return;
      // The button goes down a moment after the finger, not at once: two fingers rarely land together, and a swipe
      // from the phone's edge is taken away by the phone. touchEnd and this timer make up for a quick or resting finger.
      if (age >= gs.wait || holding()) { clearTimeout(gs.timer); return startDrag(); }
      if (!gs.swipe) {
        const g0 = gs;
        clearTimeout(g0.timer); g0.swipe = true;
        g0.timer = setTimeout(() => { if (gs === g0 && g0.kind === 'pending') { startDrag(); edgePan(); } }, g0.wait - age);
      }
      return;
    }
    clearTimeout(gs.timer);
    pressNow();
    if (gs.armed && !holding()) { send(ptr({ t: 'down', b: 'left' })); gs.kind = 'paddrag'; gs.pressed = true; }
    else gs.kind = 'pad';
    gs.armed = false;
    updateStatus();
    // The way to here isn't replayed: the pointer would leap
    if (far) { gs.lx = gs.sx + (x - gs.sx) * slop / far; gs.ly = gs.sy + (y - gs.sy) * slop / far; }
  }
  if (gs.kind === 'drag') { steady(() => dragTo(x, y)); return edgePan(); }
  const k = gain(gs.v), dx = (x - gs.lx) * k, dy = (y - gs.ly) * k;
  gs.lx = x; gs.ly = y;
  steady(() => movePointer(dx, dy));
}
function onScrollStrip(x, y, now) {
  if (!gs.on) {
    const dx = Math.abs(x - gs.sx), dy = Math.abs(y - gs.sy);
    if (dx > SLOP && dx > 1.5 * dy) { gs.kind = 'pending'; return oneFinger(x, y, now); }   // sideways: a slide that only began here
    if (dy < 6) return;
    gs.on = true;
  } else scrollStep(gs, 0, y - gs.ly, now);
  gs.ly = y; gs.lt = now;
}
function twoFingers(p, now) {
  const m = mid(p), d = dist(p), was = gs.sub;
  if (Math.abs(d - gs.dStart) > 30) gs.moved = true;   // not a tap any more
  if (!gs.sub) {
    if (zoom <= 1.01) gs.d0 = Math.min(gs.d0, d);   // there is nothing to zoom out of: only spreading counts
    const travel = Math.hypot(m.x - gs.m0.x, m.y - gs.m0.y), spread = Math.abs(d - gs.d0);
    // One finger resting and one moving takes the middle along at half the speed, so the two are compared
    if (!lockView && (spread > 30 || travel > 10) && spread > 1.3 * travel) gs.sub = 'pinch';
    else if (travel > 10) gs.sub = zoom > 1.01 && mode === 'direct' && !lockView ? 'pan' : 'scroll';
  } else if (gs.sub === 'pan' && Math.abs(d - gs.d0) > 30) gs.sub = 'pinch';
  if (gs.sub !== was) {
    if (gs.sub === 'scroll') {
      // The PC scrolls what is under its pointer. With Touch on that should be what is under the fingers.
      const q = norm(gs.m0.x, gs.m0.y);
      if (mode === 'direct' && !holding() && inside(q)) send(ptr({ t: 'move', x: q.x, y: q.y }, { x: q.x, y: q.y }));
    } else {   // zoom and pan start from here, or the picture would jump by what it took to tell them apart
      const g = geom();
      gs.d0 = Math.max(d, 1); gs.zoom0 = zoom;
      gs.P = { x: (m.x - SX - g.ox) / g.s, y: (m.y - SY - g.oy) / g.s };
    }
  }
  if (gs.sub === 'pinch' || gs.sub === 'pan') {
    if (gs.sub === 'pinch') zoom = clamp(gs.zoom0 * d / gs.d0, 1, 8);
    panX = 0; panY = 0;
    const g = geom();          // keep the PC point that started under the fingers under them
    panX = m.x - SX - gs.P.x * g.s - g.ox;
    panY = m.y - SY - gs.P.y * g.s - g.oy;
    refresh();
  } else if (gs.sub === 'scroll') scrollStep(gs, m.x - gs.lm.x, m.y - gs.lm.y, now);
  gs.lm = m; gs.lt = now;
}
cv.addEventListener('touchmove', e => {
  e.preventDefault();
  if (!gs || gs.kind === 'done') return;
  const p = pts(e), now = performance.now();
  if (gs.kind === 'two') { if (p.length === 2) twoFingers(p, now); }
  else if (p.length !== 1) return;
  else if (gs.kind === 'strip') onScrollStrip(p[0].x, p[0].y, now);
  else oneFinger(p[0].x, p[0].y, now);
}, { passive: false });

function gestureOver() {
  if (zoom <= 1.01 && (zoom !== 1 || panX || panY)) { zoom = 1; panX = panY = 0; refresh(); }
  gs = null;
  updateStatus();
}
function touchEnd(e) {
  e.preventDefault();
  if (!gs || e.targetTouches.length > 0) return;     // wait for the last finger on the stage
  const now = performance.now(), dt = now - gs.t0;
  clearTimeout(gs.timer);
  if (gs.kind === 'pending' && gs.swipe) startDrag();   // a swipe over before its press went out
  if (gs.kind === 'pending') {
    if (gs.quiet) { /* it only stopped a scroll or closed a sheet */ }
    else if (!gs.pad) {
      let q = norm(gs.sx, gs.sy);
      // A second tap near the first lands on exactly the same PC pixel: a finger wobbles more than the
      // 4 pixels Windows allows between the two clicks of a double-click.
      if (lastTap && now - lastTap.t < 500 && Math.hypot(gs.sx - lastTap.x, gs.sy - lastTap.y) < 12) q = lastTap.q;
      if (inside(q) && !onlyMid()) {   // with a button held, a click would let go of it. (Middle: see startDrag)
        send(ptr(holding() ? { t: 'move', x: q.x, y: q.y } : { t: 'click', b: 'left', x: q.x, y: q.y }, { x: q.x, y: q.y }));
        lastTap = { x: gs.sx, y: gs.sy, t: now, q };
      }
    } else if (dt < 400 && !gs.armed && !holding()) send(ptr({ t: 'click', b: 'left' }));
  } else if (gs.kind === 'two' && !gs.sub) {
    if (dt < 400 && !gs.moved && !gs.quiet && !holding()) {
      const q = norm(gs.m0.x, gs.m0.y);
      if (mode === 'direct' && inside(q)) send(ptr({ t: 'click', b: 'right', x: q.x, y: q.y }, { x: q.x, y: q.y }));
      else send(ptr({ t: 'click', b: 'right' }));
    }
  } else if ((gs.kind === 'two' && gs.sub === 'scroll') || (gs.kind === 'strip' && gs.on)) flick(gs, now);
  flush(); endDrag();
  gestureOver();
}
cv.addEventListener('touchend', touchEnd, { passive: false });
// The phone took the touch away (edge swipe, notification, call): release a drag, never click.
cv.addEventListener('touchcancel', e => {
  e.preventDefault();
  if (!gs) return;
  flush(); endDrag();
  gestureOver();
}, { passive: false });
// Safari ignores user-scalable=no in a tab: a pinch on the bars would zoom the whole page. The sign-in page may be zoomed.
document.addEventListener('gesturestart', e => { if (!$('view').hidden) e.preventDefault(); }, { passive: false });

// ------------------------------------------------------------ the trackpad's Left, Middle and Right buttons
// A tap clicks. A finger kept on one holds that mouse button down for as long (another finger slides: a drag).
// A double tap leaves it down until the next tap. A single tap's click waits a moment for a second tap, so a
// double tap reaches the PC as one press, not as a double-click followed by a press.
const DOUBLE_MS = 280, PRESS_MS = 200;
const buttons = [];   // the state of each, with what it can do
function clickButton(el, b) {
  const s = { down: false, pid: null, mode: '', pressTimer: 0, touched: -1e9 };
  const isHeld = () => isDown(b);
  el.addEventListener('pointerdown', e => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    e.preventDefault();
    s.touched = performance.now();
    if (s.down) return;                // a second finger on the same button
    try { el.setPointerCapture(e.pointerId); } catch (err) { console.warn('button:', err); }
    s.down = true; s.pid = e.pointerId; s.mode = ''; el.classList.add('down');
    if (isHeld()) { setHold(b, false); s.mode = 'released'; return; }   // it was held: this tap lets go
    if (tapWait.has(b)) {              // the second tap of a double tap: down, and it stays down
      clearTimeout(tapWait.get(b)); tapWait.delete(b);
      s.mode = setHold(b, true) ? 'latched' : 'refused';
      if (s.mode === 'latched') buzz();
      return;
    }
    s.pressTimer = setTimeout(s.press, PRESS_MS);
  });
  s.press = () => {   // the finger is staying: down for as long as it does
    clearTimeout(s.pressTimer); s.pressTimer = 0;
    if (s.down) s.mode = setHold(b, true) ? 'pressed' : 'refused';
  };
  s.lift = cancelled => {
    if (!s.down) return;
    s.down = false; s.touched = performance.now(); el.classList.remove('down');
    if (s.pressTimer) { clearTimeout(s.pressTimer); s.pressTimer = 0; }
    if (s.mode === 'pressed') setHold(b, false);
    else if (!s.mode && !cancelled)    // a plain tap; the phone taking the touch away never clicks
      tapWait.set(b, setTimeout(commitClicks, DOUBLE_MS));
  };
  // Only the finger that pressed it counts: a palm brushing the same button must not drop what is being dragged
  el.addEventListener('pointerup', e => { if (e.pointerId === s.pid) s.lift(false); });
  for (const t of ['pointercancel', 'lostpointercapture']) el.addEventListener(t, e => { if (e.pointerId === s.pid) s.lift(true); });
  el.addEventListener('contextmenu', e => e.preventDefault());
  // The space bar, Enter or a screen reader: a click with no finger before it. A tap's own click comes right after it.
  el.addEventListener('click', e => {
    if (e.detail !== 0 || s.down || performance.now() - s.touched < 700) return;
    if (isHeld()) setHold(b, false); else send(ptr({ t: 'click', b }));
  });
  buttons.push(s);
}
function liftButtons() { for (const s of buttons) s.lift(true); }   // as if the phone had taken the fingers off them
// Another finger starts sliding while one has just come down on Left or Right: that is a drag. Down first, or it
// would start wherever the pointer has got to by the time the press is sure.
function pressNow() { for (const s of buttons) if (s.pressTimer) s.press(); }
clickButton($('lcBtn'), 'left');
clickButton($('mcBtn'), 'middle');
clickButton($('rcBtn'), 'right');

// Mouse on the phone page (desktop browser or tablet with a mouse): direct control
const mouseDown = new Set();   // each button separately, so pressing two and letting go of both releases both
const mouseButton = e => ['left', 'middle', 'right'][e.button] || null;   // back/forward buttons: ignored
cv.addEventListener('mousedown', e => {
  const b = mouseButton(e);
  if (!b) return e.preventDefault();
  if (onOpening(e.clientX, e.clientY)) return;
  const quiet = sheetOpen();
  closeSheets();
  if (quiet || !frame || !online()) return;   // as for a finger: closing a sheet is no click
  const q = norm(e.clientX, e.clientY);
  if (!inside(q)) return;   // the empty space: don't press whatever sits on the edge of the PC's screen
  mouseDown.add(b); send(ptr({ t: 'down', b, x: q.x, y: q.y }, { x: q.x, y: q.y }));
});
cv.addEventListener('mousemove', e => {
  if (!mouseDown.size) return;
  const q = norm(e.clientX, e.clientY), x = clamp(q.x, 0, 1), y = clamp(q.y, 0, 1);
  queueMove(ptr({ t: 'move', x, y }, { x, y }));
});
addEventListener('mouseup', e => { const b = mouseButton(e); if (!b) return e.preventDefault(); if (mouseDown.delete(b)) send(ptr({ t: 'up', b })); });
cv.addEventListener('contextmenu', e => e.preventDefault());
cv.addEventListener('wheel', e => { e.preventDefault(); if (frame) send({ t: 'scroll', dy: Math.round(-e.deltaY), dx: Math.round(e.deltaX) }); }, { passive: false });

// ------------------------------------------------------------ keyboard
// iPhone, iPad or Mac: their keyboards have Option and Cmd, and their browsers close a text box with its keyboard
const APPLE = /iPhone|iPad|iPod|Mac/.test(navigator.userAgent);
function sendKeys(keys) {   // names from the PC's key list, or single characters; armed Ctrl/Alt/Shift/Win go along once
  if (cutOff()) return missed();   // what is armed stays armed: it was not used
  commitClicks(); scrollOver();   // a click still waiting, or a scroll just over, has had its keys: a W after Ctrl and scroll is no Ctrl+W
  const all = [...new Set([...mods, ...keys])];
  send(all.length > 1 ? { t: 'combo', keys: all } : { t: 'key', key: all[0] });
  if (mods.size) spendMods();
}
const sendKey = name => sendKeys(name.split('+'));
const plain = s => s.replace(/[‘’]/g, "'").replace(/[“”]/g, '"');   // iOS Smart Punctuation's curly quotes
function sendText(s) {   // the PC takes at most 500 characters a message
  const cps = Array.from(plain(s));
  for (let i = 0; i < cps.length; i += 500) send({ t: 'text', s: cps.slice(i, i + 500).join('') });
}
function typeText(s) {   // armed Ctrl/Alt/Shift/Win apply to the next key only, never to a whole inserted word
  commitClicks(); scrollOver();
  if (!mods.size) return sendText(s);
  const [first, ...rest] = Array.from(plain(s));
  const k = first === ' ' ? 'space' : first === '\n' ? 'enter' : first.toLowerCase();   // Win+Space too
  if (k.length === 1 && !/[!-~]/.test(k)) {   // no key for it: typing it plainly is not what was asked for
    const armed = [...mods].map(m => m[0].toUpperCase() + m.slice(1)).join('+');
    return notify(`${armed} doesn't go with ${first}`, 'warn');
  }
  sendKeys([k]);
  if (rest.length) sendText(rest.join(''));
}
function syncMods() {   // Ctrl/Alt/Shift/Win appear both in the Keys sheet and above the phone keyboard
  document.querySelectorAll('[data-mod]').forEach(b => {
    const on = mods.has(b.dataset.mod), stays = kept.has(b.dataset.mod);
    b.classList.toggle('on', on); b.classList.toggle('kept', stays); b.setAttribute('aria-pressed', on);
    if (stays) b.setAttribute('aria-label', b.textContent + ', stays on'); else b.removeAttribute('aria-label');
  });
  updateBar();
}
function spendMods(used = [...mods]) {   // they went along once; what was tapped twice stays
  for (const m of used) if (!kept.has(m)) mods.delete(m);
  modTap.m = '';   // a tap after this is a first one
  syncMods();
}
function dropKept() {   // nobody is looking any more: nothing may still be on when the phone is picked up again
  if (!kept.size) return;
  for (const m of kept) { mods.delete(m); midMods = midMods.filter(k => k !== m); }
  kept.clear(); syncMods();
}
// Tap: on for the next thing. A second tap right after it: on until it is tapped again
const KEEP_MS = 400;
let modTap = { m: '', at: -1e9 };
function tapMod(m) {
  if (cutOff()) return missed();
  commitClicks();   // what was done before this tap is done without it
  const lit = mods.has(m);
  stopMomentum(); scrollOver();
  caretMoved();   // or the phone's keyboard, seeing a word there, would put a space first: that would be Ctrl+Space
  const now = performance.now(), twice = modTap.m === m && now - modTap.at < KEEP_MS;
  modTap = { m, at: now };
  if (kept.has(m)) { kept.delete(m); mods.delete(m); modTap.m = ''; midMods = midMods.filter(k => k !== m); }   // the next drag with Middle is without it
  else if (lit && !mods.has(m)) modTap.m = '';   // still lit from a scroll: this tap was to switch it off, and that has happened
  else if (twice) { mods.add(m); kept.add(m); modTap.m = ''; }
  else if (!mods.delete(m)) mods.add(m);
  syncMods();
}
// The same keys for clicks, drags and scrolling. Not Win: let go of alone, it opens the Start menu
const pointerMods = () => ['ctrl', 'shift', 'alt'].filter(m => mods.has(m));
function withMods(m) {
  const scroll = m.t === 'scroll';
  if (!scroll) scrollOver();
  if (m.mods) return;
  const k = pointerMods();
  if (!k.length) return;
  m.mods = k;   // the PC lets go of them by itself, whatever becomes of this page
  if (scroll) scrolling(); else spendMods(k);
}
let scrollTimer = 0;   // a scroll is many messages: its keys are spent once it has come to rest
function scrolling() {
  clearTimeout(scrollTimer);
  scrollTimer = setTimeout(() => (momentum || (gs && /^(two|strip)$/.test(gs.kind)) ? scrolling() : scrollOver()), 400);
}
function scrollOver() {
  if (!scrollTimer) return;
  clearTimeout(scrollTimer); scrollTimer = 0;
  spendMods(pointerMods());
}

// The hidden text box holds PAD (so that Backspace always has something to delete) and after it what was typed last.
// The phone's keyboard needs that: it only puts a space before the next swiped word or dictated phrase when it sees
// the last one, and it goes back to correct what it has just written. Whatever changes in the box is done on the PC.
const PAD = '    ', KB_MAX = 600, KB_TAIL = 120;
let kbWas = PAD;               // what the box held when the PC was last brought up to date
let composing = false;
let boxing = false;            // the message going out comes from the box itself
let cut = { was: '', at: -1e9 };
function setBox(v, caret = v.length) {
  kbWas = v;
  if (kb.value !== v) kb.value = v;
  // Only while it has the focus: some iPhones would give it the focus, and open the keyboard
  if (document.activeElement === kb) { try { kb.setSelectionRange(caret, caret); } catch (e) { console.warn('caret:', e); } }
}
function resetKb() { setBox(PAD); }
function commitBox() { if (composing) { composing = false; diffKb(); } }
// The PC's caret is somewhere else now, or may be: a later correction must not delete what is there.
function caretMoved() {
  if (boxing) return;
  commitBox();
  if (kbWas !== PAD || kb.value !== PAD) resetKb();
}
const NO_CARET = /^(vol|mute|play|next|prev|stop)/;   // these keys leave it alone
function caretCheck(m) {   // called for every message that goes to the PC
  const left = m.b === 'left' && /^(click|down|up)$/.test(m.t);
  if (left) { const p = m.x === undefined ? pointerPos() : m; typeAt = { x: p.x, y: p.y }; }
  if (/^(click|down|combo|text)$/.test(m.t) || (m.t === 'key' && !NO_CARET.test(m.key))) caretMoved();
}
function diffKb() {
  let v = kb.value, was = kbWas, caret, gone, add;
  // iOS may turn "--" into a dash as soon as it sees both, in one step or in two. On a PC that breaks commands.
  const now = performance.now(), before = now - cut.at < 60 ? cut.was : was;
  for (const d of ['-', '--']) if (before.endsWith(d) && v === before.slice(0, -d.length) + '—') { v = v.slice(0, -1) + '--'; break; }
  if (v === was) return setBox(v);
  if (cutOff()) { missed(); return resetKb(); }   // or a later correction would delete on the PC what never got there
  if (was.startsWith(v) && /^--?$/.test(was.slice(v.length))) cut = { was, at: now };
  if (v.startsWith(PAD)) {
    // Everything after the first change is typed again: the PC's caret is behind all of it
    const a = Array.from(was.slice(PAD.length)), b = Array.from(v.slice(PAD.length));
    let i = 0;
    while (i < a.length && i < b.length && a[i] === b[i]) i++;
    gone = a.length - i; add = b.slice(i).join('');
    caret = v.length;
  } else {
    // Something happened in front of the text (the iPhone's caret can be slid there along the space bar), or
    // Backspace in an empty box took one of the spaces: that one deletes on the PC what was there before.
    let i = 0, j = 0;
    while (i < was.length && i < v.length && v[i] === was[i]) i++;
    while (j < was.length - i && j < v.length - i && v[v.length - 1 - j] === was[was.length - 1 - j]) j++;
    const end = was.length - j, put = v.slice(i, v.length - j);
    gone = Array.from(was.slice(PAD.length)).length + (end <= PAD.length && !put ? end - i : 0);
    add = put + was.slice(Math.max(PAD.length, end));
    v = PAD + add; caret = PAD.length + put.length;
  }
  scrollOver();
  const armed = mods.size > 0;
  boxing = true;
  try {
    for (let k = 0; k < gone; k++) k ? send({ t: 'key', key: 'backspace' }) : sendKey('backspace');   // Ctrl that stays on goes with one
    if (add) typeText(add);
  } finally { boxing = false; }
  if (armed) return resetKb();   // that was a shortcut, not text
  if (v.includes('\n')) return setBox(PAD + v.slice(v.lastIndexOf('\n') + 1));   // Enter: another line, or a sent message
  if (v.length > KB_MAX) {       // the last words stay, from the start of one
    const tail = Array.from(v).slice(-KB_TAIL).join('');
    return setBox(PAD + tail.slice(tail.search(/\s\S/) + 1));
  }
  if (v !== kb.value) setBox(v, caret); else kbWas = v;
}
kb.addEventListener('compositionstart', () => { composing = true; });
kb.addEventListener('compositionend', () => { composing = false; diffKb(); });
kb.addEventListener('input', e => { if (!composing && !e.isComposing) diffKb(); });

const KEYMAP = { Enter: 'enter', Backspace: 'backspace', Tab: 'tab', Escape: 'esc', Delete: 'delete', Home: 'home', End: 'end',
  ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down', PageUp: 'pgup', PageDown: 'pgdn' };
let shiftKey = false;   // a real Shift key is down. The phone keyboard's own Shift may be lit when it sends Enter or Backspace
function shortcutKey(e) {   // which key a Ctrl or Cmd shortcut is about; plain: the character itself needs Shift, or not
  if (/^[a-z0-9]$/i.test(e.key)) return { k: e.key.toLowerCase() };
  const m = /^(?:Key([A-Z])|Digit(\d))$/.exec(e.code || '');   // Shift+1 says "!", Option+Z says "Ω"
  if (m) return { k: (m[1] || m[2]).toLowerCase() };
  if (e.key === ' ') return { k: 'space' };
  return /^[!-~]$/.test(e.key) ? { k: e.key, plain: true } : null;
}
kb.addEventListener('keydown', e => {
  if (e.key === 'Shift') shiftKey = true;
  // 229: the input method still has this key. Safari says so for the Enter that confirms a word, after the word is done
  if (composing || e.isComposing || e.keyCode === 229) return;
  if (!APPLE && e.getModifierState && e.getModifierState('AltGraph')) return;   // AltGr types a character
  const ctrl = e.metaKey || e.ctrlKey, k = KEYMAP[e.key], pre = [];
  if (k) {
    const word = APPLE && e.altKey && /^(left|right|backspace|delete)$/.test(k);   // Option jumps by words: Ctrl on a PC
    if (ctrl || word) pre.push('ctrl');
    if (e.altKey && !word) pre.push('alt');
    if (/^(enter|backspace)$/.test(k) ? shiftKey : e.shiftKey) pre.push('shift');
    // The box deletes its own text (the iPhone takes a whole swiped word back at once) and diffKb passes it on
    if (k === 'backspace' && !pre.length && !mods.size && kb.value.length > PAD.length) return;
    e.preventDefault(); return sendKeys([...pre, k]);
  }
  // A hardware keyboard's Cmd/Ctrl shortcuts (Cmd+A, C, V, Z...) go to the PC as Ctrl ones. Left to the textarea,
  // Cmd+A would select its hidden spaces and the next key would delete them on the PC. Alt alone types characters.
  const s = ctrl ? shortcutKey(e) : null;
  if (!s) return;
  if (e.altKey) pre.push('alt');
  if (e.shiftKey && !s.plain) pre.push('shift');
  e.preventDefault(); sendKeys(['ctrl', ...pre, s.k]);
});
kb.addEventListener('keyup', e => { if (e.key === 'Shift') shiftKey = false; });
// While the phone keyboard is up, the row of PC keys replaces the dock
let kbMinH = 0, kbW = 0, kbTurned = -1e9;
kb.addEventListener('focus', () => {
  typing = true;
  resetKb();
  const vv = window.visualViewport;
  if (vv) { kbMinH = vv.height; kbW = vv.width; }
  layout();
});
kb.addEventListener('blur', () => {
  commitBox();
  typing = shiftKey = false;
  resetKb();   // nothing that was typed stays on the page: it may have been a password
  unpush(); layout();
});
// The same room for the keyboard when another text box of this page has the focus
for (const t of ['focusin', 'focusout']) $('view').addEventListener(t, e => {
  if (e.target !== kb && /^(INPUT|TEXTAREA)$/.test(e.target.tagName)) layout();
});
function unpush() {   // iOS may leave the page pushed up a little after its keyboard has gone
  const vv = window.visualViewport;
  if (vv && vv.offsetTop > 0 && !(vv.scale > 1.01) && !writing()) { try { scrollTo(0, 0); } catch (e) { console.warn('scroll:', e); } }
}
function watchKeyboard() {
  // Android's back button puts the keyboard away but leaves the text box focused: when the page gets its height
  // back, treat that as done typing. An iPhone takes the focus away itself.
  const vv = window.visualViewport, now = performance.now();
  if (APPLE || !typing || !vv) return;
  if (vv.width !== kbW) { kbW = vv.width; kbTurned = now; }
  if (now - kbTurned < 600) { kbMinH = vv.height; return; }   // turned: the new height may come a moment after the new width
  if (vv.height < kbMinH) kbMinH = vv.height;
  else if (vv.height - kbMinH > 150) kb.blur();
}

// Holding ⌫, Del, an arrow or a volume key repeats it, like a real keyboard. A tap is still one press.
const REPEAT = new Set(['backspace', 'delete', 'left', 'right', 'up', 'down', 'volup', 'voldown', 'pgup', 'pgdn']);
let rep = null, swallow = null;   // swallow: the button whose click (after a repeat) must not press the key once more
function stopRepeat() {
  if (!rep) return;
  clearTimeout(rep.timer); clearInterval(rep.every);
  if (rep.fired) { const b = swallow = rep.b; setTimeout(() => { if (swallow === b) swallow = null; }, 500); }
  rep = null;
}
document.addEventListener('pointerdown', e => {
  stopRepeat();
  // Any touch stops a gliding scroll. The canvas does it in touchstart, which comes after this and must know it glided.
  if (e.target !== cv || e.pointerType === 'mouse') stopMomentum();
  const b = e.target.closest ? e.target.closest('[data-k]') : null;
  if (!b || cutOff() || !REPEAT.has(b.dataset.k) || (e.pointerType === 'mouse' && e.button !== 0)) return;
  const r = rep = { b, fired: false, n: 0, timer: 0, every: 0 };
  r.timer = setTimeout(() => {
    if (rep !== r) return;
    // An armed Ctrl or Shift goes with every repeat, as on a real keyboard, not just with the first
    const name = [...new Set([...mods, ...b.dataset.k.split('+')])].join('+');
    r.fired = true; sendKey(name);
    r.every = setInterval(() => { if (rep !== r || ++r.n > 300) return stopRepeat(); sendKey(name); }, 70);
  }, 380);
}, { passive: true });
for (const t of ['pointerup', 'pointercancel']) document.addEventListener(t, stopRepeat, { passive: true });
addEventListener('blur', letGo);

// ------------------------------------------------------------ bars and sheets
const standalone = navigator.standalone === true || matchMedia('(display-mode: standalone)').matches ||
  matchMedia('(display-mode: fullscreen)').matches;
const canFullscreen = !!(document.fullscreenEnabled || document.webkitFullscreenEnabled);
const setIcon = (b, name) => b.querySelector('use').setAttribute('href', '#i-' + name);
const setLabel = (b, t) => { const s = b.querySelector('span'); if (s.textContent !== t) s.textContent = t; };
function setOn(b, on) { b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); }
function markSeg(box, key, value) {
  box.querySelectorAll('button').forEach(b => setOn(b, b.dataset[key] === String(value)));
  if (box.classList.contains('seg')) M.lens(box);
}
const LEVEL_NAMES = { low: 'Low', med: 'Med', high: 'High', max: 'Max' };
function updateBar() {
  setOn($('modeBtn'), mode === 'direct'); markSeg($('touchSeg'), 'touch', mode);
  setOn($('holdBtn'), held);
  setOn($('holdMidBtn'), heldMid);
  setOn($('lcBtn'), held); setOn($('mcBtn'), heldMid); setOn($('rcBtn'), heldRight);
  // Armed Ctrl/Alt/Shift/Win and a held button stay visible on the Keys button after its sheet closes
  const armed = [...mods].map(m => m[0].toUpperCase() + m.slice(1)).join('+');
  setLabel($('keysBtn'), armed || (held || heldMid ? 'Hold' : 'Keys'));
  $('keysBtn').classList.toggle('on', !!armed || held || heldMid);
  $('keysBtn').classList.toggle('kept', kept.size > 0);
  setIcon($('soundBtn'), wantSound ? 'sound' : 'mute');
  setOn($('soundBtn'), wantSound);
  $('soundBtn').hidden = meta.audio === false;
  const mons = $('monSeg');
  $('monField').hidden = meta.count < 2;
  if (mons.querySelectorAll('button').length !== meta.count) {   // the pill is a child too
    mons.textContent = '';
    for (let i = 0; i < meta.count; i++) {
      const b = document.createElement('button');
      b.dataset.mon = i; b.textContent = i + 1; b.setAttribute('aria-label', `Screen ${i + 1}`);
      mons.appendChild(b);
    }
  }
  markSeg(mons, 'mon', meta.mon);
  const q = meta.q || load('quality') || 'auto';
  markSeg($('qualSeg'), 'q', q);
  $('qualNote').textContent = q === 'auto' && LEVEL_NAMES[meta.lv] ? `· now ${LEVEL_NAMES[meta.lv]}` : '';
  markSeg($('fpsSeg'), 'fps', meta.fps || Number(load('fps')) || 60);
  markSeg($('ptrSeg'), 'ptr', ptrSpeed); markSeg($('scrSeg'), 'scr', scrollSpeed); markSeg($('dirSeg'), 'dir', scrollDir);
  $('lockBtn').setAttribute('aria-checked', lockView);
  M.show($('lockMark'), lockView, 'mid');
  root.classList.toggle('locked', lockView);   // a toast makes room for the mark
  markSeg($('themeSeg'), 'theme', root.classList.contains('light') ? 'light' : 'dark');
  $('stillBtn').setAttribute('aria-checked', root.classList.contains('still'));
  markSeg($('accentSeg'), 'accent', root.dataset.accent || 'blue');
  $('cursorBtn').setAttribute('aria-checked', !!curHidden);
  $('statsBtn').setAttribute('aria-checked', showStats);
  $('fsBtn').hidden = standalone;   // a home-screen app is already full screen
  const full = !!(document.fullscreenElement || document.webkitFullscreenElement);
  setIcon($('fsBtn'), full ? 'unfull' : 'full');
  setLabel($('fsBtn'), full ? 'Exit full screen' : 'Full screen');
}
const SHEETS = { keys: 'keysBtn', windows: 'keysBtn', own: 'keysBtn', send: 'sendBtn', more: 'moreBtn', help: 'moreBtn', install: 'moreBtn' };   // sheet -> the dock button lit while it's open
let sheet = '';   // the open one, '' for none. Ask this, not .hidden: a sheet that was closed may still be on its way out
const lenses = still => document.querySelectorAll('.seg').forEach(s => M.lens(s, still));
function markOpen() {
  for (const id of new Set(Object.values(SHEETS))) {
    const on = !!sheet && SHEETS[sheet] === id;
    $(id).classList.toggle('open', on); $(id).setAttribute('aria-expanded', on);
  }
  $('stripKeys').setAttribute('aria-expanded', sheet === 'keys');
  root.classList.toggle('sheeted', !!sheet); root.dataset.sheet = sheet;   // for what must keep clear of it
}
function showSheet(id) {   // '' closes the open one
  const old = sheet, was = old ? $(old) : null;
  if (id === old) return;
  const had = !!was && was.contains(document.activeElement);
  const from = s => $(typing ? 'stripKeys' : SHEETS[s]);   // the button it comes out of and goes back into
  if (id) { endGesture(); stopMomentum(); }
  sheet = id; markOpen();
  if (!id) M.close(was, from(old));
  else if (was) M.swap(was, $(id), root.classList.contains('rail'));
  else M.open($(id), from(id), M.T.panel);
  if (id) lenses(true);
  // A screen reader goes on in the sheet. Not while typing: the phone keyboard would close.
  if (id && !typing) $(id).focus({ preventScroll: true });
  else if (!id && had) $(SHEETS[old]).focus({ preventScroll: true });   // back to the button that opened it
  extras.sheet(id);
}
function closeSheets() { showSheet(''); }
// The focus ring is for a keyboard. After a touch the browser would leave one on the button that showSheet gives the focus to.
document.addEventListener('pointerdown', () => root.classList.add('bym'), { capture: true, passive: true });
document.addEventListener('keydown', e => { if (e.key === 'Tab' || String(e.key).startsWith('Arrow')) root.classList.remove('bym'); }, true);
function toggleSheet(id) { showSheet(sheet === id ? '' : id); }
function setDockHidden(v) { dockHidden = v; if (v) { closeSheets(); wakeShowBar(); } layout(); }

// Touch: a finger on the picture clicks right there, or the picture is a trackpad like the space around it
function setMode(m) { mode = m; store('mode', m); updateBar(); layout(); }
$('modeBtn').onclick = () => {
  setMode(mode === 'direct' ? 'pad' : 'direct'); M.pop($('modeBtn').querySelector('.ic'));
  notify(mode === 'direct' ? 'Touch the picture to click there' : 'The picture is a trackpad now');
};
$('touchSeg').onclick = e => { const b = e.target.closest('[data-touch]'); if (b && b.dataset.touch !== mode) setMode(b.dataset.touch); };
$('typeBtn').onclick = () => { closeSheets(); resetKb(); kb.focus({ preventScroll: true }); };
$('doneBtn').onclick = () => { closeSheets(); kb.blur(); };
$('keysBtn').onclick = () => toggleSheet('keys');
$('stripKeys').onclick = () => {
  // Sideways the phone keyboard leaves no room for the sheet. (With a real keyboard there is room, and typing goes on.)
  if (root.classList.contains('rail') && root.classList.contains('kbUp')) kb.blur();
  toggleSheet('keys');
};
$('moreBtn').onclick = () => toggleSheet('more');
$('helpBtn').onclick = () => toggleSheet('help');
$('hideBtn').onclick = () => setDockHidden(true);
document.querySelectorAll('[data-close]').forEach(b => b.onclick = closeSheets);
$('cursorBtn').onclick = () => { curHidden = curHidden ? null : { x: cur.x, y: cur.y }; updateBar(); placeCursor(); };
$('statsBtn').onclick = () => { showStats = !showStats; store('stats', showStats ? '1' : '0'); updateBar(); updateStatus(); };
let soundTried = -1e9;
$('soundBtn').onclick = () => {
  // Lit but silent (after a call or a reload): this tap is meant to bring the sound back, not to switch it off.
  // A second tap right after it does switch it off, whatever state the phone's sound is in.
  if (wantSound && !soundPlaying() && performance.now() - soundTried > 5000) { soundTried = performance.now(); return startAudio(); }
  soundTried = performance.now();
  wantSound = !wantSound; store('sound', wantSound ? '1' : '0');
  wantSound ? startAudio() : stopAudio();
  updateBar();
};
$('holdBtn').onclick = () => setHold('left', !held);
$('holdMidBtn').onclick = () => setHold('middle', !heldMid);
document.querySelectorAll('[data-click]').forEach(b => b.onclick = () => {   // at the pointer, wherever it is
  const which = b.dataset.click, button = which === 'double' ? 'left' : which;
  // Held: letting go of it is the rest of a click already. Another one on top would open a second menu.
  if (isDown(button)) return setHold(button, false);
  if (which === 'double') { commitClicks(); scrollOver(); const k = pointerMods(); for (let i = 0; i < 2; i++) send(ptr(k.length ? { t: 'click', b: 'left', mods: k } : { t: 'click', b: 'left' })); spendMods(k); }
  else send(ptr({ t: 'click', b: which }));
});
$('monSeg').onclick = e => { const b = e.target.closest('[data-mon]'); if (b) chooseMon(Number(b.dataset.mon)); };
function chooseMon(i) {
  const same = i === meta.mon && (wantMon === null || wantMon === i);
  wantMon = i; store('mon', String(i));   // every reconnect asks for this screen
  if (same) return;
  send({ t: 'monitor', i });   // the zoom is reset when the new screen's details arrive
}
$('qualSeg').onclick = e => {
  const b = e.target.closest('[data-q]');
  if (!b) return;
  store('quality', b.dataset.q); send({ t: 'quality', v: b.dataset.q });
  meta.q = b.dataset.q; updateBar();
};
$('fpsSeg').onclick = e => {
  const b = e.target.closest('[data-fps]');
  if (!b) return;
  const f = Number(b.dataset.fps);
  store('fps', String(f)); send({ t: 'fps', v: f });
  meta.fps = f; updateBar();
};
$('accentSeg').onclick = e => {
  const b = e.target.closest('[data-accent]');
  if (!b) return;
  setAccent(b.dataset.accent); store('accent', b.dataset.accent); updateBar(); M.pop(b);
};
$('themeSeg').onclick = e => {
  const b = e.target.closest('[data-theme]');
  if (b) { setTheme(b.dataset.theme === 'light'); store('theme', b.dataset.theme); updateBar(); }
};
$('stillBtn').onclick = () => { const on = !M.still; setStill(on); store('still', on ? '1' : '0'); updateBar(); };
$('lockBtn').onclick = () => setLockView(!lockView);
for (const [id, key, set] of [['ptrSeg', 'ptr', setPtrSpeed], ['scrSeg', 'scr', setScrollSpeed], ['dirSeg', 'dir', setScrollDir]])
  $(id).onclick = e => { const b = e.target.closest('button'); if (b) set(b.dataset[key]); };
$('logoutBtn').onclick = async () => {
  try {
    if (!(await fetch('logout', { method: 'POST' })).ok) throw new Error('refused');
    extras.signedOut(true);
    closeSheets();
    if (!$('view').hidden) showLogin('Signed out.');
  } catch (e) { notify('Cannot reach the PC', 'error'); }
};
$('fitBtn').onclick = $('fitView').onclick = () => { zoom = 1; panX = panY = 0; refresh(); closeSheets(); };
$('fsBtn').onclick = () => {
  const d = document, el = d.documentElement;
  if (!canFullscreen) return toggleSheet('install');   // iPhone: only a home-screen app can go full screen
  if (d.fullscreenElement || d.webkitFullscreenElement) (d.exitFullscreen || d.webkitExitFullscreen).call(d);
  else (el.requestFullscreen || el.webkitRequestFullscreen).call(el);
  closeSheets();
};
['fullscreenchange', 'webkitfullscreenchange'].forEach(t => document.addEventListener(t, () => { updateBar(); layout(); }));
// The ▴ button that brings a hidden dock back fades out after 5 s without a touch and returns with the next one.
// A touch elsewhere still reaches the PC as usual; a touch on the faded button's own spot only brings it back
// (nothing is clicked).
let showBarTimer = null, showBarWasFaded = false;
function wakeShowBar(e) {
  const sb = $('showBar');
  if (!dockHidden) return;
  const faded = !!e && sb.contains(e.target) && sb.classList.contains('faded');
  showBarWasFaded = faded || (!!e && e.type === 'mousedown' && showBarWasFaded);   // a tap's mousedown follows its touchstart
  sb.classList.remove('faded');
  clearTimeout(showBarTimer);
  showBarTimer = setTimeout(() => sb.classList.add('faded'), 5000);
}
document.addEventListener('touchstart', wakeShowBar, { capture: true, passive: true });
document.addEventListener('mousedown', wakeShowBar, { capture: true });
$('showBar').onclick = () => {
  if (showBarWasFaded) { showBarWasFaded = false; return; }   // that tap only woke it
  setDockHidden(false);
};
function pressKey(b) {
  if (swallow === b) { swallow = null; return; }   // this press already went out, repeated, while it was held
  sendKey(b.dataset.k);
}
document.querySelectorAll('[data-k]').forEach(b => b.onclick = () => pressKey(b));
document.querySelectorAll('[data-mod]').forEach(b => b.onclick = () => tapMod(b.dataset.mod));
// Keep the bars' and sheets' buttons from stealing focus from the hidden textarea, so the phone keyboard stays up.
document.querySelectorAll('.sheet, #dock, #strip, #showBar, #fitView').forEach(p => p.addEventListener('mousedown', e => {
  if (!e.target.closest('#typeBtn, #doneBtn, .guide, .pc-text, .shot, input, select, textarea')) e.preventDefault();
}));

boot();
