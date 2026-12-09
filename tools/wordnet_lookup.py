#!/usr/bin/env python3
"""WordNet (Open English Wordnet, globalwordnet/english-wordnet) syn/ant lookup.

Integrates OEWN (CC-BY 4.0) as an anchor source for card synonyms/antonyms,
WITHOUT changing the pipeline architecture: same role as the Longman OPP
anchor, but for synonyms (which previously had no source anchor).

Data source: a checkout of https://github.com/globalwordnet/english-wordnet
(the YAML layout under src/yaml/). Two kinds of files are read:

  entries-*.yaml : {lemma: {pos: {sense: [{synset: <id>}, ...]}}}
  other .yaml    : {<synset id>: {definition: [...], members: [...],
                                  antonym: [<target synset id>], ...}}

Anchoring level (honest, deterministic): a synonym is accepted if it is a
MEMBER of ANY WordNet synset of the same headword in the SAME part of speech
(POS-level anchor, not sense-level - the LLM sense has no reliable mapping to
a WordNet synset). Product rule "same part of speech as the sense" is thus
enforced at the anchor level too. Antonyms additionally accept members of
WordNet antonym-relation targets. If the OEWN checkout is absent the caller
falls back to current behaviour and must record an audit note (unanchored).

Usage:
  python3 wordnet_lookup.py <word> [--pos v] --src <oewn-src-yaml-dir> [--json]
  python3 wordnet_lookup.py --selftest
"""
import glob
import json
import os
import sys
import tempfile

import yaml

# Sense POS (card_fast/ldoce labels) -> OEWN entry pos key(s)
POS_MAP = {
    'noun': ('n',),
    'verb': ('v',),
    'adjective': ('adj', 's'),   # 's' = satellite adjective (same cluster)
    'adverb': ('adv',),
}


def _norm_pos(pos_key: str) -> str:
    """OEWN entry pos key -> canonical bucket ('n','v','adj','adv').
    Real keys in entries-*.yaml: n, v, a (adjective), r (adverb), s (satellite)."""
    if pos_key in ('a', 's') or pos_key.startswith('adj'):
        return 'adj'
    if pos_key == 'r' or pos_key.startswith('adv'):
        return 'adv'
    return pos_key[:1]


def build_index(src_dir, verbose=False):
    """Return {lemma_lower: {pos_bucket: {'syn': set, 'ant': set}}}."""
    if not os.path.isdir(src_dir):
        raise FileNotFoundError(f'OEWN src dir not found: {src_dir}')
    entry_files = glob.glob(os.path.join(src_dir, '**', 'entries-*.yaml'), recursive=True)
    if not entry_files:
        raise FileNotFoundError(f'no entries-*.yaml under {src_dir}')

    # lemma -> {pos bucket: set(synset ids)}
    lemma_synsets = {}
    for f in entry_files:
        with open(f, encoding='utf-8') as inp:
            data = yaml.safe_load(inp) or {}
        for lemma, pos_map in data.items():
            for pos, props in (pos_map or {}).items():
                bucket = _norm_pos(pos)
                for sense in (props or {}).get('sense', []) or []:
                    sid = sense.get('synset')
                    if sid:
                        lemma_synsets.setdefault(lemma.lower(), {}) \
                            .setdefault(bucket, set()).add(sid)

    # synset id -> members ; synset id -> antonym target ids
    syn_members = {}
    syn_antonym = {}
    for f in glob.glob(os.path.join(src_dir, '**', '*.yaml'), recursive=True):
        base = os.path.basename(f)
        if base.startswith('entries-') or base == 'frames.yaml':
            continue
        try:
            with open(f, encoding='utf-8') as inp:
                data = yaml.safe_load(inp) or {}
        except yaml.YAMLError:
            continue
        if not isinstance(data, dict):
            continue
        for sid, props in data.items():
            if not isinstance(props, dict):
                continue
            members = props.get('members')
            if members:
                syn_members[sid] = [str(m).lower() for m in members]
            for target in props.get('antonym', []) or []:
                syn_antonym.setdefault(sid, set()).add(str(target))

    index = {}
    for lemma, buckets in lemma_synsets.items():
        for bucket, sids in buckets.items():
            entry = index.setdefault(lemma, {}).setdefault(
                bucket, {'syn': set(), 'ant': set()})
            for sid in sids:
                entry['syn'].update(syn_members.get(sid, []))
                for target in syn_antonym.get(sid, ()):
                    entry['ant'].update(syn_members.get(target, []))
            entry['syn'].discard(lemma)   # never the headword itself
            entry['ant'].discard(lemma)
    if verbose:
        print(f'oewn index: {len(index)} lemmas', file=sys.stderr)
    return index


