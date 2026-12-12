/* Card UI fixes test (Translate button restore + card-back UI polish) —
 * runs OUTSIDE app/ against the REAL app code (full index.html in jsdom).
 *
 * Asserts on 5 real pack cards + one user-added-style card (no POS):
 *  1. every sense has exactly ONE Translate button, href starts with
 *     https://translate.google.com/?sl=en&tl=fa&text= and the text param
 *     decodes to THAT sense's definition (never the bare headword)
 *  2. Translate and Thesaurus are two separate buttons with spacing
 *     (.stools gap) and >= 44px tap targets
 *  3. Cards list rows cannot overflow a 360px viewport (.t is flex:1 with
 *     min-width:0, small text ellipsizes, fixed buttons stay 44-46px)
 *  4. pluralization: "1 review" / "N reviews" in the Cards list and study
 *  5. zero uncaught page errors
 *
 * Run from the repo root:  node tools/card_ui_fixes_test.mjs
 */
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HTML = path.join(ROOT, 'app', 'index.html');

let failures = 0;
const ok = (cond, label) => {
  console.log((cond ? 'PASS ' : 'FAIL ') + label);
  if (!cond) failures++;
};

function packEntries(file) {
  return JSON.parse(fs.readFileSync(path.join(ROOT, 'app', 'packs', file), 'utf8'));
}
function pick(file, w) {
  const e = packEntries(file).find(x => x.w === w);
  if (!e) throw new Error('word not found in ' + file + ': ' + w);
  return e;
}
const DAY = 86400000;
const past = Date.now() - 2 * DAY;
const mk = (file, w, extra = {}) => {
  const e = pick(file, w);
  return Object.assign({
    id: 't' + (Math.floor(past / 1000) + Math.floor(Math.random() * 1e6)).toString(36),
    w: e.w, ipa: e.ipa || '', senses: e.senses,
    reps: 1, interval: 1, ease: 2.5, due: past, last: past,
    fam: [], src: '', srcs: [], rv: 1
  }, extra);
};
/* 5 real cards: multi-sense, phrasal verb, adjective, noun, verb + no-POS user card */
const seedCards = [
  mk('eiuse-intermediate.json', 'achieve sth', { reps: 1 }),
  mk('eiuse-phrasal-verbs.json', 'point out sth / point sth out', { reps: 1 }),
  mk('eiuse-intermediate.json', 'brave', { reps: 3 }),
  mk('eiuse-intermediate.json', 'advice', { reps: 1 }),
  mk('eiuse-intermediate.json', 'belief', { reps: 2 }),
  { id: 'tmine1', w: 'sweet', ipa: '', reps: 1, interval: 1, ease: 2.5, due: past, last: null,
    fam: [], src: '', srcs: [], rv: 1,
    senses: [{ pos: '', d: 'used to say that you think that something is very good', e: 'Sweet!', syn: [], ant: [] }] }
];

