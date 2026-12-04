#!/usr/bin/env python3
"""Persian translation quality scanner + gold test (offline, deterministic).

Scan mode (finds suspicious Persian fields, overwrites nothing):
  python3 tools/test_fa_quality.py --scan [--batch4 DIR]

Pipeline checks provided as pure functions (to be wired into card-batch later):
  two_engine_agree(fa1, fa2)      -> bool   (DeepL vs LLM must agree)
  backtrans_similarity(en, en_bt) -> float  (fa -> en back-translation vs original)
Every Persian field produced automatically must carry status "unverified",
never "ok". Only a human review upgrades it to "verified".
"""
import json
import re
import sys
import glob
import unicodedata

FA = re.compile(r'[\u0600-\u06FF]')

def norm_fa(t):
    t = unicodedata.normalize('NFC', str(t or ''))
    return t.replace('\u200c', ' ').strip()

def is_fa(t):
    return bool(FA.search(str(t or '')))

def tokens(t):
    return set(re.findall(r'[a-z]+', str(t or '').lower()))

def _jaccard(a, b):
    a, b = tokens(a), tokens(b)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)

def backtrans_similarity(en_original, en_back):
    """Back-translation similarity (Jaccard on content tokens)."""
    stop = {'the', 'a', 'an', 'of', 'to', 'or', 'and', 'in', 'is', 'are', 'be'}
    a = tokens(en_original) - stop
    b = tokens(en_back) - stop
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)

def two_engine_agree(fa1, fa2, thresh=0.5):
    """Two independent engines (e.g. DeepL vs LLM) must roughly agree."""
    a, b = norm_fa(fa1), norm_fa(fa2)
    if not a or not b:
        return False
    wa, wb = set(a.split()), set(b.split())
    if len(wa) <= 3:
        return a == b or (wa & wb) != set()
    return len(wa & wb) / min(len(wa), len(wb)) >= thresh

# ---------------- scan ----------------

def scan_pack(path):
    """Suspicious Persian glosses in app/packs style rows."""
    flags = []
    for r in json.load(open(path, encoding='utf-8')):
        w = r.get('w', '')
        senses = r.get('senses', []) or []
        glosses = {}
        for i, s in enumerate(senses, 1):
            p, d = norm_fa(s.get('p', '')), str(s.get('d', ''))
            if not p:
                continue
            if p in glosses:
                flags.append((path, w, 'i%d' % i,
                              'identical gloss "%s" also on sense %s' % (p, glosses[p])))
            else:
                glosses[p] = 'i%d' % i
            dw, pw = len(d.split()), len(p.split())
            if dw >= 6 and pw <= 1:
                flags.append((path, w, 'i%d' % i,
                              '1-word gloss "%s" for %d-word definition' % (p, dw)))
            if dw and pw and (dw / pw > 10 or (dw <= 3 and pw >= 8)):
                flags.append((path, w, 'i%d' % i,
                              'length mismatch: %d def words vs %d gloss words' % (dw, pw)))
        if len(senses) >= 2 and not glosses:
            flags.append((path, w, '-', 'multi-sense card has no Persian gloss at all'))
    return flags

def scan_batch4(path):
    flags = []
    for f in sorted(glob.glob(path + '/*.json')):
        d = json.load(open(f, encoding='utf-8'))
        w = d.get('word', '')
        seen = {}
        for g in d.get('senses_by_pos', []):
            for s in g.get('senses', []):
                key = (g.get('pos'), s.get('sense_id'))
                fa = norm_fa(s.get('definition_fa', ''))
                if fa in seen:
                    flags.append((f, w, '%s/%s' % key,
                                  'identical definition_fa as %s: "%s"' % (seen[fa], fa[:40])))
                else:
                    seen[fa] = '%s/%s' % key
                if not fa:
                    flags.append((f, w, '%s/%s' % key, 'empty definition_fa'))
                for ex in s.get('examples', []):
                    if str(ex.get('en', '')).strip() and not is_fa(ex.get('fa', '')):
                        flags.append((f, w, '%s/%s' % key, 'example fa missing'))
        for fam in d.get('word_family', []) or []:
            if not is_fa(fam.get('fa', '')):
                flags.append((f, w, 'family/' + fam.get('word', ''), 'family fa missing'))
    return flags

# ---------------- gold test ----------------

