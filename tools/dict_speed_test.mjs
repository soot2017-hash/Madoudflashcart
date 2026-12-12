/* Dictionary speed/robustness test —
 * runs OUTSIDE app/ against the REAL app code (full index.html in jsdom).
 *
 * Covers the fc-v67 speed fix:
 *  1. cache-first (stale-while-revalidate): a cached Longman entry answers
 *     INSTANTLY with ZERO network fetches, even when the network is dead.
 *  2. background refresh: after a cache-first answer the cache is refreshed
 *     silently from the network and the stored copy is updated.
 *  3. exAll bug: longmanDom must attach exAll to each sense so More examples
 *     works from BOTH fresh and cached results (it never did before fc-v67 —
 *     longmanMoreEx always threw 'stale-cache').
 *  4. longmanMoreEx on a stale cache (no example data): fetches fresh instead
 *     of throwing; only a fresh empty result reports "no more examples".
 *  5. mirror session blacklist: a mirror that fails (network error / 5xx) is
 *     skipped for the rest of the session; a working mirror is not blacklisted.
 *  6. migration safety: a localStorage legacy cache entry is only deleted after
 *     its IndexedDB write succeeded (dcGet + one-time sweep).
 *  7. no-cache network success still caches and returns the parsed result.
 *  8. zero uncaught errors in every scenario.
 *
 * Run from the repo root:  node tools/dict_speed_test.mjs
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
function makeFakeIDB(store, opts = {}) {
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
              put: (v, k) => { setTimeout(() => { if (!opts.failPut) store.set(k, v); t.oncomplete && !opts.failPut && t.oncomplete(); t.onerror && opts.failPut && t.onerror(); }, 0); return {}; },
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

const LM_URL = w => 'https://www.ldoceonline.com/dictionary/' + w;
const LM_HTML = defs => '<html><body>' + defs.map(([d, ...ex]) =>
  '<div class="ldoceEntry"><span class="PRON">/test/</span><span class="POS">noun</span>' +
  '<div class="Sense"><span class="DEF">' + d + '</span>' +
  ex.map(x => '<span class="EXAMPLE">' + x + '</span>').join('') +
  '</div></div>').join('') + '</body></html>';

function boot({ store, failPut, urls } = {}) {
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
        return Promise.resolve({ ok: !beh.status || beh.status < 400, status: beh.status || 200, text: () => Promise.resolve(beh.body || ''), json: () => Promise.resolve(beh.json || {}) });
      };
      if (store) w.indexedDB = makeFakeIDB(store, { failPut });
      Object.defineProperty(w.navigator, 'onLine', { get: () => true, configurable: true });
    }
  });
  return { w: dom.window, errs, calls };
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

/* ---------- 1+2: cache-first + background refresh ---------- */
async function cacheFirstTests() {
  /* network HANGS forever: the cached entry must still answer instantly —
     proof that the network pass is never awaited on a cache hit */
  const store = new Map();
  const { w, errs } = boot({ store, urls: [
    { match: 'ldoceonline.com/dictionary/speedy', hang: true }
  ] });
  await sleep(350);
  await w.eval('dcSet("lm:' + LM_URL('speedy') + '", { ipa: "/x/", list: [{ pos: "noun", d: "cached definition", e: "A cached example.", exAll: ["A cached example."] }], fam: [], extra: [] })');
  await sleep(60);
  const t0 = Date.now();
  const r = await w.eval('longmanFetch("speedy")');
  const ms = Date.now() - t0;
  ok(r && r.list && r.list[0].d === 'cached definition', 'cache-first: cached entry returned while the network hangs');
  ok(ms < 500, 'cache-first: answered fast (' + ms + 'ms, was up to ~60s with network-first + broken mirrors)');
  ok(errs.length === 0, 'cache-first: zero uncaught errors (hung background refresh is harmless)');
  w.close();

  /* dead network: cached answer still served; empty cache still fails cleanly */
  const b2 = boot({ urls: [] });
  await sleep(350);
  await b2.w.eval('dcSet("lm:' + LM_URL('deadword') + '", { list: [{ pos: "noun", d: "offline cached def", exAll: [] }] })');
  await sleep(60);
  const r2 = await b2.w.eval('longmanFetch("deadword")');
  ok(r2 && r2.list[0].d === 'offline cached def', 'cache-first: dead network still serves the cached entry');
  let noRes = false;
  try { await b2.w.eval('longmanFetch("nevercached")'); } catch (e) { noRes = true; }
  ok(noRes, 'no cache + dead network: lookup still fails cleanly (chain moves on)');
  ok(b2.errs.length === 0, 'dead network: zero uncaught errors');
  b2.w.close();

  /* background refresh: after a cache-first answer the cache is refreshed silently */
  const store3 = new Map();
  const b3 = boot({ store: store3, urls: [
    { match: 'ldoceonline.com/dictionary/staleword', body: LM_HTML([['brand-new definition', 'A brand-new example sentence.']]) }
  ] });
  await sleep(350);
  await b3.w.eval('dcSet("lm:' + LM_URL('staleword') + '", { list: [{ pos: "noun", d: "old cached def", exAll: ["old"] }], fam: [], extra: [] })');
  await sleep(60);
  const r3 = await b3.w.eval('longmanFetch("staleword")');
  ok(r3 && r3.list[0].d === 'old cached def', 'cache-first: stale-but-valid cache served immediately');
  await sleep(250);
  const stored = await b3.w.eval('dcGet("lm:' + LM_URL('staleword') + '")');
  ok(stored && stored.list[0].d === 'brand-new definition', 'background refresh: cache silently updated from network');
  ok(b3.errs.length === 0, 'background refresh: zero uncaught errors');
  b3.w.close();
}

