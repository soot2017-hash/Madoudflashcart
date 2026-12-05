import { lookupWordNetSynAnt } from './wordnetLookup.mjs';
import { rankAcademicTerms } from './academicRanker.mjs';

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

function isPhrasalVerb(word = '') {
  const clean = String(word || '').trim().toLowerCase();
  return clean.includes(' ') || clean.includes('_');
}

function buildIeltsAcademicPrompt(word, sense = {}, { needSyn = true, needAnt = true, strictJsonReminder = false } = {}) {
  const cleanWord = String(word || '').replace(/_/g, ' ').trim();
  const pos = sense?.pos || sense?.partOfSpeech || '';
  const def = sense?.definition || sense?.def || '';
  const example = sense?.example || sense?.examples?.[0] || '';
  const phrasal = isPhrasalVerb(cleanWord);

  const outputSpec = [];
  if (needSyn) {
    outputSpec.push('"syn": string[] (up to 4 formal academic IELTS synonyms matching the exact sense & POS)');
  }
  if (needAnt) {
    outputSpec.push('"ant": string[] (up to 4 formal academic IELTS antonyms matching the exact sense & POS, or [] if no natural opposite exists)');
  }

  return [
    'You are an IELTS Academic lexicographer (Band 7-9).',
    `Target expression: "${cleanWord}"`,
    pos ? `Part of speech: ${pos}` : null,
    def ? `Target sense definition: ${def}` : null,
    example ? `Context example: ${example}` : null,
    '',
    'Core Objective:',
    'Produce precise, formal academic English synonyms and/or antonyms that fit ONLY the target sense definition and part of speech above.',
    '',
    'Rules:',
    '1. Sense & POS lock: Every item in "syn" and "ant" must match the exact meaning in "Target sense definition" and the exact grammatical role ("Part of speech"). Ignore unrelated senses of the word or phrase.',
    phrasal
      ? '2. Phrasal verb rule: Because the target is a multi-word or phrasal expression, provide formal/academic single words or formal multi-word equivalents that convey the exact register and meaning of THIS sense in IELTS Writing/Reading (e.g., for rejecting a proposal/offer, formal synonyms like "decline" or "reject" and antonyms like "accept" or "approve").'
      : '2. Academic register rule: Prefer formal, precise IELTS Academic vocabulary over basic everyday words.',
    '3. Antonym quality: Prefer true semantic/academic opposites for this exact sense. Avoid trivial prefix-only forms (un-, non-, in-, dis-) when a stronger academic antonym fits better. If this sense has no natural opposite, return [].',
    '4. Clean output: Do not repeat the target expression itself, and do not include explanations or extra text.',
    `5. Format: Return ONLY raw valid JSON with keys: ${outputSpec.join(', ')}.`,
    strictJsonReminder
      ? 'CRITICAL RETRY NOTICE: Your previous response was not valid JSON. Output ONLY raw valid JSON without markdown fences or commentary.'
      : null,
  ]
    .filter(Boolean)
    .join('\n');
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
    awlSet = null,
    minScore = null,
    maxItems = 3,
    onError = null
  } = options;
  if (!Array.isArray(senses) || !senses.length) return senses;
  const tasks = senses.map((sense, idx) => async () => {
    let syn = normalizeList(sense.syn, word);
    let ant = normalizeList(sense.ant, word);
    const normSense = {
      pos: sense.pos || sense.partOfSpeech || '',
      definition: sense.definition || sense.def || sense.d || '',
      example: sense.example || (Array.isArray(sense.examples) && sense.examples[0]) || sense.e || '',
    };
    const NON_OPPOSABLE_POS = new Set(['conj', 'conjunction', 'prep', 'preposition', 'det', 'pron', 'interj']);
    const opposable = !NON_OPPOSABLE_POS.has(String(normSense.pos).toLowerCase());
    if (useWordNet) {
      try {
        const wn = await lookupWordNetSynAnt(word, normSense);
        syn = mergeUnique(syn, wn?.syn, word);
        ant = mergeUnique(ant, wn?.ant, word);
      } catch (err) {
        if (typeof onError === 'function') onError({ word, senseIndex: idx, stage: 'wordnet', sense, error: err });
      }
    }
    const needSyn = syn.length < minSyn;
    const needAnt = ant.length < minAnt;
    if (opposable && (needSyn || needAnt) && typeof callLlmJson === 'function') {
      try {
        const parsed = await callLlmWithRetry(
          (strictReminder) => buildIeltsAcademicPrompt(word, normSense, { needSyn, needAnt, strictJsonReminder }),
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
    sense.syn = rankAcademicTerms(syn, { awlSet, minScore, maxItems });
    sense.ant = rankAcademicTerms(ant, { awlSet, minScore, maxItems });
  });
  await runWithConcurrency(tasks, concurrency);
  return senses;
}
