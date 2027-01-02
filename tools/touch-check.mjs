// Real fingers (touch events of a headless Chrome) on the phone page at iPhone sizes, against the stand-in PC.
// Nothing is clicked or typed on this PC, and the clipboard is a stand-in too.
//   sh tools/lock-run.sh touch [iPhone|small|large|sideways]
// It gives the lock back after 8 minutes whatever happens.
import assert from 'node:assert/strict';
import { browser, sleep } from 'file:///D:/claude/claude%20app/kit/check/cdp.mjs';
import { state, srv, url, init, CHECK } from './phone-stand-in.mjs';
const br = await browser(), failed = [];
let done = 0;
const sizes = [['iPhone', 390, 844], ['small', 320, 568], ['large', 430, 932], ['sideways', 844, 390]].filter(([n]) => !process.argv[2] || n === process.argv[2]);
setTimeout(async () => { console.log(`too slow: ${done} passed, ${failed.length} failed`); await br.close(); process.exit(1); }, 480000).unref();
try {
  for (const [size, w, h] of sizes) {
    const p = await br.page(url, { w, h, dpr: 2, init: init({ theme: 'dark' }), wait: 900 });
    await p.s('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
    const touch = (type, points) => p.s('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y], id) => ({ x, y, id })) });
    const tapAt = async (x, y, ms = 40) => { await touch('touchStart', [[x, y]]); await sleep(ms); await touch('touchEnd', []); };
    const boxOf = q => p.eval(`(()=>{const r=document.querySelector(${JSON.stringify(q)}).getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2,w:r.width,h:r.height,l:r.left,r:r.right}})()`);
    const tap = async q => { await p.eval(`document.querySelector(${JSON.stringify(q)}).scrollIntoView({block:'center'});0`); const b = await boxOf(q); await tapAt(b.x, b.y); await sleep(60); };
    const slide = async (from, to, steps = 12, step = 16) => {
      await touch('touchStart', from);
      for (let i = 1; i <= steps; i++) { await sleep(step); await touch('touchMove', from.map(([x, y], f) => [x + (to[f][0] - x) * i / steps, y + (to[f][1] - y) * i / steps])); }
      await touch('touchEnd', []);
    };
    const sent = async () => (await p.eval(`(()=>{const s=window.__sent||[];window.__sent=[];return s})()`)).filter(m => /^(move|rel|down|up|click|scroll|key|combo|text)$/.test(m.t));
    const words = l => l.map(m => m.t + (m.b ? ':' + m.b : '') + (m.key ? ':' + m.key : '') + (m.mods ? ' [' + m.mods.join('+') + ']' : '')).filter((x, i, a) => x !== a[i - 1]);
    const keys = async on => { if (await p.eval(`sheet==='keys'`) !== on) { await tap('#keysBtn'); await sleep(600); } };
    const settle = async () => { await sleep(650); await sent(); };
    const check = async (name, work) => { const t = Date.now(); try { await p.eval('mods.clear();kept.clear();syncMods();closeSheets();0'); await settle(); await work(); done++; console.log(`ok ${size}: ${name} (${Date.now() - t} ms)`); } catch (e) { failed.push(name); console.log(`FAILED ${size}: ${name}: ${e.message.split('\n').slice(0, 12).join(' ')}`); } };
    const pic = await p.eval(`(()=>{const g=geom();return {x:SX+g.ox+g.pw/2,y:SY+g.oy+g.ph/2}})()`), arm = async k => { await keys(true); await tap(`#keys [data-mod="${k}"]`); await keys(false); };

    await check('a tap with Ctrl, once', async () => {
      await arm('ctrl'); await tapAt(pic.x, pic.y); await sleep(600); await tapAt(pic.x, pic.y); await sleep(100);
      assert.deepEqual(words(await sent()), ['click:left [ctrl]', 'click:left']);
    });
    await check('a drag with Shift', async () => {
      await arm('shift'); await slide([[pic.x - 60, pic.y - 30]], [[pic.x + 60, pic.y + 30]], 20); await sleep(100);
      assert.deepEqual(words(await sent()), ['down:left [shift]', 'move', 'up:left']);
    });
    await check('two fingers with Ctrl scroll with it to the end, and then it is off', async () => {
      await arm('ctrl'); await slide([[pic.x - 30, pic.y + 40], [pic.x + 30, pic.y + 40]], [[pic.x - 30, pic.y - 50], [pic.x + 30, pic.y - 50]], 8); await sleep(3500);
      const l = await sent(), s = l.filter(m => m.t === 'scroll');
      assert.ok(s.length > 5 && s.every(m => String(m.mods) === 'ctrl'), words(l).join()); assert.equal(await p.eval('mods.size'), 0);
    });
    await check('a double tap keeps Ctrl on, underlined, and does not zoom the page', async () => {
      await keys(true); const b = await boxOf('#keys [data-mod="ctrl"]');
      await tapAt(b.x, b.y); await sleep(120); await tapAt(b.x, b.y); await sleep(100);
      assert.equal(await p.eval(`getComputedStyle(document.querySelector('#keys [data-mod="ctrl"]')).textDecorationLine`), 'underline');
      assert.equal(await p.eval('kept.has("ctrl") && visualViewport.scale'), 1);
      assert.equal(await p.eval(`getComputedStyle(document.querySelector('#keysBtn span')).textDecorationLine`), 'underline');
      assert.ok(await p.eval(`parseFloat(getComputedStyle(document.querySelector('#keysBtn span')).paddingBottom)`) >= 3, 'the line in the bar is cut off');
      await keys(false); for (let i = 0; i < 2; i++) { await tapAt(pic.x, pic.y); await sleep(600); }
      assert.deepEqual((await sent()).map(m => String(m.mods)), ['ctrl', 'ctrl']);
      await keys(true); await tap('#keys [data-mod="ctrl"]'); assert.equal(await p.eval('mods.size+kept.size'), 0); await keys(false);
    });
    await check('the ring comes at the finger, wider than it, and goes; it takes no touches', async () => {
      const x = pic.x + 40, y = pic.y - 20;
      // timed in the page: a busy PC answers this script late
      await p.eval(`(()=>{const n=document.getElementById('ring'),t=window.ringTimes={};addEventListener('touchstart',()=>{t.down=performance.now()},{capture:true,once:true});
        const o=new MutationObserver(()=>{if(!n.hidden){t.ring=performance.now();o.disconnect()}});o.observe(n,{attributes:true,attributeFilter:['hidden']})})();0`);
      await touch('touchStart', [[x, y]]);
      await p.eval(`new Promise((r,no)=>{setTimeout(()=>no(new Error('no ring')),3000);const t=setInterval(()=>{if(!document.getElementById('ring').hidden){clearInterval(t);r(0)}},8)})`);
      const after = await p.eval('ringTimes.ring-ringTimes.down'); assert.ok(after > 400, 'too early: ' + after);
      const at = await p.eval(`(()=>{const n=document.getElementById('ring'),a=n.getAnimations();a.forEach(x=>{x.pause();x.currentTime=250});const r=n.getBoundingClientRect(),o={x:r.left+r.width/2,y:r.top+r.height/2,w:r.width,op:getComputedStyle(n).opacity,top:document.elementFromPoint(${x},${y}).id,n:a.length};return o})()`);
      assert.ok(Math.abs(at.x - x) < 1 && Math.abs(at.y - y) < 1 && at.w > 80 && at.op === '1' && at.top === 'cv' && at.n === 1, JSON.stringify(at));
      await touch('touchEnd', []); await sleep(700); assert.equal(await p.eval(`document.getElementById('ring').hidden`), true);
      assert.deepEqual(words(await sent()), ['click:right']);
    });
    await check('with less motion the ring is simply there', async () => {
      await p.eval('setStill(true)'); await p.eval(`ringAt(100,100)`);
      assert.deepEqual(await p.eval(`(()=>{const n=document.getElementById('ring');return [n.getAnimations().length,getComputedStyle(n).opacity,n.hidden]})()`), [0, '1', false]);
      await p.eval('setStill(false)');
    });
    await check('the F keys can be swiped to the end and tapped; up and down the sheet scrolls', async () => {
      await keys(true); await p.eval(`document.querySelector('#fnRow').scrollIntoView({block:'center'});0`); await sleep(100);
      const row = await boxOf('#fnRow'), room = await p.eval(`(()=>{const n=document.querySelector('#fnRow');return n.scrollWidth-n.clientWidth})()`);
      if (room > 0) {
        const shown = await p.eval(`(()=>{const e=document.querySelector('#keys').getBoundingClientRect().right;return [...document.querySelectorAll('#fnRow .cap')].map(b=>{const r=b.getBoundingClientRect();return (e-r.left)/r.width}).find(x=>x<1)})()`);
        assert.ok(shown > .2 && shown < .85, 'the key at the edge does not show that there are more: ' + shown);
        const over = await p.eval(`(()=>{const k=document.querySelector('#keys'),n=document.querySelector('#fnRow'),h=k.querySelector('.sheet-h').getBoundingClientRect(),was=k.scrollTop;k.scrollTop+=n.getBoundingClientRect().top-h.top-4;const y=n.getBoundingClientRect().top+20,hit=document.elementFromPoint(k.getBoundingClientRect().right-6,y),in_=y<h.bottom;k.scrollTop=was;return [in_,!!hit.closest('.sheet-h')]})()`);
        assert.ok(!over[0] || over[1], 'a key shows beside the heading');
        for (let i = 0; i < 6; i++) { await slide([[row.x + 90, row.y]], [[row.x - 90, row.y]], 10); await sleep(250); }
        assert.ok(await p.eval(`document.querySelector('#fnRow').scrollLeft`) > room - 2, 'it did not get to the end');
      }
      assert.deepEqual(await sent(), [], 'a swipe presses no key');
      const f12 = await boxOf('#fnRow [data-k="f12"]'), sheet = await boxOf('#keys');
      assert.ok(f12.r <= sheet.r + .5 && f12.w > 43.5 && f12.h > 43.5, JSON.stringify(f12));
      await tapAt(f12.x, f12.y); await sleep(100); assert.deepEqual(words(await sent()), ['key:f12']);
      const top = await p.eval(`document.querySelector('#keys').scrollTop`), more = await p.eval(`(()=>{const n=document.querySelector('#keys');return n.scrollHeight-n.clientHeight})()`);
      if (more > 30) { const d = top > more / 2 ? 60 : -60; await slide([[row.x, row.y]], [[row.x, row.y + d]], 10); await sleep(300); assert.notEqual(await p.eval(`document.querySelector('#keys').scrollTop`), top); }
      await keys(false);
    });
    await check('Middle: room for a finger, a double tap holds it, a drag on the picture starts at the finger', async () => {
      if (size === 'sideways') { await tap('#modeBtn'); await sleep(400); }
      const m = await boxOf('#mcBtn'), l = await boxOf('#lcBtn'); assert.ok(m.w >= 60 && m.h >= 44 && l.w > m.w, JSON.stringify([m, l]));
      await tapAt(m.x, m.y); await sleep(90); await tapAt(m.x, m.y); await sleep(400);
      assert.deepEqual(words(await sent()), ['down:middle']);
      if (size === 'sideways') { await slide([[pic.x, pic.y]], [[pic.x + 80, pic.y]], 12); await sleep(100); assert.deepEqual(words(await sent()), ['rel']); }
      else { await slide([[pic.x, pic.y]], [[pic.x + 80, pic.y]], 12); await sleep(100); assert.deepEqual(words(await sent()), ['up:middle', 'down:middle', 'move']); }
      await tapAt(m.x, m.y); await sleep(100); assert.deepEqual(words(await sent()), ['up:middle']);
      if (size === 'sideways') { await tap('#modeBtn'); await sleep(400); }
    });
    await check('from the phone’s clipboard, in Send and above the keyboard', async () => {
      await p.eval(`window.__copied='made-up text';0`); state.asked.length = 0;
      assert.equal(await p.eval('window.__reads||0'), 0, 'read without a tap');
      await tap('#sendBtn'); await sleep(600); await tap('#fromBtn'); await sleep(300);
      await tap('#send [data-close]'); await sleep(600);
      await tap('#typeBtn'); await sleep(500); await tap('#stripPaste'); await sleep(300);
      assert.deepEqual(state.asked.filter(a => a.name === 'clipboard/set').map(a => JSON.parse(a.body)), [0, 1].map(() => ({ text: 'made-up text', paste: true, enter: false })));
      assert.equal(await p.eval('typing'), true, 'the keyboard stays'); await p.eval(`document.getElementById('doneBtn').click();0`);
    });
    await check('Fit: only there while zoomed in, one tap shows the whole screen and clicks nothing', async () => {
      const there = () => p.eval(`(()=>{const n=document.getElementById('fitView'),r=n.getBoundingClientRect();return !n.hidden&&n.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))})()`);
      assert.equal(await there(), false);
      await slide([[pic.x - 20, pic.y], [pic.x + 20, pic.y]], [[pic.x - 90, pic.y], [pic.x + 90, pic.y]], 14); await sleep(700);
      assert.ok(await p.eval('zoom') > 1.3, 'not zoomed in'); assert.equal(await there(), true);
      const b = await boxOf('#fitView'); assert.ok(b.w >= 44 && b.h >= 44 && b.l >= 0, JSON.stringify(b));
      await sent(); await tapAt(b.x, b.y); await sleep(700);
      assert.equal(await p.eval('zoom'), 1); assert.equal(await there(), false);
      assert.deepEqual(words(await sent()).filter(x => /click|down|scroll/.test(x)), []);
    });
    await check('an own shortcut: made, sent once with a tap, removed', async () => {
      await keys(true); await tap('#ownBtn'); await sleep(650); await tap('#own [data-own="ctrl"]'); await tap('#own [data-own="shift"]');
      await p.eval(`(()=>{const k=document.getElementById('ownKey');k.value='s';k.dispatchEvent(new Event('change'))})();0`);
      await sleep(500); assert.deepEqual(await p.eval(CHECK), [], 'the sheet'); await tap('#ownAdd'); await sleep(900);
      assert.equal(await p.eval('sheet'), 'keys'); await sent(); await tap('#ownRow button'); await sleep(200);
      const l = (await sent()).filter(m => m.t === 'combo' || m.t === 'key'); assert.equal(l.length, 1, JSON.stringify(l)); assert.match(JSON.stringify(l[0]), /ctrl.*shift.*s/);
      assert.equal(await p.eval(`document.querySelectorAll('#ownRow button').length`), 1); await sleep(400); assert.deepEqual(await p.eval(CHECK), [], 'Keys');
      await tap('#ownBtn'); await sleep(900); await tap('#ownList button'); await sleep(200);
      assert.equal(await p.eval(`document.querySelectorAll('#ownRow button').length`), 0); await p.eval('closeSheets();0');
    });
    await check('nothing cut off, small or blocked on the sheets that changed', async () => {
      for (const id of ['keys', 'own', 'send', 'help']) { await p.eval(`showSheet(${JSON.stringify(id)});0`); await sleep(650); assert.deepEqual(await p.eval(CHECK), [], id); }
      await p.eval('closeSheets();0');
    });
    await p.close();
  }
} finally { await br.close(); srv.close(); }
console.log(`${done} passed, ${failed.length} failed`);
process.exit(failed.length ? 1 : process.exitCode ?? 0);
