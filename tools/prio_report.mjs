#!/usr/bin/env node
/**
 * prio_report.mjs — READ-ONLY priority report for the gradual card-improvement plan (Phase 4).
 *
 * No network, no LLM calls, no writes. It only reads:
 *   - app/index.html          (embedded window.__PACKS = the app's 593-word library)
 *   - cards/batch4/*.json     (rich LDOCE-verbatim cards already generated)
 *
 * Flags per word:
 *   - rich card present in cards/batch4 (and whether disabled)
 *   - senses > 4                       (card crowding)
 *   - duplicate synonyms/antonyms ACROSS senses of the same card
 *   - empty synonyms AND empty antonyms on a sense
 *   - sense with no example
 *   - rare/literary words (hard junk list + audit-flagged JUNKW-style items)
 *   - audit_issues > 0                 (validator flags stored by the pipeline)
 *
 * Usage:  node tools/prio_report.mjs            (human/markdown report to stdout)
 *         node tools/prio_report.mjs --json     (machine-readable)
 * Exit code is always 0 — this is a report, not a gate.
 */
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');

// Rare/literary words that must never be synonyms (product decision + past audit finds).
const JUNKW = new Set([
  'gainsay', 'stow', 'consignment', 'encumbrance', 'obviate', 'conversate',
  'recce', 'forthgo', 'ercant', 'retail', 'crack', 'pass', 'fling',
  'drawbacks', 'ease', 'surrender', 'forgo', 'desist',
]);

function loadPacks() {
  const html = readFileSync(join(ROOT, 'app', 'index.html'), 'utf8');
  const line = html.split('\n').find(l => l.startsWith('window.__PACKS='));
  if (!line) throw new Error('window.__PACKS= not found in app/index.html');
  const json = line.slice('window.__PACKS='.length).replace(/;\s*$/, '');
  return JSON.parse(json);
}

function flatSenses(card) {
  const out = [];
  const sbp = card.senses_by_pos || [];
  for (const posGroup of sbp) {
    if (Array.isArray(posGroup)) out.push(...posGroup);
    else if (posGroup && Array.isArray(posGroup.senses)) out.push(...posGroup.senses);
  }
  return out;
}

function analyzeRichCard(file) {
  const card = JSON.parse(readFileSync(file, 'utf8'));
  const senses = flatSenses(card);
  const flags = [];
  if (card.disabled) flags.push('disabled');
  if (senses.length > 4) flags.push(`senses=${senses.length}(>4)`);

  // duplicate synonyms/antonyms across senses
  const seenSyn = new Map(), seenAnt = new Map();
  const dupSyn = new Set(), dupAnt = new Set();
  let emptySA = 0, noExample = 0, junkHits = new Set();
  const str = v => (typeof v === 'string' ? v : (v && typeof v === 'object' && (v.word || v.w || v.term)) ? String(v.word || v.w || v.term) : (v == null ? '' : String(v)));
  for (const s of senses) {
    const syn = (s.synonyms || []).map(str).filter(Boolean), ant = (s.antonyms || []).map(str).filter(Boolean);
    if (syn.length === 0 && ant.length === 0) emptySA++;
    for (const w of syn) {
      if (seenSyn.has(w)) dupSyn.add(w);
      seenSyn.set(w, true);
      if (JUNKW.has(w.toLowerCase())) junkHits.add(w);
    }
    for (const w of ant) {
      if (seenAnt.has(w)) dupAnt.add(w);
      seenAnt.set(w, true);
      if (JUNKW.has(w.toLowerCase())) junkHits.add(w);
    }
    if (!(s.example || s.examples)) noExample++;
  }
  if (dupSyn.size) flags.push(`dupSyn=[${[...dupSyn].join(',')}]`);
  if (dupAnt.size) flags.push(`dupAnt=[${[...dupAnt].join(',')}]`);
  if (emptySA) flags.push(`emptySynAnt=${emptySA}/${senses.length}`);
  if (noExample) flags.push(`noExample=${noExample}/${senses.length}`);
  if (junkHits.size) flags.push(`junk=[${[...junkHits].join(',')}]`);

  const audit = card.audit_issues || [];
  if (audit.length) flags.push(`auditIssues=${audit.length}`);
  return { word: card.word, senses: senses.length, flags };
}

function main() {
  const packs = loadPacks();
  const batchDir = join(ROOT, 'cards', 'batch4');
  const richWords = new Map();
  if (existsSync(batchDir)) {
    for (const f of readdirSync(batchDir).filter(f => f.endsWith('.json'))) {
      const r = analyzeRichCard(join(batchDir, f));
      richWords.set(r.word, r);
    }
  }

  // Pack word inventory in pack order (= frequency proxy).
  const packOrder = packs.index.map(p => ({ short: p.short, file: p.file, count: p.count }));
  const allWords = [];
  for (const p of packOrder) {
    const words = packs.data[p.file] || [];
    for (const e of words) allWords.push({ word: e.w, pack: p.short });
  }

  const rows = allWords.map(({ word, pack }) => {
    const cand = [word, word.replace(/\s+(sth|sb|sbth)$/, ''), word.replace(/\s+(sth|sb|sbth)\s+(sth|sb|sbth)$/, '')];
    let rich = null;
    for (const c of cand) { if (richWords.has(c)) { rich = richWords.get(c); break; } }
    return { word, pack, rich: !!rich, senses: rich ? rich.senses : null, flags: rich ? rich.flags : [] };
  });

  const jsonOut = process.argv.includes('--json');
  if (jsonOut) { console.log(JSON.stringify({ rows, rich: [...richWords.values()] }, null, 2)); return; }

  const richRows = rows.filter(r => r.rich);
  const plainRows = rows.filter(r => !r.rich);

  console.log(`# Priority report (read-only) — ${new Date().toISOString().slice(0, 10)}`);
  console.log('');
  console.log(`Library: ${allWords.length} words in ${packOrder.length} packs; rich cards in cards/batch4: ${richRows.length}`);
  console.log('');
  console.log('## A. Existing rich cards (worst first by flag count)');
  console.log('');
  console.log('| word | senses | flags |');
  console.log('|---|---|---|');
  const rank = r => (r.flags.length ? -r.flags.length : -99);
  [...richRows].sort((a, b) => rank(b) - rank(a)).forEach(r =>
    console.log(`| ${r.word} | ${r.senses} | ${r.flags.join('; ') || '—'} |`));
  console.log('');
  console.log('## B. Not-yet-rich words (pack order = frequency proxy, NOT real frequency)');
  console.log('');
  console.log(`Count: ${plainRows.length}. Order: Essential Verbs → Common Adjectives → Intermediate → Upper-Intermediate → Phrasal Verbs → Advanced → Phrasal Verbs+`);
  console.log('');
  console.log('First 20 candidates: ' + plainRows.slice(0, 20).map(r => r.word).join(', ') + ' …');
  console.log('');
  console.log('NOTE: reviewed/rated priority cannot be computed server-side — d0/reps live only in the user\'s localStorage.');
}

main();
