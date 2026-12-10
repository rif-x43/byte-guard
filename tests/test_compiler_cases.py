"""Format check for the golden compiler cases in tests/compiler_cases/ (issue #2).

Each file is ONE case:
  {"id": "...", "covers": ["R..."], "text": "<the desk's English, RL 1.7>",
   "expected": {"when": <condition>, "then": {"decision", "reason", "freeze"}, "stop": bool}}
`expected` must be a valid compiled rule (same validator the service uses).
Run:  uv run pytest -q tests/test_compiler_cases.py
"""
import json
from pathlib import Path

import pytest

from app.compiler import validate_rule

CASES = sorted((Path(__file__).parent / "compiler_cases").glob("*.json"))
OUTCOME_WORDS = ("approve", "hold", "decline")
STOP_WORDS = ("don't check any further rules", "keep checking the rest")


@pytest.mark.parametrize("path", CASES, ids=[p.stem for p in CASES])
def test_case_format(path):
    case = json.loads(path.read_text(encoding="utf-8"))
    assert type(case) is dict, "one case per file, a JSON object (not a list)"
    assert set(case) >= {"id", "covers", "text", "expected"}, "needs id, covers, text, expected"
    text = case["text"]
    low = text.lower()
    assert any(w in low for w in OUTCOME_WORDS), "text must say approve/hold/decline it"
    assert any(w in low for w in STOP_WORDS), \
        "text must say \"don't check any further rules\" or \"keep checking the rest\""
    exp = case["expected"]
    assert validate_rule(exp) == {**exp, "then": {**exp["then"],
                                                  "freeze": exp["then"].get("freeze", False)}}, \
        "expected must be a compiled rule: when / then{decision,reason,freeze} / stop"
    assert exp["stop"] == ("don't check any further rules" in low), "stop must match the text"
    assert exp["then"]["freeze"] == ("freeze the account" in low), "freeze must match the text"
