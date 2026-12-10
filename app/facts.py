"""Built-in facts and f.* features, computed from the night's history. R66-R80.

A fact value is either a JSON value or MISSING. null in the event counts as missing (R66).
Every event carries "_t" (epoch seconds of ts), added by the session when it is processed.
"""
from datetime import date

from app.validate import MONEY_OUT

MISSING = object()


def get_path(ev, path):
    """Dotted path into the event. Absent, null or through a non-object -> MISSING (R66)."""
    cur = ev
    for part in path.split("."):
        if type(cur) is not dict or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def jkey(v):
    """(JSON type, value), so values of different types never compare equal (R51)."""
    if type(v) is bool:
        return ("bool", v)
    if type(v) in (int, float):
        return ("num", v)
    if type(v) is str:
        return ("str", v)
    return ("other", repr(v))


# ---------------------------------------------------------------- features (RL 2)
OUT = MONEY_OUT
ACC, CUST, CARD, DEV, CP = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"


def _failed(e):
    return e.get("success") is False


def _ok(e):
    return e.get("success") is True


def _big(e):
    return type(e.get("amount")) is int and e["amount"] >= 10000


def _small(e):
    return type(e.get("amount")) is int and e["amount"] <= 100


def _new_payee(e):
    return get_path(e, "counterparty.first_seen") is MISSING


