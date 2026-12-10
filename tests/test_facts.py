"""Facts & features (R66-R80), values worked out by hand from the keyword table."""
from app.facts import MISSING, get_fact
from app.validate import parse_ts

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def ev(seq, typ, minute, **kw):
    ts = f"2026-12-10T23:{minute:02d}:00+06:00"
    e = {"seq": seq, "type": typ, "ts": ts, "_t": parse_ts(ts), "customer": CUST}
    e.update(kw)
    return e


def tr(seq, minute, amount, cp="X-9", acct="A-1", first_seen=None, memo=None, device="D-1"):
    e = ev(seq, "TRANSFER", minute, account_id=acct, amount=amount, rail="NPSB",
           device_id=device, geo="Dhaka",
           counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen})
    if memo is not None:
        e["memo"] = memo
    return e


HISTORY = [
    ev(2, "LOGIN", 0, device_id="D-1", geo="Dhaka", success=False),
    ev(3, "LOGIN", 10, device_id="D-2", geo="Dhaka", success=False),
    ev(4, "SIM_SWAP", 15),
    ev(5, "BENEFICIARY_ADD", 16, beneficiary={"account_id": "X-9", "bank": "B", "name": "N"}),
    tr(6, 20, 12000, memo="rent"),
    ev(7, "MFS_CASHOUT", 25, account_id="A-1", amount=3000, agent_id="AG-1", geo="Dhaka"),
    tr(8, 30, 4000, first_seen="2026-12-01"),   # no memo
    ev(9, "LOGIN", 31, device_id="D-1", geo="Dhaka", success=True),
]
CUR = tr(10, 40, 9000, memo="gift")
CTX = {"balance": 81000, "confirmed": {"X-9"}}


def f(name, cur=CUR, history=HISTORY):
    return get_fact(name, cur, history, CTX)


def test_R70_window_counts_and_sums():
    assert f("f.out_count_10m") == 1        # seq 8 at :30 (window [30,40], ends included)
    assert f("f.out_count_20m") == 3        # 6, 7, 8
    assert f("f.out_cnt_60m") == 3
    assert f("f.out_sum_30m") == 12000 + 3000 + 4000
    assert f("f.out_sum_30m_inc") == 19000 + 9000   # R71 current counts
    assert f("f.out_new_sum_90m") == 12000          # only first_seen null transfers
    assert f("f.tr_max_60m") == 12000
    assert f("f.failed_logins_45m") == 2 and f("f.failed_25m") == 0  # logins at :00,:10 < :15
    assert f("f.dev_big_60m") == 1                  # seq 6 (12000, D-1)


def test_R52_undefined_windows_are_missing():
    assert f("f.out_count_60m") is MISSING
    assert f("f.failed_logins_25m") is MISSING
    assert f("f.risk_score") is MISSING


def test_R69_key_missing_on_current_event():
    assert f("f.card_30m") is MISSING               # a transfer has no card_id
    assert f("f.cash_max_45m") == 3000


def test_latest_and_since():
    assert f("f.mins_since_sim_swap") == 25
    assert f("f.mins_since_fail") == 30
    assert f("f.mins_since_login") == 9
    assert f("f.mins_since_out") == 10
    assert f("f.last_memo") is MISSING              # latest transfer (seq 8) has no memo
    assert f("f.last_out_memo") is MISSING
    assert f("f.mins_since_reset") is MISSING


def test_distinct_counts():
    other = tr(11, 35, 500, acct="A-2")
    hist = HISTORY + [other]
    assert f("f.senders_15m", history=hist) == 2    # A-2 earlier + A-1 current (R71)
    assert f("f.payers_60m", history=hist) == 2     # A-1 (6), A-2 (11); current excluded
    assert f("f.devices_60m") == 2
    assert f("f.dev_people_60m") == 1


def test_builtins_R73_R80():
    assert f("account.balance") == 81000
    assert f("txn.hour") == 23
    assert f("txn.geo_is_home") is True
    assert f("txn.amount_pct_of_monthly_avg") == 30
    assert f("counterparty.is_new") is True
    assert f("counterparty.first_seen_days") is MISSING
    assert f("counterparty.confirmed_fraud") is True
    assert f("counterparty.mins_since_beneficiary_add") == 24
    seen = tr(12, 40, 1, first_seen="2026-12-01")
    assert f("counterparty.first_seen_days", cur=seen) == 9
    card = ev(13, "CARD_TXN", 40, account_id="A-1", amount=50, card_id="K", entry_mode="POS",
              merchant={"id": "M", "category": "GROCERY", "country": "BD"})
    assert f("txn.geo_is_home", cur=card) is MISSING
    assert f("counterparty.is_new", cur=card) is MISSING
    assert f("event.memo") == "gift" and f("event.nope") is MISSING
