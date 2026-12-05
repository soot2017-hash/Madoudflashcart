import { lookupWordNetSynAnt } from './wordnetLookup.mjs';

function normalizeList(arr, targetWord) {
  if (!Array.isArray(arr)) return [];
  const base = String(targetWord || '').trim().toLowerCase();
  const seen = new Set();
  const out = [];
  for (const item of arr) {
    const val = String(item || '').replace(/_/g, ' ').trim();
    if (!val) continue;
    const key = val.toLowerCase();
    if (key === base || seen.has(key)) continue;
    seen.add(key);
    out.push(val);
  }
  return out;
}

function mergeUnique(baseList, extraList, targetWord) {
  return normalizeList([...(baseList || []), ...(extraList || [])], targetWord);
}

function extractJson(raw) {
  if (raw && typeof raw === 'object') return raw;
  if (typeof raw !== 'string') throw new Error('Empty or non-string LLM response');
  const trimmed = raw.trim();
  const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
  const candidate = fenced ? fenced[1].trim() : trimmed;
  const parsed = JSON.parse(candidate);
  if (!parsed || typeof parsed !== 'object') throw new Error('Parsed JSON is not an object');
  return parsed;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function buildIeltsPrompt(word, sense, { needSyn, needAnt, strictJsonReminder = false }) {
  const def = sense?.definition || sense?.def || '';
  const pos = sense?.pos || sense?.partOfSpeech || '';
  const example = sense?.example || sense?.examples?.[0] || '';
  const requestedKeys = [];
  if (needSyn) requestedKeys.push('"syn" (array of up to 5 academic IELTS synonyms)');
  if (needAnt) requestedKeys.push('"ant" (array of up to 5 academic IELTS antonyms, or [] if none fits naturally)');
  return [
    'You are an IELTS Academic vocabulary specialist (Band 7-9).',
    `Target word/phrase: "${word}"`,
    pos ? `Part of speech: ${pos}` : null,
    def ? `Sense definition: ${def}` : null,
    example ? `Context example: ${example}` : null,
    '',
    `Task: Provide formal, academic English for THIS exact sense and part of speech: ${requestedKeys.join(' and ')}.`,
    'Rules:',
    '- Prefer precise academic words/phrases over basic everyday vocabulary.',
    '- For phrasal verbs or simple words, include formal academic equivalents when natural.',
    '- Avoid simple prefix-only antonyms (un-, non-, in-, dis-) when a stronger academic antonym exists.',
    '- Return ONLY valid JSON with the requested keys. No markdown.',
    strictJsonReminder
      ? 'CRITICAL: Previous output was invalid JSON. Return ONLY raw valid JSON with no extra text.'
      : null
  ].filter(Boolean).join('\n');
}

async function callLlmWithRetry(promptBuilder, callLlmJson, maxRetries = 2, baseDelayMs = 400) {
  let lastError;
  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const strictReminder = attempt > 0;
    try {
      const prompt = promptBuilder(strictReminder);
      const raw = await callLlmJson(prompt);
      const parsed = extractJson(raw);
      if (parsed.syn !== undefined && !Array.isArray(parsed.syn)) throw new Error('"syn" must be an array');
      if (parsed.ant !== undefined && !Array.isArray(parsed.ant)) throw new Error('"ant" must be an array');
      return parsed;
    } catch (err) {
      lastError = err;
      if (attempt < maxRetries) await sleep(baseDelayMs * (attempt + 1));
    }
  }
  throw lastError;
}

async function runWithConcurrency(tasks, concurrency = 2) {
  const limit = Math.max(1, concurrency);
  let index = 0;
  async function worker() {
    while (index < tasks.length) {
      const currentIndex = index++;
      await tasks[currentIndex]();
    }
  }
  const workers = Array.from({ length: Math.min(limit, tasks.length) }, () => worker());
  await Promise.all(workers);
}

export async function enrichSynAnt(word, senses, callLlmJson, options = {}) {
  const {
    concurrency = 2,
    maxRetries = 2,
    baseDelayMs = 400,
    minSyn = 1,
    minAnt = 1,
    useWordNet = true,
    onError = null
  } = options;
  if (!Array.isArray(senses) || !senses.length) return senses;
  const tasks = senses.map((sense, idx) => async () => {
    let syn = normalizeList(sense.syn, word);
    let ant = normalizeList(sense.ant, word);
    if (useWordNet) {
      try {
        const wn = await lookupWordNetSynAnt(word, sense);
        syn = mergeUnique(syn, wn?.syn, word);
        ant = mergeUnique(ant, wn?.ant, word);
      } catch (err) {
        if (typeof onError === 'function') onError({ word, senseIndex: idx, stage: 'wordnet', sense, error: err });
      }
    }
    const needSyn = syn.length < minSyn;
    const needAnt = ant.length < minAnt;
    if ((needSyn || needAnt) && typeof callLlmJson === 'function') {
      try {
        const parsed = await callLlmWithRetry(
          (strictReminder) => buildIeltsPrompt(word, sense, { needSyn, needAnt, strictJsonReminder }),
          callLlmJson,
          maxRetries,
          baseDelayMs
        );
        if (needSyn) syn = mergeUnique(syn, parsed.syn, word);
        if (needAnt) ant = mergeUnique(ant, parsed.ant, word);
      } catch (err) {
        if (typeof onError === 'function') onError({ word, senseIndex: idx, stage: 'llm', sense, error: err });
      }
    }
    sense.syn = syn;
    sense.ant = ant;
  });
  await runWithConcurrency(tasks, concurrency);
  return senses;
}
