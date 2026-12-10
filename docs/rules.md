# rules.md: numbered behaviour rules (R1–R80) + keyword table

Source: Problem Statement (PS) and Rule Language (RL), [source/](source/). Cite `R#` in code comments and test names.
If a rule here disagrees with the PDF, the PDF wins: fix this file and note it in [decisions.md](decisions.md).

---
## A. Sessions, ordering, delivery (PS §2, §6, §8.4)

- **R1** State is kept per `session_id`. Nothing carries between nights. Nights are fully isolated.
- **R2** Several nights run concurrently. Requests of different sessions must not block each other.
- **R3** seq 1 is always SESSION_START and seq N is SESSION_END. The grader sends SESSION_START alone and waits for its response before sending anything else in that night.
- **R4** An event for a session_id that has had no SESSION_START → 400 UNKNOWN_SESSION.
- **R5** Events are processed strictly in seq order. If seq k+1 arrives before k, hold the k+1 request open (don't answer) until k is processed or given up.
- **R6** Gap timeout: wait at most `config.gap_timeout_ms` (1500 ms in every night) for a missing seq. After that, give it up and continue with the next seq. (See D7 for when the timer starts.)
- **R7** A given-up seq that later arrives (≥ 4 s after it was given up) → 409 STALE_SEQ. It is not processed and not stored.
- **R8** Duplicate: same seq, same payload → return **exactly** the stored first response (same status + body), even if the rules have changed since. A duplicate is not re-processed and doesn't enter history.
- **R9** Same seq, different payload → 409 PAYLOAD_MISMATCH. (See D8 for how payloads are compared.)
- **R10** Out-of-order waves stagger by at most 100 ms, and a rush is up to ~30 concurrent requests. Every request, held ones included, must be answered within 8 s.
- **R11** An invalid event (400) changes no state, is not stored and does **not** take its seq's turn. A valid event with that seq may come later, or never.
- **R12** A 422 COMPILATION_FAILED **does** take its seq's turn, is stored, and its duplicate gets the same 422.
- **R13** `received_at` is never used by any rule or pipeline step. Order and time come from `seq` and `ts` only.

## B. Validation (PS §7, §8.4)

- **R14** Body is not valid JSON, or not a JSON object → 400 MALFORMED_JSON.
- **R15** Missing required field, or required field = `null` → 400 MISSING_FIELD. (`memo` is optional and may be null. `counterparty.first_seen` key is required but may be null.)
- **R16** Wrong type or impossible value → 400 INVALID_FIELD: amount not an integer or ≤ 0, `true`/`false` used as an int, `"5"` used as an int, unknown rail / entry_mode / verdict / segment / age_band, malformed timestamp (must be `YYYY-MM-DDTHH:MM:SS+06:00`), malformed first_seen date, non-string where a string is required, non-object block.
- **R17** `type` not one of the 14 → 400 UNKNOWN_TYPE.
- **R18** Money event `account_id` not in config.accounts, or INTERNAL transfer `counterparty.account_id` not in config.accounts → 400 UNKNOWN_ACCOUNT.
- **R19** Unknown extra fields: ignore, never an error.
- **R20** FastAPI's default 422/500 must never be sent. Our only 422 is COMPILATION_FAILED. Every error body is exactly `{"error":"<CODE>"}`.

## C. Responses (PS §8)

- **R21** Non-money events (SESSION_START ok, SESSION_END, RULES_UPDATE ok, LOGIN, SIM_SWAP, DEVICE_CHANGE, PASSWORD_RESET, BENEFICIARY_ADD, ANALYST_VERDICT): exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- **R22** Money events always carry `balance_after` (available balance of `account_id` after the event) and `explanation` (free text, faithful, not scored).
- **R23** `reason_codes` = `["NONE"]` when there's nothing to report. Order matters.
- **R24** `matched_rules` = matched rule ids in evaluation order; `[]` when none matched or rules weren't evaluated.
- **R25** `actions` = `[]` or exactly one `{"type":"FREEZE","account_id":<account_id>}`.
- **R26** Enum strings exact (upper case, underscores).

## D. Money & pipeline (PS §10)

- **R27** Money-in = SALARY_CREDIT, REMITTANCE_IN. Money-out = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY.
- **R28** Each A- account opens at `config.accounts[].balance`.
- **R29** Available balance = opening − approved debits − open hold reservations + credits.
- **R30** APPROVE on money-out debits. HOLD reserves (lowers available). DECLINE changes nothing.
- **R31** Money-in is always credited, even into a frozen account.
- **R32** An approved INTERNAL transfer credits the receiving A- account immediately. A HOLD INTERNAL credits it only on a later LEGIT verdict.
- **R33** Pipeline order, for every valid **new** money event. The first step that produces a response ends it, except that steps 5–7 always follow step 4:
  1. **Money in** → credit, `APPROVE`, `["NONE"]`, no rules, no facts.
  2. **Frozen** account_id → `DECLINE`, `["ACCOUNT_FROZEN"]`, `matched_rules: []`, `actions: []`.
  3. **Funds**: available < amount → `DECLINE`, `["INSUFFICIENT_FUNDS"]`, `[]`, `[]`.
  4. **Rule engine** (section E).
  5. **Hold capacity**: decision HOLD and this hour's capacity is used up → decision `APPROVE`, reason_codes `["HOLD_CAPACITY_EXCEEDED"]`, matched_rules unchanged.
  6. **Freeze**: final decision DECLINE and **any** matched DECLINE rule has freeze=true → actions = one FREEZE; the account is frozen.
  7. **Apply & store**: apply the money effect, set balance_after, store the response under its seq.
- **R34** Responses from steps 2 and 3 are stored like any other response (idempotent replay).
- **R35** Hold capacity: at most `hold_capacity_per_hour` **final** HOLDs per Dhaka clock hour of the held event's `ts` (bucket = date + hour, e.g. 23:00–23:59). A HOLD turned into APPROVE at step 5 uses none. Capacity never comes back within the hour, even when a hold is resolved.
- **R36** ANALYST_VERDICT names `ref_seq`. If our stored decision for it was HOLD and the hold is still open: FRAUD → release the reservation (back to available); LEGIT → capture (final debit) and, on INTERNAL, credit the receiver.
- **R37** Every other case has no money effect: not a HOLD, already resolved, never processed, given up, still in the future, not a money event.
- **R38** A FRAUD verdict whose ref_seq is a TRANSFER marks that transfer's `counterparty.account_id` as confirmed fraud for the rest of the night, **whatever we decided** about that transfer. Repeating it changes nothing.
- **R39** A freeze lasts all night and can't be undone. Every later money-out from that account → step 2. Money-in is unaffected.
- **R40** A timed-out request (> 8 s) has no effect on money in the grader's world. So never be slow.

## E. Rule engine (RL §1.1–1.4, §1.8)

- **R41** The ruleset in force for an event = SESSION_START's `config.rules`, or the latest successful RULES_UPDATE **before it in seq order**. Each RULES_UPDATE is a complete replacement.
- **R42** Skip rules with `enabled: false` completely (no evaluation, no facts).
- **R43** Evaluation order: `priority` ascending; ties broken by `id` in ascending code-point order (plain Python string compare).
- **R44** A matched rule with `stop: true` ends evaluation: no later rule is evaluated. A stop rule that does not match has no effect.
- **R45** No rule matched → decision = `default.decision`, reason_codes = `[default.reason]`, matched_rules = `[]`.
- **R46** Several matched rules combine per **D1 (OPEN)**: current default: most severe decision wins (DECLINE > HOLD > APPROVE); matched_rules = every matched rule in evaluation order; reason_codes = their reasons in order, de-duplicated.
- **R47** `then.freeze` exists only on DECLINE rules; not said = false.
- **R48** Conditions: leaf `{fact, op, value}`; `all` (empty → true); `any` (empty → false); `not`. Nesting ≤ 5 levels. Never raises; always true/false.
- **R49** Operators: `eq`/`neq` (same JSON type, exact case-sensitive strings); `gt`/`gte`/`lt`/`lte` (fact must be a number, value an integer); `in`/`not_in` (fact equals one / none of the array elements; empty: `in` false, `not_in` true); `contains_any` (NFC-normalize + lower-case both sides; fact contains ≥ 1 element as substring; empty array false; `""` element matches any present string; non-string fact false); `is_missing` (fact missing or null; value ignored).
- **R50** **Strict types**: for every operator except is_missing, the leaf is **false** if the fact is missing, null, or of a type the operator/value doesn't accept. That includes `neq` and `not_in`. A surrounding `not` flips it to true, as intended.
- **R51** Booleans are not numbers (`True == 1` must be false). In `in`/`not_in` an element of a different type never equals. Numbers are integers and may exceed 32 bits.
- **R52** Anything the keyword table doesn't define counts as missing. Never compute an undefined fact yourself.
- **R53** Failed compile of SESSION_START → 422; the night exists with its config and accounts but **no rules**: every event that reaches the engine gets the default. Failed RULES_UPDATE → 422; the previous ruleset stays in force. Compiling counts toward the 8 s limit.

## F. Compiling the English (RL §1.7)

- **R54** Each rule's `text` holds its condition, outcome and stop. Only version, default, id, priority and enabled are JSON. Rule ids are never in the text.
- **R55** Every fact is named by meaning, so that exactly one keyword fits. Outgoing payments are always said with their four kinds.
- **R56** Numbers are digits exactly as in the rule (`50000`, `60`, `-5`). Never spelled out, rounded, `50k` or "an hour".
- **R57** Open text values are in double quotes, exact (case, spacing, Bangla kept). Published enums may be plain words that fit one value ("sent by RTGS", "elderly customers", "aged 60 or more" = `60+`).
- **R58** Booleans: true/false; null: null. If the value's type differs from the fact's type, the type is named: "the number 1", "the string "7000"" → keep that type (the leaf will then be false by R50).
- **R59** Comparators: gte = "X or more" / "at least X"; lte = "X or less" / "no more than X"; gt = "more than X"; lt = "less than X". Never vague words.
- **R60** neq = "is not equal to" / "is something other than". not = "it is not the case that …" over the whole group. is_missing = "is missing or null". "Unless" is never used.
- **R61** Lists: "is one of" = in, "is none of" = not_in (also for one element). contains_any = "contains any of these, ignoring case: …". Empty lists and groups are said explicitly ("one of an empty list of values, which is never true").
- **R62** Grouping: never a bare "A and B or C". Nesting is said as "both … and …", "either … or …", "all of these: …", "any one of these: …", or a spoken list ("three things: …").
- **R63** Nothing extra: every part of the condition is said, nothing else (no purpose, no extra condition).
- **R64** Outcome words: decision "approve it" / "hold it (for the analysts)" / "decline it"; reason "as an account takeover" / "as mule activity" / "as a social engineering scam" / "as card testing" / "as a dormant reactivation" / "with no fraud reason" (NONE); freeze "and freeze the account" (else false); stop "don't check any further rules" = true / "keep checking the rest" = false (always said). The words stop/block/reject/flag/allow are never used.
- **R65** The reason codes and memos are context; **the text decides**. Enforce the text exactly, even when it looks wrong. Never add fraud checks of our own.

## G. Facts & features (RL §1.5–1.6, §2)

- **R66** Event facts: `event.<dotted.path>` of the current event. Absent or null → missing. `""` is present. Array elements can't be addressed.
- **R67** History = every valid, non-duplicate event already processed in this night, in seq order, whatever decision it got (including step-2/3 declines and non-money events). Lost, invalid, given-up and duplicate events are not in it.
- **R68** A feature sees all of tonight's history, including events from before the RULES_UPDATE that first reads it. **Compute features from the full history on demand.** Never only from "since this rule was live".
- **R69** Key match: a past event counts only if it has the same value as the current event at the feature's key (account_id, customer.id, card_id, device_id, counterparty.account_id). Current event has no value there → feature missing. A past event without that key never counts.
- **R70** Window "in the W minutes before this event (both ends included)" = past `ts` ∈ [t − W min, t]. "Minutes since" = whole minutes, rounded down.
- **R71** "The current event also counts if it qualifies" (only the features marked **+cur** below): include the current event in the set.
- **R72** Features are computed only for events that reach step 4. `facts` = every built-in + feature read by any **enabled** rule of the live ruleset (even rules not evaluated because of an earlier stop), `null` if missing. Never `event.*`. Undefined names: null or omit.
- **R73** `txn.hour` = Dhaka clock hour (0–23) of `ts`. Since ts is always +06:00, that's the HH of the string.
- **R74** `counterparty.first_seen_days` = (Dhaka calendar date of ts) − first_seen date, in days.
- **R75** `counterparty.confirmed_fraud`: TRANSFER only, boolean (false unless R38 marked that payee). Missing on other types.
- **R76** `counterparty.mins_since_beneficiary_add`: whole minutes since the latest earlier BENEFICIARY_ADD **by this customer** whose `beneficiary.account_id` == this transfer's `counterparty.account_id`. Missing if never. TRANSFER only.
- **R77** `txn.amount_pct_of_monthly_avg` = floor(amount × 100 / max(1, avg_monthly_out)), integer arithmetic. Money-out only.
- **R78** `account.balance` = available balance of account_id **just before** this event. Money-out only.
- **R79** `txn.geo_is_home` = (event.geo == customer.home_geo), exact. Only money-out events that carry a geo (TRANSFER, MFS_CASHOUT); missing on CARD_TXN and BILL_PAY.
- **R80** `counterparty.is_new` = (first_seen is null). TRANSFER only; missing everywhere else.

---
## Keyword table: built-in facts

| Keyword | Type | Applies to | Value |
|---|---|---|---|
| `account.balance` | int | money-out | available balance before this event |
| `txn.hour` | int | money-out | Dhaka hour 0–23 |
| `txn.geo_is_home` | bool | TRANSFER, MFS_CASHOUT | geo == customer.home_geo |
| `txn.amount_pct_of_monthly_avg` | int | money-out | floor(amount×100/max(1,avg_monthly_out)) |
| `counterparty.is_new` | bool | TRANSFER | first_seen is null |
| `counterparty.first_seen_days` | int | TRANSFER | Dhaka-calendar days since first_seen; missing if null |
| `counterparty.confirmed_fraud` | bool | TRANSFER | payee had a FRAUD verdict on an earlier transfer |
| `counterparty.mins_since_beneficiary_add` | int | TRANSFER | minutes since this customer last added this payee; missing if never |

## Keyword table: features

Legend. **OUT** = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY. **+cur** = the current event also counts if it qualifies (otherwise the current event never counts). Empty = the value when nothing counts. Windows include both ends.

| Keyword | Measures | Over types | Key | Filter | Window | +cur | Empty |
|---|---|---|---|---|---|---|---|
| `f.agents_90m` | distinct agent_id | MFS_CASHOUT | account_id | – | 90 | **+cur** | 0 |
| `f.bills_20m` | count | BILL_PAY | account_id | – | 20 | – | 0 |
| `f.card_30m` | count | CARD_TXN | card_id | – | 30 | – | 0 |
| `f.card_cnt_5m` | count | CARD_TXN | card_id | – | 5 | – | 0 |
| `f.card_count_10m` | count | CARD_TXN | card_id | – | 10 | – | 0 |
| `f.card_max_120m` | max amount | CARD_TXN | card_id | – | 120 | **+cur** | missing |
| `f.card_max_30m` | max amount | CARD_TXN | card_id | – | 30 | – | missing |
| `f.card_txn_15m` | count | CARD_TXN | card_id | – | 15 | – | 0 |
| `f.cash_count_60m` | count | MFS_CASHOUT | customer.id | – | 60 | – | 0 |
| `f.cash_max_45m` | max amount | MFS_CASHOUT | account_id | – | 45 | – | missing |
| `f.cashouts_10m` | count | MFS_CASHOUT | account_id | – | 10 | – | 0 |
| `f.cp_senders_30m` | distinct account_id | TRANSFER | counterparty.account_id | – | 30 | **+cur** | 0 |
| `f.cust_amt_60m` | sum amount (skip events without amount) | TRANSFER, LOGIN | customer.id | – | 60 | – | 0 |
| `f.dev_big_60m` | count | TRANSFER, MFS_CASHOUT | device_id | amount ≥ 10000 | 60 | – | 0 |
| `f.dev_fail_30m` | count | LOGIN | device_id | success == false | 30 | – | 0 |
| `f.dev_people_60m` | distinct customer.id | LOGIN, TRANSFER | device_id | – | 60 | – | 0 |
| `f.devices_60m` | distinct device_id | LOGIN | customer.id | – | 60 | – | 0 |
| `f.failed_25m` | count | LOGIN | customer.id | success == false | 25 | – | 0 |
| `f.failed_logins_{N}m` N∈{20,30,45,60} | count | LOGIN | customer.id | success == false | N | – | 0 |
| `f.last_memo` | memo of latest earlier | TRANSFER | account_id | – | – | – | missing (none, or no memo) |
| `f.last_out_memo` | memo of latest earlier | TRANSFER, MFS_CASHOUT | account_id | – | – | – | missing |
| `f.last_reset_method` | method of latest earlier | PASSWORD_RESET | customer.id | – | – | – | missing |
| `f.mins_since_device_change` | minutes since latest earlier | DEVICE_CHANGE | customer.id | – | – | – | missing |
| `f.mins_since_fail` | minutes since latest earlier | LOGIN | customer.id | success == false | – | – | missing |
| `f.mins_since_login` | minutes since latest earlier | LOGIN | customer.id | success == true | – | – | missing |
| `f.mins_since_out` | minutes since latest earlier | OUT | account_id | – | – | – | missing |
| `f.mins_since_reset` | minutes since latest earlier | PASSWORD_RESET | customer.id | – | – | – | missing |
| `f.mins_since_sim_swap` | minutes since latest earlier | SIM_SWAP | customer.id | – | – | – | missing |
| `f.new_device` | new_device_id of latest earlier | DEVICE_CHANGE | customer.id | – | – | – | missing |
| `f.out_cnt_60m` | count | OUT | account_id | – | 60 | – | 0 |
| `f.out_count_{N}m` N∈{10,15,20,25,30} | count | OUT | account_id | – | N | – | 0 |
| `f.out_new_sum_90m` | sum amount | TRANSFER | account_id | first_seen missing or null | 90 | – | 0 |
| `f.out_sum_30m_inc` | sum amount | OUT | account_id | – | 30 | **+cur** | 0 |
| `f.out_sum_{N}m` N∈{15,30,60,90} | sum amount | OUT | account_id | – | N | – | 0 |
| `f.payers_60m` | distinct account_id | TRANSFER | counterparty.account_id | – | 60 | – | 0 |
| `f.senders_15m` | distinct account_id | TRANSFER | counterparty.account_id | – | 15 | **+cur** | 0 |
| `f.senders_to_cp_60m` | distinct account_id | TRANSFER | counterparty.account_id | – | 60 | **+cur** | 0 |
| `f.small_card_10m` | count | CARD_TXN | card_id | amount ≤ 100 | 10 | – | 0 |
| `f.tr_max_60m` | max amount | TRANSFER | account_id | – | 60 | – | missing |

Notes on traps:
- Windows that are **not** listed don't exist: `f.out_count_60m` is undefined (→ missing), while `f.out_cnt_60m` exists. `f.failed_logins_25m` is undefined, while `f.failed_25m` exists. Same for `f.out_sum_10m`. Match the table literally.
- `f.cust_amt_60m` includes LOGIN events, but logins have no amount, so they're skipped. Don't "fix" it.
- "Distinct values … values of different types differ": compare (type, value) pairs.
- `latest earlier` features have no window: any time earlier tonight.
- Keys come from the **current** event: e.g. `f.card_30m` on a TRANSFER has no card_id → missing (R69).
- `f.dev_*` on a CARD_TXN / BILL_PAY / MFS_CASHOUT (no device_id) → missing.
