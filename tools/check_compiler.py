"""Live check of the Groq compiler on Night 0's three texts: correctness + time.

    uv run --env-file .env python tools/check_compiler.py
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import compiler  # noqa: E402
from tests.test_night0 import ATO02, ATO03, NIGHT0  # noqa: E402


async def main():
    night = json.loads(NIGHT0.read_text(encoding="utf-8"))
    cases = []
    for d in night["deliveries"]:
        ev = d["event"]
        rs = ev.get("rules") or ev.get("config", {}).get("rules")
        if rs:
            cases.append(rs)
    ok = True
    for rs in cases:
        t0 = time.monotonic()
        out = await compiler.compile_ruleset(rs)
        took = time.monotonic() - t0
        print(f"ruleset {rs['version']}: {len(out['rules'])}/{len(rs['rules'])} compiled in {took:.2f}s")
        for r in out["rules"]:
            want = ATO02 if r["id"] == "R-ATO-02" else ATO03
            got = {k: r[k] for k in ("when", "then", "stop")}
            same = got == want
            ok &= same
            print(f"  {r['id']}: {'OK' if same else 'DIFFERENT'}")
            if not same:
                print("   got ", json.dumps(got))
                print("   want", json.dumps(want))
        compiler.CACHE.clear()  # time every ruleset as a cold compile
    sys.exit(0 if ok else 1)


asyncio.run(main())
