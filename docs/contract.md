# contract.md: the API contract (exact)

Source: Problem Statement §5, §7, §8 ([source/problem.txt](source/problem.txt)). If this file and the PDF disagree, the PDF wins: fix this file.

## Endpoints

| Method | Path | Behaviour |
|---|---|---|
| GET | `/health` | `200 {"status":"ok"}`. Must answer within 90 s of the grader's first call (cold start is OK). |
| POST | `/decide` | One event in, one JSON response out, **within 8 s** (time spent holding the request back counts). |

The grader calls nothing else. There are no callbacks and no polling.

## How the grader reads our status codes (§5.1)

| We reply | Grader |
|---|---|
| 200 + valid body | compared field by field |
| 400 / 409 + `{"error":CODE}` | correct only if that error was expected |
| 422 `{"error":"COMPILATION_FAILED"}` | allowed only on SESSION_START / RULES_UPDATE; the event's checks fail, the night continues |
| anything else, or a body that isn't JSON | every check on that event fails |
| > 8 s | every check fails, and **the event has no effect on money** |

=> FastAPI's default 422 (request validation) and default 500 must never leak. We parse the raw body ourselves.

## Request: envelope (every event)

| Field | Type | Notes |
|---|---|---|
| `session_id` | string | one night |
| `seq` | integer | 1..N. seq 1 = SESSION_START, seq N = SESSION_END |
| `type` | string | one of the 14 types below |
| `ts` | timestamp | `YYYY-MM-DDTHH:MM:SS+06:00`. Strictly increasing with seq |
| `received_at` | timestamp | ≥ ts, no order. **No rule and no pipeline step uses it** |

Unknown extra fields may appear on any event: ignore them.

## Request: event types and their required fields (§7.3)

| type | fields besides the envelope | money? |
|---|---|---|
| `SESSION_START` | `config` | – |
| `SESSION_END` | – | – |
| `RULES_UPDATE` | `rules` (ruleset) | – |
| `LOGIN` | `customer`, `device_id`, `geo`, `success` | – |
| `SIM_SWAP` | `customer` | – |
| `DEVICE_CHANGE` | `customer`, `old_device_id`, `new_device_id` | – |
| `PASSWORD_RESET` | `customer`, `device_id`, `method` | – |
| `BENEFICIARY_ADD` | `customer`, `beneficiary` | – |
| `ANALYST_VERDICT` | `ref_seq`, `verdict` | – |
| `SALARY_CREDIT` | `customer`, `account_id`, `amount`, `source` | **in** |
| `REMITTANCE_IN` | `customer`, `account_id`, `amount`, `source_country` | **in** |
| `TRANSFER` | `customer`, `account_id`, `amount`, `rail`, `device_id`, `geo`, `counterparty`, `memo`? | **out** |
| `MFS_CASHOUT` | `customer`, `account_id`, `amount`, `agent_id`, `geo`, `memo`? | **out** |
| `CARD_TXN` | `customer`, `account_id`, `amount`, `card_id`, `merchant`, `entry_mode` | **out** |
| `BILL_PAY` | `customer`, `account_id`, `amount`, `biller_category` | **out** |

Every listed field is required, except `memo`, which may be absent or `null`.

### Field types (§7.4–7.7)

