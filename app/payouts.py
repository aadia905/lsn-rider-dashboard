"""Payouts: gross = orders x rate card, minus a named onboarding-cost instalment, = net.

The rules LSN hasn't confirmed live in the `setting` table (see docs/open-questions.md), so they change
without a code change: when the 12-month clock starts, and whether the instalment is fixed or tied to earnings.
"""

import calendar
import csv
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from .models import DailyOrders, OnboardingCost, Payout, PayoutDeduction, PayoutPeriod, RateCard, Rider, Setting, User, db, utcnow

DEFAULTS = {
    "instalment_clock": "deployment_date",  # or "common_date"
    "instalment_common_date": "",
    "instalment_mode": "fixed",  # or "earnings_linked"
    "instalment_months": "12",
    "instalment_percent": "10",  # earnings_linked only: share of gross taken, up to what is still owed
}
RECOVERY = "Onboarding cost recovery"
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_DAILY_ORDERS = 200  # a sanity bound per rider per day; anything above is a typo
CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def settings(market: str) -> dict[str, str]:
    stored = dict(db.session.execute(sa.select(Setting.key, Setting.value).where(Setting.market == market)).all())
    return DEFAULTS | {k: v for k, v in stored.items() if v != "" or k == "instalment_common_date"}


def rate_for(period: PayoutPeriod) -> RateCard | None:
    return db.session.scalar(
        sa.select(RateCard).where(RateCard.market == period.market, RateCard.effective_from <= period.start_date)
        .order_by(RateCard.effective_from.desc()).limit(1)
    )


def period_for(market: str, day: date) -> PayoutPeriod:
    """The calendar-month period containing `day` (created if new). Monthly is a placeholder: open question 1."""
    start = day.replace(day=1)
    period = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.market == market, PayoutPeriod.start_date == start))
    if period is None:
        period = PayoutPeriod(market=market, start_date=start, end_date=start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        db.session.add(period)
        db.session.flush()
    return period


def instalment(rider: Rider, period: PayoutPeriod, gross: Decimal, rules: dict[str, str]) -> tuple[str, Decimal] | None:
    """The named onboarding-cost deduction for this period, or None when nothing is owed this month."""
    total = db.session.scalar(sa.select(sa.func.coalesce(sa.func.sum(OnboardingCost.amount), 0)).where(OnboardingCost.rider_id == rider.id))
    total = money(total)
    if total <= 0:
        return None
    start = rider.deployment_date
    if rules["instalment_clock"] == "common_date" and rules["instalment_common_date"]:
        start = date.fromisoformat(rules["instalment_common_date"])
    if start is None:
        return None
    months = int(rules["instalment_months"])
    k = (period.start_date.year - start.year) * 12 + period.start_date.month - start.month + 1  # the clock's first month is 1
    if not 1 <= k <= months:
        return None
    name = f"{RECOVERY} ({k} of {months})"
    if rules["instalment_mode"] == "earnings_linked":
        recovered = db.session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(PayoutDeduction.amount), 0))
            .join(Payout).join(PayoutPeriod)
            .where(Payout.rider_id == rider.id, PayoutPeriod.start_date < period.start_date, PayoutDeduction.name.startswith(RECOVERY))
        )
        owed = total - money(recovered)
        amount = min(owed, money(gross * Decimal(rules["instalment_percent"]) / 100))
        return (name, amount) if amount > 0 else None
    base = money(total / months)
    return name, total - base * (months - 1) if k == months else base  # the last instalment takes the rounding remainder


