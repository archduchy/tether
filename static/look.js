'use strict';
// The chosen look on <html> before the first paint (the CSP allows no script in the page itself). It loads in the page's
// head; app.js has the same choices and changes them. Without this file the page starts dark and switches a moment later.
try {
  const root = document.documentElement, get = k => localStorage.getItem(k), accent = get('accent');
  if (get('theme') === 'light') root.classList.add('light');
  if (get('still') === '1') root.classList.add('still');
  if (/^(violet|pink|ocean|slate)$/.test(accent)) root.dataset.accent = accent;
} catch (e) { console.warn('look:', e); }
