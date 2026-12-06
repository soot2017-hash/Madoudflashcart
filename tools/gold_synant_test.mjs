#!/usr/bin/env node
import fs from 'fs';
import vm from 'vm';
import path from 'path';
import { createRequire } from 'module';
import { fileURLToPath } from 'url';

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.join(here, '..');

let JSDOM;
const req = createRequire(import.meta.url);
for (const p of ['jsdom', '/tmp/lmh/node_modules/jsdom']) {
  try { JSDOM = req(p).JSDOM; break; } catch (e) {}
}
if (!JSDOM) {
  console.log('SKIP: jsdom not installed (run: npm i --no-save jsdom)');
  process.exit(2);
}

const html = fs.readFileSync(path.join(repo, 'app', 'index.html'), 'utf8');
const cut = (a, b) => {
  const i = html.indexOf(a);
  const j = html.indexOf(b, i + 1);
  if (i < 0 || j < 0) throw new Error('anchor missing: ' + (i < 0 ? a : b));
  return html.slice(i, j);
};
const code = cut('const norm=w=>', '\n') + '\nvar enrichPrepSync=()=>{};\n'
  + cut('const DMCACHE={};', 'const FAMPOS=') + '\n'
  + cut('function thesExponents', 'async function cambridgeFetch') + '\n'
  + 'function fetchTO(u,o,ms){const c=new AbortController();const t=setTimeout(()=>c.abort(),ms||15000);try{return fetch(u,Object.assign({},o||{},{signal:c.signal,headers:Object.assign({"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"},(o&&o.headers)||{})}))}finally{clearTimeout(t)}}\n'
  + 'const MEM={};const dcGet=k=>(k in MEM?MEM[k]:null);const dcSet=(k,v)=>{MEM[k]=v};\n'
  + 'var DOMParser=class{parseFromString(h,t){return new JSDOM(h).window.document}};\n'
  + 'this.longmanFetch=longmanFetch;this.enrichSynAnt=enrichSynAnt;';

const ctx = { fetch, console, JSDOM, AbortController, setTimeout, clearTimeout, AbortSignal };
ctx.fetchJSON = async u => {
  const r = await fetch(u, { headers: { 'User-Agent': 'Mozilla/5.0' } });
  if (!r.ok) throw new Error(r.status);
  return r.json();
};
vm.createContext(ctx);
vm.runInContext(code, ctx);

