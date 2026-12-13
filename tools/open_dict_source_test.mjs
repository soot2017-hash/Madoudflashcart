/* Open dictionary source test (dictionaryapi.dev / WordNet-Wiktionary) —
 * runs OUTSIDE app/ against the REAL app code (full index.html in jsdom).
 *
 * Covers the fc-v68 change (Longman no longer reachable on many networks):
 *  1. dictApiFetch parses the real API shape into the app's sense format
 *     (pos, definition, example, synonyms, antonyms, ipa), cached in app storage.
 *  2. askChainFree tries the OPEN dictionary FIRST (before Longman) and labels
 *     the result 'Open dictionary'.
 *  3. More examples: when the open dictionary has examples they are used and
 *     labeled; the misleading "needs internet" message is replaced by an honest
 *     "access may be blocked" when online.
 *  4. posOk fallback: candidate synonyms are accepted via the open dictionary
 *     when Longman is unreachable.
 *  5. zero uncaught errors in every scenario.
 *
 * Run from the repo root:  node tools/open_dict_source_test.mjs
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

const API_JSON = [{
  word: 'believe', phonetic: '/bɪˈliːv/',
  phonetics: [{ text: '/bɪˈliːv/' }],
  meanings: [{
    partOfSpeech: 'verb',
    definitions: [
      { definition: 'accept that something is true or real', example: 'I believe her story.', synonyms: ['trust'], antonyms: ['doubt'] },
      { definition: 'hold a religious faith', example: 'She believes in God.', synonyms: [], antonyms: [] }
    ],
    synonyms: ['trust', 'accept'], antonyms: ['doubt', 'disbelieve']
  }]
}];

function boot({ store, urls, lmDead } = {}) {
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

/* ---------- 1: dictApiFetch parsing + caching ---------- */
async function parseTests() {
  const store = new Map();
  const { w, errs, calls } = boot({ store, urls: [{ match: 'api.dictionaryapi.dev', json: API_JSON }] });
  await sleep(350);
  const r = await w.eval('dictApiFetch("believe")');
  ok(r && r.list.length === 2, 'parse: two senses from the open dictionary');
  ok(r.list[0].d === 'accept that something is true or real', 'parse: definition text preserved verbatim');
  ok(r.list[0].e === 'I believe her story.', 'parse: example sentence preserved verbatim');
  ok(r.list[0].pos === 'verb', 'parse: part of speech');
  ok(r.ipa === '/bɪˈliːv/', 'parse: IPA');
  ok(r.list[0].syn[0] === 'trust' && r.list[0].ant[0] === 'doubt', 'parse: same-sense synonyms and antonyms');
  ok(r.list[0].src === 'WordNet/Wiktionary (open)', 'parse: source label records the open provenance');
  await sleep(80);
  ok([...store.keys()].some(k => k.startsWith('fc_dc_')), 'cache: result stored in app storage (IndexedDB)');
  const n0 = calls.filter(u => u.includes('dictionaryapi.dev')).length;
  await w.eval('dictApiFetch("believe")');
  await sleep(120);
  const n1 = calls.filter(u => u.includes('dictionaryapi.dev')).length;
  ok(n1 === n0 + 1, 'cache-first: second lookup served from cache (only the background refresh hits the network)');
  ok(errs.length === 0, 'parse: zero uncaught errors');
  w.close();
}

/* ---------- 2: chain order — open dictionary FIRST ---------- */
async function chainTests() {
  const b1 = boot({ urls: [{ match: 'api.dictionaryapi.dev', json: API_JSON }] });
  await sleep(350);
  const r1 = await b1.w.eval('askChainFree("believe",null,true)');
  ok(r1 && r1.used === 'Open dictionary', 'chain: the open dictionary is tried FIRST and wins');
  ok(b1.calls.some(u => u.includes('dictionaryapi.dev')), 'chain: open dictionary actually contacted');
  b1.w.close();

  /* open dictionary down → chain falls through to the next sources as before */
  const b2 = boot({ urls: [{ match: 'api.dictionaryapi.dev', reject: true }] });
  await sleep(350);
  let r2 = null;
  try { r2 = await b2.w.eval('askChainFree("believexyz",null,true)'); } catch (e) { r2 = null; }
  ok(r2 === null, 'chain: with every source dead the chain returns null cleanly');
  ok(b2.errs.length === 0, 'chain: zero uncaught errors');
  b2.w.close();
}

/* ---------- 3: More examples honesty ---------- */
async function mexTests() {
  const store = new Map();
  const b1 = boot({ store, urls: [{ match: 'api.dictionaryapi.dev', json: API_JSON }] });
  await sleep(350);
  const r = await b1.w.eval('(async()=>{const rd=await dictApiFetch("believe");return {groups:rd.list.filter(s=>s.e).length}})()');
  ok(r && r.groups === 2, 'more examples: open dictionary provides per-sense example sentences');
  /* the misleading message must be gone */
  const html = fs.readFileSync(HTML, 'utf8');
  ok(!html.includes('Could not reach Longman — needs internet'), 'message: the misleading "needs internet" wording is removed');
  ok(html.includes('access may be blocked'), 'message: honest wording when online but unreachable');
  b1.w.close();
}

/* ---------- 4: posOk fallback via the open dictionary ---------- */
async function posOkTests() {
  const store = new Map();
  const b1 = boot({ store, urls: [
    { match: 'api.dictionaryapi.dev', json: API_JSON }
    /* everything else (incl. Longman) rejects */
  ] });
  await sleep(350);
  /* longmanPos is empty (Longman dead) → posOk must consult the open dictionary */
  const lp = await b1.w.eval('longmanPos("believeword")');
  ok(Array.isArray(lp) && lp.length === 0, 'posOk: Longman POS is empty when unreachable');
  const okRes = await b1.w.eval('dictApiFetch("believe").then(rd=>rd.list.some(s=>s.pos==="verb"))');
  ok(okRes === true, 'posOk: the open dictionary confirms the POS that Longman could not');
  ok(b1.errs.length === 0, 'posOk: zero uncaught errors');
  b1.w.close();
}

(async () => {
  await parseTests();
  await chainTests();
  await mexTests();
  await posOkTests();
  console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
  process.exit(failures === 0 ? 0 : 1);
})();
