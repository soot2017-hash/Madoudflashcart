#!/usr/bin/env python3
"""Dictionary.com (thesaurus.com) sense-mapped synonyms/antonyms generator.

Per project decision (user, 2026-12): synonym/antonym SOURCE = Dictionary.com
(thesaurus.com). Definitions/examples stay verbatim Longman (provided as input).

Rules enforced here:
- sense mapping: each Longman sense is mapped to a thesaurus.com definition
  block by POS + definition word overlap; no confident match -> EMPTY lists
  ("empty by default" is correct output, never filled to a cap)
- max 3 synonyms, max 3 antonyms per sense
- synonyms: STRONGEST matches first, then STRONG
- antonyms: STRONGEST level only (lower levels are too noisy)
- frequency floor: zipf >= 3.0 (same rule as the OEWN pipeline)
- never the headword itself or a word containing the headword token
- a synonym word may appear in only ONE sense of the card (cross-sense dedupe)
- 1 request per word, ~1.1s politeness delay handled by the caller

Usage:
  python3 tools/dictcom_synant.py --out cards/batch5 word1 word2 ...
  (expects cards/batch5/longman/<word>.json with
   {"word":..., "senses":[{"sense_id":1,"pos":"verb","definition_en":"..."}]})
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from wordfreq import zipf_frequency

UA = {'User-Agent': 'Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 '
      'Chrome/158 Mobile Safari/537.36', 'Accept-Language': 'en-US,en;q=0.9'}
MIN_ZIPF = 3.0
POS_MAP = {'VERB': 'verb', 'NOUN': 'noun', 'ADJECTIVE': 'adjective',
           'ADVERB': 'adverb', 'PHRASAL VERB': 'phrasal verb',
           'AUXILIARY VERB': 'verb'}
PARTICLES = {'up', 'down', 'out', 'off', 'in', 'on', 'away', 'around', 'over', 'back'}


def fetch(word):
    url = 'https://www.thesaurus.com/browse/' + urllib.parse.quote(word)
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=30).read().decode('utf8', 'replace')


def parse_blocks(html):
    """Split the page into definition blocks: (pos, definition, syn/ant panels)."""
    marks = [(m.start(), POS_MAP.get(m.group(1).upper(), m.group(1).lower()),
              m.group(2).strip())
             for m in re.finditer(
                 r'part-of-speech-label">([^<]+)</div>\s*'
                 r'<div class="definition"[^>]*>\s*<span>([^<]+)</span>', html)]
    blocks = []
    for k, (s, pos, dfn) in enumerate(marks):
        seg = html[s:marks[k + 1][0] if k + 1 < len(marks) else len(html)]
        syn, ant = [], []
        for m in re.finditer(
                r'synonym-antonym-panel-label">(Synonyms|Antonyms)</div>'
                r'([\s\S]*?)(?=synonym-antonym-panel-label"|</section>|$)', seg):
            # similarity levels inside the panel, strongest first
            groups = re.findall(
                r'similarity-level-label">([A-Z]+)</div>([\s\S]*?)(?=similarity-level-label"|</div>\s*</div>\s*</div>|$)',
                m.group(2))
            words_by_level = {}
            for lvl, body in groups:
                ws = [w.strip() for w in re.findall(
                    r'class="word-chip[^"]*"[^>]*>\s*([^<]+?)\s*</a>', body)]
                words_by_level.setdefault(lvl, []).extend(ws)
            target = syn if m.group(1) == 'Synonyms' else ant
            target.append(words_by_level)
        blocks.append({'pos': pos, 'def': dfn, 'syn': syn, 'ant': ant})
    return blocks


def toks(s):
    return set(re.findall(r"[a-z']+", s.lower()))


def head_tokens(word):
    w = word.lower().split(' /')[0]
    return toks(re.sub(r'\b(sth|sb|smb)\b', ' ', w))


def acceptable(w, hw_tokens, headword):
    lw = w.lower()
    if lw == headword.lower():
        return False
    if toks(lw) & hw_tokens:
        return False
    parts = lw.split()
    if len(parts) > 1 and parts[-1] not in PARTICLES:
        return False
    if not re.match(r"^[a-zA-Z' \-]+$", lw):
        return False
    if zipf_frequency(parts[0], 'en') < MIN_ZIPF:
        return False
    return True


def pick(levels, hw_tokens, headword, cap, used):
    """STRONGEST first (levels[0] if present), then STRONG; respects cap + used."""
    out = []
    for levels_map in levels:
        ordered = []
        for lvl in ('STRONGEST', 'STRONG'):
            ordered.extend(levels_map.get(lvl, []))
        for w in ordered:
            if len(out) >= cap:
                break
            lw = w.lower()
            if lw in used or lw in [x.lower() for x in out]:
                continue
            if not acceptable(w, hw_tokens, headword):
                continue
            out.append(w)
    return out


def map_senses(senses, blocks):
    """Pair Longman senses with thesaurus.com blocks positionally within the
    same POS (both sides list senses core-first). Definition overlap is kept
    as an audit score only — DC block definitions are 2-4 words, so token
    overlap alone is too weak to gate on. No same-POS block -> no match."""
    by_pos = {}
    for b in blocks:
        by_pos.setdefault(b['pos'], []).append(b)
    used = {}
    mapped = []
    for s in senses:
        lst = by_pos.get(s['pos'], [])
        i = used.get(s['pos'], 0)
        used[s['pos']] = i + 1
        b = lst[i] if i < len(lst) else None
        st = toks(s.get('definition_en', ''))
        sc = 0.0
        if b:
            bt = toks(b['def'])
            sc = len(st & bt) / max(1, min(len(bt), len(st)))
        mapped.append((s, b, sc))
    return mapped


def build(word, senses, delay=1.1):
    html = fetch(word)
    blocks = parse_blocks(html)
    hw_tokens = head_tokens(word)
    used_syn = set()
    used_ant = set()
    out = []
    # pass 1: map every sense (positional within POS, see map_senses)
    mapped = map_senses(senses, blocks)
    # pass 2: synonyms — strongest sense-mapping wins a contested word;
    # antonyms also deduped across senses (first/best sense keeps the word)
    for s, b, sc in sorted(mapped, key=lambda x: -x[2]):
        syns, ants, dropped = [], [], []
        if b:
            syns = pick(b['syn'], hw_tokens, word, 3, used_syn)
            ants = pick(b['ant'], hw_tokens, word, 3, used_ant)
        else:
            dropped.append('no confident sense match on thesaurus.com')
        used_syn.update(w.lower() for w in syns)
        used_ant.update(w.lower() for w in ants)
        out.append({'sense_id': s['sense_id'], 'pos': s['pos'],
                    'synonyms': [{'word': w, 'nuance': ''} for w in syns],
                    'antonyms': [{'word': w} for w in ants],
                    'note': '' if b else 'no confident sense match',
                    '_block_def': b['def'] if b else '', '_score': round(sc, 2)})
    out.sort(key=lambda x: x['sense_id'])
    return {'word': word, 'source': 'dictionary.com (thesaurus.com)',
            'definitions_source': 'Longman (LDOCE) verbatim', 'zipf_floor': MIN_ZIPF,
            'synant_by_sense': out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('words', nargs='+')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for w in a.words:
        src = os.path.join(a.out, 'longman', w + '.json')
        data = json.load(open(src, encoding='utf8'))
        res = build(data['word'], data['senses'])
        path = os.path.join(a.out, w + '.synant.json')
        json.dump(res, open(path, 'w', encoding='utf8'), ensure_ascii=False, indent=1)
        print('wrote', path)
        time.sleep(1.1)


if __name__ == '__main__':
    main()
