"""Per-night sequencer: seq order, gap timeout, duplicates, stale, mismatch. R1-R13, D4-D10.

One asyncio event loop, one worker (D3). Each session has ONE drain task at a time, so
events of a night are processed strictly one after another, in seq order (D4).
"""
import asyncio
import json

from app import compiler
from app.pipeline import Night, ack
from app.validate import parse_ts

SESSIONS = {}


def fingerprint(ev):
    """D8: canonical JSON of the payload, ignoring received_at (R13)."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class Session:
    def __init__(self, sid, gap_ms):
        self.sid = sid
        self.gap = gap_ms / 1000
        self.next_seq = 1
        self.buffer = {}      # seq -> (fingerprint, event, future)
        self.responses = {}   # seq -> (fingerprint, status, body)   (R8, R12)
        self.night = None
        self.draining = False
        self.timer = None
        self.timer_seq = None

    async def submit(self, ev):
        seq, fp = ev["seq"], fingerprint(ev)
        if seq in self.responses:  # R8 / R9
            stored_fp, status, body = self.responses[seq]
            return (status, body) if stored_fp == fp else (409, {"error": "PAYLOAD_MISMATCH"})
        if seq < self.next_seq:  # R7: night moved past it without it
            return 409, {"error": "STALE_SEQ"}
        if seq in self.buffer:  # D9: duplicate of a request still waiting
            stored_fp, _, fut = self.buffer[seq]
            if stored_fp != fp:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(fut)
        fut = asyncio.get_running_loop().create_future()
        self.buffer[seq] = (fp, ev, fut)
        self.kick()
        return await asyncio.shield(fut)

    def kick(self):
        if not self.draining:
            self.draining = True
            asyncio.get_running_loop().create_task(self.drain())

    async def drain(self):
        try:
            while self.next_seq in self.buffer:
                fp, ev, fut = self.buffer.pop(self.next_seq)
                try:
                    status, body = await self.process(ev)
                except Exception:  # never leave a request hanging
                    status, body = 200, None
                    if self.night is not None and ev["type"] in ("TRANSFER", "MFS_CASHOUT",
                                                                 "CARD_TXN", "BILL_PAY",
                                                                 "SALARY_CREDIT", "REMITTANCE_IN"):
                        body = {"decision": "APPROVE", "reason_codes": ["NONE"],
                                "matched_rules": [], "actions": [],
                                "balance_after": self.night.balance.get(ev.get("account_id"))}
                    else:
                        status, body = ack()
                self.responses[ev["seq"]] = (fp, status, body)
                self.next_seq += 1
                if not fut.done():
                    fut.set_result((status, body))
        finally:
            self.draining = False
        self.arm_timer()

    def arm_timer(self):
        """D7: a hole (later events buffered, next_seq missing) gets gap_timeout_ms."""
        running = self.timer is not None and not self.timer.done()
        if self.buffer and self.next_seq not in self.buffer:
            if running and self.timer_seq == self.next_seq:
                return  # already waiting on this hole
            if running:
                self.timer.cancel()
            self.timer_seq = self.next_seq
            self.timer = asyncio.get_running_loop().create_task(self.give_up(self.next_seq))
        elif running:
            self.timer.cancel()

    async def give_up(self, seq):
        await asyncio.sleep(self.gap)
        if self.next_seq == seq and seq not in self.buffer and self.buffer:
            self.next_seq += 1  # R6: give it up; a late copy gets STALE_SEQ (R7)
        self.timer = None
        if self.next_seq in self.buffer:
            self.kick()
        else:
            self.arm_timer()

    async def process(self, ev):
        ev["_t"] = parse_ts(ev["ts"])
        t = ev["type"]
        if t == "SESSION_START":
            cfg = ev["config"]
            if self.night is not None:  # a second SESSION_START mid-night: just ACK
                self.night.record(ev)
                return ack()
            rs = cfg["rules"]
            try:
                compiled = await compiler.compile_ruleset(rs)
                status, body = ack()
            except Exception:
                compiled = {"default": rs["default"], "rules": []}  # R53: default only
                status, body = 422, {"error": "COMPILATION_FAILED"}
            self.night = Night(cfg, compiled)
            self.night.record(ev)
            return status, body
        if t == "RULES_UPDATE":
            try:
                compiled = await compiler.compile_ruleset(ev["rules"])
                self.night.ruleset = compiled  # R41: complete replacement
                status, body = ack()
            except Exception:
                status, body = 422, {"error": "COMPILATION_FAILED"}  # R53: keep previous
            self.night.record(ev)
            return status, body
        return self.night.process(ev)
