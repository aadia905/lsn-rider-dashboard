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


MAX_MONEY = Decimal("99999999.99")  # the money columns are Numeric(10, 2)


def compute(card: RateCard, figures: Mapping[str, Decimal]) -> Result:
    """One client's cycle on one card: each rule's formula on the figures, then the minimum guarantee as a floor.
    The rules are added unrounded and the line is rounded once; each rule's shown amount is the change in the rounded
    running total, so the shown amounts add up to the line exactly (each within a cent of its own value)."""
    parts, earned, on_top, running = [], Decimal(0), Decimal(0), Decimal(0)
    for rule in card.rules:
        try:
            amount = evaluate(rule.formula, figures)
        except FormulaError as e:
            raise RuleError(rule.label, e) from None
        if abs(amount) > MAX_MONEY:
            raise RuleError(rule.label, FormulaError("This rule gives more than the system can pay on one line (99,999,999.99)."))
        parts.append((rule.label, money(running + amount) - money(running)))
        running += amount
        if rule.after_mg:
            on_top += amount
        else:
            earned += amount
    orders, days = figures.get("orders", 0), figures.get("days", 0)
    qualifies = days >= card.mg_min_days and (card.mg_min_orders is None or orders >= card.mg_min_orders)
    mg = money(card.minimum_guarantee) if qualifies else Decimal(0)
    payable = money(max(max(earned, mg) + on_top, mg, Decimal(0)))  # penalties never take a line below the MG, or below zero
    if payable > MAX_MONEY:
        raise FormulaError("The rules add up to more than the system can pay on one line (99,999,999.99).")
    rules_total = max(money(earned + on_top), Decimal(0))
    return Result(parts, earned, mg, mg > 0 and payable > rules_total, payable)  # no "MG applied" when there is no MG to apply


def card_for(rider: Rider, link: RiderClient, period: PayoutPeriod) -> RateCard | None:
    """The card in force on the cycle's first day: the rider's store's own card if there is one, else the client-wide one.
    With no card in force that day, the earliest card starting inside the cycle covers the whole cycle (a client's first
    card); a card replacing another mid-cycle still applies from the next cycle."""
    match = sa.select(RateCard).where(RateCard.market == period.market, RateCard.client_id == link.client_id, RateCard.mode == rider.mode,
                                      sa.or_(RateCard.store.is_(None), RateCard.store == link.store))
    return db.session.scalar(match.where(
        RateCard.effective_from <= period.start_date,
        sa.or_(RateCard.effective_to.is_(None), RateCard.effective_to >= period.start_date),
    ).order_by(RateCard.store.is_(None)).limit(1)) or db.session.scalar(match.where(
        RateCard.effective_from.between(period.start_date, period.end_date),
    ).order_by(RateCard.effective_from, RateCard.store.is_(None)).limit(1))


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


def leave_days(rider_id, start: date, end: date) -> tuple[set[date], int]:
    """(the paid leave days, the number of unpaid leave days) of approved leave inside start..end."""
    paid, unpaid = set(), 0
    for leave in db.session.scalars(sa.select(Leave).where(Leave.rider_id == rider_id, Leave.status == "approved",
                                                           Leave.start_date <= end, Leave.end_date >= start)):
        first, last = max(leave.start_date, start), min(leave.end_date, end)
        days = {first + timedelta(days=i) for i in range((last - first).days + 1)}
        if leave.paid:
            paid |= days
        else:
            unpaid += len(days)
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


def _build(period: PayoutPeriod, rider: Rider, final: bool) -> tuple[Payout | None, list[str]]:
    """A fresh payout for one rider (None when no client of this frequency has a card in force), and the names of the
    rider's clients of this frequency that have no card in force, whose figures are not paid."""
    if rider.status == "absconded" and not final:
        return None, []  # paid only through a final settlement, which nets the frozen loans
    cut = final or rider.status == "exited"  # an exited rider is paid to the exit date, never for a later stray order
    end = min(period.end_date, rider.exit_date) if cut and rider.exit_date else period.end_date
    if end < period.start_date and not final:
        return None, []
    cycle_days = (period.end_date - period.start_date).days + 1
    # fixed amounts are paid from the join date (or the cycle start) to the exit date (a final settlement) or cycle end
    share_start = max(period.start_date, rider.deployment_date or period.start_date)
    paid_leave, unpaid_leave = leave_days(rider.id, share_start, end)
    worked = {}  # client id -> the days the rider had orders for that client
    for client_id, day in db.session.execute(sa.select(DailyOrders.client_id, DailyOrders.order_date).distinct().where(
            DailyOrders.rider_id == rider.id, DailyOrders.order_date.between(period.start_date, end))):
        worked.setdefault(client_id, set()).add(day)
    all_days = set().union(*worked.values())
    worked_share = Decimal(max((end - share_start).days + 1, 0)) / cycle_days
    fixed_share = max(worked_share - Decimal(unpaid_leave) / cycle_days, Decimal(0))
    # paid leave counts as days present for one client's MG only: the one worked most days this cycle, else the first linked
    links = rider.client_links
    leave_client = max((link for link in links if link.client.frequency == period.frequency),
                       key=lambda link: len(worked.get(link.client_id, ())), default=None)
    lines = []
    no_card = [] if links or period.frequency == "weekly" else ["no rate card name linked"]
    for link in links:
        if link.client.frequency != period.frequency:
            continue
        card = card_for(rider, link, period)
        if card is None:
            no_card.append(link.client.name)
            continue
        present = worked.get(link.client_id, set()) | (paid_leave if link is leave_client else set())
        days = min(len(present), cycle_days)
        f = figures(rider, link.client_id, period.start_date, end, days, fixed_share)
        try:
            r = compute(card, f)
        except FormulaError as e:
            raise FormulaError(f"{rider.full_name}: {link.client.name}, {MODES[card.mode]} card from {card.effective_from:%d %b %Y}, {e}") from None
        detail = [{"label": label, "amount": str(amount)} for label, amount in r.parts]
        if raised := r.payable - sum((amount for _, amount in r.parts), Decimal(0)):  # shown, so the amounts add up to the line
            detail.append({"label": "Minimum guarantee top-up" if r.mg_applied else "Floored at 0", "amount": str(raised)})
        lines.append(PayoutLine(client_id=link.client_id, rate_card_id=card.id, orders=int(f["orders"]), days=days,
                                mg_applied=r.mg_applied, amount=r.payable, rule_detail=detail))
    if not lines:
        return None, no_card
    total = sum((line.amount for line in lines), Decimal(0))
    if total > MAX_MONEY:
        raise FormulaError(f"{rider.full_name}: the rate cards add up to more than the system can pay (99,999,999.99).")
    return Payout(period_id=period.id, rider_id=rider.id, orders=sum(line.orders for line in lines),
                  attendance_days=min(len(all_days | paid_leave), cycle_days), calculated=total, gross=total, net=total, lines=lines,
                  final=final), no_card


