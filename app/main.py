"""HTTP layer: GET /health, POST /decide. R14-R20.

We read the raw body ourselves, so FastAPI never sends its own 422 (R20).
Run with ONE worker (D3): uvicorn app.main:app --workers 1
"""
import json
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import compiler, db
from app.session import SESSIONS, Session
from app.validate import Invalid, validate_accounts, validate_envelope, validate_fields


def load_store():
    """Startup (background thread): connect to Postgres, then load every rule compiled
    before a restart into the compiler cache, so Groq is only called for new texts (D26)."""
    db.init_db()
    compiler.preload(db.load_compiled())


@asynccontextmanager
async def lifespan(app):
    # runs in the background: a slow or down Postgres never delays /health
    threading.Thread(target=load_store, daemon=True).start()
    yield


app = FastAPI(title="byte-guard Night Watch", lifespan=lifespan)


def err(status, code):
    return JSONResponse({"error": code}, status_code=status)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        ev = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return err(400, "MALFORMED_JSON")  # R14
    if type(ev) is not dict:
        return err(400, "MALFORMED_JSON")

    try:
        sid, seq, t = validate_envelope(ev)
        session = SESSIONS.get(sid)
        if session is None and t != "SESSION_START":
            raise Invalid("UNKNOWN_SESSION")  # R4
        validate_fields(ev, t)
        if session is not None and session.night is not None:
            validate_accounts(ev, t, session.night.balance)  # R18
    except Invalid as e:
        return err(400, e.code)  # R11: nothing stored, seq's turn not taken

    if session is None:  # first valid SESSION_START creates the night
        session = Session(sid, ev["config"]["gap_timeout_ms"])
        SESSIONS[sid] = session
    status, body = await session.submit(ev)
    return JSONResponse(body, status_code=status)


@app.exception_handler(Exception)
async def crash(request, exc):  # never leak a default 500 page
    return err(400, "MALFORMED_JSON")
