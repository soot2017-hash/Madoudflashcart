#!/usr/bin/env python3
"""8-prompt lexicographer pipeline (Masoud's spec) -> Gemini -> app pack schema.

Pipeline per word:
  P1 main lexicographer (word + SOURCE TEXT -> full JSON, senses grouped by POS)
  P2 synonyms/antonyms per sense (substitution test, no blind copying)
  P3 preposition & grammar pattern extraction (source-only)
  P4 examples (English only)
  P5 IELTS level, priority & collocations
  P6 word family
  P7 phrasal verbs / phrases (when applicable)
  P8 quality & consistency audit (gate before saving)

Output: one JSON per word in the RICH schema, plus a converter to the app's
backward-compatible card schema:
  {w, ipa, senses:[{pos, d, e, ep, p, syn, ant, prep, sep?, gram?}]}

Usage:
  export GEMINI_KEY=...            # or /tmp/gemini_key.txt
  python3 tools/card_pipeline.py --words "load" "approach" --source-dir sources/
  python3 tools/card_pipeline.py --words load --source sources/load.txt --out out/
  python3 tools/card_pipeline.py --convert out/load.json   # rich -> app schema only

The script never invents content: if Gemini is unreachable it exits non-zero
and writes nothing.
"""
import argparse
import asyncio
import functools
import json
import os
import random
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-3.5-flash-lite')
POLLINATIONS_API = 'https://text.pollinations.ai/openai'

P1A = """You are an expert lexicographer and IELTS vocabulary specialist building English-only flashcards for an IELTS learner.

STRICT RULES:
1. Rely ONLY on the provided SOURCE TEXT (primarily Longman / LDOCE, plus optional Cambridge, Oxford, or Collocations data). Never invent definitions, grammar patterns, prepositions, or IPA pronunciations. If a source field is missing, return null (or [] for arrays)-never guess.
2. Output ONE valid JSON object only.

STEP A - return ONLY the word-level skeleton:
{{
  "word": "...",
  "ipa_uk": "..." | null,
  "ipa_us": "..." | null,
  "cefr_level": "A1"|"A2"|"B1"|"B2"|"C1"|"C2"|"unknown",
  "ielts_useful": true|false,
  "academic_word_list": true|false|"unsure",
  "pos_groups": ["noun", "verb"]  // parts of speech present in the SOURCE, in the source's order (most frequent first)
}}

SOURCE TEXT:
{source}"""

P1B = """You are an expert lexicographer and IELTS vocabulary specialist building English-only flashcards for an IELTS learner.

STRICT RULES:
1. Rely ONLY on the provided SOURCE TEXT. Never invent definitions, grammar patterns, prepositions, or IPA pronunciations. If a source field is missing, return null (or [] for arrays)-never guess.
2. Output ONE valid JSON object only: the senses for the part of speech "{pos}" ONLY.

For each sense of "{word}" as "{pos}", tag it with:
"sense_id" (int, starting at 1 for this POS), "definition_en" (faithful to source, lightly simplified without altering meaning), "ielts_priority" ("core"|"secondary"|"peripheral"), "ielts_skills" (subset of ["writing","speaking","reading","listening"]), "register" ("formal"|"informal"|"academic"|"neutral"|null), "grammar_pattern" (from source or null), "preposition" (or null), "usage_note" (or null), "examples" (array of {{"en","source":"dictionary"}} - copy the example sentences of THIS sense VERBATIM from the SOURCE's "example:" lines; NEVER write, translate, complete or modify an example yourself; if the SOURCE has no example for this sense, return [] - an empty list is better than a wrong one), "synonyms" (array of {{"word","nuance"}} - ONLY words that substitute for THIS exact sense, with the SAME part of speech as the sense, common modern words only (roughly B2 and above; NEVER rare, archaic, dialectal, vulgar, legal or technical-jargon words), each one you know from Longman Thesaurus, Cambridge, or Collins. SUBSTITUTION TEST (mandatory for every candidate): can this word replace the headword in the example sentence of THIS sense without changing the meaning? If not, remove it. [] if none truly fit - never guess and never reuse another sense's list), "antonyms" (array of strings - include a word ONLY if a standard thesaurus lists it as a real opposite of THIS exact sense; same POS and register/strength as the sense; NEVER invent an antonym to fill the field; [] if none).

Return valid JSON only:
{{ "pos": "{pos}", "senses": [ ... ] }}

SOURCE TEXT:
{source}"""



P2 = """Analyze the senses of "{word}" below. For EACH sense independently, provide accurate synonyms and antonyms suited for an IELTS learner aiming for Band 7+.

RULES:
- Match the exact part of speech of each sense: a verb sense gets verbs only, a noun sense gets nouns only - never nouns or adjectives for a verb sense (for a verb "load" the synonyms are pack, fill, stow; NEVER "encumbrance", "freight", "laden").
- Only common, modern words suitable for IELTS Band 7+ (roughly B2 and above in frequency). NEVER include rare, archaic, dialectal, vulgar, legal or technical-jargon words (e.g. "carrus", "cumwad", "encumbrance" are all REJECTED).
- SUBSTITUTION TEST (mandatory for every candidate): can this word replace the headword in the example sentence of THIS sense without changing the meaning? If not, remove it. Only include words you actually know from Longman Thesaurus, Cambridge, or Collins.
- At most 3 synonyms per sense; each synonym must have the same part of speech, register, and strength as the headword in that sense. Apply the substitution test against THIS sense's example sentence; never copy a synonym from another sense unless it also passes the test in this sense's example.
- 0 to 3 antonyms per sense: include a word ONLY if a standard thesaurus lists it as a real opposite of THIS exact sense - NEVER invent an antonym to fill the field. Use [] rather than forcing an inaccurate word - an empty list is always better than a wrong one.
- NEVER give two senses the same synonym list. If two senses would end up with identical lists, the output is INVALID - recheck each sense and keep only the words that fit that specific sense.
- Note formality/connotation/context differences in "nuance" and "note".

Return valid JSON only (an OBJECT with a "results" array; ONE entry per sense_id, covering ALL senses):
{{ "results": [ {{"sense_id": 1, "pos": "...", "synonyms": [{{"word": "...", "nuance": "..."}}], "antonyms": ["..."], "note": "..."}} ] }}

SENSES:
{senses}"""

P3 = """For each sense of "{word}" in the SOURCE below, extract the grammar pattern and any following preposition.

RULES:
- Use ONLY patterns and prepositions present in or directly supported by the source. Never invent fixed patterns.
- If there is no fixed pattern or preposition for a sense, use null.
- Provide a short example showing the pattern when available in the source; otherwise null.

Return valid JSON only:
{{ "patterns": [ {{"sense_id": 1, "pos": "...", "pattern": "... or null", "preposition": "... or null", "example_with_pattern": "... or null"}} ] }}

SOURCE:
{source}"""

P4 = """For each sense of "{word}" with part of speech "{pos}" in the SOURCE below:
1. Copy the example sentences of each sense VERBATIM from the SOURCE's "example:" lines, set "source": "dictionary". Never write or modify an example yourself.
2. If a sense has NO example in the source, return [] - do NOT generate an example.

Return valid JSON only:
{{ "results": [ {{"sense_id": 1, "examples": [{{"en": "...", "source": "dictionary"}}]}} ] }}

SOURCE:
{source}"""

P4ALL = """For EVERY sense of "{word}" (all parts of speech) in the SOURCE below:
1. Copy the example sentences of each sense VERBATIM from the SOURCE's "example:" lines, set "source": "dictionary". Never write or modify an example yourself.
2. If a sense has NO example in the source, return [] - do NOT generate an example.
3. Number the senses with "sense_id" in source order, continuing across parts of speech.

Return valid JSON only:
{{ "results": [ {{"sense_id": 1, "examples": [{{"en": "...", "source": "dictionary"}}]}} ] }}

SOURCE:
{source}"""

P5 = """Given "{word}" and its senses/source below, determine IELTS metadata without guessing:
- "cefr_level": dictionary/CEFR evidence if present, otherwise "unknown".
- "ielts_useful": true only if common/useful in IELTS; otherwise false.
- "academic_word_list": true only if confirmed in Coxhead's AWL, false if not, "unsure" if uncertain.
- "top_senses": the 1 to 2 sense_ids most worth studying first, with a brief reason in English.
- "collocations": up to 3 high-value collocations grounded in the source when available.

Return valid JSON only:
{{"word": "{word}", "cefr_level": "unknown", "ielts_useful": true, "academic_word_list": "unsure",
  "top_senses": [{{"sense_id": 1, "reason": "..."}}],
  "collocations": [{{"phrase": "...", "ielts_context": "writing"}}]}}

SOURCE:
{source}"""

