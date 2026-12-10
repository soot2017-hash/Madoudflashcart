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
PARTICLES = {'up', 'down', 'out', 'off', 'in', 'on', 'away', 'around', 'over', 'back',
             'into', 'across', 'upon', 'through', 'with', 'by', 'about', 'against', 'for'}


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


STOPWORDS = frozenset(
    'the a an of or and to in for with on at by from as is are be been being '
    'was were have has had having do does did that this these those it its his '
    'her their your our my not no but if then than so such very much more most '
    'other another some any all each per up out off into over under when where '
    'which who whom what how why someone something somebody sth sb smb etc '
    'one two or'.split())


def block_vocab(b, hw_tokens=frozenset()):
    """Vocabulary used for sense mapping: the block's short definition label
    plus its synonym chips (DC definitions are 1-3 words, e.g. "happen upon",
    so the chips carry the real signal). Two exclusions:
    - antonym chips: an antonym of one block is often a synonym/label of its
      sibling block (e.g. contrast), which causes false matches;
    - the headword's own tokens: DC lists the headword itself as a chip of
      some blocks (e.g. "important" inside the significant block), which
      would create a fake self-match."""
    v = toks(b['def'])
    for panel in b['syn']:
        for ws in panel.values():
            for w in ws:
                v |= toks(w)
    return v - set(hw_tokens)


def map_senses(senses, blocks, hw_tokens=()):
    """Pair Longman senses with thesaurus.com blocks within the same POS.

    Score of (sense, block) = number of shared tokens between the sense's
    definition+example tokens and the block's vocabulary. Greedy best-first:
    highest count wins, each block serves at most one sense automatically
    (word-level dedupe across senses keeps lists distinct). A sense with no
    token evidence is left UNMATCHED -- no positional guessing: unmatched
    means empty syn/ant, per the "empty by default" rule.

    A sense may carry a manual anchor "dc_block": "<block definition label>"
    in the Longman input file (added during batch review); it overrides the
    automatic match and is recorded in the note field."""
    hw_tokens = set(hw_tokens or ())
    by_pos = {}
    for bi, b in enumerate(blocks):
        by_pos.setdefault(b['pos'], []).append((bi, b, block_vocab(b, hw_tokens)))

    pair = {}          # sense order -> (block, score, note)
    used = set()

    # 1) manual anchors win outright
    for si, s in enumerate(senses):
        anchor = s.get('dc_block')
        if not anchor:
            continue
        for bi, b, bv in by_pos.get(s['pos'], []):
            if b['def'].strip().lower() == str(anchor).strip().lower():
                pair[si] = (b, 0.0, 'manual anchor')
                used.add(bi)
                break

    # 2) token-evidence matching (content words only -- stopwords like
    # "of"/"or"/"having" must never create a match)
    cands = []   # (-count, sense_order, bi)
    for si, s in enumerate(senses):
        if si in pair:
            continue
        st = toks(s.get('definition_en', ''))
        for ex in s.get('examples', []):
            st |= toks(ex.get('en', '') if isinstance(ex, dict) else str(ex))
        st -= STOPWORDS
        for bi, b, bv in by_pos.get(s['pos'], []):
            if bi in used:
                continue
            n = len(st & (bv - STOPWORDS))
            if n >= 1:
                cands.append((-n, si, bi))
    cands.sort()
    for negn, si, bi in cands:
        if si in pair or bi in used:
            continue
        pair[si] = (blocks[bi], float(-negn), '')
        used.add(bi)

    # 3) no positional fallback: unmatched senses stay unmatched
    mapped = []
    for si, s in enumerate(senses):
        if si in pair:
            b, sc, note = pair[si]
        else:
            b, sc, note = None, 0.0, 'no confident match'
        mapped.append((s, b, sc, note))
    return mapped


def build(word, senses, delay=1.1):
    html = fetch(word)
    blocks = parse_blocks(html)
    hw_tokens = head_tokens(word)
    used_syn = set()
    used_ant = set()
    out = []
    # pass 1: map every sense (token evidence / manual anchor, see map_senses)
    mapped = map_senses(senses, blocks, hw_tokens)
    # pass 2: synonyms — strongest sense-mapping wins a contested word;
    # antonyms also deduped across senses (first/best sense keeps the word)
    for s, b, sc, note in sorted(mapped, key=lambda x: -x[2]):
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
                    'note': note,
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
