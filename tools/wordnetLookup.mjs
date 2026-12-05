import natural from 'natural';
import wordnetDb from 'wordnet-db';

const wordnet = new natural.WordNet(wordnetDb.path);

function lookupAsync(query) {
  return new Promise((resolve, reject) => {
    wordnet.lookup(query, (results) => {
      if (Array.isArray(results)) resolve(results);
      else reject(new Error(`WordNet lookup failed for "${query}"`));
    });
  });
}

function getSynsetLemmasAsync(synsetOffset, pos) {
  return new Promise((resolve) => {
    if (!synsetOffset || !pos || typeof wordnet.get !== 'function') return resolve([]);
    wordnet.get(synsetOffset, pos, (synset) => resolve((synset && Array.isArray(synset.synonyms)) ? synset.synonyms : []));
  });
}

async function getSynsetAntonymsAsync(synsetOffset, pos) {
  return new Promise((resolve) => {
    if (!synsetOffset || !pos || typeof wordnet.get !== 'function') return resolve([]);
    wordnet.get(synsetOffset, pos, async (synset) => {
      const antonyms = [];
      if (synset && Array.isArray(synset.ptrs)) {
        for (const ptr of synset.ptrs) {
          if (ptr.pointerSymbol !== '!') continue;
          if (Array.isArray(ptr.synonyms) && ptr.synonyms.length) antonyms.push(...ptr.synonyms);
          else if (ptr.synsetOffset) antonyms.push(...(await getSynsetLemmasAsync(ptr.synsetOffset, ptr.pos || ptr.posType || synset.pos)));
        }
      }
      resolve(antonyms);
    });
  });
}

function normalizePos(pos = '') {
  const p = String(pos).toLowerCase().trim();
  if (p.startsWith('n') || p === 'noun') return 'n';
  if (p.startsWith('v') || p === 'verb') return 'v';
  if (p.startsWith('adj') || p === 'a' || p === 's') return 'a';
  if (p.startsWith('adv') || p === 'r') return 'r';
  return '';
}

function tokenize(text = '') {
  return new Set(String(text).toLowerCase().replace(/[^a-z0-9\s-]/g, ' ').split(/\s+/).filter((t) => t.length > 2));
}

function scoreSynsetMatch(result, sense) {
  let score = 0;
  const targetPos = normalizePos(sense?.pos || sense?.partOfSpeech || '');
  if (targetPos && result.pos === targetPos) score += 3;
  const senseDef = sense?.definition || sense?.def || '';
  if (senseDef && result.gloss) {
    const defTokens = tokenize(senseDef);
    const glossTokens = tokenize(result.gloss);
    let overlap = 0;
    for (const tok of defTokens) if (glossTokens.has(tok)) overlap++;
    score += overlap;
  }
  return score;
}

function cleanTerms(items, targetWord) {
  const base = String(targetWord).trim().toLowerCase();
  const seen = new Set();
  const out = [];
  for (const raw of items || []) {
    const term = String(raw || '').replace(/_/g, ' ').trim();
    if (!term) continue;
    const key = term.toLowerCase();
    if (key === base || seen.has(key)) continue;
    seen.add(key);
    out.push(term);
  }
  return out;
}

export async function lookupWordNetSynAnt(word, sense = {}) {
  const normalizedWord = String(word || '').trim().toLowerCase().replace(/\s+/g, '_');
  if (!normalizedWord) return { syn: [], ant: [] };
  const results = await lookupAsync(normalizedWord);
  if (!results.length) return { syn: [], ant: [] };
  const ranked = [...results].sort((a, b) => scoreSynsetMatch(b, sense) - scoreSynsetMatch(a, sense));
  const best = ranked[0];
  const syn = cleanTerms(best.synonyms, word);
  let rawAnts = await getSynsetAntonymsAsync(best.synsetOffset, best.pos);
  if (!rawAnts.length) {
    for (const candidate of ranked.slice(1, 4)) {
      const extra = await getSynsetAntonymsAsync(candidate.synsetOffset, candidate.pos);
      if (extra.length) { rawAnts = extra; break; }
    }
  }
  const ant = cleanTerms(rawAnts, word);
  return { syn, ant, matchedGloss: best.gloss || '' };
}
