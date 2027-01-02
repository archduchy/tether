'use strict';
// What the PC can do besides showing itself (the /pc/... addresses of server.py): Send (text, the clipboard, a screenshot,
// files), the list of windows, the keys of the program in front, and Lock, Screens off and Sleep. Loads after app.js and
// uses its functions. Text that comes from the PC is only ever set with textContent.
(() => {
  const able = () => meta.pc === true;             // false on a view-only PC, missing on one that has none of this
  const viewer = () => meta.pc === false;          // view only: a screenshot is still allowed
  const now = () => performance.now();
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; };
  function icon(name) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    svg.setAttribute('class', 'ic'); use.setAttribute('href', '#i-' + name); svg.appendChild(use);
    return svg;
  }
  function note(p, t) { p.textContent = t; p.hidden = !t; }
  const SWAP_MS = 350;   // buttons that changed under a finger: a tap this soon after was meant for the old ones

  // ------------------------------------------------------------ asking the PC
  const TROUBLE = {
    offline: 'Cannot reach the PC', origin: 'The PC refused this page. Reload it.', sign_in: 'Signed out. Enter the PIN again.',
    view_only: 'View only: the PC accepts nothing', busy: 'The PC is busy. Try again in a moment.', stalled: 'The connection was too slow. Try again.',
    too_long: 'That is too much text for one go', locked: 'The PC is locked or asking for permission', no_picture: 'The PC has no picture of its screen yet',
    clipboard_busy: "Another program on the PC is using the clipboard. Try again.", clipboard_failed: "The PC's clipboard did not answer. Try again.",
    elsewhere: 'No window in front on any screen', cannot_sleep: 'This PC cannot sleep', power_failed: 'Windows refused that',
    too_big: 'Larger than 2 GB', disk_full: "The PC's disk is full", cannot_save: 'The PC could not save the file',
    cannot_open: 'The PC could not open the folder', cut_off: 'The connection broke off', windows_error: 'Windows refused that',
    late: "That reached the PC too late, so it wasn't done. Try again.",
    no_taste: 'Taste needs Overarch 2.0.0 on the PC', no_board: 'That is no longer there',
  };
  const words = e => (e && e.code === 'refused' && e.text) || TROUBLE[e && e.code] || 'That did not work. Try again.';
  // The answer, or an error with the server's code in it. The time limit covers the whole answer, not just its start.
  async function pc(path, body = {}, { blob = false, ms = 10000 } = {}) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), ms);
    let ok = false, got;
    try {
      const res = await fetch('pc/' + path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Page-Time': pressTime() }, body: JSON.stringify(body), signal: stop.signal });
      ok = res.ok;
      got = ok && blob ? await res.blob() : await res.json().catch(e => { console.warn('answer:', e); return {}; });
    } catch (e) { got = { error: 'offline' }; ok = false; }
    clearTimeout(timer);
    if (ok) return got;
    throw Object.assign(new Error('pc'), { code: got.error || 'failed', text: String(got.text || '') });
  }
  function failed(e) {   // says what went wrong; the sign-in page when the PC doesn't know this phone any more
    if (!e || !e.code) console.error(e);
    if (e && e.code === 'sign_in') return expired();
    notify(words(e), 'error');
  }
  function expired() {
    if (!$('login').hidden) return;   // there already: a second refused request must not empty the PIN box
    showLogin(TROUBLE.sign_in); askDigits();
  }
  const waiting = new Set();
  async function once(b, work) {   // one at a time per button; the button is dim meanwhile
    if (waiting.has(b)) return;
    waiting.add(b); b.classList.add('busy'); b.setAttribute('aria-busy', 'true');
    try { await work(); } catch (e) { failed(e); }
    waiting.delete(b); b.classList.remove('busy'); b.removeAttribute('aria-busy');
  }

  const fetching = (b, work) => once(b, async () => {   // for what may take a while: the button says so
    const was = b.querySelector('span').textContent;
    setLabel(b, 'Getting…');
    try { await work(); } finally { setLabel(b, was); }
  });

  const closeIf = id => { if (sheet === id) closeSheets(); };   // after an answer: another sheet may have been opened meanwhile

  // ------------------------------------------------------------ Send: text to the PC
  // What is written lives only in the box itself: it survives a lost connection, and is never put into storage.
  const box = $('sendBox');
  let sending = false;
  function syncBox() { for (const id of ['pasteBtn', 'pasteEnterBtn', 'putBtn']) $(id).disabled = !box.value || sending; }
  box.addEventListener('input', syncBox);
  async function put(b, paste, enter, given) {
    const raw = given || box.value;
    if (!raw || sending) return;
    // The phone's curly quotes break code and commands. In a letter or a chat they are right.
    const code = paste && front && /^(terminal|editor|studio)$/.test(front.app);
    sending = true; syncBox();
    await once(b, async () => {
      await pc('clipboard/set', { text: code ? plain(raw) : raw, paste, enter }, { ms: 20000 });
      if (paste) caretMoved();
      if (!given && box.value === raw) box.value = '';   // not what was written meanwhile
      notify(enter ? 'Pasted, and Enter pressed' : paste ? 'Pasted on the PC' : "On the PC's clipboard", 'ok');
    });
    sending = false; syncBox();
  }
  $('pasteBtn').onclick = e => put(e.currentTarget, true, false);
  $('pasteEnterBtn').onclick = e => put(e.currentTarget, true, true);
  $('putBtn').onclick = e => put(e.currentTarget, false, false);

  // What was copied on the phone, straight to where the PC's caret is. The phone hands it over only inside a tap, and an
  // iPhone asks with its own "Paste" bubble first; nothing is read at any other time, and nothing of it is kept here.
  const PHONE = (/iPhone|iPad/.exec(navigator.userAgent) || ['phone'])[0];
  const canRead = () => able() && !!(navigator.clipboard && navigator.clipboard.readText);   // missing on plain http
  let asks = 0;   // a bubble that was never answered must not block the button: the newest tap counts
  function fromPhone(b) {
    if (sending) return;
    const mine = ++asks;
    caretMoved();   // a word still being written goes first
    let p;
    try { p = navigator.clipboard.readText(); } catch (e) { p = Promise.reject(e); }   // nothing may wait before this
    p.then(t => {
      if (mine !== asks) return;
      if (!t) return notify(`There is no text to paste on this ${PHONE}`, 'warn');   // nothing copied, or a picture
      return put(b, true, false, t);
    }, () => { if (mine === asks) notify('Not pasted'); });   // the bubble was closed
  }
  $('fromBtn').textContent = 'Paste from ' + PHONE;
  $('stripPaste').setAttribute('aria-label', 'Paste from ' + PHONE);
  for (const id of ['fromBtn', 'stripPaste']) $(id).onclick = e => fromPhone(e.currentTarget);

  // ------------------------------------------------------------ Send: the PC's clipboard and a screenshot
  // An iPhone only lets a page copy or share inside the tap that asks for it, and fetching takes longer than that:
  // the first tap fetches and shows, a second one copies or shares.
  let visit = 0;   // counts up when Send closes: an answer that comes later is thrown away
  let shot = null, shotUrl = '';
  function dropClip() { $('clipOut').hidden = true; $('clipText').textContent = ''; }
  function dropShot() {
    $('shotOut').hidden = true; $('shotPic').removeAttribute('src'); shot = null;
    if (shotUrl) URL.revokeObjectURL(shotUrl);
    shotUrl = '';
  }
  const bring = n => { try { n.scrollIntoView({ block: 'nearest' }); } catch (e) { console.warn('scroll:', e); } };
  function unfold(n) {   // opens out of a flat bar. Not M.show: dropClip and dropShot set hidden themselves
    const fresh = n.hidden;
    n.hidden = false; bring(n);
    if (fresh) M.open(n, 'mid');
  }
  const canCopy = () => !!(navigator.clipboard && navigator.clipboard.writeText);   // missing on plain http
  const BY_HAND = 'Touch and hold the text to copy it.';
  $('clipBtn').onclick = e => fetching(e.currentTarget, async () => {
    const v = visit, got = await pc('clipboard/get', {}, { ms: 20000 });
    if (v !== visit) return;
    dropShot();
    const text = String(got.text || '');
    $('clipText').textContent = text; $('clipText').hidden = !text;
    $('copyBtn').hidden = !text || !canCopy();
    note($('clipNote'), !text ? "There is no text on the PC's clipboard." : [got.cut ? 'Only the first 100,000 characters.' : '', canCopy() ? '' : BY_HAND].filter(Boolean).join(' '));
    unfold($('clipOut'));
  });
  $('copyBtn').onclick = () => {   // nothing may wait before writeText
    let p;
    try { p = navigator.clipboard.writeText($('clipText').textContent); } catch (e) { p = Promise.reject(e); }
    p.then(() => notify('Copied to this phone', 'ok'), () => { note($('clipNote'), BY_HAND); notify('The phone refused. ' + BY_HAND, 'warn'); });
  };

  function shotName() {   // "PC 2026-12-24 1.05.09 PM.png"
    const d = new Date(), two = n => String(n).padStart(2, '0');
    return `PC ${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${d.getHours() % 12 || 12}.${two(d.getMinutes())}.${two(d.getSeconds())} ${d.getHours() < 12 ? 'AM' : 'PM'}.png`;
  }
  function sharable(f) { try { return !!navigator.share && !!navigator.canShare && navigator.canShare({ files: [f] }); } catch (e) { return false; } }
  $('shotBtn').onclick = e => fetching(e.currentTarget, async () => {
    const v = visit, blob = await pc('screenshot', { mon: meta.mon }, { blob: true, ms: 30000 });
    if (v !== visit) return;
    dropClip(); dropShot();
    const url = shotUrl = URL.createObjectURL(blob); $('shotPic').src = url;
    const name = shotName();
    let file = null;
    try { file = new File([blob], name, { type: 'image/png' }); } catch (e) { console.warn('screenshot:', e); }
    shot = { name, file: file && sharable(file) ? file : null };
    $('shareBtn').textContent = shot.file ? 'Save or share' : 'Save picture';
    note($('shotNote'), shot.file ? '' : 'Or touch and hold the picture to save it.');
    try { await $('shotPic').decode(); } catch (e) { console.warn('screenshot:', e); }   // before that it has no height to open to
    if (v !== visit || shotUrl !== url) return;         // Send was closed, or the clipboard was asked for meanwhile
    unfold($('shotOut'));
  });
  $('shotPic').onload = () => { if (!$('shotOut').hidden) bring($('shotOut')); };   // only now does it have its height
  $('shareBtn').onclick = () => {
    if (!shot) return;
    if (shot.file) {   // nothing may wait before share
      let p;
      try { p = navigator.share({ files: [shot.file] }); } catch (e) { p = Promise.reject(e); }
      Promise.resolve(p).catch(e => { if (e && e.name === 'AbortError') return;   // closed the share sheet: no need to say so
        note($('shotNote'), 'Touch and hold the picture to save it.'); notify('The phone refused to share it', 'warn'); });
      return;
    }
    const a = el('a'); a.href = shotUrl; a.download = shot.name;
    document.body.appendChild(a); a.click(); a.remove();
  };

  // ------------------------------------------------------------ Send: photos and files
  // XMLHttpRequest, because fetch can't say how far an upload is. One after another; they go on when the sheet closes.
  const MAX_FILE = 2 * 1024 ** 3, STALL_MS = 60000, BUSY_MS = 2000, BUSY_MAX = 60;
  const UNMARKED = 'That drive cannot hold the “from the internet” mark, so Windows will not warn before opening it';
  const LEFT = 'A piece of it is still on the PC; the next file you send clears it';
  let ups = [], batch = [], going = null, pumpTimer = null;
  const amount = n => n < 1e6 ? Math.max(1, Math.round(n / 1e3)) + ' KB' : n < 1e9 ? (n / 1e6).toFixed(1) + ' MB' : (n / 1e9).toFixed(2) + ' GB';
  function headerName(s) {   // headers carry plain ASCII only. Half an emoji would make encodeURIComponent throw
    try { return encodeURIComponent(s || 'file'); } catch (e) { return encodeURIComponent(s.replace(/[\ud800-\udfff]/g, '_')); }
  }
  function addFiles(files) {
    if (!going && !ups.some(u => u.state === 'wait')) clearDone();
    const rows = [];
    for (const file of files) {
      const u = { file, state: 'wait', why: '', sent: 0, tries: 0, x: null };
      u.li = el('li'); u.bar = el('i');
      const mid = el('div', 'up'), track = el('div', 'track');
      u.small = el('small'); u.btn = el('button', 'cap');
      track.appendChild(u.bar); track.setAttribute('role', 'progressbar'); track.setAttribute('aria-valuemin', 0); track.setAttribute('aria-valuemax', 100);
      track.setAttribute('aria-label', file.name); u.track = track;
      u.btn.onclick = () => upButton(u);
      mid.append(el('b', '', file.name), u.small, track); u.li.append(mid, u.btn);
      $('fileList').appendChild(u.li); rows.push(u.li); ups.push(u); batch.push(u);
      if (file.size > MAX_FILE) { u.state = 'bad'; u.why = 'too_big'; }
      drawUp(u);
    }
    if (rows.length <= 3) for (const li of rows) M.open(li, 'mid');
    pump();
  }
  function drawUp(u) {
    const done = u.state === 'done', part = done ? 1 : u.file.size ? Math.min(1, u.sent / u.file.size) : 0;
    u.small.textContent = u.state === 'wait' ? 'Waiting' : u.state === 'go' ? `${amount(u.sent)} of ${amount(u.file.size)}`
      : done ? `On the PC, ${amount(u.file.size)}` + (u.odd ? `. ${UNMARKED}` : '') : u.state === 'stopped' ? 'Stopped' : words({ code: u.why }) + (u.odd ? `. ${LEFT}` : '');
    u.small.className = u.state === 'bad' ? 'bad' : done ? 'good' : '';
    u.bar.style.transform = `scaleX(${part.toFixed(3)})`;
    u.track.setAttribute('aria-valuenow', Math.round(part * 100));
    u.track.hidden = u.state !== 'go' && u.state !== 'wait';
    const again = u.state === 'stopped' || (u.state === 'bad' && u.why !== 'too_big');
    u.btn.hidden = done;
    const kind = again ? 'refresh' : 'x';
    if (u.kind !== kind) { if (u.kind) u.swapAt = now(); u.kind = kind; u.btn.textContent = ''; u.btn.appendChild(icon(kind)); }   // only then: a new icon under the finger would eat the tap
    u.btn.setAttribute('aria-label', (again ? 'Send again: ' : u.state === 'bad' ? 'Remove ' : 'Stop ') + u.file.name);
    drawTotal();
  }
  function drawTotal() {   // on the Send button, so that it can be seen with the sheet closed
    const live = !!going || ups.some(u => u.state === 'wait'), all = batch.filter(u => /^(wait|go|done)$/.test(u.state));
    const size = all.reduce((n, u) => n + u.file.size, 0), sent = all.reduce((n, u) => n + (u.state === 'done' ? u.file.size : Math.min(u.sent, u.file.size)), 0);
    setLabel($('sendBtn'), live ? Math.floor(size ? sent / size * 100 : 0) + '%' : viewer() ? 'Capture' : 'Send');
    $('sendBtn').classList.toggle('on', live);
  }
  function upButton(u) {
    if (now() - u.swapAt < SWAP_MS) return;   // the second half of a double tap on Stop is no "send again"
    if (u.state === 'go') { u.state = 'stopped'; u.x.abort(); return; }   // onabort goes on with the next one
    if (u.state === 'wait') { u.state = 'stopped'; drawUp(u); return pump(); }
    if (u.why === 'too_big') { u.li.remove(); ups = ups.filter(x => x !== u); return; }
    if (cutOff()) return missed();
    Object.assign(u, { state: 'wait', why: '', sent: 0, tries: 0, odd: false });
    if (!batch.includes(u)) batch.push(u);
    drawUp(u); pump();
  }
  function clearDone() { for (const u of ups) if (u.state === 'done') u.li.remove(); ups = ups.filter(u => u.state !== 'done'); }
  function pump() {
    if (going || pumpTimer) return;
    const u = ups.find(q => q.state === 'wait');
    if (!u) return finished();
    going = u; u.state = 'go'; u.sent = 0;
    const x = u.x = new XMLHttpRequest();
    let watch = null;
    const alive = () => { clearTimeout(watch); watch = setTimeout(() => x.abort(), STALL_MS); };   // the phone may never hear that the PC is gone
    const end = (state, why = '') => {
      clearTimeout(watch);
      if (going !== u) return;
      going = null; u.x = null;
      if (u.state === 'go') { u.state = state; u.why = why; }   // not when it was stopped by hand
      // Another phone is sending, or the Wi-Fi is gone and with it the picture: once more in a moment
      const again = u.state === 'bad' && (why === 'busy' || (why === 'cut_off' && !online())) && u.tries++ < BUSY_MAX;
      if (again) u.state = 'wait';
      drawUp(u);   // once, with the state it stays in: its button must not change to Send again and back
      if (why === 'sign_in') return expired();
      if (again) {
        pumpTimer = setTimeout(() => { pumpTimer = null; pump(); }, BUSY_MS); return;
      }
      pump();
    };
    x.open('POST', 'pc/upload');
    x.setRequestHeader('X-File-Name', headerName(u.file.name));
    x.upload.onprogress = e => { u.sent = e.loaded; alive(); drawUp(u); };
    x.onload = () => {
      let code = 'failed';
      try { const got = JSON.parse(x.responseText); code = got.error || code; u.odd = !!(got.unmarked || got.left); } catch (e) { console.warn('upload answer:', e); }
      if (x.status === 200) end('done'); else end('bad', code);
    };
    x.onerror = () => end('bad', 'cut_off');
    x.onabort = () => end('bad', 'cut_off');
    alive(); drawUp(u);
    x.send(u.file);
  }
  function finished() {
    const all = batch.filter(u => u.state !== 'stopped'), good = all.filter(u => u.state === 'done'), bad = all.length - good.length;
    batch = []; drawTotal();
    if (!all.length) return;
    if (bad) notify(all.length === 1 ? `${all[0].file.name}: ${words({ code: all[0].why })}` : `${bad} of ${all.length} files did not arrive. See Send.`, 'error');
    else if (good.some(u => u.odd)) notify(all.length === 1 ? `${all[0].file.name} is on the PC. ${UNMARKED}` : `${all.length} files are on the PC, some without the “from the internet” mark. See Send.`, 'warn');
    else notify(all.length === 1 ? `${all[0].file.name} is on the PC` : `${all.length} files are on the PC`, 'ok');
  }
  function stopUploads(forGood) {   // signed out. They can be sent again after the next sign-in, unless it was on purpose
    clearTimeout(pumpTimer); pumpTimer = null; batch = [];
    const u = going; going = null;
    if (u) { u.state = 'wait'; if (u.x) u.x.abort(); }
    for (const q of ups) if (q.state === 'wait') { q.state = 'bad'; q.why = 'cut_off'; drawUp(q); }
    if (forGood) { for (const q of ups) q.li.remove(); ups = []; }
    drawTotal();
  }
  $('fileBtn').onclick = () => $('fileIn').click();
  $('fileIn').onchange = () => { const f = Array.from($('fileIn').files || []); $('fileIn').value = ''; if (f.length) addFiles(f); };   // emptied, or the same file can't be chosen twice
  $('folderBtn').onclick = e => once(e.currentTarget, async () => { await pc('open-folder'); closeIf('send'); notify('The folder is open on the PC', 'ok'); });
  $('sendBtn').onclick = () => toggleSheet('send');

  // ------------------------------------------------------------ the windows
  let listN = 0, listed = '', listAt = -1e9, listTimer = null;
  async function loadWindows() {
    const n = ++listN;
    try {
      const got = (await pc('windows')).windows || [];
      if (n === listN && sheet === 'windows') drawWindows(got);
    } catch (e) {
      if (n !== listN || sheet !== 'windows') return;
      if (e.code === 'sign_in') return expired();
      if (!listed) note($('winNote'), words(e)); else failed(e);
    }
  }
  function drawWindows(list) {
    const is = JSON.stringify(list);
    if (is === listed) return;
    if (listed) listAt = now();
    listed = is; $('winList').textContent = '';
    note($('winNote'), list.length ? '' : 'No windows are open on the PC.');
    for (const w of list) {
      const li = el('li'), go = el('button', 'win'), see = el('button', 'cap');
      const state = w.active ? 'in front' : w.min ? 'minimised' : '';
      const title = w.title || w.name || 'Window';
      go.append(el('b', '', title), el('small', '', [w.name !== title && w.name, state].filter(Boolean).join(' · ')));
      if (w.active) li.className = 'front';
      see.appendChild(icon('zoom')); see.setAttribute('aria-label', 'Zoom to ' + title);
      go.onclick = () => raise(go, w, false); see.onclick = () => raise(see, w, true);
      li.append(go, see); $('winList').appendChild(li);
    }
  }
  const raise = (b, w, look) => now() - listAt < SWAP_MS ? undefined : once(b, async () => {
    if (!(await pc('window', { id: w.id })).ok) { notify('Windows did not bring it to the front. Tap it on the picture.', 'warn'); return loadWindows(); }
    caretMoved();   // typing goes somewhere else now
    if (look) await lookAtFront(); else closeIf('windows');
  });
  let look = null;   // a window on another screen: zoomed to once that screen is here
  async function lookAtFront() {
    const mons = [meta.mon, ...Array.from({ length: meta.count || 1 }, (_, i) => i).filter(i => i !== meta.mon)];
    for (const mon of mons) {
      let r;
      try { r = await pc('front-rect', { mon }); } catch (e) { if (e.code === 'elsewhere' && mon !== mons.at(-1)) continue; throw e; }
      closeIf('windows');
      if (mon === meta.mon) return zoomTo(r);
      look = { mon, r, at: now() }; chooseMon(mon); notify(`It is on screen ${mon + 1}`);
      return;
    }
  }
  function zoomTo(r) {   // the window fills the stage, its middle in the middle
    if (!(r.w > 0 && r.h > 0)) return;
    stopMomentum();
    const fit = fitScale();
    zoom = clamp(Math.min(SW / (r.w * meta.w), SH / (r.h * meta.h)) / fit, 1, 8);
    panX = (0.5 - r.x - r.w / 2) * meta.w * fit * zoom; panY = (0.5 - r.y - r.h / 2) * meta.h * fit * zoom;
    refresh();   // keeps it on the stage
  }
  $('winBtn').onclick = () => showSheet('windows');
  $('lookBtn').onclick = e => once(e.currentTarget, lookAtFront);

  // ------------------------------------------------------------ the keys of the program in front
  // Each program's own default keys on Windows, checked against its maker's documentation or the default key file it
  // installs.
  const WEB = 'Back alt+left|Forward alt+right|Reload f5|Tab ‹ ctrl+shift+tab|Tab › ctrl+tab|New tab ctrl+t|Close tab ctrl+w|Reopen tab ctrl+shift+t|Address ctrl+l|Find ctrl+f';
  const CODE = 'Commands ctrl+shift+p|Files ctrl+p|Search ctrl+shift+f|Go to line ctrl+g|Side bar ctrl+b|Definition f12|Rename f2|Format shift+alt+f|Run f5';
  const CONSOLE = 'Stop ctrl+c|Mode shift+tab|Detail ctrl+o|History ctrl+r';   // Stop is every console's; the others are Claude Code's
  const KEYS = {
    'Roblox Studio': 'Play f5|Run f8|Stop shift+f5|Server test f7|Focus f|Command ctrl+9|Find ctrl+f|Find all ctrl+shift+f|Open script ctrl+p',
    'Chrome': WEB, 'Edge': WEB, 'Firefox': WEB,
    'VS Code': CODE, 'VS Code Insiders': CODE, 'VSCodium': CODE,
    'Premiere Pro': 'Play space|Reverse j|Pause k|Forward l|Cut ctrl+k|Cut all ctrl+shift+k|Trim start q|Trim end w|Ripple del shift+delete|Snap s',
    'After Effects': 'Play space|Key ‹ j|Key › k|Keyframes u|Easy ease f9|Split ctrl+shift+d|Duplicate ctrl+d|Start b|End n',
    'DaVinci Resolve': 'Play space|Reverse j|Pause k|Forward l|In i|Out o|Split ctrl+b',
    'CapCut': 'Play space|Split ctrl+b|Split all ctrl+shift+b|Cut left q|Cut right w|Select a|Blade b',
    'FL Studio': 'Play space|Record r|Pat/Song l|Stop all ctrl+h|Metronome ctrl+m|Playlist f5|Channels f6|Piano roll f7|Mixer f9|New version ctrl+n',
    'Audacity': 'Play space|Pause p|Record r|New track shift+r|Split ctrl+i|Loop l|Zoom in ctrl+1|Zoom out ctrl+3|Fit ctrl+f',
    'REAPER': 'Play space|Record ctrl+r|Repeat r|Split s|To start w|To end end|Zoom in pgup|Zoom out pgdn',
    'Ableton Live': 'Play space|Record f9|View tab|Split ctrl+e|Join ctrl+j|Duplicate ctrl+d|Loop ctrl+l|Draw b|Metronome o|Browser ctrl+alt+b',
    'Blender': 'Edit mode tab|Move g|Rotate r|Scale s|Add shift+a|Duplicate shift+d|Delete x|Search f3|Play space|Render f12',
    'Terminal': CONSOLE + '|Copy ctrl+shift+c|Paste ctrl+shift+v|New tab ctrl+shift+t|Tab › ctrl+tab|Close ctrl+shift+w|Find ctrl+shift+f',
    'Claude': 'Stop esc|New chat ctrl+n|Chat ‹ ctrl+shift+tab|Chat › ctrl+tab|Mode ctrl+shift+m|Model ctrl+shift+i|Effort ctrl+shift+e|Changes ctrl+shift+d|Browser ctrl+shift+b',
    'File Explorer': 'Back alt+left|Forward alt+right|Up alt+up|New folder ctrl+shift+n|Rename f2|Address alt+d|Search ctrl+e|New window ctrl+n|Preview alt+p|Refresh f5',
  };
  const setFor = f => !f ? '' : Object.hasOwn(KEYS, f.name) ? KEYS[f.name] : f.app === 'terminal' ? CONSOLE + '|Background ctrl+b|Tasks ctrl+t' : '';
  let keysFor = '', keysAt = -1e9;
  function drawKeys() {
    const set = able() ? setFor(front) : '', is = set && front.name + '\n' + set;
    if (is === keysFor) return;
    if (sheet === 'keys') { stopRepeat(); keysAt = now(); }   // it changed in sight
    keysFor = is; $('appKeys').hidden = !set; $('appRow').textContent = '';
    if (!set) return;
    $('appName').textContent = front.name;
    for (const part of set.split('|')) {
      const i = part.lastIndexOf(' '), label = part.slice(0, i), sign = /[‹›]/.exec(label), b = el('button', 'cap', label.replace(/ [‹›]/, ''));
      b.dataset.k = part.slice(i + 1);
      if (sign) b.appendChild(icon(sign[0] === '‹' ? 'back' : 'next'));
      if (sign) b.setAttribute('aria-label', label.replace(' ‹', ', previous').replace(' ›', ', next'));
      b.onclick = () => { if (now() - keysAt >= SWAP_MS) pressKey(b); };
      $('appRow').appendChild(b);
    }
  }

  // ------------------------------------------------------------ own shortcut buttons, kept on this phone
  // Only keys from this list, each a name the PC already takes from the other buttons. No text and no programs.
  const MODS = ['ctrl', 'alt', 'shift', 'win'], OWN_MAX = 12, NAME_MAX = 14;
  const OWN = { esc: 'Esc', tab: 'Tab', enter: 'Enter', space: 'Space', backspace: 'Backspace', delete: 'Del', insert: 'Insert', home: 'Home', end: 'End', pgup: 'PgUp', pgdn: 'PgDn',
    up: 'Up', down: 'Down', left: 'Left', right: 'Right', printscreen: 'Print Screen', menu: 'Menu key' };
  for (const c of 'abcdefghijklmnopqrstuvwxyz0123456789') OWN[c] = c.toUpperCase();
  for (let i = 1; i <= 12; i++) OWN['f' + i] = 'F' + i;
  for (const c of "/-=[];',.\\`") OWN[c] = c;   // the PC finds these in its own keyboard layout
  const said = keys => keys.split('+').map(k => MODS.includes(k) ? k[0].toUpperCase() + k.slice(1) : OWN[k]).join('+');
  function goodKeys(v) {   // in the order of MODS, each once, then one key
    const all = typeof v === 'string' ? v.split('+') : [], key = all.pop();
    return Object.hasOwn(OWN, key || '') && all.join() === MODS.filter(m => all.includes(m)).join();
  }
  function loadOwn() {   // what is stored may be damaged: whatever isn't a button is left out
    let v; try { v = JSON.parse(load('own')); } catch (e) { console.warn('stored buttons are damaged:', e); }
    return (Array.isArray(v) ? v : []).filter(o => o && typeof o.name === 'string' && o.name.trim() && goodKeys(o.keys))
      .map(o => ({ name: o.name.trim().slice(0, NAME_MAX), keys: o.keys })).slice(0, OWN_MAX);
  }
  let own = loadOwn(), ownMods = new Set(), ownAt = -1e9;
  for (const k of ['', ...Object.keys(OWN)]) { const o = el('option', '', OWN[k] || 'Key…'); o.value = k; $('ownKey').appendChild(o); }
  $('ownKey').value = '';
  const ownKeys = () => $('ownKey').value ? [...MODS.filter(m => ownMods.has(m)), $('ownKey').value].join('+') : '';
  // Windows takes these two only from a real keyboard
  const DEAF = { 'ctrl+alt+delete': 'Windows takes Ctrl+Alt+Del only from a real keyboard.', 'win+l': 'Windows takes Win+L only from a real keyboard. Lock is in Settings.' };
  function syncOwn() {
    const keys = ownKeys(), full = own.length >= OWN_MAX, twice = own.some(o => o.keys === keys);
    for (const b of $('ownNew').querySelectorAll('[data-own]')) { const on = ownMods.has(b.dataset.own); b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); }
    note($('ownNote'), full ? 'That is all 12. Remove one to add another.' : !keys ? 'Choose a key. Without a name the button shows its keys.' : DEAF[keys] || (twice ? 'You have a button for ' + said(keys) + ' already.' : 'Presses ' + said(keys) + '.'));
    $('ownAdd').disabled = full || !keys || !!DEAF[keys] || twice;
  }
  function drawOwn() {
    stopRepeat(); ownAt = now();
    $('ownRow').textContent = $('ownList').textContent = ''; $('ownHave').hidden = !own.length;
    own.forEach((o, i) => {
      const b = el('button', 'cap', o.name); b.dataset.k = o.keys; b.setAttribute('aria-label', o.name + ', ' + said(o.keys)); b.onclick = () => pressKey(b);
      $('ownRow').appendChild(b);
      const li = el('li', 'mine'), t = el('div', 'up'), x = el('button', 'cap');
      t.append(el('b', '', o.name), el('small', '', said(o.keys)));
      x.setAttribute('aria-label', 'Remove ' + o.name); x.appendChild(icon('x'));
      x.onclick = () => { if (now() - ownAt >= SWAP_MS) { own.splice(i, 1); saveOwn(); } };
      li.append(t, x); $('ownList').appendChild(li);
    });
    syncOwn();
  }
  function saveOwn() { store('own', JSON.stringify(own)); drawOwn(); }
  for (const b of $('ownNew').querySelectorAll('[data-own]')) b.onclick = () => { const m = b.dataset.own; ownMods.has(m) ? ownMods.delete(m) : ownMods.add(m); syncOwn(); };
  $('ownKey').addEventListener('change', syncOwn);
  $('ownBtn').onclick = () => toggleSheet('own');
  $('ownAdd').onclick = () => {
    const keys = ownKeys();
    if ($('ownAdd').disabled || !goodKeys(keys)) return;
    own.push({ name: $('ownName').value.trim().slice(0, NAME_MAX) || said(keys), keys });
    ownMods.clear(); $('ownKey').value = $('ownName').value = '';
    saveOwn(); $('ownName').blur(); toggleSheet('keys');   // the new button is there to be seen
  };

  // ------------------------------------------------------------ Lock, Screens off, Sleep: the second tap counts
  const POWER = {
    lock: ['From the phone you cannot unlock it again.', 'The PC is locked'],
    display_off: ['Any movement of the mouse turns them on again.', 'The screens go off'],
    sleep: ['From the phone you cannot wake it up again.', 'The PC goes to sleep'],
  };
  const ARM_MS = 4000;
  let armed = '', armedAt = 0, armTimer = null;
  function arm(what) {
    clearTimeout(armTimer); armed = what; armedAt = now();
    for (const b of $('powerGroup').querySelectorAll('[data-power]')) {
      const on = b.dataset.power === what;
      if (!b.dataset.name) b.dataset.name = b.textContent.trim();
      b.classList.toggle('arm', on); setLabel(b, on ? 'Tap again' : b.dataset.name);
      b.setAttribute('aria-label', on ? b.dataset.name + ', tap again to confirm' : b.dataset.name);
    }
    $('powerNote').textContent = what ? POWER[what][0] : 'Each one asks for a second tap.';
    if (what) armTimer = setTimeout(arm, ARM_MS, '');
  }
  $('powerGroup').onclick = e => {
    const b = e.target.closest('[data-power]'), what = b && b.dataset.power;
    if (!b || waiting.has(b)) return;
    if (armed !== what) return arm(what);
    if (now() - armedAt < SWAP_MS) return;   // a double tap is not a confirmation
    arm('');
    once(b, async () => { await pc('power', { do: what }); notify(POWER[what][1], 'ok'); });
  };

  // ------------------------------------------------------------ what app.js tells
  extras.meta = () => {
    const pcOn = able(), view = viewer();
    $('sendBtn').hidden = !pcOn && !view;
    setIcon($('sendBtn'), view ? 'shot' : 'send'); drawTotal();
    $('sendTitle').textContent = view ? 'Screenshot' : 'Send and get'; $('send').setAttribute('aria-label', view ? 'Screenshot' : 'Send and get');
    for (const id of ['textGroup', 'fromTitle', 'clipBtn', 'fileGroup']) $(id).hidden = !pcOn;
    $('winBtn').hidden = $('powerGroup').hidden = !pcOn;
    $('fromBtn').hidden = $('stripPaste').hidden = !canRead();
    if ((sheet === 'send' && $('sendBtn').hidden) || (/^(windows|own)$/.test(sheet) && !pcOn)) closeSheets();
    drawKeys(); $('ownGroup').hidden = !pcOn;
    if (look && (meta.mon === look.mon || now() - look.at > 5000)) { const l = look; look = null; if (meta.mon === l.mon) zoomTo(l.r); }
  };
  extras.front = () => {
    drawKeys();
    if (sheet === 'windows') { clearTimeout(listTimer); listTimer = setTimeout(() => { if (sheet === 'windows') loadWindows(); }, 250); }
  };
  let shown = '', leaving = null;
  function leave() {   // the PC's things don't stay behind on the phone
    clearTimeout(leaving); leaving = null;
    dropClip(); dropShot(); listed = ''; $('winList').textContent = '';
  }
  extras.sheet = id => {
    if (leaving) leave();
    if (/^(send|windows)$/.test(shown)) { visit++; listN++; leaving = setTimeout(leave, M.T.panel + 200); }   // once the sheet is out of sight
    shown = id; arm('');
    if (id === 'send') syncBox();
    if (id === 'windows') { if (!listed) note($('winNote'), 'Looking…'); loadWindows(); }
  };
  // byHand: Settings > Sign out. A PC that was only restarted signs the phone out too, and then the draft stays.
  extras.signedOut = byHand => {
    visit++; listN++; leave(); look = null;
    front = null; drawKeys(); stopUploads(byHand);
    if (byHand) { box.value = ''; syncBox(); }
  };
  Object.assign(extras, { pc, words, failed, once, el, icon });   // for taste.js
  arm(''); syncBox(); drawOwn();
  if (meta.t) extras.meta();   // the page may be connected already
})();
