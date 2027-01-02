'use strict';
(() => {
  const { pc, words, failed, once, el, icon } = extras;
  const view = $('taste'), listBox = $('tasteList'), page = $('tasteBoard'), stage = $('tasteStage'), track = $('tasteTrack');
  const field = $('tasteField'), allField = $('tasteAllField'), VOTES = ['yes', 'no', 'maybe'];
  const many = (n, one) => n + ' ' + one + (n === 1 ? '' : 's');
  const viewer = () => meta.pc === false;   // view only: he may look
  const calm = () => M.still || matchMedia('(prefers-reduced-motion: reduce)').matches;
  let on = false, waits = 0;      // the PC has it, and how many boards wait for him
  let open = false, visit = 0;    // visit goes up at every sign-out: an answer that comes later is thrown away
  let listed = null, listRev = -1, cards = new Map(), all = false;
  let cur = null;                 // the open board: {b, rev, at, slots, thumbs, from}
  let writes = 0;                 // counts what was sent to be kept: a board read before that is old
  const drafts = new Map();       // board/picture -> written and not saved yet. Never put into storage

  function when(ms) {
    const d = new Date(ms), now = new Date(), day = t => new Date(t.getFullYear(), t.getMonth(), t.getDate()).getTime();
    const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' }).replace(/\s/g, ' '), ago = Math.round((day(now) - day(d)) / 864e5);
    if (ago === 0 || ago === 1) return (ago ? 'Yesterday ' : 'Today ') + time;
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) }) + ', ' + time;
  }
  function trouble(e, what) {   // says what went wrong; signed out: the sign-in page
    if (e && e.code === 'left') return;
    if (!e || !e.code || e.code === 'sign_in') return failed(e);
    notify(what + words(e), 'error');
  }
  // As on the PC: never cut off, never blown up soft; a tiny picture grows by whole steps
  function fit(w, h, W, H) {
    if (!(w > 0 && h > 0 && W > 0 && H > 0)) return { w: Math.max(0, Math.min(W, 160)), h: Math.max(0, Math.min(H, 120)), hard: false };
    const k = Math.min(W / w, H / h);
    if (k >= 2 && Math.max(w, h) <= 160) { const n = Math.min(8, Math.floor(k)); return { w: w * n, h: h * n, hard: true }; }
    const s = Math.min(1, k);
    return { w: Math.round(w * s), h: Math.round(h * s), hard: false };
  }

  // ------------------------------------------------------------ pictures
  // Each is asked for by its ids and kept as a blob address, two at a time, what he looks at first.
  const kept = new Map(), jobs = new Map();   // "board/picture/small" -> address; -> what is still to be fetched
  let running = 0;
  function picture(n, id, item, small, rank, ok, bad) {   // n: the element it is for; gone from the page, it isn't fetched any more
    const key = `${id}/${item}/${small ? 's' : 'f'}`;
    if (kept.has(key)) return ok(kept.get(key));
    if (!jobs.has(key)) jobs.set(key, { id, item, small, rank, tries: 0, takers: [] });
    jobs.get(key).takers.push({ n, ok, bad });
    fetchNext();
  }
  function fetchNext() {
    while (running < 2) {
      let best = null;
      for (const [key, j] of jobs) {
        if (j.on) continue;
        j.takers = j.takers.filter(t => t.n.isConnected);
        if (!j.takers.length) { jobs.delete(key); continue; }
        if (!best || j.rank() < best[1].rank()) best = [key, j];
      }
      if (!best) return;
      fetchOne(...best);
    }
  }
  async function fetchOne(key, j) {
    const mine = visit;
    running++; j.on = true;
    let blob = null, e = null;
    try { blob = await pc('taste/picture', { id: j.id, item: j.item, small: j.small }, { blob: true, ms: j.small ? 20000 : 90000 }); } catch (x) { e = x; }
    running--;
    if (mine !== visit || jobs.get(key) !== j) return fetchNext();
    if (e && e.code === 'busy' && ++j.tries < 4) { setTimeout(() => { j.on = false; fetchNext(); }, 700); return fetchNext(); }
    jobs.delete(key);
    const takers = j.takers.filter(t => t.n.isConnected);
    if (e) { if (e.code === 'sign_in') failed(e); else for (const t of takers) t.bad(e); }
    else if (takers.length) { const url = URL.createObjectURL(blob); kept.set(key, url); for (const t of takers) t.ok(url); }
    fetchNext();
  }
  function drop(test) { for (const [key, url] of [...kept]) if (test(key)) { URL.revokeObjectURL(url); kept.delete(key); } }
  function small(box, id, p, name) {   // a small picture in a box; a film without one, or one that is damaged, is an icon
    const instead = () => { for (const n of [...box.children]) if (n.localName === 'img') n.remove(); box.prepend(icon(p.film ? 'video' : 'picture')); };
    if (!p.small) return instead();
    picture(box, id, p.item || p.id, true, () => 1, url => {
      const i = el('img'); i.alt = name || ''; i.draggable = false; i.onerror = instead; i.src = url; box.prepend(i);
    }, instead);
  }

  // ------------------------------------------------------------ all boards
  const near = window.IntersectionObserver ? new IntersectionObserver(seen => {
    for (const s of seen) if (s.isIntersecting) { near.unobserve(s.target); if (s.target._fill) s.target._fill(); }
  }, { root: listBox, rootMargin: '300px' }) : null;
  function card(b) {
    const c = el('button', 't-board'), few = el('span', 't-few');
    c.type = 'button'; c.dataset.id = b.id;
    for (const p of b.pictures) { const s = el('span'); s._p = p; few.append(s); }
    c.append(few, el('b', '', b.title));
    if (!b.done) { if (b.question) c.append(el('span', 't-q', b.question)); }
    else if (b.said) c.append(el('span', 't-q', '\u201c' + b.said + '\u201d'));
    c.append(el('small', '', (b.project ? b.project + ' \u00b7 ' : '') + when(b.done ? b.changed : b.made)));
    const marks = el('span', 't-marks');
    if (b.done) { for (const v of VOTES) if (b.votes[v]) marks.append(el('i', v, b.votes[v] + ' ' + v)); }
    else marks.append(el('i', '', b.judged ? `${b.judged} of ${b.count} answered` : many(b.count, 'picture')));
    if (marks.children.length) c.append(marks);
    c.onclick = () => openBoard(b.id, c);
    c._fill = () => { c._fill = null; for (const s of few.children) small(s, b.id, s._p); };
    return c;
  }
  function drawList(e) {
    const parts = [], old = cards, fresh = [];
    if (listed) {
      const open = listed.filter(b => !b.done), done = listed.filter(b => b.done), shown = all ? done : done.slice(0, 9);
      cards = new Map();
      const grid = l => {
        const g = el('div', 't-boards');
        for (const b of l) {
          const sig = JSON.stringify(b) + when(b.done ? b.changed : b.made), was = old.get(b.id), n = was && was.sig === sig ? was.n : card(b);
          if (!was || was.n !== n) fresh.push(n);
          cards.set(b.id, { sig, n }); g.append(n);
        }
        return g;
      };
      if (!listed.length) parts.push(el('p', 'note', 'No pictures to look at yet.'));
      else if (!open.length) parts.push(el('p', 'note', 'Nothing waits for you.'));
      if (open.length) parts.push(grid(open));
      if (shown.length) parts.push(el('h3', '', 'Done'), grid(shown));
      if (shown.length < done.length) {
        const m = el('button', 'action', 'Show all ' + done.length);
        m.type = 'button'; m.style.marginTop = '12px'; m.onclick = () => { all = true; drawList(); }; parts.push(m);
      }
    } else if (e) {
      const again = el('button', 'action', 'Try again');
      again.type = 'button'; again.style.marginTop = '12px'; again.onclick = () => once(again, load);
      parts.push(el('p', 'note', 'Could not open it: ' + words(e)), again);
    } else parts.push(el('p', 'note', 'Loading\u2026'));
    const at = listBox.scrollTop;
    listBox.replaceChildren(...parts);
    listBox.scrollTop = at;
    for (const n of fresh) if (near) near.observe(n); else if (n._fill) n._fill();   // in the page by now
  }
  async function load() {
    const mine = visit, w = writes;
    let r;
    try { r = await pc('taste/boards', {}, { ms: 20000 }); } catch (e) {
      if (mine !== visit) return;
      if (e.code === 'sign_in') return failed(e);
      if (open && !listed) drawList(e); else console.warn('Taste list:', e.code || e);
      return;
    }
    if (mine !== visit || !open || w !== writes) return;   // something was answered meanwhile: the next look brings it
    listed = r.boards; listRev = r.rev;
    if (!cur) drawList();
  }

  // ------------------------------------------------------------ one board
  function openBoard(id, c) {
    const mine = visit;
    once(c, async () => {
      let r;
      try { r = await pc('taste/board', { id }, { ms: 20000 }); } catch (e) { if (mine === visit) trouble(e, 'Could not open it: '); return; }
      if (mine !== visit || !open || cur) return;   // closed meanwhile, or another one was quicker
      const from = c.getBoundingClientRect();
      build(r.board, r.rev);
      listBox.hidden = true; page.hidden = false; $('tasteBack').hidden = false;
      $('tasteTitle').textContent = r.board.title;
      go(Math.max(0, r.board.done ? 0 : r.board.items.findIndex(i => !i.verdict)), true);
      M.open(page, from, M.T.panel);
      view.focus({ preventScroll: true });
    });
  }
  function build(b, rev) {
    cur = { b, rev, at: 0, slots: [], thumbs: [] };
    const one = b.items.length < 2;
    page.classList.toggle('t-one', one);
    $('tasteAsk').textContent = b.question; $('tasteAsk').scrollTop = 0; $('tastePanel').scrollTop = 0;
    track.replaceChildren(); $('tasteStrip').replaceChildren();
    b.items.forEach((i, k) => {
      const n = el('div', 't-slot'), pic = el('div', 't-pic'), s = { n, pic, i, k, w: i.width, h: i.height, media: null };
      n.style.left = k * 100 + '%'; n.append(pic); track.append(n); cur.slots.push(s);
      const t = el('button', 't-thumb'), mark = el('i');
      t.type = 'button'; mark.hidden = true; t.append(mark); t.onclick = () => go(k);
      $('tasteStrip').append(t); cur.thumbs.push({ t, mark });
    });
    b.items.forEach((i, k) => small(cur.thumbs[k].t, b.id, i));
    $('tasteWhole').hidden = one && !b.notes.length;
    $('tasteAllForm').hidden = one || viewer(); $('tasteForm').hidden = viewer();
    page.querySelector('.t-end').hidden = viewer();
    for (const v of $('tasteVotes').children) v.disabled = viewer();
    allField.value = drafts.get(b.id + '/') || ''; typed(allField, $('tasteAllSave'));
    update(b);
  }
  function leave() {   // the board goes, and its large pictures with it
    if (!cur) return;
    const id = cur.b.id;
    for (const s of cur.slots) empty(s);
    if (view.contains(document.activeElement)) document.activeElement.blur();
    cur = null; fingers.clear(); touch = null;
    track.replaceChildren(); $('tasteStrip').replaceChildren(); $('tasteSaid').replaceChildren(); $('tasteAllSaid').replaceChildren();
    for (const n of ['tasteAsk', 'tasteName', 'tasteAbout']) $(n).textContent = '';
    field.value = allField.value = '';
    drop(key => key.startsWith(id + '/') && key.endsWith('/f'));
    page.hidden = true; listBox.hidden = false; $('tasteBack').hidden = true; $('tasteTitle').textContent = 'Taste';
  }
  function back() {
    const id = cur.b.id;
    leave(); drawList(); load();
    M.open(listBox, 'mid', M.T.mid);
    const c = cards.get(id);
    if (c && c.n.isConnected) c.n.focus({ preventScroll: true }); else view.focus({ preventScroll: true });
  }
  const item = () => cur.b.items[cur.at];
  function go(k, now) {   // to another picture of the board
    if (!cur || !cur.b.items[k]) return;
    const b = cur.b, was = cur.slots[cur.at];
    if (was.media && was.i.film && k !== cur.at) { was.media.pause(); was.media.muted = true; }
    cur.at = k; zoom = 1; px = py = 0;
    track.classList.toggle('drag', !!now || Math.abs(cur.slots.indexOf(was) - k) > 1); slide(0);   // the ones between are empty: no sliding past them
    for (const s of cur.slots) { look(s); if (Math.abs(s.k - k) <= 1) fill(s); else if (Math.abs(s.k - k) > 2) empty(s); }
    const i = item(), s = cur.slots[k];
    if (s.media && i.film && !calm()) play(s);
    $('tasteName').textContent = (b.items.length > 1 ? `${k + 1} of ${b.items.length} \u00b7 ` : '') + i.label;
    $('tasteAbout').textContent = i.about || '';
    const about = 'Say something about ' + (b.items.length < 2 ? 'it' : i.label.length > 40 ? i.label.slice(0, 39).trim() + '\u2026' : i.label);
    field.setAttribute('aria-label', about);
    field.value = drafts.get(b.id + '/' + i.id) || ''; typed(field, $('tasteSave'));
    $('tastePrev').disabled = k === 0; $('tasteNext').disabled = k === b.items.length - 1;
    $('tasteSound').hidden = !i.sound; sound();
    cur.thumbs[k].t.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    answers();
    fetchNext();
  }
  function update(b) {   // what the PC has kept
    cur.b = b;
    b.items.forEach((i, k) => { if (cur.slots[k]) cur.slots[k].i = i; });
    $('tasteAllSaid').replaceChildren(...b.notes.map(t => said(t.words, t.n)));
    if (b.notes.length) $('tasteWhole').hidden = false;
    $('tasteUndo').disabled = !b.last; $('tasteDone').classList.toggle('on', !!b.last);
    answers();
  }
  const SIGN = { yes: 'check', no: 'x' };
  function answers() {
    const i = item();
    for (const v of $('tasteVotes').children) {
      v.setAttribute('aria-pressed', String(v.dataset.v === i.verdict));
      v.setAttribute('aria-label', v.textContent + ', ' + i.label);
    }
    cur.thumbs.forEach(({ t, mark }, k) => {
      const x = cur.b.items[k], v = x.verdict;
      t.classList.toggle('on', k === cur.at); t.setAttribute('aria-current', String(k === cur.at));
      t.setAttribute('aria-label', `${k + 1}, ${x.label}${v ? ', ' + v : ''}`);
      mark.hidden = !v;
      if (v && mark.dataset.v !== v) { mark.dataset.v = v; mark.replaceChildren(SIGN[v] ? icon(SIGN[v]) : '?'); }
    });
    $('tasteSaid').replaceChildren(...i.marks.map((m, k) => said(m.words || 'Marked', m.n, k + 1)), ...i.notes.map(t => said(t.words, t.n)));
    for (const s of cur.slots) spots(s);
  }
  function said(text, n, no) {
    const li = el('li');
    if (no) li.append(el('b', '', String(no)));
    li.append(el('span', '', text));
    if (!viewer()) {
      const x = el('button', 't-round');
      x.type = 'button'; x.setAttribute('aria-label', 'Remove: ' + text); x.append(icon('x')); x.onclick = () => keep(x, 'remove', { n }); li.append(x);
    }
    return li;
  }
  function spots(s) {   // the places he marked at the PC
    const sig = JSON.stringify(s.i.marks);
    if (s.spots === sig) return;
    s.spots = sig;
    for (const n of [...s.pic.children]) if (n.classList.contains('t-spot')) n.remove();
    s.i.marks.forEach((m, k) => {
      const n = el('i', 't-spot');
      for (const [css, v] of [['left', m.x], ['top', m.y], ['width', m.w], ['height', m.h]]) n.style[css] = v * 100 + '%';
      n.append(el('b', '', String(k + 1))); s.pic.append(n);
    });
  }

  // ------------------------------------------------------------ the picture on the stage
  let zoom = 1, px = 0, py = 0;   // of the picture he looks at; px and py from the middle
  const slide = dx => { track.style.transform = `translateX(calc(${-100 * cur.at}% + ${Math.round(dx)}px))`; };
  function look(s) {   // its size, and where it is
    const W = stage.clientWidth, H = stage.clientHeight, f = fit(s.w, s.h, W, H), mine = s.k === cur.at;
    s.fw = f.w; s.fh = f.h;
    s.pic.style.width = f.w + 'px'; s.pic.style.height = f.h + 'px'; s.pic.classList.toggle('hard', f.hard);
    if (mine) {
      const mx = Math.max(0, (f.w * zoom - W) / 2), my = Math.max(0, (f.h * zoom - H) / 2);
      px = Math.min(mx, Math.max(-mx, px)); py = Math.min(my, Math.max(-my, py));
    }
    s.pic.style.transform = mine && zoom > 1 ? `translate(${px.toFixed(1)}px,${py.toFixed(1)}px) scale(${zoom.toFixed(3)})` : '';
  }
  function fill(s) {   // the small one at once, the real one over it when it is there
    if (s.full) return;
    s.full = true;
    const { i, n, pic } = s, id = cur.b.id;
    if (i.small) picture(pic, id, i.id, true, () => 0.5, url => {
      if (s.media || !s.full) return;
      const g = el('img'); g.alt = ''; g.draggable = false; g.src = url; g.onerror = () => g.remove(); s.low = g; pic.prepend(g);
    }, () => {});
    const bad = () => {
      if (!cur || s.gone || !s.full) return;
      if (s.media) { s.media.remove(); s.media = null; }
      const again = el('button', 'action', 'Try again');
      s.gone = el('div', 't-gone'); s.gone.append(el('span', '', 'Could not be shown'), again); again.type = 'button';
      again.onclick = () => { empty(s); drop(key => key === `${id}/${i.id}/f`); fill(s); };
      n.append(s.gone);
    };
    picture(pic, id, i.id, false, () => (s.k === cur.at ? 0 : 2), url => {
      if (s.media || !s.full) return;
      const m = s.media = el(i.film ? 'video' : 'img');
      if (i.film) {
        for (const a of ['muted', 'loop', 'playsinline', 'disablepictureinpicture']) m.setAttribute(a, '');
        m.muted = m.loop = m.playsInline = true; m.setAttribute('aria-label', i.label);
        m.onplay = m.onpause = () => { if (s.tip) s.tip.hidden = !m.paused; };
        s.tip = el('span', 't-play'); s.tip.append(icon('play')); n.append(s.tip);
      } else { m.alt = i.label; m.draggable = false; }
      m[i.film ? 'onloadedmetadata' : 'onload'] = () => {
        s.w = m.videoWidth || m.naturalWidth || s.w; s.h = m.videoHeight || m.naturalHeight || s.h;
        if (cur) look(s);
        if (s.low) { const low = s.low; s.low = null; low.remove(); }
      };
      m.onerror = bad;
      m.src = url;
      pic.insertBefore(m, s.low ? s.low.nextSibling || null : pic.firstChild);
      if (i.film && s.k === cur.at) { if (!calm()) play(s); sound(); }
    }, bad);
  }
  function empty(s) {   // out of sight: its memory goes back
    if (!s.full) return;
    s.full = false;
    if (s.media && s.i.film) { s.media.onerror = null; s.media.pause(); s.media.removeAttribute('src'); s.media.load(); }
    for (const n of [s.media, s.low, s.gone, s.tip]) if (n) n.remove();
    s.media = s.low = s.gone = s.tip = null;
    drop(key => key === `${cur.b.id}/${s.i.id}/f`);
  }
  function play(s) { const p = s.media.play(); if (p) p.catch(e => { if (e.name !== 'NotAllowedError' && e.name !== 'AbortError') console.warn('Taste film:', e); }); }   // not allowed without a tap, or stopped again: the play sign shows it
  function sound() {
    const m = cur.slots[cur.at].media, loud = !!m && item().film && !m.muted;
    $('tasteSound').setAttribute('aria-pressed', String(loud)); setIcon($('tasteSound'), loud ? 'sound' : 'mute');
  }
  $('tasteSound').onclick = () => { const s = cur.slots[cur.at]; if (!s.media) return; s.media.muted = !s.media.muted; if (!s.media.muted) play(s); sound(); };
  $('tastePrev').onclick = () => go(cur.at - 1);
  $('tasteNext').onclick = () => go(cur.at + 1);
  function refit() { if (cur) for (const s of cur.slots) look(s); }
  new ResizeObserver(refit).observe(stage);

  // One finger turns to the next picture, or moves a zoomed one; two zoom; two quick taps zoom in and out
  const fingers = new Map();
  let touch = null, tapAt = null;
  const mid = () => {
    const r = stage.getBoundingClientRect(), [a, b = a] = [...fingers.values()];
    return { x: (a.x + b.x) / 2 - r.left - r.width / 2, y: (a.y + b.y) / 2 - r.top - r.height / 2, d: Math.hypot(a.x - b.x, a.y - b.y) };
  };
  const zoomTo = (z, from, to) => {   // the spot under `from` lies under `to` afterwards
    const n = Math.min(8, Math.max(1, z));
    px = to.x - (from.x - px) * n / zoom; py = to.y - (from.y - py) * n / zoom; zoom = n;
    look(cur.slots[cur.at]);
  };
  const begin = () => { touch = { ...mid(), two: fingers.size > 1, kind: fingers.size > 1 ? 'zoom' : '', x0: mid().x, y0: mid().y, at: performance.now(), dx: 0, v: 0, t: performance.now() }; };
  stage.addEventListener('pointerdown', e => {
    if (!cur || e.button || e.target.closest('button') || fingers.size > 1) return;
    if (field === document.activeElement || allField === document.activeElement) document.activeElement.blur();   // the phone keyboard goes
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    try { stage.setPointerCapture(e.pointerId); } catch (x) { if (x.name !== 'NotFoundError') throw x; }   // the finger is up already
    track.classList.add('drag');
    if (fingers.size > 1) slide(0);
    begin();
  });
  stage.addEventListener('pointermove', e => {
    if (!cur || !touch || !fingers.has(e.pointerId)) return;
    fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const m = mid(), dx = m.x - touch.x0, dy = m.y - touch.y0;
    if (touch.kind === 'zoom') { if (touch.d > 0 && m.d > 0) zoomTo(zoom * m.d / touch.d, touch, m); touch.x = m.x; touch.y = m.y; touch.d = m.d; return; }
    if (!touch.kind) {
      if (Math.hypot(dx, dy) < 9) return;
      touch.kind = zoom > 1 ? 'move' : Math.abs(dx) > Math.abs(dy) ? 'turn' : 'none';
    }
    if (touch.kind === 'move') zoomTo(zoom, touch, m);
    if (touch.kind === 'turn') {
      const end = dx > 0 ? cur.at === 0 : cur.at === cur.b.items.length - 1, t = performance.now();
      if (t > touch.t) { touch.v = 0.6 * (m.x - touch.x) / (t - touch.t) + 0.4 * touch.v; touch.t = t; }
      touch.dx = dx; slide(end ? dx / 3 : dx);
    }
    touch.x = m.x; touch.y = m.y;
  });
  function lift(e) {
    if (!fingers.delete(e.pointerId) || !touch || !cur) return;
    if (fingers.size) { const was = touch.kind; begin(); if (was === 'zoom') touch.kind = 'move'; return; }   // one finger stays: it moves the picture
    const g = touch, now = performance.now(), gave = e.type === 'pointercancel';
    touch = null; track.classList.remove('drag');
    if (g.kind === 'turn') {
      const far = Math.abs(g.dx) > stage.clientWidth * 0.22, quick = Math.abs(g.v) > 0.35 && g.v * g.dx > 0 && now - g.t < 90;
      const to = cur.at - Math.sign(g.dx);
      if (!gave && (far || quick) && cur.b.items[to]) go(to); else slide(0);
    } else if (zoom > 1 && zoom < 1.05) { zoom = 1; look(cur.slots[cur.at]); }
    if (g.kind || gave || now - g.at > 350) { tapAt = null; return; }
    const s = cur.slots[cur.at];
    if (s.media && s.i.film) { if (s.media.paused) play(s); else s.media.pause(); }
    if (tapAt && now - tapAt.t < 330 && Math.hypot(tapAt.x - g.x0, tapAt.y - g.y0) < 40) {
      const p = { x: g.x0, y: g.y0 };
      if (zoom > 1) { zoom = 1; look(s); } else zoomTo(2.5, p, p);
      tapAt = null;
    } else tapAt = { t: now, x: g.x0, y: g.y0 };
  }
  for (const t of ['pointerup', 'pointercancel']) stage.addEventListener(t, lift);

  // ------------------------------------------------------------ what he says. One after the other, in the order of his taps
  let line = Promise.resolve();
  function send(name, id, more = {}) {
    const mine = visit;
    const job = line.then(async () => {
      if (mine !== visit) throw Object.assign(new Error('taste'), { code: 'left' });
      const m = typeof more === 'function' ? more() : more;   // asked now, when its turn has come
      if (!m) return;
      writes++;
      const r = await pc('taste/' + name, { id, ...m }, { ms: 20000 });
      writes++;
      if (mine !== visit) throw Object.assign(new Error('taste'), { code: 'left' });
      if (cur && cur.b.id === id) { cur.rev = r.rev; update(r.board); }
    });
    line = job.catch(() => {});   // the next one goes out anyway; whoever sent this one gets its error
    return job;
  }
  const keep = (b, name, more, id = cur.b.id) => once(b, async () => { try { await send(name, id, more); } catch (e) { trouble(e, 'Not saved: '); } });
  for (const v of $('tasteVotes').children) v.onclick = () => {   // the lit one again: taken back
    if (!cur || viewer()) return;
    keep(v, 'judge', { item: item().id, verdict: item().verdict === v.dataset.v ? '' : v.dataset.v });
  };
  $('tasteUndo').onclick = e => {   // the newest line he sees when its turn comes; the PC may have a newer one
    if (!cur) return;
    const id = cur.b.id;
    keep(e.currentTarget, 'undo', () => cur && cur.b.id === id && cur.b.last && { n: cur.b.last });
  };

  function typed(f, b) {   // Save is there for something to save, and the box is as high as its text
    b.disabled = !f.value.trim();
    f.style.height = ''; if (f.value && f.scrollHeight > 46) f.style.height = f.scrollHeight + 'px';
  }
  for (const [f, form, b, about] of [[field, 'tasteForm', 'tasteSave', () => item().id], [allField, 'tasteAllForm', 'tasteAllSave', () => '']]) {
    const save = () => {
      if (!cur || viewer()) return;
      const id = cur.b.id, to = about(), key = id + '/' + to, text = f.value;
      if (!text.trim()) return;
      once($(b), async () => {
        try { await send('say', id, { about: to, words: text.trim() }); } catch (e) { return trouble(e, 'Not saved: '); }   // it stays in the box
        if (drafts.get(key) !== text) return;   // he went on writing meanwhile
        drafts.delete(key);
        if (cur && cur.b.id === id && about() === to) { f.value = ''; typed(f, $(b)); f.blur(); }
      });
    };
    f.addEventListener('input', () => { if (!cur) return; drafts.set(cur.b.id + '/' + about(), f.value); typed(f, $(b)); });
    f.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); save(); } });
    f.addEventListener('focus', () => setTimeout(() => { if (document.activeElement === f) f.scrollIntoView({ block: 'nearest' }); }, 350));
    $(form).addEventListener('submit', e => { e.preventDefault(); save(); });
  }
  // A tap on a button keeps the phone keyboard up, so the button stays under the finger
  page.addEventListener('mousedown', e => { if (e.target.closest('button') && (document.activeElement === field || document.activeElement === allField)) e.preventDefault(); });
  $('tasteDone').onclick = e => {   // a sentence he wrote and did not save yet counts too
    if (!cur) return;
    const id = cur.b.id, ids = [...cur.b.items.map(i => i.id), ''];
    once(e.currentTarget, async () => {
      try {
        for (const to of ids) {
          const key = id + '/' + to, text = drafts.get(key);
          if (!text || !text.trim()) continue;
          await send('say', id, { about: to, words: text.trim() });
          if (drafts.get(key) === text) drafts.delete(key);
        }
        await send('done', id);
      } catch (x) {
        if (cur && cur.b.id === id) { field.value = drafts.get(id + '/' + item().id) || ''; allField.value = drafts.get(id + '/') || ''; typed(field, $('tasteSave')); typed(allField, $('tasteAllSave')); }
        return trouble(x, 'Not saved: ');
      }
      if (cur && cur.b.id === id) back();
    });
  };

  // ------------------------------------------------------------ in and out
  const home = () => ($('tasteBtn').offsetWidth ? $('tasteBtn') : $('moreBtn'));   // a small phone has it in Settings only
  function enter() {
    if (open) return;
    closeSheets(); endGesture(); stopMomentum();
    if (typing) kb.blur();
    open = true; all = false;
    leave(); drawList(); listBox.scrollTop = 0;
    root.classList.add('tasting'); $('tasteBtn').setAttribute('aria-expanded', 'true');
    M.open(view, home(), M.T.panel);
    view.focus({ preventScroll: true });
    load(); look4news(4000);
  }
  function exit() {
    if (!open) return;
    const had = view.contains(document.activeElement);
    if (had) document.activeElement.blur();
    open = false; root.classList.remove('tasting'); $('tasteBtn').setAttribute('aria-expanded', 'false');
    for (const s of cur ? cur.slots : []) if (s.media && s.i.film) s.media.pause();
    M.close(view, home(), () => { leave(); jobs.clear(); drop(() => true); listed = null; cards = new Map(); listBox.replaceChildren(); });
    if (had && !$('view').hidden) home().focus({ preventScroll: true });
    entry();
  }
  $('tasteBtn').onclick = $('tasteRow').onclick = enter;
  $('tasteClose').onclick = exit;
  $('tasteBack').onclick = () => { if (cur) back(); };
  view.addEventListener('keydown', e => {   // a keyboard on the phone
    if (e.isComposing) return;
    const writes = /^(INPUT|TEXTAREA)$/.test(e.target.tagName);
    if (e.key === 'Escape') { e.preventDefault(); if (writes) e.target.blur(); else if (cur) back(); else exit(); }
    else if (cur && !writes && /^Arrow(Left|Right)$/.test(e.key)) { e.preventDefault(); go(cur.at + (e.key === 'ArrowLeft' ? -1 : 1)); }
  });

  function entry() {
    const text = waits ? many(waits, 'board') + ' to look at' : 'Nothing waits for you';
    // In the bar only while a board waits: the bar is full without it. In Settings always
    $('tasteRow').hidden = !on;
    if ($('tasteBtn').hidden === !!waits) { $('tasteBtn').hidden = !waits; root.classList.toggle('t-eight', !!waits); }
    $('tasteNum').hidden = !waits; $('tasteNum').textContent = waits > 99 ? '99+' : String(waits);
    $('tasteBtn').setAttribute('aria-label', 'Taste' + (waits ? ', ' + text : ''));
    $('tasteNote').textContent = text;
  }

  // ------------------------------------------------------------ news: one small question now and then, while the page is seen
  let timer = 0, asking = false, missed = false;   // missed: the last question got no answer
  function look4news(ms) { clearTimeout(timer); timer = setTimeout(news, ms); }
  async function news() {
    clearTimeout(timer); timer = 0;
    if (asking || document.hidden || $('view').hidden || meta.pc === undefined) return;   // the next meta or a look at the page starts it again
    const mine = visit;
    asking = true;
    try {
      const s = await pc('taste/state');
      if (mine === visit) {
        if (s.on !== on || (s.open || 0) !== waits) { on = !!s.on; waits = on ? s.open || 0 : 0; if (!open) entry(); }
        if (open && on && cur && s.rev !== cur.rev) {
          const w = writes, id = cur.b.id, r = await pc('taste/board', { id }, { ms: 20000 });
          if (mine === visit && w === writes && cur && cur.b.id === id) { cur.rev = r.rev; update(r.board); }
        } else if (open && on && !cur && s.rev !== listRev) await load();
      }
      missed = false;
    } catch (e) {
      console.warn('Taste:', e.code || e);
      if (open && !missed && mine === visit) trouble(e, 'Can\u2019t look for changes: ');
      missed = open;
    }
    asking = false;
    if (!timer) look4news(open ? 4000 : on ? 20000 : 60000);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden) news(); });

  const before = { meta: extras.meta, signedOut: extras.signedOut };
  extras.meta = () => { before.meta(); if (!timer) news(); };
  extras.signedOut = byHand => {   // nothing of it stays on the page. What he was writing does, unless he signed out himself
    before.signedOut(byHand);
    visit++; clearTimeout(timer); timer = 0;
    on = false; waits = 0;
    if (open) exit();
    entry();
    if (byHand) drafts.clear();
  };
  if (meta.t) extras.meta();
})();
