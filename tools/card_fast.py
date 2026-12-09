#!/usr/bin/env python3
"""Fast single-call card engine (v2 framework).

One LLM call per word (instead of 6+) and deterministic post-processing:
  * examples are NEVER taken from LLM text — the LLM only picks numbered
    example IDs from the Longman source, and this script copies the verbatim
    sentences itself (a fabricated example is structurally impossible)
  * syn/ant are generated DETERMINISTICALLY, not by the LLM (user decision:
    'WordNet is the syn source, Gemini is not needed'):
      - synonyms = OEWN synset members of the headword in the SAME part of
        speech, ordered by zipf frequency (most common first), cap 3;
      - antonyms = the sense's own Longman OPP + OEWN antonym members, cap 3;
      - the LLM prompt no longer asks for synonyms/antonyms at all;
      - OEWN absent / headword not in OEWN -> empty list (empty is better
        than weak), always with an audit note
  * same output schema as card_pipeline.py, so reassert/validate/copy steps
    and the app converter keep working unchanged

CLI is a drop-in subset of card_pipeline.py:
  python3 tools/card_fast.py --words load challenge --source-dir /tmp/sources \
      --out /tmp/batch [--skip-existing] [--source single.txt] [--audit]
"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import card_pipeline as cp  # reuse providers, parser, reconciler, validator

# Synonyms hand-rejected in review (substitution fails / contains headword /
# wrong register). Never re-introduced by any merge source.
REJECTED_SYNONYMS = {'insert', 'workload', 'strain', 'freight', 'consignment',
                     'stow', 'transfer', 'fill'}
MAX_SYN = 3
MAX_ANT = 3
# same hard floor as tools/validate_card.py — applied at GENERATION time too
MIN_ZIPF = 3.0

# (word, pos, sense_id) -> domain: forced specialized flags (hidden in the
# app's default view, never deleted).
SPECIALIZED_OVERRIDES = {
    ('load', 'noun', 9): 'finance',
    ('load', 'verb', 7): 'finance',
    ('challenge', 'noun', 6): 'finance',
}

# (word, pos, sense_id) -> 'pos#id' of the kept sense: near-duplicate senses
# hidden from the app view (reversible — remove the field to restore).
HIDDEN_DUP_OVERRIDES = {
    ('load', 'noun', 7): 'noun#1',
    ('load', 'noun', 8): 'noun#2',
    ('load', 'verb', 5): 'verb#1',
}


# ------------------------------------------------------------ WordNet anchor
# Open English Wordnet (globalwordnet/english-wordnet, CC-BY 4.0) is the
# syn/ant ANCHOR source: a synonym is kept only if it is an OEWN synset
# member of the same headword in the SAME part of speech; an antonym is kept
# with a Longman OPP anchor OR an OEWN antonym relation. POS-level anchor by
# design (honest limit, see tools/wordnet_lookup.py docstring).
# If the OEWN checkout is absent, OR the headword/POS is not in the index,
# anchoring is impossible: current (unanchored) behaviour is kept and an
# audit note is recorded — never silently.
_WN_CACHE = {}


def _load_wordnet():
    """Lazy singleton OEWN index. Returns None when unavailable (audit note).
    Location: OEWN_SRC env var, else tools/wordnet/oewn/src/yaml.
    Self-heal: if the data checkout is missing (e.g. the card-batch workflow
    file on main predates the OEWN clone step), clone it here (depth 1,
    CC-BY 4.0) so the anchor stays active regardless of workflow version."""
    if 'idx' in _WN_CACHE:
        return _WN_CACHE['idx']
    src = os.environ.get('OEWN_SRC') or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'wordnet', 'oewn', 'src', 'yaml')
    if not os.path.isdir(src):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        dst = os.path.join(repo_root, 'tools', 'wordnet', 'oewn')
        try:
            subprocess.run(['git', 'clone', '--depth', '1',
                            'https://github.com/globalwordnet/english-wordnet',
                            dst], check=True, timeout=600)
            src = os.path.join(dst, 'src', 'yaml')
            print(f'OEWN self-cloned into {dst}', flush=True)
        except Exception as ex:
            print(f'OEWN clone failed ({ex}) - synonyms will be UNANCHORED',
                  flush=True)
    idx = None
    try:
        from wordnet_lookup import build_index  # noqa: E402 (tools dir on sys.path)
        idx = build_index(src)
        print(f'OEWN index loaded ({len(idx)} lemmas) from {src}', flush=True)
    except Exception as ex:
        print(f'OEWN unavailable ({ex}) - synonyms will be UNANCHORED', flush=True)
        idx = None
    _WN_CACHE['idx'] = idx
    return idx


def _wn_bucket(pos: str):
    """Card sense POS label -> OEWN index bucket ('n','v','adj','adv')."""
    from wordnet_lookup import POS_MAP
    want = POS_MAP.get(str(pos).strip().lower(), ())
    return want[0] if want else str(pos)[:1]


# ---------------------------------------------------------------- source parse
def _norm_gram(g):
    """Normalize a grammar label: '[ countable' -> 'countable',
    '[ intransitive, transitive' -> 'intransitive, transitive'.
    Defensive against bracketed LDOCE .GRAM text leaking into cards."""
    if not isinstance(g, str):
        return g
    g = g.replace('grammar:', ' ').strip()
    g = g.strip('[]').strip()
    g = re.sub(r'\s*,\s*', ', ', g)
    return g or None


def parse_source(text: str, word: str) -> dict:
    """Parse ldoce_fetch.py output into structured data with numbered examples."""
    d = {'word': word, 'pron_uk': '', 'pron_us': '', 'senses': [],
         'notes': [], 'word_family_hint': '', 'origin': ''}
    ex_n = 0
    cur_pos = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r'PRONUNCIATION BrE:\s*/(.+?)/\s*(?:AmE:\s*/(.+?)/)?\s*$', line)
        if m:
            if not d['pron_uk']:  # first entry wins (later entries are homographs)
                d['pron_uk'], d['pron_us'] = m.group(1), m.group(2) or ''
            continue
        m = re.match(r'PART OF SPEECH:\s*(.+)$', line)
        if m:
            cur_pos = m.group(1).strip().lower()
            continue
        m = re.match(r'WORDFAMILY:\s*(.+)$', line)
        if m:
            d['word_family_hint'] = m.group(1)
            continue
        m = re.match(r'ORIGIN:\s*(.+)$', line)
        if m:
            d['origin'] = m.group(1)
            continue
        if re.match(r'^(HEADWORD|GRAMMAR \(headword\)|SIGNPOST):', line):
            continue
        if re.match(r'^[A-Z ]{4,}:', line):  # USAGE / WORDFINDER / THESAURUS boxes
            d['notes'].append(line)
            continue
        m = re.match(r'^SENSE\s+(\d+)\s*[—-]\s*(.*)$', line)
        if m:
            num, rest = int(m.group(1)), m.group(2)
            parts = [p.strip() for p in rest.split(' — ')]
            definition = ''
            grammar = None
            examples, collos, opps = [], [], []
            for p in parts:
                if p.startswith('example: '):
                    ex_n += 1
                    examples.append({'id': ex_n, 'en': p[len('example: '):].strip()})
                elif p.startswith('collocation: '):
                    collos.append(p[len('collocation: '):].strip())
                elif p.startswith('OPP: '):
                    opps.append(p[len('OPP: '):].strip())
                elif p.startswith('[grammar:'):
                    # remove the '[grammar:' prefix and the single closing bracket
                    # that ldoce_fetch appends; then strip any brackets LDOCE kept
                    # inside (defensive — older sources may still be bracketed).
                    grammar = (p[len('[grammar:'):].strip().rstrip(']')
                               .strip().strip('[]').strip()) or None
                elif not definition:
                    definition = p
            d['senses'].append({'pos': cur_pos or '?', 'num': num,
                                'definition': definition, 'grammar': grammar,
                                'examples': examples, 'collocations': collos,
                                'opps': opps})
    return d


# ---------------------------------------------------------------- prompt build
PROMPT = """You are an expert lexicographer building English-only IELTS flashcards from the Longman source below.

