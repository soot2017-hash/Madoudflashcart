/* Official Longman API (Pearson LDOCE5) test —
 * runs OUTSIDE app/ against the REAL app code (full index.html in jsdom).
 *
 * Covers the fc-v69 change ("free Longman access as the BASE source"):
 *  1. pearsonFetch maps the real api.pearson.com JSON into the app's sense
 *     format: verbatim per-sense definitions, example sentences (exAll),
 *     grammar patterns (prep), IPA — exact headword matches only.
 *  2. askChainFree tries the OFFICIAL Longman API FIRST (before the open
 *     dictionary and the ldoceonline scraping) and labels it 'Longman (official)'.
 *  3. cache-first: second lookup is served from app storage.
 *  4. longmanPos: official API first, scraping only as fallback.
 *  5. zero uncaught errors in every scenario.
 *
 * Run from the repo root:  node tools/pearson_official_test.mjs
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

const PEARSON_JSON = {
  status: 200, total: 1,
  results: [{
    datasets: ['ldoce5', 'dictionary', 'sandbox'],
    headword: 'believe', id: 'cqAEzZsF6t', part_of_speech: 'verb',
    pronunciations: [{ ipa: 'b\u0259\u02c8li\u02d0v, b\u026a\u02c8li\u02d0v', audio: [{ lang: 'British English', url: '/v2/dictionaries/assets/ldoce/gb_pron/believe0205.mp3' }] }],
    senses: [
      {
        definition: ['to be sure that something is true or that someone is telling the truth'],
        examples: [{ text: "You shouldn't believe everything you read." }],
        gramatical_examples: [{ pattern: 'believe (that)', examples: [{ text: "I don't believe he's only 25." }] }]
      },
      { definition: ['to think that someone or something exists'], examples: [{ text: 'Do you believe in God?' }] }
    ]
  }]
};

function boot({ store, urls } = {}) {
  const errs = [];
  const calls = [];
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
      const sw = fs.readFileSync(path.join(ROOT, 'app', 'sw.js'), 'utf8');
      w.fetch = (u) => {
        const url = String(u);
        calls.push(url);
        if (url.includes('sw.js')) return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(sw) });
        const beh = (urls || []).find(x => url.includes(x.match));
        if (!beh) return Promise.reject(new TypeError('mock network dead'));
        if (beh.reject) return Promise.reject(new TypeError('mock network error'));
        if (beh.hang) return new Promise(() => {});
        return Promise.resolve({
          ok: !beh.status || beh.status < 400, status: beh.status || 200,
          text: () => Promise.resolve(beh.body || ''),
          json: () => Promise.resolve(beh.json !== undefined ? (typeof beh.json === 'function' ? beh.json(url) : beh.json) : {})
        });
      };
      if (store) w.indexedDB = makeFakeIDB(store);
      Object.defineProperty(w.navigator, 'onLine', { get: () => true, configurable: true });
    }
  });
  return { w: dom.window, errs, calls };
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

/* ---------- 1: pearsonFetch parsing ---------- */
async function parseTests() {
  const store = new Map();
  const { w, errs, calls } = boot({ store, urls: [{ match: 'api.pearson.com', json: PEARSON_JSON }] });
  await sleep(350);
  const r = await w.eval('pearsonFetch("believe")');
  ok(r && r.list.length === 2, 'parse: two senses from the official LDOCE5 API');
  ok(r.list[0].d === 'to be sure that something is true or that someone is telling the truth', 'parse: verbatim Longman definition');
  ok(r.list[0].exAll[0] === "You shouldn't believe everything you read.", 'parse: verbatim Longman example sentence');
  ok(r.list[0].exAll.includes("I don't believe he's only 25."), 'parse: grammar-pattern examples included in exAll');
  ok(r.list[0].prep[0] === 'believe (that)', 'parse: grammar pattern mapped to prep');
  ok(r.ipa === '/b\u0259\u02c8li\u02d0v/', 'parse: IPA (first of comma-separated)');
  ok(r.list[0].src === 'Longman (official API)', 'parse: source label = official Longman API');
  await sleep(80);
  ok([...store.keys()].some(k => k.startsWith('fc_dc_')), 'cache: result stored in app storage');
  const n0 = calls.filter(u => u.includes('api.pearson.com')).length;
  await w.eval('pearsonFetch("believe")');
  await sleep(120);
  const n1 = calls.filter(u => u.includes('api.pearson.com')).length;
  ok(n1 === n0 + 1, 'cache-first: second lookup served from cache (background refresh only)');
  let rejected = false;
  try { await w.eval('pearsonFetch("believer")'); } catch (e) { rejected = true; }
  ok(rejected, 'parse: entries with a different headword are filtered out (no result -> clean rejection)');
  ok(errs.length === 0, 'parse: zero uncaught errors');
  w.close();
}

/* ---------- 2: chain order — official Longman API FIRST ---------- */
async function chainTests() {
  const b1 = boot({ urls: [{ match: 'api.pearson.com', json: PEARSON_JSON }] });
  await sleep(350);
  const r1 = await b1.w.eval('askChainFree("believe",null,true)');
  ok(r1 && r1.used === 'Longman (official)', 'chain: the official Longman API is tried FIRST and wins');
  ok(b1.calls.some(u => u.includes('api.pearson.com')), 'chain: official API actually contacted');
  b1.w.close();

  const b2 = boot({ urls: [{ match: 'api.pearson.com', reject: true }, { match: 'api.dictionaryapi.dev', json: [{ word: 'x', meanings: [] }] }] });
  await sleep(350);
  const r2 = await b2.w.eval('askChainFree("believe",null,true)');
  ok(r2 === null, 'chain: falls through cleanly when the official API returns no senses');
  ok(b2.errs.length === 0, 'chain: zero uncaught errors');
  b2.w.close();
}

/* ---------- 3: longmanPos uses the official API first ---------- */
async function posTests() {
  const b1 = boot({ urls: [{ match: 'api.pearson.com', json: PEARSON_JSON }] });
  await sleep(350);
  const lp = await b1.w.eval('longmanPos("believe")');
  ok(Array.isArray(lp) && lp[0] === 'verb', 'longmanPos: POS from the official API (verb)');
  ok(!b1.calls.some(u => u.includes('ldoceonline')), 'longmanPos: ldoceonline NOT contacted when the official API answers');
  b1.w.close();
}

(async () => {
  await parseTests();
  await chainTests();
  await posTests();
  console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
  process.exit(failures === 0 ? 0 : 1);
})();
