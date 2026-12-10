"""Optional Postgres connection (Railway). Night state stays in memory (D3); the decision
engine never reads or writes the database, and /health never touches it.

DATABASE_URL comes from the environment only. Without it, the app runs fine with no DB.
"""
import logging
import os

from sqlalchemy import JSON, Column, DateTime, Integer, MetaData, String, Table, create_engine, func

log = logging.getLogger("db")

metadata = MetaData()

# Audit table for later analysis of graded nights. Created at startup; nothing writes to it yet.
decision_log = Table(
    "decision_log", metadata,
    Column("id", Integer, primary_key=True),
    Column("session_id", String, nullable=False, index=True),
    Column("seq", Integer, nullable=False),
    Column("status", Integer, nullable=False),
    Column("body", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
)

engine = None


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
