'use strict';
/* The phone page's own icons on top of icons.js: Lucide (https://lucide.dev, ISC License, Copyright (c) Lucide Icons and
   Contributors; some shapes from Feather, MIT License, Copyright (c) Cole Bemis), unchanged shapes. Made by
   tools/make-phone-icons.mjs, never by hand. Then all of them become symbols: <svg class="ic"><use href="#i-gear"/></svg>. */
Object.assign(window.SuiteIcons, {
  tap: ['M22 14a8 8 0 0 1-8 8m4-11v-1a2 2 0 0 0-2-2a2 2 0 0 0-2 2m0 0V9a2 2 0 0 0-2-2a2 2 0 0 0-2 2v1m0-.5V4a2 2 0 0 0-2-2a2 2 0 0 0-2 2v10', 'M18 11a2 2 0 1 1 4 0v3a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15'], // pointer
  pad: ['M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1 -2 2h-16a2 2 0 0 1 -2 -2v-12a2 2 0 0 1 2 -2z', 'M2 14h20m-10 6v-6'], // touchpad
  kbd: ['M10 8h.01M12 12h.01M14 8h.01M16 12h.01M18 8h.01M6 8h.01M7 16h10m-9-4h.01', 'M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1 -2 2h-16a2 2 0 0 1 -2 -2v-12a2 2 0 0 1 2 -2z'], // keyboard
  kbdown: ['M20 4a2 2 0 0 1 2 2m0 0v10.41M7 16h9M9.69 4H20m-6 4h.01M18 8h.01M2 2l20 20m-2-2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2m2 4h.01M8 12h.01'], // keyboard-off
  chevup: ['m18 15l-6-6l-6 6'], // chevron-up
  warn: ['m21.73 18l-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3M12 9v4m0 4h.01'], // triangle-exclamation-point
  help: ['M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0', 'M9 9.5a3 2.5 0 0 1 6 0c0 2-2 2-3 3.5m0 4h.01'], // circle-question-mark
  fit: ['M3 11a8 8 0 1 0 16 0a8 8 0 1 0-16 0', 'm21 21l-4.35-4.35M8 11h6'], // zoom-out
  zoom: ['M3 11a8 8 0 1 0 16 0a8 8 0 1 0-16 0', 'm21 21l-4.35-4.35M11 8v6m-3-3h6'], // zoom-in
  exit: ['m16 17l5-5l-5-5m5 5H9m0 9H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4'], // log-out
  send: ['M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11zm7.318-19.539l-10.94 10.939'],
  wins: ['M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1 -2 2h-16a2 2 0 0 1 -2 -2v-12a2 2 0 0 1 2 -2z', 'M14 4v4m4-4v4M2 8h20'], // app-window
  copy: ['M10 8h10a2 2 0 0 1 2 2v10a2 2 0 0 1 -2 2h-10a2 2 0 0 1 -2 -2v-10a2 2 0 0 1 2 -2z', 'M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2'],
  paste: ['M12 14h8M16 4h2a2 2 0 0 1 2 2v2.37M17 17l3-3l-3-3', 'M8 4H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-.37', 'M9 2h6a1 1 0 0 1 1 1v2a1 1 0 0 1 -1 1h-6a1 1 0 0 1 -1 -1v-2a1 1 0 0 1 1 -1z'], // clipboard-paste
  shot: ['M13.997 4a2 2 0 0 1 1.76 1.05l.486.9A2 2 0 0 0 18.003 7H20a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V9a2 2 0 0 1 2-2h1.997a2 2 0 0 0 1.759-1.048l.489-.904A2 2 0 0 1 10.004 4z', 'M9 13a3 3 0 1 0 6 0a3 3 0 1 0-6 0'], // camera
  prevtrack: ['M17.971 4.285A2 2 0 0 1 21 6v12a2 2 0 0 1-3.029 1.715l-9.997-5.998a2 2 0 0 1-.003-3.432zM3 20V4'], // skip-back
  nexttrack: ['M21 4v16M6.029 4.285A2 2 0 0 0 3 6v12a2 2 0 0 0 3.029 1.715l9.997-5.998a2 2 0 0 0 .003-3.432z'], // skip-forward
  screenoff: ['M12 17v4m5-4H4a2 2 0 0 1-2-2V5a2 2 0 0 1 1.184-1.826M2 2l20 20M8 21h8M8.656 3H20a2 2 0 0 1 2 2v10a2 2 0 0 1-.293 1.042'], // monitor-off
  moon: ['M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401'],
  erase: ['M10 5a2 2 0 0 0-1.344.519l-6.328 5.74a1 1 0 0 0 0 1.481l6.328 5.741A2 2 0 0 0 10 19h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm2 4l6 6m0-6l-6 6'], // delete
  taste: ['M15 5.88L14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88M7 10v12'], // thumbs-up
  undo: ['M9 14L4 9l5-5', 'M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11'], // undo-2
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