# name -> (kind, types, key, filter, window_minutes, current_counts, field)
# kind: count | sum | max | distinct | latest | since
FEATURES = {
    "f.agents_90m": ("distinct", {"MFS_CASHOUT"}, ACC, None, 90, True, "agent_id"),
    "f.bills_20m": ("count", {"BILL_PAY"}, ACC, None, 20, False, None),
    "f.card_30m": ("count", {"CARD_TXN"}, CARD, None, 30, False, None),
    "f.card_cnt_5m": ("count", {"CARD_TXN"}, CARD, None, 5, False, None),
    "f.card_count_10m": ("count", {"CARD_TXN"}, CARD, None, 10, False, None),
    "f.card_max_120m": ("max", {"CARD_TXN"}, CARD, None, 120, True, "amount"),
    "f.card_max_30m": ("max", {"CARD_TXN"}, CARD, None, 30, False, "amount"),
    "f.card_txn_15m": ("count", {"CARD_TXN"}, CARD, None, 15, False, None),
    "f.cash_count_60m": ("count", {"MFS_CASHOUT"}, CUST, None, 60, False, None),
    "f.cash_max_45m": ("max", {"MFS_CASHOUT"}, ACC, None, 45, False, "amount"),
    "f.cashouts_10m": ("count", {"MFS_CASHOUT"}, ACC, None, 10, False, None),
    "f.cp_senders_30m": ("distinct", {"TRANSFER"}, CP, None, 30, True, "account_id"),
    # includes LOGIN on purpose (no amount -> skipped); don't "fix" (rules.md notes)
    "f.cust_amt_60m": ("sum", {"TRANSFER", "LOGIN"}, CUST, None, 60, False, "amount"),
    # MFS_CASHOUT has no device_id -> never counts (D22)
    "f.dev_big_60m": ("count", {"TRANSFER", "MFS_CASHOUT"}, DEV, _big, 60, False, None),
    "f.dev_fail_30m": ("count", {"LOGIN"}, DEV, _failed, 30, False, None),
    "f.dev_people_60m": ("distinct", {"LOGIN", "TRANSFER"}, DEV, None, 60, False, "customer.id"),
    "f.devices_60m": ("distinct", {"LOGIN"}, CUST, None, 60, False, "device_id"),
    "f.failed_25m": ("count", {"LOGIN"}, CUST, _failed, 25, False, None),
    "f.last_memo": ("latest", {"TRANSFER"}, ACC, None, None, False, "memo"),
    "f.last_out_memo": ("latest", {"TRANSFER", "MFS_CASHOUT"}, ACC, None, None, False, "memo"),
    "f.last_reset_method": ("latest", {"PASSWORD_RESET"}, CUST, None, None, False, "method"),
    "f.mins_since_device_change": ("since", {"DEVICE_CHANGE"}, CUST, None, None, False, None),
    "f.mins_since_fail": ("since", {"LOGIN"}, CUST, _failed, None, False, None),
    "f.mins_since_login": ("since", {"LOGIN"}, CUST, _ok, None, False, None),
    "f.mins_since_out": ("since", OUT, ACC, None, None, False, None),
    "f.mins_since_reset": ("since", {"PASSWORD_RESET"}, CUST, None, None, False, None),
    "f.mins_since_sim_swap": ("since", {"SIM_SWAP"}, CUST, None, None, False, None),
    "f.new_device": ("latest", {"DEVICE_CHANGE"}, CUST, None, None, False, "new_device_id"),
    "f.out_cnt_60m": ("count", OUT, ACC, None, 60, False, None),
    "f.out_new_sum_90m": ("sum", {"TRANSFER"}, ACC, _new_payee, 90, False, "amount"),
    "f.out_sum_30m_inc": ("sum", OUT, ACC, None, 30, True, "amount"),
    "f.payers_60m": ("distinct", {"TRANSFER"}, CP, None, 60, False, "account_id"),
    "f.senders_15m": ("distinct", {"TRANSFER"}, CP, None, 15, True, "account_id"),
    "f.senders_to_cp_60m": ("distinct", {"TRANSFER"}, CP, None, 60, True, "account_id"),
    "f.small_card_10m": ("count", {"CARD_TXN"}, CARD, _small, 10, False, None),
    "f.tr_max_60m": ("max", {"TRANSFER"}, ACC, None, 60, False, "amount"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = ("count", {"LOGIN"}, CUST, _failed, _n, False, None)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = ("count", OUT, ACC, None, _n, False, None)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = ("sum", OUT, ACC, None, _n, False, "amount")

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}
KNOWN_FACTS = BUILTINS | set(FEATURES)


def compute_feature(name, ev, history):
    kind, types, key, flt, window, cur_counts, field = FEATURES[name]
    my_key = get_path(ev, key)
    if my_key is MISSING:  # R69: current event has no value at the key
        return MISSING
    my_key = jkey(my_key)
    t = ev["_t"]

    def qualifies(e):
        if e["type"] not in types:
            return False
        k = get_path(e, key)
        if k is MISSING or jkey(k) != my_key:  # R69
            return False
        return flt is None or flt(e)

    if kind in ("latest", "since"):  # latest EARLIER event, no window
        for e in reversed(history):
            if qualifies(e):
                if kind == "since":
                    return (t - e["_t"]) // 60  # R70: whole minutes, rounded down
                return get_path(e, field)  # missing if that event has no such field
        return MISSING

    lo = t - window * 60  # R70: [t - W, t], both ends included
    pool = [e for e in history if lo <= e["_t"] <= t and qualifies(e)]
    if cur_counts and qualifies(ev):  # R71
        pool.append(ev)

    if kind == "count":
        return len(pool)
    if kind == "distinct":
        return len({jkey(v) for v in (get_path(e, field) for e in pool) if v is not MISSING})
    amounts = [e["amount"] for e in pool if type(e.get("amount")) is int]
    if kind == "sum":
        return sum(amounts)
    return max(amounts) if amounts else MISSING  # max: missing if none


def compute_builtin(name, ev, history, ctx):
    """ctx: {'balance': available balance before this event, 'confirmed': set of payees}."""
    t = ev["type"]
    if t not in MONEY_OUT:
        return MISSING
    if name == "account.balance":  # R78
        return ctx["balance"]
    if name == "txn.hour":  # R73: ts is always +06:00 -> HH is the Dhaka hour
        return int(ev["ts"][11:13])
    if name == "txn.amount_pct_of_monthly_avg":  # R77
        return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"])
    if name == "txn.geo_is_home":  # R79: only events that carry a geo
        if t not in ("TRANSFER", "MFS_CASHOUT"):
            return MISSING
        return ev["geo"] == ev["customer"]["home_geo"]
    if t != "TRANSFER":  # all counterparty.* are TRANSFER only
        return MISSING
    cp = ev["counterparty"]
    if name == "counterparty.is_new":  # R80
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":  # R74
        if cp["first_seen"] is None:
            return MISSING
        return (date.fromisoformat(ev["ts"][:10]) - date.fromisoformat(cp["first_seen"])).days
    if name == "counterparty.confirmed_fraud":  # R75
        return cp["account_id"] in ctx["confirmed"]
    if name == "counterparty.mins_since_beneficiary_add":  # R76
        for e in reversed(history):
            if (e["type"] == "BENEFICIARY_ADD"
                    and e["customer"]["id"] == ev["customer"]["id"]
                    and e["beneficiary"]["account_id"] == cp["account_id"]):
                return (ev["_t"] - e["_t"]) // 60
        return MISSING
    return MISSING


def get_fact(name, ev, history, ctx):
    """Any fact a rule can read. Unknown names are missing (R52)."""
    if name.startswith("event."):
        return get_path(ev, name[6:])
    if name in FEATURES:
        return compute_feature(name, ev, history)
    if name in BUILTINS:
        return compute_builtin(name, ev, history, ctx)
    return MISSING
