"""Payouts: what LSN owes a rider for a cycle, one line per client, then the deductions engine.

Per client: find the card in force on the cycle's first day for the market, client, mode and store -> sum that
client's figures (orders, hours, km and any extra column) -> run each of the card's rules on them -> the rules counting
towards the MG are what the rider earned; if the rider met the MG rule and earned less, the MG instead -> add the
rules paid on top of the MG (incentives), never going below the MG or zero. The lines add up to the calculated figure;
an operator may replace it with a typed figure and a reason. Then
`ledger.apply` takes the deductions. Clients are paid weekly or monthly; each cycle covers that frequency's clients.
"""

import calendar
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from . import ledger
from .formulas import FormulaError, evaluate
from .models import (MODES, PAID_STATUSES, DailyOrders, Leave, Payout, PayoutLine, PayoutPeriod, RateCard, Rider, RiderClient, db,
                     utcnow)

CENT = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Result:
    parts: list[tuple[str, Decimal]]  # (rule label, amount), in the card's order
    earned: Decimal
    mg: Decimal  # the guarantee the rider qualified for, else 0
    mg_applied: bool
    payable: Decimal


class RuleError(FormulaError):
    def __init__(self, label: str, error: FormulaError):
        super().__init__(f"{label}: {error}")


def compute(card: RateCard, figures: Mapping[str, Decimal]) -> Result:
    """One client's cycle on one card: each rule's formula on the figures, then the minimum guarantee as a floor."""
    parts, earned, on_top = [], Decimal(0), Decimal(0)
    for rule in card.rules:
        try:
            amount = money(evaluate(rule.formula, figures))
        except FormulaError as e:
            raise RuleError(rule.label, e) from None
        parts.append((rule.label, amount))
        if rule.after_mg:
            on_top += amount
        else:
            earned += amount
    orders, days = figures.get("orders", 0), figures.get("days", 0)
    qualifies = days >= card.mg_min_days and (card.mg_min_orders is None or orders >= card.mg_min_orders)
    mg = money(card.minimum_guarantee) if qualifies else Decimal(0)
    payable = max(max(earned, mg) + on_top, mg, Decimal(0))  # penalties never take a line below the MG, or below zero
    return Result(parts, earned, mg, mg > 0 and payable > max(earned + on_top, 0), payable)  # no "MG applied" when there is no MG to apply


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


def figures(rider: Rider, client_id, start: date, end: date, days: int, share: Decimal) -> dict[str, Decimal]:
    """What the rules read for one rider and client over start..end: summed orders, hours and extra columns, plus days
    present and the share of a fixed amount earned."""
    out, orders, hours = {}, Decimal(0), Decimal(0)
    for row in db.session.scalars(sa.select(DailyOrders).where(DailyOrders.rider_id == rider.id, DailyOrders.client_id == client_id,
                                                               DailyOrders.order_date.between(start, end))):
        orders += row.orders
        hours += row.hours or 0
        for name, value in (row.figures or {}).items():
            out[name] = out.get(name, Decimal(0)) + Decimal(value)
    return out | {"orders": orders, "hours": hours, "days": Decimal(days), "share": share}


def _build(period: PayoutPeriod, rider: Rider, final: bool) -> Payout | None:
    """A fresh payout for one rider, or None when no client of this frequency has a card in force."""
    end = min(period.end_date, rider.exit_date) if final and rider.exit_date else period.end_date
    cycle_days = (period.end_date - period.start_date).days + 1
    paid_leave, unpaid_leave = leave_days(rider.id, period.start_date, end)
    present_days = dict(db.session.execute(
        sa.select(DailyOrders.client_id, sa.func.count(sa.distinct(DailyOrders.order_date)))
        .where(DailyOrders.rider_id == rider.id, DailyOrders.order_date.between(period.start_date, end))
        .group_by(DailyOrders.client_id)
    ).all())
    all_days = db.session.scalar(sa.select(sa.func.count(sa.distinct(DailyOrders.order_date))).where(
        DailyOrders.rider_id == rider.id, DailyOrders.order_date.between(period.start_date, end))) or 0
    worked_share = Decimal((end - period.start_date).days + 1) / cycle_days  # a final settlement pays fixed amounts to the exit date
    fixed_share = max(worked_share - Decimal(unpaid_leave) / cycle_days, Decimal(0))
    lines = []
    for link in rider.client_links:
        if link.client.frequency != period.frequency:
            continue
        card = card_for(rider, link, period)
        if card is None:
            continue
        days = min(present_days.get(link.client_id, 0) + paid_leave, cycle_days)  # paid leave counts as days present for the MG
        f = figures(rider, link.client_id, period.start_date, end, days, fixed_share)
        try:
            r = compute(card, f)
        except RuleError as e:
            raise FormulaError(f"{rider.full_name}: {link.client.name}, {MODES[card.mode]} card from {card.effective_from:%d %b %Y}, {e}") from None
        lines.append(PayoutLine(client_id=link.client_id, rate_card_id=card.id, orders=int(f["orders"]), days=days,
                                mg_applied=r.mg_applied, amount=r.payable,
                                rule_detail=[{"label": label, "amount": str(amount)} for label, amount in r.parts]))
    if not lines:
        return None
    total = sum((line.amount for line in lines), Decimal(0))
    return Payout(period_id=period.id, rider_id=rider.id, orders=sum(line.orders for line in lines),
                  attendance_days=min(all_days + paid_leave, cycle_days), calculated=total, gross=total, net=total, lines=lines,
                  final=final)


def calculate(period: PayoutPeriod, rider_ids=None, final: bool = False) -> str | None:
    """Rebuild the payouts of an open cycle (all paid riders, or just `rider_ids`). Overrides survive; locked final
    settlements are left alone. Returns a note for the operator, or None. A rule that can't be worked out (a divide by
    zero) stops the whole run, writes nothing, and the note names the rider, client and rule."""
    try:
        return _recalculate(period, rider_ids, final)
    except FormulaError as e:
        return str(e)


def _recalculate(period: PayoutPeriod, rider_ids, final: bool) -> str | None:
    """calculate(), but a failing rule raises FormulaError (after rolling back) instead of returning the note.
    The rollback discards anything the caller has not committed: commit your own changes before calling."""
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
        try:
            payout = _build(period, rider, final)
        except FormulaError:  # nothing is written: the earlier payouts of this cycle stay as they were
            db.session.rollback()
            raise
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
    Each settlement is locked at once so it can be paid without waiting for its period to close. A card rule that
    can't be worked out raises FormulaError naming the rider, client and rule, and nothing is locked."""
    frequencies = sorted({link.client.frequency for link in rider.client_links}) or ["monthly"]
    out = []
    for frequency in frequencies:
        period = period_for(rider.market, rider.exit_date, frequency)
        if period.closed_at:
            continue
        _recalculate(period, [rider.id], final=True)  # a failing rule raises: nothing of this exit is locked
        payout = db.session.scalar(sa.select(Payout).where(Payout.period_id == period.id, Payout.rider_id == rider.id))
        if payout:
            payout.locked_at = utcnow()
            out.append(payout)
    db.session.commit()
    return out


def close(period: PayoutPeriod) -> None:
    period.closed_at = utcnow()
    db.session.commit()
