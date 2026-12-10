"""Evaluate compiled rules. Strict types, never raises. R41-R53, D1.

Compiled rule: {"id", "priority", "enabled", "when": condition,
                "then": {"decision", "reason", "freeze"}, "stop": bool}
Ruleset: {"default": {"decision", "reason"}, "rules": [compiled rule, ...]}
"""
import unicodedata

from app.facts import MISSING, get_fact

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def _jtype(v):
    if type(v) is bool:
        return "bool"
    if type(v) in (int, float):
        return "num"
    if type(v) is str:
        return "str"
    if type(v) is list:
        return "arr"
    if type(v) is dict:
        return "obj"
    return "null"


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(op, fact, value):
    if op == "is_missing":
        return fact is MISSING or fact is None
    if fact is MISSING or fact is None:  # R50: false for every other op, even neq/not_in
        return False
    ft = _jtype(fact)
    if op in ("eq", "neq"):
        if ft != _jtype(value) or ft in ("arr", "obj"):
            return False
        return (fact == value) if op == "eq" else (fact != value)
    if op in ("gt", "gte", "lt", "lte"):
        if ft != "num" or _jtype(value) != "num":
            return False
        return {"gt": fact > value, "gte": fact >= value,
                "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if type(value) is not list or ft in ("arr", "obj"):
            return False
        hit = any(_jtype(e) == ft and e == fact for e in value)  # R51
        return hit if op == "in" else not hit
    if op == "contains_any":
        if ft != "str" or type(value) is not list:
            return False
        f = _norm(fact)
        return any(type(e) is str and _norm(e) in f for e in value)
    return False


def eval_cond(c, get):
    """get(name) -> fact value or MISSING."""
    if "all" in c:
        return all(eval_cond(x, get) for x in c["all"])  # empty -> True
    if "any" in c:
        return any(eval_cond(x, get) for x in c["any"])  # empty -> False
    if "not" in c:
        return not eval_cond(c["not"], get)
    return eval_leaf(c.get("op"), get(c.get("fact", "")), c.get("value"))


def facts_read(c, out):
    """Collect fact names a condition reads, in order of appearance."""
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any", [])):
            facts_read(x, out)
    elif "not" in c:
        facts_read(c["not"], out)
    else:
        name = c.get("fact")
        if type(name) is str and name not in out:
            out.append(name)
    return out


def ordered(rules):
    """R42-R43: enabled only; priority ascending, ties by id in code-point order."""
    return sorted((r for r in rules if r["enabled"]), key=lambda r: (r["priority"], r["id"]))


def combine(matched, default):
    """D1 (OPEN, default): most severe decision wins; all matched ids in order;
    reasons in order, de-duplicated. Returns (decision, reasons, freeze)."""
    if not matched:
        return default["decision"], [default["reason"]], False  # R45
    decision = max((r["then"]["decision"] for r in matched), key=SEVERITY.get)
    reasons = []
    for r in matched:
        if r["then"]["reason"] not in reasons:
            reasons.append(r["then"]["reason"])
    # R33 step 6: ANY matched DECLINE rule with freeze
    freeze = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return decision, reasons, freeze


def run(ruleset, ev, history, ctx):
    """Returns (decision, reason_codes, matched_ids, freeze, facts_dict)."""
    cache = {}

    def get(name):
        if name not in cache:
            cache[name] = get_fact(name, ev, history, ctx)
        return cache[name]

    rules = ordered(ruleset["rules"])
    matched = []
    for r in rules:
        if eval_cond(r["when"], get):
            matched.append(r)
            if r["stop"]:  # R44
                break
    decision, reasons, freeze = combine(matched, ruleset["default"])

    # R72/D16: every non-event fact read by ANY enabled rule, null when missing
    facts = {}
    for r in rules:
        for name in facts_read(r["when"], []):
            if not name.startswith("event.") and name not in facts:
                v = get(name)
                facts[name] = None if v is MISSING else v
    return decision, reasons, [r["id"] for r in matched], freeze, facts
