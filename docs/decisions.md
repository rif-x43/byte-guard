# decisions.md: ambiguity log (D1–D24) + Night 0 cross-check

Status: **OPEN** = the team must decide (don't resolve it silently in code). **DEFAULT** = proposed, used unless someone objects. **FIXED** = settled by the PDF text.
When you change a decision, edit it here **first**, then the code, and cite `D#` in the code comment.

| # | Topic | Status | Decision |
|---|---|---|---|
| D1 | How several matched rules combine | DEFAULT (lead, 18:50) | The PDFs never say (searched both). Default: the **most severe decision wins** (DECLINE > HOLD > APPROVE); `matched_rules` = every matched rule in evaluation order; `reason_codes` = those rules' reasons in that order, de-duplicated. Alternative A: the first matched rule decides (decision + reason), and matched_rules still lists all. Night 0 can't tell them apart (only one rule matches). Freeze (R33 step 6) already says "**any** matched DECLINE rule has freeze", which suggests several matched rules can co-exist in one response. Keep the combiner in **one function** so switching takes a single line. |
| D2 | How English is compiled into rules | DEFAULT (changed 19:25): **Groq `openai/gpt-oss-120b`** (free tier), ONE call per ruleset (all uncached texts together, to fit ~8K tokens/min), reasoning_effort low, temperature 0, JSON mode, capped at 6.5 s, one retry on 429/5xx; validated (`app/compiler.py`) | Recommendation: an LLM at compile time (SESSION_START / RULES_UPDATE only), with a strict JSON schema, then a validator (every fact is in the keyword table or an `event.*` path; ops/values well-typed; decision/reason/freeze/stop present), a cache keyed by sha256(text), 1 retry, and a hard ≤ 6 s budget. Fallback when it fails: 422. Option B: a hand-written pattern parser. Option C: the parser first and the LLM as fallback. Needs: which API key and provider we have. |
| D3 | State storage | DEFAULT | In memory, a **single worker process** (uvicorn `--workers 1`). One `asyncio.Lock` per session. The host must be always-on: no sleep, and no restart during the 48 h. |
| D4 | Concurrency model | DEFAULT | Each session has a `next_seq` and a dict of buffered events. Each request awaits an `asyncio.Future` for its seq. A single **drain loop** per session processes `next_seq` while it's buffered. All money mutations happen inside the session lock, so two withdrawals can't both pass the funds check (R10, R33). |
| D5 | Global response storage | DEFAULT | `responses[seq] = (status, body, payload_fingerprint)`, used for R8/R9/R12. Store the 200s, 422s and the STALE/given-up markers. Never store 400s (R11). |
| D6 | Validation order | DEFAULT | Each invalid test event has exactly one problem (PS §8.4), so the order rarely matters. We use: MALFORMED_JSON → MISSING_FIELD (session_id/seq/type) → INVALID_FIELD (envelope types) → UNKNOWN_TYPE → UNKNOWN_SESSION → (duplicate / mismatch / stale check) → MISSING_FIELD / INVALID_FIELD of the type's fields → UNKNOWN_ACCOUNT. SESSION_START with an unknown session is of course allowed. |
| D7 | When the gap timer starts | DEFAULT | When the session is waiting on seq k and some event with seq > k is buffered, start a timer of `gap_timeout_ms` (from the moment the **first** later event arrived while k is missing). On expiry: mark k as given up, advance to k+1, and drain. Each new hole gets a fresh timer. Total wait stays far under 8 s. |
| D8 | Payload comparison for duplicates | DEFAULT (lead, 18:50): **received_at ignored** | PS: duplicate = "same seq, same payload". Default: canonical JSON (sorted keys) of the **whole body**, `received_at` included. Risk: if the grader re-sends with a new `received_at`, we'd answer a wrong 409. Alternative: compare everything **except** `received_at` (no rule or step uses it, R13). Recommend the alternative: it's the safer bet. |
| D9 | Duplicate of a request that's still pending | DEFAULT | If seq k is buffered but not yet processed and the same payload arrives again, the second request awaits the same future and gets the identical response. A different payload → 409 PAYLOAD_MISMATCH right away. |
| D10 | Seq below next_seq that we never saw | FIXED | It was given up → 409 STALE_SEQ (R7). |
| D11 | 400 on a seq we're waiting for | FIXED | It doesn't take the turn (R11). Keep waiting, and the gap timer keeps running. |
| D12 | Events after SESSION_END / seq > N | DEFAULT | Process normally (we don't know N up front). |
| D13 | Hold capacity bucket | FIXED | Per Dhaka **clock hour** of the event's `ts` (e.g. `2026-12-10T23`), not a rolling 60 min (PS §10.3). |
| D14 | Verdict on a ref_seq we haven't processed yet (future / given up) | FIXED | No money effect (PS §10.4). For confirmed_fraud (R38): only if the ref_seq is a stored TRANSFER **in our history**. If it's in the future, its payee is unknown, so nothing changes. |
| D15 | Verdict marking payee when ref TRANSFER was a 400/never processed | DEFAULT | Not in history → no marking. |
| D16 | Facts echo scope | FIXED | Every built-in + `f.*` read by **any enabled rule** of the live ruleset, even rules skipped after a stop (PS §8.2 "every … that an enabled rule … reads"). Night 0 seq 6 confirms: it echoes R-ATO-02's facts although that rule didn't match. Never `event.*`. |
| D17 | Facts on step 1/2/3 responses | FIXED | The rules weren't reached → omit `facts` (or `{}`). Not graded. |
| D18 | No ruleset (failed SESSION_START compile) | FIXED | Every money-out event that reaches step 4 gets `default` (R53). Facts = `{}` (no enabled rules read anything). |
| D19 | Default decision HOLD / DECLINE | DEFAULT | The default goes through steps 5–7 like a rule decision. Capacity applies to a default HOLD. A default DECLINE never freezes (no rule has freeze). |
| D20 | HOLD on INTERNAL transfer: the receiver's balance | FIXED | It's credited only on LEGIT (R32). |
| D21 | Explanation text | DEFAULT | Use Night 0's format: `"<DECISION> by <ids> (<reasons>); facts: k=v, …"`, or `"DECLINE: ACCOUNT_FROZEN"`, etc. Not scored. |
| D22 | MFS_CASHOUT has no device_id | FIXED | So `f.dev_big_60m` never counts past cash-outs (R69 "a past event with no value there never counts"), and is missing when the current event is a cash-out. Implement it literally; don't "fix" it. |
| D23 | Undefined keyword read by a rule (e.g. `f.risk_score`, `f.out_count_60m`) | FIXED | Compile it to that literal name. At runtime it's missing → leaf false (not → true). The facts echo may include it as null. |
| D24 | Hosting | DEFAULT (changed 19:10): **Railway** Hobby, Singapore `asia-southeast1-eqsg3a`, Serverless OFF, 1 replica, **1 worker** (`railway.json`), deployed from branch `release`, frozen after submission. Postgres attached but holds no night state. | Must be always-on, near Singapore, HTTPS, single process. Candidates: Render (Singapore, paid "Starter" avoids sleep), Fly.io (sin region, `min_machines_running=1`), Railway (asia-southeast). Free tiers that sleep are OK only if they wake within 90 s **and** never sleep mid-night. Decide by 19:15. |
| D25 | One rule's text fails to compile | DEFAULT | Drop only that rule (it never matches) and still ACK. 422 only if **no** rule of the ruleset compiles. Rationale: a 422 on SESSION_START would leave the whole night on the default. |
| D26 | Where compiled rules live | DEFAULT | In memory (CACHE) + Postgres table `compiled_rule` keyed by sha256(text). Loaded at startup; Groq is called only for texts not seen before. The rules can't be precompiled: hidden nights send new texts at runtime. |
| D27 | Compiler providers | DEFAULT (19:50) | Gemini `gemini-3.6-flash`, Groq `openai/gpt-oss-120b` and DeepSeek `deepseek-flash`, all via the OpenAI-compatible API, asked **in parallel**. A provider without a key is skipped. We stop when two agree on every rule, or 1.5 s after the first valid reply; then we vote per rule (majority, then no-UNDEFINED, then provider order). Measured: Groq's free tier allows 8K tokens/min (about 2 compiles/min). |
| D28 | When compiling happens | DEFAULT (19:55) | SESSION_START / RULES_UPDATE are ACKed **immediately** (RL 1.8: the expected answer is always ACK, a 422 never is), and the ruleset compiles in the background (budget 12 s). The night's next event waits for the compile, at most 7 s after it arrived. If the compile fails, the ruleset in force stays (the default after SESSION_START). We never send 422 now. |

---
## Night 0 cross-check (P-03, session S-014): hand-verified

Deliveries in order: 1, 2, then the ooo wave sends **4 before 3**, then 5, 6, 7. All expected statuses are 200.

| seq | type | expected | why |
|---|---|---|---|
| 1 | SESSION_START (rules R-1: R-ATO-02) | ACK | compiled OK (R21) |
| 2 | LOGIN fail @22:40 | ACK | non-money |
| 4 (arrives first) | SIM_SWAP @23:05 | ACK | must be **held** until seq 3 arrives (≤ 100 ms later), then processed after 3 (R5) |
| 3 | LOGIN fail @23:03 | ACK | — |
| 5 | RULES_UPDATE R-2: R-ATO-02 (reworded) + R-ATO-03 | ACK | — |
| 6 | TRANSFER 15000 @23:20, first_seen null | `HOLD`, `["ACCOUNT_TAKEOVER"]`, `["R-ATO-03"]`, `[]`, balance_after **65000** | see below |
| 7 | SESSION_END | ACK | — |

Seq 6 by hand:
- `f.mins_since_sim_swap` = 23:20 − 23:05 = **15**
- `counterparty.is_new` = **true**
- `f.out_count_10m` = **0** (no earlier money-out)
- `f.failed_logins_45m`: window [22:35, 23:20] holds the logins at 22:40 and 23:03 → **2**. It counts the 22:40 login, which happened **before** the RULES_UPDATE that introduced the rule (R68).
- R-ATO-02: all(15≤60 ✓, is_new ✓, any(15000≥50000 ✗, 0≥1 ✗) ✗) → no match.
- R-ATO-03: all(2≥2 ✓, 15≤60 ✓) → **HOLD / ACCOUNT_TAKEOVER**, stop=false.
- Capacity: 5 per hour, hour 23 has 0 used → stays HOLD. Reserve 15000 → 80000 − 15000 = **65000**.
- facts echoed = facts of **both** enabled rules: `{f.mins_since_sim_swap:15, counterparty.is_new:true, f.out_count_10m:0, f.failed_logins_45m:2}`. `event.amount` is **not** echoed (D16).
- `saved_reference: -22500` = −1.5 × 15000. So this transfer was legitimate, and the official rules still hold it. We copy the rules, not the "right" fraud answer (R65).

**No contradiction** found between Night 0 and the PDFs.

## D29: several API keys per provider (decided)
`GROQ_API_KEY`, `GEMINI_API_KEY` and `DEEPSEEK_API_KEY` may each hold several keys separated by commas, spaces or newlines. The compiler uses them round-robin. A key that gets 429/401/403 is skipped for the next one, up to `COMPILER_MAX_KEY_TRIES` (default 4) within the call's time budget. This spreads the free-tier rate limits. Key values are never logged.
