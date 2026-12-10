# work-split.md: modules, owners, timeline

Team target: **top 40 of 600+**. Hard internal deadline: **21:00 BST**, with code frozen at 20:50. The real lock is 22:00, and 21:00–22:00 is buffer for the video and the form only.

## Split

| Share | Owner | Scope |
|---|---|---|
| **70%** | Lead + Claude (core engine) | everything under `app/`, deploy |
| **15%** | Shaheerimam (Member 1): issue #1 "Replay harness + adversarial test nights" | `tools/replay.py`, `tests/nights/` |
| **15%** | Zami161: issue #2 "Compiler golden set + submission package" | `tests/compiler_cases/`, README, video |

The two 15% tasks depend only on `docs/`, not on our code, so all three streams run in parallel from 18:45.

## Code layout (agree on it now; don't rename)

```
app/
  main.py        FastAPI app: GET /health, POST /decide, raw-body parsing, error handlers (R14–R20)
  validate.py    envelope + per-type field validation → error code or clean event (R14–R19, D6)
  session.py     Session state, sequencer, gap timer, duplicate/stale/mismatch (R1–R13, D4–D9)
  ledger.py      balances, holds, freezes, capacity buckets, verdicts (R27–R40)
  pipeline.py    money pipeline steps 1–7 + response building (R33, R21–R26)
  engine.py      compiled-rule evaluation, strict types, combiner (R41–R53, D1)
  facts.py       built-in facts + every f.* feature from history (R66–R80)
  compiler.py    English → compiled rules (D2), validation, cache (R54–R65)
tests/
  test_*.py      pytest, names cite R#/D#
  nights/        night files in the Night 0 format (Member A)
  compiler_cases/ golden English→JSON cases (zami161)
tools/
  replay.py      replays a night file against BASE_URL and diffs (Member A)
docs/            source of truth (this folder)
```

## Core modules (lead), in build order

| # | Module | Covers | Done when |
|---|---|---|---|
| C1 | Skeleton + validation + /health, **deployed** | R14–R21, D6, D24 | the live URL returns `{"status":"ok"}`, and every 400 code has a test |
| C2 | Sequencer: ordering, gap timeout, duplicates, stale, mismatch, per-session lock | R1–R13, D4–D10 | Night 0 ooo wave works; a gap test gives up after 1.5 s; a late copy gets 409 |
| C3 | Ledger + pipeline + verdicts + capacity + freeze | R27–R40, D13–D15, D19–D20 | balance tests and a rush of 30 withdrawals stay exact |
| C4 | Evaluator: strict types, not/any/all, stop, combiner | R41–R53, D1 | operator truth-table tests pass |
| C5 | Facts & features from history + facts echo | R66–R80, D16, D22–D23 | one test per feature row, + Night 0 seq 6 facts |
| C6 | Compiler (English → rules) | R54–R65, D2 | Night 0 texts compile exactly; zami161's golden set ≥ 95% |
| C7 | Hardening + final deploy | R10, R40 | Member A's nights pass against the live URL |

## Timeline (BST)

| Time | Lead + Claude | Member A | zami161 |
|---|---|---|---|
| 18:45 | docs/issues out; decide D1, D2, D8, D24 | read contract.md + rules.md | read rules.md §F + keyword table |
| 19:15 | C1 deployed (health live) | replay.py runs Night 0 | 15 golden cases pushed |
| 19:45 | C2 + C3 + C4 | 3 adversarial nights | 40 golden cases pushed |
| 20:15 | C5 + C6 integrated; Night 0 passes | all nights pushed, run them on the live URL | README run/deploy section |
| 20:30 | fix the failures that replay reports | report failures as issues | video script ready |
| 20:50 | **code freeze**, final deploy, smoke test | final replay on the live URL | record video |
| 21:00 | **done** | — | video uploaded |
| 21:00–22:00 | buffer: submit form (base URL + repo + video) | | |

## Working rules
- Commit small and often to `main` with messages like `C3: hold capacity per Dhaka hour (R35, D13)`. Pull before you push.
- Never edit another stream's files without saying so in the team chat.
- A spec question becomes a new `D#` row in decisions.md. Don't silently choose.
