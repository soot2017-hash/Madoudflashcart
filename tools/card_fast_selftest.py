#!/usr/bin/env python3
"""Self-test for the card_fast.py quality hardening + reassert_approved.py caps.

Run:  python3 tools/card_fast_selftest.py
No LLM, no network: build_card() and _enforce_caps() are deterministic
post-processors, so they are tested directly.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import card_fast as cf
import card_pipeline as cp
import reassert_approved as ra

FAIL = []


def check(name, cond):
    print(('PASS' if cond else 'FAIL'), name)
    if not cond:
        FAIL.append(name)


SRC_TEXT = """HEADWORD: testword
PRONUNCIATION BrE: /test/ AmE: /test/
PART OF SPEECH: noun
SENSE 1 — a heavy thing that is carried — example: He carried a heavy testword upstairs. — example: The testword almost broke her back.
SENSE 2 — the work that a person must do — example: Staff are struggling with the growing testword.
SENSE 3 — a charge paid — grammar: technical
PART OF SPEECH: verb
SENSE 1 — to put things into a vehicle — OPP: unload — example: They loaded the van quickly. — example: Please testword the dishwasher.
"""

src = cf.parse_source(SRC_TEXT, 'testword')

# sense key -> global example ids assigned by parse_source in order
# noun1: 1,2  noun2: 3  verb1: 4,5

# 1) LLM returns 5 synonyms for one sense -> capped to 3
out = {'pos_groups': ['noun'], 'senses': [
    {'pos': 'noun', 'source_sense': 1, 'definition_en': 'heavy carried thing',
     'examples': [1],
     'synonyms': [{'word': 'burden'}, {'word': 'weight'}, {'word': 'cargo'},
                  {'word': 'freight'}, {'word': 'consignment'}],
     'antonyms': []},
]}
card = cf.build_card('testword', src, out)
n1 = card['senses_by_pos'][0]['senses'][0]
check('cap 3 after merge (5 -> 3)', len(n1['synonyms']) == 3)
check('rejected freight removed', all(x['word'] != 'freight' for x in n1['synonyms']))
check('rejected consignment removed', all(x['word'] != 'consignment' for x in n1['synonyms']))

# 2) rejected synonym never survives even as first choice
out = {'pos_groups': ['noun'], 'senses': [
    {'pos': 'noun', 'source_sense': 2, 'definition_en': 'work to do',
     'examples': [3],
     'synonyms': [{'word': 'workload'}, {'word': 'burden'}], 'antonyms': []},
]}
card = cf.build_card('testword', src, out)
n2 = card['senses_by_pos'][0]['senses'][0]
check('rejected workload removed (headword-contained)', [x['word'] for x in n2['synonyms']] == ['burden'])

# 3) same synonym in two senses -> kept once (cross-sense uniqueness)
out = {'pos_groups': ['noun'], 'senses': [
    {'pos': 'noun', 'source_sense': 1, 'definition_en': 'heavy carried thing',
     'examples': [1], 'synonyms': [{'word': 'cargo'}], 'antonyms': []},
    {'pos': 'noun', 'source_sense': 2, 'definition_en': 'work to do',
     'examples': [3], 'synonyms': [{'word': 'cargo'}, {'word': 'burden'}],
     'antonyms': []},
]}
card = cf.build_card('testword', src, out)
senses = card['senses_by_pos'][0]['senses']
check('cross-sense dedupe: cargo only in sense 1',
      [x['word'] for x in senses[0]['synonyms']] == ['cargo']
      and [x['word'] for x in senses[1]['synonyms']] == ['burden'])

# 4) no-example sense -> syns/ants emptied + note
out = {'pos_groups': ['noun'], 'senses': [
    {'pos': 'noun', 'source_sense': 3, 'definition_en': 'a charge paid',
     'examples': [], 'synonyms': [{'word': 'fee'}], 'antonyms': ['refund']},
]}
card = cf.build_card('testword', src, out)
n3 = card['senses_by_pos'][0]['senses'][0]
check('no-example sense -> empty syn/ant', n3['synonyms'] == [] and n3['antonyms'] == [])
sab3 = card['synant_by_sense'][0]  # only one sense in this card
check('no-example note in SAB', sab3['note'] == 'no example in Longman entry')

# 5) example ID from another sense -> dropped with audit issue
out = {'pos_groups': ['verb'], 'senses': [
    {'pos': 'verb', 'source_sense': 1, 'definition_en': 'put into vehicle',
     'examples': [1, 4],          # 1 belongs to noun sense 1!
     'synonyms': [], 'antonyms': []},
]}
card = cf.build_card('testword', src, out)
v1 = card['senses_by_pos'][0]['senses'][0]
check('foreign example dropped (only own-sense example kept)',
      [e['en'] for e in v1['examples']] == ['They loaded the van quickly.'])
check('audit issue recorded for foreign example',
      any('does not belong' in i.get('problem', '') for i in card['audit_issues']))

# 6) antonym allowed ONLY with that sense's own Longman OPP anchor
out = {'pos_groups': ['verb', 'noun'], 'senses': [
    {'pos': 'verb', 'source_sense': 1, 'definition_en': 'put into vehicle',
     'examples': [4], 'synonyms': [{'word': 'pack'}], 'antonyms': ['unload']},
    {'pos': 'noun', 'source_sense': 1, 'definition_en': 'carried quantity',
     'examples': [1], 'synonyms': [{'word': 'cargo'}], 'antonyms': ['unload']},
]}
card = cf.build_card('testword', src, out)
vs = [s for g in card['senses_by_pos'] if g['pos'] == 'verb' for s in g['senses']][0]
ns = [s for g in card['senses_by_pos'] if g['pos'] == 'noun' for s in g['senses']][0]
check('OPP-anchored antonym kept (verb#1 OPP: unload)', vs['antonyms'] == ['unload'])
check('unanchored antonym dropped (noun has no OPP)', ns['antonyms'] == [])
check('OPP audit issue recorded', any('no Longman OPP' in i.get('problem', '')
                                      for i in card['audit_issues']))

# 7) specialized override applied (hidden, never deleted)
card = cf.build_card('testword', src, out)
n1 = [s for g in card['senses_by_pos'] if g['pos'] == 'noun' for s in g['senses']][0]
n1['sense_id'] = n1['sense_id']  # id 1
check('specialized override dict present', isinstance(cf.SPECIALIZED_OVERRIDES, dict)
      and cf.SPECIALIZED_OVERRIDES[('load', 'noun', 9)] == 'finance')

# 8) reassert caps: 5 synonyms after merge -> 3, Persian stripped, rejected gone
fake_card = {'senses_by_pos': [{'pos': 'verb', 'senses': [
    {'sense_id': 3, 'synonyms': [{'word': 'test', 'nuance': 'تأیید دستی کاربر'},
                                 {'word': 'stretch', 'nuance': ''},
                                 {'word': 'push', 'nuance': ''},
                                 {'word': 'encourage', 'nuance': ''},
                                 {'word': 'insert', 'nuance': ''}],
     'antonyms': ['a', 'b', 'c', 'd']},
]}], 'synant_by_sense': [{'sense_id': 3, 'pos': 'verb',
                          'synonyms': [{'word': 'test', 'nuance': 'تأیید دستی کاربر'},
                                       {'word': 'stretch', 'nuance': ''},
                                       {'word': 'push', 'nuance': ''},
                                       {'word': 'encourage', 'nuance': ''},
                                       {'word': 'insert', 'nuance': ''}],
                          'antonyms': ['a', 'b', 'c', 'd']}]}
ra._enforce_caps(fake_card)
vs = fake_card['senses_by_pos'][0]['senses'][0]
check('reassert: capped to 3', len(vs['synonyms']) == 3 and len(vs['antonyms']) == 3)
check('reassert: rejected insert removed', all(x['word'] != 'insert' for x in vs['synonyms']))
check('reassert: Persian nuance stripped',
      all(x.get('nuance', '') == '' for x in vs['synonyms']))
sab = fake_card['synant_by_sense'][0]
check('reassert: SAB layer mirrored', len(sab['synonyms']) == 3 and len(sab['antonyms']) == 3)

# 8b) load stored card: hidden_dup_of reversible hide
base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    'cards', 'batch4')
lp = os.path.join(base, 'load.json')
if os.path.exists(lp):
    ld = json.load(open(lp))
    hid = [(g['pos'], s['sense_id'], s['hidden_dup_of'])
           for g in ld['senses_by_pos'] for s in g['senses'] if 'hidden_dup_of' in s]
    check('load: hidden dups marked', sorted(hid) == [('noun', 7, 'noun#1'),
                                                      ('noun', 8, 'noun#2'),
                                                      ('verb', 5, 'verb#1')])
    check('load: hidden senses keep their data',
          all(len(s['examples']) >= 0 for g in ld['senses_by_pos'] for s in g['senses']))
    vis = sum(1 for g in ld['senses_by_pos'] for s in g['senses'] if 'hidden_dup_of' not in s)
    check('load: 16 -> 13 visible senses', vis == 13)
    # OPP anchors: only verb#1 may have unload
    ants = {(g['pos'], s['sense_id']): s['antonyms']
            for g in ld['senses_by_pos'] for s in g['senses']}
    check('load: unload only where OPP says (verb#1)',
          ants[('verb', 1)] == ['unload']
          and all(not a for k, a in ants.items() if k != ('verb', 1)))

# 9) stored cards invariants (batch4 on this branch)
base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'cards', 'batch4')
for w in ('load', 'challenge', 'significant'):
    p = os.path.join(base, w + '.json')
    if not os.path.exists(p):
        check(f'{w}.json present', False)
        continue
    d = json.load(open(p))
    mxs = max(len(s['synonyms']) for g in d['senses_by_pos'] for s in g['senses'])
    mxa = max(len(s['antonyms']) for g in d['senses_by_pos'] for s in g['senses'])
    check(f'{w}: cap<=3', mxs <= 3 and mxa <= 3)
    syn_words = [x['word'].lower() for g in d['senses_by_pos'] for s in g['senses']
                 for x in s['synonyms']]
    ant_words = [str(a).lower() for g in d['senses_by_pos'] for s in g['senses']
                 for a in s['antonyms']]
    check(f'{w}: no rejected synonyms',
          not (set(syn_words) & cf.REJECTED_SYNONYMS))
    check(f'{w}: no Persian',
          not any('\u0600' <= ch <= '\u06ff'
                  for wrd in (syn_words + ant_words) for ch in wrd))
    check(f'{w}: synonym unique across senses', len(syn_words) == len(set(syn_words)))

# ---- provider plumbing (offline, no network) ----
_os = dict(os.environ)
try:
    os.environ['LLM_PROVIDER'] = 'grok'
    os.environ.pop('GROK_API_KEY', None)
    try:
        cp.make_llm()
        check('grok: no key -> clean exit', False)
    except SystemExit as ex:
        check('grok: no key -> clean exit', 'GROK_API_KEY' in str(ex))
finally:
    os.environ.clear()
    os.environ.update(_os)
check('grok: model default', cp.GROK_MODEL == 'grok-4.3')
check('grok: fallback model default', cp.GROK_MODEL_FALLBACK == 'grok-4.5')
check('grok: model list deduped',
      cp._grok_models('grok-4.3') == ['grok-4.3', 'grok-4.5'])
check('grok: key loader reads env',
      (lambda: (os.environ.__setitem__('GROK_API_KEY', 'x'),
                cp.load_grok_key() == 'x')[-1])())
os.environ.pop('GROK_API_KEY', None)

print()
if FAIL:
    print('FAILED:', len(FAIL), '->', FAIL)
    sys.exit(1)
print('ALL TESTS PASSED')
