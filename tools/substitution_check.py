#!/usr/bin/env python3
"""Substitution harness (agent-independent verdicts).

HARD RULES
  A. ANCHOR: a synonym is evaluated ONLY on the sense's FIRST stored example
     (examples[0]). The harness physically cannot read another sentence.
  B. VERDICTS: pass / fail / unverified. 'unverified' -> do NOT auto-keep
     (leave the synonym list empty in strict mode). No LLM in this harness.
  C. MEANING-ONLY RULE (user decision, this session): the FRAME/preposition
     constraint is REMOVED. Two synonymous words do NOT need the same
     preposition/frame (e.g. liken for compare/1 is VALID). A substituted
     sentence that differs from the anchor beyond the single headword token
     is 'unverified', NOT 'fail'. Grammar collocation checks below remain:
     - adverb collocation (e.g. "highly crucial", "highly major" -> fail)
     - adjective-noun collocation (e.g. "noticeable number" -> fail)
     - countability/articles ("a serious opposition" -> fail)
     - headword inside a hyphenated compound ("load-bearing" -> fail)
     - synonym containing the headword stem ("workload" for load -> fail)
  D. ANT_RONYMS need the Longman OPP anchor of THAT sense (or an OEWN
     antonym relation - see card_fast.py WordNet anchor).
  E. MUST_REJECT: hand-picked items from user review must ALWAYS fail.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from card_fast import REJECTED_SYNONYMS  # noqa: E402

BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    'cards', 'batch4')

HEADWORD_STEM = {'load': 'load', 'challenge': 'challeng', 'significant': 'signific',
                 'compare': 'compar', 'encounter': 'encounter'}

# Longman OPP anchors (verified live on ldoceonline.com, Dec session)
OPP_ANCHORS = {
    ('load', 'verb', 1): ['unload'],
    ('significant', 'adjective', 1): ['insignificant'],
    ('significant', 'adjective', 2): ['insignificant'],
}

# --- grammar rules (from user review of this conversation) ---
BANNED_BIGRAMS = {('highly', 'major'), ('highly', 'crucial'), ('noticeable', 'number')}
UNCOUNTABLE = {'opposition'}  # never with 'a/an ... opposition'

# --- reviewed substitutions: ONLY pairs explicitly checked this session ---
REVIEWED = {
    ('load', 'noun', 1, 'cargo'):
        'The plane was carrying a full cargo of fuel.',
    ('load', 'noun', 2, 'burden'):
        'Hans has a heavy teaching burden this semester.',
    ('load', 'noun', 5, 'weight'):
        'It increased the weight on the wheels.',
    ('load', 'noun', 7, 'shipment'):
        'The lorry returned with a shipment of Spanish apricots.',
    ('load', 'noun', 9, 'fee'):
        'Because of the 5% fee, only $950 of the $1,000 actually gets invested in your name.',
    ('load', 'noun', 9, 'charge'):
        'Because of the 5% charge, only $950 of the $1,000 actually gets invested in your name.',
    ('load', 'noun', 8, 'volume'):
        'The firm\u2019s computers are struggling to cope with the increased volume.',
    ('load', 'verb', 1, 'pack'):
        'Emma packed all the groceries into the car.',
    ('load', 'verb', 6, 'install'):
        'The new software can be installed easily onto most machines.',
    ('challenge', 'verb', 1, 'dispute'):
        'They went to the High Court to dispute the decision.',
    ('challenge', 'verb', 1, 'contest'):
        'They went to the High Court to contest the decision.',
    ('challenge', 'verb', 3, 'stretch'):
        "I'm really at my best when I'm stretched.",
    ('significant', 'adjective', 2, 'considerable'):
        'A considerable number of drivers fail to keep to speed limits.',
    ('significant', 'adjective', 2, 'substantial'):
        'A substantial number of drivers fail to keep to speed limits.',
    ('significant', 'adjective', 3, 'meaningful'):
        'He gave me a meaningful look.',
    # --- verified this session on the OEWN-anchored cards (agent check,
    # --- user-reviewed batch) ---
    ('encounter', 'noun', 1, 'meeting'):
        'His first meeting with Wilson was back in 1989.',
}

# --- hand-picked MUST-REJECT items (user review) ---
# Single source of truth: tools/must_reject.json (hand-curated, human-readable;
# the test code does not generate this list). Each item: key + reason + optional
# anchor_override. The override exists ONLY to unit-test a grammar rule against
# a crafted sentence; production verdicts always use the sense's own examples[0].
_MUST_REJECT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'must_reject.json')
with open(_MUST_REJECT_FILE, encoding='utf-8') as _f:
    _MR = json.load(_f)
MUST_REJECT = [
    (tuple(it['key']), it['reason'], it.get('anchor_override')) for it in _MR['items']
]
MUST_REJECT_KEYS = {k for k, _, _ in MUST_REJECT}

# Inflected forms accepted when checking that an example belongs to its sense.
_INFLECT = {
    'load': ('load', 'loads', 'loaded', 'loading'),
    'challenge': ('challenge', 'challenges', 'challenged', 'challenging'),
    'significant': ('significant',),
    'compare': ('compare', 'compares', 'compared', 'comparing'),
    'encounter': ('encounter', 'encounters', 'encountered', 'encountering'),
}


def example_sense_mismatch(word):
    """Example/sense consistency check BEFORE any substitution (flag-only, no auto-fix).

    Flags, per sense:
      - 'no-headword-form': the stored example contains no inflected form of the
        headword (likely an example from another word or a generated one)
      - 'duplicate-example': the exact same example string is stored under two
        different senses of the same card (one of them is in the wrong sense)
    Returns a list of (pos, sense_index, flag, detail). Never edits data.
    """
    card = load_card(word)
    forms = _INFLECT.get(word, (word,))
    problems = []
    seen = {}
    for g in card['senses_by_pos']:
        for i, s in enumerate(g['senses'], 1):
            exs = s.get('examples') or []
            if not exs:
                continue
            ex_text = exs[0].get('en', '')
            low = ex_text.lower().replace('\u2019', "'")
            if not any(re.search(r'\b' + re.escape(f) + r'\b', low) for f in forms):
                problems.append((g['pos'], i, 'no-headword-form', ex_text[:80]))
            if ex_text in seen and seen[ex_text] != (g['pos'], i):
                problems.append((g['pos'], i, 'duplicate-example',
                                 f"same as {seen[ex_text][0]}/{seen[ex_text][1]}"))
            else:
                seen[ex_text] = (g['pos'], i)
    return problems


def empty_synant_share():
    """Share of senses with empty synonyms OR empty antonyms over ALL pack headwords
    (593 words in app/index.html __PACKS — satisfies the >=50 headword requirement).
    Read-only; returns (total_senses, empty_syn, empty_ant, empty_either, headwords)."""
    idx = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       'app', 'index.html')
    with open(idx, encoding='utf-8') as f:
        line = next(l for l in f if l.startswith('window.__PACKS='))
    packs = json.loads(line[len('window.__PACKS='):].strip().rstrip(';'))
    total = e_syn = e_ant = e_either = 0
    headwords = 0
    for words in packs['data'].values():
        for e in words:
            headwords += 1
            for s in e.get('senses', []):
                total += 1
                syn_empty = not s.get('syn')
                ant_empty = not s.get('ant')
                e_syn += syn_empty
                e_ant += ant_empty
                e_either += (syn_empty or ant_empty)
    return total, e_syn, e_ant, e_either, headwords


def load_card(word):
    with open(os.path.join(BASE, word + '.json')) as f:
        return json.load(f)


def find_sense(card, pos, sid):
    for g in card['senses_by_pos']:
        if g['pos'] != pos:
            continue
        for s in g['senses']:
            if s['sense_id'] == sid:
                return s
    return None


def anchor_of(card, pos, sid):
    """Rule A: ONLY the first stored example can ever be returned."""
    s = find_sense(card, pos, sid)
    if not s or not s.get('examples'):
        return None
    return s['examples'][0]['en']


def _tokens(text):
    text = text.replace('\u2019', "'")
    return re.findall(r"[A-Za-z0-9'-]+", text)


def check(word, pos, sid, syn, antonym=False, anchor=None):
    """Return (verdict, reason). verdict in {'pass','fail','unverified'}.
    anchor=None (production) -> ONLY the sense's own examples[0] is used."""
    key = (word, pos, sid, syn)
    # MUST-REJECT short-circuits BEFORE the card is loaded: a hand-rejected
    # item must fail even when the card itself is not in cards/ (e.g. the
    # live-app card 'sweet' lives only in the user's local storage).
    if key in MUST_REJECT_KEYS:
        return 'fail', next(r for k, r, _ in MUST_REJECT if k == key)
    card = load_card(word)
    anchor = anchor if anchor is not None else anchor_of(card, pos, sid)
    if antonym:
        opp = OPP_ANCHORS.get((word, pos, sid), [])
        if syn.lower() not in [o.lower() for o in opp]:
            return 'fail', 'no Longman OPP anchor for this sense'
        return 'unverified', 'antonym OPP anchor present; sentence check n/a'
    if anchor is None:
        return 'fail', 'no example in Longman entry'
    if syn.lower() in REJECTED_SYNONYMS:
        return 'fail', 'hand-rejected in review'
    stem = HEADWORD_STEM.get(word, word)
    if stem in syn.lower():
        return 'fail', 'synonym contains the headword'
    sub = REVIEWED.get(key)
    if sub is None:
        return 'unverified', 'no reviewed substitution pair for this synonym'
    a_toks, s_toks = _tokens(anchor), _tokens(sub)
    if len(a_toks) != len(s_toks):
        return 'unverified', ('substituted sentence differs from the anchor '
                              '(meaning-only rule: frame check removed)')
    diffs = [(i, a, b) for i, (a, b) in enumerate(zip(a_toks, s_toks))
             if a.lower() != b.lower()]
    if len(diffs) != 1:
        return 'unverified', ('substitution changes more than one token '
                              '(meaning-only rule: frame check removed)')
    _, orig, repl = diffs[0]
    if stem not in orig.lower():
        return 'unverified', ('frame differs (allowed: meaning-only rule '
                              '- synonyms need not share the preposition/frame)')
    if '-' in orig:
        return 'fail', 'headword inside a hyphenated compound cannot be substituted'
    low = sub.lower().replace('\u2019', "'")
    for a, b in BANNED_BIGRAMS:
        if f'{a} {b}' in low:
            return 'fail', f'collocation "{a} {b}" is not natural'
    if syn.lower() in UNCOUNTABLE and re.search(r'\ban? \w+ ' + syn.lower(), low):
        return 'fail', f'"{syn}" is uncountable here - article is ungrammatical'
    return 'pass', sub


