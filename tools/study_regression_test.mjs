/* Study-view regression test (runs OUTSIDE app/, against the real app code).
 *
 * What it does:
 *  1. Runtime (jsdom): loads the real app/index.html with runScripts:'dangerously',
 *     seeds localStorage with 6 REAL cards taken from app/packs/*.json
 *     (one phrasal verb, one card with FSRS state, one without review-pool
 *     membership; note: no pack sense carries a `note` field, so the
 *     "card with a note" case is vacuous by design — noteHTML always returns ''),
 *     then opens the study view (#today) and walks through 5 cards
 *     (front -> flip -> next). Asserts zero captured app errors and that each
 *     card renders. Also asserts the previously-undefined functions resolve.
 *  2. Static no-undef equivalent: scans the main script block for called
 *     identifiers that are never defined anywhere in the script and are not
 *     JS/DOM builtins. This is the check that caught `exNorm` and
 *     `makeCardFrom` being called but never defined.
 *
 * Run from the repo root:  node tools/study_regression_test.mjs
 * Exit code 0 = all PASS, 1 = at least one FAIL.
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

/* ---------- build 6 real cards from the pack files ---------- */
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
const fsrsId = 't' + Math.floor(past / 1000).toString(36);
const defs = [
  { e: pick('eiuse-phrasal-verbs.json', 'point out sth / point sth out'), rv: 1 }, // phrasal verb
  { e: pick('eiuse-intermediate.json', 'compare'),    rv: 1, fsrs: true }, // FSRS state
  { e: pick('eiuse-intermediate.json', 'accept sth'), rv: 1 },
  { e: pick('eiuse-intermediate.json', 'achieve sth'),rv: 1 },
  { e: pick('eiuse-upper-intermediate.json', 'encounter'), rv: 1 },
  { e: pick('eiuse-intermediate.json', 'advice'),     rv: 0 }  // not in review pool
];
const seedCards = defs.map((d, i) => ({
  id: 't' + (Math.floor(past / 1000) + i).toString(36),
  w: d.e.w, ipa: d.e.ipa || '', senses: d.e.senses,
  reps: 1, interval: 1, ease: 2.5, due: past, last: past,
  fam: [], src: '', srcs: [], rv: d.rv
}));
/* FSRS state for one card (shape mirrors what fsrsReview stores) */
const fsrsSeed = {};
{
  const c = seedCards[1];
  fsrsSeed[c.id] = {
    due: new Date(past).toISOString(), stability: 2.5, difficulty: 5,
    elapsed_days: 1, scheduled_days: 1, reps: 1, lapses: 0,
    state: 2, last_review: new Date(past).toISOString(), learning_steps: 0
  };
}

/* ---------- runtime test ---------- */
async function runtimeTest() {
  const html = fs.readFileSync(HTML, 'utf8');
  const errs = [];        // uncaught page errors
  const jsdomNoise = [];  // jsdom "not implemented" notices etc.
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
      w.matchMedia = w.matchMedia || (() => ({
        matches: false, addListener() {}, removeListener() {},
        addEventListener() {}, removeEventListener() {}
      }));
      w.scrollTo = () => {};
      w.localStorage.setItem('fc_cards_v2', JSON.stringify(seedCards));
      w.localStorage.setItem('fc_fsrs_v1', JSON.stringify(fsrsSeed));
    }
  });
  const w = dom.window;
  await new Promise(r => setTimeout(r, 300));

  ok(typeof w.noteHTML === 'function', 'noteHTML is defined (function)');
  ok(w.eval('typeof exNorm') === 'function', 'exNorm is defined');
  ok(typeof w.makeCardFrom === 'function', 'makeCardFrom is defined');
  const exOkWorks = w.eval('exOk("She eventually achieved her goal of becoming a professor.", ["She eventually achieved her goal of becoming a professor."])');
  ok(exOkWorks === true, 'exOk grades an exact written answer as correct');

  w.localStorage.removeItem('fc_errlog'); // start clean (app keeps errlog between updates)

  // open Today's review -> study view
  w.location.hash = '#today';
  await new Promise(r => setTimeout(r, 120));

  const dueCards = seedCards.filter(c => c.rv);
  for (let i = 0; i < 5; i++) {
    const expected = dueCards[i % dueCards.length].w;
    const fc = w.document.querySelector('#fc');
    ok(!!fc, `card ${i + 1}: flashcard container rendered`);
    const shown = w.document.querySelector('#fc .w');
    ok(!!shown && shown.textContent.trim() === expected,
      `card ${i + 1}: shows "${expected}" (got "${shown ? shown.textContent.trim() : 'none'}")`);
    // flip
    const tg = w.document.querySelector('#tg');
    ok(!!tg, `card ${i + 1}: "Show meanings" button present`);
    if (tg) { tg.click(); await new Promise(r => setTimeout(r, 80)); }
    ok(!!w.document.querySelector('#resBox') || !!w.document.querySelector('#fc .sa'),
      `card ${i + 1}: meanings rendered after flip (results area present)`);
    const errBefore = errs.length;
    // next card (untapped bar -> leaveCard -> reps++ + ungraded log, no grade/due change)
    const nx = w.document.querySelector('#nx');
    if (nx) { nx.click(); await new Promise(r => setTimeout(r, 80)); }
    ok(errs.length === errBefore, `card ${i + 1}: no new page errors after Next`);
  }

  const stored = JSON.parse(w.localStorage.getItem('fc_errlog') || '[]');
  ok(stored.length === 0, 'app error log (fc_errlog) is empty after studying 5 cards');
  ok(errs.length === 0, 'zero uncaught page errors'
    + (errs.length ? ' -> ' + errs.slice(0, 3).join(' | ') : ''));
  dom.window.close();
}