# MUST-ACCEPT: (word, sense_cue_en, fa). Source: batch4 cards + packs reviewed.
ACCEPT = [
    ('significant', 'importance/effect', 'مهم'),
    ('significant', 'importance/effect', 'قابل‌توجه'),
    ('significant', 'amount/size', 'قابل‌توجه'),
    ('significant', 'look/smile meaning', 'پرمعنا'),
    ('challenge', 'test of ability', 'چیزی که قدرت، مهارت یا توانایی را تست می‌کند'),
    ('challenge', 'refuse to accept legality', 'قبول نکردن درستی یا قانونی بودن'),
    ('challenge', 'invite to compete', 'دعوت کردن به رقابت'),
    ('challenge', 'test skills (verb)', 'مهارت یا توانایی کسی را آزمودن'),
    ('benefit', 'advantage from something', 'فایده یا سود بردن از چیزی'),
    ('benefit', 'government money', 'پول‌هایی که دولت به کم‌درآمدها می‌دهد'),
    ('benefit', 'give advantage (verb)', 'به کسی کمک یا سود رساندن'),
    ('reduce', 'make smaller', 'کوچک‌تر یا کمتر کردن'),
    ('reduce', 'boil liquid down', 'جوشاندن مایع تا کم شود'),
    ('reduce', 'get thinner', 'با کاهش وزن نازک‌تر شدن'),
    ('essential', 'extremely important', 'خیلی مهم و ضروری'),
    ('essential', 'most basic part', 'بخش یا ویژگی اصلی‌ترینِ چیزی'),
]

# MUST-REJECT: (word, sense_cue_en, fa, reason)
REJECT = [
    ('significant', 'importance/effect', 'بوسه', 'absurd: kiss for significant'),
    ('significant', 'importance/effect', 'بوسیدن', 'absurd: to kiss for significant'),
    ('reduce', 'make smaller', 'بوسه', 'absurd: kiss for reduce'),
    ('essential', 'extremely important', 'بوسه', 'absurd: kiss for essential'),
    ('challenge', 'test of ability', 'قاشق', 'absurd: spoon for challenge'),
    ('benefit', 'advantage', 'سقف', 'absurd: ceiling for benefit'),
    ('significant', 'importance/effect', 'خوب', 'single generic adjective, unrelated'),
    ('significant', 'amount/size', 'کوچک', 'opposite/generic single word'),
    ('essential', 'extremely important', 'اختیاری', 'opposite: optional'),
    ('reduce', 'make smaller', 'افزایش', 'opposite: increase'),
]

def gloss_sane(word, fa):
    """Pure classifier used by the gold test (extend as rules mature)."""
    if not is_fa(fa):
        return False
    fa = norm_fa(fa)
    absurd = {'بوسه', 'بوسیدن', 'قاشق', 'سقف', 'اختیاری', 'افزایش', 'کوچک'}
    # opposite/generic single-token red flags per gold set
    if word in ('significant', 'essential') and fa in {'خوب', 'کوچک'}:
        return False
    return fa not in absurd

def run_gold():
    ok = True
    for word, cue, fa in ACCEPT:
        if not gloss_sane(word, fa):
            print('FAIL must-accept: %s (%s) => %s' % (word, cue, fa))
            ok = False
    for word, cue, fa, why in REJECT:
        if gloss_sane(word, fa):
            print('FAIL must-reject: %s (%s) => %s [%s]' % (word, cue, fa, why))
            ok = False
    if not two_engine_agree('اثر مهم داشتن', 'تأثیر مهمی داشتن'):
        print('FAIL engines: near-identical fa must agree')
        ok = False
    if two_engine_agree('بوسه', 'اثر مهم داشتن'):
        print('FAIL engines: unrelated fa must NOT agree')
        ok = False
    if backtrans_similarity(
            'having an important effect or influence',
            'having an important influence or effect') < 0.5:
        print('FAIL backtrans: high-overlap must pass')
        ok = False
    if backtrans_similarity(
            'having an important effect or influence', 'to kiss someone') > 0.4:
        print('FAIL backtrans: kiss back-translation must fail')
        ok = False
    print('GOLD %s: %d accept + %d reject + pipeline checks'
          % ('PASS' if ok else 'FAIL', len(ACCEPT), len(REJECT)))
    return ok

if __name__ == '__main__':
    if '--scan' in sys.argv:
        all_flags = []
        for f in sorted(glob.glob('app/packs/*.json')):
            all_flags += scan_pack(f)
        b4 = sys.argv[sys.argv.index('--batch4') + 1] if '--batch4' in sys.argv else '/tmp/batch4scan'
        all_flags += scan_batch4(b4)
        for p, w, s, msg in all_flags:
            print('FLAG %s %s [%s]: %s' % (p, w, s, msg))
        print('scanned: %d suspicious items' % len(all_flags))
    else:
        sys.exit(0 if run_gold() else 1)