def calculate(period: PayoutPeriod, rider_ids=None, final: bool = False) -> str | None:
    """Rebuild the payouts of an open cycle (all riders with pay in it, or just `rider_ids`). Overrides survive; locked
    final settlements and payouts already sent to the bank are left alone. Returns a note for the operator, or None. A
    rule that can't be worked out (a divide by zero) stops the whole run, writes nothing, and the note names the rider,
    client and rule."""
    try:
        return _recalculate(period, rider_ids, final)
    except FormulaError as e:
        return str(e)


SENT = ("sent", "resolved")  # the money has left (or was paid another way): the payout is kept as it was


def _recalculate(period: PayoutPeriod, rider_ids, final: bool) -> str | None:
    """calculate(), but a failing rule raises FormulaError (after rolling back) instead of returning the note.
    The rollback discards anything the caller has not committed: commit your own changes before calling."""
    if period.closed_at:
        return "This period is closed. Its figures can't change."
    old = sa.select(Payout).where(Payout.period_id == period.id)
    if rider_ids is not None:
        old = old.where(Payout.rider_id.in_(rider_ids))
    old_rows = db.session.scalars(old).all()
    keep = {p.rider_id for p in old_rows if p.locked_at or p.transfer_status in SENT}
    riders = sa.select(Rider).where(Rider.market == period.market)
    if rider_ids is not None:
        riders = riders.where(Rider.id.in_(rider_ids))
    else:  # paid riders, and anyone with figures or a payout in the cycle: an exit or a status change never loses earned pay
        riders = riders.where(sa.or_(
            Rider.status.in_(PAID_STATUSES),
            Rider.id.in_(sa.select(DailyOrders.rider_id).where(DailyOrders.order_date.between(period.start_date, period.end_date))),
            Rider.id.in_([p.rider_id for p in old_rows])))
    riders = db.session.scalars(riders.order_by(Rider.full_name)).all()
    carried = {p.rider_id: (p.gross, p.override_reason, p.overridden_by, p.transfer_status, p.transfer_note)
               for p in old_rows if p.rider_id not in keep}
    for row in old_rows:
        if row.rider_id not in keep:
            db.session.delete(row)
    db.session.flush()
    missing = []
    for rider in riders:
        if rider.id in keep:
            continue
        try:
            payout, no_card = _build(period, rider, final)
        except FormulaError:  # nothing is written: the earlier payouts of this cycle stay as they were
            db.session.rollback()
            raise
        missing += [f"{rider.full_name} ({name})" for name in no_card]
        if payout is None:
            continue
        if rider.id in carried:
            gross, reason, by, payout.transfer_status, payout.transfer_note = carried[rider.id]
            if reason:
                payout.gross, payout.override_reason, payout.overridden_by = gross, reason, by
        db.session.add(payout)
        ledger.apply(payout, rider, period, final)
        db.session.flush()  # the next rider's ledger must see this one's deductions
    db.session.commit()
    if missing:
        shown = ", ".join(missing[:5]) + (f" and {len(missing) - 5} more" if len(missing) > 5 else "")
        return (f"No rate card in force for {period.label} for {shown}: those orders weren't paid "
                f"(check the rate card names and mode, or add a card).")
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
    If that cycle is already closed (its pay was final), the settlement goes in the next open cycle, with nothing more
    earned, so what the rider still owes is netted there. Each settlement is locked at once so it can be paid without
    waiting for its period to close. A card rule that can't be worked out raises FormulaError naming the rider, client
    and rule, and nothing is locked."""
    frequencies = sorted({link.client.frequency for link in rider.client_links}) or ["monthly"]
    out = []
    for frequency in frequencies:
        period = period_for(rider.market, rider.exit_date, frequency)
        while period.closed_at:
            period = period_for(rider.market, period.end_date + timedelta(days=1), frequency)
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
