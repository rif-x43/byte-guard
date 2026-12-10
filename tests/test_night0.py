"""Night 0 (P-03) end to end. The compile cache is preloaded with the compiled rules that
Rule Language 1.7 publishes for these exact texts, so this tests everything but the LLM."""
import asyncio
from pathlib import Path

from app import compiler
from tests.night_runner import diff, load, replay

NIGHT0 = Path(__file__).parent.parent / "docs/public-tests/Night_Watch_Night_0.json"

ATO02 = {"when": {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True}
ATO03 = {"when": {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}


def preload(night):
    for d in night["deliveries"]:
        ev = d["event"]
        rs = ev.get("rules") or ev.get("config", {}).get("rules")
        if rs:
            for r in rs["rules"]:
                compiler.CACHE[r["text"]] = ATO02 if r["id"] == "R-ATO-02" else ATO03


def test_night0_all_deliveries_match():
    night = load(NIGHT0)
    preload(night)
    problems = diff(asyncio.run(replay(night)))
    assert problems == [], "\n".join(problems)
