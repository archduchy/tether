// Runs static/app.js in Node, with everything a phone browser would give it faked: the page (built from index.html),
// a clock that only moves when told to, the PC at the other end of the sockets, the video decoder and the sound.
//
//   import { launch } from './harness.mjs';
//   const app = await launch();                 // signed in, connected, first picture shown
//   await app.run(1000);                        // one second passes
//   app.hide(); await app.freeze(60000); await app.show();   // the phone is locked for a minute
//   app.pc.up = false;                          // the PC is gone: sockets hang, nothing is answered
//   app.ws.recv({ t: 'capture', ok: false });   // a message from the PC
//   app.sent('ping')                            // what the page sent on the newest /ws, by type
//   app.get('held')                             // any variable of app.js, top-level let and const included
//   await app.press('#soundBtn');               // a finger tap on a button, with all its events
//   await app.touch('touchstart', [[100, 200]]) // fingers on the picture
//
// An exception in the page fails the next run()/press()/... with that exception.
// PR_STATIC=<folder> tests another copy of the page: PR_STATIC=../rebuild/static node --test "tests/*.test.mjs"
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { webcrypto } from 'node:crypto';
import { fileURLToPath } from 'node:url';

export const STATIC = process.env.PR_STATIC ? path.resolve(process.env.PR_STATIC)
  : path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'static');
const read = name => fs.readFileSync(path.join(STATIC, name), 'utf8');
const flush = () => new Promise(done => setImmediate(done));   // lets every promise that can go on, go on

// ------------------------------------------------------------ clock
class Clock {
  constructor(app) { this.app = app; this.now = 1000; this.wall = Date.UTC(2026, 11, 24, 12); this.timers = new Map(); this.id = 0; }
  add(fn, ms, extra) {
    const id = ++this.id;
    this.timers.set(id, { id, fn, due: this.now + Math.max(0, Number(ms) || 0), ...extra });
    return id;
  }
  drop(id) { this.timers.delete(id); }
  next(until) {
    let best = null;
    for (const t of this.timers.values())
      if (t.due <= until && !(t.frame && this.app.document.hidden) && (!best || t.due < best.due || (t.due === best.due && t.id < best.id))) best = t;
    return best;
  }
  async run(ms) {
    const until = this.now + ms;
    await flush();
    for (let t; (t = this.next(until));) {
      this.jump(Math.max(0, t.due - this.now));
      if (t.every !== undefined) t.due = this.now + Math.max(1, t.every); else this.timers.delete(t.id);
      this.app.guard(() => t.fn(this.now));
      await flush();
    }
    this.jump(until - this.now);
    this.app.raise();
  }
  jump(ms) { this.now += ms; this.wall += ms; }   // time passes and nothing runs, as in a page the phone has frozen
}

// ------------------------------------------------------------ events and elements
class Target {
  constructor() { this.listeners = []; }
  addEventListener(type, fn, opt) {
    const capture = opt === true || !!(opt && opt.capture), once = !!(opt && opt.once);
    if (!this.listeners.some(l => l.type === type && l.fn === fn && l.capture === capture)) this.listeners.push({ type, fn, capture, once });
  }
  removeEventListener(type, fn, opt) {
    const capture = opt === true || !!(opt && opt.capture);
    this.listeners = this.listeners.filter(l => !(l.type === type && l.fn === fn && l.capture === capture));
  }
  hear(e, capture) {   // capture: true, false, or undefined for both (the target itself)
    for (const l of [...this.listeners]) {
      if (l.type !== e.type || (capture !== undefined && l.capture !== capture)) continue;
      if (l.once) this.listeners = this.listeners.filter(x => x !== l);
      e.currentTarget = this;
      e.app.guard(() => (typeof l.fn === 'function' ? l.fn.call(this, e) : l.fn.handleEvent(e)));
      if (e.stopNow) return;
    }
    if (capture !== true && typeof this['on' + e.type] === 'function') { e.currentTarget = this; e.app.guard(() => this['on' + e.type].call(this, e)); }
  }
}
function makeEvent(app, type, props = {}) {
  return { type, app, bubbles: true, defaultPrevented: false, timeStamp: app.clock.now, isTrusted: true,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; },
    stopImmediatePropagation() { this.stopped = this.stopNow = true; }, ...props };
}
function dispatch(app, target, e) {
  e.target = target;
  const up = [];
  for (let n = target.parentNode; n; n = n.parentNode) up.push(n);
  if (target instanceof Element && up[up.length - 1] === app.document) up.push(app.window);
  if (target === app.document) up.push(app.window);
  for (const n of [...up].reverse()) { n.hear(e, true); if (e.stopped) return e; }
  target.hear(e);
  if (e.bubbles) for (const n of up) { if (e.stopped) break; n.hear(e, false); }
  return e;
}

