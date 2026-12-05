const ACADEMIC_SUFFIX_RE =
  /(tion|sion|ment|ity|ty|ness|ance|ence|ive|ous|ious|al|ial|ic|ical|ize|ise|ate|ify|ary|ory|ent|ant|ism|ist)$/i;

const SIMPLE_PREFIX_ANT_RE = /^(un|in|im|ir|il|non|dis)[a-z]{3,}$/i;

const EVERYDAY_BASIC_WORDS = new Set([
  'big', 'small', 'good', 'bad', 'get', 'got', 'make', 'do', 'put', 'set',
  'take', 'give', 'go', 'come', 'say', 'tell', 'show', 'help', 'start', 'stop',
  'end', 'hard', 'easy', 'fast', 'slow', 'old', 'new', 'high', 'low', 'many',
  'much', 'more', 'less', 'true', 'false', 'right', 'wrong', 'sure', 'clear'
]);

export function scoreAcademicTerm(term, awlSet = null) {
  const clean = String(term || '').trim().toLowerCase();
  if (!clean) return -100;

  let score = 0;

  if (awlSet && awlSet.has(clean)) {
    score += 12;
  }

  if (ACADEMIC_SUFFIX_RE.test(clean)) {
    score += 5;
  }

  const alphaOnly = clean.replace(/[^a-z]/g, '');
  if (alphaOnly.length >= 9) score += 4;
  else if (alphaOnly.length >= 7) score += 2;
  else if (alphaOnly.length <= 3 && !clean.includes(' ')) score -= 3;

  if (EVERYDAY_BASIC_WORDS.has(clean)) {
    score -= 5;
  }
  if (SIMPLE_PREFIX_ANT_RE.test(clean)) {
    score -= 2;
  }

  return score;
}

export function rankAcademicTerms(terms, opts = {}) {
  const {
    awlSet = null,
    minScore = null,
    maxItems = 6
  } = opts;

  if (!Array.isArray(terms) || !terms.length) return [];

  const scored = terms.map((term, idx) => ({
    term,
    score: scoreAcademicTerm(term, awlSet),
    idx
  }));

  const filtered =
    typeof minScore === 'number'
      ? scored.filter((item) => item.score >= minScore)
      : scored;

  const pool = filtered.length ? filtered : scored;

  pool.sort((a, b) => {
    if (b.score !== a.score) return b.score - a.score;
    return a.idx - b.idx;
  });

  return pool.slice(0, maxItems).map((x) => x.term);
}
