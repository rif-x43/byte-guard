"""Replay Night 0 against a running server (live compiler), grader-style diff.

    uv run python tools/replay_night0.py http://localhost:8000
"""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from tests.night_runner import diff, load, replay  # noqa: E402

NIGHT0 = Path(__file__).parent.parent / "docs/public-tests/Night_Watch_Night_0.json"
base = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
t0 = time.monotonic()
problems = diff(asyncio.run(replay(load(NIGHT0), base_url=base)))
print(f"{base}: {'ALL MATCH' if not problems else 'MISMATCHES'} in {time.monotonic() - t0:.1f}s")
for p in problems:
    print("  ", p)
sys.exit(1 if problems else 0)
