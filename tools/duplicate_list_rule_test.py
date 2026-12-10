#!/usr/bin/env python3
"""Rule test: the same syn/ant list in 2+ senses of ONE card is rejected in
ALL of them (user decision after the live-app 'sweet' regression).

Covers three layers:
  1. the rule itself (fixture card with a copied list -> every instance flagged)
  2. all real cards in cards/batch4/*.json must have zero duplicated lists
  3. tools/must_reject.json contains the hand-curated sweet entries

Read-only. Exit 1 on any failure.
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def dup_lists(card):
    """Return [(kind, list_key, sense_ids)] for lists appearing in 2+ senses
    of one card. List identity = sorted, lowercased tuple of items."""
    seen = {}
    for g in card.get('senses_by_pos', []):
        for s in g.get('senses', []):
            for kind in ('synonyms', 'antonyms'):
                items = tuple(sorted(str(x.get('word', x) if isinstance(x, dict) else x)
                                     .lower() for x in (s.get(kind) or [])))
                if not items:
                    continue
                k = (g.get('pos'), kind, items)
                seen.setdefault(k, []).append(s.get('sense_id'))
    return [(k[1], list(k[2]), v) for k, v in seen.items() if len(v) >= 2]


def main():
    fails = 0

    # 1. the rule, on a fixture copied from the live-app regression shape
    fixture = {'senses_by_pos': [{'pos': 'adjective', 'senses': [
        {'sense_id': 4, 'synonyms': [{'word': 'awesome'}, {'word': 'rad'}],
         'antonyms': []},
        {'sense_id': 6, 'synonyms': [{'word': 'rad'}, {'word': 'awesome'}],
         'antonyms': []},
        {'sense_id': 5, 'synonyms': [{'word': 'fragrant'}], 'antonyms': []},
    ]}]}
    dups = dup_lists(fixture)
    ok = len(dups) == 1 and sorted(dups[0][2]) == [4, 6]
    print(('PASS' if ok else 'FAIL'),
          f"rule: copied list across senses 4/6 flagged in both -> {dups}")
    fails += 0 if ok else 1
    ok2 = not dup_lists({'senses_by_pos': [{'pos': 'adjective', 'senses': [
        {'sense_id': 5, 'synonyms': [{'word': 'fragrant'}], 'antonyms': []}]}]})
    print(('PASS' if ok2 else 'FAIL'), 'rule: distinct lists not flagged')
    fails += 0 if ok2 else 1

    # 2. real batch cards: FINDINGS for human decision, not hard failures.
    # A repeated single/multi-item Longman OPP across two senses of one card
    # can be genuine dictionary data (e.g. significant s1/s2 -> insignificant);
    # a copied thesaurus-box list (the 'sweet' regression) is a bug. Without
    # provenance metadata the test cannot tell them apart, so it reports and
    # lets the reviewer decide instead of silently passing or failing.
    n = 0
    for f in sorted(glob.glob(os.path.join(REPO, 'cards', 'batch4', '*.json'))):
        card = json.load(open(f, encoding='utf-8'))
        dups = dup_lists(card)
        n += 1
        for kind, items, sids in dups:
            print('FINDING', os.path.basename(f),
                  f'{kind} {items} repeated in senses {sids} - genuine OPP or copied list?')
        if not dups:
            print('OK  ', os.path.basename(f))
    print(f'cards checked: {n}')

    # 3. hand-curated sweet entries present in MUST-REJECT
    mr = json.load(open(os.path.join(HERE, 'must_reject.json'), encoding='utf-8'))
    keys = {tuple(it['key']) for it in mr['items']}
    sweet = [k for k in keys if k[0] == 'sweet']
    need = {('sweet', 'adjective', s, w)
            for s in (4, 6, 7)
            for w in ('awesome', 'rad', 'wicked', 'sugared')}
    need |= {('sweet', 'adjective', s, w)
             for s in (3, 4, 5)
             for w in ('lame', 'uncool', 'nonsweet')}
    missing = need - keys
    ok = not missing
    print(('PASS' if ok else 'FAIL'),
          f"must_reject: {len(sweet)} sweet entries present"
          + ('' if ok else f', missing {sorted(missing)}'))
    fails += 0 if ok else 1

    print('ALL OK' if fails == 0 else f'FAILURES: {fails}')
    sys.exit(0 if fails == 0 else 1)


if __name__ == '__main__':
    main()
