"""Compiler wiring (D2, D25, D26, D27): providers are faked; nothing here calls the network."""
import asyncio
import json
import uuid

import pytest

from app import compiler, db
from tests.test_core import cashout, client, new_sid, start_event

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


def test_D28_providers_down_still_ack_then_default(monkeypatch):
    """RL 1.8: the expected answer is always ACK; with no rules every event gets the default."""
    calls = fake_providers(monkeypatch, {})

    async def go():
        async with await client() as c:
            sid = new_sid()
            r = await c.post("/decide", json=start_event(sid, [f"new text {uuid.uuid4()}"]))
            assert (r.status_code, r.json()["decision"]) == (200, "ACK")
            r = await c.post("/decide", json=cashout(sid, 2, 10))
            assert (r.json()["decision"], r.json()["matched_rules"]) == ("APPROVE", [])
    asyncio.run(go())
    assert sorted(calls) == ["deepseek", "gemini", "groq"]  # all asked, in parallel


def test_D28_next_event_waits_for_slow_compile(monkeypatch):
    async def slow(name, texts, timeout):
        await asyncio.sleep(1.0)
        return [RULE for _ in texts], name
    monkeypatch.setattr(compiler, "_ask", slow)

    async def go():
        async with await client() as c:
            sid = new_sid()
            r = await c.post("/decide", json=start_event(sid, [f"slow {uuid.uuid4()}"]))
            assert r.json()["decision"] == "ACK"  # answered before the compile finished
            r = await c.post("/decide", json=cashout(sid, 2, 10))
            assert r.json()["decision"] == "HOLD"  # the rule was in force
    asyncio.run(go())


def test_D27_one_working_provider_is_enough(monkeypatch):
    calls = fake_providers(monkeypatch, {"groq": compiler.CompileError("429"),
                                         "gemini": "not json at all", "deepseek": "ok"})
    text = f"fallback {uuid.uuid4()}"
    got = asyncio.run(compiler.compile_texts([text]))[text]
    assert got["then"]["decision"] == "HOLD" and sorted(calls) == ["deepseek", "gemini", "groq"]


def test_D27_vote_prefers_majority_then_defined_facts():
    a = {"when": {"fact": "f.out_count_10m", "op": "gte", "value": 1},
         "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": False}
    b = dict(a, when={"fact": "UNDEFINED:out_count_10m", "op": "gte", "value": 1})
    assert compiler._vote([[b], [a]], 1) == [a]          # tie -> the one without UNDEFINED
    assert compiler._vote([[b], [b], [a]], 1) == [b]     # majority wins
    assert compiler._vote([[compiler.CompileError("x")], [a]], 1) == [a]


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


def test_D29_keys_split_and_rotate_past_rate_limit(monkeypatch):
    """Several comma-separated keys in one env var: split them, skip a 429 key (D29)."""
    import httpx
    from types import SimpleNamespace
    from openai import RateLimitError
    monkeypatch.setenv("GROQ_API_KEY", "k1, k2\nk3")
    assert compiler.keys("groq") == ["k1", "k2", "k3"]
    compiler._next_key.clear()
    used = []

    class Fake:
        def __init__(self, key):
            self.key = key
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def with_options(self, **kw):
            return self

        async def create(self, **kw):
            used.append(self.key)
            if self.key == "k1":
                resp = httpx.Response(429, request=httpx.Request("POST", "http://x"))
                raise RateLimitError("slow down", response=resp, body=None)
            msg = SimpleNamespace(content='{"rules": {"0": {"outcome": "APPROVE"}}}')
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(compiler, "client", lambda name, key: Fake(key))
    monkeypatch.setattr(compiler, "_parse_batch", lambda reply, n: ["ok"])
    out, who = asyncio.run(compiler._ask("groq", ["x"], 5.0))
    assert out == ["ok"] and used == ["k1", "k2"]
    out, who = asyncio.run(compiler._ask("groq", ["x"], 5.0))
    assert used[-1] == "k3"  # round-robin continues
