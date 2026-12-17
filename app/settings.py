"""Per-market rules an operator can change without a deploy (rows in the `setting` table; open questions stay visible)."""

from decimal import Decimal, InvalidOperation

from .models import Setting, db

# key: (label, default)
SETTINGS = {
    "net_floor_monthly": ("Net-pay floor, monthly (AED): deductions never take pay below this", "500"),
    "deduction_total_pct": ("All deductions together: at most this % of the cycle's wage", "50"),
    "absconding_days": ("Absconding: flag after this many days with no login and no contact", "5"),
    "recon_gap_minutes": ("Attendance: a person checks a day when client hours and logins differ by more than (minutes)", "60"),
    "idle_target_pct": ("Idle share of login: target (%)", "15"),
    "staff_prefix": ("Staff ID prefix for new riders", "FH"),
    "wps_employer_id": ("WPS: the company's 13-digit MOHRE establishment ID", ""),
    "wps_bank_code": ("WPS: the company's bank, 9-digit routing code", ""),
    "advance_share_pct": ("Instant withdrawal: riders may draw up to this % of their earnings so far this cycle (0 turns it off)", "50"),
}


def get(market: str, key: str) -> str:
    row = db.session.get(Setting, (key, market))
    return row.value if row else SETTINGS[key][1]


def number(market: str, key: str) -> Decimal:
    try:
        return Decimal(get(market, key))
    except InvalidOperation:
        return Decimal(SETTINGS[key][1])


def put(market: str, key: str, value: str) -> None:
    row = db.session.get(Setting, (key, market))
    if row is None:
        db.session.add(Setting(key=key, market=market, value=value))
    else:
        row.value = value
