'use strict';
// The window's page. Python hands it one state after another (window.tether.show); it draws them as text, never as
// markup, and sends back one of a fixed list of actions. PIN, QR rows and address live here only while it is on.
// Title bar, theme, Settings, dialog, toasts and motion are the suite kit's (Suite, suite.js).
(() => {
  const $ = (id) => document.getElementById(id);
  const { el, call } = Suite;
  const put = (n, t) => { if (n.textContent !== t) n.textContent = t; };
  const hide = (n, on) => { if (n.hidden !== !!on) n.hidden = !!on; };
  const str = (v, max = 300) => (typeof v === 'string' ? (v.length > max ? v.slice(0, max - 1) + '\u2026' : v) : '');
  const portOf = (v) => (Number.isInteger(v) && v > 0 && v < 65536 ? v : 0);
  const failed = (r) => !r || r.ok === false; // null: no answer

  // ---- words
  function since(sec) {
    if (typeof sec !== 'number' || !(sec > 0) || Number.isNaN(new Date(sec * 1000).getTime())) return '';
    return Suite.when(sec);
  }
  const list = (a) => (a.length < 2 ? a.join('') : a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1]);
  function connected(names) { // "Your iPhone is connected." / "2 iPhones and an iPad are connected."
    const many = new Map();
    for (const n of names) { const k = str(n, 40).trim() || 'Browser'; many.set(k, (many.get(k) || 0) + 1); }
    const known = { iPhone: ['iPhone', 'iPhones', 'an iPhone'], iPad: ['iPad', 'iPads', 'an iPad'], Android: ['Android phone', 'Android phones', 'an Android phone'], Browser: ['browser', 'browsers', 'a browser'] };
    const kinds = [...many];
    if (!kinds.length) return 'A phone is connected.';
    if (kinds.length === 1 && kinds[0][1] === 1) {
      const n = kinds[0][0];
      return (n === 'Browser' ? 'A browser' : known[n] ? 'Your ' + known[n][0] : n) + ' is connected.';
    }
    const t = list(kinds.map(([n, c]) => { const k = known[n] || [n, n, n]; return c > 1 ? c + ' ' + k[1] : k[2]; }));
    return t[0].toUpperCase() + t.slice(1) + ' are connected.';
  }
  const FAIL = {
    no_screen: 'It can\u2019t read this PC\u2019s screen. Unlock the PC, check that a display is on, then turn it on again.',
    ports: 'Every port it can use is taken by other programs. Close one of them or restart the PC, then turn it on again.',
    libraries: 'Some of the parts it needs are missing. Run its start file once, \u201cStart PhoneRemote.bat\u201d in its folder, then turn it on again.',
    certificate: 'It couldn\u2019t make or read its certificate, so the connection wouldn\u2019t be private. Turn it on again.',
    cert_place: 'It was opened from inside another app, where it can\u2019t reach this PC\u2019s certificate. Close this window, then double-click its shortcut in its folder. Once is enough.',
    cert_read: 'Windows didn\u2019t let it open this PC\u2019s certificate files. Nothing was replaced. Restart the PC, then turn it on again.',
    other: 'It stopped because of a problem. Turn it on again.',
  };
  const FOLDER = { text: 'Open the folder', run: async () => { if (failed(await call('open_folder'))) toast('Could not open the folder, try again', 'error'); } };
  const WALL = 'Open Windows Security, then Firewall & network protection, then Allow an app through firewall, and tick Private beside Python.';
  function notices(s) {
    const out = [], c = s.codes;
    if (s.fail && s.status === 'off') {
      const known = Object.hasOwn(FAIL, s.fail.why) && s.fail.why !== 'other'; // these always say what to do
      out.push({ k: 'bad', text: known ? FAIL[s.fail.why] : str(s.fail.text).trim() || FAIL.other, act: /^(libraries|cert_place)$/.test(s.fail.why) ? FOLDER : null });
    }
    const ports = s.others.map((o) => portOf(o && o.port)).filter(Boolean);
    if (ports.length) out.push({ k: 'info', text: (s.name || 'Another copy') + ' is already running in another window (' + (ports.length > 1 ? 'ports ' : 'port ') + list(ports.map(String)) + '). I left it alone.' });
    if (s.status !== 'on') return out;
    if (s.net && !s.net.ok) {
      const n = str(s.net.name, 60).trim();
      out.push({ k: 'warn', text: s.net.why === 'loopback' ? 'This address only works on this PC. Connect the PC to the Wi-Fi your phone uses, then turn this off and on again.'
        : s.net.why === 'no_wifi' ? 'This PC\u2019s Wi-Fi isn\u2019t connected, so this is its cable\u2019s address. If your phone can\u2019t open it, connect the PC to the Wi-Fi your phone uses.'
        : s.net.why === 'not_home' ? 'Your phone may not reach this address' + (n ? ', because it belongs to the network \u201c' + n + '\u201d' : '') + '. Connect this PC to the Wi-Fi your phone uses.'
        : 'This PC has no network connection, so your phone can\u2019t reach it. Connect the PC to the Wi-Fi your phone uses.' });
    }
    if (c && c.newCa && !/^http:/i.test(c.url)) out.push({ k: 'warn', text: 'This PC has a new certificate, because the old one was damaged. Your phone warns until you set it up again: see \u201cStop the warning for good\u201d below.' });
    if (c && portOf(c.movedFrom)) out.push({ k: 'info', text: 'Port ' + c.movedFrom + ' is used by another program, so this runs on port ' + c.port + '. If the page doesn\u2019t load on your phone, allow port ' + c.port + ' in Windows Firewall. ' + WALL });
    if (s.guard && s.guard.unread) out.push({ k: 'warn', text: 'Windows didn\u2019t say which networks this PC is on, so for now only phones with a usual home address (such as 192.168\u2026) get in. It keeps looking.' });
    const stranger = s.guard ? str(s.guard.outside, 60) : '';
    if (stranger) out.push({ k: 'warn', text: 'A device outside your home network (' + stranger + ') tried to open this and was turned away. If that wasn\u2019t you, check that your router doesn\u2019t pass port ' + ((c && c.port) || 'numbers') + ' on to this PC.' });
    if (c && /^http:/i.test(c.url)) out.push({ k: 'warn', text: 'This connection is not encrypted. Anyone on the same Wi-Fi could read what you send.' });
    return out;
  }

  // ---- the state
  const OFF = { status: 'off', codes: null, net: null, phones: [], away: 0, absent: [], ask: false, guard: null, fail: null, others: [], version: '', name: '' };
  let S = OFF, shows = 0, pending = '', first = true, said = '';
  function clean(raw) { // what Python says, with anything missing or odd made harmless
    const o = raw && typeof raw === 'object' ? raw : {};
    const status = ['off', 'starting', 'on', 'stopping'].includes(o.status) ? o.status : 'off';
    const c = status === 'on' && o.codes && typeof o.codes === 'object' ? o.codes : null;
    const obj = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : null);
    return {
      status, ask: status === 'off' && o.ask === true, guard: obj(o.guard), net: obj(o.net), fail: obj(o.fail), version: str(o.version, 20), name: str(o.name, 40),
      phones: status === 'on' && Array.isArray(o.phones) ? o.phones.filter((p) => obj(p) && typeof p.id === 'string') : [],
      absent: status === 'on' && Array.isArray(o.absent) ? o.absent.filter((p) => obj(p) && typeof p.id === 'string') : [],
      away: status === 'on' && Number.isInteger(o.away) && o.away > 0 ? o.away : 0,
      others: Array.isArray(o.others) ? o.others : [],
      codes: c && { pin: str(String(c.pin ?? ''), 64), digits: c.digits, url: str(c.url, 200), qr: c.qr, finger: str(c.finger, 200), port: portOf(c.port), movedFrom: c.movedFrom, viewOnly: c.viewOnly === true, newCa: c.newCa === true },
    };
  }

  // the QR code: whole device pixels per square, dark on white in both themes, 4 squares of white around it
  function goodQR(rows) {
    return Array.isArray(rows) && rows.length >= 21 && rows.length <= 177 && rows.every((r) => typeof r === 'string' && r.length === rows.length && /^[01]+$/.test(r));
  }
  let codesOpen = false; // the codes unfolded while a phone is connected
  let lastRoom = 326; // as at first; Settings lies over the page: then the code is drawn for the room it had
  function drawQR() {
    const c = $('qr'), rows = S.codes && S.codes.qr, ok = goodQR(rows), room = $('codes').clientWidth || lastRoom;
    const under = room < 240; $('codes').classList.toggle('under', under); // large text: the PIN stands under the code, beside it the code gets too small for a camera
    hide(c, !ok); hide($('noqr'), ok || !S.codes);
    if (!ok) { c.width = c.height = 0; c.style.width = c.style.height = ''; return; }
    const dpr = window.devicePixelRatio || 1, all = rows.length + 8;
    lastRoom = room;
    const want = under ? Math.min(room, 248) : Math.min(Math.max(180, Math.min(248, room * .55)), Math.max(120, room - 82));
    const m = Math.max(2, Math.floor(want * dpr / all + .02)), side = m * all;
    if (c.width === side && c._rows === rows.join('')) return;
    c.width = c.height = side; c.style.width = c.style.height = side / dpr + 'px'; c._rows = rows.join('');
    const g = c.getContext('2d');
    g.fillStyle = '#fff'; g.fillRect(0, 0, side, side); g.fillStyle = '#000';
    rows.forEach((r, y) => { for (let x = 0; x < r.length; x++) if (r[x] === '1') g.fillRect((x + 4) * m, (y + 4) * m, m, m); });
  }
  function snapQR() { // onto whole device pixels: a code that starts between two of them is redrawn soft, a row short
    const c = $('qr'); if (!c.width) return;
    c.style.left = c.style.top = '0px';
    const r = c.getBoundingClientRect(), dpr = window.devicePixelRatio || 1, off = (v) => (Math.round(v * dpr) - v * dpr) / dpr + 'px';
    c.style.left = off(r.left); c.style.top = off(r.top + $('scroller').scrollTop);
  }
  function wipe() { // nothing of the codes stays behind in the page
    const c = $('qr'); c.width = c.height = 0; c._rows = ''; c.style.width = c.style.height = ''; c.removeAttribute('aria-label');
    for (const id of ['pin', 'url', 'finger', 'firewall', 'codehint', 'nethint']) $(id).textContent = '';
    $('phones').textContent = ''; rows.clear();
  }

  function drawFold() { // with a phone connected the codes are one line, until they are asked for
    const folds = S.phones.length > 0, body = $('codebody'), had = body.contains(document.activeElement);
    if (!folds) codesOpen = false;
    $('codecard').classList.toggle('folds', folds); hide($('another'), !folds); hide(body, folds && !codesOpen);
    $('another').setAttribute('aria-expanded', String(codesOpen));
    if (had && body.hidden) $('another').focus({ preventScroll: true });
  }
  function openCodes(open) {
    if (codesOpen === open || !S.phones.length) return;
    codesOpen = open; $('another').setAttribute('aria-expanded', String(open));
    if (open) { $('codebody').hidden = false; drawQR(); $('codebody').hidden = true; }
    Suite.show($('codebody'), open); if (open) { snapQR(); setTimeout(snapQR, 480); }
  }
  $('another').onclick = () => openCodes(!codesOpen);
  const noNet = () => !!S.net && !S.net.ok && S.net.why === 'none'; // the codes would lead nowhere
  function drawCodes() {
    const c = S.codes, tls = !!c && !/^http:/i.test(c.url), none = noNet();
    drawFold();
    hide($('codes'), !c || none); hide($('url').closest('.addr'), !c || none);
    drawQR();
    hide($('viewonly'), !c || !c.viewOnly);
    if (!c) { put($('codehint'), 'Making a new PIN and QR code.'); hide($('nethint'), true); $('pin').textContent = ''; $('url').textContent = ''; $('finger').textContent = ''; return; }
    $('qr').setAttribute('aria-label', 'QR code. Scan it with your phone\u2019s camera to open the page and sign in.');
    put($('codehint'), none ? 'The code appears here once this PC is on a network.' : 'Scan this with your phone\u2019s camera.');
    const pin = $('pin'), half = Math.ceil(c.pin.length / 2), parts = c.pin.length > 5 ? [c.pin.slice(0, half), c.pin.slice(half)] : [c.pin];
    if ([...pin.querySelectorAll('.g')].map((n) => n.textContent).join('') !== c.pin) {
      pin.textContent = '';
      pin.append(el('span', 'sr', parts.map((p) => [...p].join(' ')).join(', ')));
      for (const p of parts) { const g = el('span', 'g', p); g.setAttribute('aria-hidden', 'true'); pin.append(g); }
    }
    pin.classList.toggle('long', c.pin.length > 12);
    put($('url'), c.url);
    const net = S.net && S.net.ok && !S.phones.length ? str(S.net.name, 60).trim() : '';
    put($('nethint'), net ? 'Your phone needs to be on the same network: ' + net + '.' : ''); hide($('nethint'), !net);
    const hex = c.finger.replace(/^sha-?256\W*/i, '').replace(/[^0-9a-f]/gi, '').toUpperCase(), f = $('finger');
    if (f.textContent.replace(/[^0-9A-F]/g, '') !== hex) {
      f.textContent = '';
      const two = hex.match(/../g) || [];
      for (let i = 0; i < two.length; i += 8) f.append(el('span', '', two.slice(i, i + 8).join(' ') + (i + 8 < two.length ? ' ' : '')));
    }
    hide($('help').querySelector('.tls'), !tls);
    hide(f, !hex);
    put($('firewall'), 'The page doesn\u2019t load? Check that both are on the same Wi-Fi, and that Windows Firewall lets port ' + (c.port || 'of this address') + ' in. ' + WALL);
  }

  const PIC = { iPhone: 'phone', Android: 'phone', iPad: 'tablet' };
  const rows = new Map();
  function phoneRow(p) {
    const li = el('li'), pic = Suite.icon(Object.hasOwn(PIC, p.name) ? PIC[p.name] : 'monitor');
    const text = el('div', 'grow'), name = el('b'), at = el('span', 'hint'), who = el('p'), info = el('p', 'hint'), b = el('button', 'btn small', 'Disconnect'), long = el('span', 'long'), short = el('span', 'short nobr'), doing = el('span'), when = el('span', 'nobr'); // .nobr: a date never breaks at its hyphens
    b.type = 'button'; who.append(name, ' ', at); long.append(doing, when); info.append(long, short); text.append(who, info); li.append(pic, text, b);
    const k = { li, name, at, doing, when, short, b, word: str(p.name, 40) || 'Browser', busy: false };
    b.onclick = async () => {
      if (k.busy) return;
      k.busy = true; b.setAttribute('aria-disabled', 'true');
      if (failed(await call('disconnect', p.id))) toast('Could not disconnect ' + k.word + ', try again', 'error');
      else k.asked = true;
      setTimeout(() => { k.busy = false; b.removeAttribute('aria-disabled'); }, 4000);
    };
    return k;
  }
  const moved = (box, moving, change) => (moving ? Suite.list(box, change) : change()); // what stays slides, what is new opens
  function drawPhones(moving, tell) {
    const all = [...S.phones.map((p) => [p, true]), ...S.absent.map((p) => [p, false])]; // those that are away stand below, in grey
    const ul = $('phones'), now = new Set(all.map(([p]) => p.id)), news = [];
    let focusLost = false;
    moved(ul, moving, () => {
      let at = null;
      for (const [p, here] of all) {
        let k = rows.get(p.id); const fresh = !k || k.here !== here;
        if (!k) { k = phoneRow(p); rows.set(p.id, k); }
        const place = at ? at.nextSibling : ul.firstChild; if (place !== k.li) ul.insertBefore(k.li, place);
        at = k.li; k.here = here; k.li.classList.toggle('gone', !here);
        const t = since(p.since), ip = str(p.ip, 60), is = !here ? 'Away' : p.watching ? 'Watching' : 'Connected';
        put(k.name, k.word); put(k.at, ip); put(k.doing, is + (t ? ' since ' : '')); put(k.when, t);
        put(k.short, here ? t || is : is); // in a narrow window
        k.b.setAttribute('aria-label', 'Disconnect ' + k.word + (ip ? ' at ' + ip : ''));
        if (fresh && tell) news.push(k.word + (here ? ' connected.' : ' is away.'));
      }
      for (const [id, k] of rows) if (!now.has(id)) {
        if (k.li.contains(document.activeElement)) focusLost = true;
        rows.delete(id); k.li.remove();
        if (k.asked && tell) toast(k.word + ' disconnected, PIN and QR code are new'); // the message is read aloud itself
        else news.push(k.word + ' disconnected.');
      }
    });
    if (focusLost) { const n = ul.querySelector('button'); (n || $('phoneh')).focus({ preventScroll: true }); }
    const n = S.phones.length, m = S.away;
    put($('phoneh'), n > 1 ? n + ' connected' : 'Connected');
    put($('nophone'), m ? 'No phone is connected right now.' : 'No phone is connected yet.');
    put($('away'), m ? (m > 1 ? m : 'One') + (n ? ' more' : '') + (m > 1 ? ' phones are' : ' phone is') + ' still signed in and can come back without the PIN.' : '');
    put($('alloff'), m ? 'Disconnect all, also those away' : 'Disconnect all');
    hide($('nophone'), n); hide($('away'), !m); hide($('newcodes'), !n && !m); hide($('alloff'), n + m < 2);
    return news;
  }

  const notes = new Map(); // text -> its tile
  function drawNotes(moving) {
    const at = $('notes'), want = notices(S), on = !$('onview').hidden;
    if (on !== $('onview').contains(at)) (on ? $('codecard') : $('shell').querySelector('.titlerow')).after(at); // on: below the codes
    const fresh = want.map((w) => w.text).filter((t) => !notes.has(t)), old = notes.size;
    if (!fresh.length && old === want.length) return [];
    moved(at, moving && old > 0, () => {
      for (const [t, d] of notes) if (!want.some((w) => w.text === t)) { d.remove(); notes.delete(t); }
      for (const w of want) {
        let d = notes.get(w.text);
        if (!d) { d = el('div', 'notice copyable', w.text); if (w.act) d.append(Suite.btn(w.act.text, 'small', w.act.run)); notes.set(w.text, d); }
        d.dataset.k = w.k; at.append(d);
      }
      hide(at, !want.length);
    });
    return fresh;
  }

  // what the screen says; a press shows its effect at once, before Python answers
  const shown = () => (pending === 'on' && S.status === 'off' ? 'starting' : pending === 'off' && (S.status === 'on' || S.status === 'starting') ? 'stopping' : S.status);
  function draw() {
    const st = shown(), name = S.name, moving = !first && !setup, on = st === 'on', was = document.body.dataset.view, view = on ? 'on' : 'off', turned = !first && was !== view;
    const [head, badge, kind] = { off: ['is off', 'Off', ''], starting: ['is starting', 'Starting\u2026', 'info'], on: ['is on', 'On', 'ok'], stopping: ['is turning off', 'Turning off\u2026', 'info'] }[st];
    const inside = $(was === 'on' ? 'onview' : 'offcard').contains(document.activeElement) || $('foot').contains(document.activeElement);
    const title = name ? name + ' ' + head : badge;
    put($('head'), title); if (document.title !== name) document.title = name; // the kit's words use it as the name
    const n = on ? S.phones.length : 0;
    put($('badge'), n ? 'On \u00b7 ' + n + ' connected' : badge); $('badge').dataset.k = kind;
    document.body.dataset.view = view;
    const news = first || said === st ? [] : [title + '.' + (on && !noNet() ? ' The PIN and QR code are on the screen.' : '')];
    said = st;
    const fill = () => {
      hide($('offcard'), on); hide($('onview'), !on);
      if (!on || setup) hide($('foot'), true); else if (turned && moving) Suite.show($('foot'), true); else hide($('foot'), false);
      const busy = st === 'starting' || st === 'stopping', b = $('on');
      put($('onword'), st === 'starting' ? 'Starting\u2026' : st === 'stopping' ? 'Turning off\u2026' : 'Turn on');
      if (busy) { b.setAttribute('aria-disabled', 'true'); b.setAttribute('aria-busy', 'true'); } else { b.removeAttribute('aria-disabled'); b.removeAttribute('aria-busy'); }
      hide($('cancel'), st !== 'starting');
      put($('offline'), st === 'starting' ? 'This takes a few seconds.' : st === 'stopping' ? 'Phones are being disconnected.' : 'Your phone can\u2019t connect while this is off.');
      const stay = moving && !turned;
      if (on) { drawCodes(); news.push(...drawPhones(stay, !first && !turned)); } else { wipe(); if (turned) fold(false, true); }
      const more = drawNotes(stay); if (!first || S.fail) news.push(...more);
      if (on) { snapQR(); if (moving) setTimeout(snapQR, 480); } // before anything moves, and once it all stands
      if (turned && !setup) $('scroller').scrollTop = 0;
    };
    if (!moving) fill(); else if (turned) Suite.page(fill, $('scroller')); else Suite.list($(on ? 'onview' : 'shell'), fill);
    if (turned && inside && !setup) $('head').focus({ preventScroll: true });
    if (question && !closing) { if (st === 'off') endQuestion(); else if (on) put(question.text, S.phones.length ? connected(S.phones.map((p) => p.name)) : 'No phone is connected any more.'); }
    if (news.length) put($('say'), news.join(' '));
    first = false; drawAsk();
  }
  function show(raw) {
    shows++;
    const n = clean(raw);
    if (n.status !== S.status) pending = '';
    S = n; draw();
    for (const f of [...waits]) f();
  }
  async function sync() { // asks for the state; an answer older than what Python has pushed since is not used
    const at = shows, s = await call('state');
    if (s && typeof s === 'object' && s.status && at === shows) show(s);
  }

  // ---- buttons
  async function power(want) {
    if (want === 'on' ? shown() !== 'off' : !['on', 'starting'].includes(shown())) return;
    pending = want; draw();
    const r = await call(want === 'on' ? 'turn_on' : 'turn_off');
    if (pending !== want) return;
    if (failed(r)) await sync(); // perhaps a question comes first
    if (failed(r)) { pending = ''; draw(); if (S.ask) return; toast(want === 'on' ? 'Could not turn on, try again' : 'Could not turn off, try again', 'error'); return; }
    setTimeout(() => { if (pending === want) { pending = ''; sync(); draw(); } }, 1500); // Python has said nothing: show what is true
  }
  $('on').onclick = () => power('on');
  $('off').onclick = $('cancel').onclick = () => power('off');
  $('alloff').onclick = async () => {
    const b = $('alloff'); if (b.hasAttribute('aria-disabled')) return;
    b.setAttribute('aria-disabled', 'true');
    if (failed(await call('disconnect_all'))) toast('Could not disconnect the phones, try again', 'error');
    else toast('All phones disconnected, PIN and QR code are new');
    setTimeout(() => b.removeAttribute('aria-disabled'), 1500);
  };
  function copier(b, what, word) {
    let t = 0;
    b.onclick = async () => {
      const r = await call('copy', what);
      if (failed(r)) { toast('Could not copy, try again', 'error'); return; }
      put(b, 'Copied'); put($('say'), word + ' copied.');
      clearTimeout(t); t = setTimeout(() => put(b, 'Copy'), 1800);
    };
  }
  copier($('copypin'), 'pin', 'PIN'); copier($('copyurl'), 'address', 'Address');
  function fold(open, now) {
    const h = $('help'), b = $('helpbtn'); if ((b.getAttribute('aria-expanded') === 'true') === open) return;
    b.setAttribute('aria-expanded', String(open));
    if (now) h.hidden = true; else Suite.show(h, open);
  }
  $('helpbtn').onclick = () => fold($('helpbtn').getAttribute('aria-expanded') !== 'true');
  let told = []; // the messages on the screen
  function toast(text, kind = 'ok') { const t = Suite.toast(text, { kind }); if (t) told = [...told.filter((x) => x.el.isConnected), t]; }

  // ---- the question before it is turned on for the first time (tether/consent.py has the words and keeps the answer)
  const ASK = window.TETHER_ASK; let asking = null;
  function drawAsk() {
    if (!S.ask) { const box = asking; asking = null; if (box) box.close(); return; }
    if (asking || !ASK) return;
    const text = el('p', 'ask', ASK.text), no = Suite.btn(ASK.no, '', () => box.close()), yes = Suite.btn(ASK.yes, '', async () => {
      if (yes.hasAttribute('aria-disabled')) return;
      yes.setAttribute('aria-disabled', 'true');
      if (failed(await call('agree'))) { yes.removeAttribute('aria-disabled'); toast('Could not keep your answer, try again', 'error'); }
    });
    text.id = 'agreep'; yes.id = 'agreeyes'; no.id = 'agreeno'; no.autofocus = true;
    const box = asking = Suite.dialog({ title: 'Who uses this PC?', quick: true, body: text, foot: [no, yes] });
    box.el.id = 'agree'; box.el.setAttribute('aria-describedby', 'agreep');
    box.done.then(() => { if (asking !== box) return; asking = null; S.ask = false; call('decline'); }); // closed without a yes
  }

  const waits = new Set(); let closing = false, question = null; // question: {box, text, yes}
  const held = (q) => q.yes.hasAttribute('aria-disabled'); // "yes" is under way: nothing calls the question off
  const hold = (q, on) => { for (const b of q.box.el.querySelectorAll('button')) if (on) b.setAttribute('aria-disabled', 'true'); else b.removeAttribute('aria-disabled'); };
  function endQuestion() { const q = question; question = null; if (q) q.box.close(); }
  function askClose(names) {
    if (closing) return true;
    const a = Array.isArray(names) ? names : names ? [names] : S.phones.map((p) => p.name);
    if (!question) {
      for (const t of told) t.shut(); told = [];
      const text = el('p', 'ask'), yes = Suite.btn('', 'danger', askYes), no = Suite.btn('Keep it on', '', () => { if (!held(q)) endQuestion(); }), q = { text, yes };
      text.id = 'askp'; yes.id = 'askyes'; no.id = 'askno';
      q.box = Suite.dialog({ title: 'Turn off and close?', quick: true, mayClose: () => !held(q), body: text, foot: [no, yes] });
      q.box.el.id = 'ask'; q.box.el.setAttribute('aria-describedby', 'askp');
      q.box.done.then(() => { if (question === q) question = null; });
      question = q;
    }
    put(question.text, connected(a)); put(question.yes, 'Turn off and close'); hold(question, false);
    return true;
  }
  async function askYes() {
    const q = question; if (closing || !q || held(q)) return;
    closing = true;
    put(q.yes, 'Turning off\u2026'); hold(q, true);
    if (S.status !== 'off') {
      const off = new Promise((r) => { const f = () => { if (S.status === 'off') { waits.delete(f); r(); } }; waits.add(f); setTimeout(() => { waits.delete(f); r(); }, 11000); });
      await call('turn_off'); if (S.status !== 'off') sync();
      await off;
    }
    closing = false; // from here on Python may ask again, if a phone is still there
    await call('quit'); // not win_close: that may only put the window away
    setTimeout(() => { if (question === q && held(q)) { endQuestion(); toast('Could not close, try again', 'error'); } }, 6000);
  }

  // ---- the window. Settings (the kit's: theme and motion) lies over the page; codes and phones stay up to date under it
  let setup = false;
  function onSettings(on) {
    setup = on; Suite.show($('foot'), !on && !$('onview').hidden);
    if (!on && S.codes) { drawQR(); snapQR(); }
  }
  document.addEventListener('copy', (e) => { // the PIN is never copied as plain text: Python marks it, so that Windows keeps it out of its history
    const s = getSelection(); if (s.isCollapsed || !s.containsNode($('pin'), true)) return;
    e.preventDefault(); $('copypin').click();
  });
  function codes() { // the icon beside the clock: Show the QR code
    if (setup) Suite.settings(false);
    openCodes(true); $('scroller').scrollTop = 0;
  }
  addEventListener('focus', sync);
  addEventListener('resize', () => { if (S.codes) { drawQR(); snapQR(); } });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) sync(); });
  document.addEventListener('dragover', (e) => e.preventDefault()); document.addEventListener('drop', (e) => e.preventDefault());
  document.addEventListener('keydown', (e) => { // with nothing focused, the arrow and page keys scroll the page
    if ((!document.activeElement || document.activeElement === document.body) && /^(Arrow(Up|Down)|Page(Up|Down)|Home|End)$/.test(e.key)) $('scroller').focus({ preventScroll: true });
  }, true);

  window.tether = Object.freeze({ show, askClose, codes });
  Suite.init({ onSettings, keys: [], settingsKey: true });
  if (window.TETHER_STATE) { const s = window.TETHER_STATE; window.TETHER_STATE = null; show(s); } else draw();
  Suite.ready(sync);
})();