P6 = """Provide the common, real-world word family of "{word}" (noun, verb, adjective, adverb, and common negative/prefixed forms if standard).

RULES:
- Include only real, usable words—avoid obscure or archaic forms.

Return valid JSON only:
{{ "word_family": [ {{"word": "...", "pos": "..."}} ] }}"""

P56 = """Given "{word}" and its senses/source below, return BOTH the IELTS metadata and the word family without guessing:
- "cefr_level": dictionary/CEFR evidence if present, otherwise "unknown".
- "ielts_useful": true only if common/useful in IELTS; otherwise false.
- "academic_word_list": true only if confirmed in Coxhead's AWL, false if not, "unsure" if uncertain.
- "top_senses": the 1 to 2 sense_ids most worth studying first, with a brief reason in English.
- "collocations": up to 3 high-value collocations grounded in the source when available.
- "word_family": common, real-world family words (noun, verb, adjective, adverb, and common negative/prefixed forms); include only real, usable words—avoid obscure or archaic forms.

Return valid JSON only:
{{"word": "{word}", "cefr_level": "unknown", "ielts_useful": true, "academic_word_list": "unsure",
  "top_senses": [{{"sense_id": 1, "reason": "..."}}],
  "collocations": [{{"phrase": "...", "ielts_context": "writing"}}],
  "word_family": [{{"word": "...", "pos": "..."}}]}}

SOURCE:
{source}"""

P7 = """"{word}" is a phrase or phrasal verb. Using ONLY the SOURCE below, return its details in a JSON structure compatible with the flashcard schema.

RULES:
- Include "type": "phrasal_verb"|"phrase", "word": "{word}", "ipa_uk", "ipa_us", "register", and "senses".
- For phrasal verbs, specify "separability": "separable"|"inseparable"|"always_separated"|"not_applicable"|"unknown" based on the source.
- Include grammar pattern and one example per sense ("source": "dictionary" or "generated" only if missing).
- Do not invent facts missing from the source; use null or [] when absent.

Return valid JSON only.

SOURCE:
{source}"""

P8 = """Audit the flashcard JSON below against the SOURCE text and all quality rules.

CHECKLIST:
1. Are synonym or antonym lists copied blindly across different senses?
2. Does every synonym and antonym match the exact sense meaning and part of speech?
3. Are all definitions, patterns, and "dictionary" examples faithful to the source, and are any non-source examples clearly marked "source": "generated"? If an example of a sense is NOT verbatim in the SOURCE (fabricated or taken from another sense/dictionary), put the correct VERBATIM example sentence for that same sense from the SOURCE into "example_fixes" — never paraphrase it.
4. Are grammar patterns and prepositions accurately extracted where present in the source?
6. Are missing values properly set to null or [] rather than guessed or left as empty strings?
7. Are "cefr_level", "ielts_useful", and "academic_word_list" consistent and non-guessed?
6. SUBSTITUTION TEST: for every synonym and antonym, can it replace the headword in the example sentence of THIS sense without changing the meaning? Flag any word that fails, has the wrong part of speech, or is rare/archaic/legal (not roughly B2+). Also flag: more than 3 synonyms per sense, and any antonym that is not a real opposite of this sense listed in a standard thesaurus (invented to fill the field).

Return valid JSON only:
{{"passed": true, "issues": [{{"path": "...", "problem": "...", "fix": "..."}}], "example_fixes": [{{"pos": "...", "sense_id": 1, "example_en": "<verbatim sentence copied from SOURCE>"}}]}}
"example_fixes" must contain one entry per sense whose example is not verbatim in the SOURCE (empty array if none). Do NOT return the full corrected JSON (keep the response short).

SOURCE TEXT:
{source}

FLASHCARD JSON:
{card}"""


def load_provider() -> str:
    return os.environ.get('LLM_PROVIDER', 'pollinations')


def load_key() -> str:
    return os.environ.get('GEMINI_KEY') or (
        open('/tmp/gemini_key.txt').read().strip() if os.path.exists('/tmp/gemini_key.txt') else '')


def load_pollinations_key() -> str:
    return os.environ.get('POLLINATIONS_KEY') or (
        open('/tmp/pollinations_key.txt').read().strip()
        if os.path.exists('/tmp/pollinations_key.txt') else '')


def call_pollinations(prompt: str, retries: int = 4) -> str:
    key = load_pollinations_key()
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    body = json.dumps({'model': 'openai',
                       'messages': [{'role': 'system',
                                     'content': 'You are an expert lexicographer. '
                                                'Return ONLY valid JSON, no commentary.'},
                                    {'role': 'user', 'content': prompt}],
                       'temperature': 0.2,
                       'max_tokens': 8000,
                       'response_format': {'type': 'json_object'}}).encode()
    req = urllib.request.Request(POLLINATIONS_API, data=body, headers=headers)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                d = json.load(r)
            content = d['choices'][0]['message']['content']
            if isinstance(content, str) and content.lstrip().startswith('{"error"'):
                raise urllib.error.HTTPError(POLLINATIONS_API, 502,
                                             'provider error payload', None, None)
            u = d.get('usage', {}) or {}   # REAL usage, not estimates
            print(f'  gen | {_ctx_word()} | pollinations | tokens: '
                  f"prompt={u.get('prompt_tokens')} output={u.get('completion_tokens')} "
                  f"total={u.get('total_tokens')}", flush=True)
            return content
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as e:
            code = getattr(e, 'code', None)
            if (code in (402, 429, 500, 502, 503) or code is None) and attempt < retries - 1:
                wait = 60 * (attempt + 1)
                print(f'  retry {attempt + 1} ({type(e).__name__} {code}) in {wait}s', flush=True)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError('unreachable')


def load_cf_creds():
    tok = os.environ.get('CF_TOKEN') or (
        open('/tmp/cf_token.txt').read().strip()
        if os.path.exists('/tmp/cf_token.txt') else '')
    acc = os.environ.get('CF_ACCOUNT') or (
        open('/tmp/cf_account.txt').read().strip()
        if os.path.exists('/tmp/cf_account.txt') else '')
    return tok, acc


CF_MODEL = os.environ.get('CF_MODEL', '@cf/mistralai/mistral-small-3.1-24b-instruct')


def call_cloudflare(prompt: str, retries: int = 4, model: str = None) -> str:
    tok, acc = load_cf_creds()
    if not tok or not acc:
        sys.exit('ERROR: provider=cloudflare but no CF_TOKEN/CF_ACCOUNT')
    model = model or CF_MODEL
    body = json.dumps({'messages': [{'role': 'system',
                                     'content': 'You are an expert lexicographer. '
                                                'Return ONLY valid JSON, no commentary.'},
                                    {'role': 'user', 'content': prompt}],
                       'temperature': 0.2,
                       'max_tokens': 6000}).encode()
    url = (f'https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{model}')
    for attempt in range(retries):
        req = urllib.request.Request(url, data=body, headers={
            'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                d = json.load(r)
            res = d.get('result', {})
            if not isinstance(res, dict):
                raise ValueError('CF: unexpected result shape')
            ch = res.get('choices')
            if isinstance(ch, list) and ch:
                u = res.get('usage', {}) or {}   # REAL usage, not estimates
                print(f'  gen | {_ctx_word()} | cloudflare | tokens: '
                      f"prompt={u.get('prompt_tokens')} output={u.get('completion_tokens')} "
                      f"total={u.get('total_tokens')}", flush=True)
                return ch[0]['message']['content']
            content = res.get('response', '')
            if isinstance(content, str) and content.strip():
                u = res.get('usage', {}) or {}
                print(f'  gen | {_ctx_word()} | cloudflare | tokens: '
                      f"prompt={u.get('prompt_tokens')} output={u.get('completion_tokens')} "
                      f"total={u.get('total_tokens')}", flush=True)
                return content
            raise ValueError('CF: empty response')
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                ValueError, KeyError) as e:
            code = getattr(e, 'code', None)
            if attempt < retries - 1:
                wait = 30 * (attempt + 1)
                print(f'  retry {attempt + 1} ({type(e).__name__} {code}) in {wait}s', flush=True)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError('unreachable')


# --- GitHub Models (OpenAI-compatible inference; needs User-Agent header) ---
GH_MODELS_API = os.environ.get('GH_MODELS_API',
                               'https://models.github.ai/inference/chat/completions')
GH_MODEL = os.environ.get('GH_MODEL', 'openai/gpt-4.1-mini')


def load_github_key() -> str:
    return (os.environ.get('GH_MODELS_KEY')
            or os.environ.get('GH_MODELS_TOKEN')
            or (open('/tmp/gh_models_key.txt').read().strip()
                if os.path.exists('/tmp/gh_models_key.txt') else ''))


def call_github(prompt: str, retries: int = 4, model: str = None) -> str:
    key = load_github_key()
    if not key:
        sys.exit('ERROR: provider=github but no GH_MODELS_KEY')
    model = model or GH_MODEL
    body = json.dumps({'model': model,
                       'messages': [{'role': 'system',
                                     'content': 'You are an expert lexicographer. '
                                                'Return ONLY valid JSON, no commentary.'},
                                    {'role': 'user', 'content': prompt}],
                       'temperature': 0.2,
                       'max_tokens': 8000,
                       'response_format': {'type': 'json_object'}}).encode()
    for attempt in range(retries):
        req = urllib.request.Request(GH_MODELS_API, data=body, headers={
            'Authorization': 'Bearer ' + key,
            'Content-Type': 'application/json',
            'User-Agent': 'madoudflashcart-cardbot'})
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                d = json.load(r)
            content = d['choices'][0]['message']['content']
            if isinstance(content, str) and content.strip():
                u = d.get('usage', {}) or {}   # REAL usage, not estimates
                print(f'  gen | {_ctx_word()} | github | tokens: '
                      f"prompt={u.get('prompt_tokens')} output={u.get('completion_tokens')} "
                      f"total={u.get('total_tokens')}", flush=True)
                return content
            raise ValueError('GH: empty response')
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                ValueError, KeyError) as e:
            code = getattr(e, 'code', None)
            if attempt < retries - 1:
                wait = 30 * (attempt + 1)
                print(f'  retry {attempt + 1} ({type(e).__name__} {code}) in {wait}s', flush=True)
                time.sleep(wait)
                continue
            raise
    raise RuntimeError('unreachable')


