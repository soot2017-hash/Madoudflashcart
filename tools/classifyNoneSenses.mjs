import { readFile } from 'node:fs/promises';

const NON_OPPOSABLE_POS = new Set(['conj', 'conjunction', 'prep', 'preposition', 'det', 'pron', 'interj']);

function contentTokenCount(text = '') {
  return String(text)
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, ' ')
    .split(/\s+/)
    .filter((t) => t.length > 2).length;
}

function classifySense(word, entry, field /* 'syn' | 'ant' */) {
  const posRaw = String(entry.pos || '').trim().toLowerCase();
  const defRaw = String(entry.definition || '').trim();
  const tokenCount = contentTokenCount(defRaw);
  const meta = entry.sourceMeta || {};

  const hasExtractionIssue = !posRaw || !defRaw || tokenCount < 3;
  if (hasExtractionIssue) {
    return {
      bucket: 'sense_extraction_issue',
      reason: !posRaw
        ? 'missing_pos'
        : !defRaw
          ? 'missing_definition'
          : 'too_short_definition',
      word,
      senseIndex: entry.senseIndex,
      pos: entry.pos,
      definition: entry.definition,
    };
  }

  if (field === 'ant' && NON_OPPOSABLE_POS.has(posRaw)) {
    return {
      bucket: 'naturally_no_antonym',
      reason: `non_opposable_pos:${posRaw}`,
      word,
      senseIndex: entry.senseIndex,
      pos: entry.pos,
      definition: entry.definition,
    };
  }

  return {
    bucket: field === 'ant' ? 'check_ant_or_unopposable' : 'check_syn_or_filter',
    reason: field === 'ant' ? 'valid_sense_no_ant_found' : 'valid_sense_no_syn_found',
    word,
    senseIndex: entry.senseIndex,
    pos: entry.pos,
    definition: entry.definition,
    sourceMeta: meta,
  };
}

export async function analyzeNoneSenses(jsonPath) {
  const raw = JSON.parse(await readFile(jsonPath, 'utf8'));
  const sensesByWord = raw.sensesByWord || {};

  const buckets = {
    sense_extraction_issue: [],
    naturally_no_antonym: [],
    check_ant_or_unopposable: [],
    check_syn_or_filter: [],
  };

  for (const [word, list] of Object.entries(sensesByWord)) {
    if (!Array.isArray(list)) continue;
    for (const entry of list) {
      const synNone = entry.sourceMeta?.synSource === 'none' || !entry.syn?.length;
      const antNone = entry.sourceMeta?.antSource === 'none' || !entry.ant?.length;

      if (synNone) {
        const item = classifySense(word, entry, 'syn');
        buckets[item.bucket].push(item);
      }
      if (antNone) {
        const item = classifySense(word, entry, 'ant');
        buckets[item.bucket].push(item);
      }
    }
  }

  return buckets;
}

if (process.argv[1]?.endsWith('classifyNoneSenses.mjs')) {
  const fileArg = process.argv[2] || './report50-output.json';
  const res = await analyzeNoneSenses(fileArg);

  for (const [name, items] of Object.entries(res)) {
    console.log(`${name}: ${items.length}`);
    for (const sample of items.slice(0, 5)) {
      console.log(`  - ${sample.word}#${sample.senseIndex} (${sample.pos || 'no-pos'}): ${sample.reason} | "${(sample.definition || '').slice(0, 70)}"`);
    }
  }
}