| Field | Type / allowed values |
|---|---|
| `account_id` | string, `A-…`, must be in `config.accounts` (else 400 UNKNOWN_ACCOUNT) |
| `amount` | integer > 0 (JSON bool is NOT an integer; `"5"` is NOT an integer) |
| `rail` | `NPSB` \| `BEFTN` \| `RTGS` \| `INTERNAL`. On INTERNAL, `counterparty.account_id` must be in config.accounts |
| `entry_mode` | `ONLINE` \| `POS` |
| `verdict` | `FRAUD` \| `LEGIT` |
| `success` | boolean |
| `ref_seq` | integer |
| `device_id`, `geo`, `agent_id`, `card_id`, `biller_category`, `source`, `source_country`, `old_device_id`, `new_device_id`, `method` | string |
| `memo` | string, or absent or null |
| `customer` | object: `id` str, `segment` ∈ {STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL}, `age_band` ∈ {18-25, 26-35, 36-45, 46-59, 60+}, `account_age_days` int, `last_active_days` int, `avg_monthly_out` int (can be 0), `home_geo` str |
| `counterparty` | object: `account_id` str (`A-…` or `X-…`), `bank` str, `name` str, `first_seen` `YYYY-MM-DD` or `null` (**the key is required**, null is allowed) |
| `beneficiary` | object: `account_id`, `bank`, `name`: strings |
| `merchant` | object: `id`, `category`, `country`: strings |
| `config` | object: `night_start`, `night_end` timestamps; `hold_capacity_per_hour` int; `gap_timeout_ms` int; `accounts` array of `{account_id, customer_id, balance}`; `rules` ruleset |
| `rules` (ruleset) | `{version: str, default: {decision, reason}, rules: [{id: str, priority: int, enabled: bool, text: str}]}` (always well-formed, per Rule Language §1.1) |

## Response: 200 body (§8.1–8.2)

```json
{
  "decision": "APPROVE" | "HOLD" | "DECLINE" | "ACK",
  "reason_codes": ["..."],
  "matched_rules": ["rule id", "..."],
  "actions": [] | [{"type": "FREEZE", "account_id": "A-…"}],
  "balance_after": 65000,
  "facts": {"f.x": 1, "counterparty.is_new": true},
  "explanation": "..."
}
```

| Field | Rule |
|---|---|
| `decision` | money-out: APPROVE/HOLD/DECLINE. Money-in: APPROVE. Everything else: ACK |
| `reason_codes` | from the matched rules, OR one system code. Order matters. `["NONE"]` when there's nothing |
| `matched_rules` | rule ids in evaluation order. `[]` if none matched or rules weren't evaluated |
| `actions` | `[]` or exactly one FREEZE |
| `balance_after` | money events only: the **available** balance of `account_id` after this event. Omit or null otherwise |
| `facts` | only on responses that reached the rule engine: every feature + built-in fact read by an **enabled** rule of the live ruleset, `null` when missing. Never `event.*`. Others: omit or `{}` |
| `explanation` | required on money events, not scored |

**Non-money event (exact):** `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`

### Reason codes (§8.3)
- Fraud families (rules only): `ACCOUNT_TAKEOVER`, `MULE_ACTIVITY`, `SOCIAL_ENGINEERING_SCAM`, `CARD_TESTING`, `DORMANT_REACTIVATION`, `NONE`
- System (pipeline only): `ACCOUNT_FROZEN`, `INSUFFICIENT_FUNDS`, `HOLD_CAPACITY_EXCEEDED`

## Errors (§8.4): body is always `{"error":"<CODE>"}`; status and code are both graded

| Status | Code | When |
|---|---|---|
| 400 | `MALFORMED_JSON` | body isn't valid JSON, or isn't a JSON object |
| 400 | `MISSING_FIELD` | required field absent, or present as `null` |
| 400 | `INVALID_FIELD` | wrong type or impossible value (non-int / ≤0 amount, unknown rail, bad timestamp, …) |
| 400 | `UNKNOWN_TYPE` | `type` isn't one of the 14 |
| 400 | `UNKNOWN_SESSION` | session_id has had no SESSION_START |
| 400 | `UNKNOWN_ACCOUNT` | money event's account_id, or an INTERNAL transfer's counterparty.account_id, isn't in config.accounts |
| 409 | `PAYLOAD_MISMATCH` | a seq we already have arrives with a different payload |
| 409 | `STALE_SEQ` | an event arrives after the night already moved past its seq without it |
| 422 | `COMPILATION_FAILED` | we couldn't compile a valid SESSION_START / RULES_UPDATE. Never the expected answer |

Each invalid test event has **exactly one** problem. A 400 changes nothing, is not stored and does **not** take its seq's turn. A 422 **does** take its turn, and a duplicate of it gets the same 422.
