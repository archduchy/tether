import fs from 'node:fs';
const SET = 'D:/claude/design app/open-pencil/node_modules/@iconify-json/lucide/icons.json';   // the Lucide set Emboss has installed
const L = JSON.parse(fs.readFileSync(SET, 'utf8')).icons;
const MAP = { tap: 'pointer', pad: 'touchpad', kbd: 'keyboard', kbdown: 'keyboard-off', chevup: 'chevron-up', warn: 'triangle-exclamation-point',
  help: 'circle-question-mark', fit: 'zoom-out', zoom: 'zoom-in', exit: 'log-out', send: 'send', wins: 'app-window', copy: 'copy', paste: 'clipboard-paste', shot: 'camera',
  prevtrack: 'skip-back', nexttrack: 'skip-forward', screenoff: 'monitor-off', moon: 'moon', erase: 'delete', taste: 'thumbs-up', undo: 'undo-2' };
const n = x => String(+(+x).toFixed(3));
function paths(name) {   // as work/icons/make-lucide.mjs does it: every shape as a path
  if (!L[name]) throw new Error(name + ': not in Lucide');
  const body = L[name].body, out = [];
  if (/transform=|<(line|poly|text|use|defs|ellipse)/.test(body)) throw new Error(name + ': a shape this script does not convert');
  for (const [, tag, rest] of body.matchAll(/<(path|circle|rect)\b([^>]*)>/g)) {
    const a = Object.fromEntries([...rest.matchAll(/([a-z-]+)="([^"]*)"/g)].map(m => [m[1], m[2]]));
    if (tag === 'path') out.push(a.d);
    else if (tag === 'circle') { const r = +a.r; out.push(`M${n(a.cx - r)} ${n(a.cy)}a${n(r)} ${n(r)} 0 1 0 ${n(2 * r)} 0a${n(r)} ${n(r)} 0 1 0-${n(2 * r)} 0`); }
    else { const w = +a.width, h = +a.height, r = +(a.rx || a.ry || 0), x = +(a.x || 0), y = +(a.y || 0), c = (dx, dy) => `a${n(r)} ${n(r)} 0 0 1 ${n(dx)} ${n(dy)}`;
      out.push(`M${n(x + r)} ${n(y)}h${n(w - 2 * r)}${c(r, r)}v${n(h - 2 * r)}${c(-r, r)}h${n(2 * r - w)}${c(-r, -r)}v${n(2 * r - h)}${c(r, -r)}z`); }
  }
  if (!out.length || out.length !== (body.match(/<(path|circle|rect)\b/g) || []).length) throw new Error(name + ': lost a shape');
  return out;
}
fs.writeFileSync(new URL('../static/icons-phone.js', import.meta.url), `'use strict';
/* The phone page's own icons on top of icons.js: Lucide (https://lucide.dev, ISC License, Copyright (c) Lucide Icons and
   Contributors; some shapes from Feather, MIT License, Copyright (c) Cole Bemis), unchanged shapes. Made by
   tools/make-phone-icons.mjs, never by hand. Then all of them become symbols: <svg class="ic"><use href="#i-gear"/></svg>. */
Object.assign(window.SuiteIcons, {
${Object.entries(MAP).map(([k, l]) => `  ${k}: [${paths(l).map(d => `'${d}'`).join(', ')}],${k === l ? '' : ' // ' + l}`).join('\n')}
});
(() => {
  const NS = 'http://www.w3.org/2000/svg', sprite = document.getElementById('sprite');
  for (const [name, shapes] of Object.entries(window.SuiteIcons)) {
    const s = document.createElementNS(NS, 'symbol');
    s.setAttribute('id', 'i-' + name); s.setAttribute('viewBox', '0 0 24 24');
    for (const d of shapes) { const p = document.createElementNS(NS, 'path'); p.setAttribute('d', d); s.appendChild(p); }
    sprite.appendChild(s);
  }
})();
`);
console.log(Object.keys(MAP).length, 'icons');