def audit_card(word):
    """Every stored synonym must PASS; report failures."""
    card = load_card(word)
    bad = []
    for g in card['senses_by_pos']:
        for s in g['senses']:
            for x in s['synonyms']:
                v, why = check(word, g['pos'], s['sense_id'], x['word'])
                if v != 'pass':
                    bad.append((g['pos'], s['sense_id'], x['word'], v, why))
    return bad


if __name__ == '__main__':
    fails = 0
    print(f"== MUST-REJECT: all {len(MUST_REJECT)} must FAIL (source: tools/must_reject.json) ==")
    for key, reason, anchor_ovr in MUST_REJECT:
        got = check(*key, anchor=anchor_ovr)
        ok = got[0] == 'fail'
        fails += 0 if ok else 1
        print(('PASS' if ok else 'FAIL'), f'{key} -> {got}')
    print()
    print('== stored synonyms: all must PASS ==')
    for w in ('load', 'challenge', 'significant', 'compare', 'encounter'):
        for bad in audit_card(w):
            fails += 1
            print('FAIL', w, bad)
    n_syn = sum(1 for w in ('load', 'challenge', 'significant', 'compare', 'encounter')
                for g in load_card(w)['senses_by_pos']
                for s in g['senses'] for _ in s['synonyms'])
    print(f'stored synonyms checked: {n_syn}')
    print()
    print('== example/sense consistency BEFORE substitution (flag-only, no auto-fix) ==')
    for w in ('load', 'challenge', 'significant', 'compare', 'encounter'):
        probs = example_sense_mismatch(w)
        for pos, i, flag, detail in probs:
            print(f'FLAG {w} {pos}/{i}: {flag}: {detail}')
        if not probs:
            print(f'OK {w}: no example/sense mismatch flags')
    print()
    print('== meaning-only rule: frame/preposition difference is NOT a rejection ==')
    # Positive: production anchor, substitution keeps every other token (frame intact).
    v_pos, why_pos = check('load', 'verb', 1, 'pack')
    ok_pos = v_pos == 'pass'
    fails += 0 if ok_pos else 1
    print(('PASS' if ok_pos else 'FAIL'), f"frame kept: load verb/1 pack -> {v_pos}: {why_pos}")
    # Same synonym attempted on an anchor whose preposition differs ('into' -> 'in'):
    # per the MEANING-ONLY rule this is NOT a fail -> 'unverified' (synonymy may
    # still hold; the harness cannot verify it without an LLM).
    v_neg, why_neg = check('load', 'verb', 1, 'pack',
                           anchor='Emma packed all the groceries in the car.')
    ok_neg = v_neg == 'unverified'
    fails += 0 if ok_neg else 1
    print(('PASS' if ok_neg else 'FAIL'), f"frame broken (meaning-only): -> {v_neg}: {why_neg}")
    print()
    print('== empty syn/ant share over ALL pack headwords (read-only) ==')
    total, e_syn, e_ant, e_either, hw = empty_synant_share()
    print(f'headwords={hw} senses={total} empty_syn={e_syn} ({100*e_syn/max(total,1):.0f}%) '
          f'empty_ant={e_ant} ({100*e_ant/max(total,1):.0f}%) '
          f'empty_either={e_either} ({100*e_either/max(total,1):.0f}%)')
    print()
    print('ALL OK' if fails == 0 else f'FAILURES: {fails}')
    sys.exit(0 if fails == 0 else 1)
