# WORKING BRANCH - vibe/card-quality-fix-015372 - DO NOT MERGE INTO main

This is the long-lived working branch for the card pipeline.
`.github/workflows/card-batch.yml` (on main) checks out this branch to read
the pipeline tools and card batches. Merging it into main is NOT needed.

## Rules
- PRs that update the pipeline or card batches use base = `vibe/card-quality-fix-015372`.
- Changes meant for main go through a separate small PR based on main
  (only the needed tools/ and cards/ files - never this branch's history).
- Never merge this branch into main. Never force-push. Never delete it.
- Never store secrets, keys, keystores or tokens here.
- app/ must stay identical to main; no workflow changes here.

## card-batch usage (Actions -> card-batch.yml -> Run workflow)
- provider: `gemini` or `cloudflare` (engine default = fast, `tools/card_fast.py`)
- words: space-separated headwords, e.g. `load challenge significant`
- judge_on: `0` (default, off) - set `1` only deliberately
- outputs: committed to `cards/batch4/` on this branch + STATUS.txt
- The Persian translation steps were removed from the pipeline (English-only).
