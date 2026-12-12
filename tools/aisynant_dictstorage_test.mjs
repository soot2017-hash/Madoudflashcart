/* AI syn/ant opt-in gate + IndexedDB dictionary storage test —
 * runs OUTSIDE app/ against the REAL app code (full index.html in jsdom).
 *
 *  1. "AI syn/ant suggestions" menu toggle: default OFF; turning it ON shows
 *     the third-party consent sheet (apisfreellm.com) first; toggle round-trips.
 *  2. AI gate: with the setting OFF the academic syn/ant branch never calls
 *     freeLLM, even when AI consent was already given in the session;
 *     with the setting ON it does call it (mocked) and fills the list.
 *  3. Dictionary cache moved out of localStorage into IndexedDB (app storage):
 *     real round-trip through a minimal fake IndexedDB shim, no fc_dc_* keys
 *     left in localStorage, LRU cap (250 entries) enforced, and legacy
 *     localStorage entries migrate into IndexedDB.
 *  4. No-IDB fallback: without IndexedDB the cache still works via localStorage.
 *  5. Zero uncaught errors.
 *
 * Run from the repo root:  node tools/aisynant_dictstorage_test.mjs
 */
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
let JSDOM, VirtualConsole;
try { ({ JSDOM, VirtualConsole } = require('jsdom')); }
catch (e) { ({ JSDOM, VirtualConsole } = require('/tmp/lmh/node_modules/jsdom')); }

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const HTML = path.join(ROOT, 'app', 'index.html');

let failures = 0;
const ok = (cond, label) => {
  console.log((cond ? 'PASS ' : 'FAIL ') + label);
  if (!cond) failures++;
};

/* ---------- minimal fake IndexedDB (test-local shim, no external library) ---------- */
function makeFakeIDB(store) {
  return {
    open(name) {
      const req = { readyState: 'done' };
      setTimeout(() => {
        req.result = {
          createObjectStore() {},
          transaction(_n, _mode) {
            const t = {};
            t.objectStore = () => ({
              get: k => { const r = {}; setTimeout(() => { r.result = store.has(k) ? store.get(k) : undefined; r.onsuccess && r.onsuccess(); }, 0); return r; },
              put: (v, k) => { setTimeout(() => { store.set(k, v); t.oncomplete && t.oncomplete(); }, 0); return {}; },
              delete: k => { setTimeout(() => { store.delete(k); t.oncomplete && t.oncomplete(); }, 0); return {}; },
              getAllKeys: () => { const r = {}; setTimeout(() => { r.result = [...store.keys()]; r.onsuccess && r.onsuccess(); }, 0); return r; }
            });
            return t;
          }
        };
        req.onsuccess && req.onsuccess();
      }, 0);
      return req;
    }
  };
}

const DAY = 86400000;
const mkCard = (w, senses) => ({
  id: 't' + Math.random().toString(36).slice(2), w, ipa: '', senses,
  reps: 0, interval: 1, ease: 2.5, due: Date.now() - 2 * DAY, last: null, fam: [], src: '', srcs: [], rv: 1
});
const SENSES = [{ pos: 'noun', d: 'the feeling that something is true or real', e: 'She has a strong belief.', syn: [], ant: [] }];

function boot({ withIDB, seedLS, online } = {}) {
  const errs = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', e => { const m = String(e && e.message || e); if (!m.startsWith('Not implemented')) errs.push(m); });
  vc.on('error', (...a) => errs.push(a.join(' ')));
  const dom = new JSDOM(fs.readFileSync(HTML, 'utf8'), {
    runScripts: 'dangerously',
    url: 'https://soot2017-hash.github.io/',
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse(w) {
      w.matchMedia = w.matchMedia || (() => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }));
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = w.Element.prototype.scrollIntoView || function () {};
      if (seedLS) for (const [k, v] of Object.entries(seedLS)) w.localStorage.setItem(k, v);
      if (withIDB) w.indexedDB = makeFakeIDB(withIDB.store);
      Object.defineProperty(w.navigator, 'onLine', { get: () => online !== false, configurable: true });
      const sw = fs.readFileSync(path.join(ROOT, 'app', 'sw.js'), 'utf8');
      w.fetch = (u) => Promise.resolve({ ok: true, text: () => Promise.resolve(String(u).includes('sw.js') ? sw : '') });
    }
  });
  return { w: dom.window, errs };
}

