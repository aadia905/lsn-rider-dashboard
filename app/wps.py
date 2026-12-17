"""The UAE Wage Protection System salary file (SIF): one EDR line per rider, then one SCR control line.

shortcut: the common MOHRE SIF layout; the company's bank may want its own header or file naming, so check the first file with them.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa

from . import settings
from .models import ZERO, LeaveRequest, Payout, PayoutPeriod, Rider, db


@dataclass
class Sif:
    name: str
    text: str
    paid: list[Payout]
    left_out: list[tuple[Payout, str]]


def payable(period: PayoutPeriod) -> list[Payout]:
    """The same rows as the bank file: not held, something to pay, not sent back by the bank."""
    return db.session.scalars(sa.select(Payout).join(Rider).where(
        Payout.period_id == period.id, ~Payout.held, Payout.net > 0, Payout.bank_status != "rejected").order_by(Rider.staff_id)).all()


def missing(rider: Rider) -> str | None:
    if not rider.wps_person_id:
        return "No MOHRE person code"
    if not rider.bank_routing_code:
        return "No bank routing code"
    if not rider.iban:
        return "No IBAN"
    return None


def employer_gaps(market: str) -> list[str]:
    gaps = []
    if not (settings.get(market, "wps_employer_id").isdigit() and len(settings.get(market, "wps_employer_id")) == 13):
        gaps.append("the company's 13-digit MOHRE establishment ID")
    if not (settings.get(market, "wps_bank_code").isdigit() and len(settings.get(market, "wps_bank_code")) == 9):
        gaps.append("the company's 9-digit bank routing code")
    return gaps


def _leave_days(rider_id, period: PayoutPeriod) -> int:
    days = 0
    for leave in db.session.scalars(sa.select(LeaveRequest).where(
            LeaveRequest.rider_id == rider_id, LeaveRequest.status == "approved",
            LeaveRequest.start_date <= period.end_date, LeaveRequest.end_date >= period.start_date)):
        days += (min(leave.end_date, period.end_date) - max(leave.start_date, period.start_date)).days + 1
    return days


def build(period: PayoutPeriod, now: datetime) -> Sif:
    employer, bank = settings.get(period.market, "wps_employer_id"), settings.get(period.market, "wps_bank_code")
    lines, paid, left_out, total = [], [], [], ZERO
    days = (period.end_date - period.start_date).days + 1
    for p in payable(period):
        why = missing(p.rider)
        if why:
            left_out.append((p, why))
            continue
        fixed = min(p.total("fixed"), p.net)  # fixed salary paid; everything else in the net is the variable part
        lines.append(",".join(["EDR", p.rider.wps_person_id, p.rider.bank_routing_code, p.rider.iban.replace(" ", ""),
                               f"{period.start_date:%Y-%m-%d}", f"{period.end_date:%Y-%m-%d}", str(days),
                               f"{fixed:.2f}", f"{p.net - fixed:.2f}", str(_leave_days(p.rider_id, period))]))
        paid.append(p)
        total += p.net
    lines.append(",".join(["SCR", employer, bank, f"{now:%Y-%m-%d}", f"{now:%H%M}", f"{period.end_date:%m%Y}", str(len(paid)),
                           f"{total:.2f}", "AED", f"PAY {period.start_date:%Y%m%d}"]))
    return Sif(f"{employer}{now:%y%m%d%H%M%S}.SIF", "\r\n".join(lines) + "\r\n", paid, left_out)


def summary(period: PayoutPeriod) -> tuple[list[str], list[tuple[Payout, str]], Decimal]:
    """For the run page: what stops the file, and who it would leave out."""
    rows = payable(period)
    left = [(p, why) for p in rows if (why := missing(p.rider))]
    return employer_gaps(period.market), left, sum((p.net for p, _ in left), ZERO)
