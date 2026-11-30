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
import difflib
import json
import re
import sys
import urllib.parse
import urllib.request

try:
    from wordfreq import zipf_frequency
except ImportError:
    zipf_frequency = None

try:
    from spellchecker import SpellChecker
    _SPELL = SpellChecker(language='en')
except ImportError:
    _SPELL = None


def load_whitelist():
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        'zipf_whitelist.txt')
    words = set()
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            for line in f:
                w = line.strip().lower()
                if w and not w.startswith('#'):
                    words.add(w)
    return words


WHITELIST = load_whitelist()

TAG_FOR = {'noun': 'n', 'verb': 'v', 'adjective': 'adj', 'adverb': 'adv'}
MIN_FREQ_PER_MILLION = 0.05
MIN_ZIPF = 3.0


BRE_ALLOW = {'labour', 'colour', 'favour', 'behaviour', 'centre', 'metre',
             'theatre', 'practise', 'organise', 'realise', 'recognise',
             'analyse', 'apologise', 'travelling', 'cancelled', 'counselling'}


def spell_flag(word):
    """True if an English word looks misspelled. Returns 'hard' | 'warn' | None."""
    if _SPELL is None:
        return None
    wl = word.lower().replace('\u2019', "'")
    if not re.fullmatch(r"[a-zA-Z'-]+", wl):
        return None
    if wl in BRE_ALLOW:
        return None
    wl = re.sub(r"n't$", '', wl)
    wl = re.sub(r"'(ll|s|t|re|ve|d|m)$", '', wl)
    parts = [p for p in wl.replace('-', "'").split("'") if p]
    if all(p in _SPELL or p in BRE_ALLOW for p in parts):
        return None
    if zipf_frequency is not None and all(zipf_frequency(p, 'en') == 0
                                          for p in parts):
        return 'hard'
    return 'warn'
MAX_SYNONYMS = 3


def _norm(text):
    return re.sub(r'[^a-z0-9]+', ' ', str(text).lower()).strip()


def source_faithful(source_text, phrase, threshold=0.7):
    """True if phrase appears in the source (normalized substring, or
    near-exact match against a source segment; light simplification of a
    real LDOCE definition is allowed, wholesale invention is not)."""
    p = _norm(phrase)
    if not p:
        return True
    if p in _norm(source_text):
        return True
    segments = re.split(r'[.!?;—]', source_text)
    sentences = [s for s in (_norm(x) for x in segments) if s]
    ptoks = set(p.split())
    for s in sentences:
        if difflib.SequenceMatcher(None, p, s).ratio() >= threshold:
            return True
        stoks = set(s.split())
        if ptoks and len(ptoks & stoks) / len(ptoks) >= 0.85:
            return True
    return False


def dm_rel(relcode, word):
    url = (f'https://api.datamuse.com/words?rel_{relcode}='
           + urllib.parse.quote(word) + '&max=50')
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=20) as r:
        return [x['word'] for x in json.loads(r.read().decode())]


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