def lookup(index, word, pos=None):
    """pos: card sense label ('noun'|'verb'|'adjective'|'adverb') or None (all)."""
    buckets = index.get(word.lower(), {})
    if pos:
        want = POS_MAP.get(str(pos).strip().lower(), ())
        buckets = {k: v for k, v in buckets.items() if k in want}
    syn, ant = set(), set()
    for v in buckets.values():
        syn |= v['syn']
        ant |= v['ant']
    return {
        'word': word,
        'found': bool(syn or ant),
        'pos': '/'.join(sorted(buckets)) or None,
        'synonyms': sorted(syn),
        'antonyms': sorted(ant),
    }


def _selftest():
    """Build a tiny synthetic OEWN yaml tree and verify the POS-aware index."""
    tmp = tempfile.mkdtemp(prefix='oewn_test_')
    a = os.path.join(tmp, 'nouns')
    os.makedirs(a, exist_ok=True)
    with open(os.path.join(a, 'entries-top.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            'compare': {'v': {'sense': [{'synset': '00664288-v'},
                                        {'synset': '00664444-v'}]},
                        'n': {'sense': [{'synset': '00710000-n'}]}},
            'liken': {'v': {'sense': [{'synset': '00664288-v'}]}},
            'contrast': {'v': {'sense': [{'synset': '00664600-v'}]}},
            'comparability': {'n': {'sense': [{'synset': '00710000-n'}]}},
        }, f)
    with open(os.path.join(a, 'synsets-top.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump({
            '00664288-v': {'definition': ['consider or describe as similar'],
                           'members': ['compare', 'liken', 'equate'],
                           'antonym': ['00664600-v']},
            '00664444-v': {'definition': ['examine and note the differences'],
                           'members': ['compare', 'contrast']},
            '00664600-v': {'definition': ['set in opposition'],
                           'members': ['contrast', 'counterpoint']},
            '00710000-n': {'definition': ['the quality of being comparable'],
                           'members': ['compare', 'comparability']},
        }, f)
    idx = build_index(tmp)
    r = lookup(idx, 'compare', 'verb')
    assert r['found'], r
    # POS filter: verb senses only -> noun members (comparability) excluded
    assert r['synonyms'] == ['contrast', 'equate', 'liken'], r['synonyms']
    assert r['antonyms'] == ['contrast', 'counterpoint'], r['antonyms']
    r_n = lookup(idx, 'compare', 'noun')
    assert r_n['synonyms'] == ['comparability'], r_n['synonyms']
    r_all = lookup(idx, 'compare')
    assert 'comparability' in r_all['synonyms'] and 'liken' in r_all['synonyms']
    r2 = lookup(idx, 'nonexistent', 'verb')
    assert not r2['found'] and r2['synonyms'] == []
    print('WORDNET LOOKUP SELFTEST OK (fixture: 4 synsets, 4 lemmas, POS-aware)')


if __name__ == '__main__':
    if '--selftest' in sys.argv:
        _selftest()
        sys.exit(0)
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    word = sys.argv[1]
    src = None
    pos = None
    args = sys.argv[2:]
    if '--src' in args:
        src = args[args.index('--src') + 1]
    if '--pos' in args:
        pos = args[args.index('--pos') + 1]
    src = src or os.environ.get('OEWN_SRC') or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'wordnet', 'oewn', 'src', 'yaml')
    idx = build_index(src)
    print(json.dumps(lookup(idx, word, pos), ensure_ascii=False, indent=1))