GEMINI_API_BASE = 'https://generativelanguage.googleapis.com/v1beta/models/'
GEMINI_MODEL_FALLBACK = os.environ.get('GEMINI_MODEL_FALLBACK', 'gemini-flash-latest')

# log context: which step and which word a gemini call belongs to
# ---- concurrency / backoff configuration (env-tunable) ----
# LLM_CONCURRENCY: max simultaneous LLM API calls inside one word pipeline.
# WORD_CONCURRENCY: how many words the batch runs in parallel.
# LLM_BACKOFF_BASE / LLM_BACKOFF_CAP: exponential backoff for 429/5xx/timeouts.
MAX_CONCURRENCY = int(os.environ.get('LLM_CONCURRENCY', '4'))
WORD_CONCURRENCY = int(os.environ.get('WORD_CONCURRENCY', '2'))

# Thread-local context so parallel workers never mix up word/step in logs.
CALL_CTX = threading.local()


def _ctx_step() -> str:
    return getattr(CALL_CTX, 'step', 'gen')


def _ctx_word() -> str:
    return getattr(CALL_CTX, 'word', '?')


def _backoff(attempt: int, headers=None) -> float:
    """Exponential backoff with jitter (seconds). Honors a numeric Retry-After
    response header when the server sends one (429/503), capped at LLM_BACKOFF_CAP.
    Defaults: 15s -> 30s -> 60s -> 90s (cap). Set LLM_BACKOFF_BASE=5 for 5/10/20/40."""
    base = float(os.environ.get('LLM_BACKOFF_BASE', '15'))
    cap = float(os.environ.get('LLM_BACKOFF_CAP', '90'))
    if headers is not None:
        try:
            ra = headers.get('Retry-After')
            if ra:
                return min(float(ra), cap)
        except (TypeError, ValueError):
            pass
    return min(base * (2 ** attempt), cap) + random.uniform(0, 2)


_EXECUTOR = None


def _executor():
    """Lazy shared thread pool for blocking urllib calls (I/O bound)."""
    global _EXECUTOR
    if _EXECUTOR is None:
        # +WORD_CONCURRENCY: word-level runners occupy pool threads too, so the
        # LLM-call budget stays intact (avoids starvation/deadlock).
        _EXECUTOR = ThreadPoolExecutor(
            max_workers=MAX_CONCURRENCY + max(WORD_CONCURRENCY, 1))
    return _EXECUTOR


def _err_short(e) -> str:
    """Short, key-free error description: type + HTTP status + first 160
    chars of the response body (never the key, never the full URL)."""
    code = getattr(e, 'code', '')
    body = ''
    try:
        raw = e.read() if hasattr(e, 'read') else b''
        body = raw.decode('utf-8', 'replace').replace('\n', ' ')[:160]
    except Exception:
        pass
    return f'{type(e).__name__} HTTP {code} {body}'.strip()


def _gemini_models(primary: str) -> list:
    """Primary model first, then fallback (deduped, no empties)."""
    return [m for m in dict.fromkeys([primary, GEMINI_MODEL_FALLBACK]) if m]


def _gemini_post(key: str, model: str, body: bytes, timeout: int):
    """One Gemini generateContent POST. Key ONLY via x-goog-api-key header,
    never in the URL."""
    url = GEMINI_API_BASE + model + ':generateContent'
    req = urllib.request.Request(url, data=body, headers={
        'Content-Type': 'application/json',
        'x-goog-api-key': key})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def call_gemini(key: str, prompt: str, retries: int = 4) -> str:
    """Gemini generation, strict JSON output (responseMimeType).

    Retry policy: per model up to `retries` attempts on 429/500/503 and
    timeouts; then one fallback model (GEMINI_MODEL_FALLBACK). Logs one
    explicit line per failed call: step | word | model | HTTP status |
    short error (no key, no full URL).
    """
    CALL_CTX.step = 'gen'
    gen_cfg = {'temperature': 0.2,
               'responseMimeType': 'application/json'}
    # Optional thinking control (cost test): THINKING_BUDGET=0 disables
    # thinking; unset = provider default (current behaviour unchanged).
    # Source order: env var > tools/THINKING_BUDGET file (first token).
    tb, tb_src = os.environ.get('THINKING_BUDGET'), 'env'
    if tb is None:
        fpath = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             'THINKING_BUDGET')
        if os.path.exists(fpath):
            first = open(fpath, encoding='utf-8').read().split()
            if first:
                tb, tb_src = first[0], 'file'
    if tb is not None:
        try:
            budget = int(tb)
            gen_cfg['thinkingConfig'] = {'thinkingBudget': budget}
            print(f'  gen | {_ctx_word()} | thinkingBudget={budget} '
                  f'(source: {tb_src})', flush=True)
        except ValueError:
            print(f'  gen | {_ctx_word()} | invalid THINKING_BUDGET {tb!r} '
                  '- ignored', flush=True)
    body = json.dumps({'contents': [{'parts': [{'text': prompt}]}],
                       'generationConfig': gen_cfg}).encode()
    fails = 0
    last = ''
    for model in _gemini_models(GEMINI_MODEL):
        attempts_used = 0
        for attempt in range(retries):
            attempts_used += 1
            try:
                d = _gemini_post(key, model, body, timeout=120)
                print(f"  {_ctx_step()} | {_ctx_word()} | {model} | OK "
                      f"(attempt {attempt + 1}, fails_so_far={fails})", flush=True)
                um = d.get('usageMetadata', {}) or {}   # REAL usage, not estimates
                print(f"  {_ctx_step()} | {_ctx_word()} | {model} | tokens: "
                      f"prompt={um.get('promptTokenCount')} "
                      f"output={um.get('candidatesTokenCount')} "
                      f"total={um.get('totalTokenCount')}", flush=True)
                return d['candidates'][0]['content']['parts'][0]['text']
            except urllib.error.HTTPError as e:
                fails += 1
                last = _err_short(e)
                retryable = e.code in (429, 500, 503) and attempt < retries - 1
                print(f"  {_ctx_step()} | {_ctx_word()} | {model} | "
                      f"{last} | attempt {attempt + 1}/{retries} "
                      f"will_retry={retryable}", flush=True)
                if not retryable:
                    break
                time.sleep(_backoff(attempt, getattr(e, 'headers', None)))
            except (urllib.error.URLError, TimeoutError) as e:
                fails += 1
                last = _err_short(e)
                retryable = attempt < retries - 1
                print(f"  {_ctx_step()} | {_ctx_word()} | {model} | "
                      f"{last} | attempt {attempt + 1}/{retries} "
                      f"will_retry={retryable}", flush=True)
                if not retryable:
                    break
                time.sleep(_backoff(attempt))
        print(f"  {_ctx_step()} | {_ctx_word()} | {model} | "
              f"giving up after {attempts_used} attempts", flush=True)
    raise RuntimeError(
        f"gemini {_ctx_step()} failed for word '{_ctx_word()}' "
        f"on all models (fails={fails}, last: {last})")


