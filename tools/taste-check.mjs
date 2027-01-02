// The Taste page in a real (headless) Chrome with real fingers, against made-up boards: turning, zooming, answering, writing
// at iPhone sizes, and pictures of it.   SHOTS=<folder> sh tools/lock-run.sh taste
import assert from 'node:assert/strict'; import fs from 'node:fs'; import path from 'node:path';
import { browser, sleep } from 'file:///D:/claude/claude%20app/kit/check/cdp.mjs';
import { state, srv, url, init, CHECK } from './phone-stand-in.mjs';
import { boards } from './taste-stand-in.mjs';
const out = path.resolve(process.argv[2]); fs.mkdirSync(out, { recursive: true });
const br = await browser(), failed = []; let done = 0; const fresh = structuredClone(boards);
try {
  for (const [size, w, h, theme] of [['upright', 390, 844, 'dark'], ['mini', 375, 812, 'light'], ['small', 320, 568, 'light'], ['sideways', 844, 390, 'dark'], ['se-sideways', 667, 375, 'light']]) {
    boards.splice(0, 9, ...structuredClone(fresh)); state.asked.length = 0;
    const p = await br.page(url, { w, h, dpr: 2, theme, init: init({ theme }), wait: 1200 });
    await p.s('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
    const touch = (type, pts) => p.s('Input.dispatchTouchEvent', { type, touchPoints: pts.map(([x, y], id) => ({ x, y, id })) });
    const box = q => p.eval(`(()=>{const r=document.querySelector(${JSON.stringify(q)}).getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2,w:r.width,h:r.height,l:r.left,t:r.top,r:r.right,b:r.bottom}})()`);
    const tap = async q => { await p.eval(`document.querySelector(${JSON.stringify(q)}).scrollIntoView({block:'nearest',inline:'nearest'});0`); const b = await box(q); assert.ok(b.w, q + ' is not on the screen'); await touch('touchStart', [[b.x, b.y]]); await sleep(40); await touch('touchEnd', []); await sleep(420); };
    const slide = async (from, to) => { await touch('touchStart', from); for (let i = 1; i <= 10; i++) { await sleep(16); await touch('touchMove', from.map(([x, y], f) => [x + (to[f][0] - x) * i / 10, y + (to[f][1] - y) * i / 10])); } await touch('touchEnd', []); await sleep(450); };
    const seen = q => p.eval(`new Promise(ok=>{const n=document.querySelector(${JSON.stringify(q)});if(!n)return ok(0);const o=new IntersectionObserver(l=>{o.disconnect();ok(l[0].intersectionRatio)});o.observe(n)})`);   // the part of it that nothing cuts off
    const wrote = () => state.asked.filter(a => /judge|say|remove|undo|done/.test(a.name)).map(a => a.name.slice(6) + ' ' + a.body), name = () => p.eval(`document.querySelector('#tasteName').textContent`);
    const scale = () => p.eval(`(()=>{const k=[...document.querySelectorAll('.t-thumb')].findIndex(t=>t.classList.contains('on'));const n=document.querySelectorAll('.t-pic')[k];return n.getBoundingClientRect().width/n.offsetWidth})()`);
    const shot = async n => { await sleep(300); await p.shot(path.join(out, `taste-${size}-${theme}-${n}.png`)); };
    const check = async (what, work) => { try { await work(); assert.deepEqual(await p.eval(CHECK), []); done++; } catch (e) { failed.push(`${size}, ${what}: ${e.message.split('\n').slice(0, 9).join(' ')}`); } };
    const inDock = await p.eval(`document.querySelector('#tasteBtn').offsetWidth>0`);
    await check('the way in', async () => {
      assert.equal(inDock, Math.min(w, h) >= 372, 'boards wait, so it is in the bar'); await shot('1-dock');
      if (inDock) await tap('#tasteBtn'); else { await tap('#moreBtn'); await sleep(300); await tap('#tasteRow'); }
      await sleep(500); assert.equal(await p.eval(`document.querySelectorAll('.t-board img').length`), 8);
    });
    await check('the list', async () => { await shot('2-list'); assert.equal(await p.eval(`document.documentElement.scrollWidth>innerWidth`), false); });
    await check('a board', async () => {
      await tap('.t-board'); await sleep(500); await shot('3-board');
      const s = await box('#tasteStage'), v = await box('#tasteVotes'), a = await box('.t-pic img'); assert.ok(v.b <= h && v.t >= 0, 'the answers are on the screen'); assert.ok(await p.eval(`(()=>{const n=document.querySelector('#tasteAsk');return n.scrollHeight<=n.clientHeight+1})()`), 'the whole question is seen');
      assert.ok(s.h >= Math.min(170, h * .4), 'stage ' + s.h); assert.ok(a.w > s.w * .9 || a.h > s.h * .9, `picture ${a.w}x${a.h} in ${s.w}x${s.h}`);
    });
    await check('turning', async () => {
      const s = await box('#tasteStage'), l = s.l + s.w * .8, r = s.l + s.w * .3;
      await slide([[l, s.y]], [[r, s.y + 5]]); assert.match(await name(), /^2 of 9/); await slide([[r, s.y]], [[l, s.y]]); assert.match(await name(), /^1 of 9/);
      await tap('#tasteNext'); assert.match(await name(), /^2 of 9/); await tap('.t-thumb:nth-child(4)'); assert.match(await name(), /^4 of 9/);
      const tiny = await box('.t-slot:nth-child(4) .t-pic'); assert.equal(tiny.w % 64, 0); await tap('.t-thumb:nth-child(1)');
    });
    await check('every picture is seen', async () => {
      for (let k = 1; k <= 9; k++) { await tap(`.t-thumb:nth-child(${k})`); await sleep(100); const part = await seen(`.t-slot:nth-child(${k}) .t-pic img`); assert.ok(part > .98, `picture ${k}: ${part}`); }
      await tap('.t-thumb:nth-child(1)');
    });
    await check('zooming', async () => {
      const s = await box('#tasteStage'); await slide([[s.x - 25, s.y], [s.x + 25, s.y]], [[s.x - 75, s.y], [s.x + 75, s.y]]); const z = await scale(); assert.ok(z > 2.4 && z < 3.3, 'zoom ' + z);
      await slide([[s.x + 40, s.y]], [[s.x - 40, s.y]]); assert.match(await name(), /^1 of 9/); await shot('4-zoomed');
      for (let i = 0; i < 2; i++) { await touch('touchStart', [[s.x, s.y]]); await sleep(30); await touch('touchEnd', []); await sleep(80); } await sleep(400); assert.equal(Math.round(await scale() * 100), 100);
      assert.equal(await p.eval('visualViewport.scale'), 1, 'the page itself stays as it is');
    });
    await check('answering', async () => {
      assert.deepEqual(wrote(), []); await tap('#tasteVotes [data-v="maybe"]'); await tap('#tasteVotes [data-v="yes"]'); await tap('#tasteNext'); await tap('#tasteVotes [data-v="no"]'); await tap('.t-thumb:nth-child(3)'); await tap('#tasteVotes [data-v="maybe"]'); await tap('#tasteVotes [data-v="maybe"]');
      assert.deepEqual(wrote().map(x => JSON.parse(x.slice(6)).verdict), ['maybe', 'yes', 'no', 'maybe', '']); await tap('.t-thumb:nth-child(1)');
    });
    await check('writing', async () => {
      await tap('#tasteField'); assert.equal(await p.eval('document.activeElement.id'), 'tasteField'); await p.s('Input.insertText', { text: 'The blue is good' });
      await p.eval(`Object.defineProperty(visualViewport,'height',{configurable:true,get:()=>innerHeight-${h > w ? 300 : 200}});layout();0`); await sleep(500); await shot('5-writing');   // the phone keyboard is up
      const f = await box('#tasteField'), top = h - (h > w ? 300 : 200); assert.ok(f.b <= top + 1 && f.t >= 0, `the field ends at ${f.b}, the keyboard starts at ${top}`); const s = await box('#tasteSave'); assert.ok(s.b <= top + 1);
      await tap('#tasteSave'); await p.eval(`delete visualViewport.height;layout();0`); await sleep(300); assert.match(wrote().at(-1), /^say .*The blue is good/); assert.equal(await p.eval(`document.querySelector('#tasteField').value`), '');
      assert.deepEqual(await p.eval(`(window.__sent||[]).filter(m=>/^(text|key|click|move|down|combo)$/.test(m.t))`), [], 'nothing of it reaches the PC');
    });
    await check('marks and words', async () => { await tap('.t-thumb:nth-child(5)'); await sleep(600);
      const s = await box('#tasteStage'), a = await box('.t-slot:nth-child(5) .t-pic img'), m = await box('.t-slot:nth-child(5) .t-spot'); for (const r of [a, m]) assert.ok(r.w > 20 && r.l >= s.l - 1 && r.r <= s.r + 1 && r.t >= s.t - 1 && r.b <= s.b + 1, `on the stage: ${JSON.stringify(r)}`); assert.ok(await seen('.t-slot:nth-child(5) .t-spot') > .98, 'the mark is seen'); await shot('6-marks'); assert.equal(await p.eval(`document.querySelector('#tasteSaid').textContent`), '1too crowded here'); });
    await check('the end of the panel', async () => { await tap('.t-thumb:nth-child(1)'); await p.eval(`document.querySelector('#tastePanel').scrollTop=9999;0`); await shot('7-panel-end'); await tap('#tasteDone'); await sleep(500); assert.match(wrote().at(-1), /^done/); assert.equal(await p.eval(`document.querySelectorAll('.t-board').length`), 3); });
    await check('out', async () => { await tap('#tasteClose'); await sleep(500); assert.equal(await p.eval(`document.querySelector('#taste').hidden`), true); assert.equal(await p.eval('ws.readyState'), 1); });
    await p.close();
  }
} finally { await br.close(); srv.close(); }
console.log(`${done} passed, ${failed.length} failed`); console.log(failed.join('\n')); process.exit(failed.length ? 1 : process.exitCode ?? 0);
