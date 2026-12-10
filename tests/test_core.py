"""Core behaviour tests. Rule texts are preloaded into the compile cache (no LLM)."""
import asyncio
import time
import uuid

import httpx

from app import compiler
from app.main import app

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}

# hand-compiled test rules
compiler.CACHE["HOLD_BIG"] = {"when": {"fact": "event.amount", "op": "gte", "value": 20000},
                              "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False},
                              "stop": False}
compiler.CACHE["DECLINE_FREEZE_HUGE"] = {
    "when": {"fact": "event.amount", "op": "gte", "value": 70000},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True}
compiler.CACHE["DECLINE_ALL"] = {"when": {"all": []},
                                 "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": False},
                                 "stop": False}


def ts(minute, hour=23):
    return f"2026-12-10T{hour:02d}:{minute:02d}:00+06:00"


def start_event(sid, rules, balance=100000, capacity=5, accounts=None):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0, 22),
            "received_at": ts(0, 22),
            "config": {"night_start": ts(0, 22), "night_end": ts(0, 23),
                       "hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500,
                       "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1",
                                                 "balance": balance}],
                       "rules": {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
                                 "rules": [{"id": f"R{i}", "priority": i, "enabled": True, "text": t}
                                           for i, t in enumerate(rules)]}}}


def cashout(sid, seq, amount, minute=None, hour=23):
    m = minute if minute is not None else seq % 60
    return {"session_id": sid, "seq": seq, "type": "MFS_CASHOUT", "ts": ts(m, hour),
            "received_at": ts(m, hour), "customer": CUST, "account_id": "A-1",
            "amount": amount, "agent_id": "AG-1", "geo": "Dhaka"}


def run(coro):
    return asyncio.run(coro)


async def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", timeout=10)


def new_sid():
    return f"T-{uuid.uuid4().hex[:8]}"


def test_R14_R17_validation_codes():
    async def go():
        async with await client() as c:
            sid = new_sid()
            assert (await c.post("/decide", content=b"{bad")).json() == {"error": "MALFORMED_JSON"}
            assert (await c.post("/decide", content=b"[1]")).json() == {"error": "MALFORMED_JSON"}
            r = await c.post("/decide", json=cashout(sid, 2, 10))
            assert (r.status_code, r.json()) == (400, {"error": "UNKNOWN_SESSION"})
            assert (await c.post("/decide", json=start_event(sid, []))).status_code == 200
            bad = [({"amount": "5"}, "INVALID_FIELD"), ({"amount": True}, "INVALID_FIELD"),
                   ({"amount": 0}, "INVALID_FIELD"), ({"amount": None}, "MISSING_FIELD"),
                   ({"type": "NOPE"}, "UNKNOWN_TYPE"), ({"ts": "2026-12-10 23:00"}, "INVALID_FIELD"),
                   ({"account_id": "A-404"}, "UNKNOWN_ACCOUNT")]
            for patch, code in bad:
                r = await c.post("/decide", json=dict(cashout(sid, 2, 10), **patch))
                assert (r.status_code, r.json()) == (400, {"error": code}), patch
            ev = cashout(sid, 2, 10)
            del ev["agent_id"]
            assert (await c.post("/decide", json=ev)).json() == {"error": "MISSING_FIELD"}
            # R11: the 400s did not take seq 2's turn
            r = await c.post("/decide", json=cashout(sid, 2, 10))
            assert r.json()["decision"] == "APPROVE" and r.json()["balance_after"] == 99990
    run(go())


def test_R8_R9_duplicate_and_mismatch():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, ["HOLD_BIG"]))
            first = (await c.post("/decide", json=cashout(sid, 2, 25000))).json()
            assert first["decision"] == "HOLD"
            upd = {"session_id": sid, "seq": 3, "type": "RULES_UPDATE", "ts": ts(5),
                   "received_at": ts(5), "rules": {"version": "2",
                   "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}
            await c.post("/decide", json=upd)
            again = await c.post("/decide", json=dict(cashout(sid, 2, 25000), received_at=ts(9)))
            assert again.json() == first  # R8 (D8: received_at ignored)
            r = await c.post("/decide", json=cashout(sid, 2, 26000))
            assert (r.status_code, r.json()) == (409, {"error": "PAYLOAD_MISMATCH"})
    run(go())


def test_R5_R7_gap_timeout_then_stale():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, []))
            t0 = time.monotonic()
            r = await c.post("/decide", json=cashout(sid, 3, 100))  # seq 2 is lost
            waited = time.monotonic() - t0
            assert r.status_code == 200 and 1.3 < waited < 3.0
            r = await c.post("/decide", json=cashout(sid, 2, 100))
            assert (r.status_code, r.json()) == (409, {"error": "STALE_SEQ"})
    run(go())


