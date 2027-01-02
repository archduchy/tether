'use strict';
/* The suite's behaviour: title bar, full screen, theme, Settings, menus, dialogs, toasts and motion for every app. Part of
   the suite kit: change it there, never in one app. One global, Suite; text goes in as text, never as markup.
   Motion rules: one curve; 440 ms to open or change, 220 ms to close; a panel opens as a growing outline out of what was
   pressed and goes back into it; nothing travels more than 40 px except the pill of a selection and the menu's mark;
   nothing only fades. With less motion (Windows' setting or the switch in Settings) everything is there at once. */
window.Suite = (() => {
  const EASE = 'cubic-bezier(.35,0,.15,1)'; // winmotion.py reads this line and the next: one source
  const T = { warp: 440, exit: 220, travel: 40, reduced: 120 };
  const root = document.documentElement, body = document.body, $ = (s, n = document) => n.querySelector(s);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const btn = (text, cls, run) => { const b = el('button', 'btn' + (cls ? ' ' + cls : ''), text); b.type = 'button'; if (run) b.onclick = run; return b; };
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  const still = () => calm.matches || root.classList.contains('oa-reduced') || document.hidden;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  // ---- the app's Python side. An answer that never comes must not stop the page for good.
  const api = () => window.pywebview && window.pywebview.api;
  // null: it failed. The console says which call and why, once each, never with what was in it.
  const warned = new Set(), warn = (what, why) => { const s = `Suite: ${what}: ${why}`; if (!warned.has(s)) { warned.add(s); console.warn(s); } };
  const kind = (e) => (e && ['refused', 'failed', 'too long'].includes(e.message) ? e.message : (e && e.name) || 'failed'); // the window's own three words, else only the error's name
  async function callLong(name, ...a) { // a file dialog, a copy
    try { const f = api() && api()[name]; if (f) return await f(...a); warn(name, api() ? 'the app has no such function' : 'no Python side'); } catch (e) { warn(name, kind(e)); }
    return null;
  }
  const call = (name, ...a) => new Promise((r) => { const t = setTimeout(() => { warn(name, 'no answer within 15 s'); r(null); }, 15000); callLong(name, ...a).then((v) => { clearTimeout(t); r(v); }); });
  function ready(run) { if (api() && api().win_state) run(); else addEventListener('pywebviewready', run, { once: true }); }

  // ---- icons and times
  function icon(what, box = 24) {
    const NS = 'http://www.w3.org/2000/svg', s = document.createElementNS(NS, 'svg');
    s.setAttribute('viewBox', `0 0 ${box} ${box}`); s.setAttribute('aria-hidden', 'true'); s.setAttribute('class', 'ic');
    draw(s, what); return s;
  }
  const arrow = () => { const s = icon('updown'); s.classList.add('arr'); return s; }; // at the end of a button that opens a list of choices
  function draw(s, what) {
    for (const d of [].concat(window.SuiteIcons[what] || what)) { const p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', d); s.append(p); }
  }
  function when(t, seconds) { // seconds since 1970, or a Date: year-month-day, 12-hour clock
    const d = t instanceof Date ? t : new Date(t * 1000), two = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${d.getHours() % 12 || 12}:${two(d.getMinutes())}${seconds ? ':' + two(d.getSeconds()) : ''} ${d.getHours() < 12 ? 'AM' : 'PM'}`;
  }

  // ---- what was pressed last: panels open out of it
  let last = null, lastAt = 0;
  const press = (n) => { const c = n && n.closest && n.closest('button,select,label,[role=button],[role=option],tr.clk,.row,.card'); if (c) { last = c; lastAt = performance.now(); } };
  addEventListener('pointerdown', (e) => { root.classList.add('bym'); press(e.target); }, true);
  addEventListener('keydown', (e) => { if (e.key === 'Tab' || /^Arrow/.test(e.key)) root.classList.remove('bym'); if (e.key === 'Enter' || e.key === ' ') press(document.activeElement); }, true);
  const source = () => (last && last.isConnected && performance.now() - lastAt < 1500 ? last : document.activeElement !== body ? document.activeElement : null);
  const rectOf = (n) => { const r = n && n.isConnected && n.getBoundingClientRect(); return r && r.width ? r : null; };

  // ---- one panel that opens or closes as an outline
  const moving = new WeakMap(); // panel -> its running outline
  const outer = (shadow) => shadow.split(/,(?![^(]*\))/).filter((s) => !/\binset\b/.test(s)).join(',') || 'none';
  function inside(F, G) { // the part of F that lies in G, or a thin line on the edge of G nearest to F
    const axis = (a, b, x, y) => { const s = Math.max(a, x), e = Math.min(b, y); return e - s >= 2 ? [s, e] : b <= x + 2 ? [x, x + 2] : [y - 2, y]; };
    const [l, r] = axis(F.left, F.right, G.left, G.right), [t, b] = axis(F.top, F.bottom, G.top, G.bottom);
    return { left: l, right: r, top: t, bottom: b };
  }
  const bar = (G) => { const m = (G.top + G.bottom) / 2, h = Math.min(10, G.height) / 2; return { left: G.left, right: G.right, top: m - h, bottom: m + h }; };
  // from: the rect it opens out of (or, with back, goes into). Resolves when it is over, or at once when the panel is hidden or taken away meanwhile.
  function outline(node, from, back) {
    const G = node.getBoundingClientRect(), was = moving.get(node), at = was && was.rim.getBoundingClientRect();
    if (was) was.stop();
    if (still() || !G.width || !from) return Promise.resolve();
    const css = getComputedStyle(node), R = parseFloat(css.borderTopLeftRadius) || 0, small = inside(from, G);
    const A = at || (back ? G : small), B = back ? small : G;
    const rad = (r) => Math.min(R, (r.right - r.left) / 2, (r.bottom - r.top) / 2);
    const clip = (r) => `inset(${r.top - G.top}px ${G.right - r.right}px ${G.bottom - r.bottom}px ${r.left - G.left}px round ${rad(r)}px)`;
    const box = (r) => ({ left: r.left + 'px', top: r.top + 'px', width: r.right - r.left + 'px', height: r.bottom - r.top + 'px', borderRadius: rad(r) + 'px' });
    const rim = el('i', 'rim'); rim.style.boxShadow = outer(css.boxShadow); if (css.zIndex !== 'auto') rim.style.zIndex = css.zIndex;
    Object.assign(rim.style, box(A)); node.before(rim);
    const o = { duration: back ? T.exit : T.warp, easing: EASE, fill: 'both' };
    const anims = [node.animate([{ clipPath: clip(A) }, { clipPath: clip(B) }], o), rim.animate([box(A), box(B)], o)];
    return new Promise((done) => {
      const stop = () => { if (moving.get(node) !== me) return; moving.delete(node); eye.disconnect(); anims.forEach((a) => a.cancel()); rim.remove(); done(); };
      const me = { rim, stop }; moving.set(node, me);
      const eye = new ResizeObserver(() => { if (!node.getClientRects().length) stop(); }); eye.observe(node); // asked before the frame is painted: no outline without its panel
      if (back) node.style.clipPath = clip(B); // stays shut until the caller takes it away
      anims[0].onfinish = stop;
    });
  }
  const shutting = new WeakMap();
  // shows or hides one block of the page (a message, a notice) out of a flat bar
  function show(node, on) {
    if (on) {
      if (!node.hidden && !shutting.has(node)) return;
      shutting.delete(node); node.style.clipPath = ''; node.hidden = false; outline(node, bar(node.getBoundingClientRect()));
    } else if (!node.hidden && !shutting.has(node)) {
      const me = {}; shutting.set(node, me);
      outline(node, bar(node.getBoundingClientRect()), true).then(() => { if (shutting.get(node) !== me) return; shutting.delete(node); node.style.clipPath = ''; node.hidden = true; });
    }
  }

  // ---- a list that changes: what stays slides (40 px at most), one to three new ones open out of a flat bar
  function list(box, change) {
    const seen = () => new Map([...box.children].filter((n) => !n.hidden && !n.classList.contains('rim')).map((n) => [n, n.getBoundingClientRect()]));
    const before = still() ? null : seen();
    change();
    if (!before) return;
    const after = seen(), fresh = [...after.keys()].filter((n) => !before.has(n)), cap = (d) => Math.max(-T.travel, Math.min(T.travel, d));
    for (const [n, r] of after) {
      const b = before.get(n); if (!b) continue;
      const x = cap(b.left - r.left), y = cap(b.top - r.top);
      if (x || y) n.animate([{ transform: `translate(${x}px,${y}px)` }, { transform: 'none' }], { duration: T.warp, easing: EASE });
    }
    if (fresh.length <= 3) for (const n of fresh) outline(n, bar(after.get(n)));
  }

  // ---- another page or tab: the new boxes open out of where the old ones stood, the title is squeezed open
  function page(swap, box = $('.scroller') || body) {
    const boxes = () => [...box.querySelectorAll('.card,.sheet,[data-box]')].filter((n) => n.offsetParent && !n.parentElement.closest('.card'))
      .map((n) => [n, n.getBoundingClientRect()]).filter(([, r]) => r.bottom > 0 && r.top < innerHeight).slice(0, 24);
    const old = still() ? [] : boxes().map(([, r]) => r);
    swap();
    if (still()) { if (!document.hidden) box.animate([{ opacity: 0 }, { opacity: 1 }], T.reduced); return; }
    boxes().forEach(([n, r], i) => outline(n, old[i] ? inside(old[i], r) : bar(r)));
    const h = [...box.querySelectorAll('h1')].find((n) => n.offsetParent);
    if (h) h.animate([{ transform: 'scale(.7,0)', transformOrigin: '0 50%' }, { transform: 'none', transformOrigin: '0 50%' }], { duration: T.warp, easing: EASE });
  }

  // ---- one of several: .tabs (its glass lens stays) and .seg (a pill glides from the old choice to the new one)
  const lensBox = (b) => ({ left: b.offsetLeft, width: b.offsetWidth });
  function fit(group) { // the lens under the chosen tab; edges fade when the row is wider than its room
    const b = $('button.on', group); let lens = $('.lens', group);
    group.classList.toggle('ovf', group.scrollWidth > group.clientWidth + 1);
    if (!b) { if (lens) lens.hidden = true; return null; }
    if (!lens) { lens = el('i', 'lens'); group.prepend(lens); }
    lens.hidden = false; const at = lensBox(b); lens.style.left = at.left + 'px'; lens.style.width = at.width + 'px';
    return lens;
  }
  const litTab = new WeakMap(); // while Settings is open no tab is lit, only the gear: the one that comes back after it
  function pick(group, b) {
    const tabs = group.classList.contains('tabs'); if (tabs && sheet) { litTab.set(group, b); b = null; }
    const old = $('button.on', group), was = $('.lens', group), g = group.getBoundingClientRect();
    if (old === b && (!tabs || was)) return;
    const live = was && !was.hidden ? was.getBoundingClientRect() : null;
    const from = live ? { left: live.left - g.left + group.scrollLeft, width: live.width } : old && lensBox(old);
    for (const x of group.querySelectorAll('button')) { x.classList.toggle('on', x === b); x.setAttribute(tabs ? 'aria-current' : 'aria-pressed', String(x === b)); }
    if (tabs && b) b.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    if (!tabs && (still() || !from || !b)) return;
    const lens = fit(group), to = b && lensBox(b); if (!lens || !from || still()) return;
    if (!tabs) group.classList.add('gliding');
    lens.getAnimations().forEach((a) => a.cancel());
    const a = lens.animate([{ transform: `translateX(${from.left - to.left}px)`, width: from.width + 'px' }, { transform: 'none', width: to.width + 'px' }], { duration: T.warp, easing: EASE });
    if (!tabs) a.onfinish = () => { lens.remove(); group.classList.remove('gliding'); };
  }
  // choices: [[value, label], ...]; run(value) after a click
  function seg(choices, value, run, label) {
    const g = el('div', 'seg'); g.setAttribute('role', 'group'); if (label) g.setAttribute('aria-label', label);
    for (const [v, text] of choices) { const b = el('button', v === value ? 'on' : '', text); b.type = 'button'; b.dataset.v = v; b.setAttribute('aria-pressed', String(v === value)); b.onclick = () => { if (!b.classList.contains('on')) { pick(g, b); run(v); } }; g.append(b); }
    return g;
  }
  function toggle(on, run, label) {
    const b = el('button', 'switch'); b.type = 'button'; b.setAttribute('role', 'switch'); b.setAttribute('aria-checked', String(!!on)); b.setAttribute('aria-label', label);
    b.onclick = () => { const now = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', String(now)); run(now); };
    return b;
  }

  // ---- the app's own menu. at: a control, or {x, y} (a right click). items: {text, value, on, icon, danger, disabled, run,
  // count (at the right), title}, '-' for a line, {head: 'text'}. o.filter: 'Find a folder' puts a search field on top of a long
  // one. Resolves with the picked value, or undefined.
  let open = null, shutOn = null, shutAt = 0;
  function menu(at, items, o = {}) {
    if (shutOn === at && performance.now() - shutAt < 400) { shutOn = null; return Promise.resolve(); } // the press that closed it
    if (open) open.close();
    for (const n of document.querySelectorAll('.menu.leaving')) { outline(n, null); n.remove(); } // one that is still closing makes room at once
    const ctl = at instanceof Element, A = ctl ? at.getBoundingClientRect() : { left: at.x, right: at.x, top: at.y, bottom: at.y, width: 0, height: 0 };
    const m = el('div', 'menu'), kind = o.list ? ['listbox', 'option'] : ['menu', 'menuitem'], back = document.activeElement;
    m.tabIndex = -1; m.setAttribute('role', kind[0]); if (o.label) m.setAttribute('aria-label', o.label);
    const hl = el('i', 'hl'); hl.hidden = true; m.append(hl);
    const find = o.filter ? el('input', 'find') : null; if (find) { find.type = 'search'; find.placeholder = o.filter; find.setAttribute('aria-label', o.filter); find.spellcheck = false; m.append(find); }
    const ticks = items.some((i) => i.on !== undefined), rows = [];
    for (const i of items) {
      if (i === '-') { m.append(el('hr')); continue; }
      if (i.head) { m.append(el('div', 'head', i.head)); continue; }
      const r = el('div', 'item' + (i.on ? ' sel' : '') + (i.danger ? ' danger' : '')); r.id = 'mi' + rows.length; r.setAttribute('role', kind[1]);
      if (ticks) { const t = icon('check'); t.classList.add('tick'); r.append(t); r.setAttribute(o.list ? 'aria-selected' : 'aria-checked', String(!!i.on)); if (!o.list) r.setAttribute('role', 'menuitemradio'); }
      if (i.icon) r.append(icon(i.icon, i.box));
      r.append(el('span', '', i.text)); if (i.count !== undefined) r.append(el('small', '', String(i.count))); if (i.title) r.title = i.title; if (i.disabled) r.setAttribute('aria-disabled', 'true');
      r.addEventListener('pointermove', () => mark(rows.indexOf(row))); r.onclick = () => take(row);
      const row = { i, r }; rows.push(row); m.append(r);
    }
    m.style.minWidth = Math.max(A.width, ctl ? 160 : 0) + 'px'; m.style.maxWidth = '460px'; body.append(m);
    const under = innerHeight - 8 - A.bottom - 4, over = A.top - 12, up = m.offsetHeight > under && over > under;
    m.style.maxHeight = Math.max(80, up ? over : under) + 'px';
    const w = m.offsetWidth, h = m.offsetHeight, x = ctl ? A.left + (A.width - w) / 2 : A.left;
    m.style.left = Math.round(Math.max(8, Math.min(x, innerWidth - w - 8))) + 'px';
    m.style.top = Math.round(up ? A.top - h - (ctl ? 4 : 0) : A.bottom + (ctl ? 4 : 0)) + 'px';
    if (find) { m.style.width = w + 'px'; m.style.height = h + 'px'; } // stays put while the rows get fewer
    const more = ['up', 'down'].map((d) => { const n = el('i', 'more ' + d); n.setAttribute('aria-hidden', 'true'); n.append(icon('down')); if (d === 'up') { if (find) n.style.top = find.offsetHeight + 'px'; hl.after(n); } else m.append(n); return n; });
    if (find) m.insertBefore(find, more[0]);
    const ends = () => { more[0].classList.toggle('on', m.scrollTop > 6); more[1].classList.toggle('on', m.scrollHeight - m.clientHeight - m.scrollTop > 6); }; // 5 are the menu's own edge
    m.addEventListener('scroll', ends, { passive: true }); ends();
    let on = -1, typed = '', typedAt = 0, done; const off = (x) => x.i.disabled || x.r.hidden;
    function mark(k, jump) {
      if (k === on || !rows[k] || off(rows[k])) return;
      if (rows[on]) rows[on].r.classList.remove('act');
      const r = rows[on = k].r; r.classList.add('act'); m.setAttribute('aria-activedescendant', r.id); r.scrollIntoView({ block: 'nearest' });
      if (hl.hidden || jump) { hl.style.transition = 'none'; }
      hl.hidden = false; hl.style.width = r.offsetWidth + 'px'; hl.style.height = r.offsetHeight + 'px'; hl.style.transform = `translate(${r.offsetLeft}px,${r.offsetTop}px)`;
      hl.offsetWidth; hl.style.transition = '';
    }
    function step(d) { let k = on; for (let n = 0; n < rows.length; n++) { k = Math.max(0, Math.min(rows.length - 1, k + Math.sign(d))); if (!off(rows[k]) && (Math.abs(d) === 1 || Math.abs(k - on) >= Math.abs(d) || !k || k === rows.length - 1)) break; } mark(k); }
    function take(row) { if (row.i.disabled) return; close(row.i.value); if (row.i.run) row.i.run(); }
    function key(e) {
      if (e.isComposing || (e.ctrlKey || e.metaKey || e.altKey) && e.key !== 'ArrowUp') { if (o.stay && !/^(Control|Meta|Alt)$/.test(e.key)) close(); return; }
      if (e.key === 'Tab') { close(); return; }
      if (find && (e.key.length === 1 || /^(Backspace|Delete|ArrowLeft|ArrowRight|Home|End|Shift)$/.test(e.key))) { e.stopImmediatePropagation(); return; } // the field's own keys
      e.preventDefault(); e.stopImmediatePropagation(); root.classList.remove('bym');
      const k = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[e.key];
      if (k) step(on < 0 && k < 0 ? 0 : k); else if (e.key === 'Home') mark(rows.findIndex((x) => !off(x))); else if (e.key === 'End') { on = rows.length; const n = on; for (let j = n - 1; j >= 0; j--) if (!off(rows[j])) { on = -1; mark(j); break; } }
      else if (e.key === 'Escape') close(); else if (e.key === 'Enter' || (e.key === ' ' && !typed)) { if (rows[on]) take(rows[on]); }
      else if (e.key.length === 1) {
        const now = performance.now(); typed = (now - typedAt < 800 ? typed : '') + e.key.toLowerCase(); typedAt = now;
        const j = rows.findIndex((x) => !x.i.disabled && x.i.text.toLowerCase().startsWith(typed)); if (j >= 0) mark(j);
      }
    }
    const away = (e) => { if (m.contains(e.target)) return; if (ctl && at.contains(e.target)) { shutOn = at; shutAt = performance.now(); } close(); };
    const gone = (e) => { if (!(e.target instanceof Node && m.contains(e.target))) close(); }; // the window itself is no node
    function close(v) {
      if (open !== me) return;
      open = null; removeEventListener('keydown', key, true); removeEventListener('pointerdown', away, true); removeEventListener('blur', gone); removeEventListener('resize', gone); removeEventListener('scroll', gone, true);
      m.classList.add('leaving'); if (m.contains(document.activeElement) && back && back.isConnected) back.focus({ preventScroll: true });
      outline(m, (ctl && rectOf(at)) || A, true).then(() => m.remove()); done(v);
    }
    const me = open = { close, el: m };
    addEventListener('keydown', key, true); addEventListener('pointerdown', away, true); addEventListener('blur', gone); addEventListener('resize', gone); addEventListener('scroll', gone, true);
    if (find) find.addEventListener('input', () => {
      const words = find.value.toLowerCase().split(/\s+/).filter(Boolean);
      for (const x of rows) x.r.hidden = !words.every((t) => x.i.text.toLowerCase().includes(t));
      for (const n of m.querySelectorAll('.head,hr')) n.hidden = !!words.length;
      if (rows[on]) rows[on].r.classList.remove('act'); on = -1; hl.hidden = true; m.scrollTop = 0; mark(rows.findIndex((x) => !off(x)), true); ends();
    });
    if (o.stay) m.addEventListener('mousedown', (e) => e.preventDefault()); else (find || m).focus({ preventScroll: true }); // stay: the text keeps the focus
    const first = rows.findIndex((x) => x.i.on); if (first >= 0) mark(first, true); else if (!root.classList.contains('bym')) mark(rows.findIndex((x) => !off(x)), true);
    outline(m, A);
    return new Promise((r) => { done = r; });
  }
  // every <select> opens it, never the native list
  const choose = async (s) => {
    const v = await menu(s, [...s.options].filter((x) => !x.hidden).map((x) => ({ text: x.label, value: x.index, on: x.selected, disabled: x.disabled })), { list: true, label: s.getAttribute('aria-label') || s.title });
    if (v !== undefined && v !== s.selectedIndex) { s.selectedIndex = v; for (const t of ['input', 'change']) s.dispatchEvent(new Event(t, { bubbles: true })); }
  };
  addEventListener('mousedown', (e) => { const s = e.target.closest && e.target.closest('select'); if (!s || e.button || s.disabled || s.multiple) return; e.preventDefault(); s.focus({ preventScroll: true }); choose(s); });
  addEventListener('keydown', (e) => { const s = e.target; if (!s || s.tagName !== 'SELECT' || s.disabled || s.multiple || !['Enter', ' ', 'ArrowDown', 'ArrowUp', 'F4'].includes(e.key)) return; e.preventDefault(); e.stopImmediatePropagation(); choose(s); }, true);

  // ---- dialogs
  const stack = [];
  const behind = () => { const top = stack[stack.length - 1]; for (const n of body.children) if (!n.matches('.toasts,.rz,.menu,script,.sr')) n.inert = !!top && n !== top.veil && !n.classList.contains('leaving'); };
  // mayClose: () => false holds it open for Close, Esc and a press beside it; close(value) from the app always closes.
  // body: a node or a list of nodes. Closing it (Close, Esc, a press beside it) asks first when something was typed.
  // Returns {el, body, close(value), done}; done resolves with the value.
  function dialog(o) {
    const from = source(), back = document.activeElement, veil = el('div', 'veil'), p = el('div', 'dialog card' + (o.wide ? ' wide' : ''));
    p.setAttribute('role', 'dialog'); p.setAttribute('aria-modal', 'true'); p.setAttribute('aria-label', o.title || 'Question'); p.tabIndex = -1; p.style.outline = '0';
    let typed = false, done; const end = new Promise((r) => { done = r; });
    if (o.title) { const h = el('div', 'chead'); h.append(el('h3', '', o.title), btn('Close', '', () => leave())); p.append(h); }
    const b = el('div', 'body'); b.append(...[].concat(o.body || [])); p.append(b); veil.append(p); body.append(veil);
    const shade = (ms, dir) => (still() ? Promise.resolve() : veil.animate([{ opacity: 0 }, { opacity: 1 }], { duration: ms, easing: EASE, direction: dir, fill: 'both', pseudoElement: '::before' }).finished.catch((e) => { if (e.name !== 'AbortError') warn('dialog shade', kind(e)); }));
    const me = { el: p, veil, body: b, done: end, close, leave };
    function close(v) {
      const k = stack.indexOf(me); if (k < 0) return;
      stack.splice(k, 1); veil.classList.add('leaving'); const had = veil.contains(document.activeElement) || document.activeElement === body; behind(); veil.inert = true;
      if (had && back && back.isConnected) back.focus({ preventScroll: true });
      const to = rectOf(from); Promise.all([outline(p, to || bar(p.getBoundingClientRect()), true), shade(T.exit, 'reverse')]).then(() => veil.remove());
      done(v);
    }
    async function leave() {
      if (o.mayClose && !o.mayClose()) return;
      const lost = typed && !o.quick && [...p.querySelectorAll('input,textarea')].some((f) => /^(text|number|url|textarea|search)$/.test(f.type) && f.value !== f.defaultValue && f.value.trim());
      if (!lost || await confirm({ text: 'Close this and lose what you typed?', ok: 'Close it', cancel: 'Keep writing', danger: true })) close();
    }
    veil.addEventListener('mousedown', (e) => { if (e.target === veil) leave(); });
    veil.addEventListener('input', () => { typed = true; });
    stack.push(me); behind();
    const f = $('[autofocus],input,textarea,select,.primary,.danger', b) || p; f.focus({ preventScroll: true });
    outline(p, rectOf(from) || bar(p.getBoundingClientRect())); shade(T.warp, 'normal');
    return me;
  }
  // {title, text, ok, cancel, danger} -> true or false
  function confirm(o) {
    const q = el('p', 'ask', o.text), row = el('div', 'btns'), d = dialog({ title: o.title, quick: true, body: [q, row] });
    const yes = btn(o.ok || 'OK', o.danger ? 'danger' : 'primary', () => d.close(true));
    row.append(btn(o.cancel || 'Cancel', '', () => d.close(false)), yes); yes.focus({ preventScroll: true });
    return d.done.then((v) => v === true);
  }

  // ---- toasts: top right under the bar. o: {kind: 'ok' | 'warn' | 'error', ms, button: {text, run}}
  let said = '', saidAt = 0;
  function toast(text, o = {}) {
    let box = $('.toasts'); if (!box) { box = el('div', 'toasts'); box.setAttribute('role', 'status'); body.append(box); }
    const now = performance.now(); if (said === text && now - saidAt < 700) return null; said = text; saidAt = now;
    const top = $('.chrome'); box.style.top = (top ? top.getBoundingClientRect().bottom : 0) + 12 + 'px';
    const t = el('div', 'toast'); if (o.kind) t.dataset.k = o.kind; t.append(el('span', '', text));
    const flat = () => { const r = t.getBoundingClientRect(); return { left: r.right - 6, right: r.right, top: r.top + r.height * 0.3, bottom: r.bottom - r.height * 0.3 }; };
    let gone = false; const shut = () => { if (gone) return; gone = true; t.classList.add('leaving'); outline(t, flat(), true).then(() => list(box, () => t.remove())); };
    if (o.button) t.append(btn(o.button.text, '', () => { shut(); o.button.run(); }));
    box.append(t); outline(t, flat()); setTimeout(shut, o.ms || (o.kind === 'error' ? 6500 : 3400));
    return { el: t, shut };
  }

  // ---- the look: kept by the app's Python side, which also puts the classes into the page before it is first drawn
  const theme = () => (root.classList.contains('light') ? 'light' : 'dark');
  const LOOKS = ['win_theme', 'win_motion']; // the page itself has them already, whatever the answer is
  const keepSet = async (n, ...a) => { const r = await call(n, ...a); if (!r || r.ok === false) toast(r || LOOKS.includes(n) ? 'This setting couldn\u2019t be saved. It counts until you close the window.' : 'This setting couldn\u2019t be changed.', { kind: 'error' }); return r; };
  function setTheme(t) { root.classList.remove('dark', 'light'); root.classList.add(t); keepSet('win_theme', t); }
  async function setMotion(less) { root.classList.toggle('oa-reduced', less); const r = await keepSet('win_motion', less); if (r && r.ok !== false) toast(less ? 'Less motion' : 'Full motion', { kind: 'ok' }); }

  // ---- Settings: a view of its own behind the gear. An app adds cards: Suite.init({cards: [() => Suite.card('Title', rows)]})
  function row(label, ctl, hint) {
    const r = el('div', 'setrow'), l = el('div'), c = el('div', 'ctl'); l.append(el('div', 'lab', label)); if (hint) l.append(el('div', 'hint', hint));
    c.append(...[].concat(ctl)); r.append(l, c); return r;
  }
  function card(title, nodes) { const c = el('section', 'card'), h = el('div', 'chead'); h.append(el('h3', '', title)); c.append(h, ...[].concat(nodes)); return c; }
  const look = () => card('Look', [
    row('Theme', seg([['dark', 'Dark'], ['light', 'Light']], theme(), setTheme, 'Theme'), 'Dark is the default.'),
    row('Reduce motion', toggle(root.classList.contains('oa-reduced'), setMotion, 'Reduce motion'), 'A new view comes in with a short fade; menus, panels and dialogs open at once. Nothing moves or changes shape.'),
    ...(P && P.size ? [sizeRow()] : []),
  ]);
  let cfg = {}, sheet = null, hiddenViews = [], scrolled = 0, gear = null;
  function settings(on = !sheet) {
    if (on === !!sheet) return;
    const box = $('.scroller'), turn = gear && $('svg', gear);
    if (turn && !still()) turn.animate([{ transform: `rotate(${on ? -90 : 90}deg)` }, { transform: 'none' }], { duration: T.warp, easing: EASE });
    gear.classList.toggle('on', on); gear.setAttribute('aria-pressed', String(on));
    page(() => {
      if (on) {
        scrolled = box.scrollTop; hiddenViews = [...box.children].filter((n) => !n.hidden); for (const n of hiddenViews) n.hidden = true;
        sheet = el('div', 'shell'); const t = el('div', 'titlerow'), g = el('div', 'setgrid'); t.append(el('h1', '', 'Settings'));
        if (!$('.chrome .tabs')) { const c = el('div', 'ctrls'); c.append(btn('Close', '', () => settings(false))); t.append(c); } // no tab to go back with
        g.append(look(), ...partCards(), ...(cfg.cards || []).map((f) => f())); sheet.append(t, g); box.append(sheet); box.scrollTop = 0;
        for (const n of document.querySelectorAll('.tabs')) pick(n, $('button.on', n));
      } else { sheet.remove(); sheet = null; for (const n of hiddenViews) n.hidden = false; box.scrollTop = scrolled; for (const n of document.querySelectorAll('.tabs')) pick(n, litTab.get(n) || null); }
    }, box);
    if (cfg.onSettings) cfg.onSettings(on);
  }

  // ---- the window
  const name = (b, t) => { b.title = t; b.setAttribute('aria-label', t); };
  let full = null, round = 0;
  async function frame() { // after a size change: the classes, two drawn frames, then the window may show the page
    const mine = ++round, end = performance.now() + 1000;
    do {
      const s = await call('win_state'); if (!s || mine !== round) return;
      body.classList.toggle('maxed', !!s.max); body.classList.toggle('fs', !!s.fullscreen);
      if (full) name(full, s.fullscreen ? 'Exit full screen (F11)' : 'Full screen (F11)');
      if (!s.hidden) return;
      const drawn = await Promise.race([new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true)))), wait(120)]);
      if (mine !== round) return; if (!drawn) continue; // the window may show only what is drawn
      const r = await call('win_frame', Math.round(innerWidth * devicePixelRatio), Math.round(innerHeight * devicePixelRatio), !!s.fullscreen);
      if (!r || !r.hidden || r.staged) return;
      await wait(16);
    } while (performance.now() < end);
  }
  const later = () => { frame(); setTimeout(frame, 90); }; // a switch that keeps the size sends no resize
  // off: the window was minimized or closing, so there was nothing to switch
  const turned = async (n, text) => { const r = await call(n); later(); if (!r || (r.ok === false && !r.off)) toast(text, { kind: 'error' }); };
  const fullscreen = () => turned('win_fullscreen', body.classList.contains('fs') ? 'Couldn\u2019t leave full screen' : 'Couldn\u2019t switch to full screen');
  const zoom = () => turned('win_zoom', 'Couldn\u2019t change the window\u2019s size');
  async function shut() { // the app's last save and what the page remembers, 3 s and 1 s at most; then it closes, saved or not
    const late = {}, within = (p, s) => Promise.race([p, wait(s * 1000).then(() => late)]); let bad = false;
    const lost = (what, why) => { bad = true; warn(what, why); };
    try { if (cfg.beforeClose && await within(cfg.beforeClose(), 3) === late) lost('beforeClose', 'not done within 3 s'); } catch (e) { lost('beforeClose', kind(e)); }
    if (leaveAt) { const r = await within(keepNow(), 1); if (r === late) lost('win_keep', 'not done within 1 s'); else if (r.some((x) => !x || x.ok === false)) lost('win_keep', 'not saved'); }
    if (bad) toast('Couldn\u2019t save before closing', { kind: 'error' });
    call('win_close');
  }
  function chrome() {
    const top = $('.chrome'), tb = $('.tbar'), NS = [['m', 'Minimize', 'M1.3 4h5.4'], ['z', 'Maximize', 'M2 2h3.2L2 5.2zM6 6H2.8L6 2.8z'], ['c', 'Close', 'M1.6 1.6l4.8 4.8M6.4 1.6L1.6 6.4']];
    full = el('button', 'iconbtn fsbtn'); full.type = 'button'; full.id = 'wfull'; full.tabIndex = -1; name(full, 'Full screen (F11)');
    const fi = icon([...SuiteIcons.full, ...SuiteIcons.unfull]);
    fi.children[0].setAttribute('class', 'ex'); fi.children[1].setAttribute('class', 'co'); full.append(fi); full.onclick = fullscreen;
    const lights = el('div', 'lights');
    for (const [c, t, d] of NS) { const b = el('button', c); b.type = 'button'; b.tabIndex = -1; b.id = { m: 'wmin', z: 'wzoom', c: 'wclose' }[c]; name(b, t); const s = icon([d], 8); s.removeAttribute('class'); if (c === 'z') s.firstChild.setAttribute('class', 'f'); b.append(s); lights.append(b); }
    lights.children[0].onclick = () => call('win_min'); lights.children[1].onclick = (e) => (e.altKey ? fullscreen() : zoom()); lights.children[2].onclick = shut;
    tb.append(full, lights);
    let down = null; const free = (e) => !e.target.closest('button,a,input,select,textarea,label,.tabs,.seg,.pill,.lights');
    top.addEventListener('mousedown', (e) => { if (e.button === 0 && free(e)) down = [e.screenX, e.screenY]; });
    addEventListener('mousemove', (e) => { if (down && Math.abs(e.screenX - down[0]) + Math.abs(e.screenY - down[1]) > 3) { down = null; if (!body.classList.contains('fs')) call('win_drag', 'move'); } });
    addEventListener('mouseup', () => { down = null; });
    top.addEventListener('dblclick', (e) => { if (free(e)) zoom(); });
    for (const e of ['n', 'nw', 'ne']) { const g = el('i', 'rz ' + e); g.addEventListener('mousedown', (x) => { if (x.button === 0) { x.preventDefault(); call('win_drag', e); } }); top.after(g); }
    const front = () => body.classList.toggle('inactive', !document.hasFocus());
    addEventListener('focus', front); addEventListener('blur', front); front();
    addEventListener('resize', frame);
  }
  addEventListener('keydown', (e) => { // Esc in a dialog, before the app's own keys
    if (e.key === 'Escape' && stack.length && !open) { e.preventDefault(); e.stopImmediatePropagation(); stack[stack.length - 1].leave(); }
    if (e.key === 'F11') { e.preventDefault(); e.stopImmediatePropagation(); if (!e.repeat) fullscreen(); }
  }, true);
  addEventListener('keydown', (e) => { // and after them: what the app did not use
    if (e.key !== 'Escape' || e.defaultPrevented) return;
    if (sheet) settings(false); else if (body.classList.contains('fs')) fullscreen();
  });
  let lit = null, light = 0;
  addEventListener('pointermove', (e) => {
    lit = e; if (!light) light = requestAnimationFrame(() => {
      light = 0; const g = lit.target.closest && lit.target.closest('.tabs,.pill,.iconbtn,.lights'); if (!g) return;
      const r = g.getBoundingClientRect(); g.style.setProperty('--mx', lit.clientX - r.left + 'px'); g.style.setProperty('--my', lit.clientY - r.top + 'px');
    });
  }, { passive: true });

  // ---- parts an app asks for, each off unless it does (kit/shell/README.md, "Parts"). What needs the Python side is there
  // when its message is (win_edit, win_size ...); the rest comes with init().
  const has = (n) => !!(api() && api()[n]);
  let P = null; // what Python keeps of them: {size, words, stay, startup: {on, blocked}, hotkey: {key, usual, free}}
  const TEXT = /^(text|search|url|tel|email|number|password)$/;
  const fieldOf = (n) => { // the text field a node is or lies in
    const f = n && n.closest && n.closest('input,textarea'); if (f) return f.tagName === 'TEXTAREA' || TEXT.test(f.type) ? f : null;
    if (!n || !n.isContentEditable) return null; while (n.parentElement && n.parentElement.isContentEditable) n = n.parentElement; return n;
  };
  const typing = (e) => !!(fieldOf(e.target) || (e.target.closest && e.target.closest('select')));
  const taken = () => !!(open || stack.length); // a menu or a dialog has the keys

  // right-click in text. An app's own menu wins: it calls preventDefault() or has opened Suite.menu.
  const secret = (f) => f.type === 'password' || /one-time-code|password/.test(f.autocomplete || '') || f.dataset.secret !== undefined;
  function marked(f) { // keeps what is selected over the menu; returns what puts it back
    if (f && f.value !== undefined) { const a = f.selectionStart, b = f.selectionEnd; return { some: a === null || a !== b, back: () => { f.focus({ preventScroll: true }); if (a !== null) f.setSelectionRange(a, b); } }; }
    const s = getSelection(), rs = []; for (let i = 0; i < s.rangeCount; i++) rs.push(s.getRangeAt(i).cloneRange());
    return { some: !s.isCollapsed, back: () => { if (f) f.focus({ preventScroll: true }); s.removeAllRanges(); for (const x of rs) s.addRange(x); } };
  }
  function wordAt(f) { // the word at the caret, and what puts another one in its place (undo takes it back)
    let text, at, choose_; const s = getSelection();
    if (f.value !== undefined) { text = f.value; at = f.selectionStart; choose_ = (a, b) => { f.focus({ preventScroll: true }); f.setSelectionRange(a, b); }; }
    else { const n = s.anchorNode; if (!n || n.nodeType !== 3) return null; text = n.data; at = s.anchorOffset; choose_ = (a, b) => { f.focus({ preventScroll: true }); s.setBaseAndExtent(n, a, n, b); }; }
    if (at == null) return null; const own = /[\p{L}\p{M}'\u2019]/u; let a = at, b = at;
    while (a > 0 && own.test(text[a - 1])) a--; while (b < text.length && own.test(text[b])) b++;
    while (a < b && /['\u2019]/.test(text[a])) a++; while (b > a && /['\u2019]/.test(text[b - 1])) b--;
    return b > a && b - a <= 60 ? { word: text.slice(a, b), put: (w) => { choose_(a, b); document.execCommand('insertText', false, w); } } : null;
  }
  let openBefore = null;
  addEventListener('contextmenu', () => { openBefore = open; }, true);
  addEventListener('contextmenu', async (e) => {
    if (!has('win_edit') || e.defaultPrevented || (open && open !== openBefore)) return;
    const f = fieldOf(e.target); if (f && f.disabled) return;
    const m = marked(f), run = (what) => () => { m.back(); call('win_edit', what); }, at = { x: e.clientX, y: e.clientY };
    if (!f) {
      const s = getSelection(); if (s.isCollapsed || !String(s).trim()) return;
      const on = [...s.getRangeAt(0).getClientRects()].some((r) => at.x >= r.left - 1 && at.x <= r.right + 1 && at.y >= r.top - 1 && at.y <= r.bottom + 1); if (!on) return;
      e.preventDefault(); menu(at, [{ text: 'Copy', run: run('copy') }], { label: 'Text' }); return;
    }
    e.preventDefault(); const own = [];
    if (P && P.words && has('win_spell') && f.spellcheck && !secret(f) && !f.readOnly) {
      const w = wordAt(f), r = w && await call('win_spell', w.word); if (open && open !== openBefore) return;
      const tell = (what) => async () => { m.back(); const r = await call('win_word', w.word, what); if (!r || r.ok === false) toast('Your words couldn\u2019t be saved.', { kind: 'error' }); };
      if (r && r.wrong) own.push(...(r.near.length ? r.near.map((x) => ({ text: x, run: () => w.put(x) })) : [{ text: 'No idea what was meant', disabled: true }]), '-', { text: 'Add to my words', run: tell('add') }, { text: 'Ignore until I close this', run: tell('ignore') }, '-');
      else if (r && r.mine) own.push({ text: 'Remove from my words', run: tell('remove') }, '-');
    }
    const paste = { text: 'Paste', run: run('paste') }, copy = { text: 'Copy', disabled: !m.some, run: run('copy') }, all = { text: 'Select all', disabled: f.value !== undefined ? !f.value : !f.textContent, run: run('selectAll') };
    menu(at, secret(f) ? [paste] : f.readOnly ? [copy, all] : [...own, { text: 'Cut', disabled: !m.some, run: run('cut') }, copy, paste, all], { label: 'Text', stay: !!(P && P.words && f.spellcheck) });
  });

  // the sheet with all keys. o.keys: [['Anywhere', [['Ctrl K', 'Jump to a screen'], ...]], ...]
  const shown = (k) => k.replace('Super', 'Win').replace(/\+/g, ' ');
  function keyList() {
    const own = [];
    if (P && P.hotkey && P.hotkey.key) own.push([shown(P.hotkey.key), 'Show or hide this window from anywhere']);
    if (cfg.search) own.push([cfg.slash === false ? 'Ctrl F' : '/', 'Search']);
    if (cfg.back) own.push(['Alt \u2190', 'Back']);
    if (cfg.settingsKey) own.push(['Ctrl ,', 'Settings']);
    if (P && P.size) own.push(['Ctrl +', 'Larger'], ['Ctrl \u2212', 'Smaller'], ['Ctrl 0', 'Normal size']);
    own.push(['F11', 'Full screen'], ['Esc', 'Close or leave']); if (cfg.keys) own.push(['?', 'This list']);
    return [...(cfg.keys || []), ['Window', own]];
  }
  let sheetOfKeys = null;
  function keys() {
    if (sheetOfKeys) return sheetOfKeys.close();
    const groups = keyList().map(([head, list]) => { const g = el('section'); g.append(el('h4', '', head)); for (const [k, text] of list) { const r = el('div', 'keyrow'), c = el('span'); c.append(...k.split(' ').map((x) => el('kbd', '', x))); r.append(el('span', '', text), c); g.append(r); } return g; });
    const box = el('div', 'keys'); box.append(...groups);
    sheetOfKeys = dialog({ title: 'Keys', wide: true, quick: true, body: box }); sheetOfKeys.done.then(() => { sheetOfKeys = null; });
  }

  // back, Settings, search
  const goBack = () => { if (sheet) settings(false); else cfg.back(); };
  function search() {
    if (sheet) settings(false);
    const n = typeof cfg.search === 'function' ? cfg.search() : $(cfg.search); if (!(n instanceof Element) || !n.getClientRects().length) return;
    n.focus(); if (n.select) n.select();
  }
  addEventListener('mouseup', (e) => { if (e.button !== 3 || !cfg.back || e.defaultPrevented) return; e.preventDefault(); if (!taken()) goBack(); });
  addEventListener('keydown', (e) => { // after the app's own keys
    if (e.defaultPrevented || e.isComposing) return;
    const ctrl = e.ctrlKey && !e.altKey && !e.metaKey, bare = !e.ctrlKey && !e.altKey && !e.metaKey;
    const does = (run) => { e.preventDefault(); if (!taken()) run(); };
    if (cfg.back && e.key === 'ArrowLeft' && e.altKey && !e.ctrlKey && !e.shiftKey && !e.metaKey && !typing(e)) { if (!e.repeat) does(goBack); }
    else if (cfg.settingsKey && ctrl && !e.shiftKey && e.key === ',') does(() => settings(true));
    else if (cfg.search && ctrl && !e.shiftKey && e.key.toLowerCase() === 'f') does(search);
    else if (cfg.search && cfg.slash !== false && bare && e.key === '/' && !typing(e)) { if (!taken()) does(search); }
    else if (cfg.keys && bare && e.key === '?' && !typing(e) && !e.repeat) { if (sheetOfKeys) { e.preventDefault(); keys(); } else if (!taken()) does(keys); }
    else if (P && P.size && ctrl && ['+', '=', '-', '_', '0'].includes(e.key)) { e.preventDefault(); size(e.key === '0' ? 100 : P.size + (/[-_]/.test(e.key) ? -10 : 10)); }
  });

  // text size
  let sizeToast = null, sizeText = null;
  function size(p) {
    p = Math.max(80, Math.min(150, p)); const was = P.size, same = p === was; P.size = p; if (sizeText) sizeText.textContent = p + ' %';
    if (sizeToast) sizeToast.el.remove(); said = ''; sizeToast = toast(`Text size ${p} %`, { ms: 1600 }); if (!same) keepSet('win_size', p).then((r) => { if (!r && P.size === p) { P.size = was; if (sizeText) sizeText.textContent = was + ' %'; } });
  }
  const sizeRow = () => {
    sizeText = el('span', 'mute', P.size + ' %'); const b = (t, d, l) => { const x = btn(t, 'small', () => size(d ? P.size + d : 100)); x.title = l; x.setAttribute('aria-label', l); return x; };
    return row('Text size', [b('\u2212', -10, 'Smaller'), sizeText, b('+', 10, 'Larger'), b('Normal', 0, 'Normal size')], 'Also with Ctrl and +, \u2212 or 0.');
  };

  let left = null, leaving = {}, leaveAt = 0;
  function keepNow() { clearTimeout(leaveAt); leaveAt = 0; const now = Object.entries(leaving); leaving = {}; return Promise.all(now.map(([k, v]) => call('win_keep', k, v))); }
  function keep(k, v) { if (!has('win_keep')) return; leaving[k] = typeof v === 'number' ? Math.round(v) : v; if (!leaveAt) leaveAt = setTimeout(keepNow, 300); }
  async function kept(k, known) { // known: a list, a Set or a function; what is not there any more counts as nothing
    if (!left) left = (has('win_kept') && await call('win_kept')) || {};
    const v = left[k]; return v === undefined || (known && !(typeof known === 'function' ? known(v) : known.has ? known.has(v) : known.includes(v))) ? undefined : v;
  }

  // a file dragged out of the window: the page names ids, the app's Python side knows the files
  function dragOut(node, ids) {
    if (!has('win_dragout')) return;
    node.draggable = true;
    node.addEventListener('dragstart', async (e) => {
      e.preventDefault(); const r = await callLong('win_dragout', [].concat(typeof ids === 'function' ? ids() : ids).map(String));
      if (r && r.why === 'gone') toast('That file is no longer there.', { kind: 'warn' });
    });
  }

  // beside the clock: asked by Python the first time the X only puts the window away
  let staying = null;
  function stays() {
    if (staying) return staying;
    const what = document.title || 'This app', q = el('p', 'ask', `${what} stays open beside the clock, at the bottom right. Click its icon to bring it back; right-click it and choose Quit to end it. You can change this in Settings.`), line = el('div', 'btns'), d = dialog({ title: 'Still running', quick: true, body: [q, line] });
    const ok = btn('OK', 'primary', () => d.close('stay')); line.append(btn('Quit instead', '', () => d.close('quit')), ok); ok.focus({ preventScroll: true });
    return staying = d.done.then(async (v) => { for (let i = 0; i < 40 && d.veil.isConnected; i++) await wait(20); staying = null; return v === 'quit' ? 'quit' : 'stay'; }); // gone before the window is put away, or it would still be fading when the window comes back
  }
  async function newKey() { // the next keys pressed; Python says whether they will do
    const q = el('p', 'ask', 'Press the keys you want: two of Win, Ctrl, Alt and Shift with a letter, a number or an F key.'), d = dialog({ title: 'Keys for this window', quick: true, body: q });
    const on = async (e) => {
      if (e.key === 'Escape' || e.key === 'Tab') return; e.preventDefault(); e.stopImmediatePropagation(); if (e.repeat) return;
      const c = /^(?:Key([A-Z])|Digit(\d)|(F\d+)|(Space))$/.exec(e.code); if (!c) return;
      const k = [e.metaKey && 'Super', e.ctrlKey && 'Ctrl', e.altKey && 'Alt', e.shiftKey && 'Shift', c[1] || c[2] || c[3] || c[4]].filter(Boolean).join('+'), r = await call('win_hotkey', k);
      if (r && r.ok) d.close(k); else q.textContent = r ? (r.why === 'taken' ? `${shown(k)} belongs to another program. Press other keys.` : 'The keys couldn\u2019t be saved.') : `${shown(k)} won\u2019t do: it takes two of Win, Ctrl, Alt and Shift, and Ctrl with Alt only together with Win. Press other keys.`;
    };
    addEventListener('keydown', on, true); const k = await d.done; removeEventListener('keydown', on, true); return k;
  }
  function partCards() {
    if (!P) return [];
    const make = () => {
      const rows = [], flip = (n, f) => async (on) => { const r = await keepSet(n, on); if (!r) again(); else if (f) f(r, on); };
      if (P.stay !== undefined) rows.push(row('Stay beside the clock when closed', toggle(P.stay, flip('win_stay', (r, on) => { P.stay = on; }), 'Stay beside the clock when closed'), 'The X only puts the window away. Off: the X ends the app.'));
      if (P.startup) rows.push(row('Start with Windows', toggle(P.startup.on, flip('win_startup', (r, on) => { P.startup = r; again(); if (r.on !== on && !r.blocked) toast('Windows didn\u2019t take this change.', { kind: 'error' }); }), 'Start with Windows'), P.startup.blocked ? 'Windows has this switched off: Task Manager, Startup apps.' : 'Starts quietly: only the icon beside the clock.'));
      if (P.hotkey) {
        const b = btn(shown(P.hotkey.key || P.hotkey.usual), 'small', async () => { const k = await newKey(); if (k) { P.hotkey = { ...P.hotkey, key: k, free: true }; again(); } }); b.title = 'Change the keys';
        rows.push(row('Show and hide from anywhere', [b, toggle(!!P.hotkey.key, async (on) => { const k = on ? P.hotkey.usual : '', r = await call('win_hotkey', k); if (r && r.ok) P.hotkey = { ...P.hotkey, key: k, free: true }; else toast(r && r.why === 'taken' ? 'Another program uses these keys.' : 'These keys couldn\u2019t be changed.', { kind: 'warn' }); again(); }, 'Show and hide from anywhere')], P.hotkey.key && !P.hotkey.free ? 'Another program uses these keys. Choose others.' : 'Works in every program, except while one fills the screen.'));
      }
      if (P.words !== undefined) rows.push(row('Mark misspelled words', toggle(P.words, flip('win_spelling', (r, on) => { P.words = on; }), 'Mark misspelled words'), 'With a word list on this PC. Right-click a marked word for help.'));
      return rows.length ? card('This app', rows) : el('i');
    };
    let c = make(); const again = () => { const n = make(); c.replaceWith(n); c = n; }, was = JSON.stringify(P);
    call('win_parts').then((p) => { if (p && JSON.stringify(p) !== was) { P = p; again(); } }); // the icon's menu may have changed it
    return c.tagName === 'I' ? [] : [c];
  }

  // o: {cards: [function giving a card], onSettings(on), beforeClose() awaited for 3 s at most before the red button closes; parts: keys [[group, [[keys, text]]]], back(),
  // settingsKey: true, search: selector or function, slash: false}. Called once, by the app's script, before it draws.
  function init(o = {}) {
    cfg = o; chrome();
    for (const s of document.querySelectorAll('svg[data-ic]')) { s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); draw(s, s.dataset.ic); }
    gear = el('button', 'iconbtn'); gear.type = 'button'; gear.id = 'gear'; name(gear, 'Settings'); gear.setAttribute('aria-pressed', 'false'); gear.append(icon('gear')); gear.onclick = () => settings(); $('.tright').append(gear);
    for (const t of document.querySelectorAll('.tabs')) { new ResizeObserver(() => fit(t)).observe(t); t.addEventListener('click', (e) => { if (e.target.closest('button')) settings(false); }, true); }
    ready(frame); ready(() => { if (has('win_parts')) { if (has('win_words')) root.spellcheck = false; call('win_parts').then((p) => { P = p; }); } });
  }
  return { init, call, callLong, ready, el, btn, icon, arrow, when, menu, dialog, confirm, toast, page, list, show, outline, pick, fit, seg, toggle, row, card, settings, fullscreen, still,
    keys, keyList, keep, kept, dragOut, stays, summoned: () => { if (cfg.search && !taken()) search(); },
    busy: () => !!(open || stack.length || sheet) }; // the app's own keys rest meanwhile
})();
