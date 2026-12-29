'use strict';
// The suite's motion (Relay's util.js, Overarch's 95-motion.js) cut down for the phone: things open out of what was
// pressed or out of a flat bar, and close back into it. app.js calls it; without this file the page works, unanimated.
//
// What it promises: the page's state changes at once and only the look follows. Nothing here moves a box that
// layout() measures (only clip-path, opacity and transform run, and the width of a small pill), a new run starts
// where the old one is, and whatever ends a run (its end, another run, a turn, a hidden page, a watchdog) leaves the
// element exactly as the style sheet has it.
window.Motion = (() => {
  const EASE = 'cubic-bezier(.35,0,.15,1)';
  const TRAVEL = 40;                 // px: a start further away is pulled this near, nothing flies across the screen
  const PAD = 48, NEAR = 0.9375, GONE = 0.8125;
  const T = { fast: 160, small: 220, mid: 280, panel: 440, slow: 440, exit: 220, warp: 440, cap: 480, fade: 120 };
  const rm = matchMedia('(prefers-reduced-motion: reduce)'), live = new Set();
  // quiet: whatever changes now is simply there (the phone was turned, the page starts). still: Settings > Reduce motion
  const api = { T, quiet: false, still: false };
  const mode = () => (document.hidden || api.quiet ? 'off' : rm.matches || api.still ? 'reduced' : 'full');
  const rect = n => n.getBoundingClientRect();
  const radius = n => parseFloat(getComputedStyle(n).borderTopLeftRadius) || 0;
  // An outline S = [top, right, bottom, left, radius]: px in from the element's own edges. A pill = [x, y, width, height].
  const mix = (a, b, k) => a.map((v, i) => v + (b[i] - v) * k);
  const css = (S, round) => ({ clipPath: `inset(${S.slice(0, 4).map(v => v.toFixed(1) + 'px').join(' ')} round ${round || S[4].toFixed(1) + 'px'})` });
  const pill = P => ({ transform: `translate(${P[0]}px,${P[1]}px)`, width: P[2] + 'px' });
  const rest = R => css([-PAD, -PAD, -PAD, -PAD, R + PAD]);   // past the box: the shadow is whole
  const of = n => { for (const r of live) if (r.node === n) return r; return null; };
  function at(n) {   // where a running outline is now
    const r = of(n), p = r && r.path && r.a.effect ? r.a.effect.getComputedTiming().progress : null;
    if (p === null || p === undefined) return null;
    const i = Math.max(1, r.path.findIndex(k => k[0] >= p)), [o0, A] = r.path[i - 1], [o1, B] = r.path[i];
    return mix(A, B, (p - o0) / (o1 - o0));
  }
  function finish(r) {   // the end state first: no base look in between
    if (!live.delete(r)) return;
    clearTimeout(r.timer);
    if (r.end) r.end();
    r.a.cancel();
  }
  // exit: something is closing. still: pure movement, left out with Reduce Motion. now: only end what runs.
  function run(node, frames, o = {}) {
    const old = of(node), m = mode();
    if (old) { live.delete(old); clearTimeout(old.timer); }   // taken over: what it would have done at its end is off
    let a = null, dur = Math.min(o.dur || T.mid, T.cap);
    if (!o.now && node.animate && (m === 'full' || (m === 'reduced' && !o.exit && !o.still))) {
      if (m === 'reduced') { frames = [{ opacity: 0 }, { opacity: 1 }]; dur = T.fade; }
      a = node.animate(frames, { duration: dur, easing: EASE, fill: o.exit ? 'both' : 'backwards' });
    }
    if (old) old.a.cancel();
    if (!a) { if (o.end) o.end(); return; }
    const r = { node, a, end: o.end, path: m === 'full' && o.path, box: !o.exit && o.box, timer: 0 };
    r.timer = setTimeout(finish, dur + 150, r);
    a.onfinish = () => finish(r);
    live.add(r);
  }
  // Where something comes out of or goes into: an element, or a thin bar in its own box
  function source(f, G) {
    const { left: x, top: y, width: w, height: h } = G, R = (left, top, width, height) => ({ left, top, width, height });
    if (f && f.getBoundingClientRect) f = rect(f);
    if (f && f.width) return f;
    if (f === 'right') return R(x + w - 2, y + h * 0.04, 2, h * 0.92);
    if (f === 'pill') return R(x + w - 6, y + h * 0.3, 6, h * 0.4);
    if (f === 'mid') return R(x + w * 0.08, y + h / 2 - 5, w * 0.84, 10);
    if (f === 'whole') return R(x + w * 0.08, y, w * 0.84, 10);
    return R(x + w * 0.04, y + h - 2, w * 0.92, 2);   // 'bottom', or a button that is not on the screen
  }
  function outline(f, G, R) {
    const F = source(f, G), fit = (p, s, g, gs) => (s >= gs + 2 * TRAVEL ? g + (gs - s) / 2 : Math.min(Math.max(p, g - TRAVEL), g + gs + TRAVEL - s));
    const l = fit(F.left, F.width, G.left, G.width) - G.left, t = fit(F.top, F.height, G.top, G.height) - G.top;
    return [t, G.width - l - F.width, G.height - t - F.height, l, Math.min(R, F.height / 2)];
  }
  const isOn = n => (n._on === undefined ? !n.hidden : n._on);
  // A closing thing keeps its place while the bars' space changes under it
  const pin = (n, c) => { for (const k of ['right', 'bottom']) n.style[k] = c ? c[k] : ''; };
  function state(n, on) { n._on = on; n.inert = !on; n.classList.toggle('m-closing', !on); if (on) { n.hidden = false; pin(n); } }
  const gone = (n, end) => () => { n.hidden = true; n.inert = false; n.classList.remove('m-closing'); pin(n); if (end) end(); };
  // Only what takes touches counts for covers()
  const solid = (n, G) => (getComputedStyle(n).pointerEvents === 'none' ? null : G);
  function open(n, from, dur = T.slow) {
    const S = at(n);
    state(n, true);
    const G = rect(n);
    if (!G.width) return run(n, [], { now: true });   // on a part of the page that isn't shown
    const R = radius(n), S0 = S || outline(from, G, R), S1 = [0, 0, 0, 0, R];
    run(n, [css(S0), { ...css(mix(S0, S1, NEAR)), offset: NEAR }, rest(R)], { dur, box: solid(n, G), path: [[0, S0], [1, S1]] });
  }
  function close(n, to, end) {
    const G = rect(n), over = gone(n, end);
    if (!G.width) { state(n, false); return run(n, [], { now: true, end: over }); }
    const R = radius(n), S0 = at(n) || [0, 0, 0, 0, R], S1 = outline(to, G, R), c = getComputedStyle(n);
    pin(n, { right: c.right, bottom: c.bottom });
    state(n, false);
    run(n, [{ ...css(S0), opacity: 1 }, { ...css(mix(S0, S1, GONE)), opacity: 1, offset: GONE }, { ...css(S1), opacity: 0 }],
      { dur: T.exit, exit: true, path: [[0, S0], [1, S1]], end: over });
  }
  function show(n, on, f, dur, end) { if (isOn(n) !== !!on) on ? open(n, f, dur) : close(n, f, end); }
  // Sheet a gives way to b: one outline, one cut line. They share every edge but the top (sideways: the left)
  function swap(a, b, rail) {
    if (mode() !== 'full' || of(a) || of(b)) {
      const F = rect(a);
      state(a, false); run(a, [], { now: true, end: gone(a) });
      return open(b, F);
    }
    state(b, true);
    const A = rect(a), B = rect(b), R = radius(b), k = rail ? 'left' : 'top', s = rail ? 'width' : 'height';
    if (!A.width || !B.width) { state(a, false); return gone(a)(); }
    const d = A[k] - B[k], up = d >= 0, S = (free, far) => (rail ? [0, far, 0, free, R] : [free, 0, far, 0, R]);
    const outer = rail ? `${R}px 0px 0px ${R}px` : `${R}px ${R}px 0px 0px`;
    const b0 = up ? S(d, A[s]) : S(B[s], 0), b1 = S(0, 0), a0 = S(0, 0), a1 = up ? S(A[s], 0) : S(-d, B[s]);
    state(a, false);
    run(b, [css(b0, up ? outer : '0px'), { ...css(mix(b0, b1, NEAR), up ? outer : '0px'), offset: NEAR }, rest(R)],
      { dur: T.warp, box: solid(b, B), path: [[0, b0], [1, b1]] });
    run(a, [css(a0, up ? '0px' : outer), css(a1, up ? '0px' : outer)], { dur: T.warp, exit: true, path: [[0, a0], [1, a1]], end: gone(a) });
  }
  // The pill of a segment control glides to the lit button: its front edge runs ahead, the other one catches up
  function lens(seg, still) {
    const t = seg.querySelector('button.on');
    let l = seg.querySelector('.lens');
    if (!t && l) { run(l, [], { now: true }); l.remove(); }   // nothing is chosen any more
    if (!t || !t.offsetWidth) return;
    if (!l) { l = document.createElement('i'); l.className = 'lens'; l.setAttribute('aria-hidden', 'true'); seg.prepend(l); seg.classList.add('glide'); }
    const S1 = [t.offsetLeft || 0, t.offsetTop || 0, t.offsetWidth, t.offsetHeight], p = l._at, S0 = at(l) || (p && p.S);
    if (p && p.t === t && String(p.S) === String(S1)) return;
    l._at = { t, S: S1 };
    Object.assign(l.style, pill(S1), { height: S1[3] + 'px' });
    if (!S0 || still) return run(l, [], { now: true });
    if (p.t === t) return run(l, [pill(S0), pill(S1)], { dur: T.small, still: true, path: [[0, S0], [1, S1]] });
    const right = S1[0] > S0[0], x0 = S0[0], x1 = x0 + S0[2], y0 = S1[0], y1 = y0 + S1[2];
    const x = x0 + (y0 - x0) * (right ? 0.38 : 0.72), e = x1 + (y1 - x1) * (right ? 0.72 : 0.38), Sm = [x, S1[1], e - x, S1[3]];
    run(l, [pill(S0), { ...pill(Sm), offset: 0.45 }, pill(S1)], { dur: T.warp, still: true, path: [[0, S0], [0.45, Sm], [1, S1]] });
  }
  const pop = n => run(n, [{ transform: 'scale(.8)' }, { transform: 'none' }], { dur: T.small, still: true });
  // Is this point on something that is still opening? clip-path lets such a touch through to the picture behind it
  function covers(x, y) {
    for (const { box: b } of live) if (b && x >= b.left && x <= b.left + b.width && y >= b.top && y <= b.top + b.height) return true;
    return false;
  }
  function settle() { for (const r of [...live]) finish(r); }   // everything at its end, now
  document.addEventListener('visibilitychange', () => { if (document.hidden) settle(); });
  return Object.assign(api, { open, close, show, swap, lens, pop, isOn, covers, settle, running: () => live.size });
})();