const camel = s => s.replace(/-([a-z])/g, (_, c) => c.toUpperCase());
const kebab = s => s.replace(/[A-Z]/g, c => '-' + c.toLowerCase());
function makeStyle() {
  const v = {};
  return new Proxy({
    setProperty: (k, x) => { v[k] = String(x); }, removeProperty: k => { delete v[k]; }, getPropertyValue: k => v[k] ?? '',
  }, {
    get: (t, k) => (k in t ? t[k] : typeof k === 'string' ? v[kebab(k)] ?? '' : undefined),
    set: (t, k, x) => { v[kebab(k)] = String(x); return true; },
  });
}
class Element extends Target {
  constructor(app, tag) {
    super();
    this.app = app; this.localName = tag.toLowerCase(); this.tagName = this.nodeName = tag.toUpperCase(); this.nodeType = 1;
    this.attrs = new Map(); this.childNodes = []; this.parentNode = null; this.style = makeStyle(); this.scrollTop = 0; this.scrollLeft = 0;
    this.dataset = new Proxy({}, {
      get: (_, k) => (typeof k === 'string' ? this.attrs.get('data-' + kebab(k)) : undefined),
      set: (_, k, v) => { this.attrs.set('data-' + kebab(k), String(v)); return true; },
      has: (_, k) => this.attrs.has('data-' + kebab(k)),
      deleteProperty: (_, k) => { this.attrs.delete('data-' + kebab(k)); return true; },
    });
    const list = () => (this.attrs.get('class') || '').split(/\s+/).filter(Boolean);
    const put = a => this.attrs.set('class', a.join(' '));
    this.classList = {
      contains: c => list().includes(c),
      add: (...cs) => put([...new Set([...list(), ...cs])]),
      remove: (...cs) => put(list().filter(c => !cs.includes(c))),
      toggle: (c, on = !list().includes(c)) => { put(on ? [...new Set([...list(), c])] : list().filter(x => x !== c)); return !!on; },
    };
    if (/^(input|textarea|select)$/.test(this.localName)) { this.value = ''; this.selectionStart = this.selectionEnd = 0; }
    if (tag === 'canvas') { this.width = 300; this.height = 150; }
    if (tag === 'video' || tag === 'audio') Object.assign(this, { paused: true, error: null, currentTime: 0, plays: 0, loads: 0 });
  }
  get id() { return this.attrs.get('id') || ''; } set id(v) { this.attrs.set('id', v); }
  get className() { return this.attrs.get('class') || ''; } set className(v) { this.attrs.set('class', v); }
  get hidden() { return this.attrs.has('hidden'); } set hidden(v) { v ? this.attrs.set('hidden', '') : this.attrs.delete('hidden'); }
  get disabled() { return this.attrs.has('disabled'); } set disabled(v) { v ? this.attrs.set('disabled', '') : this.attrs.delete('disabled'); }
  getAttribute(k) { return this.attrs.has(k) ? this.attrs.get(k) : null; }
  setAttribute(k, v) { this.attrs.set(k, String(v)); }
  removeAttribute(k) { this.attrs.delete(k); }
  hasAttribute(k) { return this.attrs.has(k); }
  toggleAttribute(k, on = !this.attrs.has(k)) { on ? this.attrs.set(k, '') : this.attrs.delete(k); return on; }
  get children() { return this.childNodes.filter(n => n instanceof Element); }
  get firstChild() { return this.childNodes[0] || null; }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children.at(-1) || null; }
  get parentElement() { return this.parentNode instanceof Element ? this.parentNode : null; }
  get isConnected() { for (let n = this; n; n = n.parentNode) if (n === this.app.document) return true; return false; }
  insertBefore(n, ref) {
    if (typeof n === 'string') n = { text: n };
    if (n.fragment) { for (const c of [...n.childNodes]) this.insertBefore(c, ref); n.childNodes = []; return n; }
    if (n.remove) n.remove();
    const i = ref ? this.childNodes.indexOf(ref) : -1;
    i < 0 ? this.childNodes.push(n) : this.childNodes.splice(i, 0, n);
    n.parentNode = this;
    return n;
  }
  appendChild(n) { return this.insertBefore(n, null); }
  append(...ns) { ns.forEach(n => this.appendChild(n)); }
  prepend(...ns) { const f = this.firstChild; ns.forEach(n => this.insertBefore(n, f)); }
  replaceChildren(...ns) { this.textContent = ''; this.append(...ns); }
  removeChild(n) { n.remove(); return n; }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter(n => n !== this); this.parentNode = null; }
  get textContent() { return this.childNodes.map(n => (n instanceof Element ? n.textContent : n.text)).join(''); }
  set textContent(v) { for (const n of this.childNodes) n.parentNode = null; this.childNodes = v === '' || v == null ? [] : [{ text: String(v), parentNode: this }]; }
  set innerHTML(v) { throw new Error('innerHTML is not allowed on this page'); }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  matches(sel) { return parseSelector(sel).some(s => matchComplex(this, s)); }
  closest(sel) { const p = parseSelector(sel); for (let n = this; n instanceof Element; n = n.parentNode) if (p.some(s => matchComplex(n, s))) return n; return null; }
  querySelectorAll(sel) { const p = parseSelector(sel); return [...walk(this)].filter(n => p.some(s => matchComplex(n, s))); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  get shown() { for (let n = this; n instanceof Element; n = n.parentNode) if (n.hidden) return false; return true; }
  get offsetHeight() { return Math.round(this.getBoundingClientRect().height); }
  get offsetWidth() { return Math.round(this.getBoundingClientRect().width); }
  get clientHeight() { return this.offsetHeight; }
  get clientWidth() { return this.offsetWidth; }
  getBoundingClientRect() {
    const r = this.shown ? this.app.rectOf(this) : { x: 0, y: 0, w: 0, h: 0 };
    return { x: r.x, y: r.y, left: r.x, top: r.y, width: r.w, height: r.h, right: r.x + r.w, bottom: r.y + r.h };
  }
  focus() {
    const d = this.app.document, was = d.activeElement;
    if (was === this) return;
    if (was && was !== d.body) was.blur();
    d.activeElement = this;
    dispatch(this.app, this, makeEvent(this.app, 'focus', { bubbles: false }));
    dispatch(this.app, this, makeEvent(this.app, 'focusin'));
  }
  blur() {
    const d = this.app.document;
    if (d.activeElement !== this) return;
    d.activeElement = d.body;
    dispatch(this.app, this, makeEvent(this.app, 'blur', { bubbles: false }));
    dispatch(this.app, this, makeEvent(this.app, 'focusout'));
  }
  click() { dispatch(this.app, this, makeEvent(this.app, 'click', { button: 0 })); }
  dispatchEvent(e) { dispatch(this.app, this, Object.assign(e, { app: this.app })); return !e.defaultPrevented; }
  select() { this.setSelectionRange(0, this.value.length); }
  setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }
  setPointerCapture(id) { this.captured = id; }
  releasePointerCapture() { this.captured = null; }
  hasPointerCapture(id) { return this.captured === id; }
  scrollIntoView() {} scrollTo() {}
  animate() { return { finished: Promise.resolve(), cancel() {}, finish() {}, play() {}, pause() {}, addEventListener() {} }; }
  getAnimations() { return []; }
  getContext() { return this.context || (this.context = makeCanvasContext(this.app)); }
  // <video>
  play() {
    this.plays++;
    if (this.error) return Promise.reject(new DOMExceptionLike('NotSupportedError'));
    if (!this.app.pc.up && !this.loaded) { this.error = { code: 4 }; return Promise.reject(new DOMExceptionLike('NotSupportedError')); }
    this.loaded = true; this.paused = false; return Promise.resolve();
  }
  pause() { this.paused = true; }
  load() { this.loads++; this.error = null; this.paused = true; }
}
class DOMExceptionLike extends Error { constructor(name, message) { super(message || name); this.name = name; } }

