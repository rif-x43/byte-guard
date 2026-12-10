"""Compiler wiring (D2, D25, D26, D27): providers are faked; nothing here calls the network."""
import asyncio
import json
import uuid

import pytest

from app import compiler, db
from tests.test_core import client, new_sid, start_event

RULE = {"when": {"fact": "event.amount", "op": "gte", "value": 5},
        "then": {"decision": "HOLD", "reason": "NONE", "freeze": True}, "stop": False}


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for k in ("GROQ_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(k, "test")


def fake_providers(monkeypatch, behaviour):
    """behaviour: provider -> "ok" | reply string | Exception. Records the call order."""
    calls = []

    async def ask(name, texts, timeout):
        calls.append(name)
        b = behaviour.get(name, compiler.CompileError("down"))
        if isinstance(b, Exception):
            raise b
        reply = json.dumps({"rules": {str(i): RULE for i in range(len(texts))}}) if b == "ok" else b
        return compiler._parse_batch(reply, len(texts)), f"{name}/fake"
    monkeypatch.setattr(compiler, "_ask", ask)
    return calls


def test_R53_all_providers_down_gives_422_not_500(monkeypatch):
    calls = fake_providers(monkeypatch, {})

    async def go():
        async with await client() as c:
            r = await c.post("/decide", json=start_event(new_sid(), [f"new text {uuid.uuid4()}"]))
            assert (r.status_code, r.json()) == (422, {"error": "COMPILATION_FAILED"})
    asyncio.run(go())
    assert calls == ["groq", "gemini", "deepseek"]


def test_D27_falls_back_to_next_provider(monkeypatch):
    calls = fake_providers(monkeypatch, {"groq": compiler.CompileError("429"),
                                         "gemini": "not json at all", "deepseek": "ok"})
    text = f"fallback {uuid.uuid4()}"
    got = asyncio.run(compiler.compile_texts([text]))[text]
    assert got["then"]["decision"] == "HOLD" and calls == ["groq", "gemini", "deepseek"]


def test_D25_one_bad_rule_is_dropped_rest_ack(monkeypatch):
    fake_providers(monkeypatch, {"groq": json.dumps(
        {"rules": {"0": RULE, "1": {"when": {"fact": "x", "op": "??"}}}})})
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
    fake_providers(monkeypatch, {"groq": "ok"})
    asyncio.run(compiler.compile_texts([text]))
    db.save_compiled({text: compiler.CACHE[text]}, "test")  # (normally async in a thread)
    db.save_compiled({text: compiler.CACHE[text]}, "test")  # idempotent
    # "restart": empty cache, every provider down -> rule must come from the store
    del compiler.CACHE[text]
    calls = fake_providers(monkeypatch, {})
    compiler.preload(db.load_compiled())
    got = asyncio.run(compiler.compile_texts([text]))[text]
    assert got["then"]["decision"] == "HOLD" and calls == []
    db.init_db()  # second startup on existing tables doesn't crash
    db.engine = None