def calculate(period: PayoutPeriod) -> str | None:
    """Rebuild every payout of an open period from its daily orders. Returns an error message, or None."""
    if period.closed_at:
        return "This period is closed. Its figures can't change."
    rate = rate_for(period)
    if rate is None:
        return f"No rate card covers {period.start_date:%B %Y}, so it wasn't calculated."
    rules = settings(period.market)
    for old in db.session.scalars(sa.select(Payout).where(Payout.period_id == period.id)):
        db.session.delete(old)
    db.session.flush()
    totals = db.session.execute(
        sa.select(DailyOrders.rider_id, sa.func.sum(DailyOrders.orders))
        .join(Rider).where(Rider.market == period.market, DailyOrders.order_date.between(period.start_date, period.end_date))
        .group_by(DailyOrders.rider_id)
    ).all()
    for rider_id, orders in totals:
        rider = db.session.get(Rider, rider_id)
        gross = money(orders * rate.per_order_rate)
        payout = Payout(period_id=period.id, rider_id=rider_id, orders=orders, gross=gross, net=gross)
        if deduction := instalment(rider, period, gross, rules):
            payout.deductions.append(PayoutDeduction(name=deduction[0], amount=deduction[1]))
            payout.net = gross - deduction[1]
        db.session.add(payout)
    db.session.commit()
    return None


def calculate_from(period: PayoutPeriod) -> str | None:
    """Recalculate this open period and every later open one, oldest first: an earnings-linked
    instalment depends on what earlier months already recovered."""
    later = db.session.scalars(
        sa.select(PayoutPeriod).where(PayoutPeriod.market == period.market, PayoutPeriod.start_date >= period.start_date,
                                      PayoutPeriod.closed_at.is_(None)).order_by(PayoutPeriod.start_date)
    ).all()
    errors = [error for p in later if (error := calculate(p))]  # one bad month doesn't hold up the others
    return " ".join(errors) or None


def import_orders(data: bytes, markets: list[str]) -> tuple[int, list[str]]:
    """Load `rider_email,date,orders` rows; returns (rows imported, problems). Open periods it touches are recalculated."""
    if len(data) > MAX_CSV_BYTES:
        return 0, ["The file is over 2 MB."]
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return 0, ["The file isn't a UTF-8 CSV."]
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None or [f.strip().lower() for f in reader.fieldnames] != ["rider_email", "date", "orders"]:
        return 0, ["The first line must be exactly: rider_email,date,orders"]
    riders = {
        email: rider for email, rider in db.session.execute(
            sa.select(User.email, Rider).join(Rider, User.rider_id == Rider.id).where(User.role == "rider", Rider.market.in_(markets))
        ).all()
    }
    problems, imported, touched = [], 0, set()
    for line, row in enumerate(reader, start=2):
        email = (row.get("rider_email") or "").strip().lower()
        rider = riders.get(email)
        if rider is None:
            problems.append(f"Line {line}: no rider in your markets has that email.")
            continue
        try:
            day = date.fromisoformat((row.get("date") or "").strip())
            orders = int((row.get("orders") or "").strip())
        except ValueError:
            problems.append(f"Line {line}: use a date like 2026-12-01 and a whole number of orders.")
            continue
        if not 0 <= orders <= MAX_DAILY_ORDERS:
            problems.append(f"Line {line}: {orders} orders in a day looks wrong (0 to {MAX_DAILY_ORDERS}).")
            continue
        period = period_for(rider.market, day)
        if period.closed_at:
            problems.append(f"Line {line}: {day:%B %Y} is closed, so it can't change.")
            continue
        # shortcut: one lookup per row, fine for a month of one market's riders; batch it past ~50k rows
        existing = db.session.scalar(sa.select(DailyOrders).where(DailyOrders.rider_id == rider.id, DailyOrders.order_date == day))
        if existing:
            existing.orders = orders
        else:
            db.session.add(DailyOrders(rider_id=rider.id, order_date=day, orders=orders))
        imported += 1
        touched.add(period.id)
    db.session.commit()
    earliest = {}  # per market, the oldest period this file touched
    for period in (db.session.get(PayoutPeriod, pid) for pid in touched):
        if period.market not in earliest or period.start_date < earliest[period.market].start_date:
            earliest[period.market] = period
    for period in earliest.values():
        if error := calculate_from(period):
            problems.append(error)
    return imported, problems


def close(period: PayoutPeriod) -> None:
    period.closed_at = utcnow()
    db.session.commit()
