## Compiler golden set + submission package (15%)

**Owner:** @zami161 · **Due:** 15 cases by 19:15, 40+ by 19:45, README by 20:15, video recorded by 21:00 (BST)
**Files you own:** `tests/compiler_cases/*.json`, `README.md`, the video. Don't edit `app/`.

### Why
Rule engine (14) + Facts & features (18) = 32 marks, and every one of them depends on turning the desk's English into the exact rule. A wrong translation costs marks on every event it touches. Your golden set is how we prove the compiler right before the hidden nights do.

### Read first
`docs/rules.md` §E–§G (R41–R80) and **the keyword tables**, `docs/source/rule-language.txt` §1.7 ("How the desk speaks") and the worked example (R-ATO-02 / R-ATO-03).

### Task 1: golden cases, `tests/compiler_cases/NN-short-name.json`
One file per case:
```json
{ "id": "07-neq-rail",
  "covers": ["R57", "R60"],
  "text": "If the transfer was sent by something other than RTGS, hold it for the analysts as mule activity, and keep checking the rest.",
  "expected": { "when": { "fact": "event.rail", "op": "neq", "value": "RTGS" },
                "then": { "decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": false },
                "stop": false } }
```
Write the texts **in the desk's style** (RL §1.7): numbers in digits, quoted open values, the exact outcome words, nesting said as "both/either/all of these/any one of these", outgoing payments always with their four kinds. Vary the wording: outcome first vs. last, one sentence vs. two. Cover:
- **Every operator**: eq, neq, gt, gte, lt, lte, in, not_in, contains_any (incl. a Bangla/Banglish memo word), is_missing.
- **Logic**: all, any, not over a group, 3-level nesting, an empty `all` ("…which is always true"), an empty `any` / empty `in`.
- **Types**: "the number 1" against a boolean fact, "the string "7000"" against an int fact, true/false/null, negative numbers like -5, a number > 2^32.
- **Enums in plain words**: "sent by RTGS", "elderly customers", "aged 60 or more" (= `60+`), "online card payments" (entry_mode ONLINE), "a confirmed fraud verdict".
- **Every outcome combination**: approve/hold/decline × each reason × freeze said/not said × stop/continue.
- **The confusable keywords** (the highest-value cases): `f.out_cnt_60m` vs `f.out_count_{N}m` vs `f.out_sum_{N}m` vs `f.out_sum_30m_inc` (current counts); `f.failed_25m` vs `f.failed_logins_{N}m` vs `f.dev_fail_30m`; `f.senders_15m` vs `f.senders_to_cp_60m` vs `f.payers_60m` vs `f.cp_senders_30m`; `f.card_30m` / `card_cnt_5m` / `card_count_10m` / `card_txn_15m` / `card_max_30m` / `card_max_120m` / `small_card_10m`; `f.last_memo` vs `f.last_out_memo`; `f.mins_since_login` vs `f.mins_since_fail`.
- **Undefined things** (RL §1.6 item 5): "the customer's risk score", "outgoing payments in the 45 minutes before" (no such window) → compile to a placeholder fact name that isn't in the table (it must evaluate as missing). Use `"fact": "UNDEFINED"` in `expected`.
- **Built-ins**: each of the 8 (account.balance, txn.hour, txn.geo_is_home, txn.amount_pct_of_monthly_avg, counterparty.*).
- Include Night 0's three texts verbatim as cases 01–03.

If you can't decide the single correct keyword for one of your own texts, the text is ambiguous: rewrite it the way the desk would.

### Task 2: submission package
- `README.md`: what it is, the architecture in 6 bullets (link docs/), how to run locally (`uv run uvicorn app.main:app`), how to deploy, the live URL (filled in by the lead).
- A 3–5 min explanation video (it's only the tie-breaker, but required): the problem, the architecture diagram, ordering/idempotency, the compiler + validation, a demo of `replay.py` against the live URL. Script by 20:30, record 20:50–21:00 once the code freezes.
- Get the *Participant Guidelines* PDF from the organisers if anyone has it, and check the submission form fields.

### Definition of done
- [ ] ≥ 40 cases committed, each listing the R# it covers
- [ ] Night 0's three texts are cases 01–03
- [ ] README + video link handed to the lead by 21:00