def check_card(card, online=False, source_text=None):
    errors = []
    warns = []
    seen_syn = {}
    word = card.get('word', '')
    ant_cache = {}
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
            if source_text is not None:
                de = str(s.get('definition_en') or '').strip()
                if de and not source_faithful(source_text, de):
                    errors.append(f'{sid}: definition_en not found in SOURCE '
                                  f'(fabricated?): "{de[:70]}"')
                for ex in s.get('examples') or []:
                    if str(ex.get('source') or '') == 'generated':
                        continue
                    en = str(ex.get('en') or '').strip()
                    if en and not source_faithful(source_text, en):
                        errors.append(f'{sid}: example not found in SOURCE '
                                      f'(fabricated?): "{en[:70]}"')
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
            if len(syn_words) > MAX_SYNONYMS:
                errors.append(f'{sid}: more than {MAX_SYNONYMS} synonyms '
                              f'({len(syn_words)})')
            checks = [(w, 'syn', pos) for w in syn_words]
            checks += [(str(a).strip(), 'ant', pos)
                       for a in s.get('antonyms') or [] if str(a).strip()]
            if zipf_frequency is not None:
                for w, _kind, _ in checks:
                    if ' ' in w or '-' in w:
                        continue
                    z = zipf_frequency(w.lower(), 'en')
                    if z < MIN_ZIPF and w.lower() not in WHITELIST:
                        errors.append(f'{sid}: "{w}" too rare (zipf {z:.2f} < '
                                      f'{MIN_ZIPF}) - hard filter'
                                      + ('' if z else ' [non-word]'))
            for w, _kind, _ in checks:
                flag = spell_flag(w)
                if flag == 'hard':
                    errors.append(f'{sid}: misspelled word "{w}" (not in '
                                  'dictionary and zero frequency)')
                elif flag == 'warn':
                    warns.append(f'{sid}: possible misspelling "{w}"')
            for ex in s.get('examples') or []:
                en = str(ex.get('en') or '').replace('\u2019', "'")
                for tok in re.findall(r"[A-Za-z][A-Za-z'-]+", en):
                    flag = spell_flag(tok)
                    if flag == 'hard':
                        errors.append(f'{sid}: misspelled word "{tok}" in example '
                                      f'"{en[:60]}"')
                    elif flag == 'warn':
                        warns.append(f'{sid}: possible misspelling "{tok}" in example')
            if online:
                for w, kind, _ in checks:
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
                    if kind == 'ant' and ' ' not in w and '-' not in w:
                        if w.lower() not in ant_cache:
                            try:
                                fwd = dm_rel('ant', word)
                                rev = dm_rel('ant', w.lower())
                                ant_cache[w.lower()] = (
                                    (fwd and w.lower() in fwd)
                                    or (rev and word.lower() in rev))
                            except Exception:
                                ant_cache.pop(w.lower(), None)
                        if ant_cache.get(w.lower()) is False:
                            warns.append(f'{sid}: antonym "{w}" not supported by '
                                         'Datamuse rel_ant (sparse oracle) - '
                                         'thesaurus/substitution review needed')
    for e in card.get('synant_by_sense') or []:
        if not isinstance(e, dict):
            continue
        sid = ("P2/" + str(e.get('pos')) + '/' + str(e.get('sense_id')))
        pos_e = str(e.get('pos') or '').lower()
        s_match = None
        for group in card.get('senses_by_pos', []):
            if str(group.get('pos', '')).lower() != pos_e:
                continue
            for s2 in group.get('senses', []):
                if s2.get('sense_id') == e.get('sense_id'):
                    s_match = s2
        if s_match is None:
            errors.append(f'{sid}: synant_by_sense entry has no matching sense '
                          'in senses_by_pos (structures disagree)')
        else:
            sab_syn = sorted(w.lower() for w in
                             [str((x.get('word') if isinstance(x, dict) else x) or '').strip()
                              for x in e.get('synonyms') or []] if w)
            sen_syn = sorted(w.lower() for w in
                             [str((x.get('word') if isinstance(x, dict) else x) or '').strip()
                              for x in s_match.get('synonyms') or []] if w)
            sab_ant = sorted(str(a).strip().lower() for a in e.get('antonyms') or [])
            sen_ant = sorted(str(a).strip().lower() for a in s_match.get('antonyms') or [])
            if sab_syn != sen_syn:
                errors.append(f'{sid}: synant_by_sense synonyms {sab_syn} disagree '
                              f'with senses {sen_syn} - single source of truth required')
            if sab_ant != sen_ant:
                errors.append(f'{sid}: synant_by_sense antonyms {sab_ant} disagree '
                              f'with senses {sen_ant} - single source of truth required')
        syns = [str((x.get('word') if isinstance(x, dict) else x) or '').strip()
                for x in e.get('synonyms') or []]
        syns = [w for w in syns if w]
        ants = [str(a).strip() for a in e.get('antonyms') or [] if str(a).strip()]
        if zipf_frequency is not None:
            for w in syns + ants:
                if ' ' in w or '-' in w:
                    continue
                z = zipf_frequency(w.lower(), 'en')
                if z < MIN_ZIPF and w.lower() not in WHITELIST:
                    errors.append(f'{sid}: "{w}" too rare (zipf {z:.2f} < '
                                  f'{MIN_ZIPF}) - hard filter')
        if len(syns) != len(set(w.lower() for w in syns)):
            errors.append(f'{sid}: duplicate words inside synonym list')
        if len(syns) > MAX_SYNONYMS:
            errors.append(f'{sid}: more than {MAX_SYNONYMS} synonyms ({len(syns)})')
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
    ap.add_argument('--source-dir',
                    help='check every definition_en and non-generated example '
                         'against sources/<word>.txt (fabrication check)')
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
        source_text = None
        if args.source_dir:
            spath = (args.source_dir.rstrip('/') + '/'
                     + str(name).replace(' ', '_') + '.txt')
            try:
                source_text = open(spath, encoding='utf-8').read()
            except OSError:
                errors.append(f'source text not found: {spath}')
        errors, warns = check_card(card, online=args.online,
                                   source_text=source_text)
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
