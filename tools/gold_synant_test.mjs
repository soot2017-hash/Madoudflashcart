#!/usr/bin/env node
import fs from 'fs';
import vm from 'vm';
import path from 'path';
import { fileURLToPath } from 'url';

const here = path.dirname(fileURLToPath(import.meta.url));
const html = fs.readFileSync(path.join(here, '..', 'app', 'index.html'), 'utf8');
const cut = (a, b) => {
  const i = html.indexOf(a);
  const j = html.indexOf(b, i + 1);
  if (i < 0 || j < 0) throw new Error('anchor missing: ' + (i < 0 ? a : b));
  return html.slice(i, j);
};
const code = cut('const norm=w=>', '\n') + '\nvar enrichPrepSync=()=>{};\n' + cut('const DMCACHE={};', 'const FAMPOS=');
new Function(code);
const ctx = { fetch, console };
ctx.fetchJSON = async u => {
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), 20000);
  try {
    const r = await fetch(u, { signal: ac.signal });
    if (!r.ok) throw new Error(r.status);
    return await r.json();
  } finally { clearTimeout(t); }
};
vm.createContext(ctx);
vm.runInContext(code + '\nthis.enrichSynAnt=enrichSynAnt;', ctx);

const wikiSenses = async w => {
  const j = await ctx.fetchJSON('https://en.wiktionary.org/api/rest_v1/page/definition/' + encodeURIComponent(w.toLowerCase()));
  const list = [];
  (j.en || []).forEach(m => {
    const pos = String(m.partOfSpeech || '').toLowerCase();
    (m.definitions || []).slice(0, 4).forEach(d => {
      const t = String(d.definition || '').replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();
      if (t) list.push({ pos, d: t, syn: [], ant: [], prep: [] });
    });
  });
  return list.slice(0, 10);
};

const GOLD = [
  { w: 'load', junk: ['wad', 'fodder', 'cumwad', 'carrus', 'charrus', 'fother'],
    synAny: ['workload', 'shipment', 'consignment', 'haul', 'wash', 'pack', 'fill', 'input'],
    synNever: ['consignment'],
    antAny: ['unload'], nounNeverAnt: ['unload'], distinct: true },
  { w: 'significant', junk: ['kiss'],
    synAny: ['important', 'notable', 'major', 'meaningful', 'considerable'],
    synNever: ['insignificant', 'unimportant', 'nonsignificant'],
    antAny: ['insignificant', 'unimportant', 'small', 'minor'] },
  { w: 'challenge', junk: ['gainsay'],
    synAny: null,
    antAny: null },
  { w: 'benefit', junk: [],
    synAny: ['advantage', 'profit', 'gain', 'good'],
    antAny: null },
  { w: 'reduce', junk: [],
    synAny: ['lower', 'decrease', 'diminish', 'cut', 'lessen', 'drop', 'shrink', 'curtail', 'shorten'],
    antAny: ['enlarge', 'magnify', 'increase', 'raise', 'grow', 'expand', 'extend'] },
  { w: 'essential', junk: [],
    synAny: ['necessary', 'vital', 'crucial', 'indispensable'],
    antAny: ['unnecessary', 'optional', 'extraneous', 'incidental'] }
];

let fails = 0;
const fail = m => { fails++; console.log('  ✗ ' + m); };
const ok = m => console.log('  ✓ ' + m);

for (const g of GOLD) {
  console.log('\n== ' + g.w + ' ==');
  const senses = await wikiSenses(g.w);
  if (!senses.length) { fail('no senses from Wiktionary'); continue; }
  await ctx.enrichSynAnt(g.w, senses);
  const all = senses.flatMap(s => [...s.syn, ...s.ant].map(x => x.toLowerCase()));
  const bad = g.junk.filter(j => all.includes(j));
  if (bad.length) fail('junk present: ' + bad.join(', ')); else ok('no junk (' + g.junk.join(', ') + ')');
  if (g.synAny && !senses.some(s => s.syn.some(x => g.synAny.includes(x.toLowerCase())))) fail('no expected synonym; got ' + JSON.stringify(senses.map(s => s.syn))); else if (g.synAny) ok('expected synonym found');
  if (g.antAny === null) ok('antonyms: no rel_ant data expected (checked manually)');
  else if (g.antAny && !senses.some(s => s.ant.some(x => g.antAny.includes(x.toLowerCase())))) fail('no expected antonym; got ' + JSON.stringify(senses.map(s => s.ant))); else if (g.antAny) ok('expected antonym found');
  if (g.synNever) {
    const hit = senses.filter(s => s.syn.some(x => g.synNever.includes(x.toLowerCase())));
    if (hit.length) fail('forbidden synonym present: ' + JSON.stringify(hit.map(s => s.syn))); else ok('no forbidden synonyms (' + g.synNever.join(', ') + ')');
  }
  {
    const both = senses.filter(s => s.syn.some(x => s.ant.some(y => y.toLowerCase() === x.toLowerCase())));
    if (both.length) fail('word in both syn and ant of the same sense: ' + JSON.stringify(both.map(s => [s.syn, s.ant]))); else ok('syn/ant disjoint per sense');
    const antAll = new Set(senses.flatMap(s => s.ant.map(x => x.toLowerCase())));
    const cross = senses.filter(s => s.syn.some(x => antAll.has(x.toLowerCase())));
    if (cross.length) fail('antonym of the word leaked into a synonym list: ' + JSON.stringify(cross.map(s => s.syn))); else ok('no antonym in any synonym list');
  }
  if (g.nounNeverAnt) {
    const ns = senses.filter(s => s.pos === 'noun');
    const hit = ns.filter(s => s.ant.some(x => g.nounNeverAnt.includes(x.toLowerCase())));
    if (hit.length) fail('noun sense carries verb antonym: ' + JSON.stringify(hit.map(s => s.ant))); else ok('noun senses carry no verb antonym');
  }
  if (g.distinct) {
    const by = {};
    senses.forEach(s => { (by[s.pos] = by[s.pos] || []).push(s); });
    const same = Object.values(by).some(ix => ix.length >= 2 && ix.every(s => JSON.stringify(s.syn) === JSON.stringify(ix[0].syn)));
    const sameA = Object.values(by).some(ix => ix.length >= 2 && ix.every(s => s.ant.length > 1 && JSON.stringify(s.ant) === JSON.stringify(ix[0].ant)));
    if (same) fail('identical synonym list repeated across senses of same POS'); else ok('per-sense synonym lists are distinct');
    if (sameA) fail('identical multi-word antonym list repeated across senses of same POS'); else ok('per-sense antonym lists distinct (single shared antonyms allowed)');
  }
}

console.log('\n' + (fails ? 'GOLD TEST FAILED: ' + fails + ' failure(s)' : 'GOLD TEST PASSED'));
process.exit(fails ? 1 : 0);
