"""Postgres store for compiled rules (D26). Night state stays in memory (D3).

The only table is compiled_rule: sha256(rule text) -> compiled JSON. It lets a restarted
service reuse every rule it has already compiled instead of calling Groq again.
Nothing here is on the request path: loading happens at startup, saving in a worker thread,
and /health never touches the database. DATABASE_URL comes from the environment only;
without it the service runs with the in-memory cache alone.
"""
import hashlib
import logging
import os

from sqlalchemy import (JSON, Column, DateTime, MetaData, String, Table, Text, create_engine,
                        func, insert, select)

log = logging.getLogger("db")

metadata = MetaData()

compiled_rule = Table(
    "compiled_rule", metadata,
    Column("text_hash", String(64), primary_key=True),  # sha256 hex of the rule text
    Column("text", Text, nullable=False),
    Column("compiled", JSON, nullable=False),            # {"when", "then", "stop"}
    Column("model", String, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
)

engine = None


def text_hash(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_url(url):
    """Railway gives postgres:// or postgresql://; we use the psycopg 3 driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url  # e.g. sqlite:///local.db for local runs


def init_db():
    """Connect and create tables if missing (idempotent). Never raises: a DB problem must
    not stop the service from answering /decide or /health."""
    global engine
    url = os.environ.get("DATABASE_URL")
    if not url:
        log.warning("DATABASE_URL not set: running without a database")
        return
    try:
        engine = create_engine(normalize_url(url), pool_pre_ping=True)
        metadata.create_all(engine)  # CREATE TABLE IF NOT EXISTS
        log.info("database ready")
    except Exception as e:
        engine = None
        log.error("database init failed (service continues without it): %r", e)


def load_compiled():
    """-> {rule text: compiled rule}. Empty if there is no database."""
    if engine is None:
        return {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(select(compiled_rule.c.text, compiled_rule.c.compiled))
            return {text: compiled for text, compiled in rows}
    except Exception as e:
        log.error("loading compiled rules failed: %r", e)
        return {}


def save_compiled(by_text, model):
    """Store newly compiled rules; rows that already exist are skipped. Never raises."""
    if engine is None:
        return
    for text, compiled in by_text.items():
        try:
            with engine.begin() as conn:
                h = text_hash(text)
                exists = conn.execute(select(compiled_rule.c.text_hash)
                                      .where(compiled_rule.c.text_hash == h)).first()
                if not exists:
                    conn.execute(insert(compiled_rule).values(
                        text_hash=h, text=text, compiled=compiled, model=model))
        except Exception as e:  # e.g. two workers racing on the same row
            log.warning("saving compiled rule failed: %r", e)