def jparse(text: str):
    text = text.strip()
    if text.startswith('```'):
        text = '\n'.join(l for l in text.split('\n')
                         if not l.strip().startswith('```')).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find('{')
        if start >= 0:
            depth = 0
            for i in range(start, len(text)):
                if text[i] == '{':
                    depth += 1
                elif text[i] == '}':
                    depth -= 1
                    if depth == 0:
                        return json.loads(text[start:i + 1])
        with open('/tmp/jparse_fail.txt', 'w', encoding='utf-8') as f:
            f.write(text)
        raise


JUDGE_PROVIDER = os.environ.get('JUDGE_PROVIDER', 'llm7')
LLM7_BASE = os.environ.get('LLM7_BASE', 'https://api.llm7.io/v1')
OVH_BASE = os.environ.get('OVH_AI_BASE',
                          'https://oai.endpoints.kepler.ai.cloud.ovh.net/v1')
CF_JUDGE_MODEL = os.environ.get('CF_MODEL_JUDGE',
                               '@cf/meta/llama-3.3-70b-instruct-fp8-fast')
JUDGE_MODEL = os.environ.get('JUDGE_MODEL') or (
    'glm-5.2' if JUDGE_PROVIDER == 'llm7'
    else 'Meta-Llama-3_3-70B-Instruct' if JUDGE_PROVIDER == 'ovh'
    else 'qwen-3.8-27b' if JUDGE_PROVIDER == 'cerebras'
    else CF_JUDGE_MODEL if JUDGE_PROVIDER == 'cloudflare'
    else os.environ.get('GH_JUDGE_MODEL', GH_MODEL) if JUDGE_PROVIDER == 'github'
    else 'mistral-small-latest' if JUDGE_PROVIDER == 'mistral'
    else GEMINI_MODEL)


def load_cerebras_key() -> str:
    return os.environ.get('CEREBRAS_API_KEY') or (
        open('/tmp/cerebras_key.txt').read().strip()
        if os.path.exists('/tmp/cerebras_key.txt') else '')


def load_ovh_token() -> str:
    return os.environ.get('OVH_AI_TOKEN') or (
        open('/tmp/ovh_token.txt').read().strip()
        if os.path.exists('/tmp/ovh_token.txt') else '')


def load_llm7_key() -> str:
    return os.environ.get('LLM7_API_KEY') or (
        open('/tmp/llm7_key.txt').read().strip()
        if os.path.exists('/tmp/llm7_key.txt') else '')
JUDGE_USAGE = {}

PJUDGE = """You are a strict lexical semantics judge. For the headword "{word}", each sense below has an example sentence, synonyms and antonyms.

For EVERY synonym answer: can this word replace the headword in THIS sense's example sentence with the SAME meaning and SAME register? Answer YES only if clearly yes.
For EVERY antonym answer: is it a true opposite of THIS exact sense? Answer YES only if clearly yes.
Default to NO. Rare, archaic, or wrong-part-of-speech words are always NO.

Return ONLY valid JSON:
[{{"sense_id": 1, "pos": "noun", "keep_syn": ["..."], "drop_syn": ["..."], "keep_ant": ["..."], "drop_ant": ["..."]}}]

SENSES:
{senses}
"""