/* ---------- 3+4: dictionary cache storage ---------- */
async function cacheTests() {
  /* with a real (fake) IndexedDB */
  const store = new Map();
  const { w, errs } = boot({ withIDB: { store } });
  await new Promise(r => setTimeout(r, 350));
  await w.eval('dcSet("testword", { list: [{ d: "x" }], extra: ["g1"] })');
  await new Promise(r => setTimeout(r, 60));
  const lsDcKeys = [...Array(w.localStorage.length)].map((_, i) => w.localStorage.key(i)).filter(k => k && k.startsWith('fc_dc_'));
  ok(lsDcKeys.length === 0, 'IndexedDB mode: no fc_dc_* keys written to localStorage');
  ok(store.size >= 2, 'IndexedDB mode: cache entries live in IndexedDB (got ' + store.size + ' records incl. recency index)');
  const got = await w.eval('dcGet("testword")');
  ok(got && got.list && got.list[0].d === 'x' && got.extra[0] === 'g1', 'IndexedDB mode: dcGet round-trips the stored value');
  /* LRU cap */
  await w.eval('(async()=>{for(let i=0;i<255;i++)await dcSet("cap"+i,{i})})()');
  await new Promise(r => setTimeout(r, 120));
  const n = await w.eval('idbGet("__idx__").then(a=>(a||[]).length)');
  ok(n <= 250, 'LRU cap: recency index stays at <= ' + 250 + ' entries (got ' + n + ')');
  /* legacy migration: seed localStorage, dcGet migrates into IndexedDB */
  const b64 = w.btoa('legacyword');
  w.localStorage.setItem('fc_dc_' + b64, JSON.stringify({ list: [{ d: 'legacy def' }] }));
  const legacy = await w.eval('dcGet("legacyword")');
  ok(legacy && legacy.list[0].d === 'legacy def', 'migration: legacy localStorage entry is read back');
  await new Promise(r => setTimeout(r, 60));
  ok(w.localStorage.getItem('fc_dc_' + b64) === null, 'migration: legacy localStorage entry removed after read');
  ok([...store.keys()].some(k => k === 'fc_dc_' + b64), 'migration: legacy entry now lives in IndexedDB');
  ok(errs.length === 0, 'IndexedDB mode: zero uncaught errors');
  w.close();

  /* fallback without any indexedDB (jsdom default) */
  const b2 = boot({});
  const w2 = b2.w;
  await new Promise(r => setTimeout(r, 350));
  await w2.eval('dcSet("fb", { a: 1 })');
  await new Promise(r => setTimeout(r, 60));
  const fb = await w2.eval('dcGet("fb")');
  ok(fb && fb.a === 1, 'no-IDB fallback: cache still works via localStorage');
  ok(b2.errs.length === 0, 'no-IDB fallback: zero uncaught errors');
  w2.close();
}

/* ---------- 1+2: AI syn/ant opt-in gate ---------- */
async function aiGateTests() {
  const { w, errs } = boot({});
  await new Promise(r => setTimeout(r, 350));
  const doc = w.document;

  /* seed one real-pack card and open the menu */
  w.localStorage.setItem('fc_cards_v2', JSON.stringify([mkCard('belief', SENSES)]));
  w.location.hash = '#today'; await new Promise(r => setTimeout(r, 120));
  doc.querySelector('#mn').click(); await new Promise(r => setTimeout(r, 80));
  const menuBtn = doc.querySelector('#mai');
  ok(!!menuBtn, 'menu shows the "AI syn/ant suggestions" toggle');
  ok(/: off$/.test(menuBtn.textContent), 'AI syn/ant toggle is OFF by default');

  /* turning it ON requires the third-party consent sheet first */
  let llmCalls = 0;
  w.freeLLM = async () => { llmCalls++; return '{"syn":["conviction"],"ant":["doubt"]}'; };
  w.longmanFetch = async () => ({ list: [{ pos: 'noun', d: 'the feeling that something is true or real' }], extra: [] });
  menuBtn.click(); await new Promise(r => setTimeout(r, 80));
  const sheet = doc.querySelector('#sh');
  ok(!sheet.hidden && sheet.innerHTML.includes('apisfreellm.com'), 'turning ON first shows the third-party consent sheet (apisfreellm.com named)');
  doc.querySelector('#ain').click(); await new Promise(r => setTimeout(r, 80)); /* "Not now" */
  ok(w.localStorage.getItem('fc_ai_synant') !== '1', '"Not now" leaves the setting OFF');
  doc.querySelector('#mn').click(); await new Promise(r => setTimeout(r, 80));
  doc.querySelector('#mai').click(); await new Promise(r => setTimeout(r, 80));
  doc.querySelector('#aiy').click(); await new Promise(r => setTimeout(r, 80)); /* "Enable and continue" */
  ok(w.localStorage.getItem('fc_ai_synant') === '1', 'confirming the sheet turns the setting ON');
  doc.querySelector('#mn').click(); await new Promise(r => setTimeout(r, 80));
  ok(/: on$/.test(doc.querySelector('#mai').textContent), 'menu label reflects ON');
  doc.querySelector('#mn').click(); await new Promise(r => setTimeout(r, 80));
  doc.querySelector('#mai').click(); await new Promise(r => setTimeout(r, 80));
  ok(w.localStorage.getItem('fc_ai_synant') !== '1', 'toggling again turns the setting OFF');

  /* 2. gate: setting OFF -> enrichSynAnt never calls freeLLM even with consent given */
  w.eval('aiConsent = true');
  const runEnrich = async (senses) => JSON.parse(await w.eval(
    '(async()=>{const L=' + JSON.stringify(senses) + ';await enrichSynAnt("belief", L);return JSON.stringify(L)})()'));
  const list1 = JSON.parse(JSON.stringify(SENSES));
  await runEnrich(list1);
  await new Promise(r => setTimeout(r, 200));
  ok(llmCalls === 0, 'setting OFF: AI syn/ant branch never calls freeLLM (consent alone is not enough)');

  /* setting ON -> it does call freeLLM and fills the list */
  w.localStorage.setItem('fc_ai_synant', '1');
  const list2 = JSON.parse(JSON.stringify(SENSES));
  const list2out = await runEnrich(list2);
  await new Promise(r => setTimeout(r, 250));
  ok(llmCalls > 0, 'setting ON: AI syn/ant branch calls freeLLM');
  ok(list2out[0].syn.includes('conviction') || list2out[0].ant.includes('doubt'),
    'setting ON: AI suggestions land in the sense list (subject to the unverified provenance gate)');
  ok(errs.length === 0, 'AI gate test: zero uncaught errors');
  w.close();
}

try { await cacheTests(); } catch (e) { console.log('FAIL cache tests crashed: ' + (e && e.stack || e)); failures++; }
try { await aiGateTests(); } catch (e) { console.log('FAIL AI gate tests crashed: ' + (e && e.stack || e)); failures++; }
console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
process.exit(failures === 0 ? 0 : 1);