/* ---------- static no-undef equivalent ---------- */
function staticNoUndef() {
  const main = [...fs.readFileSync(HTML, 'utf8').matchAll(/<script>([\s\S]*?)<\/script>/g)]
    .map(m => m[1]).sort((a, b) => b.length - a.length)[0];
  // defined names from RAW text (function decls, const/let/var, classes, object methods)
  const defined = new Set();
  for (const m of main.matchAll(/\bfunction\s*\*?\s*([A-Za-z_$][\w$]*)/g)) defined.add(m[1]);
  // named function parameters are defined inside their function (e.g. onStatus, gotFam)
  for (const m of main.matchAll(/\bfunction\s*\*?\s*[A-Za-z_$][\w$]*\s*\(([^)]*)\)/g))
    m[1].split(',').forEach(p => { const n = p.trim().replace(/=.*/, '').trim(); if (/^[A-Za-z_$][\w$]*$/.test(n)) defined.add(n); });
  for (const m of main.matchAll(/\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=/g)) defined.add(m[1]);
  for (const m of main.matchAll(/\bclass\s+([A-Za-z_$][\w$]*)/g)) defined.add(m[1]);
  for (const m of main.matchAll(/\b([A-Za-z_$][\w$]*)\s*:\s*(?:function|\()/g)) defined.add(m[1]);
  // strip string literals per line (only when quotes are balanced) + comments, then scan calls
  const stripQ = (line, q) => {
    const hits = line.match(new RegExp('\\\\.|' + q, 'g')) || [];
    if (hits.filter(x => x === q).length % 2) return line; // unbalanced: leave line intact
    return line.replace(new RegExp(q + '(?:\\\\.|[^' + q + '\\\\\\n])*' + q, 'g'), q + q);
  };
  let s = main.split('\n').map(l => stripQ(stripQ(l, "'"), '"')).join('\n')
    .replace(/`(?:\\.|[^`\\])*`/g, '``')
    .replace(/\/\*[\s\S]*?\*\//g, ' ')
    .replace(/(^|[^:])\/\/[^\n]*/g, '$1');
  const kw = new Set(('if for while switch catch return function new typeof delete in of do else try ' +
    'var let const class extends super import export this arguments await yield instanceof void with ' +
    'debugger case default break continue finally throw static get set async').split(' '));
  const builtin = new Set(('window document localStorage sessionStorage console setTimeout setInterval ' +
    'clearTimeout clearInterval requestAnimationFrame cancelAnimationFrame fetch alert confirm prompt ' +
    'open close scrollTo getComputedStyle navigator location history Date JSON Math Object Array String Number ' +
    'Boolean RegExp Error TypeError RangeError InternalError Promise Set Map WeakMap WeakSet Symbol ' +
    'Proxy Reflect Intl parseInt parseFloat isNaN isFinite encodeURIComponent decodeURIComponent ' +
    'structuredClone crypto performance Audio Image Blob URL URLSearchParams FormData CustomEvent Event ' +
    'EventTarget Node Element CharacterData Text DOMParser MutationObserver ResizeObserver ' +
    'IntersectionObserver AbortController FileReader XMLHttpRequest WebSocket Worker indexedDB atob btoa ' +
    'CSS customElements requestIdleCallback queueMicrotask addEventListener removeEventListener ' +
    'dispatchEvent speechSynthesis SpeechSynthesisUtterance escape unescape eval arguments').split(' '));
  const called = new Map();
  for (const m of s.matchAll(/(?<![\w$."'`])([A-Za-z_$][\w$]*)\s*\(/g)) {
    const n = m[1];
    if (!kw.has(n)) called.set(n, (called.get(n) || 0) + 1);
  }
  const unknown = [...called.keys()].filter(n => !defined.has(n) && !builtin.has(n));
  ok(unknown.length === 0,
    'static no-undef: every called identifier in the main script is defined'
    + (unknown.length ? ' -> undefined: ' + unknown.join(', ') : ''));
}

/* ---------- run ---------- */
try {
  await runtimeTest();
} catch (e) {
  console.log('FAIL runtime test threw: ' + (e && e.stack || e));
  failures++;
}
staticNoUndef();
console.log(failures === 0 ? '\nALL PASSED' : `\n${failures} FAILURE(S)`);
process.exit(failures === 0 ? 0 : 1);