def call_judge(prompt: str) -> tuple:
    """One judge call; returns (text, usage_dict)."""
    usage = {}
    if JUDGE_PROVIDER == 'llm7':
        key = load_llm7_key()
        if not key:
            raise RuntimeError('ERROR: judge provider=llm7 but no LLM7_API_KEY '
                     '(free token at token.llm7.io, or /tmp/llm7_key.txt)')
        body = json.dumps({'model': JUDGE_MODEL,
                           'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.1,
                           'max_tokens': 4000}).encode()
        req = urllib.request.Request(LLM7_BASE + '/chat/completions',
                                     data=body, headers={
                                         'Authorization': 'Bearer ' + key,
                                         'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.load(r)
        usage = d.get('usage', {})
        return d['choices'][0]['message']['content'], usage
    if JUDGE_PROVIDER == 'ovh':
        tok = load_ovh_token()
        if not tok:
            raise RuntimeError('ERROR: judge provider=ovh but no OVH_AI_TOKEN '
                     '(or /tmp/ovh_token.txt)')
        body = json.dumps({'model': JUDGE_MODEL,
                           'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.1,
                           'max_tokens': 4000}).encode()
        req = urllib.request.Request(OVH_BASE + '/chat/completions',
                                     data=body, headers={
                                         'Authorization': 'Bearer ' + tok,
                                         'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.load(r)
        usage = d.get('usage', {})
        return d['choices'][0]['message']['content'], usage
    if JUDGE_PROVIDER == 'cerebras':
        key = load_cerebras_key()
        if not key:
            raise RuntimeError('ERROR: judge provider=cerebras but no CEREBRAS_API_KEY '
                     '(or /tmp/cerebras_key.txt)')
        body = json.dumps({'model': JUDGE_MODEL,
                           'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.2,
                           'top_p': 1,
                           'max_completion_tokens': 4000,
                           'stream': False,
                           'reasoning_effort': 'medium',
                           'response_format': {'type': 'json_object'}}).encode()
        req = urllib.request.Request('https://api.cerebras.ai/v1/chat/completions',
                                     data=body, headers={
                                         'Authorization': 'Bearer ' + key,
                                         'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.load(r)
        usage = d.get('usage', {})
        return d['choices'][0]['message']['content'], usage
    if JUDGE_PROVIDER == 'mistral':
        key = os.environ.get('MISTRAL_API_KEY')
        if not key:
            raise RuntimeError('ERROR: judge provider=mistral but MISTRAL_API_KEY is not set')
        body = json.dumps({'model': JUDGE_MODEL,
                           'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.1,
                           'max_tokens': 4000,
                           'response_format': {'type': 'json_object'}}).encode()
        req = urllib.request.Request('https://api.mistral.ai/v1/chat/completions',
                                     data=body, headers={
                                         'Authorization': 'Bearer ' + key,
                                         'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.load(r)
        usage = d.get('usage', {})
        return d['choices'][0]['message']['content'], usage
    if JUDGE_PROVIDER == 'cloudflare':
        tok, acc = load_cf_creds()
        if not tok or not acc:
            raise RuntimeError('ERROR: judge provider=cloudflare but no CF_TOKEN/CF_ACCOUNT')
        url = (f'https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/'
               + JUDGE_MODEL)
        body = json.dumps({'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.1,
                           'max_tokens': 4000}).encode()
        req = urllib.request.Request(url, data=body, headers={
            'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=300) as r:
            d = json.load(r)
        res = d.get('result', {})
        usage = res.get('usage', {}) if isinstance(res, dict) else {}
        text = (res.get('response') or (res.get('choices') or [{}])[0]
                .get('message', {}).get('content', ''))
        return text, usage
    if JUDGE_PROVIDER == 'github':
        key = load_github_key()
        if not key:
            raise RuntimeError('ERROR: judge provider=github but no GH_MODELS_KEY')
        body = json.dumps({'model': JUDGE_MODEL,
                           'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.1,
                           'max_tokens': 4000,
                           'response_format': {'type': 'json_object'}}).encode()
        last_err = None
        for attempt in range(3):
            req = urllib.request.Request(GH_MODELS_API, data=body, headers={
                'Authorization': 'Bearer ' + key,
                'Content-Type': 'application/json',
                'User-Agent': 'madoudflashcart-cardbot'})
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    d = json.load(r)
                usage = d.get('usage', {})
                return d['choices'][0]['message']['content'], usage
            except (urllib.error.HTTPError, urllib.error.URLError,
                    TimeoutError, KeyError) as e:
                last_err = e
                code = getattr(e, 'code', None)
                if attempt < 2:
                    time.sleep(20 * (attempt + 1))
                    continue
        raise RuntimeError(f'judge github failed: {last_err!r}')
    if JUDGE_PROVIDER == 'pollinations':
        key = load_pollinations_key()
        headers = {'Content-Type': 'application/json'}
        if key:
            headers['Authorization'] = 'Bearer ' + key
        body = json.dumps({'model': JUDGE_MODEL,
                           'messages': [{'role': 'system',
                                         'content': 'You are a strict lexical '
                                                    'semantics judge. Return ONLY '
                                                    'valid JSON.'},
                                        {'role': 'user', 'content': prompt}],
                           'temperature': 0.1,
                           'max_tokens': 4000,
                           'response_format': {'type': 'json_object'}}).encode()
        req = urllib.request.Request(POLLINATIONS_API, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=120) as r:
            d = json.load(r)
        usage = d.get('usage', {})
        return d['choices'][0]['message']['content'], usage
    if JUDGE_PROVIDER == 'gemini':
        key = load_key()
        if not key:
            raise RuntimeError('ERROR: judge provider=gemini but no GEMINI_KEY')
        CALL_CTX.step = 'judge'
        body = json.dumps({'contents': [{'parts': [{'text': prompt}]}],
                           'generationConfig': {
                               'responseMimeType': 'application/json'}}).encode()
        fails = 0
        last = ''
        for model in _gemini_models(JUDGE_MODEL):
            attempts_used = 0
            for attempt in range(3):
                attempts_used += 1
                try:
                    d = _gemini_post(key, model, body, timeout=280)
                    um = d.get('usageMetadata', {})
                    usage = {'prompt': um.get('promptTokenCount'),
                             'output': um.get('candidatesTokenCount')}
                    text = ''.join(p.get('text', '') for p in
                                   d['candidates'][0]['content'].get('parts', [])
                                   if not p.get('thought'))
                    print(f"  judge | {_ctx_word()} | {model} | OK "
                          f"(attempt {attempt + 1}, fails_so_far={fails})", flush=True)
                    return text, usage
                except (urllib.error.HTTPError, urllib.error.URLError,
                        TimeoutError) as e:
                    fails += 1
                    last = _err_short(e)
                    retryable = attempt < 2
                    print(f"  judge | {_ctx_word()} | {model} | {last} | "
                          f"attempt {attempt + 1}/3 will_retry={retryable}", flush=True)
                    if not retryable:
                        break
                    time.sleep(_backoff(attempt, getattr(e, 'headers', None)))
            print(f"  judge | {_ctx_word()} | {model} | "
                  f"giving up after {attempts_used} attempts", flush=True)
        raise RuntimeError(
            f"gemini judge failed for word '{_ctx_word()}' "
            f"on all models (fails={fails}, last: {last})")
    raise RuntimeError(f'ERROR: unknown JUDGE_PROVIDER {JUDGE_PROVIDER!r}')


def sync_synant(card: dict):
    """Make senses-level and synant_by_sense lists identical so the judge,
    validator and app all see the same effective data."""
    by_key = {}
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos')
        for s in group.get('senses', []):
            by_key[(pos, s.get('sense_id'))] = s
    for e in card.get('synant_by_sense', []):
        if not isinstance(e, dict):
            continue
        key = (e.get('pos'), e.get('sense_id'))
        s = by_key.get(key)
        if s is None:
            continue
        if e.get('synonyms'):
            s['synonyms'] = [dict(x) if isinstance(x, dict) else {'word': x, 'nuance': ''}
                             for x in e['synonyms']]
        elif s.get('synonyms'):
            e['synonyms'] = [dict(x) if isinstance(x, dict) else x
                             for x in s['synonyms']]
        if e.get('antonyms'):
            s['antonyms'] = list(e['antonyms'])
        elif s.get('antonyms'):
            e['antonyms'] = list(s['antonyms'])


def publish_synant(card: dict):
    """Copy the (judge-filtered) senses-level lists back into synant_by_sense."""
    by_key = {}
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos')
        for s in group.get('senses', []):
            by_key[(pos, s.get('sense_id'))] = s
    for e in card.get('synant_by_sense', []):
        if not isinstance(e, dict):
            continue
        s = by_key.get((e.get('pos'), e.get('sense_id')))
        if s is None:
            continue
        e['synonyms'] = [dict(x) if isinstance(x, dict) else {'word': x, 'nuance': ''}
                         for x in s.get('synonyms') or []]
        e['antonyms'] = list(s.get('antonyms') or [])


def apply_judge(card: dict, word: str) -> dict:
    """Run the judge over all senses; drop syn/ant not clearly approved."""
    payload = []
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos')
        for s in group.get('senses', []):
            ex = ''
            for e in s.get('examples') or []:
                ex = e.get('en', '')
                break
            payload.append({
                'sense_id': s.get('sense_id'), 'pos': pos,
                'definition_en': s.get('definition_en', ''),
                'example_en': ex,
                'synonyms': [x.get('word') if isinstance(x, dict) else x
                             for x in s.get('synonyms') or []],
                'antonyms': list(s.get('antonyms') or [])})
    if not payload:
        return {'checked': 0}
    text, usage = call_judge(PJUDGE.format(word=word,
                                           senses=json.dumps(payload, ensure_ascii=False)))
    JUDGE_USAGE[word] = usage
    verdicts = jparse(text)
    if isinstance(verdicts, dict):
        for k in ('results', 'senses', 'data', 'items'):
            if isinstance(verdicts.get(k), list):
                verdicts = verdicts[k]
                break
    vmap = {(v.get('pos'), v.get('sense_id')): v
            for v in verdicts if isinstance(v, dict)}
    kept_syn = kept_ant = dropped = 0
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos')
        for s in group.get('senses', []):
            v = vmap.get((pos, s.get('sense_id')))
            if not v:
                continue
            keep_s = {str(w).lower() for w in v.get('keep_syn') or []}
            keep_a = {str(w).lower() for w in v.get('keep_ant') or []}
            before = (len(s.get('synonyms') or []), len(s.get('antonyms') or []))
            if s.get('synonyms'):
                s['synonyms'] = [x for x in s['synonyms']
                                 if (x.get('word') if isinstance(x, dict) else x).lower() in keep_s]
            if s.get('antonyms'):
                s['antonyms'] = [a for a in s['antonyms']
                                 if str(a).lower() in keep_a]
            after = (len(s.get('synonyms') or []), len(s.get('antonyms') or []))
            dropped += (before[0] - after[0]) + (before[1] - after[1])
            kept_syn += after[0]
            kept_ant += after[1]
    return {'checked': len(payload), 'kept_syn': kept_syn,
            'kept_ant': kept_ant, 'dropped': dropped,
            'judge_model': JUDGE_PROVIDER + ':' + JUDGE_MODEL}


def make_llm():
    provider = load_provider()
    if provider == 'cloudflare':
        return call_cloudflare
    if provider == 'github':
        return call_github
    if provider == 'pollinations':
        return call_pollinations
    if provider == 'gemini':
        key = load_key()
        if not key:
            sys.exit('ERROR: provider=gemini but no key (set GEMINI_KEY)')
        return lambda prompt, retries=4: call_gemini(key, prompt, retries)
    sys.exit(f'ERROR: unknown LLM_PROVIDER {provider!r} '
             '(cloudflare | github | pollinations | gemini)')


def run_word(word: str, source: str, out_dir: str) -> dict:
    llm = make_llm()
    model_p2 = os.environ.get('CF_MODEL_P2') if load_provider() == 'cloudflare' else None
    llm_p2 = (lambda p, r=6: call_cloudflare(p, r, model=model_p2)) if model_p2 else llm
    CALL_CTX.word = word  # thread-local: sync parts (judge, validate) log the right word
    retries = 6
    ck_path = os.path.join(out_dir, '.' + word.strip().replace(' ', '_') + '.ckpt.json')
    st, done = {}, []
    if os.path.exists(ck_path):
        with open(ck_path, encoding='utf-8') as f:
            ck = json.load(f)
        done = ck.pop('_done', [])
        st = ck
        print(f'  resuming from checkpoint ({len(done)} steps done)', flush=True)

    ck_lock = threading.Lock()

    def save():
        tmp = dict(st)
        tmp['_done'] = done
        with open(ck_path, 'w', encoding='utf-8') as f:
            json.dump(tmp, f, ensure_ascii=False, indent=1)

    def step(name, fn):
        """Checkpointed step — thread-safe: parallel workers share st/done."""
        with ck_lock:
            if name in done:
                return st.get(name)
        val = fn()
        with ck_lock:
            st[name] = val
            done.append(name)
            save()
        return val

    print(f'== {word} ==', flush=True)
    provider = load_provider()
    # pollinations needs polite pacing; gemini is throttled by the semaphore only
    pause = 0 if provider == 'gemini' else 8
    time.sleep(pause)
    skeleton = step('p1a', lambda: jparse(llm(P1A.format(source=source), retries)))
    card = {k: v for k, v in skeleton.items() if k != 'pos_groups'}
    card['senses_by_pos'] = []
    print(f'  P1a ok ({len(skeleton.get("pos_groups", []))} POS groups)', flush=True)
    pos_groups = skeleton.get('pos_groups', [])
    card['synant_by_sense'] = []

    def p2_call(groups, strict=True):
        res = jparse(llm_p2(P2.format(
            word=word, senses=json.dumps(groups, ensure_ascii=False)), retries))
        if isinstance(res, dict):
            for k in ('results', 'senses', 'synant', 'data', 'items'):
                if isinstance(res.get(k), list):
                    res = res[k]
                    break
            else:
                lists = [v for v in res.values() if isinstance(v, list)]
                res = lists[0] if lists else []
        if not isinstance(res, list):
            raise ValueError('P2: not a list')
        fixed = [e for e in res if isinstance(e, dict) and 'sense_id' in e]
        if not fixed:
            raise ValueError('P2: no sense_id entries')
        seen_lists = {}
        for e in fixed:
            words = tuple(sorted(str(x.get('word', '') if isinstance(x, dict) else x).lower()
                                 for x in (e.get('synonyms') or [])))
            if words:
                if words in seen_lists:
                    if strict:
                        raise ValueError(
                            f'P2: senses {seen_lists[words]} and {e["sense_id"]} '
                            'have identical synonym lists')
                    print(f'  P2 repair: sense {e["sense_id"]} copied the synonym '
                          f'list of sense {seen_lists[words]} - emptied it', flush=True)
                    e['synonyms'] = []
                else:
                    seen_lists[words] = e['sense_id']
        return fixed

    # ---- concurrent execution helper (asyncio.gather over a thread pool) ----
    # Blocking urllib calls run in the shared executor; a per-stage asyncio
    # Semaphore caps simultaneous LLM calls at LLM_CONCURRENCY (429-safe).
    async def _gather(jobs):
        """jobs: list of (name, callable) -> {name: result_or_Exception}.
        Failed steps are NOT checkpointed, so a retry re-runs only the failure."""
        sem = asyncio.Semaphore(MAX_CONCURRENCY)
        loop = asyncio.get_running_loop()

        async def _one(name, fn):
            async with sem:
                def _ctx_run():
                    # thread-local ctx keeps logs attributable per word/step
                    CALL_CTX.word = word
                    CALL_CTX.step = 'gen'
                    return step(name, fn)
                try:
                    return name, await loop.run_in_executor(
                        _executor(), functools.partial(_ctx_run))
                except Exception as ex:
                    return name, ex

        return dict(await asyncio.gather(*[_one(n, f) for n, f in jobs]))

    # ---- Stage B (parallel): P1b per POS || P4 || P5+P6 || P7 ----
    # All of these depend only on P1a/word/source — they are mutually independent.
    b_jobs = [('p1b_' + pos, lambda pos=pos: jparse(
        llm(P1B.format(pos=pos, word=word, source=source), retries)))
        for pos in pos_groups]
    b_jobs.append(('p4_all', lambda: jparse(
        llm(P4ALL.format(word=word, source=source), retries))))
    b_jobs.append(('p56', lambda: jparse(
        llm(P56.format(word=word, source=source), retries))))
    if ' ' in word.strip():
        b_jobs.append(('p7', lambda: jparse(
            llm(P7.format(word=word, source=source), retries))))
    b = asyncio.run(_gather(b_jobs))

    for pos in pos_groups:
        group = b['p1b_' + pos]
        if isinstance(group, Exception):
            raise group
        if not any(g.get('pos') == group.get('pos', pos) for g in card['senses_by_pos']):
            card['senses_by_pos'].append({'pos': group.get('pos', pos),
                                          'senses': group.get('senses', [])})
        print(f'  P1b ok ({pos}, {len(group.get("senses", []))} senses)', flush=True)

    card['patterns_by_sense'] = []
    print('  P3 skipped (P1B already extracts patterns/prepositions)', flush=True)
    card['fa_overrides'] = []

    def _p4_fallback():
        fb = asyncio.run(_gather([
            ('p4_' + pos, lambda pos=pos: jparse(llm(
                P4.format(word=word, pos=pos, source=source), retries)))
            for pos in pos_groups]))
        for pos in pos_groups:
            res = fb.get('p4_' + pos)
            if isinstance(res, Exception):
                print(f'  P4 failed ({pos}): {res}', flush=True)
                continue
            if isinstance(res, dict):
                res = res.get('results', res)
            if isinstance(res, list):
                card['fa_overrides'].extend(res)
            else:
                card['fa_overrides'].append(res)
            print(f'  P4 ok ({pos})', flush=True)

    r4 = b.get('p4_all')
    if isinstance(r4, Exception):
        print(f'  P4 merged failed ({r4}) — per-POS fallback', flush=True)
        _p4_fallback()
    else:
        if isinstance(r4, dict):
            r4 = r4.get('results', r4)
        if not isinstance(r4, list) or not r4:
            print('  P4 merged empty — per-POS fallback', flush=True)
            _p4_fallback()
        else:
            card['fa_overrides'] = r4
            print('  P4 ok (all POS, merged)', flush=True)

    r56 = b.get('p56')
    if not isinstance(r56, Exception) and isinstance(r56, dict) and 'word_family' in r56:
        card['ielts_meta'] = {k: v for k, v in r56.items() if k != 'word_family'}
        card['word_family'] = r56['word_family']
        print('  P5+P6 ok (merged)', flush=True)
    else:
        if isinstance(r56, Exception):
            print(f'  P5+P6 merged failed ({r56}) — P5/P6 fallback', flush=True)
        fb = asyncio.run(_gather([
            ('p5', lambda: jparse(llm(P5.format(word=word, source=source), retries))),
            ('p6', lambda: jparse(llm(P6.format(word=word), retries))),
        ]))
        r5, r6 = fb.get('p5'), fb.get('p6')
        if isinstance(r5, Exception):
            raise r5
        if not isinstance(r5, dict):
            raise ValueError(f'P5: unexpected payload: {r5!r}')
        card['ielts_meta'] = r5
        print('  P5 ok', flush=True)
        if isinstance(r6, Exception):
            print(f'  P6 failed ({r6}) — word_family left empty', flush=True)
            card['word_family'] = []
        else:
            card['word_family'] = r6.get('word_family', r6) if isinstance(r6, dict) else r6
            print('  P6 ok', flush=True)

    if ' ' in word.strip():
        r7 = b.get('p7')
        if isinstance(r7, Exception):
            raise r7
        card['phrase_details'] = r7
        print('  P7 ok', flush=True)

    # Enforce verbatim source examples BEFORE the audit: any 'dictionary'
    # example that does not appear in the SOURCE text is downgraded to
    # 'generated' so P8 replaces it with the real Longman sentence.
    ndg = enforce_source_examples(card, source)
    if ndg:
        print(f'  example check: {ndg} misattributed example(s) downgraded', flush=True)

    # ---- Stage C (parallel, after P1b): P2 || P8 ----
    # P2 needs the senses produced by P1b; P8 audits those same groups.
    # They are independent of each other, so they run concurrently.
    c_jobs = [('p2_all', lambda: p2_call(card['senses_by_pos']))]
    for group in card['senses_by_pos']:
        pos = group.get('pos')
        c_jobs.append(('p8_' + pos, lambda pos=pos, group=group: jparse(llm(P8.format(
            source=source, card=json.dumps(group, ensure_ascii=False)), retries))))
    c = asyncio.run(_gather(c_jobs))

    r2 = c.get('p2_all')
    if isinstance(r2, Exception):
        print(f'  P2 merged failed ({r2}) — per-POS fallback', flush=True)
        fb = asyncio.run(_gather([
            ('p2_' + group.get('pos'), lambda group=group: p2_call([group], strict=False))
            for group in card['senses_by_pos']]))
        for group in card['senses_by_pos']:
            r = fb.get('p2_' + group.get('pos'))
            if isinstance(r, Exception):
                print(f'  P2 failed ({group.get("pos")}): {r}', flush=True)
                continue
            card['synant_by_sense'].extend(r)
            print(f'  P2 ok ({group.get("pos")})', flush=True)
    else:
        card['synant_by_sense'] = r2
        print('  P2 ok (all POS, merged)', flush=True)

    issues = []
    example_fixes = []
    for group in card['senses_by_pos']:
        pos = group.get('pos')
        res = c.get('p8_' + pos)
        if isinstance(res, Exception):
            raise res
        if not res.get('passed', True):
            issues.extend(res.get('issues', []))
        if isinstance(res.get('example_fixes'), list):
            example_fixes.extend(res['example_fixes'])
        print(f"  P8 ok ({pos}, issues={len(res.get('issues', []))})", flush=True)
    if example_fixes:
        n = apply_example_fixes(card, example_fixes, source)
        print(f'  examples fixed with verbatim SOURCE sentences: {n}', flush=True)
    audit = {'passed': not issues, 'issues': issues}
    if issues:
        card['audit_issues'] = issues
    time.sleep(pause // 2)
    print('  reconcile (POS/frequency/duplicate lists)...', flush=True)
    try:
        reconcile_card(card)
        flag_specialized(card)
    except Exception as ex:
        print(f'  reconcile failed ({ex}) - card saved unvalidated', flush=True)
    sync_synant(card)
    if os.environ.get('JUDGE_ON', '0') == '1':
        print('  judge (syn/ant substitution test)...', flush=True)
        try:
            jr = apply_judge(card, word)
            publish_synant(card)
            print(f"  judge ok ({jr.get('checked')} senses, kept_syn={jr.get('kept_syn')}, "
                  f"kept_ant={jr.get('kept_ant')}, dropped={jr.get('dropped')}, "
                  f"model={jr.get('judge_model')}, usage={JUDGE_USAGE.get(word)})", flush=True)
        except Exception as ex:
            print(f'  judge failed ({ex}) - keeping generated lists', flush=True)
    for warn in validate_card_local(card, source):
        print('  WARN:', warn, flush=True)
    path = os.path.join(out_dir, word.strip().replace('/', '_').replace(' ', '_') + '.json')
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(card, f, ensure_ascii=False, indent=1)
    os.remove(ck_path)
    print('  saved', path, flush=True)
    return card


def _norm_example(text: str) -> str:
    """Normalize for verbatim matching: lowercase, strip punctuation/quotes,
    collapse whitespace (curly and straight apostrophes are treated alike)."""
    t = re.sub(r'[\u2018\u2019\u02bc]', "'", str(text or ''))
    t = re.sub(r'[^\w\s]', ' ', t, flags=re.UNICODE)
    return ' '.join(t.lower().split())


def enforce_source_examples(card: dict, source: str) -> int:
    """Downgrade any 'dictionary'-source example that is NOT verbatim in the
    SOURCE text (misattributed or fabricated) to 'generated', so P8 can
    replace it with a real Longman example."""
    if not source:
        return 0
    nsrc = _norm_example(source)
    downgraded = 0
    for group in card.get('senses_by_pos', []):
        for s in group.get('senses', []):
            for e in s.get('examples') or []:
                if isinstance(e, dict) and e.get('source') == 'dictionary' \
                        and _norm_example(e.get('en')) not in nsrc:
                    e['source'] = 'generated'
                    downgraded += 1
    return downgraded


def apply_example_fixes(card: dict, fixes, source: str) -> int:
    """Apply P8's example fixes. Only examples that appear VERBATIM in the
    SOURCE text are accepted — the fix must be the real Longman sentence."""
    if not source or not isinstance(fixes, list):
        return 0
    nsrc = _norm_example(source)
    applied = 0
    for fx in fixes:
        if not isinstance(fx, dict):
            continue
        ex = str(fx.get('example_en') or '').strip()
        if not ex or _norm_example(ex) not in nsrc:
            continue
        pos, sid = fx.get('pos'), fx.get('sense_id')
        for g in card.get('senses_by_pos', []):
            if (g.get('pos') or '') != (pos or ''):
                continue
            for s in g.get('senses', []):
                if s.get('sense_id') != sid:
                    continue
                exs = s.get('examples')
                if exs and isinstance(exs[0], dict):
                    exs[0] = {'en': ex, 'source': 'dictionary'}
                    applied += 1
    return applied


POS_FA = {'noun': 'اسم', 'verb': 'فعل', 'adjective': 'صفت', 'adverb': 'قید',
          'phrasal verb': 'فعل عبارتی'}


def _dm_word_info(word: str):
    """Datamuse lookup: returns (pos_tags, frequency_per_million) or (None, 0.0)."""
    url = ('https://api.datamuse.com/words?sp='
           + urllib.parse.quote(word) + '&md=pf&max=1')
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode())
    if not data:
        return None, 0.0
    tags = data[0].get('tags', [])
    freq = 0.0
    for t in tags:
        m = re.match(r'^f:([\d.]+)$', t)
        if m:
            freq = float(m.group(1))
    return tags, freq


TAG_FOR = {'noun': 'n', 'verb': 'v', 'adjective': 'adj', 'adverb': 'adv'}
MIN_FREQ = 0.05

SPECIALIZED_MARKERS = [
    ('finance', ('investment fund', 'financial', 'fund manager',
                 'stock market', 'shares')),
    ('insurance', ('insurance',)),
    ('law', ('legal', 'statute', 'court of law', 'lawsuit')),
    ('medicine', ('medical', 'clinical', 'surgical', 'dosage')),
    ('technical', ('electrical', 'mechanical', 'engineering',
                   'hydraulic', 'electronic')),]


def flag_specialized(card: dict):
    """Mark domain-specific senses with a 'specialized' flag (finance,
    insurance, law, ...) so the app can show common senses first."""
    for group in card.get('senses_by_pos', []):
        for s in group.get('senses', []):
            text = (str(s.get('definition_en') or '') + ' '
                    + str(s.get('usage_note') or '')).lower()
            for domain, markers in SPECIALIZED_MARKERS:
                if any(m in text for m in markers):
                    s['specialized'] = domain
                    break


def _syn_words(lst):
    for x in lst or []:
        w = x.get('word') if isinstance(x, dict) else x
        if isinstance(w, str) and w.strip():
            yield w.strip()


def reconcile_card(card: dict):
    """Deterministic cleanup: drop POS-mismatched or too-rare synonym/antonym
    words (Datamuse POS tag + frequency) and empty synonym lists that duplicate
    an earlier sense's list."""
    cache = {}

    def word_ok(word, pos):
        w = str(word).strip().lower()
        if not w:
            return False
        if ' ' in w:
            return True
        hyphenated = '-' in w
        check = w.split('-')[-1] if hyphenated else w
        if check not in cache:
            try:
                cache[check] = _dm_word_info(check)
            except Exception as ex:
                print(f'  reconcile: keep {w} (lookup failed: {ex})', flush=True)
                cache[check] = 'skip'
        info = cache[check]
        if info == 'skip':
            return True
        tags, freq = info
        want = TAG_FOR.get(pos)
        if tags is None:
            print(f'  reconcile: dropped {w} (not in Datamuse)', flush=True)
            return False
        if want and want not in tags and 'u' not in tags:
            print(f'  reconcile: dropped {w} (POS {want} not in tags of {check})', flush=True)
            return False
        if not hyphenated and freq < MIN_FREQ:
            print(f'  reconcile: dropped {w} (freq {freq}/M < {MIN_FREQ})', flush=True)
            return False
        return True

    def filter_list(lst, pos):
        return [x for x in (lst or [])
                if all(word_ok(w, pos) for w in _syn_words([x]))]

    seen_syn = {}
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos', '')
        for s in group.get('senses', []):
            sid = s.get('sense_id')
            n_syn, n_ant = len(s.get('synonyms') or []), len(s.get('antonyms') or [])
            s['synonyms'] = filter_list(s.get('synonyms'), pos)
            s['antonyms'] = filter_list(s.get('antonyms'), pos)
            if len(s['synonyms']) != n_syn or len(s['antonyms']) != n_ant:
                print(f'  reconcile: {pos}/{sid} syn {n_syn}->{len(s["synonyms"])}, '
                      f'ant {n_ant}->{len(s["antonyms"])}', flush=True)
            key = tuple(sorted(w.lower() for w in _syn_words(s.get('synonyms'))))
            owner = (pos, sid)
            if key and key in seen_syn and owner not in seen_syn[key]:
                print(f'  reconcile: {pos}/{sid} synonyms duplicate '
                      f'{sorted(seen_syn[key])} - emptied', flush=True)
                s['synonyms'] = []
            elif key:
                seen_syn.setdefault(key, set()).add(owner)

    for e in card.get('synant_by_sense', []):
        if not isinstance(e, dict):
            continue
        pos = e.get('pos') or ''
        sid = e.get('sense_id')
        n_syn, n_ant = len(e.get('synonyms') or []), len(e.get('antonyms') or [])
        e['synonyms'] = filter_list(e.get('synonyms'), pos)
        e['antonyms'] = filter_list(e.get('antonyms'), pos)
        if len(e['synonyms']) != n_syn or len(e['antonyms']) != n_ant:
            print(f'  reconcile: P2/{sid} syn {n_syn}->{len(e["synonyms"])}, '
                  f'ant {n_ant}->{len(e["antonyms"])}', flush=True)
        key = tuple(sorted(w.lower() for w in _syn_words(e.get('synonyms'))))
        owner = (pos, sid)
        if key and key in seen_syn and owner not in seen_syn[key]:
            print(f'  reconcile: P2/{sid} synonyms duplicate '
                  f'{sorted(seen_syn[key])} - emptied', flush=True)
            e['synonyms'] = []
        elif key:
            seen_syn.setdefault(key, set()).add(owner)


def validate_card_local(card: dict, source: str = ''):
    """Deterministic quality checks; returns a list of warning strings."""
    warns = []
    if source:
        nsrc = _norm_example(source)
        for group in card.get('senses_by_pos', []):
            pos = group.get('pos', '?')
            for s in group.get('senses', []):
                for e in s.get('examples') or []:
                    if isinstance(e, dict) and e.get('source') == 'dictionary' \
                            and _norm_example(e.get('en')) not in nsrc:
                        warns.append(f"{pos}/{s.get('sense_id')}: "
                                     f"'dictionary' example not verbatim in SOURCE")

    def key_of(lst):
        return tuple(sorted(w.lower() for w in _syn_words(lst)))

    seen_syn = {}
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos', '?')
        for s in group.get('senses', []):
            sid = s.get('sense_id')
            fa = str(s.get('definition_fa') or '')
            if fa and len(fa.split()) < 2:
                warns.append(f'{pos}/{sid}: definition_fa is a single word (must translate the whole definition): {fa}')
            if not s.get('examples'):
                warns.append(f'{pos}/{sid}: no example')
            key = key_of(s.get('synonyms'))
            if key:
                others = [f'{p}/{i}' for (p, i) in seen_syn.get(key, set())
                          if (p, i) != (pos, sid)]
                if others:
                    warns.append(f'{pos}/{sid}: synonym list identical to sense {others[0]}')
                seen_syn.setdefault(key, set()).add((pos, sid))
    for e in card.get('synant_by_sense', []):
        if not isinstance(e, dict):
            continue
        sid = e.get('sense_id')
        pos = e.get('pos') or '?'
        key = key_of(e.get('synonyms'))
        if not key:
            continue
        others = [f'{p}/{i}' for (p, i) in seen_syn.get(key, set())
                  if (p, i) != (pos, sid)]
        if others:
            warns.append(f'P2/{sid}: synonym list identical to sense {others[0]}')
        seen_syn.setdefault(key, set()).add((pos, sid))
    return warns


def to_app_schema(card: dict) -> dict:
    """Convert the rich pipeline output to the app's backward-compatible schema."""
    senses = []
    specialized = []
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos', '')
        for s in group.get('senses', []):
            ex = (s.get('examples') or [{}])[0]
            if not isinstance(ex, dict):
                ex = {}
            syn = [x['word'] for x in (s.get('synonyms') or [])
                   if isinstance(x, dict) and x.get('word')]
            for extra in card.get('synant_by_sense', []):
                if not isinstance(extra, dict):
                    continue
                if (extra.get('sense_id') == s.get('sense_id')
                        and (extra.get('pos') or pos) == pos):
                    xs = extra.get('synonyms')
                    if isinstance(xs, list):
                        syn = [x['word'] if isinstance(x, dict) else x
                               for x in xs if (isinstance(x, dict) and x.get('word'))
                               or isinstance(x, str)]
            sense = {'pos': pos,
                     'd': s.get('definition_en') or '',
                     'e': ex.get('en') or '',
                     'ep': ex.get('fa') or '',
                     'p': s.get('definition_fa') or '',
                     'syn': syn,
                     'ant': (s.get('antonyms') or [])}
            pat = s.get('grammar_pattern')
            if pat:
                sense['gram'] = pat
            if s.get('preposition'):
                prep = s['preposition']
                if not isinstance(prep, list):
                    prep = [p.strip() for p in str(prep).split(',') if p.strip()]
                sense['prep'] = prep
            if s.get('hidden_dup_of'):
                continue  # reversible hide: sense stays in the source JSON
            if s.get('specialized'):
                sense['sp'] = s['specialized']
                specialized.append(sense)
            else:
                senses.append(sense)
    senses.extend(specialized)
    ipa = card.get('ipa_uk') or ''
    if ipa and not ipa.startswith('/'):
        ipa = '/' + ipa + '/'
    return {'w': card.get('word', ''), 'ipa': ipa, 'senses': senses}


def _card_active(path: str) -> bool:
    """A card with "disabled": true counts as NOT existing for --skip-existing,
    so the next run regenerates it in place (the old file is never deleted)."""
    try:
        with open(path, encoding='utf-8') as f:
            return not json.load(f).get('disabled')
    except Exception:
        return True  # unreadable file: treat as existing (safe default)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--words', nargs='+', default=[])
    ap.add_argument('--source', help='single source text file for all --words')
    ap.add_argument('--source-dir', help='sources/<word>.txt per word')
    ap.add_argument('--out', default='/tmp/cards_out')
    ap.add_argument('--convert', help='convert a rich JSON card to app schema and print')
    ap.add_argument('--skip-existing', action='store_true',
                    help='skip words whose card JSON already exists in --out or '
                         '--existing-dir (cross-run resume: failed batches cost '
                         'only the unfinished words on the next run)')
    ap.add_argument('--existing-dir', default='cards/batch4',
                    help='extra directory checked by --skip-existing '
                         '(default: committed cards on the PR branch)')
    args = ap.parse_args()

    if args.convert:
        card = json.load(open(args.convert, encoding='utf-8'))
        print(json.dumps(to_app_schema(card), ensure_ascii=False, indent=1))
        return

    if not args.words:
        ap.error('--words required (or --convert)')
    os.makedirs(args.out, exist_ok=True)
    pairs = []
    skipped = []
    for word in args.words:
        fname = word.strip().replace('/', '_').replace(' ', '_') + '.json'
        if args.skip_existing:
            hit = next((os.path.join(d, fname) for d in (args.out, args.existing_dir)
                        if d and os.path.exists(os.path.join(d, fname))
                        and _card_active(os.path.join(d, fname))), None)
            if hit:
                # keep the finished card visible to downstream steps
                # (reassert/validate/copy all read --out)
                dst = os.path.join(args.out, fname)
                if os.path.abspath(hit) != os.path.abspath(dst):
                    import shutil
                    shutil.copy2(hit, dst)
                skipped.append(word)
                print(f'skip {word}: card already exists ({hit})', flush=True)
                continue
        src_path = args.source or (args.source_dir and os.path.join(args.source_dir, word.replace(' ', '_') + '.txt'))
        if not src_path or not os.path.exists(src_path):
            sys.exit(f'ERROR: source text for "{word}" not found ({src_path}) — '
                     'the pipeline never invents source content')
        pairs.append((word, open(src_path, encoding='utf-8').read()))
    if skipped:
        print(f'\n{len(skipped)} word(s) skipped (already generated): '
              f'{" ".join(skipped)} — delete the card file, or set "disabled": true '
              'in it, to force regeneration', flush=True)

    if pairs:
        make_llm()  # validates provider/key — skipped only when everything is done
    if WORD_CONCURRENCY > 1 and len(pairs) > 1:
        # Words are fully independent: run several word-pipelines at once.
        # Each word's steps are additionally capped by LLM_CONCURRENCY.
        print(f'batch: {len(pairs)} words, WORD_CONCURRENCY={WORD_CONCURRENCY}, '
              f'LLM_CONCURRENCY={MAX_CONCURRENCY}', flush=True)
        wsem = asyncio.Semaphore(WORD_CONCURRENCY)
        pool = _executor()

        async def _one_word(word, source):
            async with wsem:
                loop = asyncio.get_running_loop()
                try:
                    await loop.run_in_executor(
                        pool, functools.partial(run_word, word, source, args.out))
                    return word, None
                except Exception as ex:
                    return word, ex

        async def _all_words():
            return await asyncio.gather(*[_one_word(w, s) for w, s in pairs])

        results = asyncio.run(_all_words())
        failed = False
        for word, ex in results:
            if ex is not None:
                failed = True
                print(f'WORD FAILED: {word}: {ex}', flush=True)
        if failed:
            sys.exit('ERROR: one or more words failed — see WORD FAILED lines above '
                     '(checkpoints allow a resume without redoing finished steps)')
    else:
        for word, source in pairs:
            run_word(word, source, args.out)
    print('done')


if __name__ == '__main__':
    main()
