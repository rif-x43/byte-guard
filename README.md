# byte-guard: Night Watch

A real-time fraud rule engine API for Byte City Bank. It receives a night of banking events one at a time and answers each with APPROVE, HOLD, DECLINE or ACK, using the risk desk's rules written in plain English.

**Live URL:** byte-guard.up.railway.app
**Health check:** `GET /health` → 200 `{"status":"ok"}`
**Deployed commit:** `5f8614d`

Built for the RUET CSE Fest 2K27 Byte City AI Hackathon, preliminary round (Mission 01).

## Overview
The grader plays "nights" of events (logins, transfers, cash-outs, card payments, verdicts and others) against `POST /decide`. The service keeps each account's balance, holds and frozen state, puts events back in `seq` order, answers duplicates with the stored response, and computes the behaviour features (`f.*`) and built-in facts from the night's history. The English rules arrive at the start of a night (and again on RULES_UPDATE). An LLM compiles them into JSON condition trees, which are validated against the keyword table, then evaluated in priority order. Every decision is made by plain code; event data is never sent to the LLM.

## Tech Stack
| Layer | Technology |
|---|---|
| Language | Python 3.12 (`python:3.12-slim` image) |
| Framework | FastAPI 0.166.0, served by uvicorn 0.56.0 with **1 worker** |
| Night state | In memory, one ordered event queue per session |
| Database | PostgreSQL through SQLAlchemy 2.1.10 + psycopg 3.3.10 (stores compiled rules only); SQLite works for local runs |
| Rule compiler | `openai` 3.66.0 SDK pointed at the OpenAI-compatible APIs of Google Gemini (`gemini-3.6-flash`) and Groq (`openai/gpt-oss-120b`) |
| Hosting | Railway, Singapore region (`asia-southeast1-eqsg3a`), 1 replica, Dockerfile build |

## API Endpoints
From [docs/contract.md](docs/contract.md):

| Method | Path | Description | Success | Errors |
|---|---|---|---|---|
| GET | `/health` | Returns `{"status":"ok"}`. Must answer within 90 s of the grader's first call. | 200 | none |
| POST | `/decide` | One event in, one JSON response out, within 8 s (time spent holding the request back counts). | 200 | 400 `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`; 409 `PAYLOAD_MISMATCH`, `STALE_SEQ`; 422 `COMPILATION_FAILED` |

Every error body is `{"error":"<CODE>"}`. The contract allows 422 `COMPILATION_FAILED` only on SESSION_START and RULES_UPDATE. This service never sends it: those events are always ACKed and compiled in the background (D28).

## Project Structure
```
app/        the service: main.py (routes), validate.py (request checks), session.py (seq ordering,
            duplicates, gap timer), pipeline.py (money steps and verdicts), engine.py (rule evaluation),
            facts.py (features and built-ins), compiler.py + compiler_prompt.md (English → JSON rules),
            db.py (Postgres store of compiled rules)
docs/       the source of truth: contract, rules R1–R80, decisions D1–D29, the problem PDFs, Night 0
tests/      pytest suite, test nights (tests/nights/) and golden compiler cases (tests/compiler_cases/)
tools/      replay scripts that play nights against any base URL, and a live compiler check
```

## Setup & Run Locally
1. Clone:
   ```bash
   git clone https://github.com/rif-x43/byte-guard.git
   cd byte-guard
   ```
2. Create a virtual environment and install the requirements:
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. Environment variables: `cp .env.example .env`, then fill in the values. The names are:
   `GEMINI_API_KEY`, `GROQ_API_KEY`, `DEEPSEEK_API_KEY` (each may hold several keys separated by commas; a provider without a key is skipped), `COMPILER_PROVIDERS`, `GEMINI_MODEL`, `GROQ_MODEL`, `DEEPSEEK_MODEL` (optional), `DATABASE_URL`, `PORT`.
   For a local run without Postgres, use `DATABASE_URL=sqlite:///local.db`.
