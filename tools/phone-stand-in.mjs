// The PC that the phone page is tried against: no server.py, no real screen, nothing is clicked or typed anywhere. For
// shoot-phone.mjs (pictures) and touch-check.mjs (fingers). The page keeps what it told the PC in window.__sent.
import fs from 'node:fs'; import http from 'node:http'; import path from 'node:path';
const STATIC = path.resolve(import.meta.dirname, '..', 'static');
const py = fs.readFileSync(path.join(STATIC, '..', 'server.py'), 'utf8'), pub = new Set([.../PUBLIC_FILES = \{([^}]*)\}/.exec(py)[1].replace(/#.*/g, '').matchAll(/"([^"]+)"/g)].map(m => m[1]));
const TYPES = { html: 'text/html', js: 'text/javascript', css: 'text/css', json: 'application/json', png: 'image/png', mp4: 'video/mp4' };
const CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; connect-src 'self'; manifest-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";
const WINS = [['main.py - project', 'editor', 'VS Code'], ['Inbox and a long title that does not fit on one line of a phone', 'browser', 'Chrome'], ['Scene.blend', 'blender', 'Blender']].map(([title, app, name], i) => ({ id: i + 1, title, app, name, active: !i, min: i === 1 }));
const PC = { 'clipboard/get': { text: 'Text copied on the PC,\nwith a second line.', cut: false }, 'clipboard/set': { ok: true }, windows: { windows: WINS }, 'front-rect': { x: .1, y: .1, w: .5, h: .5 }, window: { ok: true }, 'open-folder': { ok: true } };
import { taste } from './taste-stand-in.mjs';
export const state = { signed: true, asked: [], taste: true };   // asked: every /pc request
export const srv = http.createServer((q, r) => {
  const p = q.url.split('?')[0].slice(1), j = (o, s = 200) => { r.writeHead(s, { 'content-type': 'application/json' }); r.end(JSON.stringify(o)); };
  if (p === 'api/check') return j({ ok: state.signed, digits: 8, finger: 'A8CF593E8E489A3B1E3FDC3E175838A0EBE05F499B890F2CC0AFA6F85ACFA3E4' });
  if (p === 'login') return j({ error: 'wrong' }, 401);
  if (p.startsWith('pc/')) { let body = ''; q.on('data', d => { body += d; }); q.on('end', () => { state.asked.push({ name: p.slice(3), body }); if (p.startsWith('pc/taste/')) taste(p.slice(9), JSON.parse(body), r, j, state.taste); }); }
  if (p.startsWith('pc/taste/')) return;
  if (p.startsWith('pc/')) return PC[p.slice(3)] ? j(PC[p.slice(3)]) : j({ error: 'failed' }, 500);
  const f = p || 'index.html';
  if (p && !pub.has(p)) { r.writeHead(404); return r.end(); }
  r.writeHead(200, { 'content-type': TYPES[f.split('.').at(-1)], 'content-security-policy': CSP, 'cache-control': 'no-store' }); r.end(fs.readFileSync(path.join(STATIC, f)));
});
await new Promise(ok => srv.listen(0, '127.0.0.1', ok));
export const url = `http://127.0.0.1:${srv.address().port}/`;
export const init = (store) => `(()=>{ Object.defineProperty(navigator,'clipboard',{value:{writeText:async()=>{},readText:async()=>{window.__reads=(window.__reads||0)+1;return window.__copied||''}}}); if(localStorage.getItem('_t')!==${JSON.stringify(store.theme)}){for(const [k,v] of Object.entries(${JSON.stringify(store)}))localStorage.setItem(k,v);localStorage.setItem('_t',${JSON.stringify(store.theme)})}
 {const s=new CSSStyleSheet();s.replaceSync('*{scrollbar-width:none}');addEventListener('DOMContentLoaded',()=>{document.adoptedStyleSheets=[s]})} // a phone's bars take no room
 window.__csp=[];addEventListener('securitypolicyviolation',e=>__csp.push(e.violatedDirective+' '+e.blockedURI));addEventListener('error',e=>__csp.push(String(e.message)));
 window.WebSocket=class{constructor(u){this.readyState=0;this.u=u;setTimeout(()=>this.up(),30)}
  up(){this.readyState=1;this.onopen&&this.onopen();if(!/\\/ws/.test(this.u))return;const s=o=>this.onmessage({data:JSON.stringify(o)});
   s({t:'meta',mon:0,count:2,w:1920,h:1080,mons:[],q:'auto',lv:'high',fps:60,audio:true,codec:'jpeg',ro:false,pc:true});
   const c=document.createElement('canvas');c.width=1280;c.height=720;const g=c.getContext('2d');g.fillStyle='#dfe7f5';g.fillRect(0,0,1280,720);g.fillStyle='#fff';g.fillRect(120,60,900,560);g.fillStyle='#333';g.font='28px sans-serif';for(let i=0;i<14;i++)g.fillText('A window on the PC, line '+(i+1),160,110+i*36);
   const pic=()=>c.toBlob(async b=>{if(this.readyState!==1)return;const a=new Uint8Array(await b.arrayBuffer()),d=new Uint8Array(a.length+9);new DataView(d.buffer).setUint32(5,0xffffffff);d.set(a,9);this.onmessage({data:d.buffer})},'image/jpeg');pic();this.i=setInterval(pic,400);
   s({t:'cur',x:.4,y:.4,k:'arrow',s:0});s({t:'front',app:'browser',name:'Chrome'})}
  send(m){const o=JSON.parse(m);if(!/^(ack|ping)$/.test(o.t))(window.__sent=window.__sent||[]).push(o);if(o.t==='ping')this.onmessage({data:JSON.stringify({t:'pong',n:o.n})})}
  close(){this.readyState=3;clearInterval(this.i)}};})()`;
export const CHECK = `(()=>{const bad=[];const wide=n=>{const g=document.createRange();g.selectNodeContents(n);return g.getBoundingClientRect().width};const room=n=>{const c=getComputedStyle(n);return n.getBoundingClientRect().width-(c.overflowX==='visible'||/flex/.test(c.display)?0:parseFloat(c.paddingLeft)+parseFloat(c.paddingRight))};const seen=n=>{const r=n.getBoundingClientRect();return r.width&&r.height&&getComputedStyle(n).visibility!=='hidden'};
 for(const n of document.querySelectorAll('button,button span,.label,h2,h3'))if(seen(n)&&wide(n)>room(n)+1&&getComputedStyle(n).display!=='inline'&&!n.matches('.win *'))bad.push('cut: '+(n.id||n.className)+' '+n.textContent.trim().slice(0,30)+' '+Math.round(wide(n))+'>'+Math.round(room(n)));
 for(const u of document.querySelectorAll('.ic use'))if(seen(u.parentNode)){const b=u.getBBox();if(!b.width&&!b.height)bad.push('empty icon '+u.getAttribute('href'))}
 for(const b of document.querySelectorAll('#dock .tool,.sheet:not([hidden]) button,#strip:not([hidden]) button,#taste:not([hidden]) button'))if(seen(b)){const r=b.getBoundingClientRect(),a=getComputedStyle(b,'::after'),e=b.matches('.close,.sheet-h .cap,#strip .cap')?[-2*parseFloat(a.left)||0,-2*parseFloat(a.top)||0]:[0,0];if(r.width+e[0]<43.5||r.height+e[1]<43.5)bad.push('small: '+(b.id||b.textContent.trim())+' '+r.width.toFixed(0)+'x'+r.height.toFixed(0))}
 return [...new Set(bad)].concat(window.__csp)})()`;
