/* Footer version test — runs OUTSIDE app/, against the REAL app code.
 *
 *  1. Static checks: the study footer no longer carries the stale hardcoded
 *     "version v1.28"; it is rendered from APPVER + the service worker VER
 *     (single source of truth), same stamp the error report uses.
 *  2. Runtime (jsdom, full index.html): open the study view with 1 real card,
 *     assert #footver shows "version 1.42.3 (fc-v64)" (dynamic from sw.js),
 *     zero uncaught errors, and the stale v1.28 text appears nowhere.
 *
 * Run from the repo root:  node tools/footer_version_test.mjs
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

/* ---------- static checks ---------- */
const src = fs.readFileSync(HTML, 'utf8');
ok(!src.includes('version v1.28'), 'stale "version v1.28" removed from index.html');
ok(/const APPVER='1\.42\.3'/.test(src), 'APPVER constant defined (1.42.3)');
ok(/id="footver"/.test(src), 'study footer rendered with id="footver"');
const swSrc = fs.readFileSync(path.join(ROOT, 'app', 'sw.js'), 'utf8');
const ver = (swSrc.match(/VER='([^']+)'/) || [])[1];
ok(/^fc-v\d+$/.test(ver || '') && ver !== 'fc-v64' && ver !== 'fc-v61', 'sw.js cache version bumped (VER=' + ver + ')');
ok((src.match(/'version: '\+APPVER/) || src.match(/rep='version: '\+APPVER/)) !== null,
  'error report uses the same APPVER constant');

/* ---------- runtime checks ---------- */
const DAY = 86400000;
const past = Date.now() - 2 * DAY;
const seedCards = [{
  id: 'tfoot1', w: 'belief', ipa: '', reps: 0, interval: 1, ease: 2.5, due: past, last: null,
  fam: [], src: '', srcs: [], rv: 1,
  senses: [{ pos: 'noun', d: 'the feeling that something is true or exists', e: 'I believe in God.', syn: [], ant: [] }]
}];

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
  await new Promise(r => setTimeout(r, 400)); /* let swVerFetch resolve; study home is the initial view */

  const doc = w.document;
  const foot = doc.querySelector('#footver');
  ok(!!foot, 'study footer element rendered');
  const txt = foot ? foot.textContent : '';
  ok(txt === 'version 1.42.3 (' + ver + ')', 'footer shows "version 1.42.3 (' + ver + ')" from sw VER (got: "' + txt + '")');
  ok(!doc.querySelector('#view').textContent.includes('v1.28'), 'stale v1.28 text appears nowhere in the study view (visible DOM, scripts excluded)');

  /* error report stamp matches the same sources (APPVER + sw VER) */
  if (typeof w.errReport === 'function') {
    await w.errReport();
    await new Promise(r => setTimeout(r, 300));
    const ta = doc.querySelector('#ertx');
    ok(!!ta && ta.value.startsWith('version: 1.42.3 (' + ver + ')'), 'error report stamp = 1.42.3 (' + ver + '), same sources');
  } else {
    ok(false, 'errReport() callable (real app code)');
  }

  ok(errs.length === 0, 'zero uncaught errors (got: ' + JSON.stringify(errs) + ')');
}

try { await runtimeTest(); } catch (e) { console.log('FAIL runtime crashed: ' + e.message); failures++; }

console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
process.exit(failures === 0 ? 0 : 1);
