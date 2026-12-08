# Gradual card improvement — priority plan (Phase 4, plan only)

Generated read-only by `tools/prio_report.mjs` (no LLM, no network). Library: **593 words / 7 packs**. Rich LDOCE cards in `cards/batch4/`: **10**.

## (a) Reviewed or rated cards — NOT computable server-side

`d0` (stored rating) and `reps` live **only in the user's localStorage** (`fc_cards_v2`); the repo has no access. Honest status: priority bucket (a) cannot be filled today. Proposed future fix: an "Export review data" button in the app (copies JSON to clipboard) that can be pasted here. No file in this plan pretends otherwise.

## (b) The 10 existing rich cards, worst first

Reasons come from `audit_issues` (stored by the pipeline's own validators) plus structural flags from `prio_report.mjs`.

| # | word | senses | audit issues | structural flags | why it is ranked here |
|---|---|---|---|---|---|
| 1 | benefit | 9 | 13 | emptySynAnt syn=9/9, 2 hidden dups, 3 senses with no example | examples dropped sense-by-sense; syn entirely empty |
| 2 | essential | 3 | 13 | — | fake opposites, wrong-POS synonyms, generated example mislabeled |
| 3 | demonstrate | 4 | 9 | dupSyn=[show], dupAnt=[hide,conceal] | substitution failures on synonyms AND antonyms |
| 4 | efficient | 3 | 9 | — | generated example unmarked, fake opposite, substitution fail |
| 5 | advantage | 2 | 8 | — | >3 synonyms, 'benefit'/'edge' fail substitution |
| 6 | significantly | 3 | 8 | — | fake opposites, >3 synonyms, substitution fails |
| 7 | gradually | 1 | 6 | — | unmarked generated example, 'abruptly' as antonym |
| 8 | reduce | 3 | 2 | verb/2+3 no example | antonyms without Longman OPP anchor |
| 9 | load | 16 | 0 | emptySynAnt syn=9/16, 7 hidden dups | biggest card; mostly-empty syn, heavy hidden dups |
| 10 | challenge | 13 | 0 | emptySynAnt syn=11/13, 2 hidden dups | mostly-empty syn after clean-up |

**⚠ Deviation found while building this plan:** only `demonstrate` and `significant` (2 of 10) exist in the app's 593-word packs. The other 8 rich cards are **not reachable by app users** until integration runs. Improving them improves `cards/batch4` only. This needs a product decision (see GATE).

## (c) Remaining ~591 words

Order = pack order as a **frequency proxy, not real frequency**: Essential Verbs → Common Adjectives → Intermediate → Upper-Intermediate → Phrasal Verbs → Advanced → Phrasal Verbs+. First candidates: accept, achieve, advice, afford, agree, apologize, appreciate, argue, arrange, avoid, balance, behave, belief, belong, brave, celebrate, chance, choose, compare, complain …

## Proposed batches (3–5 words, user reviews each batch before the next)

- **Batch 1 (worst, 3 words): `benefit, load, challenge`** — highest audit count + largest empty-syn share.
- Batch 2: `essential, demonstrate, efficient` (3 words).
- Batch 3: `advantage, significantly, gradually, reduce` (4 words).
- Then pack-proxy batches of 4–5 words from section (c).

**Batch size vs. quota (unofficial numbers, no official table published by Google; treat as estimates):**
- A card ≈ 1 `card_fast` LLM call + local LDOCE fetch; a 2-word batch ≈ 2–3 calls with retries (STATUS.txt for run 48112497503 shows one 402 retry for 2 words).
- Gemini Flash-class free tier measured by third parties (Oct–Dec 2026): ~5 RPM / ~20 RPD; Flash-Lite: ~15 RPM / ~500 RPD. Quota is per project; reset at midnight Pacific (≈ 08:00 UTC in winter ≈ 11:30 Tehran; ≈ 07:00 UTC in summer ≈ 10:30 Tehran — DST not verified against official docs).
- 530 cards at Flash-class RPD ≈ weeks; at Flash-Lite ≈ 1–2 days of quota. **Real tokens/card is still unknown until Phase 3 runs** (user runs card-batch from the Actions form with provider=gemini, judge_on=0, words `benefit reduce`).

## GATE — decisions needed from Masoud

1. Approve this plan (or reorder batches).
2. The 8 un-integrated rich cards: improve them anyway, or prioritize pack words users actually see?
3. Run Phase 3 from the Actions form (provider=gemini, judge_on=0, words `benefit reduce`) so tokens/card becomes real data.
