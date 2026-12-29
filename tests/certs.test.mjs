// The one-time certificate setup on the sign-in page: the steps, their order, the fingerprint, and where Safari is needed.
//   node --test tests/certs.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { launch, STATIC } from './harness.mjs';

const FINGER = 'A8CF593E8E489A3B1E3FDC3E175838A0EBE05F499B890F2CC0AFA6F85ACFA3E4';
const PHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) ';
const SAFARI = PHONE + 'Version/26.0 Mobile/15E148 Safari/604.1';
const html = fs.readFileSync(path.join(STATIC, 'index.html'), 'utf8');
const card = html.slice(html.indexOf('<section id="certSteps"'), html.indexOf('</section>', html.indexOf('<section id="certSteps"')));
const words = s => s.replace(/<[^>]+>/g, '').replace(/&gt;/g, '>').replace(/&amp;/g, '&').replace(/\s+/g, ' ').trim();
const open = (userAgent, more = {}) => launch({ signedIn: false, standalone: false, userAgent, routes: { 'api/check': { ok: false, digits: 8, finger: FINGER } }, ...more });

test('the steps are in the right order', () => {
  const steps = [...card.slice(card.indexOf('<ol')).matchAll(/<li>([\s\S]*?)<\/li>/g)].map(m => words(m[1])).slice(0, 6);
  for (const [i, want] of [/^Remove the old one\..*General > VPN & Device Management.*Remove Profile/, /^Download\..*Allow/, /^Compare\..*Profile Downloaded.*More Details.*SHA-256.*on your PC's screen.*don't install.*Compare with the PC, not with this/,
    /^Install\..*top right.*passcode.*Done/, /^Turn on trust\..*General > About > Certificate Trust Settings.*PhoneRemote local CA/, /^Check\..*open the page again.*Not Secure/].entries()) assert.match(steps[i], want);
  assert.equal(card.match(/href="phoneremote-ca\.cer"/g).length, 1);
});
test('it says what to do if the warning stays, and never to tap past it', () => {
  const t = words(card);
  assert.match(t, /Still a warning\?/); assert.match(t, /Don't tap past the warning, and don't enter your PIN/); assert.match(t, /8 minutes/);
  assert.doesNotMatch(t, /visit this website|Show Details|Proceed|ignore/i);
});
test('Safari gets the steps, with the fingerprint in the PC window\'s rows', async () => {
  for (const ua of [SAFARI, 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Safari/605.1.15']) {
    const app = await open(ua);
    assert.equal(app.$('#certSafari').hidden, true); assert.equal(app.$('#certHow').hidden, false);
    const rows = [...app.$('#certFinger').children].map(n => n.textContent.trim());
    assert.equal(rows.length, 4); assert.equal(rows[0], 'A8 CF 59 3E 8E 48 9A 3B'); assert.equal(rows.join('').replace(/ /g, ''), FINGER);
  }
});
test('the home-screen app and other browsers on an iPhone send you to Safari, with the address', async () => {
  for (const [ua, more, want] of [[PHONE + 'Mobile/15E148', { standalone: true }, /home-screen app/], [SAFARI, { standalone: true }, /home-screen app/],
    [PHONE + 'CriOS/140.0.1 Mobile/15E148 Safari/604.1', {}, /another browser/], [PHONE + 'FxiOS/140.0 Mobile/15E148 Safari/605.1.15', {}, /another browser/],
    [PHONE + 'Version/18.0 EdgiOS/140.0 Mobile/15E148 Safari/604.1', {}, /another browser/], [PHONE + 'Mobile/15E148', {}, /another browser/]]) {
    const app = await open(ua, more);
    assert.equal(app.$('#certSafari').hidden, false, ua); assert.equal(app.$('#certHow').hidden, true, ua);
    assert.match(app.$('#certWhere').textContent, want); assert.equal(app.$('#certUrl').textContent, app.get("location.protocol + '//' + location.host")); assert.match(app.get("location.protocol + '//' + location.host"), /^https:/);
  }
});
test('a PC or an Android phone keeps the steps', async () => {
  for (const ua of ['Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36', 'Mozilla/5.0 (Linux; Android 16) Chrome/140.0 Mobile Safari/537.36']) {
    const app = await open(ua); assert.equal(app.$('#certSafari').hidden, true); assert.equal(app.$('#certHow').hidden, false);
  }
});
test('a fingerprint that is none is not shown', async () => {
  for (const finger of [undefined, '', 'A8', '<b>' + FINGER, 5, null]) {
    const app = await open(SAFARI, { routes: { 'api/check': { ok: false, digits: 8, finger } } });
    assert.equal(app.$('#certFinger').children.length, 0, String(finger));
  }
});
