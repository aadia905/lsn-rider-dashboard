"""Per-market rules an operator can change without a deploy (stored in the `setting` table)."""

from decimal import Decimal, InvalidOperation

from .models import Setting, db

# key: (label, default, kind). kind "yes" is a yes/no switch; "num" a number.
SETTINGS = {
    "net_pay_floor": ("Net pay floor: deductions never take pay below this", "500", "num"),
    "advance_percent": ("Instant withdrawal: most a rider can take, as a % of pay earned so far", "50", "num"),
    "absconding_days": ("Absconding: flag after this many days with no activity and no contact", "7", "num"),
    "gate_expired_visa": ("Keep riders with an expired visa off the roster", "yes", "yes"),
    "blocking_enabled": ("Allow blocking riders (off: performance flags and interventions only)", "no", "yes"),
    "block_after_fines": ("Rule: block after this many traffic fines in 30 days (0: never)", "0", "num"),
    "block_days": ("Rule: lift a rule block after this many days", "7", "num"),
    "block_penalty": ("Rule: penalty charged with a rule block (0: none)", "0", "num"),
    "location_days": ("Rider locations from the app: keep this many days", "90", "num"),
}


def get(market: str, key: str) -> str:
    row = db.session.get(Setting, (key, market))
    return row.value if row else SETTINGS[key][1]


def number(market: str, key: str) -> Decimal:
    try:
        return Decimal(get(market, key))
    except InvalidOperation:
        return Decimal(SETTINGS[key][1])


def flag(market: str, key: str) -> bool:
    return get(market, key) == "yes"


def put(market: str, key: str, value: str) -> None:
    row = db.session.get(Setting, (key, market))
    if row is None:
        db.session.add(Setting(key=key, market=market, value=value))
    else:
        row.value = value
