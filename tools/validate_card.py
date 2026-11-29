#!/usr/bin/env python3
"""Validate rich-card JSON files against the card-quality rules.

Local checks (always): every sense has an example with a Persian
translation, definition_fa translates the whole definition (not one word),
no two senses share an identical synonym list, synonyms are unique.

Online checks (--online, via Datamuse): each synonym/antonym must carry a
part-of-speech tag matching the sense and a frequency consistent with a
common B2+ word - rejects rare/archaic/legal words like "carrus".

Usage:
  python3 tools/validate_card.py card1.json [card2.json ...] [--online]
"""
import argparse
import json
import re
import sys
import urllib.parse
import urllib.request

TAG_FOR = {'noun': 'n', 'verb': 'v', 'adjective': 'adj', 'adverb': 'adv'}
MIN_FREQ_PER_MILLION = 0.05


def dm_tags(word):
    url = ('https://api.datamuse.com/words?sp=' + urllib.parse.quote(word)
           + '&md=pf&max=1')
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


def check_card(card, online=False):
    errors = []
    warns = []
    seen_syn = {}
    for group in card.get('senses_by_pos', []):
        pos = str(group.get('pos', '?')).lower()
        tag = TAG_FOR.get(pos)
        for s in group.get('senses', []):
            sid = f"{pos}/{s.get('sense_id')}"
            fa = str(s.get('definition_fa') or '').strip()
            if fa and len(fa.split()) < 2:
                errors.append(f'{sid}: definition_fa a single word ("{fa}") - '
                              'must translate the whole definition')
            if not fa:
                errors.append(f'{sid}: definition_fa empty')
            if not s.get('examples'):
                errors.append(f'{sid}: no example')
            for ex in s.get('examples') or []:
                if not str(ex.get('fa') or '').strip():
                    errors.append(f'{sid}: example without Persian translation')
            syn_words = []
            for x in s.get('synonyms') or []:
                w = str(x.get('word', '') if isinstance(x, dict) else x).strip()
                if w:
                    syn_words.append(w)
            key = tuple(sorted(w.lower() for w in syn_words))
            if key and key in seen_syn:
                errors.append(f'{sid}: synonym list identical to sense '
                              f'{seen_syn[key]}')
            elif key:
                seen_syn[key] = sid
            if len(syn_words) != len(set(w.lower() for w in syn_words)):
                errors.append(f'{sid}: duplicate words inside synonym list')
            checks = [(w, syn_words, pos) for w in syn_words]
            checks += [(str(a).strip(), None, pos)
                       for a in s.get('antonyms') or [] if str(a).strip()]
            if online:
                for w, _, _ in checks:
                    if not re.fullmatch(r"[a-zA-Z' -]{2,}", w):
                        errors.append(f'{sid}: malformed word "{w}"')
                        continue
                    try:
                        tags, freq = dm_tags(w)
                    except Exception as ex2:
                        warns.append(f'{sid}: lookup failed for "{w}" ({ex2})')
                        continue
                    if tags is None:
                        errors.append(f'{sid}: "{w}" not found in Datamuse (not a word?)')
                        continue
                    if tag and not any(t in ('n', 'v', 'adj', 'adv', 'u') for t in tags):
                        warns.append(f'{sid}: "{w}" has no POS tags (unchecked)')
                    elif tag and tag not in tags and 'u' not in tags:
                        errors.append(f'{sid}: POS mismatch - "{w}" ({",".join(tags)}) '
                                      f'is not a {tag}-word but used for {pos} sense')
                    elif tag and sum(t in ('n', 'v', 'adj', 'adv') for t in tags) > 1:
                        warns.append(f'{sid}: "{w}" is multi-POS ({",".join(tags)}) - '
                                     'substitution test needed (replace the headword '
                                     'in this sense\'s example without changing the meaning?)')
                    if ' ' not in w and '-' not in w and freq \
                            and freq < MIN_FREQ_PER_MILLION:
                        errors.append(f'{sid}: "{w}" is too rare for B2+ '
                                      f'({freq}/million)')
    return errors, warns


def review_table(card):
    """Per-sense rows for the manual substitution test."""
    p2 = {f"{e.get('pos')}/{e.get('sense_id')}": e
          for e in card.get('synant_by_sense', []) if isinstance(e, dict)}
    for group in card.get('senses_by_pos', []):
        pos = group.get('pos', '?')
        for s in group.get('senses', []):
            sid = s.get('sense_id')
            syn = s.get('synonyms') or []
            ant = s.get('antonyms') or []
            if not syn and not ant:
                e = p2.get(f'{pos}/{sid}') or {}
                syn = e.get('synonyms') or []
                ant = e.get('antonyms') or []
            fw = lambda lst: ', '.join(x['word'] if isinstance(x, dict) else x
                                       for x in lst) or '-'
            ex = (s.get('examples') or [{}])[0]
            sp = f" [specialized:{s['specialized']}]" if s.get('specialized') else ''
            print(f'| {card.get("word")} | {sid} | {pos}{sp} | '
                  f'{s.get("definition_en", "")} | {fw(syn)} | {fw(ant)} | '
                  f'{ex.get("en", "")} |')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cards', nargs='+')
    ap.add_argument('--online', action='store_true',
                    help='also verify POS + frequency of every synonym/antonym via Datamuse')
    ap.add_argument('--review', action='store_true',
                    help='print a per-sense review table (for the manual substitution test)')
    args = ap.parse_args()
    bad = 0
    for path in args.cards:
        try:
            card = json.load(open(path, encoding='utf-8'))
        except Exception as e:
            print(f'{path}: INVALID JSON ({e})')
            bad += 1
            continue
        name = card.get('word', path)
        errors, warns = check_card(card, online=args.online)
        n_senses = sum(len(g.get('senses', [])) for g in card.get('senses_by_pos', []))
        print(f'{name}: {n_senses} senses, {len(errors)} errors, {len(warns)} warnings')
        for e in errors:
            print('  ERROR:', e)
        for w in warns:
            print('  warn :', w)
        bad += bool(errors)
        if args.review:
            review_table(card)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
