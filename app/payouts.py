"""Payouts: what LSN owes a rider for a cycle, one line per client, then the deductions engine.

Per client (the build pack's order of work): find the card in force on the cycle's first day for the market, client,
mode and store -> count that client's orders -> find the slab that volume lands in -> orders x that rate (the whole
cycle at the band reached) -> add fuel for a motorcyclist -> add the card's fixed salary (less unpaid leave) -> if the
rider met the MG rule and earned less, pay the MG instead, with no fuel on top -> add any incentive the cycle earned.
The lines add up to the calculated figure; an operator may replace it with a typed figure and a reason. Then
`ledger.apply` takes the deductions. Clients are paid weekly or monthly; each cycle covers that frequency's clients.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from . import ledger
from .models import (PAID_STATUSES, DailyOrders, Leave, Payout, PayoutLine, PayoutPeriod, RateCard, Rider, RiderClient, db,
                     utcnow)

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Result:
    rate: Decimal
    base: Decimal
    fuel: Decimal
    mg_applied: bool
    payable: Decimal
    fixed: Decimal = Decimal(0)
    incentives: Decimal = Decimal(0)


def compute(card: RateCard, orders: int, days: int, fixed_share: Decimal = Decimal(1)) -> Result:
    """One client's cycle on one card. fixed_share: the part of the fixed salary earned (unpaid leave takes the rest)."""
    slab = next((s for s in card.slabs if s.min_orders <= orders and (s.max_orders is None or orders <= s.max_orders)), None)
    rate = slab.rate if slab else Decimal(0)  # a card with no slabs pays only its fixed salary or MG
    base = money(orders * rate)
    fuel = Decimal(0)
    if card.fuel_type == "flat":
        fuel = money(orders * card.fuel_value)
    elif card.fuel_type == "percent":
        fuel = money(orders * rate * card.fuel_value / 100)
    fixed = money((card.fixed_salary or 0) * fixed_share)
    incentives = sum((i.amount for i in card.incentives
                      if orders >= (i.min_orders or 0) and days >= (i.min_days or 0)), Decimal(0))
    qualifies = days >= card.mg_min_days and (card.mg_min_orders is None or orders >= card.mg_min_orders)
    if qualifies and fixed + base + fuel < card.minimum_guarantee:  # topped up to the floor: no fuel on top of the MG
        return Result(rate, base, Decimal(0), True, money(card.minimum_guarantee) + incentives, fixed, incentives)
    return Result(rate, base, fuel, False, fixed + base + fuel + incentives, fixed, incentives)


def card_for(rider: Rider, link: RiderClient, period: PayoutPeriod) -> RateCard | None:
    """The card in force on the cycle's first day: the rider's store's own card if there is one, else the client-wide one."""
    return db.session.scalar(sa.select(RateCard).where(
        RateCard.market == period.market, RateCard.client_id == link.client_id, RateCard.mode == rider.mode,
        RateCard.effective_from <= period.start_date,
        sa.or_(RateCard.effective_to.is_(None), RateCard.effective_to >= period.start_date),
        sa.or_(RateCard.store.is_(None), RateCard.store == link.store),
    ).order_by(RateCard.store.is_(None)).limit(1))


def period_for(market: str, day: date, frequency: str = "monthly") -> PayoutPeriod:
    """The cycle containing `day` (created if new): a calendar month, or a Monday-to-Sunday week."""
    if frequency == "weekly":
        start = day - timedelta(days=day.weekday())
        end = start + timedelta(days=6)
    else:
        start = day.replace(day=1)
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    period = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.market == market, PayoutPeriod.frequency == frequency,
                                                             PayoutPeriod.start_date == start))
    if period is None:
        period = PayoutPeriod(market=market, frequency=frequency, start_date=start, end_date=end)
        db.session.add(period)
        db.session.flush()
    return period


def leave_days(rider_id, start: date, end: date) -> tuple[int, int]:
    """(paid, unpaid) approved leave days inside start..end."""
    paid = unpaid = 0
    for leave in db.session.scalars(sa.select(Leave).where(Leave.rider_id == rider_id, Leave.status == "approved",
                                                           Leave.start_date <= end, Leave.end_date >= start)):
        days = (min(leave.end_date, end) - max(leave.start_date, start)).days + 1
        if leave.paid:
            paid += days
        else:
            unpaid += days
    return paid, unpaid


