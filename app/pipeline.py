"""Night state (ledger) and the per-event processing. PS 10, R21-R40.

Everything here is synchronous: the session's drain loop calls it one event at a time,
in seq order, so no two events of a night ever interleave (D4).
"""
from app import engine
from app.validate import MONEY_IN, MONEY_OUT

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ack():
    return 200, dict(ACK, reason_codes=["NONE"], matched_rules=[], actions=[])


class Night:
    def __init__(self, config, ruleset):
        self.capacity = config["hold_capacity_per_hour"]
        self.balance = {a["account_id"]: a["balance"] for a in config["accounts"]}  # R28
        self.frozen = set()          # R39
        self.holds = {}              # seq -> {"account", "amount", "to", "open"}
        self.cap_used = {}           # "YYYY-MM-DDTHH" -> final HOLDs (R35)
        self.confirmed = set()       # payees with a FRAUD verdict (R38)
        self.history = []            # processed valid events, in seq order (R67)
        self.by_seq = {}             # seq -> processed event
        self.ruleset = ruleset       # compiled ruleset in force (R41)

    def record(self, ev):
        self.history.append(ev)
        self.by_seq[ev["seq"]] = ev

    # ------------------------------------------------------------ non-money
    def verdict(self, ev):
        """R36-R38."""
        ref = self.by_seq.get(ev["ref_seq"])
        hold = self.holds.get(ev["ref_seq"])
        if hold and hold["open"]:
            hold["open"] = False
            if ev["verdict"] == "FRAUD":
                self.balance[hold["account"]] += hold["amount"]  # released
            elif hold["to"] is not None:
                self.balance[hold["to"]] += hold["amount"]  # captured; INTERNAL credit (R32)
        if ev["verdict"] == "FRAUD" and ref is not None and ref["type"] == "TRANSFER":
            self.confirmed.add(ref["counterparty"]["account_id"])  # D14

    # ------------------------------------------------------------ money
    def money(self, ev):
        acct, amount, t = ev["account_id"], ev["amount"], ev["type"]

        if t in MONEY_IN:  # step 1 (R31: even into a frozen account)
            self.balance[acct] += amount
            return self._resp(ev, "APPROVE", ["NONE"], [], [], None,
                              f"APPROVE: {t} of {amount} credited")

        if acct in self.frozen:  # step 2
            return self._resp(ev, "DECLINE", ["ACCOUNT_FROZEN"], [], [], None,
                              "DECLINE: source account is frozen")
        if self.balance[acct] < amount:  # step 3
            return self._resp(ev, "DECLINE", ["INSUFFICIENT_FUNDS"], [], [], None,
                              f"DECLINE: available balance {self.balance[acct]} < amount {amount}")

        # step 4: rule engine
        ctx = {"balance": self.balance[acct], "confirmed": self.confirmed}
        decision, reasons, matched, freeze, facts = engine.run(self.ruleset, ev, self.history, ctx)
        why = (f"{decision} by {', '.join(matched)} ({', '.join(reasons)})" if matched
               else f"{decision} by default ({reasons[0]})")

        # step 5: hold capacity per Dhaka clock hour of ts (R35, D13)
        if decision == "HOLD":
            hour = ev["ts"][:13]
            if self.cap_used.get(hour, 0) >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                why += "; analyst capacity for this hour used up -> APPROVE"
            else:
                self.cap_used[hour] = self.cap_used.get(hour, 0) + 1

        # step 6: freeze
        actions = []
        if decision == "DECLINE" and freeze:
            actions = [{"type": "FREEZE", "account_id": acct}]
            self.frozen.add(acct)
            why += "; account frozen"

        # step 7: apply
        to = None
        if t == "TRANSFER" and ev["rail"] == "INTERNAL":
            to = ev["counterparty"]["account_id"]
        if decision == "APPROVE":
            self.balance[acct] -= amount
            if to is not None:
                self.balance[to] += amount  # R32
        elif decision == "HOLD":
            self.balance[acct] -= amount  # reserve (R30)
            self.holds[ev["seq"]] = {"account": acct, "amount": amount, "to": to, "open": True}

        if facts:
            why += "; facts: " + ", ".join(f"{k}={_show(v)}" for k, v in facts.items())
        return self._resp(ev, decision, reasons, matched, actions, facts, why)

    def _resp(self, ev, decision, reasons, matched, actions, facts, explanation):
        body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
                "actions": actions, "balance_after": self.balance[ev["account_id"]]}
        if facts is not None:
            body["facts"] = facts
        body["explanation"] = explanation
        return 200, body

    def process(self, ev):
        """Non-ruleset events. Returns (status, body). Records history (R67)."""
        t = ev["type"]
        if t in MONEY_IN or t in MONEY_OUT:
            result = self.money(ev)
        else:
            if t == "ANALYST_VERDICT":
                self.verdict(ev)
            result = ack()
        self.record(ev)  # after: the current event is never "earlier" than itself
        return result


def _show(v):
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    return str(v)