/* ---------- 3+4: exAll on senses + stale-cache recovery in longmanMoreEx ---------- */
async function moreExTests() {
  /* stale cache WITHOUT exAll: must fetch fresh, not throw */
  const store = new Map();
  const { w, errs } = boot({ store, urls: [
    { match: 'ldoceonline.com/dictionary/commuter', body: LM_HTML([['someone who travels to work every day', 'Millions of commuters travel daily.', 'The train was packed with commuters.']]) }
  ] });
  await sleep(350);
  await w.eval('dcSet("lm:' + LM_URL('commuter') + '", { list: [{ pos: "noun", d: "old cached def" }], extra: [] })');
  await sleep(60);
  const r = await w.eval('longmanMoreEx("commuter")');
  ok(r && r.list[0].exAll && r.list[0].exAll.length === 2, 'stale-cache recovery: longmanMoreEx fetches fresh when cache has no exAll');
  ok(r.list[0].exAll[0] === 'Millions of commuters travel daily.' && r.list[0].exAll[1] === 'The train was packed with commuters.',
     'exAll: verbatim Longman sentences of the same sense attached to the sense object');
  /* fresh result with a sense but genuinely no examples -> resolves with an
     empty exAll array; the Examples panel then shows "No more examples" */
  const emptyHtml = LM_HTML([['a definition with no examples']]);
  const store3 = new Map();
  const b3 = boot({ store: store3, urls: [{ match: 'ldoceonline.com/dictionary/quiet', body: emptyHtml }] });
  await sleep(350);
  const rq = await b3.w.eval('longmanMoreEx("quiet")');
  ok(rq && rq.list[0].exAll && rq.list[0].exAll.length === 0, 'longmanMoreEx: fresh entry with no examples resolves empty (panel shows "No more examples in Longman")');
  ok(b3.errs.length === 0, 'moreEx: zero uncaught errors');
  b3.w.close();

  /* completely offline + no cache -> stale-cache signal, not a crash */
  const b5 = boot({});
  await sleep(350);
  let threw = false;
  try { await b5.w.eval('longmanMoreEx("nowhere")'); } catch (e) { threw = String(e).indexOf('stale-cache') >= 0; }
  ok(threw, 'longmanMoreEx: offline with no cache reports the error state (stale-cache)');
  b5.w.close();

  /* 3b: exAll must ALSO be present in a purely network-fetched (uncached) result */
  const store4 = new Map();
  const b4 = boot({ store: store4, urls: [{ match: 'ldoceonline.com/dictionary/fresh', body: LM_HTML([['def', 'Ex one.', 'Ex two.']]) }] });
  await sleep(350);
  const r4 = await b4.w.eval('longmanMoreEx("fresh")');
  ok(r4 && r4.list[0].exAll && r4.list[0].exAll.length === 2, 'exAll: present on a fresh (uncached) network result too');
  ok([...store4.keys()].some(k => k.startsWith('fc_dc_')), 'network success: result cached into app storage');
  ok(b4.errs.length === 0, 'fresh fetch: zero uncaught errors');
  b4.w.close();
}