def _build(period: PayoutPeriod, rider: Rider, final: bool) -> Payout | None:
    """A fresh payout for one rider, or None when no client of this frequency has a card in force."""
    end = min(period.end_date, rider.exit_date) if final and rider.exit_date else period.end_date
    cycle_days = (period.end_date - period.start_date).days + 1
    paid_leave, unpaid_leave = leave_days(rider.id, period.start_date, end)
    worked = {client_id: (int(orders), present) for client_id, orders, present in db.session.execute(
        sa.select(DailyOrders.client_id, sa.func.sum(DailyOrders.orders), sa.func.count(sa.distinct(DailyOrders.order_date)))
        .where(DailyOrders.rider_id == rider.id, DailyOrders.order_date.between(period.start_date, end))
        .group_by(DailyOrders.client_id)
    )}
    all_days = db.session.scalar(sa.select(sa.func.count(sa.distinct(DailyOrders.order_date))).where(
        DailyOrders.rider_id == rider.id, DailyOrders.order_date.between(period.start_date, end))) or 0
    worked_share = Decimal((end - period.start_date).days + 1) / cycle_days  # a final settlement pays fixed salary to the exit date
    fixed_share = max(worked_share - Decimal(unpaid_leave) / cycle_days, Decimal(0))
    lines = []
    for link in rider.client_links:
        if link.client.frequency != period.frequency:
            continue
        card = card_for(rider, link, period)
        if card is None:
            continue
        orders, present = worked.get(link.client_id, (0, 0))
        days = min(present + paid_leave, cycle_days)  # paid leave counts as days present for the MG
        r = compute(card, orders, days, fixed_share)
        lines.append(PayoutLine(client_id=link.client_id, rate_card_id=card.id, orders=orders, days=days, rate=r.rate, base=r.base,
                                fuel=r.fuel, fixed=r.fixed, incentives=r.incentives, mg_applied=r.mg_applied, amount=r.payable))
    if not lines:
        return None
    total = sum((line.amount for line in lines), Decimal(0))
    return Payout(period_id=period.id, rider_id=rider.id, orders=sum(line.orders for line in lines),
                  attendance_days=min(all_days + paid_leave, cycle_days), calculated=total, gross=total, net=total, lines=lines,
                  final=final)


def calculate(period: PayoutPeriod, rider_ids=None, final: bool = False) -> str | None:
    """Rebuild the payouts of an open cycle (all paid riders, or just `rider_ids`). Overrides survive; locked final
    settlements are left alone. Returns a note for the operator, or None."""
    if period.closed_at:
        return "This period is closed. Its figures can't change."
    riders = sa.select(Rider).where(Rider.market == period.market)
    riders = riders.where(Rider.id.in_(rider_ids)) if rider_ids is not None else riders.where(Rider.status.in_(PAID_STATUSES))
    riders = db.session.scalars(riders).all()
    old = sa.select(Payout).where(Payout.period_id == period.id, Payout.locked_at.is_(None))
    if rider_ids is not None:
        old = old.where(Payout.rider_id.in_(rider_ids))  # a full run also drops riders no longer paid
    old_rows = db.session.scalars(old).all()
    locked = set(db.session.scalars(sa.select(Payout.rider_id).where(Payout.period_id == period.id, Payout.locked_at.is_not(None))))
    overrides = {p.rider_id: (p.gross, p.override_reason, p.overridden_by) for p in old_rows if p.override_reason}
    for old in old_rows:
        db.session.delete(old)
    db.session.flush()
    no_card = 0
    for rider in riders:
        if rider.id in locked:
            continue
        payout = _build(period, rider, final)
        if payout is None:
            if period.frequency == "monthly" and not any(link.client.frequency == "weekly" for link in rider.client_links):
                no_card += 1
            continue
        if rider.id in overrides:
            payout.gross, payout.override_reason, payout.overridden_by = overrides[rider.id]
        db.session.add(payout)
        ledger.apply(payout, rider, period, final)
        db.session.flush()  # the next rider's ledger must see this one's deductions
    db.session.commit()
    if no_card:
        return (f"{no_card} rider{'s have' if no_card != 1 else ' has'} no rate card in force for {period.label} "
                f"(check their clients and mode, or add a card), so they weren't calculated.")
    return None


def settle(payout: Payout) -> None:
    """Re-take the deductions after the gross changed (an override)."""
    if not payout.override_reason and payout.calculated is not None:
        payout.gross = payout.calculated
    payout.deductions = []
    db.session.flush()  # this payout's old deductions must not count as taken
    ledger.apply(payout, payout.rider, payout.period, payout.final)


def override(payout: Payout, amount: Decimal | None, reason: str | None, by) -> None:
    """Set (or, with no amount, clear) the operator's final figure for one rider's cycle."""
    if amount is None:
        payout.override_reason = payout.overridden_by = None
    else:
        payout.gross, payout.override_reason, payout.overridden_by = money(amount), reason, by
    settle(payout)
    db.session.commit()


def final_settlement(rider: Rider) -> list[Payout]:
    """An exit: the last cycle of each frequency the rider is paid in, to the exit date, with every liability netted.
    Each settlement is locked at once so it can be paid without waiting for its period to close."""
    frequencies = sorted({link.client.frequency for link in rider.client_links}) or ["monthly"]
    out = []
    for frequency in frequencies:
        period = period_for(rider.market, rider.exit_date, frequency)
        if period.closed_at:
            continue
        calculate(period, [rider.id], final=True)
        payout = db.session.scalar(sa.select(Payout).where(Payout.period_id == period.id, Payout.rider_id == rider.id))
        if payout:
            payout.locked_at = utcnow()
            out.append(payout)
    db.session.commit()
    return out


def close(period: PayoutPeriod) -> None:
    period.closed_at = utcnow()
    db.session.commit()
