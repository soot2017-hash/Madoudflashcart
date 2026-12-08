#!/usr/bin/env node
/**
 * Go-to / Priority-view behavior test — runs the REAL app code from app/index.html.
 * jsdom + local files, no network.
 *
 * Covers Phase 2 spec:
 *  - Priority view groups words by their STORED rating (d0) and renders a
 *    "Go to" control (46px, font >= 16px) on every row.
 *  - Choosing one of the 5 options changes ONLY the stored rating (word moves
 *    group): no review, no review-count change, no SM-2 field change, no FSRS
 *    state change, no FSRS log entry.
 *  - The priority view is optional: a setting (Menu) hides/shows it.
 *  - Stored rating and review-pool membership survive a reload (load() used to
 *    drop rv/d0 — regression check).
 *
 * jsdom resolution: bare 'jsdom', then ./node_modules, then $JSDOM_PATH,
 * then /tmp/jt/node_modules (sandbox fallback).
 * Run: node tools/goto_behavior_test.mjs
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const APP = process.env.APP_PATH || join(HERE, '..', 'app', 'index.html');

async function loadJsdom() {
  const candidates = [
    'jsdom',
    pathToFileURL(join(HERE, '..', 'node_modules', 'jsdom', 'lib', 'api.js')).href,
    process.env.JSDOM_PATH || '',
    '/tmp/jt/node_modules/jsdom/lib/api.js',
  ].filter(Boolean);
  for (const c of candidates) {
    try { const m = await import(c); if (m.JSDOM) return m.JSDOM; } catch (e) {}
  }
  throw new Error('jsdom not found (npm i --no-save jsdom, or set JSDOM_PATH)');
}
const JSDOM = await loadJsdom();

const FAILS = [];
const check = (name, cond, actual = '') => {
  console.log((cond ? 'PASS' : 'FAIL'), name, actual ? ('| ' + actual) : '');
  if (!cond) FAILS.push(name);
};
const appHtml = () => {
  let html = readFileSync(APP, 'utf8');
  html = html.replace(/navigator\.serviceWorker\.register[^;]+;/g, ';');
  return html;
};
const boot = async () => {
  const dom = new JSDOM(appHtml(), {
    runScripts: 'dangerously', resources: 'usable',
    url: 'https://soot2017-hash.github.io/Madoudflashcart/app/', pretendToBeVisual: true,
  });
  const w = dom.window;
  await new Promise(r => w.addEventListener('load', r));
  await new Promise(r => setTimeout(r, 250));
  return w;
};
const mk = (over = {}) => Object.assign({
  id: 't' + Math.random().toString(36).slice(2, 8), w: 'testword', t: Date.now(),
  reps: 0, interval: 1, ease: 2.5, due: 0, last: null,
  senses: [{ pos: 'noun', d: 'a test', e: 'It is a test.', p: '' }],
}, over);
const seed = (w, arr) => w.eval(`localStorage.setItem('fc_cards_v2', ${JSON.stringify(JSON.stringify(arr))}); load();`);
const FMAP = w => `JSON.stringify(localStorage.getItem("fc_fsrs_v1")||"{}")`;
const LOGN = w => `(JSON.parse(localStorage.getItem("fc_fsrs_log_v1")||"[]")).length`;
// label of the priority group that contains a row with the given card id
const groupOf = (w, cid) => w.eval(`(function(){
  const lst=document.getElementById('lst');if(!lst)return null;
  let cur=null;
  for(const k of lst.children){
    if(k.style&&k.style.fontWeight==='800'){cur=k.textContent.split('(')[0].trim()}
    else if(k.querySelector&&k.querySelector('[data-gto="${cid}"]')){return cur}
  }
  return null;})()`);

const w = await boot();
seed(w, [
  mk({ w: 'normalword', rv: 1, d0: 3 }),
  mk({ w: 'easyword', rv: 1, d0: 5 }),
  mk({ w: 'unrated', rv: 1 }),
]);
const nid = w.eval('findCard("normalword").id');
const uid2 = w.eval('findCard("unrated").id');
const V = w.eval.bind(w);
V('go("list"); listTab="prio"; list()');

/* ---- 1. priority view rendering ---- */
check('1a Priority tab rendered', !!w.document.querySelector('[data-lt="prio"]'));
check('1b Go-to control on every row (46px, font 1rem)',
  [...w.document.querySelectorAll('[data-gto]')].every(b =>
    /min-height:\s*46px/.test(b.getAttribute('style')) && /font-size:\s*1rem/.test(b.getAttribute('style'))),
  w.document.querySelectorAll('[data-gto]').length + ' controls');
check('1c groups: Normal / Very easy / Not rated all present',
  ['Normal', 'Very easy', 'Not rated'].every(l => w.document.getElementById('lst').textContent.includes(l)));
check('1d normalword in group Normal', groupOf(w, nid) === 'Normal', groupOf(w, nid));
check('1e unrated in group Not rated', groupOf(w, uid2) === 'Not rated', groupOf(w, uid2));