const DMPOS = { noun: 'n', verb: 'v', adjective: 'adj', adverb: 'adv' };
const dmCache = {};
const dmInfo = async w => {
  const k = w.toLowerCase();
  if (dmCache[k] !== undefined) return dmCache[k];
  try {
    const r = await fetch('https://api.datamuse.com/words?sp=' + encodeURIComponent(k) + '&md=pf&max=1');
    const j = await r.json();
    dmCache[k] = (j && j[0]) || null;
  } catch (e) { dmCache[k] = null; }
  return dmCache[k];
};
const posOk = async (wd, pos) => {
  const tag = DMPOS[pos];
  if (!tag) return false;
  const info = await dmInfo(String(wd).split(/\s+/)[0].replace(/[^a-zA-Z'-]/g, ''));
  return !!(info && (info.tags || []).includes(tag));
};

const CORE = ['load', 'significant', 'challenge', 'benefit', 'reduce'];
const EXTRA = ['quick', 'slow', 'empty', 'carefully', 'quickly', 'hardly', 'give up', 'turn down', 'find out', 'look after', 'put up', 'increase'];
const JUNK = ['wad', 'fodder', 'cumwad', 'carrus', 'charrus', 'fother', 'consignment', 'gainsay', 'kiss'];
const NEVER_SYN = [
  { w: 'significant', pos: null, words: ['insignificant', 'unimportant', 'meaning', 'chief', 'principal', 'paramount'] },
  { w: 'benefit', pos: 'noun', words: ['serve', 'assist', 'great', 'virtue', 'merit'] },
  { w: 'load', pos: 'verb', words: ['cargo', 'freight', 'wad', 'fodder', 'refill', 'replenish', 'top up'] }
];
const NEVER_ANT = [
  { w: 'reduce', pos: null, words: ['oxidize', 'oxidise'] },
  { w: 'significant', pos: null, words: ['meaning'] }
];
const OK_MULTIWORD = new Set(['fill up', 'top up', 'load up']);

let fails = 0;
const fail = m => { fails++; console.log('  \u2717 ' + m); };
const ok = m => console.log('  \u2713 ' + m);
const lwr = x => String(x || '').toLowerCase();

let emptySyn = 0, emptyAnt = 0, totSyn = 0, totAnt = 0, extraSenses = 0;
const allSenses = {};

const checkWord = async (w, core) => {
  let res = null;
  try { res = await ctx.longmanFetch(w); } catch (e) { fail(w + ': longmanFetch failed: ' + e.message); return; }
  const list = res.list;
  if (!list.length) {
    if (core) fail(w + ': no senses');
    else console.log('  ~ ' + w + ': no senses returned by source (skipped)');
    return;
  }
  allSenses[w] = list;
  extraSenses += list.length;
  await ctx.enrichSynAnt(w, list);
  const junkHit = list.flatMap(s => [...s.syn, ...s.ant]).filter(x => JUNK.includes(lwr(x)));
  if (junkHit.length) fail(w + ': junk present: ' + junkHit.join(', ')); else if (core) ok(w + ': no junk');
  const multiBad = list.flatMap(s => s.syn).filter(x => {
    const ws = lwr(x).split(/\s+/);
    return ws.length > 1 && !OK_MULTIWORD.has(lwr(x)) && !/^(up|down|out|off|in|on|away|around|over|back)$/.test(ws[ws.length - 1]);
  });
  if (multiBad.length) fail(w + ': non-particle multi-word synonym present: ' + multiBad.join(', ')); else if (core) ok(w + ': multi-word rule holds');
  const both = list.filter(s => s.syn.some(x => s.ant.some(y => lwr(y) === lwr(x))));
  if (both.length) fail(w + ': syn/ant overlap within a sense: ' + JSON.stringify(both.map(s => [s.syn, s.ant]))); else if (core) ok(w + ': syn/ant disjoint per sense');
  const antAll = new Set(list.flatMap(s => s.ant.map(lwr)));
  const cross = list.filter(s => s.syn.some(x => antAll.has(lwr(x))));
  if (cross.length) fail(w + ': antonym of the word leaked into a synonym list'); else if (core) ok(w + ': no antonym in any synonym list');
  let posBad = [];
  for (const s of list) for (const a of s.ant) if (!(await posOk(a, s.pos))) posBad.push(s.pos + ':' + a);
  if (posBad.length) fail(w + ': antonym POS violation: ' + posBad.join(', ')); else if (core) ok(w + ': all antonyms POS-matched');
  const capBad = list.filter(s => s.syn.length > 3);
  if (capBad.length) fail(w + ': synonym cap exceeded: ' + JSON.stringify(capBad.map(s => s.syn))); else if (core) ok(w + ': cap 3 respected');
  list.forEach(s => { totSyn++; totAnt++; if (!s.syn.length) emptySyn++; if (!s.ant.length) emptyAnt++; });
};

console.log('== core headwords ==');
for (const w of CORE) { console.log('\n-- ' + w + ' --'); await checkWord(w, true); }

console.log('\n== extra headwords (adjectives, adverbs, phrasal verbs) ==');
for (const w of EXTRA) { await checkWord(w, false); }
console.log('extra senses checked: ' + extraSenses);

for (const n of NEVER_SYN) {
  const list = allSenses[n.w] || [];
  const hit = list.filter(s => (!n.pos || s.pos === n.pos) && s.syn.some(x => n.words.includes(lwr(x))));
  if (hit.length) fail(n.w + ' (' + (n.pos || 'any') + '): MUST-REJECT synonym present: ' + JSON.stringify(hit.map(s => s.syn)));
  else ok(n.w + ' (' + (n.pos || 'any') + '): MUST-REJECT absent [' + n.words.join(', ') + ']');
}
for (const n of NEVER_ANT) {
  const list = allSenses[n.w] || [];
  const hit = list.filter(s => (!n.pos || s.pos === n.pos) && s.ant.some(x => n.words.includes(lwr(x))));
  if (hit.length) fail(n.w + ': MUST-REJECT antonym present: ' + JSON.stringify(hit.map(s => s.ant)));
  else ok(n.w + ': MUST-REJECT absent [' + n.words.join(', ') + ']');
}

console.log('\n== synthetic: identical-list clearing ==');
{
  const stale = [
    { pos: 'noun', d: 'sense one', e: '', syn: ['wad'], ant: ['fodder'], prep: [] },
    { pos: 'noun', d: 'sense two', e: '', syn: ['wad'], ant: ['fodder'], prep: [] }
  ];
  await ctx.enrichSynAnt('zzzfake', stale);
  const survived = stale.some(s => s.syn.includes('wad') || s.ant.includes('fodder'));
  const identical = stale.length >= 2 && stale[0].syn.length && JSON.stringify(stale[0].syn) === JSON.stringify(stale[1].syn);
  if (survived) fail('stale junk survived enrichment');
  else if (identical) fail('identical stale synonym list survived across senses');
  else ok('stale identical lists cleared; no source \u2192 empty (not refilled to a cap)');
}

console.log('\nEMPTY LISTS (live): syn ' + emptySyn + '/' + totSyn + ', ant ' + emptyAnt + '/' + totAnt);
console.log(fails ? 'GOLD TEST FAILED: ' + fails + ' failure(s)' : 'GOLD TEST PASSED');
process.exit(fails ? 1 : 0);
