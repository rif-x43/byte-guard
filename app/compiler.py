"""English rule text -> compiled rule. R54-R65, D2, D25, D26, D27.

WHEN this runs: only for a SESSION_START or RULES_UPDATE (the rules arrive inside those events,
in English, and differ per night), in the background after their ACK (D28). Money events only
READ the compiled ruleset stored on the night (pipeline.py): no LLM call there.

Lookup order for each rule text:
  1. CACHE (in memory), which is filled at startup from Postgres (db.load_compiled)
  2. otherwise ONE LLM call per provider for all uncached rules of the ruleset, sent to all
     providers in parallel (Groq, Gemini, DeepSeek, D27); every rule is checked by
     validate_rule(), the answers are voted per rule, then stored in CACHE + Postgres.
If every provider fails, or a rule's JSON is invalid, that rule is dropped (D25); if no rule of
the ruleset compiles -> CompileError, and the ruleset in force stays (session.py, D28).
Rule texts come from the grader's rulesets; event data (memos etc.) is never sent to a model.
"""
import asyncio
import json
import logging
import os
import re
from pathlib import Path

from app import db
from app.facts import KNOWN_FACTS
from app.validate import DECISIONS, REASONS

log = logging.getLogger("compiler")

# All three speak the OpenAI chat API, so one SDK serves them. A provider is used only if its
# key is set. COMPILER_PROVIDERS (default gemini,groq,deepseek) is the tie-break order.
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
ORDER = [p.strip() for p in os.environ.get("COMPILER_PROVIDERS", "gemini,groq,deepseek").split(",")
         if p.strip() in PROVIDERS]

# Compiles run in the background after the ACK (D28); the next event waits at most 7 s for
# them, so a compile may take longer than one request. After the first valid reply we wait
# at most SECOND_OPINION_S for a second provider to confirm it.
BUDGET_S = float(os.environ.get("COMPILER_BUDGET_S", "12"))
SECOND_OPINION_S = float(os.environ.get("COMPILER_SECOND_OPINION_S", "1.5"))
MAX_KEY_TRIES = int(os.environ.get("COMPILER_MAX_KEY_TRIES", "4"))
INSTRUCTIONS = (Path(__file__).parent / "compiler_prompt.md").read_text(encoding="utf-8")
OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

CACHE = {}  # rule text -> compiled {"when","then","stop"}
_clients = {}


class CompileError(Exception):
    pass


def keys(name):
    """All API keys of a provider. The env var may hold several, separated by commas,
    spaces or newlines; we rotate through them to spread the free-tier limits (D29)."""
    raw = os.environ.get(PROVIDERS[name]["key"], "")
    return [k for k in re.split(r"[,;\s]+", raw) if k]


def available():
    """Providers in order that have at least one API key."""
    return [p for p in ORDER if keys(p)]


_next_key = {}


def client(name, key):
    if key not in _clients:
        from openai import AsyncOpenAI
        _clients[key] = AsyncOpenAI(base_url=PROVIDERS[name]["base_url"], api_key=key,
                                    max_retries=0, timeout=20.0)
    return _clients[key]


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
    """One provider. Keys are used round-robin; a rate-limited (429) or rejected (401/403)
    key (or a 400) is skipped for the next one, up to MAX_KEY_TRIES keys, within `timeout`."""
    from openai import APIStatusError
    cfg = PROVIDERS[name]
    model = os.environ.get(cfg["model_env"]) or cfg["model"]
    ks = keys(name)
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    resp = None
    for _ in range(min(MAX_KEY_TRIES, len(ks))):
        i = _next_key.get(name, 0) % len(ks)
        _next_key[name] = i + 1
        left = end - loop.time()
        if left < 0.5:
            break
        try:
            resp = await client(name, ks[i]).with_options(timeout=left).chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": _prompt(texts)}],
                temperature=0,
                max_completion_tokens=8000,
                **cfg["extra"],
            )
            break
        except APIStatusError as e:
            # a bad Gemini key comes back as 400, so 400 also moves on to the next key
            log.warning("%s key #%d of %d: HTTP %s %s", name, i, len(ks), e.status_code,
                        str(e.message)[:200])  # provider message only, never the key
            if e.status_code not in (400, 401, 403, 429):
                raise
    if resp is None:
        raise CompileError(f"{name}: no key worked")
    reply = (resp.choices[0].message.content or "").strip()
    if not reply:  # DeepSeek can return blank content when its JSON failed
        raise CompileError("empty reply")
    return _parse_batch(reply, len(texts)), f"{name}/{model}"


def _vote(results, n):
    """Per rule, the answer most providers gave; ties -> one without UNDEFINED facts, then
    provider order. results: list of per-text lists (compiled rule or CompileError)."""
    out = []
    for i in range(n):
        answers = [r[i] for r in results if not isinstance(r[i], Exception)]
        if not answers:
            out.append(CompileError(f"rule {i}: no valid answer"))
            continue
        keys = [json.dumps(a, sort_keys=True) for a in answers]
        best = max(range(len(answers)),
                   key=lambda j: (keys.count(keys[j]), "UNDEFINED" not in keys[j], -j))
        out.append(answers[best])
    return out


async def _call_llm(texts, deadline):
    """Ask every provider that has a key IN PARALLEL (D27). Stop as soon as two of them agree
    on every rule; once one valid reply is in, wait at most SECOND_OPINION_S for another.
    Then vote per rule. -> (list of compiled rule or CompileError per text, "providers")."""
    loop = asyncio.get_running_loop()
    names = available()
    if not names:
        raise CompileError("no compiler API key set (GROQ/GEMINI/DEEPSEEK_API_KEY)")
    tasks = {asyncio.ensure_future(_ask(n, texts, max(1.0, deadline - loop.time()))): n
             for n in names}
    got, errors, first_ok_at = [], [], None
    try:
        pending = set(tasks)
        while pending:
            stop_at = deadline if first_ok_at is None else min(deadline, first_ok_at + SECOND_OPINION_S)
            wait = stop_at - loop.time()
            if wait <= 0:
                break
            done, pending = await asyncio.wait(pending, timeout=wait,
                                               return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            for t in done:
                try:
                    parsed, used = t.result()
                    got.append((parsed, used))
                    if first_ok_at is None:
                        first_ok_at = loop.time()
                except Exception as e:
                    errors.append(f"{tasks[t]}: {e!r}")
                    log.warning("compiler provider %s failed: %r", tasks[t], e)
            if len(got) >= 2:
                a = [json.dumps(x, sort_keys=True, default=repr) for x in got[0][0]]
                if any(a == [json.dumps(x, sort_keys=True, default=repr) for x in g[0]]
                       for g in got[1:]):
                    break  # two providers agree on everything
    finally:
        for t in tasks:
            t.cancel()
    if not got:
        raise CompileError("all providers failed: " + "; ".join(errors))
    return _vote([g[0] for g in got], len(texts)), "+".join(g[1] for g in got)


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
    whole ruleset; only if NO rule compiles do we raise (the ruleset in force stays, D28).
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
