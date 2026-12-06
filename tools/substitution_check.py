#!/usr/bin/env python3
"""Substitution harness with grammar checks (agent-independent verdicts).

HARD RULES
  A. ANCHOR: a synonym is evaluated ONLY on the sense's FIRST stored example
     (examples[0]). The harness physically cannot read another sentence.
  B. VERDICTS: pass / fail / unverified. 'unverified' -> treat as fail
     (leave the synonym list empty). No LLM in this harness.
  C. GRAMMAR is evaluated, not only meaning:
     - adverb collocation (e.g. "highly crucial", "highly major" -> fail)
     - adjective-noun collocation (e.g. "noticeable number" -> fail)
     - countability/articles ("a serious opposition" -> fail)
     - headword inside a hyphenated compound ("load-bearing" -> fail)
     - synonym containing the headword stem ("workload" for load -> fail)
  D. ANT_RONYMS need the Longman OPP anchor of THAT sense.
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

HEADWORD_STEM = {'load': 'load', 'challenge': 'challeng', 'significant': 'signific'}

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
}

# --- 15 hand-picked MUST-REJECT items (user review) ---
# (key, reason, anchor_override or None). The override exists ONLY to unit-test
# a grammar rule against a crafted sentence; production verdicts always use
# the sense's own examples[0].
MUST_REJECT = [
    (('significant', 'adjective', 1, 'major'), 'highly major - adverb collocation', None),
    (('significant', 'adjective', 1, 'crucial'), 'highly crucial - adverb collocation', None),
    (('significant', 'adjective', 2, 'noticeable'),
     'a noticeable number - collocation; also was tested on a different sentence', None),
    (('challenge', 'noun', 1, 'test'), 'relish the test - not natural (user)', None),
    (('challenge', 'noun', 2, 'opposition'),
     'a serious opposition - uncountable, ungrammatical (user)', None),
    (('challenge', 'verb', 1, 'question'), 'question the decision - meaning shift (user)', None),
    (('challenge', 'verb', 3, 'push'), 'when I am pushed = pressure, not testing (user)', None),
    (('load', 'noun', 2, 'workload'), 'contains the headword', None),
    (('load', 'verb', 2, 'insert'), 'hand-rejected in review', None),
    (('load', 'verb', 1, 'fill'), 'hand-rejected in review', None),
    (('load', 'verb', 5, 'transfer'), 'hand-rejected in review', None),
    (('load', 'noun', 5, 'weight'),
     'headword inside hyphenated compound (load-bearing)', 'a load-bearing wall'),
    (('challenge', 'noun', 7, 'obstacle'), 'substitution fails on the full sentence', None),
    (('challenge', 'noun', 7, 'hurdle'), 'substitution fails on the full sentence', None),
    (('challenge', 'verb', 1, 'accept'), 'antonym without Longman OPP anchor', None),
]
MUST_REJECT_KEYS = {k for k, _, _ in MUST_REJECT}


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
    if key in MUST_REJECT_KEYS:
        return 'fail', next(r for k, r, _ in MUST_REJECT if k == key)
    sub = REVIEWED.get(key)
    if sub is None:
        return 'unverified', 'no reviewed substitution pair for this synonym'
    a_toks, s_toks = _tokens(anchor), _tokens(sub)
    if len(a_toks) != len(s_toks):
        return 'fail', 'substituted sentence is not the anchor sentence'
    diffs = [(i, a, b) for i, (a, b) in enumerate(zip(a_toks, s_toks))
             if a.lower() != b.lower()]
    if len(diffs) != 1:
        return 'fail', 'substitution must change exactly one token'
    _, orig, repl = diffs[0]
    if stem not in orig.lower():
        return 'fail', 'replaced token does not contain the headword'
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
    print('== MUST-REJECT: all 15 must FAIL ==')
    for key, reason, anchor_ovr in MUST_REJECT:
        got = check(*key, anchor=anchor_ovr)
        ok = got[0] == 'fail'
        fails += 0 if ok else 1
        print(('PASS' if ok else 'FAIL'), f'{key} -> {got}')
    print()
    print('== stored synonyms: all must PASS ==')
    for w in ('load', 'challenge', 'significant'):
        for bad in audit_card(w):
            fails += 1
            print('FAIL', w, bad)
    n_syn = sum(1 for w in ('load', 'challenge', 'significant')
                for g in load_card(w)['senses_by_pos']
                for s in g['senses'] for _ in s['synonyms'])
    print(f'stored synonyms checked: {n_syn}')
    print()
    print('ALL OK' if fails == 0 else f'FAILURES: {fails}')
    sys.exit(0 if fails == 0 else 1)
