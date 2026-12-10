"""Request validation: returns an error code (str) or None. R14-R19, D6.

Strict types everywhere: bool is NOT int (type(x) is int), "5" is NOT 5 (R16, R51).
"""
import re
from datetime import datetime, date

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY = MONEY_IN | MONEY_OUT
EVENT_TYPES = MONEY | {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "DEVICE_CHANGE", "LOGIN", "PASSWORD_RESET",
    "RULES_UPDATE", "SESSION_END", "SESSION_START", "SIM_SWAP",
}

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM", "CARD_TESTING",
           "DORMANT_REACTIVATION", "NONE"}

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Invalid(Exception):
    def __init__(self, code):
        self.code = code


def is_int(x):
    return type(x) is int  # R16/R51: True/False are not ints


def parse_ts(s):
    """Timestamp -> epoch seconds. Only YYYY-MM-DDTHH:MM:SS+06:00 is valid (PS 7.2)."""
    if type(s) is not str or not TS_RE.match(s):
        return None
    try:
        return int(datetime.fromisoformat(s).timestamp())
    except ValueError:
        return None


def _get(obj, key, required=True):
    """Fetch obj[key]; absent or null -> MISSING_FIELD (R15)."""
    if key not in obj or obj[key] is None:
        if required:
            raise Invalid("MISSING_FIELD")
        return None
    return obj[key]


def _str(obj, key):
    v = _get(obj, key)
    if type(v) is not str:
        raise Invalid("INVALID_FIELD")
    return v


def _int(obj, key, minimum=None):
    v = _get(obj, key)
    if not is_int(v) or (minimum is not None and v < minimum):
        raise Invalid("INVALID_FIELD")
    return v


def _enum(obj, key, allowed):
    v = _get(obj, key)
    if type(v) is not str or v not in allowed:
        raise Invalid("INVALID_FIELD")
    return v


def _obj(obj, key):
    v = _get(obj, key)
    if type(v) is not dict:
        raise Invalid("INVALID_FIELD")
    return v


def _ts(obj, key):
    v = _get(obj, key)
    if parse_ts(v) is None:
        raise Invalid("INVALID_FIELD")
    return v


def _customer(ev):
    c = _obj(ev, "customer")
    _str(c, "id")
    _enum(c, "segment", SEGMENTS)
    _enum(c, "age_band", AGE_BANDS)
    _int(c, "account_age_days", 0)
    _int(c, "last_active_days", 0)
    _int(c, "avg_monthly_out", 0)
    _str(c, "home_geo")


def _ruleset(rs):
    """Rulesets are always well-formed (RL 1.1); check only enough to not crash."""
    if type(rs) is not dict:
        raise Invalid("INVALID_FIELD")
    d = _obj(rs, "default")
    _enum(d, "decision", DECISIONS)
    _enum(d, "reason", REASONS)
    rules = _get(rs, "rules")
    if type(rules) is not list:
        raise Invalid("INVALID_FIELD")
    for r in rules:
        if type(r) is not dict:
            raise Invalid("INVALID_FIELD")
        _str(r, "id")
        _int(r, "priority")
        if type(_get(r, "enabled")) is not bool:
            raise Invalid("INVALID_FIELD")
        _str(r, "text")


def validate_envelope(ev):
    """R14-R17. Returns (session_id, seq, type) or raises Invalid."""
    sid = _str(ev, "session_id")
    seq = _int(ev, "seq", 1)
    if "type" not in ev or ev["type"] is None:
        raise Invalid("MISSING_FIELD")
    t = ev["type"]
    if type(t) is not str:
        raise Invalid("INVALID_FIELD")
    if t not in EVENT_TYPES:
        raise Invalid("UNKNOWN_TYPE")
    _ts(ev, "ts")
    _ts(ev, "received_at")
    return sid, seq, t


def validate_fields(ev, t):
    """Per-type required fields (PS 7.3-7.7). Raises Invalid."""
    if t == "SESSION_START":
        cfg = _obj(ev, "config")
        _ts(cfg, "night_start")
        _ts(cfg, "night_end")
        _int(cfg, "hold_capacity_per_hour", 0)
        _int(cfg, "gap_timeout_ms", 0)
        accts = _get(cfg, "accounts")
        if type(accts) is not list:
            raise Invalid("INVALID_FIELD")
        for a in accts:
            if type(a) is not dict:
                raise Invalid("INVALID_FIELD")
            _str(a, "account_id")
            _str(a, "customer_id")
            _int(a, "balance")
        _ruleset(_get(cfg, "rules"))
    elif t == "RULES_UPDATE":
        _ruleset(_get(ev, "rules"))
    elif t == "SESSION_END":
        pass
    elif t == "ANALYST_VERDICT":
        _int(ev, "ref_seq", 1)
        _enum(ev, "verdict", VERDICTS)
    else:
        _customer(ev)
        if t == "LOGIN":
            _str(ev, "device_id")
            _str(ev, "geo")
            if type(_get(ev, "success")) is not bool:
                raise Invalid("INVALID_FIELD")
        elif t == "SIM_SWAP":
            pass
        elif t == "DEVICE_CHANGE":
            _str(ev, "old_device_id")
            _str(ev, "new_device_id")
        elif t == "PASSWORD_RESET":
            _str(ev, "device_id")
            _str(ev, "method")
        elif t == "BENEFICIARY_ADD":
            b = _obj(ev, "beneficiary")
            _str(b, "account_id")
            _str(b, "bank")
            _str(b, "name")
        else:  # money events
            _str(ev, "account_id")
            _int(ev, "amount", 1)  # R16: positive whole Taka
            if t == "SALARY_CREDIT":
                _str(ev, "source")
            elif t == "REMITTANCE_IN":
                _str(ev, "source_country")
            elif t == "BILL_PAY":
                _str(ev, "biller_category")
            elif t == "CARD_TXN":
                _str(ev, "card_id")
                m = _obj(ev, "merchant")
                _str(m, "id")
                _str(m, "category")
                _str(m, "country")
                _enum(ev, "entry_mode", ENTRY_MODES)
            elif t in ("TRANSFER", "MFS_CASHOUT"):
                if t == "TRANSFER":
                    _enum(ev, "rail", RAILS)
                    _str(ev, "device_id")
                    cp = _obj(ev, "counterparty")
                    _str(cp, "account_id")
                    _str(cp, "bank")
                    _str(cp, "name")
                    if "first_seen" not in cp:  # key required, null allowed (PS 7.6)
                        raise Invalid("MISSING_FIELD")
                    fs = cp["first_seen"]
                    if fs is not None:
                        if type(fs) is not str or not DATE_RE.match(fs):
                            raise Invalid("INVALID_FIELD")
                        try:
                            date.fromisoformat(fs)
                        except ValueError:
                            raise Invalid("INVALID_FIELD")
                else:
                    _str(ev, "agent_id")
                _str(ev, "geo")
                memo = ev.get("memo")
                if memo is not None and type(memo) is not str:  # memo optional (R15)
                    raise Invalid("INVALID_FIELD")


def validate_accounts(ev, t, accounts):
    """R18: UNKNOWN_ACCOUNT, needs the session's config.accounts."""
    if t in MONEY:
        if ev["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
        if t == "TRANSFER" and ev["rail"] == "INTERNAL":
            if ev["counterparty"]["account_id"] not in accounts:
                raise Invalid("UNKNOWN_ACCOUNT")