STRICT RULES:
1. Use ONLY the numbered SENSES and EXAMPLES provided. Never invent or rewrite an example sentence — for "examples" output ONLY the example ID numbers (e.g. [3,7]) of the Longman examples that fit THIS sense. If none fit, output [].
2. Do NOT output synonyms or antonyms. They are generated from a licensed lexical database (Open English Wordnet) by deterministic code — your output schema has no synonyms/antonyms fields.
3. Definitions faithful to the Longman source, lightly simplified. Missing fields -> null or [].
4. source_sense = the SENSE number for this entry from the source list. Keep the source order.

Return valid JSON only:
{{"pos_groups": ["noun", ...],
 "senses": [{{"pos": "noun", "source_sense": 1, "definition_en": "...", "grammar_pattern": "...", "preposition": null, "register": null, "ielts_priority": "core", "ielts_skills": ["writing"], "examples": [1,2]}}],
 "word_family": [{{"word": "...", "pos": "..."}}],
 "cefr_level": "B1", "academic_word_list": false}}

WORD: {word}
PRONUNCIATION BrE: /{pron_uk}/  AmE: /{pron_us}/
SENSES AND EXAMPLES (global example IDs):
{senses_block}
NOTES:
{notes}
"""


def build_prompt(word: str, src: dict) -> str:
    lines = []
    for s in src['senses']:
        exs = ' '.join(f"[ex{i['id']}] {i['en']}" for i in s['examples'])
        col = (' collocations: ' + '; '.join(s['collocations'])) if s['collocations'] else ''
        g = f" [grammar: {s['grammar']}]" if s['grammar'] else ''
        lines.append(f"SENSE {s['num']} ({s['pos']}){g} — {s['definition']}{col}")
        if exs:
            lines.append(f"    {exs}")
    return PROMPT.format(word=word, pron_uk=src['pron_uk'], pron_us=src['pron_us'],
                         senses_block='\n'.join(lines) or '(no senses parsed)',
                         notes='\n'.join(src['notes'])[:2000] or '(none)')


# ---------------------------------------------------------------- build card
def build_card(word: str, src: dict, out_json: dict) -> dict:
    ex_by_id = {i['id']: i['en'] for s in src['senses'] for i in s['examples']}
    sense_by_key = {(s['pos'], s['num']): s for s in src['senses']}
    groups, used, seen_syn = {}, set(), set()
    audit = []
    wn_idx = _load_wordnet()
    for s in out_json.get('senses') or []:
        if not isinstance(s, dict):
            continue
        pos = str(s.get('pos') or '').strip().lower()
        try:
            num = int(s.get('source_sense'))
        except (TypeError, ValueError):
            continue
        src_s = sense_by_key.get((pos, num))
        if not src_s:
            continue  # unknown sense reference — drop silently
        own_examples = {cp._norm_example(i['en']) for i in src_s['examples']}
        exs = []
        for eid in s.get('examples') or []:
            try:
                eid = int(eid)
            except (TypeError, ValueError):
                continue
            if eid not in ex_by_id or eid in used:
                continue
            en = ex_by_id[eid]
            # VERBATIM GUARD: the sentence must be an exact member of THIS
            # sense's own Longman examples (normalized equality).
            if cp._norm_example(en) not in own_examples:
                audit.append({'path': f'{pos}/{num}.examples',
                              'problem': f'example {eid} does not belong to '
                                         f'this sense — dropped'})
                continue
            exs.append({'en': en, 'source': 'dictionary'})
            used.add(eid)
        syns, ants = [], []
        wn_entry = None
        if wn_idx is not None:
            wn_entry = (wn_idx.get(word.lower()) or {}).get(_wn_bucket(pos))
        # SYNONYMS: generated from OEWN synset members (same POS), zipf-ordered
        # (most common first), cap 3. User decision: WordNet is the syn source;
        # the LLM is not asked for synonyms and its output is not used.
        if wn_entry:
            try:
                from wordfreq import zipf_frequency as _zf
                syn_pool = sorted(wn_entry['syn'], key=lambda w: -_zf(w, 'en'))
                # Generation-time hard filter (same rule as the validator):
                # single rare words (zipf < 3.0) never enter the card. This is
                # the root-cause fix so the validator's ERROR cannot recur on
                # every regeneration (user-ordered: 'delete it, the job
                # re-adds it').
                _dropped = [w for w in syn_pool
                            if _zf(w, 'en') < MIN_ZIPF and ' ' not in w]
                syn_pool = [w for w in syn_pool
                            if _zf(w, 'en') >= MIN_ZIPF or ' ' in w]
                if _dropped:
                    audit.append({'path': f'{pos}/{num}.synonyms',
                                  'problem': 'dropped at generation (zipf < '
                                             f'{MIN_ZIPF}): {", ".join(_dropped)}'})
            except Exception:
                syn_pool = sorted(wn_entry['syn'])
            for w in syn_pool:
                lw = w.lower()
                if lw in REJECTED_SYNONYMS or lw in seen_syn:
                    continue
                if len(syns) >= MAX_SYN:
                    break
                syns.append({'word': w, 'nuance': ''})
                seen_syn.add(lw)
            audit.append({'path': f'{pos}/{num}.synonyms',
                          'problem': f'synonyms generated from OEWN synset members '
                                     f'({len(wn_entry["syn"])} candidates, '
                                     'POS-level, zipf-ordered)'})
        else:
            audit.append({'path': f'{pos}/{num}.synonyms',
                          'problem': f"synonyms empty: no OEWN synsets for '{word}' "
                                     f'({pos}) — WordNet is the syn source'
                                     + ('' if wn_idx is not None
                                        else ' (OEWN unavailable)')})
        # ANTONYMS: the sense's own Longman OPP first, then OEWN antonym
        # members (deterministic; cap 3; disjoint from this sense's synonyms).
        opp_list = [str(o).strip() for o in (src_s.get('opps') or []) if str(o).strip()]
        wn_ant = sorted(wn_entry['ant']) if wn_entry else []
        try:
            from wordfreq import zipf_frequency as _zfa
            wn_ant = [w for w in wn_ant
                      if _zfa(w, 'en') >= MIN_ZIPF or ' ' in w]
        except Exception:
            pass
        opp_lower = {o.lower() for o in opp_list}
        ant_pool = opp_list + [w for w in wn_ant if w.lower() not in opp_lower]
        for w in ant_pool:
            lw = w.lower()
            if lw in REJECTED_SYNONYMS or lw in {y['word'].lower() for y in syns}:
                continue
            if len(ants) >= MAX_ANT:
                break
            ants.append(w)
        if ant_pool:
            audit.append({'path': f'{pos}/{num}.antonyms',
                          'problem': f'antonyms from Longman OPP + OEWN antonym '
                                     f'({len(ant_pool)} candidates)'})
        # No example in the Longman entry -> no substitution is possible:
        # synonyms only from this sense's own SYN/thesaurus box (not captured
        # per-sense by the parser), so the safe default is empty.
        note = ''
        if not exs:
            syns, ants = [], []
            note = 'no example in Longman entry'
        sid = len(groups.setdefault(pos, [])) + 1
        groups[pos].append({
            'sense_id': sid,
            'definition_en': str(s.get('definition_en') or src_s['definition']),
            'ielts_priority': s.get('ielts_priority') or 'core',
            'ielts_skills': s.get('ielts_skills') or [],
            'register': s.get('register'),
            'grammar_pattern': _norm_gram(src_s['grammar'] or s.get('grammar_pattern')),
            'preposition': s.get('preposition'),
            'usage_note': None,
            'examples': exs,
            'synonyms': syns,
            'antonyms': ants,
        })
    card = {'word': word,
            'ipa_uk': f"/{src['pron_uk']}/" if src['pron_uk'] else None,
            'ipa_us': f"/{src['pron_us']}/" if src['pron_us'] else None,
            'cefr_level': out_json.get('cefr_level'),
            'ielts_useful': True,
            'academic_word_list': out_json.get('academic_word_list'),
            'senses_by_pos': [{'pos': p, 'senses': g} for p, g in groups.items()],
            'synant_by_sense': [], 'patterns_by_sense': [], 'fa_overrides': [],
            'ielts_meta': {}, 'word_family': out_json.get('word_family') or [],
            'audit_issues': audit}
    # mirror syn/ant into synant_by_sense for the app converter
    for p, g in groups.items():
        for s in g:
            card['synant_by_sense'].append({'sense_id': s['sense_id'], 'pos': p,
                                            'synonyms': s['synonyms'],
                                            'antonyms': s['antonyms'], 'note':
                                            'no example in Longman entry'
                                            if not s['examples'] else ''})
    # forced specialized flags (hidden in app default view, never deleted)
    for g in card['senses_by_pos']:
        for s in g['senses']:
            dom = SPECIALIZED_OVERRIDES.get((word, g['pos'], s['sense_id']))
            if dom:
                s['specialized'] = dom
            dup = HIDDEN_DUP_OVERRIDES.get((word, g['pos'], s['sense_id']))
            if dup:
                s['hidden_dup_of'] = dup  # reversible hide, never deleted
    return card


def main():
    ap = argparse.ArgumentParser(description='Fast single-call card engine')
    ap.add_argument('--words', nargs='+', required=True)
    ap.add_argument('--source', help='single source text file for all words')
    ap.add_argument('--source-dir', help='sources/<word>.txt per word')
    ap.add_argument('--out', default='/tmp/cards_out')
    ap.add_argument('--skip-existing', action='store_true')
    ap.add_argument('--existing-dir', default='cards/batch4',
                    help='extra directory checked by --skip-existing '
                         '(cross-run resume: repo cards)')
    ap.add_argument('--audit', action='store_true',
                    help='one extra self-audit call per word (default: off)')
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    llm = cp.make_llm()
    skipped = []
    for word in args.words:
        word = word.strip()
        fname = word.replace('/', '_').replace(' ', '_') + '.json'
        if args.skip_existing:
            hit = next((os.path.join(d, fname) for d in (args.out, args.existing_dir)
                        if d and os.path.exists(os.path.join(d, fname))
                        and cp._card_active(os.path.join(d, fname))), None)
            if hit:
                skipped.append(word)
                print(f'skip {word}: card already exists ({hit})', flush=True)
                continue
        src_path = args.source or (args.source_dir and
                                   os.path.join(args.source_dir,
                                                word.replace(' ', '_') + '.txt'))
        if not src_path or not os.path.exists(src_path):
            sys.exit(f'ERROR: source text for "{word}" not found ({src_path})')
        text = open(src_path, encoding='utf-8').read()
        src = parse_source(text, word)
        print(f'== {word} == source: {len(src["senses"])} senses, '
              f'{sum(len(s["examples"]) for s in src["senses"])} longman examples',
              flush=True)
        out = jparse_safe(llm(build_prompt(word, src)))
        card = build_card(word, src, out)
        if args.audit:
            issues = audit(llm, word, card, text)
            card['audit_issues'] = issues
        try:
            cp.reconcile_card(card)
            cp.flag_specialized(card)
        except Exception as ex:
            print(f'  reconcile failed ({ex}) - saved unvalidated', flush=True)
        cp.sync_synant(card)
        for warn in cp.validate_card_local(card, text):
            print('  WARN:', warn, flush=True)
        path = os.path.join(args.out, fname)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(card, f, ensure_ascii=False, indent=1)
        n_ex = sum(len(s['examples']) for g in card['senses_by_pos']
                   for s in g['senses'])
        print(f'  saved {path} ({len(card["senses_by_pos"])} POS, '
              f'{n_ex} verbatim longman examples)', flush=True)
    if skipped:
        print(f'\n{len(skipped)} word(s) skipped: {" ".join(skipped)}', flush=True)


def jparse_safe(text: str):
    try:
        return cp.jparse(text)
    except Exception:
        return {}


def audit(llm, word: str, card: dict, source: str) -> list:
    """One short self-audit call (optional, --audit)."""
    p = (f'Audit this flashcard JSON against the Longman source. Return ONLY '
         f'a JSON array of issues: [{{"path":"...","problem":"..."}}]. '
         f'Empty array [] if clean. Word: {word}\n\nSOURCE:\n{source[:6000]}'
         f'\n\nCARD:\n{json.dumps(card, ensure_ascii=False)[:6000]}')
    try:
        res = jparse_safe(llm(p))
        return res if isinstance(res, list) else []
    except Exception:
        return []


if __name__ == '__main__':
    main()
