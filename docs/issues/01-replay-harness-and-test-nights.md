## Replay harness + adversarial test nights (15%)

**Owner:** Shaheerimam (Member 1) · **Due:** harness by 19:15, all nights by 20:15, final live run at 20:50 (BST)
**Files you own:** `tools/replay.py`, `tests/nights/*.json`. Don't edit `app/`.

### Why
There's no grader during the contest, so this harness *is* our grader. Hidden scoring weights: Concurrency 12, Out-of-order 12, Ledger 10, Idempotency 9, Validation 7, Isolation 6. That's 56 of 100 marks, and all of them are delivery mechanics that this harness tests.

### Read first
`docs/contract.md`, `docs/rules.md` sections A–D (R1–R40), `docs/decisions.md` (D4–D15), and `docs/public-tests/Night_Watch_Night_0.json` for the file format.

### Task 1: `tools/replay.py` (Python 3.12, `httpx` + `asyncio`, nothing else)
`python tools/replay.py --base-url https://… tests/nights/*.json docs/public-tests/Night_Watch_Night_0.json`
- Load a night file (the same format as Night 0: `deliveries[]` with `wave`, `event`, `status`, `body`).
- Give each run a **fresh unique session_id** (e.g. suffix it with a random hex) and rewrite it in every event, so reruns don't collide.
- Wave kinds: `seq` = send and await the response before the next one. `ooo` = send the group concurrently in the listed order, 50 ms apart (the Night 0 waves `order` lists seqs). Add your own: `rush` = send a group fully concurrently; `pause` = `{"wave":"pause","ms":5000}` sleeps (for gap-timeout / STALE_SEQ tests); `raw` = send `event` as a raw string body (for MALFORMED_JSON).
- Compare `status`, then every key of the expected `body` **except `explanation`**. Compare `facts` key by key. Print a per-seq ✅/❌ with a diff, and a summary line per night. Exit code 1 if anything fails.
- Optional flag `--nights N` runs N copies of every file **in parallel** (isolation + concurrency, R1–R2).

### Task 2: hand-written nights in `tests/nights/` (expected answers worked out by hand from the docs)
Use simple hand-compiled rules (copy Night 0's texts; that way the compiler isn't on trial here). One file per theme, 8–20 deliveries each:
1. `validation.json`: one event per 400 code: MALFORMED_JSON (raw `{bad`, and a JSON array), MISSING_FIELD (absent field + `null` field), INVALID_FIELD (amount `"5"`, amount `true`, amount `0`, amount `-1`, rail `"SWIFT"`, bad ts `2026-12-10 23:00`), UNKNOWN_TYPE, UNKNOWN_SESSION, UNKNOWN_ACCOUNT (incl. an INTERNAL counterparty that isn't in accounts). Then send the **valid** event with the same seq and check it's processed normally (R11).
2. `idempotency.json`: an exact duplicate of a HOLD transfer **after a RULES_UPDATE** that would change it → the same first answer (R8). The same seq with a different amount → 409 PAYLOAD_MISMATCH. A duplicate of an INSUFFICIENT_FUNDS decline → the same answer.
3. `ordering.json`: an ooo wave of 3 (`[6,4,5]`); a gap: skip seq 5, send 6, the 6 answer arrives after ~1.5 s; `pause` 4500 ms; then send 5 → 409 STALE_SEQ (R5–R7).
4. `ledger.json`: SALARY_CREDIT into a frozen account (credited, R31); an INTERNAL transfer approved → the receiver is credited (R32); a HOLD then LEGIT → captured; a HOLD then FRAUD → released; a verdict on an APPROVE → no effect; a repeated verdict → no effect (R36–R37).
5. `rush.json`: an account with 50000; a `rush` of 30 concurrent 5000-Taka MFS cash-outs, seqs 3–32 → exactly 10 APPROVE and 20 INSUFFICIENT_FUNDS, in seq order (the lowest seqs win), with final balance 0 (R10, D4).
6. `capacity_freeze.json`: hold_capacity_per_hour = 2 → the 3rd HOLD in the same Dhaka hour becomes APPROVE + HOLD_CAPACITY_EXCEEDED with matched_rules kept. The next clock hour resets it. A DECLINE with freeze → FREEZE action, then the next money-out → ACCOUNT_FROZEN (R33, R35, R39).

Work out every expected `balance_after` by hand. If the docs leave an answer ambiguous, write it as a new `D#` in `docs/decisions.md` and ping the lead. Don't guess silently.

### Definition of done
- [ ] `replay.py` passes Night 0 against the lead's local server
- [ ] 6 night files committed, each expected value derived from a cited R#/D#
- [ ] At 20:15 and 20:50: run everything against the **live URL** and post the summary in the team chat
