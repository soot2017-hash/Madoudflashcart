#!/usr/bin/env python3
"""Re-insert user-approved syn/ant entries the judge may have dropped.

tools/judge_approved.json records explicit user decisions (substitution test
passed by hand). Run AFTER card_pipeline (with JUDGE_ON=1) so a strict judge
cannot delete these. Keeps SAB <-> senses aligned via sync/publish.

Usage:
  python3 tools/reassert_approved.py --cards /tmp/batch
  python3 tools/reassert_approved.py --cards /tmp/batch --words reduce benefit
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card_pipeline as cp  # noqa: E402


def items(lst):
    return list(lst or [])


def word_of(x):
    return x.get('word') if isinstance(x, dict) else str(x)


def find_sense(card, pos, sid):
    for group in card.get('senses_by_pos', []):
        if group.get('pos') == pos:
            for s in group.get('senses', []):
                if s.get('sense_id') == sid:
                    return s
    return None


def find_sab(card, pos, sid):
    for e in card.get('synant_by_sense', []):
        if isinstance(e, dict) and e.get('pos') == pos and e.get('sense_id') == sid:
            return e
    return None


MAX_SYN = 3
MAX_ANT = 3


def _enforce_caps(card):
    """After merging ALL sources (engine + judge + user-approved): cap every
    sense at 3 synonyms / 3 antonyms, drop hand-rejected words, remove any
    Persian leftovers, and keep each synonym word in at most one sense."""
    rejected = cp and getattr(cp, 'REJECTED_SYNONYMS', set())
    seen_syn = set()
    for group in card.get('senses_by_pos', []):
        for s in group.get('senses', []):
            for field, cap in (('synonyms', MAX_SYN), ('antonyms', MAX_ANT)):
                lst = s.get(field)
                if not isinstance(lst, list):
                    continue
                kept = []
                for x in lst:
                    w = word_of(x)
                    if w.lower() in rejected:
                        continue
                    # cross-sense uniqueness applies to SYNONYMS only;
                    # antonyms may repeat across senses (e.g. unload)
                    if field == 'synonyms':
                        if w.lower() in seen_syn:
                            continue
                        seen_syn.add(w.lower())
                    if isinstance(x, dict):
                        x['nuance'] = ''  # no Persian, no legacy notes
                    kept.append(x)
                    if len(kept) >= cap:
                        break
                s[field] = kept
    # mirror caps into the SAB layer
    for e in card.get('synant_by_sense', []):
        if not isinstance(e, dict):
            continue
        for field, cap in (('synonyms', MAX_SYN), ('antonyms', MAX_ANT)):
            lst = e.get(field)
            if isinstance(lst, list) and len(lst) > cap:
                e[field] = lst[:cap]


def reassert(card, word, approved):
    restored = []
    for a in approved:
        if a['word'] != word:
            continue
        field = 'synonyms' if a['kind'] == 'syn' else 'antonyms'
        cap = MAX_SYN if a['kind'] == 'syn' else MAX_ANT
        for obj in (find_sense(card, a['pos'], a['sense_id']),
                    find_sab(card, a['pos'], a['sense_id'])):
            if obj is None:
                continue
            cur = {word_of(x).lower() for x in items(obj.get(field))}
            for kw in a.get('keep', []):
                if kw.lower() not in cur and len(items(obj.get(field))) < cap \
                        and kw.lower() not in (cp.REJECTED_SYNONYMS
                                               if hasattr(cp, 'REJECTED_SYNONYMS')
                                               else set()):
                    if a['kind'] == 'syn':
                        obj.setdefault(field, []).append(
                            {'word': kw, 'nuance': 'user-approved'})
                    else:
                        obj.setdefault(field, []).append(kw)
                    restored.append(f"{a['pos']}/{a['sense_id']}:{kw}")
    if restored:
        _enforce_caps(card)
        cp.sync_synant(card)
        cp.publish_synant(card)
    return restored


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cards', required=True, help='directory with <word>.json cards')
    ap.add_argument('--approved', default=os.path.join(HERE, 'judge_approved.json'))
    ap.add_argument('--words', nargs='*', default=None,
                    help='limit to these words (default: all entries)')
    args = ap.parse_args()

    with open(args.approved, encoding='utf-8') as f:
        approved = json.load(f)
    if args.words is not None:
        wanted = {w.replace(' ', '_') for w in args.words}
        approved = [a for a in approved
                    if a['word'].replace(' ', '_') in wanted]

    touched = set()
    for a in approved:
        if a['word'] in touched:
            continue
        touched.add(a['word'])
        path = os.path.join(args.cards, a['word'].replace(' ', '_') + '.json')
        if not os.path.exists(path):
            print(f'  SKIP {a["word"]} (no card file)', flush=True)
            continue
        card = json.load(open(path, encoding='utf-8'))
        restored = reassert(card, a['word'], approved)
        if restored:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(card, f, ensure_ascii=False, indent=1)
            print(f'  user-approved restored {a["word"]}: {restored}', flush=True)
        else:
            print(f'  user-approved intact {a["word"]}', flush=True)


if __name__ == '__main__':
    main()
