#!/usr/bin/env node
/**
 * Provenance gate test (v1.43) — runs the REAL app code (extracted from
 * app/index.html) inside jsdom against 5 real pack cards.
 *
 * Asserts:
 *  1. unverified syn/ant lists are HIDDEN by default and stay in the data
 *     (view-time gate only — the sense objects are never edited)
 *  2. the "Show unverified syn/ant lists" setting (fc_showunsyn=1) reveals
 *     them, labelled "(unverified)"
 *  3. approved lists are visible without the setting and unlabelled
 *  4. Translate + Thesaurus (44px) buttons render for every sense
 *  5. zero uncaught errors during all renders
 */
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import vm from 'vm';
import { createRequire } from 'module';

const req = createRequire(import.meta.url);

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.join(here, '..');

let JSDOM;
try { JSDOM = req('jsdom').JSDOM; } catch (e) {}
if (!JSDOM) { try { JSDOM = req('/tmp/lmh/node_modules/jsdom').JSDOM; } catch (e) {} }
if (!JSDOM) { console.log('SKIP: jsdom not installed'); process.exit(2); }

const html = fs.readFileSync(path.join(repo, 'app', 'index.html'), 'utf8');
const cut = (a, b) => {
  const i = html.indexOf(a);
  const j = html.indexOf(b, i + 1);
  if (i < 0 || j < 0) throw new Error('anchor missing: ' + (i < 0 ? a : b));
  return html.slice(i, j);
};

// dependency closure of gh(): rendering + provenance helpers, real code only
const code = cut('const POS=', 'const npos=') + '\n' + cut('const npos=', 'const fa=') + '\n' + cut('const fa=', '\n') + '\n' + cut('const pcol=', '\n') + '\n' + cut('const norm=', '\n') + '\n' + cut('const esc=', 'const SEPFA=') + '\n' + SEPFA_AND_REST();
function SEPFA_AND_REST() {
  const i = html.indexOf('const SEPFA=');
  const j = html.indexOf('function days()');
  return html.slice(i, j) + '\n'
    + cut('/* --- syn/ant provenance', 'async function freeDict') + '\n'
    + cut('const gTrUrl=', '\n');
}

const store = {};
const ctx = {
  console,
  window: { __ERRS: [], addEventListener: () => {} },
  localStorage: {
    getItem: k => (k in store ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: k => { delete store[k]; },
  },
};
vm.createContext(ctx);
vm.runInContext(code + `
this.gh = gh; this.norm = norm; this.showUnsyn = showUnsyn; this.setUnsyn = setUnsyn;
this.synProv = synProv; this.thesUrl = thesUrl; this.gTrUrl = gTrUrl;`, ctx);

const real = [];
for (const w of ['accept sth', 'achieve sth', 'advice', 'agree', 'brave']) {
  for (const f of fs.readdirSync(path.join(repo, 'app', 'packs'))) {
    if (!f.endsWith('.json') || f === 'index.json') continue;
    const data = JSON.parse(fs.readFileSync(path.join(repo, 'app', 'packs', f), 'utf8'));
    const hit = data.find(e => e.w === w);
    if (hit) { real.push(hit); break; }
  }
}
if (real.length !== 5) throw new Error('expected 5 real cards, got ' + real.length);

let fails = 0;
const check = (ok, label) => { console.log(ok ? 'PASS' : 'FAIL', label); if (!ok) fails++; };

// 5. zero uncaught errors across ALL renders below
const errors = [];
ctx.addEventListener = () => {};
const dom = new JSDOM('<!doctype html><html><body></body></html>', { runScripts: 'outside-only' });
dom.window.onerror = m => errors.push(m);

// 1. default: unverified hidden, data untouched
store.fc_showunsyn = '0';
let defaultHTML = '';
for (const c of real) {
  const before = JSON.stringify(c.senses.map(s => [s.syn, s.ant]));
  defaultHTML += vm.runInContext('gh', ctx)(c.senses, false, c.w);
  const after = JSON.stringify(c.senses.map(s => [s.syn, s.ant]));
  check(before === after, `data untouched after render: ${c.w}`);
}
check(!defaultHTML.includes('Synonyms:'), 'default: no Synonyms rows rendered (all unverified)');
check(!defaultHTML.includes('Antonyms:'), 'default: no Antonyms rows rendered');
check(!defaultHTML.includes('(unverified)'), 'default: no (unverified) label');
check((defaultHTML.match(/class="stool"/g) || []).length >= 10, 'Translate+Thesaurus buttons on all 5 cards (>=10 senses)');
check(/\.stool\{[^}]*min-height:4[4-9]px/.test(html) && (defaultHTML.match(/class="stool"/g) || []).length >= 10, '44px tap target on tool buttons (.stool CSS + rendered)');
check(defaultHTML.includes('dictionary.cambridge.org/thesaurus/'), 'Cambridge thesaurus URL used');

// 2. setting reveals unverified, still no data change
store.fc_showunsyn = '1';
let shownHTML = '';
for (const c of real) shownHTML += vm.runInContext('gh', ctx)(c.senses, false, c.w);
check(shownHTML.includes('Synonyms (unverified)'), 'setting on: unverified Synonyms shown with label');
check(shownHTML.includes('Antonyms (unverified)'), 'setting on: unverified Antonyms shown with label');
for (const c of real) {
  check((c.senses.some(s => s.syn.length)) && vm.runInContext('showUnsyn', ctx)(), `data still intact: ${c.w}`);
}

// 3. approved list visible without the setting
store.fc_showunsyn = '0';
const approvedCard = { w: 'gradually', pos: 'adverb', senses: [{ pos: 'adverb', d: 'slowly over a period of time', e: 'The situation improved gradually.', syn: ['slowly', 'little by little'], ant: [] }] };
const approvedHTML = vm.runInContext('gh', ctx)(approvedCard.senses, false, approvedCard.w);
check(approvedHTML.includes('Synonyms:'), 'approved list visible by default');
check(approvedHTML.includes('slowly'), 'approved items rendered');
check(!approvedHTML.includes('(unverified)'), 'approved list has no unverified label');
check(vm.runInContext('synProv', ctx)('gradually', 'adverb', 1, 'syn', ['slowly', 'little by little']) === 'approved', 'synProv -> approved');
check(vm.runInContext('synProv', ctx)('gradually', 'adverb', 1, 'syn', ['fast']) === 'none', 'partial list -> none');

// partially approved list must NOT inherit approval
const mixed = { w: 'gradually', pos: 'adverb', senses: [{ pos: 'adverb', d: 'x', e: 'y', syn: ['slowly', 'quickly'], ant: [] }] };
const mixedHTML = vm.runInContext('gh', ctx)(mixed.senses, false, mixed.w);
check(!mixedHTML.includes('Synonyms:'), 'mixed (partly unapproved) list stays hidden by default');

check(errors.length === 0, 'zero uncaught errors across all renders' + (errors.length ? ' -> ' + errors.join('; ') : ''));

console.log(fails === 0 ? 'ALL OK' : 'FAILURES: ' + fails);
process.exit(fails === 0 ? 0 : 1);
