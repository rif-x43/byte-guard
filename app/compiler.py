"""English rule text -> compiled rule. R54-R65, D2, D25, D26, D27.

WHEN this runs: only while handling a SESSION_START or RULES_UPDATE request (the rules arrive
inside those events, in English, and differ per night). Money events and every other event
only READ the compiled ruleset already stored on the night (pipeline.py): no LLM call there.

Lookup order for each rule text:
  1. CACHE (in memory), which is filled at startup from Postgres (db.load_compiled)
  2. otherwise ONE LLM call for all uncached rules of the ruleset, trying the providers in
     order (Groq -> Gemini -> DeepSeek, D27) until one gives a usable reply; every rule is
     checked by validate_rule(), then stored in CACHE + Postgres.
If every provider fails, or a rule's JSON is invalid, that rule is dropped (D25); if no rule of
the ruleset compiles -> CompileError -> the request answers 422 {"error":"COMPILATION_FAILED"}.
Rule texts come from the grader's rulesets; event data (memos etc.) is never sent to a model.
"""
import asyncio
import json
import logging
import os
from pathlib import Path

from app import db
from app.facts import KNOWN_FACTS
from app.validate import DECISIONS, REASONS

log = logging.getLogger("compiler")

# All three speak the OpenAI chat API, so one SDK serves them. A provider is used only if its
# key is set. Order: COMPILER_PROVIDERS (default groq,gemini,deepseek), fastest first.
PROVIDERS = {
    "groq": {"base_url": "https://api.groq.com/openai/v1", "key": "GROQ_API_KEY",
             "model_env": "GROQ_MODEL", "model": "openai/gpt-oss-120b",
             "extra": {"reasoning_effort": "low", "response_format": {"type": "json_object"}}},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "key": "GEMINI_API_KEY", "model_env": "GEMINI_MODEL", "model": "gemini-3.6-flash",
               "extra": {"reasoning_effort": "low"}},  # JSON mode not documented here
    "deepseek": {"base_url": "https://api.deepseek.com", "key": "DEEPSEEK_API_KEY",
                 "model_env": "DEEPSEEK_MODEL", "model": "deepseek-flash",
                 "extra": {"response_format": {"type": "json_object"}}},
}
ORDER = [p.strip() for p in os.environ.get("COMPILER_PROVIDERS", "groq,gemini,deepseek").split(",")
         if p.strip() in PROVIDERS]

# The grader gives each request 8 s, compile included (RL 1.8). All provider attempts together
# must fit in this budget; a provider that isn't the last one gets at most FIRST_TRY_S of it.
BUDGET_S = float(os.environ.get("COMPILER_BUDGET_S", "6.5"))
FIRST_TRY_S = float(os.environ.get("COMPILER_FIRST_TRY_S", "4.5"))
INSTRUCTIONS = (Path(__file__).parent / "compiler_prompt.md").read_text(encoding="utf-8")
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

CACHE = {}  # rule text -> compiled {"when","then","stop"}
_clients = {}


class CompileError(Exception):
    pass


def available():
    """Providers in order whose API key is set."""
    return [p for p in ORDER if os.environ.get(PROVIDERS[p]["key"])]


def client(name):
    if name not in _clients:
        from openai import AsyncOpenAI
        cfg = PROVIDERS[name]
        _clients[name] = AsyncOpenAI(base_url=cfg["base_url"], api_key=os.environ[cfg["key"]],
                                     max_retries=0, timeout=20.0)
    return _clients[name]


def preload(compiled_by_text):
    """Startup: fill the cache from Postgres. In-memory entries win."""
    for text, rule in compiled_by_text.items():
        try:
            CACHE.setdefault(text, validate_rule(rule))
        except CompileError:
            pass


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


# ------------------------------------------------------------------ LLM call
def _prompt(texts):
    numbered = "\n".join(f'RULE "{i}":\n{t}\n' for i, t in enumerate(texts))
    return (f"{INSTRUCTIONS}\n\n# Task\nTranslate EACH rule below independently, following the "
            "instructions above. Reply with ONE JSON object and nothing else, of the form\n"
            '{"rules": {"0": <rule JSON>, "1": <rule JSON>, ...}}\n'
            "where each <rule JSON> has exactly the keys when, then, stop.\n\n" + numbered)


