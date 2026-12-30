// Taste boards for the stand-in PC: made-up pictures in the server's memory. No Overarch, no store, no file is read or written.
const pics = (list, words = {}) => list.map(([w, h], k) => ({ id: String(k + 1), label: words[k] || `Version ${k + 1}`, about: k ? '' : 'Rounder corners and a warmer blue', film: false, sound: false, width: w, height: h, small: true, verdict: '', notes: [], marks: [] }));
const min = 6e4, day = 864e5, now = Date.now();
let rev = 1, n = 50;
export const boards = [
  { id: 'a', project: 'Game', title: 'Main menu, second round', question: 'Which of these menus feels right? The first has the big logo, the others put the buttons first.', made: now - 9 * min, changed: now, done: false, notes: [],
    items: pics([[1600, 900], [900, 1600], [1200, 1200], [64, 64], [1600, 900], [1600, 900], [1600, 900], [1600, 900], [1600, 900]], { 1: 'Tall, with a name that is long enough to need more than one line on a phone' }) },
  { id: 'b', project: 'Relay', title: 'New icon', question: 'Keep it?', made: now - day, changed: now, done: false, notes: [], items: pics([[1024, 1024]]) },
  { id: 'c', project: 'Easel', title: 'Brush panel', question: 'Which one?', made: now - 6 * day, changed: now - 5 * day, done: true, notes: [{ n: 1, t: now, words: 'The second, but with the colours of the first.' }], items: pics([[1600, 900], [1600, 900], [1600, 900]]) },
];
boards[0].items[4].marks = [{ x: .1, y: .15, w: .3, h: .4, words: 'too crowded here', n: 9, t: now }];
['no', 'yes', 'maybe'].forEach((v, k) => { boards[2].items[k].verdict = v; });
const judged = b => b.items.filter(i => i.verdict).length, full = b => ({ ...b, judged: judged(b), last: b.last || 0 });
const short = b => ({ ...full(b), items: undefined, notes: undefined, count: b.items.length, votes: Object.fromEntries(['yes', 'no', 'maybe'].map(v => [v, b.items.filter(i => i.verdict === v).length])),
  pictures: b.items.slice(0, 4).map(i => ({ item: i.id, film: false, small: true, verdict: i.verdict })), said: b.notes[0] ? b.notes[0].words : '' });
function draw(b, i) {
  const c = `hsl(${(i.id * 67 + b.id.charCodeAt(0) * 40) % 360} 55% `, { width: w, height: h } = i, u = Math.min(w, h) / 10;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><rect width="${w}" height="${h}" fill="${c}88%)"/><rect x="${u}" y="${u}" width="${w - 2 * u}" height="${u * 2}" rx="${u / 2}" fill="${c}45%)"/>` +
    [4, 5.6, 7.2].map(y => `<rect x="${w / 2 - 2.5 * u}" y="${y * u}" width="${5 * u}" height="${u}" rx="${u / 2}" fill="${c}62%)"/>`).join('') + `<circle cx="${w - u}" cy="${h - u}" r="${u / 2}" fill="#111"/></svg>`;
}
export function taste(name, q, r, j, on) {
  if (!on) return name === 'state' ? j({ on: false }) : j({ error: 'no_taste' }, 404);
  if (name === 'state') return j({ on: true, rev, open: boards.filter(b => !b.done).length });
  if (name === 'boards') return j({ rev, boards: boards.map(short) });
  const b = boards.find(x => x.id === q.id), i = b && b.items.find(x => x.id === (q.item || q.about));
  if (!b) return j({ error: 'refused', text: 'There is no such board.' }, 409);
  if (name === 'picture') { r.writeHead(200, { 'content-type': 'image/svg+xml' }); return r.end(draw(b, i)); }
  if (name === 'judge') i.verdict = q.verdict;
  if (name === 'say') (i || b).notes.push({ n: ++n, t: now, words: q.words });
  if (name === 'remove') for (const x of [b, ...b.items]) { x.notes = x.notes.filter(t => t.n !== q.n); if (x.marks) x.marks = x.marks.filter(t => t.n !== q.n); }
  if (name === 'done') { b.done = true; b.changed = Date.now(); }
  if (name !== 'board') { rev++; b.last = ++n; }
  return j({ rev, board: full(b) });
}