4. Database: there are no migrations. The `compiled_rule` table is created at startup if it doesn't exist. The service still runs if the database is unreachable, keeping compiled rules in memory only.
5. Start the server (it must be 1 worker):
   ```bash
   uvicorn app.main:app --env-file .env --port 8000 --workers 1
   ```
   With uv instead: `uv sync`, then `uv run --env-file .env uvicorn app.main:app --port 8000 --workers 1`.

## Running Tests
```bash
pip install pytest
python -m pytest -q             # or: uv run pytest -q
```
The tests need no API keys: they use pre-compiled rules or a fake LLM. Test names cite the rule or decision they check, for example `test_R35_hold_capacity_per_dhaka_hour` and `test_D28_next_event_waits_for_slow_compile`. `tests/test_night0.py` replays the public Night 0 and compares every field.

To play nights against a running server (local or deployed):
```bash
python tools/replay_night0.py <BASE_URL>
python tools/replay.py --base-url <BASE_URL> tests/nights/*.json
```

## Design Decisions
All ambiguities and choices are logged in [docs/decisions.md](docs/decisions.md):
- **Several matching rules (D1):** the most severe decision wins (DECLINE > HOLD > APPROVE); `matched_rules` lists every match in evaluation order.
- **State and concurrency (D3, D4):** all night state is in memory in one process, so there is exactly 1 uvicorn worker. Each session has one drain task that processes events strictly in `seq` order; early events wait in a buffer, and a missing `seq` is given up after `gap_timeout_ms`.
- **Duplicates (D5, D8, D9):** a repeated `seq` with the same payload (ignoring `received_at`) gets the stored response; a different payload gets 409 `PAYLOAD_MISMATCH`. 400 responses are never stored and don't take the `seq`'s turn.
- **Error format:** every error is `{"error":"<CODE>"}`. The app reads the raw request body itself, so FastAPI never sends its own 422 validation error; a catch-all handler returns 400 `MALFORMED_JSON` instead of a 500.
- **Strict types:** JSON types are checked exactly (`true` is not a number, `"5"` is not `5`). In the rule engine, a leaf on a missing, null or wrongly typed fact is false, also for `neq` and `not_in`.
- **Hold capacity (D13):** counted per Dhaka clock hour of the event's `ts`.
- **Rule compiling (D25–D29):** SESSION_START and RULES_UPDATE are ACKed at once and compiled in the background; the night's next event waits up to 7 s for the compile. Providers are asked in parallel and their answers are compared rule by rule. A rule that fails to compile is dropped, and the rest still apply. Compiled rules are cached in memory and stored in Postgres by the sha256 of the rule text (primary key), so a restart doesn't recompile. Several API keys per provider are used in turn, and a rate-limited key is skipped.
- **Database:** one table, `compiled_rule`. The engine never depends on it, and `/health` never touches it.

## Credits: Libraries
| Library | Purpose |
|---|---|
| fastapi 0.166.0 | HTTP routes and responses |
| uvicorn[standard] 0.56.0 | ASGI server (1 worker) |
| openai 3.66.0 | Client for the Gemini and Groq OpenAI-compatible chat APIs (rule compiler) |
| sqlalchemy 2.1.10 | Database access for the compiled-rule store |
| psycopg[binary] 3.3.10 | PostgreSQL driver |
| pytest (dev) | Test runner |
| httpx (installed with openai) | In-process HTTP client in the tests and replay tools |

## AI Tools Used
- **Claude** (claude.ai): planning, spec analysis, edge-case review.
- **Claude Code**: code generation, tests, refactoring, README drafting.
- **Google Gemini** (`gemini-3.6-flash`) and **Groq** (`openai/gpt-oss-120b`): the runtime rule compiler. They turn the desk's English rules into JSON rules, which the code validates before use. They never see event data and never make a decision.

All code was reviewed, and every team member can explain every line.

## Team
- <Rifat Ahsan Rif> — <Leader>
- <Samiya Akther> — <Member>
- <Shaheer Imam> — <Member>
- <Zamilur Rahman> — <Member>
