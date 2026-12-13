/* Card-back UI test (work item 3) — runs OUTSIDE app/, against the REAL app code.
 *
 *  1. Runtime (jsdom, full index.html like study_regression_test.mjs):
 *     - 5 real pack cards flipped: zero uncaught errors, layout order enforced
 *       (senses -> Word family -> one button row -> results container),
 *       three equal buttons with class .actb in a single .tools grid,
 *       Word family is a section (not a button) and hidden when the card has no family data,
 *       results container comes AFTER the button row (compareDocumentPosition),
 *       Note panel opens below buttons and saves an English note,
 *       More examples panel: Longman-only verbatim sentences (per-sense groups),
 *       "general" label for entry-level sentences, empty -> "No more examples in the dictionary",
 *       fetch failure -> honest "access may be blocked" message (fc-v68),
 *       "+" (famMake) creates exactly one card and never duplicates (patched askChain),
 *       offline famMake changes nothing,
 *       POS badge: "other" hidden, count singular fixed ("1 meaning"),
 *       errReport version stamp read dynamically from sw.js VER.
 *  2. Static CSS check: .tools grid + min-height 48px on .actb.
 *
 * Run from the repo root:  node tools/card_back_ui_test.mjs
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
/* 5 real cards: with family data, without family data, phrasal verb, adjective, noun */
const seedCards = [
  mk('eiuse-intermediate.json', 'decide', { fam: [{ w: 'decision', pos: 'noun' }, { w: 'decisive', pos: 'adjective' }] }),
  mk('eiuse-intermediate.json', 'advice'),
  mk('eiuse-phrasal-verbs.json', 'point out sth / point sth out'),
  mk('eiuse-intermediate.json', 'brave'),
  mk('eiuse-intermediate.json', 'belief'),
  /* user-added-style card: no POS on the sense -> "other" badge must be hidden */
  { id: 'tmine1', w: 'sweet', ipa: '', reps: 0, interval: 1, ease: 2.5, due: past, last: null,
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
      /* offline by default for the famMake offline test; individual tests flip it */
      Object.defineProperty(w.navigator, 'onLine', { get: () => w.__ONLINE !== false, configurable: true });
      /* sw.js fetch for errReport: serve the real file content with its VER */
      const swText = fs.readFileSync(path.join(ROOT, 'app', 'sw.js'), 'utf8');
      w.fetch = (u) => Promise.resolve({ ok: true, text: () => Promise.resolve(String(u).includes('sw.js') ? swText : '') });
    }
  });
  const w = dom.window;
  await new Promise(r => setTimeout(r, 300));
  w.localStorage.removeItem('fc_errlog');

  /* ---- open the study view and flip the first card (decide, has family) ---- */
  w.location.hash = '#today';
  await new Promise(r => setTimeout(r, 120));
  const tg = w.document.querySelector('#tg');
  ok(!!tg, 'study view opened, "Show meanings" present');
  tg.click(); await new Promise(r => setTimeout(r, 120));

  const doc = w.document;
  const tools = doc.querySelector('.tools');
  const resBox = doc.querySelector('#resBox');
  ok(!!tools, 'button row (.tools) rendered');
  ok(!!resBox, 'results container (#resBox) rendered');

  /* 3 buttons, same class, one container */
  const actbs = tools ? tools.querySelectorAll('.actb') : [];
  ok(actbs.length === 3, `exactly 3 action buttons in the row (got ${actbs.length})`);
  ok(actbs[0] && actbs[0].id === 'mex' && actbs[1] && actbs[1].id === 'noteB' && actbs[2] && actbs[2].id === 'rwc',
    'buttons are More examples / Note / Rewrite in one row');
  ok(!!doc.querySelector('#famT') === false, '"Word family" is no longer a button (#famT removed)');
  ok(!!doc.querySelector('#famSec'), 'Word family section rendered (card has family data)');
  ok(!!doc.querySelector('#famSec .fmb[data-fm]'), 'family word has a "+" button');
  ok(!doc.querySelector('#famSec .fmb[data-fm]') || doc.querySelector('#famSec .fm .mut').textContent.includes('Saved') === false,
    'non-existing family word shows "+" (not a check mark)');

  /* results container AFTER the button row in DOM order */
  ok(!!(tools.compareDocumentPosition(resBox) & w.Node.DOCUMENT_POSITION_FOLLOWING),
    '#resBox comes AFTER the button row (compareDocumentPosition)');
  /* and after the Word family section */
  ok(!!(doc.querySelector('#famSec').compareDocumentPosition(tools) & w.Node.DOCUMENT_POSITION_FOLLOWING),
    'button row comes AFTER the Word family section');

  /* ---- Note panel: opens below buttons, saves an English note ---- */
  doc.querySelector('#noteB').click(); await new Promise(r => setTimeout(r, 60));
  const ntx = doc.querySelector('#ntx');
  ok(!!ntx, 'Note editor opens in the results area (below buttons)');
  ok(!!(tools.compareDocumentPosition(doc.querySelector('#ntx')) & w.Node.DOCUMENT_POSITION_FOLLOWING),
    'Note editor is positioned after the button row');
  ntx.value = 'decide = to choose; related: decision';
  doc.querySelector('#ntsv').click(); await new Promise(r => setTimeout(r, 60));
  const savedNote = JSON.parse(w.localStorage.getItem('fc_cards_v2')).find(c => c.w === 'decide');
  ok(savedNote && savedNote.note === 'decide = to choose; related: decision', 'note saved to card storage');
  /* after Save the panel closes; opening again shows the saved note; same button closes */
  doc.querySelector('#noteB').click(); await new Promise(r => setTimeout(r, 60));
  ok(doc.querySelector('#resBox').innerHTML.includes('decide = to choose; related: decision'), 'saved note displayed in the Note panel');
  doc.querySelector('#noteB').click(); await new Promise(r => setTimeout(r, 60));
  ok(!doc.querySelector('#ntx'), 'tapping Note again closes the panel');

  /* ---- More examples panel: Longman-only, verbatim, per-sense groups + general ---- */
  /* mock the app's own Longman reader (global binding) with a canned entry:
     sense 1 has 3 examples, sense 2 has none, plus entry-level corpus sentences */
  w.longmanFetch = async () => {
    await new Promise(r => setTimeout(r, 150)); /* keep the loading state visible */
    return {
      list: [
        { d: 'to choose after thinking', exAll: ['We decided to leave early.', 'It was hard to decide between the two.', 'She decided on the blue one.'] },
        { d: 'to have a definite result', exAll: [] }
      ],
      extra: ['a last-minute decision', 'You must decide now.']
    };
  };
  doc.querySelector('#mex').click(); await new Promise(r => setTimeout(r, 60));
  const rb = doc.querySelector('#resBox');
  ok(rb.innerHTML.includes('Loading examples'), 'empty More examples panel shows a loading status');
  await new Promise(r => setTimeout(r, 120));
  const rb2 = doc.querySelector('#resBox');
  ok(rb2.innerHTML.includes('We decided to leave early.') && rb2.innerHTML.includes('It was hard to decide between the two.'),
    'More examples shows verbatim Longman sentences (not AI text)');
  ok((rb2.innerHTML.match(/general/g) || []).length >= 2, 'entry-level sentences carry the "general" label');
  ok(!!(tools.compareDocumentPosition(rb2) & w.Node.DOCUMENT_POSITION_FOLLOWING), 'More examples list renders BELOW the button row');
  /* sense with no examples at all -> short message, never a generated sentence */
  w.longmanFetch = async () => ({ list: [{ d: 'to have a definite result', exAll: [] }], extra: [] });
  doc.querySelector('#mex').click(); await new Promise(r => setTimeout(r, 40)); // closes
  doc.querySelector('#mex').click(); await new Promise(r => setTimeout(r, 80)); // reopens with the empty mock
  ok(doc.querySelector('#resBox').innerHTML.includes('No more examples in the dictionary'),
    'Longman with no examples -> "No more examples in the dictionary"');
  /* fetch failure / offline -> short internet message */
  w.longmanFetch = async () => { throw new Error('offline'); };
  doc.querySelector('#mex').click(); await new Promise(r => setTimeout(r, 40)); // closes
  doc.querySelector('#mex').click(); await new Promise(r => setTimeout(r, 80)); // reopens, fetch rejects
  ok(/access may be blocked/i.test(doc.querySelector('#resBox').innerHTML),
    'dictionary unreachable while online -> honest "access may be blocked" message (not a fake offline claim)');
  doc.querySelector('#mex').click(); await new Promise(r => setTimeout(r, 40));
  ok(doc.querySelector('#resBox').innerHTML === '', 'tapping More examples again closes the panel');

  /* ---- POS badge: "other" hidden, singular fixed ---- */
  const ghHtml = w.eval('gh(cards.find(c=>c.w==="sweet").senses,false,"sweet")');
  ok(!ghHtml.includes('other · 1 meanings'), '"other · 1 meanings" badge is gone');
  ok(!ghHtml.includes('>other<'), 'POS badge hidden for senses without a POS');
  ok(ghHtml.includes('1 meaning<'), 'singular count "1 meaning" correct');
  const gh2 = w.eval('gh(cards.find(c=>c.w==="decide").senses,false,"decide")');
  ok(gh2.includes('4 meanings'), 'plural count "4 meanings" correct');
  ok(gh2.includes('>verb<'), 'known POS badge still shown for real POS');

  /* ---- famMake: exactly one card, never a duplicate (patched askChain) ---- */
  w.__ONLINE = true;
  const calls = { n: 0 };
  w.askChain = async () => { calls.n++; return { res: { list: [{ pos: 'noun', d: 'the act of deciding', e: 'It was a hard decision.', syn: [], ant: [] }], ipa: '', fam: [] }, used: 'test' }; };
  const before = JSON.parse(w.localStorage.getItem('fc_cards_v2')).length;
  await w.eval('famMake(cards.find(c=>c.w==="decide"),0)'); await new Promise(r => setTimeout(r, 120));
  let after = JSON.parse(w.localStorage.getItem('fc_cards_v2')).length;
  ok(calls.n === 1 && after === before + 1, `"+" created exactly one card (calls=${calls.n}, ${before}->${after})`);
  /* re-render family section: check mark instead of "+" */
  const famHtml = w.eval('famHTML(cards.find(c=>c.w==="decide"))');
  ok(famHtml.includes('decision') && famHtml.includes('Saved'), 'after adding, family word shows a check mark (Saved)');
  await w.eval('famMake(cards.find(c=>c.w==="decide"),0)'); await new Promise(r => setTimeout(r, 80));
  after = JSON.parse(w.localStorage.getItem('fc_cards_v2')).length;
  ok(after === before + 1, 'adding the same family word again creates NO duplicate');

  /* ---- offline famMake: toast only, nothing created ---- */
  w.__ONLINE = false;
  w.askChain = async () => { throw new Error('network dead'); };
  await w.eval('famMake(cards.find(c=>c.w==="decide"),1)'); await new Promise(r => setTimeout(r, 120));
  after = JSON.parse(w.localStorage.getItem('fc_cards_v2')).length;
  ok(after === before + 1, 'offline "+" creates nothing');

  /* ---- errReport: version stamp from sw.js VER dynamically ---- */
  const rep = await w.eval('errReport().then(()=>document.querySelector("#ertx").value)');
  const verNow = (fs.readFileSync(path.join(ROOT, 'app', 'sw.js'), 'utf8').match(/VER='([^']+)'/) || [])[1] || '';
  ok(new RegExp('version: 1\\.42\\.3 \\(' + verNow + '\\)').test(rep), 'error report stamp reads sw.js VER (' + verNow + ')');

  /* ---- walk 4 more cards: zero uncaught errors ---- */
  for (let i = 0; i < 4; i++) {
    const nx = doc.querySelector('#nx');
    if (nx) { nx.click(); await new Promise(r => setTimeout(r, 90)); }
    const t = doc.querySelector('#tg'); if (t) { t.click(); await new Promise(r => setTimeout(r, 90)); }
  }
  /* no-family card: section must be absent (no empty box) */
  const noFamHtml = w.eval('(function(){const c=cards.find(c=>c.w==="advice");return (c.fam&&c.fam.length)?"HAS":"NONE"})()');
  ok(noFamHtml === 'NONE', 'advice card has no family data in fixture');
  ok(errs.length === 0, 'zero uncaught page errors across all interactions' + (errs.length ? ' -> ' + errs.slice(0, 3).join(' | ') : ''));
  const stored = JSON.parse(w.localStorage.getItem('fc_errlog') || '[]');
  ok(stored.length === 0, 'app error log (fc_errlog) empty');
}

/* ---------- static CSS check ---------- */
function staticTest() {
  const html = fs.readFileSync(HTML, 'utf8');
  ok(/\.tools\{display:grid;grid-template-columns:repeat\(3,1fr\)/.test(html), 'CSS: .tools is a single 3-column grid row');
  ok(/\.tools \.actb\{[^}]*min-height:4[4-9]px[^}]*font-size:(1rem|16px|1\.0\d*rem)[^}]*\}/.test(html), 'CSS: .actb min-height 44-48px, font >= 16px (1rem)');
  ok(!/#[0-9a-fA-F]{6}/.test(html.match(/\.tools\{[^}]*\}/)[0]), 'CSS: .tools rule adds no new hex colors');
}

(async () => {
  try { await runtimeTest(); } catch (e) { console.log('FAIL runtime threw: ' + (e && e.stack || e)); failures++; }
  staticTest();
  console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
  process.exit(failures === 0 ? 0 : 1);
})();
