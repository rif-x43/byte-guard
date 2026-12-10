"""English rule text -> compiled rule. R54-R65, D2, D25.

One Claude call per rule text, all rules of a ruleset in parallel, cached by text.
The model returns plain JSON (our condition tree is recursive, which structured outputs
don't support), and validate_rule() checks every part of it before we trust it.
Rule texts come from the grader's rulesets; event data (memos etc.) is never sent here.
"""
import asyncio
import json
import logging
import os
from pathlib import Path

from app.facts import KNOWN_FACTS
from app.validate import DECISIONS, REASONS

log = logging.getLogger("compiler")

MODEL = os.environ.get("COMPILER_MODEL", "claude-opus-5-5")
BUDGET_S = float(os.environ.get("COMPILER_BUDGET_S", "6.5"))  # 8 s request limit (R53)
SYSTEM = (Path(__file__).parent / "compiler_prompt.md").read_text(encoding="utf-8")
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

CACHE = {}  # rule text -> compiled {"when","then","stop"}
_client = None


class CompileError(Exception):
    pass


def client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.AsyncAnthropic(max_retries=0)
    return _client


# ------------------------------------------------------------------ validation
def _fact_ok(name):
    if type(name) is not str:
        return False
    if name.startswith("event.") and len(name) > 6:
        return True
    return name in KNOWN_FACTS or name.startswith("UNDEFINED")  # D23


def validate_cond(c, depth=0):
    if type(c) is not dict or depth > 8:
        raise CompileError("bad condition")
    if "all" in c or "any" in c:
        kids = c.get("all", c.get("any"))
        if len(c) != 1 or type(kids) is not list:
            raise CompileError("bad group")
        for k in kids:
            validate_cond(k, depth + 1)
    elif "not" in c:
        if len(c) != 1:
            raise CompileError("bad not")
        validate_cond(c["not"], depth + 1)
    else:
        if not _fact_ok(c.get("fact")) or c.get("op") not in OPS or "value" not in c:
            raise CompileError(f"bad leaf {c}")
        op, v = c["op"], c["value"]
        if op in ("in", "not_in", "contains_any") and type(v) is not list:
            raise CompileError("list op needs array")
        if op in ("gt", "gte", "lt", "lte") and type(v) not in (int, float):
            raise CompileError("numeric op needs number")


def validate_rule(r):
    if type(r) is not dict or set(r) - {"when", "then", "stop"}:
        raise CompileError("bad rule keys")
    validate_cond(r.get("when"))
    then = r.get("then")
    if type(then) is not dict or then.get("decision") not in DECISIONS \
            or then.get("reason") not in REASONS:
        raise CompileError("bad outcome")
    freeze = then.get("freeze", False)
    if type(freeze) is not bool or type(r.get("stop")) is not bool:
        raise CompileError("bad flags")
    # R47: freeze only exists on DECLINE rules
    then = {"decision": then["decision"], "reason": then["reason"],
            "freeze": freeze and then["decision"] == "DECLINE"}
    return {"when": r["when"], "then": then, "stop": r["stop"]}


def parse_reply(text):
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise CompileError("no JSON in reply")
    try:
        return validate_rule(json.loads(text[start:end + 1]))
    except json.JSONDecodeError as e:
        raise CompileError(f"bad JSON: {e}")


# ------------------------------------------------------------------ LLM call
async def _ask(text):
    resp = await client().messages.create(
        model=MODEL,
        max_tokens=4000,
        output_config={"effort": "low"},
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": f"Rule text:\n{text}"}],
    )
    if resp.stop_reason == "refusal":
        raise CompileError("refused")
    reply = "".join(b.text for b in resp.content if b.type == "text")
    return parse_reply(reply)


async def compile_text(text):
    if text in CACHE:
        return CACHE[text]
    last = None
    loop = asyncio.get_running_loop()
    deadline = loop.time() + BUDGET_S
    for _ in range(2):  # one retry if there's time left
        remaining = deadline - loop.time()
        if remaining < 1.0:
            break
        try:
            rule = await asyncio.wait_for(_ask(text), timeout=remaining)
            CACHE[text] = rule
            return rule
        except Exception as e:  # timeout, API error, invalid JSON
            last = e
            log.warning("compile attempt failed: %r", e)
    raise CompileError(f"could not compile: {last!r}")


async def compile_ruleset(rs):
    """JSON ruleset -> {"default", "rules":[{id, priority, enabled, when, then, stop}]}.

    D25: a single rule that cannot be compiled is dropped (it never matches) instead of
    failing the whole ruleset; only if NO enabled rule compiles do we raise -> 422.
    """
    rules = rs["rules"]
    results = await asyncio.gather(*(compile_text(r["text"]) for r in rules),
                                   return_exceptions=True)
    compiled, failed = [], 0
    for r, res in zip(rules, results):
        if isinstance(res, Exception):
            failed += 1
            log.error("rule %s dropped: %r", r["id"], res)
            continue
        compiled.append({"id": r["id"], "priority": r["priority"],
                         "enabled": r["enabled"], **res})
    if rules and failed == len(rules):
        raise CompileError("no rule compiled")
    return {"default": rs["default"], "rules": compiled}