async function runtimeTest() {
  const html = fs.readFileSync(HTML, 'utf8');
  const errs = [];
  const jsdomNoise = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', e => {
    const m = String(e && e.message || e);
    (m.startsWith('Not implemented') ? jsdomNoise : errs).push(m);
  });
  vc.on('error', (...a) => errs.push(a.join(' ')));

  const dom = new JSDOM(html, {
    runScripts: 'dangerously',
    url: 'https://soot2017-hash.github.io/',
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse(w) {
      w.matchMedia = w.matchMedia || (() => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }));
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = w.Element.prototype.scrollIntoView || function () {};
      w.localStorage.setItem('fc_cards_v2', JSON.stringify(seedCards));
      const swText = fs.readFileSync(path.join(ROOT, 'app', 'sw.js'), 'utf8');
      w.fetch = (u) => Promise.resolve({ ok: true, text: () => Promise.resolve(String(u).includes('sw.js') ? swText : '') });
    }
  });
  const w = dom.window;
  await new Promise(r => setTimeout(r, 300));
  const doc = w.document;

  /* ---- 3: Cards list rows fit 360px (structural: no fixed-width overflow) ---- */
  w.location.hash = '#list';
  await new Promise(r => setTimeout(r, 120));
  const rows = [...doc.querySelectorAll('.it')];
  ok(rows.length >= 6, 'Cards list rendered with all fixture rows (got ' + rows.length + ')');
  ok(/\.it \.t\{[^}]*flex:1[^}]*min-width:0/.test(html), 'CSS: row title is flex:1 with min-width:0 (wraps/shrinks, cannot push row past 360px)');
  ok(/\.it small\{[^}]*white-space:nowrap[^}]*text-overflow:ellipsis|\.it small\{[^}]*text-overflow:ellipsis[^}]*white-space:nowrap/.test(html.replace(/(overflow:hidden;?)/g, '')), 'CSS: row subtitle ellipsizes instead of widening the row');
  const ibs = [...new Set(rows.flatMap(r => [...r.querySelectorAll('.ib')]).map(b => (b.getAttribute('style') || '') + w.getComputedStyle(b).width))];
  ok(rows.flatMap(r => [...r.querySelectorAll('.ib')]).every(b => {
    const m = ((b.getAttribute('style') || '') + w.getComputedStyle(b).width).match(/(\d+)px/);
    return m && +m[1] >= 44 && +m[1] <= 46;
  }), 'Cards list row buttons stay 44-46px (3 buttons = 132px + gaps, title flexes)');

  /* ---- 4: pluralization in the Cards list rows ---- */
  const r1 = rows.find(r => r.textContent.includes('1 review') && !r.textContent.includes('1 reviews'));
  const rN = rows.find(r => r.textContent.match(/[23] reviews/));
  ok(!!r1, 'Cards list: "1 review" singular rendered');
  ok(!!rN, 'Cards list: "N reviews" plural rendered');
  const anyBad = rows.filter(r => r.textContent.includes('1 reviews'));
  ok(anyBad.length === 0, 'Cards list: no "1 reviews" anywhere');

  /* ---- 1+2: one Translate button per sense, correct per-sense href, 44px, separate from Thesaurus ---- */
  w.location.hash = '#today';
  await new Promise(r => setTimeout(r, 120));
  for (let i = 0; i < seedCards.length; i++) {
    const tg = doc.querySelector('#tg');
    if (tg) { tg.click(); await new Promise(r => setTimeout(r, 80)); }
    const expected = seedCards[i].w;
    const shown = doc.querySelector('#fc .w');
    ok(!!shown && shown.textContent.trim() === expected, `card ${i + 1} ("${expected}") is the open card`);
    const senses = seedCards[i].senses;
    const trs = [...doc.querySelectorAll('.sb a.stool')].filter(a => (a.getAttribute('href') || '').startsWith('https://translate.google.com/?sl=en&tl=fa&text='));
    ok(trs.length === senses.length, `card ${i + 1}: exactly ${senses.length} Translate button(s) for ${senses.length} sense(s) (got ${trs.length})`);
    /* text param decodes to the sense definition, never the bare headword */
    const defs = senses.map(s => s.d || '');
    const bad = trs.filter(a => {
      const t = decodeURIComponent((new URL(a.getAttribute('href'), 'https://x/')).searchParams.get('text') || '');
      return !defs.includes(t) || t === expected;
    });
    ok(bad.length === 0, `card ${i + 1}: Translate text param = that sense's definition (not the headword)`);
    /* thesaurus links are separate elements */
    const thes = [...doc.querySelectorAll('.sb a.stool')].filter(a => (a.getAttribute('href') || '').includes('dictionary.cambridge.org/thesaurus/'));
    ok(thes.length === senses.length, `card ${i + 1}: one Thesaurus button per sense`);
    ok(thes.every(a => !trs.includes(a)), `card ${i + 1}: Translate and Thesaurus are separate elements`);
    const stool = doc.querySelector('.sb .stool');
    const cs = stool ? w.getComputedStyle(stool) : null;
    ok(!!cs && parseInt(cs.minHeight, 10) >= 44, `card ${i + 1}: tool button tap target >= 44px (got ${cs ? cs.minHeight : 'none'})`);
    const nx = doc.querySelector('#nx');
    if (nx) { nx.click(); await new Promise(r => setTimeout(r, 80)); }
  }
  /* static: the two buttons sit in a spaced container */
  ok(/\.stools\{[^}]*gap:\s*\d+px/.test(html), 'CSS: .stools container adds spacing between the two buttons');

  ok(errs.length === 0, 'zero uncaught page errors' + (errs.length ? ' -> ' + errs.slice(0, 3).join(' | ') : ''));
  dom.window.close();
}

try { await runtimeTest(); } catch (e) { console.log('FAIL runtime crashed: ' + (e && e.stack || e)); failures++; }
console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
process.exit(failures === 0 ? 0 : 1);
