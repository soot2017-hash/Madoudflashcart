#!/usr/bin/env python3
"""Integrate rich pipeline cards into the app packs.

Replaces the matching card's ipa + senses (kept fields: original `w`),
in both app/packs/<file>.json and the embedded window.__PACKS.data in
app/index.html. Rich cards with `audit_issues` keep them only in the
rich file, never in the pack.

Usage:
  python3 tools/integrate_cards.py --cards /tmp/batch_cards [--dry-run]
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from card_pipeline import to_app_schema  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PACKS_DIR = ROOT / 'app' / 'packs'
INDEX_HTML = ROOT / 'app' / 'index.html'

STRIP = re.compile(r'\s+(?:sth|sb)\b.*$')


def norm(w: str) -> str:
    return STRIP.sub('', w).strip().lower()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--cards', required=True, help='dir with rich <word>.json files')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    replaced, unmatched = [], []
    pack_cache = {}
    for pack_file in sorted(PACKS_DIR.glob('*.json')):
        if pack_file.name == 'index.json':
            continue
        cards = json.load(open(pack_file, encoding='utf-8'))
        if isinstance(cards, list):
            pack_cache[pack_file] = cards
    for rich_path in sorted(Path(args.cards).glob('*.json')):
        rich = json.load(open(rich_path, encoding='utf-8'))
        word = rich.get('word', rich_path.stem)
        app = to_app_schema(rich)
        if not app['senses']:
            unmatched.append((word, 'no senses'))
            continue
        hits = []
        for pack_file, cards in pack_cache.items():
            for i, c in enumerate(cards):
                if norm(c.get('w', '')) == norm(word):
                    hits.append((pack_file, cards, i))
        if not hits:
            unmatched.append((word, 'not in any pack'))
            continue
        for pack_file, cards, i in hits:
            old = cards[i]
            new = dict(old)
            new['ipa'] = app['ipa'] or old.get('ipa', '')
            new['senses'] = app['senses']
            cards[i] = new
            replaced.append((word, pack_file.name, len(old.get('senses', [])),
                             len(app['senses']),
                             sum(len(s.get('syn', [])) for s in old.get('senses', [])),
                             sum(len(s.get('syn', [])) for s in app['senses'])))

    for word, pack, o_s, n_s, o_syn, n_syn in replaced:
        print(f'REPLACED {word:20s} {pack:28s} senses {o_s}->{n_s}, syn {o_syn}->{n_syn}')
    for word, why in unmatched:
        print(f'SKIPPED  {word:20s} ({why})')

    if args.dry_run:
        return 0
    for pack_file, cards in pack_cache.items():
        with open(pack_file, 'w', encoding='utf-8') as f:
            json.dump(cards, f, ensure_ascii=False, indent=1)
            f.write('\n')
        print('wrote', pack_file)

    if pack_cache:
        html = INDEX_HTML.read_text(encoding='utf-8')
        i = html.find('window.__PACKS')
        j = html.find('=', i)
        k = html.find('};\n', j)
        packs = json.loads(html[j + 1:k + 1])
        data = packs.get('data', {})
        for pack_file, cards in pack_cache.items():
            key = 'packs/' + pack_file.name
            if key in data:
                data[key] = cards
        html = html[:j + 1] + json.dumps(packs, ensure_ascii=False,
                                         separators=(',', ':')) + html[k + 1:]
        INDEX_HTML.write_text(html, encoding='utf-8')
        print('updated embedded __PACKS in', INDEX_HTML)
    return 0


if __name__ == '__main__':
    sys.exit(main())
