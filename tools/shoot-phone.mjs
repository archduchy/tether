// Pictures of the phone page in headless Chrome, against a stand-in PC (no server.py, no real screen, nothing is clicked).
//   SHOTS=<folder> sh tools/lock-run.sh phone
// It holds the shared window lock. It also measures: words that are cut off, missing icons, CSP errors.
import fs from 'node:fs'; import path from 'node:path';
import { browser, sleep } from 'file:///D:/claude/claude%20app/kit/check/cdp.mjs';
import { state, srv, url, init, CHECK } from './phone-stand-in.mjs';
const out = path.resolve(process.argv[2]); fs.mkdirSync(out, { recursive: true });
const br = await browser(), log = [], $ = q => `document.querySelector(${JSON.stringify(q)})`;
try {
  for (const [size, w, h] of [['upright', 390, 844], ['small', 320, 568], ['sideways', 844, 390]]) for (const theme of ['dark', 'light']) {
    const step = async (name, p, act) => { try { if (act) await act(); await sleep(620); await p.shot(path.join(out, `${size}-${theme}-${name}.png`)); for (const b of await p.eval(CHECK)) log.push(`${size} ${name}: ${b}`); } catch (e) { log.push(`FAILED ${size} ${theme} ${name}: ${e.message.split('\n')[0]}`); } };
    const o = { w, h, dpr: 2, theme, init: init({ theme }), wait: 900 };
    state.signed = false; let p = await br.page(url, o);
    await step('01-signin', p);
    const setup = `${$('#certBtn')}.hidden=false;${$('#certBtn')}.click();0`, scroll = y => p.eval(`${$('#login')}.scrollTop=${y};0`);   // shown on https only
    await p.eval(setup); await sleep(400);
    for (let i = 0, y = 0; i < 8; i++, y += Math.round(h * .8)) { await step(`14-setup-${i}`, p, () => scroll(y)); if (await p.eval(`${$('#login')}.scrollTop+innerHeight>=${$('#login')}.scrollHeight-2`)) break; }
    await step('15-setup-not-safari', p, () => p.eval(`${$('#certSafari')}.hidden=false;${$('#certHow')}.hidden=true;${$('#certWhere')}.textContent='This is the home-screen app.';${$('#certUrl')}.textContent='https://192.168.1.103:8765';${$('#certSafari')}.scrollIntoView({block:'center'});0`));
    await p.close(); state.signed = true;
    p = await br.page(url, o); const tap = q => p.eval(`${$(q)}.click();0`), end = async q => { await tap(q + ' [data-close]'); await sleep(400); };
    await step('02-stream', p);
    await step('03-settings', p, () => tap('#moreBtn'));
    await step('04-settings-end', p, async () => { await p.eval(`${$('#more')}.scrollTop=9999;0`); await tap('[data-power="lock"]'); });
    await end('#more');
    await step('05-keys', p, async () => { await tap('#keysBtn'); await tap('#keys [data-mod="ctrl"]'); await tap('#keys [data-mod="ctrl"]'); });
    await step('05-keys-end', p, () => p.eval(`${$('#keys')}.scrollTop=9999;0`)); await tap('#keys [data-mod="ctrl"]'); await p.eval(`${$('#keys')}.scrollTop=0;0`);
    await step('06-windows', p, () => tap('#winBtn')); await end('#windows');
    await step('07-send', p, async () => { await tap('#sendBtn'); await tap('#clipBtn'); }); await end('#send');
    await step('08-toast', p, () => p.eval(`notify('The PC refused this page. Reload it.','error');0`));
    await step('09-help', p, async () => { await tap('#moreBtn'); await sleep(500); await tap('#helpBtn'); }); await end('#help');
    await step('16-ring', p, () => p.eval(`document.documentElement.classList.add('still');ringAt(150,120);clearTimeout(ringTimer);0`));   // it stays for the picture
    await p.eval(`${$('#ring')}.hidden=true;document.documentElement.classList.remove('still');setHold('middle',true);0`);
    await step('17-middle-held', p, async () => { if (size === 'sideways') await tap('#modeBtn'); }); await p.eval(`setHold('middle',false);0`);
    await step('18-gone', p, async () => {   // the PC is gone and does not come back; then a key is tapped
      await p.eval(`{const s=ws;window.WebSocket=class{constructor(){this.readyState=0;setTimeout(()=>{this.readyState=3;if(this.onclose)this.onclose({code:1006})},50)}send(){}close(){this.readyState=3}};s.readyState=3;s.onclose({code:1006})}0`);
      await sleep(700); });
    await step('19-gone-key', p, async () => { await tap('#keysBtn'); await sleep(500); await tap('#keys [data-k]'); });
    await p.close(); p = await br.page(url, o);
    if (size === 'upright') {
      await step('10-focus', p, async () => { await tap('#moreBtn'); await sleep(500); await p.focus($('#fsBtn')); }); await end('#more');
      await step('11-strip', p, () => tap('#typeBtn')); await p.eval(`${$('#doneBtn')}.click();0`); await sleep(400);
      await step('12-toolbar-hidden', p, () => tap('#hideBtn'));
      await step('13-button-gone', p, () => p.eval(`${$('#showBar')}.classList.add('faded');0`));
    }
    await p.close();
  }
} finally { await br.close(); srv.close(); }
console.log(fs.readdirSync(out).length, 'pictures in', out); console.log([...new Set(log)].join('\n') || 'nothing cut off, small, missing or blocked');
process.exit(log.length ? 1 : process.exitCode ?? 0);