function* walk(n) { for (const c of n.childNodes) if (c instanceof Element) { yield c; yield* walk(c); } }
const selCache = new Map();
function parseSelector(sel) {   // tag #id .class [attr="v"] :not(...) with descendant and child combinators
  if (selCache.has(sel)) return selCache.get(sel);
  const out = [];
  let parts = [], i = 0, child = false;
  const s = sel.trim();
  while (i < s.length) {
    const gap = /^\s*([,>]?)\s*/.exec(s.slice(i));
    if (gap[0]) { i += gap[0].length; if (gap[1] === ',') { out.push(parts); parts = []; } child = gap[1] === '>'; if (i >= s.length) break; }
    const part = { child, tests: [] };
    child = false;
    for (let m; i < s.length && !/[\s,>]/.test(s[i]); i += m[0].length) {
      const r = s.slice(i);
      if ((m = /^\*/.exec(r))) continue;
      if ((m = /^[a-zA-Z][\w-]*/.exec(r))) { const t = m[0].toLowerCase(); part.tests.push(n => n.localName === t); }
      else if ((m = /^#([\w-]+)/.exec(r))) { const v = m[1]; part.tests.push(n => n.id === v); }
      else if ((m = /^\.([\w-]+)/.exec(r))) { const v = m[1]; part.tests.push(n => n.classList.contains(v)); }
      else if ((m = /^\[([\w-]+)(?:([~^$*|]?)=(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\]/.exec(r))) {
        const [, k, op, a, b, c] = m, v = a ?? b ?? c;
        part.tests.push(n => {
          const x = n.getAttribute(k);
          if (x === null || v === undefined) return x !== null;
          return op === '^' ? x.startsWith(v) : op === '$' ? x.endsWith(v) : op === '*' ? x.includes(v) : op === '~' ? x.split(/\s+/).includes(v) : x === v;
        });
      } else if ((m = /^:not\(([^)]*)\)/.exec(r))) { const p = parseSelector(m[1]); part.tests.push(n => !p.some(q => matchComplex(n, q))); }
      else throw new Error(`harness: selector not supported: ${sel}`);
    }
    parts.push(part);
  }
  out.push(parts);
  selCache.set(sel, out);
  return out;
}
function matchComplex(n, parts, i = parts.length - 1) {
  if (!(n instanceof Element) || !parts[i].tests.every(t => t(n))) return false;
  if (i === 0) return true;
  if (parts[i].child) return matchComplex(n.parentNode, parts, i - 1);
  for (let p = n.parentNode; p instanceof Element; p = p.parentNode) if (matchComplex(p, parts, i - 1)) return true;
  return false;
}
const VOID = new Set(['meta', 'link', 'input', 'br', 'img', 'hr', 'source']);
const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', nbsp: ' ', '#39': "'" };
const decode = s => s.replace(/&(#?\w+);/g, (m, e) => ENTITIES[e] ?? m);
function buildPage(app, html) {
  const doc = app.document;
  let at = doc;
  for (const m of html.matchAll(/<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([\w-]+)\s*>|<([\w-]+)((?:\s+[\w:-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)\s*(\/?)>|[^<]+/gi)) {
    const [all, close, open, attrs, self] = m;
    if (close) { while (at !== doc && at.localName !== close.toLowerCase()) at = at.parentNode; if (at !== doc) at = at.parentNode; }
    else if (open) {
      const el = new Element(app, open);
      for (const a of attrs.matchAll(/([\w:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) el.attrs.set(a[1], decode(a[2] ?? a[3] ?? a[4] ?? ''));
      if ('value' in el && el.attrs.has('value')) el.value = el.attrs.get('value');
      el.parentNode = at; at.childNodes.push(el);
      if (!self && !VOID.has(open.toLowerCase())) at = el;
    } else if (!all.startsWith('<') && all.trim() && at !== doc) at.childNodes.push({ text: decode(all), parentNode: at });
  }
}
function makeCanvasContext(app) {   // app.drawn: every picture put on the canvas
  return new Proxy({}, {
    get(t, k) {
      if (k in t || typeof k !== 'string') return t[k];
      if (k === 'drawImage') return (img, ...at) => { if (app.video.drawFails && app.video.drawFails(img)) throw new DOMExceptionLike('InvalidStateError'); app.drawn.push({ img, at }); };
      if (k === 'getImageData') return (x, y, w, h) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h });
      return () => {};
    },
    set(t, k, v) { t[k] = v; return true; },
  });
}

// ------------------------------------------------------------ pictures from the PC
// kind: 0 JPEG, 1 H.264 key frame, 2 H.264 delta. rect: the part of the screen, as fractions.
export function picture(kind = 0, rect = [0, 0, 1, 1], bytes = 100) {
  const b = new ArrayBuffer(9 + bytes), v = new DataView(b);
  v.setUint8(0, kind);
  rect.forEach((x, i) => v.setUint16(1 + i * 2, Math.round(x * 65535)));
  return b;
}
export const VCONF = { t: 'vconf', codec: 'avc1.640033', desc: 'AWQAM/8=' };

// ------------------------------------------------------------ the page
// Options: signedIn (true), connect (true: wait for the first picture), h264 (true), https (true), storage ({key: value},
// 'blocked' or 'full'), hash ('#k=...'), standalone (true), wakeLock (true), width/height (390x844), pc (settings for app.pc),
// routes ({'login': body | {status, body} | async (request) => ...}), html, src, before (app => called before app.js runs).
export async function launch(opt = {}) {
  const app = {
    errors: [], warnings: [], sockets: [], decoders: [], bitmaps: [], drawn: [], requests: [], contexts: [], locks: [], asked: 0,
    guard(fn) { try { const r = fn(); if (r && typeof r.then === 'function') r.then(null, e => app.errors.push(e)); return r; } catch (e) { app.errors.push(e); } },
    raise() { if (app.errors.length) throw app.errors.shift(); },
  };
  const clock = app.clock = new Clock(app);

  // The PC. up: reachable. auto: it sends its details and a picture by itself, like the real one. knows: which of the
  // newer messages it understands (set to [] for the old server). meta: extra or changed fields of "meta".
  const pc = app.pc = { up: true, latency: 4, auto: true, pong: true, knows: ['mon', 'pause'], meta: {}, ...opt.pc };
  app.video = { supported: opt.h264 !== false, mode: 'ok', errorName: 'EncodingError', configureFails: false, drawFails: null };
  app.jpeg = { delay: 1 };
  app.audio = { needsTap: false, suspendDelay: 1, resumeDelay: 1 };

  // ---- document and window
  const document = app.document = new Target();
  Object.assign(document, { nodeType: 9, childNodes: [], parentNode: null, hidden: false, visibilityState: 'visible', readyState: 'complete',
    fullscreenEnabled: false, fullscreenElement: null, app });
  document.createElement = tag => new Element(app, tag);
  document.createElementNS = (ns, tag) => new Element(app, tag);
  document.createTextNode = text => ({ text: String(text), parentNode: null });
  document.createDocumentFragment = () => { const f = new Element(app, 'fragment'); f.fragment = true; return f; };
  document.querySelectorAll = sel => Element.prototype.querySelectorAll.call(document, sel);
  document.querySelector = sel => document.querySelectorAll(sel)[0] || null;
  document.getElementById = id => { for (const n of walk(document)) if (n.id === id) return n; return null; };
  document.contains = n => Element.prototype.contains.call(document, n);
  document.hasFocus = () => !document.hidden;
  document.execCommand = () => false;
  buildPage(app, opt.html || read('index.html'));
  document.documentElement = document.querySelector('html');
  document.head = document.querySelector('head');
  document.body = document.activeElement = document.querySelector('body');

  const win = new Target();
  // Where things are. The bars have the size app.css gives them; the stage is what they leave (layout() says how much).
  app.sizes = { dock: 57, rail: 64, strip: 50, clicks: 50 };
  app.rects = {};   // id -> {x, y, w, h}, to put something somewhere else
  app.rectOf = el => {
    if (app.rects[el.id]) return app.rects[el.id];
    const W = g.innerWidth, H = g.innerHeight, px = k => parseFloat(document.documentElement.style.getPropertyValue(k)) || 0;
    const rail = document.documentElement.classList.contains('rail');
    if (el.id === 'stage' || el.id === 'cv') return { x: 0, y: 0, w: W - px('--right'), h: H - px('--bottom') };
    if (el.id === 'dock') return rail ? { x: W - app.sizes.rail, y: 0, w: app.sizes.rail, h: H } : { x: 0, y: H - app.sizes.dock, w: W, h: app.sizes.dock };
    if (el.id === 'strip') return { x: 0, y: H - px('--kb') - app.sizes.strip, w: W, h: app.sizes.strip };
    if (el.id === 'clicks') return { x: 0, y: H - px('--cb') - app.sizes.clicks, w: W, h: app.sizes.clicks };
    return { x: 0, y: 0, w: 100, h: 44 };
  };

  // ---- storage
  const kept = app.storage = new Map(typeof opt.storage === 'object' ? Object.entries(opt.storage).map(([k, v]) => [k, String(v)]) : []);
  const blocked = opt.storage === 'blocked';
  const localStorage = {
    getItem: k => { if (blocked) throw new DOMExceptionLike('SecurityError'); return kept.has(k) ? kept.get(k) : null; },
    setItem: (k, v) => { if (blocked) throw new DOMExceptionLike('SecurityError'); if (opt.storage === 'full' || app.storageFull) throw new DOMExceptionLike('QuotaExceededError'); kept.set(k, String(v)); },
    removeItem: k => kept.delete(k),
  };

  // ---- sockets
  class WebSocket {
    constructor(url) {
      Object.assign(this, { url, path: url.replace(/^\w+:\/\/[^/]*/, ''), readyState: 0, sent: [], binaryType: 'blob', madeAt: clock.now,
        onopen: null, onmessage: null, onclose: null, onerror: null, bufferedAmount: 0 });
      app.sockets.push(this);
      clock.add(() => { if (pc.up && this.readyState === 0) this.open(); }, pc.latency);
    }
    get params() { return Object.fromEntries(new URL(this.url).searchParams); }
    open() {
      if (this.readyState !== 0) return;
      this.readyState = 1; this.openedAt = clock.now;
      app.guard(() => this.onopen && this.onopen({}));
      if (!pc.auto) return;
      if (this.path.startsWith('/audio')) return this.recv({ t: 'audio', rate: 48000, ch: 2 });
      this.pcMon = pc.knows.includes('mon') && Number(this.params.mon) < (pc.meta.count ?? 1) ? Number(this.params.mon) : 0;
      this.pcCodec = 'jpeg';
    }
    // the PC sends: an object as JSON, a string or a buffer as it is
    recv(m) {
      if (this.readyState !== 1) return;
      const data = m instanceof ArrayBuffer || ArrayBuffer.isView(m) || typeof m === 'string' ? m : JSON.stringify(m);
      app.guard(() => this.onmessage && this.onmessage({ data }));
    }
    end(code = 1006) {   // the connection ends and the browser says so
      if (this.readyState === 3) return;
      this.readyState = 3;
      app.guard(() => this.onclose && this.onclose({ code, reason: '', wasClean: code !== 1006 }));
    }
    send(data) {
      if (this.readyState === 0) throw new DOMExceptionLike('InvalidStateError', 'still connecting');
      if (this.readyState !== 1) return;
      const m = JSON.parse(data);
      m.at = clock.now;
      this.sent.push(m);
      if (pc.up && this.path.startsWith('/ws')) clock.add(() => { if (pc.up) this.answer(m); }, pc.latency);
    }
    answer(m) {
      if (m.t === 'ping' && pc.pong) this.recv({ t: 'pong', n: m.n });
      if (!pc.auto) return;
      if (m.t === 'codec') this.pcCodec = m.v;
      if (m.t === 'monitor') this.pcMon = m.i;
      if (m.t === 'pause' && pc.knows.includes('pause')) this.paused = m.on;
      if (['codec', 'monitor', 'keyframe'].includes(m.t) || (m.t === 'pause' && pc.knows.includes('pause') && !m.on)) this.show();
    }
    meta(more) {
      return { t: 'meta', mon: this.pcMon || 0, count: 1, w: 1920, h: 1080, q: 'auto', lv: 'high', fps: 60, audio: true, codec: this.pcCodec, ro: false, ...pc.meta, ...more };
    }
    show(kind = 1, rect) {   // the PC sends a picture in this connection's codec (kind 1: key frame, 2: delta)
      if (this.paused) return;
      const meta = JSON.stringify(this.meta());
      if (meta !== this.lastMeta) { this.lastMeta = meta; this.recv(meta); }
      if (this.pcCodec !== 'h264') return this.recv(picture(0, rect));
      if (kind === 1) this.recv(VCONF);
      this.recv(picture(kind, rect));
    }
    close() {
      if (this.readyState >= 2) return;
      this.readyState = 2; this.closedByPage = clock.now;
      clock.add(() => this.end(1005), pc.up ? pc.latency : 30000);   // a dead connection takes its time to close
    }
  }
  Object.assign(WebSocket, { CONNECTING: 0, OPEN: 1, CLOSING: 2, CLOSED: 3 });

  // ---- video. mode: ok; mute (takes frames, shows nothing); hang (never takes any); error (fails each frame)
  class VideoFrame { constructor(ts) { Object.assign(this, { timestamp: ts, displayWidth: 1920, displayHeight: 1080, closed: false }); } close() { this.closed = true; } }
  class EncodedVideoChunk { constructor(o) { Object.assign(this, o); } }
  class VideoDecoder extends Target {
    constructor({ output, error }) { super(); Object.assign(this, { output, error, state: 'unconfigured', decodeQueueSize: 0, chunks: 0, app }); app.decoders.push(this); }
    static async isConfigSupported(c) { return { supported: app.video.supported, config: c }; }
    configure(c) { if (app.video.configureFails) throw new DOMExceptionLike('NotSupportedError'); this.config = c; this.state = 'configured'; }
    decode(chunk) {
      if (this.state !== 'configured') throw new DOMExceptionLike('InvalidStateError');
      this.chunks++; this.decodeQueueSize++;
      const mode = app.video.mode;
      if (mode === 'hang') return;
      clock.add(() => {
        if (this.state !== 'configured') return;
        if (mode === 'error') return this.fail(app.video.errorName);
        this.decodeQueueSize--;
        this.hear(makeEvent(app, 'dequeue'));
        if (mode === 'ok') this.out(chunk.timestamp);
      }, 2);
    }
    out(ts) { if (this.state === 'configured') app.guard(() => this.output(new VideoFrame(ts))); }
    fail(name) { this.state = 'closed'; app.guard(() => this.error(new DOMExceptionLike(name))); }
    reset() { this.decodeQueueSize = 0; this.state = 'unconfigured'; }
    async flush() {}
    close() { if (this.state === 'closed') throw new DOMExceptionLike('InvalidStateError'); this.state = 'closed'; this.decodeQueueSize = 0; }
  }

  // ---- sound. Its clock runs only while it does. app.audio.needsTap: resume() only works during a tap, as on an iPhone.
  class AudioContext {
    constructor() { Object.assign(this, { state: 'suspended', base: 0, since: clock.now, destination: {}, sources: [], onstatechange: null, calls: [] }); app.contexts.push(this); }
    get currentTime() { return this.base + (this.state === 'running' ? (clock.now - this.since) / 1000 : 0); }
    become(state) {
      if (this.state === state) return;
      this.base = this.currentTime; this.since = clock.now; this.state = state;
      app.guard(() => this.onstatechange && this.onstatechange({}));
    }
    resume() {
      this.calls.push('resume');
      if (app.audio.interrupted) return Promise.reject(new DOMExceptionLike('InvalidStateError'));
      if (app.audio.needsTap && !app.tapping) return new Promise(() => {});
      return new Promise(done => clock.add(() => { this.become('running'); done(); }, app.audio.resumeDelay));
    }
    suspend() { this.calls.push('suspend'); return new Promise(done => clock.add(() => { this.become('suspended'); done(); }, app.audio.suspendDelay)); }
    createBuffer(ch, n, rate) { const d = Array.from({ length: ch }, () => new Float32Array(n)); return { duration: n / rate, length: n, getChannelData: c => d[c] }; }
    createBufferSource() {
      const ctx = this, src = { playbackRate: { value: 1 }, buffer: null, onended: null, stopped: false, connect() {},
        start(at) { src.at = at; src.end = at + src.buffer.duration / src.playbackRate.value; ctx.sources.push(src); clock.add(() => src.onended && src.onended({}), (src.end - ctx.currentTime) * 1000); },
        stop() { src.stopped = true; } };
      return src;
    }
    createGain() { return { gain: { value: 1, setValueAtTime() {}, linearRampToValueAtTime() {} }, connect() {}, disconnect() {} }; }
  }

  // ---- fetch. A route is a body, {status, body}, or a function of the request that returns either.
  app.routes = { 'api/check': { ok: opt.signedIn !== false, digits: 0, ro: false }, login: { ok: true }, logout: { ok: true }, ...opt.routes };
  async function fetchFake(url, init = {}) {
    const name = String(url).replace(/^\//, ''), req = { url: name, method: init.method || 'GET', headers: init.headers || {}, body: init.body, at: clock.now };
    try { req.json = JSON.parse(init.body); } catch (e) { if (!(e instanceof SyntaxError)) throw e; }
    app.requests.push(req);
    await new Promise(done => clock.add(done, pc.latency));
    if (!pc.up) throw new TypeError('Load failed');
    let r = app.routes[name];
    if (typeof r === 'function') r = await r(req);
    if (r === undefined) r = { status: 404, body: { error: 'not found' } };
    if (!(r && typeof r.status === 'number')) r = { status: 200, body: r };
    return { ok: r.status >= 200 && r.status < 300, status: r.status, headers: new Map(Object.entries(r.headers || {})),
      json: async () => { if (r.body === undefined || typeof r.body === 'string') return JSON.parse(r.body); return r.body; },
      text: async () => (typeof r.body === 'string' ? r.body : JSON.stringify(r.body)), blob: async () => r.body, arrayBuffer: async () => r.body };
  }

  // ---- navigator
  const navigator = app.navigator = {
    userAgent: opt.userAgent || 'Mozilla/5.0 (iPhone; CPU iPhone OS 26_0 like Mac OS X) AppleWebKit/605.1.15', standalone: opt.standalone !== false,
    maxTouchPoints: 5, onLine: true, language: 'en-US', audioSession: { type: 'auto' }, clipboard: { writeText: async t => { app.copied = t; }, readText: async () => app.copied || '' },
  };
  if (opt.wakeLock !== false) navigator.wakeLock = {
    request: async () => {
      app.asked++;
      if (document.hidden) throw new DOMExceptionLike('NotAllowedError');
      const l = Object.assign(new Target(), { released: false, async release() { if (l.released) return; l.released = true; l.hear(makeEvent(app, 'release')); } });
      app.locks.push(l);
      return l;
    },
  };
  app.awake = () => app.locks.some(l => !l.released) || document.querySelectorAll('video').some(v => !v.paused);

  // ---- the global object
  const media = [];
  const mediaMatches = q => {
    const land = g.innerWidth > g.innerHeight, m = /max-height:\s*(\d+)px/.exec(q), w = /max-width:\s*(\d+)px/.exec(q);
    if (/display-mode/.test(q)) return opt.standalone !== false && /standalone/.test(q);
    if (/prefers-/.test(q)) return !!(app.prefers || {})[q.replace(/[()\s]/g, '')];
    return (!/landscape/.test(q) || land) && (!/portrait/.test(q) || !land) && (!m || g.innerHeight <= +m[1]) && (!w || g.innerWidth <= +w[1]);
  };
  const viewport = Object.assign(new Target(), { width: opt.width || 390, height: opt.height || 844, offsetTop: 0, offsetLeft: 0, scale: 1 });
  const https = opt.https !== false;
  const g = {
    document, navigator, localStorage, WebSocket, AudioContext, fetch: fetchFake, visualViewport: viewport,
    innerWidth: opt.width || 390, innerHeight: opt.height || 844, devicePixelRatio: 3, isSecureContext: https,
    location: { protocol: https ? 'https:' : 'http:', host: 'pc.test:8765', hostname: 'pc.test', pathname: '/', search: '', hash: opt.hash || '', reload() { app.reloaded = true; } },
    history: { state: null, replaceState: (s, t, url) => { g.location.hash = /#/.test(url) ? url.replace(/^[^#]*/, '') : ''; }, pushState() {}, back() {} },
    console: { log() {}, info() {}, debug() {}, warn: (...a) => app.warnings.push(a), error: (...a) => app.errors.push(new Error('console.error: ' + a.join(' '))) },
    performance: { now: () => clock.now },
    setTimeout: (fn, ms, ...a) => clock.add(() => fn(...a), ms), clearTimeout: id => clock.drop(id),
    setInterval: (fn, ms, ...a) => clock.add(() => fn(...a), ms, { every: ms }), clearInterval: id => clock.drop(id),
    requestAnimationFrame: fn => clock.add(t => fn(t), 16, { frame: true }), cancelAnimationFrame: id => clock.drop(id),
    queueMicrotask, matchMedia: q => { const m = Object.assign(new Target(), { media: q, q }); Object.defineProperty(m, 'matches', { get: () => mediaMatches(q) }); media.push(m); return m; },
    getComputedStyle: el => el.style, crypto: { getRandomValues: a => { webcrypto.getRandomValues(new Uint8Array(a.buffer, a.byteOffset, a.byteLength)); return a; } },
    atob, btoa, Blob: class { constructor(parts, o) { Object.assign(this, { parts, type: (o || {}).type }); } }, TextEncoder, TextDecoder, URLSearchParams, AbortController,
    URL: Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL() {} }),
    createImageBitmap: () => new Promise((done, fail) => {
      const b = { width: 1920, height: 1080, closed: false, close() { b.closed = true; }, n: app.bitmaps.length };
      app.bitmaps.push(b);
      if (app.jpeg.fails) return fail(new DOMExceptionLike('InvalidStateError'));
      clock.add(() => done(b), typeof app.jpeg.delay === 'function' ? app.jpeg.delay(b.n) : app.jpeg.delay);
    }),
    ResizeObserver: class { constructor(fn) { this.fn = fn; } observe() {} unobserve() {} disconnect() {} },
    addEventListener: (...a) => win.addEventListener(...a), removeEventListener: (...a) => win.removeEventListener(...a), focus() {}, blur() {},
    XMLHttpRequest: opt.XMLHttpRequest,
    __wall: () => clock.wall,
  };
  if (https && opt.h264 !== null) Object.assign(g, { VideoDecoder, EncodedVideoChunk, VideoFrame });   // browsers offer these on HTTPS only
  g.window = g.self = g;
  app.window = win; app.globals = g;
  Object.assign(app, { VideoFrame });
  const context = vm.createContext(g);
  vm.runInContext('{ const D = Date, wall = __wall; globalThis.Date = class extends D { constructor(...a) { if (a.length) super(...a); else super(wall()); } static now() { return wall(); } }; }', context);

  // ---- what tests use
  app.get = code => vm.runInContext(code, context);
  app.$ = sel => (typeof sel !== 'string' ? sel : document.querySelector(sel));
  app.run = ms => clock.run(ms);
  app.fire = async (target, type, props) => {   // any event, on an element, 'window' or 'document'
    const t = target === 'window' ? win : target === 'document' ? document : app.$(target);
    if (!t) throw new Error(`harness: no such element: ${target}`);
    const e = dispatch(app, t, makeEvent(app, type, props));
    await flush(); app.raise();
    return e;
  };
  app.tapped = async fn => { app.tapping = true; try { await fn(); } finally { app.tapping = false; } };   // counts as the user's own act
  app.press = async (sel, hold = 60) => {   // a finger taps a button
    const el = app.$(sel), r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    const p = { pointerId: 1, pointerType: 'touch', button: 0, buttons: 1, clientX: x, clientY: y, isPrimary: true }, t = { identifier: 1, clientX: x, clientY: y, target: el };
    await app.fire(el, 'pointerdown', p);
    const down = await app.fire(el, 'touchstart', { touches: [t], targetTouches: [t], changedTouches: [t] });
    await app.run(hold);
    await app.fire(el, 'pointerup', { ...p, buttons: 0 });
    let up;
    await app.tapped(async () => {
      up = await app.fire(el, 'touchend', { touches: [], targetTouches: [], changedTouches: [t] });
      if (down.defaultPrevented || up.defaultPrevented) return;
      const md = await app.fire(el, 'mousedown', { button: 0, clientX: x, clientY: y });
      const f = el.closest('button, input, textarea, a');
      if (!md.defaultPrevented) { if (f) f.focus(); else if (document.activeElement !== document.body) document.activeElement.blur(); }
      await app.fire(el, 'mouseup', { button: 0, clientX: x, clientY: y });
      if (!el.disabled) await app.fire(el, 'click', { button: 0, clientX: x, clientY: y });
    });
  };
  // Fingers on the picture (or another element): the ones that are down after this event, as [x, y] pairs. For touchend
  // that is what is left, usually []. Fingers are numbered by their place in the list.
  let fingers = [];
  app.touch = async (type, points = [], sel = '#cv') => {
    const el = app.$(sel), now = points.map(([x, y], i) => ({ identifier: i, clientX: x, clientY: y, pageX: x, pageY: y, target: el }));
    const changed = type === 'touchmove' ? now : type === 'touchstart' ? now.slice(fingers.length) : fingers.slice(now.length);
    fingers = now;
    const go = () => app.fire(el, type, { touches: now, targetTouches: now, changedTouches: changed });
    if (type !== 'touchend') return go();
    let e;
    await app.tapped(async () => { e = await go(); });
    return e;
  };
  app.tap = async (x, y, hold = 60) => { await app.touch('touchstart', [[x, y]]); await app.run(hold); await app.touch('touchend'); };
  app.type = async (sel, value) => { const el = app.$(sel); el.value = value; await app.fire(el, 'input', { data: value }); };
  app.hide = () => { document.hidden = true; document.visibilityState = 'hidden'; for (const l of app.locks) l.release(); return app.fire('document', 'visibilitychange'); };
  app.show = () => { document.hidden = false; document.visibilityState = 'visible'; return app.fire('document', 'visibilitychange'); };
  app.freeze = async ms => { clock.jump(ms); };   // the phone stops the page: time passes, nothing in it runs
  app.turn = async (w, h) => {
    const was = media.map(m => m.matches);
    Object.assign(g, { innerWidth: w, innerHeight: h }); Object.assign(viewport, { width: w, height: h });
    media.forEach((m, i) => { if (m.matches !== was[i]) m.hear(makeEvent(app, 'change', { matches: m.matches })); });
    viewport.hear(makeEvent(app, 'resize')); win.hear(makeEvent(app, 'resize'));
    await flush(); app.raise();
  };
  const of = p => app.sockets.filter(s => s.path.startsWith(p));
  app.all = of;   // every socket made for '/ws' or '/audio', oldest first
  Object.defineProperties(app, {
    ws: { get: () => of('/ws').at(-1) }, aws: { get: () => of('/audio').at(-1) }, sound: { get: () => app.contexts.at(-1) },
    decoder: { get: () => app.decoders.at(-1) },
    status: { get: () => { const s = app.$('#status'); return s.shown ? s.textContent : ''; } },   // '' while it is hidden
    state: { get: () => app.$('#status').dataset.state },
    veil: { get: () => (app.$('#veil').shown ? app.$('#veilText').textContent : null) },           // null once a picture is up
    onLogin: { get: () => !app.$('#login').hidden }, message: { get: () => app.$('#loginMsg').textContent },
  });
  app.sent = (t, sock = app.ws) => sock.sent.filter(m => !t || m.t === t);
  app.types = (sock = app.ws) => sock.sent.map(m => m.t);

  if (opt.before) opt.before(app);
  vm.runInContext(opt.src || read('app.js'), context, { filename: 'app.js' });
  await flush(); app.raise();
  if (opt.connect !== false) await app.run(200);
  return app;
}