def _parse_batch(reply, n):
    """-> list of compiled rule or CompileError, one per text. Raises if the reply is unusable."""
    start, end = reply.find("{"), reply.rfind("}")
    try:
        data = json.loads(reply[start:end + 1])["rules"]
    except Exception as e:
        raise CompileError(f"bad JSON reply: {e!r}")
    out = []
    for i in range(n):
        try:
            out.append(validate_rule(data.get(str(i)) if type(data) is dict else data[i]))
        except Exception as e:
            out.append(CompileError(f"rule {i}: {e!r}"))
    if all(isinstance(r, Exception) for r in out):
        raise CompileError("no rule in the reply was valid")
    return out


async def _ask(name, texts, timeout):
    cfg = PROVIDERS[name]
    model = os.environ.get(cfg["model_env"]) or cfg["model"]
    resp = await client(name).with_options(timeout=timeout).chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": _prompt(texts)}],
        temperature=0,
        max_completion_tokens=8000,
        **cfg["extra"],
    )
    reply = (resp.choices[0].message.content or "").strip()
    if not reply:  # DeepSeek can return blank content when its JSON failed
        raise CompileError("empty reply")
    return _parse_batch(reply, len(texts)), f"{name}/{model}"


async def _call_llm(texts, deadline):
    """Try each provider in order until one returns a usable reply (D27).
    A 429, 5xx, timeout, network error or bad JSON moves on to the next provider at once.
    -> (list of compiled rule or CompileError per text, "provider/model")."""
    loop = asyncio.get_running_loop()
    names = available()
    if not names:
        raise CompileError("no compiler API key set (GROQ/GEMINI/DEEPSEEK_API_KEY)")
    errors = []
    for i, name in enumerate(names):
        remaining = deadline - loop.time()
        if remaining < 1.0:
            break
        timeout = remaining if i == len(names) - 1 else min(remaining, FIRST_TRY_S)
        try:
            return await asyncio.wait_for(_ask(name, texts, timeout), timeout=timeout)
        except Exception as e:
            errors.append(f"{name}: {e!r}")
            log.warning("compiler provider %s failed: %r", name, e)
    raise CompileError("all providers failed: " + "; ".join(errors))


async def compile_texts(texts):
    """-> {text: compiled rule or CompileError}."""
    result = {t: CACHE[t] for t in texts if t in CACHE}
    todo = [t for t in dict.fromkeys(texts) if t not in CACHE]
    if todo:
        deadline = asyncio.get_running_loop().time() + BUDGET_S
        used = None
        try:
            parsed, used = await _call_llm(todo, deadline)
        except CompileError as e:
            log.error("compile failed: %r", e)
            parsed = [e] * len(todo)
        fresh = {}
        for t, r in zip(todo, parsed):
            result[t] = r
            if not isinstance(r, Exception):
                CACHE[t] = r
                fresh[t] = r
        if fresh:  # persist without delaying the response
            asyncio.get_running_loop().run_in_executor(None, db.save_compiled, fresh, used)
    return result


async def compile_ruleset(rs):
    """JSON ruleset -> {"default", "rules":[{id, priority, enabled, when, then, stop}]}.

    D25: a rule that cannot be compiled is dropped (never matches) instead of failing the
    whole ruleset; only if NO rule compiles do we raise -> 422 COMPILATION_FAILED.
    """
    rules = rs["rules"]
    done = await compile_texts([r["text"] for r in rules])
    compiled = []
    for r in rules:
        res = done[r["text"]]
        if isinstance(res, Exception):
            log.error("rule %s dropped: %r", r["id"], res)
            continue
        compiled.append({"id": r["id"], "priority": r["priority"],
                         "enabled": r["enabled"], **res})
    if rules and not compiled:
        raise CompileError("no rule compiled")
    return {"default": rs["default"], "rules": compiled}
