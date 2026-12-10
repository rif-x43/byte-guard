"""Compiler wiring (D2, D25, D26): Groq is faked; nothing here calls the network."""
import asyncio
import json
import uuid

from app import compiler, db
from tests.test_core import client, start_event, new_sid

RULE = {"when": {"fact": "event.amount", "op": "gte", "value": 5},
        "then": {"decision": "HOLD", "reason": "NONE", "freeze": True}, "stop": False}


def fake_groq(reply=None, error=None):
    async def call(texts, deadline):
        if error:
            raise compiler.CompileError(error)
        return reply if reply is not None else json.dumps(
            {"rules": {str(i): RULE for i in range(len(texts))}})
    return call


def test_R53_groq_down_gives_422_not_500(monkeypatch):
    monkeypatch.setattr(compiler, "_call_groq", fake_groq(error="groq 503"))

    async def go():
        async with await client() as c:
            r = await c.post("/decide", json=start_event(new_sid(), [f"new text {uuid.uuid4()}"]))
            assert (r.status_code, r.json()) == (422, {"error": "COMPILATION_FAILED"})
    asyncio.run(go())


def test_D25_one_bad_rule_is_dropped_rest_ack(monkeypatch):
    monkeypatch.setattr(compiler, "_call_groq", fake_groq(
        reply=json.dumps({"rules": {"0": RULE, "1": {"when": {"fact": "x", "op": "??"}}}})))
    texts = [f"good {uuid.uuid4()}", f"bad {uuid.uuid4()}"]
    rs = asyncio.run(compiler.compile_ruleset({
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": f"R{i}", "priority": i, "enabled": True, "text": t}
                  for i, t in enumerate(texts)]}))
    assert [r["id"] for r in rs["rules"]] == ["R0"]
    assert rs["rules"][0]["then"]["freeze"] is False  # R47: freeze only on DECLINE


def test_D26_store_survives_restart(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/t.db")
    db.init_db()
    text = f"stored {uuid.uuid4()}"
    monkeypatch.setattr(compiler, "_call_groq", fake_groq())
    asyncio.run(compiler.compile_texts([text]))
    db.save_compiled({text: compiler.CACHE[text]}, "test")  # (normally async in a thread)
    db.save_compiled({text: compiler.CACHE[text]}, "test")  # idempotent
    # "restart": empty cache, Groq unavailable -> rule must come from the store
    del compiler.CACHE[text]
    monkeypatch.setattr(compiler, "_call_groq", fake_groq(error="must not be called"))
    compiler.preload(db.load_compiled())
    got = asyncio.run(compiler.compile_texts([text]))[text]
    assert got["then"]["decision"] == "HOLD"
    db.init_db()  # second startup on existing tables doesn't crash
    db.engine = None