/* ---------- 5: mirror session blacklist ---------- */
async function blacklistTests() {
  const store = new Map();
  const { w, errs, calls } = boot({ store, urls: [
    { match: 'api.allorigins.win/get', reject: true },
    { match: 'api.codetabs.com', body: LM_HTML([['from mirror two', 'Mirror example.']]) }
    /* allorigins/raw not mocked -> rejects too */
  ] });
  await sleep(350);
  const r = await w.eval('longmanFetch("mirrorword")');
  ok(r && r.list[0].d === 'from mirror two', 'mirror chain: a working mirror still answers after others fail');
  const blk = await w.eval('[..._lmBlk]');
  ok(blk.length === 1 && blk[0] === 'https://api.allorigins.win/get', 'blacklist: failed mirror blacklisted by BASE url for the whole session');
  ok(!blk.some(u => u.includes('codetabs')), 'blacklist: the working mirror is NOT blacklisted');
  /* second uncached lookup: blacklisted mirror must not be called again */
  const before = calls.filter(u => u.includes('allorigins.win/get')).length;
  await w.eval('longmanFetch("mirrorword2")').catch(() => {});
  const after = calls.filter(u => u.includes('allorigins.win/get')).length;
  ok(after === before, 'blacklist: blacklisted mirror skipped on the next network pass (for a different word too)');
  ok(errs.length === 0, 'blacklist: zero uncaught errors');
  w.close();

  /* 5xx mirror responses are blacklisted, not retried forever */
  const store2 = new Map();
  const b2 = boot({ store: store2, urls: [
    { match: 'api.codetabs.com', status: 521, body: 'origin down' }
  ] });
  await sleep(350);
  const blk2 = await b2.w.eval('[..._lmBlk]');
  ok(blk2.length === 0, '5xx blacklist: nothing blacklisted before the first attempt');
  await b2.w.eval('longmanFetch("downword")').catch(() => {});
  const blk2b = await b2.w.eval('[..._lmBlk]');
  ok(blk2b.length === 3 && blk2b.some(u => u.includes('codetabs')), '5xx blacklist: mirror answering 521 blacklisted alongside the other failing mirrors (got ' + blk2b.length + ')');
  b2.w.close();
}

/* ---------- 6: migration safety ---------- */
async function migrationTests() {
  /* IDB writes FAIL: the localStorage cache entry must survive dcGet */
  const store = new Map();
  const b1 = boot({ store, failPut: true });
  await sleep(350);
  const b64 = b1.w.btoa('safeword');
  b1.w.localStorage.setItem('fc_dc_' + b64, JSON.stringify({ list: [{ d: 'precious cache' }] }));
  const got = await b1.w.eval('dcGet("safeword")');
  ok(got && got.list[0].d === 'precious cache', 'migration safety: legacy entry still served when IDB write fails');
  ok(b1.w.localStorage.getItem('fc_dc_' + b64) !== null, 'migration safety: localStorage copy KEPT when the IDB write failed (was deleted unconditionally before)');
  b1.w.close();

  /* healthy IDB: dcGet migrates and then removes the localStorage copy */
  const store2 = new Map();
  const b2 = boot({ store: store2 });
  await sleep(350);
  b2.w.localStorage.setItem('fc_dc_' + b64, JSON.stringify({ list: [{ d: 'migrate me' }] }));
  const got2 = await b2.w.eval('dcGet("safeword")');
  await sleep(80);
  ok(got2 && got2.list[0].d === 'migrate me', 'migration: legacy entry served');
  ok(b2.w.localStorage.getItem('fc_dc_' + b64) === null, 'migration: localStorage copy removed only after the IDB write succeeded');
  ok([...store2.keys()].includes('fc_dc_' + b64), 'migration: entry now lives in IndexedDB');
  b2.w.close();
}

(async () => {
  await cacheFirstTests();
  await moreExTests();
  await blacklistTests();
  await migrationTests();
  console.log(failures === 0 ? 'ALL OK' : failures + ' FAILURE(S)');
  process.exit(failures === 0 ? 0 : 1);
})();
