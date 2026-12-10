"""Shared helper: replay a night file (Night 0 format) against the in-process app."""
import asyncio
import json
import uuid

import httpx

from app.main import app


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


async def replay(night, base_url=None):
    """Returns list of (seq, expected_status, expected_body, got_status, got_body)."""
    sid = f"T-{uuid.uuid4().hex[:8]}"
    transport = None if base_url else httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=base_url or "http://t",
                                 timeout=10) as c:
        results = []
        deliveries = night["deliveries"]
        waves = iter(night.get("waves", []))
        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d["wave"] == "ooo":  # a group of consecutive ooo deliveries, sent concurrently
                group = []
                while i < len(deliveries) and deliveries[i]["wave"] == "ooo":
                    group.append(deliveries[i])
                    i += 1
                next(waves, None)

                async def send(k, dd):
                    await asyncio.sleep(0.05 * k)  # stagger, in file order
                    ev = dict(dd["event"], session_id=sid)
                    r = await c.post("/decide", json=ev)
                    return dd, r
                for dd, r in await asyncio.gather(*(send(k, dd) for k, dd in enumerate(group))):
                    results.append((dd["event"]["seq"], dd["status"], dd["body"],
                                    r.status_code, r.json()))
                continue
            ev = dict(d["event"], session_id=sid)
            r = await c.post("/decide", json=ev)
            results.append((d["event"]["seq"], d["status"], d["body"], r.status_code, r.json()))
            i += 1
        return results


def diff(results):
    """Field-by-field compare like the grader (explanation ignored, facts per key)."""
    problems = []
    for seq, es, eb, gs, gb in results:
        if es != gs:
            problems.append(f"seq {seq}: status {gs} != {es} ({gb})")
            continue
        for k, v in eb.items():
            if k == "explanation":
                continue
            if k == "facts":
                for fk, fv in v.items():
                    got = (gb.get("facts") or {}).get(fk, "<absent>")
                    if got != fv or type(got) is not type(fv):
                        problems.append(f"seq {seq}: facts[{fk}] {got!r} != {fv!r}")
            elif gb.get(k) != v:
                problems.append(f"seq {seq}: {k} {gb.get(k)!r} != {v!r}")
    return problems