/* ---- 2. Go-to: changes ONLY the stored rating ---- */
{
  const before = {
    d0: V(`findCard("normalword").d0`), reps: V(`findCard("normalword").reps`),
    ease: V(`findCard("normalword").ease`), due: V(`findCard("normalword").due`),
    interval: V(`findCard("normalword").interval`),
    fmap: V(FMAP(w)), logN: V(LOGN(w)),
  };
  w.document.querySelector(`[data-gto="${nid}"]`).click();
  const sheetBtns = [...w.document.querySelectorAll('[data-g]')];
  check('2a Go-to sheet opens with 5 options', sheetBtns.length === 5,
    sheetBtns.map(b => b.textContent).join(','));
  check('2b sheet states no review is recorded',
    /No review/.test(w.document.getElementById('sh').textContent));
  check('2c sheet options thumb-friendly (min-height 46px, font 1rem)',
    sheetBtns.every(b => /min-height:\s*46px/.test(b.getAttribute('style')) && /font-size:\s*1rem/.test(b.getAttribute('style'))));
  sheetBtns.find(b => b.dataset.g === '0').click();
  const after = {
    d0: V(`findCard("normalword").d0`), reps: V(`findCard("normalword").reps`),
    ease: V(`findCard("normalword").ease`), due: V(`findCard("normalword").due`),
    interval: V(`findCard("normalword").interval`),
    fmap: V(FMAP(w)), logN: V(LOGN(w)),
  };
  check('2d stored rating changed to Very hard (d0=0)', after.d0 === 0, 'd0=' + after.d0);
  check('2e no review-count change (reps unchanged)', after.reps === before.reps, before.reps + '->' + after.reps);
  check('2f no SM-2 change (ease/due/interval unchanged)',
    after.ease === before.ease && after.due === before.due && after.interval === before.interval);
  check('2g no FSRS state change', after.fmap === before.fmap);
  check('2h no FSRS log entry added', after.logN === before.logN, before.logN + '->' + after.logN);
  check('2i word moved to group Very hard', groupOf(w, nid) === 'Very hard', groupOf(w, nid));
  // move again: unrated -> Very easy
  w.document.querySelector(`[data-gto="${uid2}"]`).click();
  [...w.document.querySelectorAll('[data-g]')].find(b => b.dataset.g === '5').click();
  check('2j unrated word got rating and moved (Very easy)',
    V(`findCard("unrated").d0`) === 5 && groupOf(w, uid2) === 'Very easy',
    'd0=' + V(`findCard("unrated").d0`) + ' group=' + groupOf(w, uid2));
}

/* ---- 3. stored rating + pool membership survive reload ---- */
seed(w, [mk({ w: 'reloadword', rv: 1, d0: 2 })]);
w.eval('load()');
check('3a load() preserves rv', V(`findCard("reloadword").rv`) === 1, 'rv=' + V(`findCard("reloadword").rv`));
check('3b load() preserves d0', V(`findCard("reloadword").d0`) === 2, 'd0=' + V(`findCard("reloadword").d0`));

/* ---- 4. setting hides/shows the priority view ---- */
{
  V(`localStorage.setItem('fc_prio_hide','1'); listTab="prio"; list()`);
  check('4a hidden: no Priority tab, falls back to All', !w.document.querySelector('[data-lt="prio"]')
    && !!w.document.querySelector('[data-lt="all"]'));
  V(`localStorage.removeItem('fc_prio_hide'); menu()`);
  const mp = w.document.getElementById('mp');
  check('4b Menu shows Priority view toggle (on state)', !!mp && /Priority view: on/.test(mp.textContent), mp && mp.textContent);
  mp.click();
  const mp2 = w.document.getElementById('mp');
  check('4c toggle turns it off', !!mp2 && /Priority view: off/.test(mp2.textContent), mp2 && mp2.textContent);
  V('close(); list()');
  check('4d off: no Priority tab', !w.document.querySelector('[data-lt="prio"]'));
  w.document.getElementById('mn') && w.eval('prioSetHide(false); list()');
  check('4e re-enabled: Priority tab back', !!w.document.querySelector('[data-lt="prio"]'));
}

/* ---- 5. dark-mode safety: controls use theme variables only ---- */
{
  const css = appHtml();
  const ibRule = css.match(/\.ib\{[^}]*\}/);
  check('5a .ib (Go-to base style) uses theme vars, no hardcoded light-only colors',
    !!ibRule && /var\(--sf\)/.test(ibRule[0]) && /var\(--tx\)/.test(ibRule[0]) && !/#fff/i.test(ibRule[0]));
  check('5b dark block exists for theme vars', /prefers-color-scheme\s*:\s*dark/.test(css));
}

/* ---- 6. flat list unchanged (no Go-to control outside priority view) ---- */
{
  V('listTab="all"; list()');
  check('6a flat All view has no Go-to controls', w.document.querySelectorAll('[data-gto]').length === 0);
  check('6b flat All view still renders rows', w.document.querySelectorAll('#lst .it').length >= 3,
    w.document.querySelectorAll('#lst .it').length + ' rows');
}

console.log(FAILS.length ? 'GOTO TESTS FAILED (' + FAILS.length + '): ' + FAILS.join('; ') : 'ALL GOTO TESTS PASSED');
process.exit(FAILS.length ? 1 : 0);
