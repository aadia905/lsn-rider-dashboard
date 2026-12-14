"""Payouts: gross = the rider's monthly salary (typed in by an operator, monthly or yearly ÷ 12), minus the onboarding-cost
recovery: the amount the operator entered, split into 12 equal monthly deductions = net."""

import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from .models import Payout, PayoutDeduction, PayoutPeriod, Rider, db, utcnow

RECOVERY = "Onboarding cost recovery"
MONTHS = 12
CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def period_for(market: str, day: date) -> PayoutPeriod:
    """The calendar-month period containing `day` (created if new). Monthly is a placeholder: open question 1."""
    start = day.replace(day=1)
    period = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.market == market, PayoutPeriod.start_date == start))
    if period is None:
        period = PayoutPeriod(market=market, start_date=start, end_date=start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        db.session.add(period)
        db.session.flush()
    return period


def monthly_part(amount: Decimal) -> Decimal:
    return money(amount / MONTHS)


def instalment(rider: Rider, period: PayoutPeriod) -> tuple[str, Decimal] | None:
    """The named recovery deduction for this period, or None outside the 12 months that start at recovery_start."""
    if not rider.recovery_amount or rider.recovery_start is None:
        return None
    start = rider.recovery_start
    k = (period.start_date.year - start.year) * 12 + period.start_date.month - start.month + 1  # the first month is 1
    if not 1 <= k <= MONTHS:
        return None
    base = monthly_part(rider.recovery_amount)
    return f"{RECOVERY} ({k} of {MONTHS})", rider.recovery_amount - base * (MONTHS - 1) if k == MONTHS else base  # the last takes the rounding remainder


def calculate(period: PayoutPeriod) -> str | None:
    """Rebuild every payout of an open period: one per active rider with a salary. Returns an error message, or None."""
    if period.closed_at:
        return "This period is closed. Its figures can't change."
    for old in db.session.scalars(sa.select(Payout).where(Payout.period_id == period.id)):
        db.session.delete(old)
    db.session.flush()
    riders = db.session.scalars(sa.select(Rider).where(
        Rider.market == period.market, Rider.status == "active", Rider.salary.is_not(None)))
    for rider in riders:
        gross = rider.monthly_salary
        payout = Payout(period_id=period.id, rider_id=rider.id, gross=gross, net=gross)
        if deduction := instalment(rider, period):
            payout.deductions.append(PayoutDeduction(name=deduction[0], amount=deduction[1]))
            payout.net = gross - deduction[1]
        db.session.add(payout)
    db.session.commit()
    return None


def close(period: PayoutPeriod) -> None:
    period.closed_at = utcnow()
    db.session.commit()