def test_R5_out_of_order_wave():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, [], balance=150))
            # seq 3 arrives first; seq 2 must still be processed first (takes the money)
            r3, r2 = await asyncio.gather(c.post("/decide", json=cashout(sid, 3, 100)),
                                          c.post("/decide", json=cashout(sid, 2, 100)))
            assert r2.json()["decision"] == "APPROVE"
            assert r3.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    run(go())


def test_R10_rush_of_30_withdrawals():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, [], balance=50000))
            rs = await asyncio.gather(*(c.post("/decide", json=cashout(sid, s, 5000, minute=10))
                                        for s in range(31, 1, -1)))
            decisions = [r.json()["decision"] for r in rs]
            assert decisions.count("APPROVE") == 10 and decisions.count("DECLINE") == 20
            by_seq = {31 - i: r.json() for i, r in enumerate(rs)}
            assert by_seq[11]["balance_after"] == 0 and by_seq[12]["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    run(go())


def test_R35_hold_capacity_per_dhaka_hour():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, ["HOLD_BIG"], capacity=1))
            a = (await c.post("/decide", json=cashout(sid, 2, 20000, minute=5))).json()
            b = (await c.post("/decide", json=cashout(sid, 3, 20000, minute=59))).json()
            d = (await c.post("/decide", json=cashout(sid, 4, 20000, minute=0, hour=0))).json()
            assert a["decision"] == "HOLD"
            assert (b["decision"], b["reason_codes"], b["matched_rules"]) == \
                ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R0"])
            assert d["decision"] == "HOLD"  # next clock hour
    run(go())


def test_R33_R39_freeze_then_frozen_and_credit():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, ["DECLINE_FREEZE_HUGE"]))
            r = (await c.post("/decide", json=cashout(sid, 2, 80000))).json()
            assert r["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
            r = (await c.post("/decide", json=cashout(sid, 3, 10))).json()
            assert (r["decision"], r["reason_codes"]) == ("DECLINE", ["ACCOUNT_FROZEN"])
            sal = {"session_id": sid, "seq": 4, "type": "SALARY_CREDIT", "ts": ts(30),
                   "received_at": ts(30), "customer": CUST, "account_id": "A-1",
                   "amount": 500, "source": "ACME"}
            r = (await c.post("/decide", json=sal)).json()
            assert (r["decision"], r["balance_after"]) == ("APPROVE", 100500)  # R31
    run(go())


def test_R36_verdicts_release_and_capture():
    async def go():
        async with await client() as c:
            sid = new_sid()
            await c.post("/decide", json=start_event(sid, ["HOLD_BIG"]))
            assert (await c.post("/decide", json=cashout(sid, 2, 30000))).json()["balance_after"] == 70000
            v = {"session_id": sid, "seq": 3, "type": "ANALYST_VERDICT", "ts": ts(20),
                 "received_at": ts(20), "ref_seq": 2, "verdict": "FRAUD"}
            assert (await c.post("/decide", json=v)).json()["decision"] == "ACK"
            r = (await c.post("/decide", json=cashout(sid, 4, 10))).json()
            assert r["balance_after"] == 100000 - 10  # released
            v2 = dict(v, seq=5, ts=ts(25), received_at=ts(25))  # repeated: no effect
            await c.post("/decide", json=v2)
            r = (await c.post("/decide", json=cashout(sid, 6, 10))).json()
            assert r["balance_after"] == 100000 - 20
    run(go())


def test_R50_strict_types_in_engine():
    from app.engine import eval_leaf
    from app.facts import MISSING
    assert eval_leaf("eq", True, 1) is False          # R51 bool is not number
    assert eval_leaf("neq", MISSING, "x") is False     # R50 even neq
    assert eval_leaf("not_in", None, ["x"]) is False   # R50 even not_in
    assert eval_leaf("is_missing", None, None) is True
    assert eval_leaf("in", 5, ["5"]) is False
    assert eval_leaf("contains_any", "Invest BONUS", ["bonus"]) is True
    assert eval_leaf("contains_any", "abc", [""]) is True
    assert eval_leaf("gte", "7000", 7000) is False
    assert eval_leaf("not_in", "BD", []) is True and eval_leaf("in", "BD", []) is False
