# byte-guard
AI Hackathon Prelims, RUET CSE FEST 2K27: **Night Watch**, a real-time fraud rule engine API.

`GET /health` → `{"status":"ok"}` · `POST /decide` → one event in, one decision out (< 8 s).
Full spec and design decisions: [docs/](docs/README.md).

## Stack
- Python 3.12, FastAPI, uvicorn (**one worker**: all night state is in memory, see docs D3)
- Rule compiler: **Groq** API (OpenAI-compatible, `openai` Python SDK) with model **`openai/gpt-oss-120b`**, validated against the keyword table; compiled rules cached in memory and stored in Postgres by sha256 of the rule text
- Postgres (Railway) via SQLAlchemy + psycopg 3: stores compiled rules only (reloaded at startup); night state stays in memory, and the engine never depends on the DB

## Setup (local)
```bash
uv sync                       # or: pip install -r requirements.txt
cp .env.example .env          # fill in GROQ_API_KEY; DATABASE_URL=sqlite:///local.db works locally
uv run --env-file .env uvicorn app.main:app --port 8000 --workers 1
uv run pytest -q              # Night 0 + core + feature tests
```

## Deployment
- **Host:** Railway, Hobby plan, region **Singapore** (`asia-southeast1-eqsg3a`), **Serverless (app sleeping) OFF**, exactly **1 replica**.
- **Database:** Railway Postgres service in the same project and region. The app reads `DATABASE_URL` (`postgres://` / `postgresql://` are normalized to `postgresql+psycopg://`) and creates its tables at startup if they don't exist. If the database is down, the service keeps serving: `/health` never touches it.
- **Build:** the `Dockerfile` (Railway always uses it when present), configured in `railway.json`.
- **Start command:** `/bin/sh -c "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --timeout-keep-alive 75"`.
  It must be **1 worker**, never 2: a night's events must all reach the same process.
- **Health check:** `/health`, timeout 60 s. Restart policy: `ON_FAILURE`, max 10 retries.
- **Environment variables:** `GROQ_API_KEY` (secret), `COMPILER_MODEL` (`openai/gpt-oss-120b`), `DATABASE_URL` (reference `${{Postgres.DATABASE_URL}}`), `PORT` (set by Railway). See `.env.example`.
- **Release:** deployed from the **`release`** branch only. **Frozen after submission**: auto-deploy off and the repo disconnected; no pushes to `release`, no variable edits, no redeploys until evaluation is over.

## Credits
Team byte-guard: rif-x43 (lead), Shaheerimam, Zami161. RUET CSE Fest 2K27 · Byte City AI Hackathon.

## Libraries
FastAPI, uvicorn, SQLAlchemy, psycopg 3, the `openai` Python SDK (pointed at Groq), pytest, httpx.

## AI tools
- **Claude Code** with **Claude** (Anthropic): our pair programmer for the spec breakdown, the code and the tests.
- **Groq** running **`openai/gpt-oss-120b`**: compiles the risk desk's English rules into exact JSON rules when a SESSION_START or RULES_UPDATE arrives. Its output is checked against the keyword table before use.

Every line was reviewed by the team.
