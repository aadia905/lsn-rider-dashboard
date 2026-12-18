"""How every dirham is worked out. Same order of steps every time (design: Calculation rules):

1 Collect inputs: orders, attendance, client timesheets. Runs settle in date order.
2 Fixed salary: card salary x days present / working days, per client.
3 Per-order earnings: the card's rate by mode (flat, or the bucket the store's average orders per day lands in) plus the
  fuel surcharge; a store card overrides the client card.
4 Minimum guarantee: top-up = MG less variable pay, never below zero, once the qualifying days are met.
5 Incentives: each conditional incentive the rider qualified for.
6 Gross: summed across clients into one payout, keeping the split.
7 Deductions: in head priority, within each head's limit, all together within 50% of the wage and above the net floor.
8 Net and carry: what did not fit stays in the liability book. Net goes to the bank file and the payslip.

The money functions (`price_card`, `deduct`, `fuel_surcharge`, `bucket_rate`) are pure, so tests can check them against
the vendor billing sheet and the design's deduction calculator.
"""

import calendar
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from . import compliance, settings
from .models import (ZERO, Client, ClientOrder, DailyActivity, DeductionHead, FuelPrice, LeaveRequest, LiabilityItem, Payout, PayoutDeduction,
                     PayoutLine, PayoutPeriod, RateCard, Rider, RiderClient, db, utcnow)

CENT = Decimal("0.01")
BILLABLE = ("COMPLETED", "RTO_DELIVERED")  # cancelled orders and orders with no rider are never paid or billed


def money(value) -> Decimal:
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


# --- Rate cards -----------------------------------------------------------------------------

def fuel_surcharge(base_rate: Decimal, percent: Decimal | None, baseline: Decimal | None, price: Decimal | None) -> Decimal:
    """Per order: base rate x fuel component % x (price now - baseline) / baseline, to 2 places; nil at or below baseline."""
    if percent is None or not baseline or price is None or price <= baseline:
        return ZERO
    return money(base_rate * percent / 100 * (price - baseline) / baseline)


def bucket_rate(buckets: list[tuple[int, Decimal]], opd: Decimal) -> Decimal:
    """The rate of the last bucket whose 'from' is at or below the average orders per day (a spreadsheet MATCH type 1)."""
    rate = ZERO
    for start, value in sorted(buckets):
        if opd >= start:
            rate = value
    return rate


@dataclass
class Earned:
    lines: list[tuple[str, str, Decimal]] = field(default_factory=list)  # (kind, label, amount)

    @property
    def total(self) -> Decimal:
        return sum((a for _, _, a in self.lines), ZERO)


def card_rate(card: RateCard, opd: Decimal) -> Decimal:
    return card.per_order_rate if card.rate_kind == "flat" else bucket_rate([(b.min_opd, b.rate) for b in card.buckets], opd)


def order_lines(card: RateCard, orders: int, opd: Decimal, fuel_price: Decimal | None, prefix: str = "") -> list[tuple[str, str, Decimal]]:
    """Step 3 for one delivered mode: orders x the card's rate (flat, or the bucket its orders a day land in), then fuel."""
    if not orders:
        return []
    rate = card_rate(card, opd)
    lines = [("orders", f"{prefix}{orders} orders × {rate:.2f}", money(orders * rate))]
    surcharge = fuel_surcharge(rate, card.fuel_percent, card.fuel_baseline, fuel_price)
    if surcharge:
        lines.append(("fuel", f"{prefix}Fuel surcharge, {orders} × {surcharge:.2f}", money(orders * surcharge)))
    return lines


def price_card(card: RateCard, orders: int, days_present: int, working_days: int, opd: Decimal, fuel_price: Decimal | None,
               other_modes: list[tuple[str, str, Decimal]] = (), other_orders: int = 0) -> Earned:
    """Steps 2 to 5 for one client on the rider's own card. Orders delivered in another mode are priced on that mode's card
    (`other_modes`, already priced) and count towards the guarantee and the order milestone."""
    out = Earned()
    if card.fixed_salary:
        days = min(days_present, working_days)
        out.lines.append(("fixed", f"Fixed salary, {days} of {working_days} days", money(card.fixed_salary * days / working_days)))
    out.lines += order_lines(card, orders, opd, fuel_price)
    out.lines += list(other_modes)
    variable = sum((a for k, _, a in out.lines if k in ("orders", "fuel")), ZERO)
    orders += other_orders
    if card.mg_amount and days_present >= card.mg_qualifying_days and variable < card.mg_amount:
        out.lines.append(("mg", f"Minimum guarantee top-up to {card.mg_amount:.2f}", money(card.mg_amount - variable)))
    if card.attendance_incentive and days_present >= card.attendance_target_days:
        out.lines.append(("incentive", f"Attendance incentive, {days_present} of {card.attendance_target_days} days",
                          money(card.attendance_incentive)))
    if card.milestone_bonus and card.milestone_orders and orders >= card.milestone_orders:
        out.lines.append(("incentive", f"Order milestone, {card.milestone_orders} orders", money(card.milestone_bonus)))
    return out


def card_for(client_id, mode: str, store: str | None, day: date, side: str = "pay") -> RateCard | None:
    """The active card in force on `day`: a card for the rider's store beats the client-wide card; the latest version wins."""
    cards = db.session.scalars(sa.select(RateCard).where(
        RateCard.client_id == client_id, RateCard.mode == mode, RateCard.side == side, RateCard.status == "active",
        RateCard.effective_from <= day,
        sa.or_(RateCard.store.is_(None), RateCard.store == store),
    )).all()
    return max(cards, key=lambda c: (c.store is not None, c.effective_from, c.version), default=None)


def fuel_price(market: str, day: date) -> Decimal | None:
    row = db.session.get(FuelPrice, (market, day.replace(day=1)))
    return row.price if row else None


def store_opd(client_id, store: str | None, mode: str, start: date, end: date) -> Decimal:
    """Average orders per day for one mode at one store over the cycle; each mode is bucketed on its own (vendor sheet).

    Order files say which mode delivered each order, and pay follows that; clients that send timesheets only are counted
    by the rider's own mode."""
    days = (end - start).days + 1
    if _has_order_file(client_id, start, end):
        return Decimal(db.session.scalar(sa.select(sa.func.count(ClientOrder.id)).where(
            ClientOrder.client_id == client_id, ClientOrder.store == store, ClientOrder.mode == mode,
            ClientOrder.order_date.between(start, end)))) / days
    total = db.session.scalar(
        sa.select(sa.func.coalesce(sa.func.sum(DailyActivity.orders_count), 0)).join(Rider)
        .where(DailyActivity.client_id == client_id, DailyActivity.store == store, Rider.mode == mode,
               DailyActivity.work_date.between(start, end)))
    return Decimal(total) / days


def _has_order_file(client_id, start: date, end: date) -> bool:
    return db.session.scalar(sa.select(ClientOrder.id).where(ClientOrder.client_id == client_id,
                                                             ClientOrder.order_date.between(start, end)).limit(1)) is not None


def orders_by_store_mode(rider: Rider, client_id, start: date, end: date) -> dict[tuple[str | None, str], int]:
    """The rider's billable orders in the cycle by the store and the mode that delivered them; timesheet-only clients: the
    timesheet's orders per store, all in the rider's own mode."""
    if not _has_order_file(client_id, start, end):
        rows = db.session.execute(sa.select(DailyActivity.store, sa.func.sum(DailyActivity.orders_count)).where(
            DailyActivity.rider_id == rider.id, DailyActivity.client_id == client_id, DailyActivity.work_date.between(start, end))
            .group_by(DailyActivity.store)).all()
        return {(s, rider.mode): int(n) for s, n in rows if n}
    rows = db.session.execute(sa.select(ClientOrder.store, ClientOrder.mode, sa.func.count(ClientOrder.id)).where(
        ClientOrder.rider_id == rider.id, ClientOrder.client_id == client_id, ClientOrder.order_date.between(start, end))
        .group_by(ClientOrder.store, ClientOrder.mode)).all()
    return {(s, m): n for s, m, n in rows}


def client_earnings(rider: Rider, client: Client, store: str | None, start: date, end: date, cycle_end: date, present: int,
                    working: int, price: Decimal | None, override: RateCard | None = None,
                    side: str = "pay") -> tuple[Earned, list[str]]:
    """Steps 2 to 5 for one rider and one client: the engine payroll uses and "Test on last week" previews with.

    `store` is the rider's main store: its card for the rider's own mode carries fixed pay, the guarantee and incentives.
    Every other order is priced on the card for the store and mode that delivered it, bucketed on that store's own
    orders a day, and counts towards the guarantee and the milestone.
    `override` stands in for the card in force for its own mode and scope (a draft being tested). `side` bill prices the same
    work on the client's billing cards instead."""
    flags: list[str] = []

    def card_of(mode: str, at: str | None) -> RateCard | None:
        if (override is not None and override.client_id == client.id and override.side == side and override.mode == mode
                and override.store in (None, at)):
            current = card_for(client.id, mode, at, start, side)
            if override.store is not None or current is None or current.store is None:
                return override  # a store card always wins; a client card wins unless a store card is in force
            return current
        return card_for(client.id, mode, at, start, side)

    counts = orders_by_store_mode(rider, client.id, start, end)
    other, other_orders = [], 0
    for (at, mode), n in sorted(counts.items(), key=lambda kv: (kv[0][0] != store, kv[0][0] or "", kv[0][1])):
        if (at, mode) == (store, rider.mode):
            continue
        where = f" at {at or 'no store'}" if at != store else ""
        card = card_of(mode, at)
        if card is None:
            flags.append(f"No {mode} rate set for {client.name}{where}")
            continue
        prefix = (f"At {at or 'no store'}: " if at != store else "") + (f"As {mode}: " if mode != rider.mode else "")
        other += order_lines(card, n, store_opd(client.id, at, mode, start, cycle_end), price, prefix=prefix)
        other_orders += n
    own = card_of(rider.mode, store)
    own_orders = counts.get((store, rider.mode), 0)
    if own is None:
        if own_orders or present:
            flags.append(f"No {rider.mode} rate set for {client.name}")
        return Earned(lines=other), flags
    return price_card(own, own_orders, present, working, store_opd(client.id, store, rider.mode, start, cycle_end), price,
                      other, other_orders), flags


def main_store(rows: list[DailyActivity], link) -> tuple[str | None, list[str]]:
    """The store the rider worked most in the cycle (its card carries fixed pay, the guarantee and incentives), and the others."""
    counts = Counter(r.store for r in rows if r.present or r.orders_count)
    if not counts:
        return (rows[0].store if rows else link.store if link else None), []
    ranked = [s for s, _ in counts.most_common()]
    return ranked[0], [s or "no store" for s in ranked[1:]]


# --- Deductions -----------------------------------------------------------------------------

DEFAULT_HEADS = [  # code, name, priority, basis, cap kind, cap value, consent, schedule (design: Rider pay rules)
    ("court", "Court-ordered debt", 1, "listed", "wage_pct", "25", "Court order", "Until cleared"),
    ("penalty", "Violation penalty", 2, "listed", "wage_pct", "5", "—", "Once"),
    ("overpayment", "Overpayment recovery", 3, "listed", "wage_pct", "20", "—", "Once"),
    ("loan", "Loan instalment", 4, "listed", "total_only", "0", "Written", "Monthly, after 30-day moratorium"),
    ("damage", "Damage to company property", 5, "listed", "wage_days", "5", "—", "Once, or split"),
    ("fine", "Traffic fine", 90, "not_listed", "total_only", "0", "To decide", "Held until decided"),
    ("sim", "SIM", 91, "not_listed", "total_only", "0", "To decide", "Held until decided"),
    ("accommodation", "Accommodation", 92, "not_listed", "total_only", "0", "To decide", "Held until decided"),
    ("visa", "Visa or recruitment cost", 99, "not_allowed", "total_only", "0", "—", "Switched off"),
]


def heads(market: str) -> list[DeductionHead]:
    """The market's heads in priority order, made from the defaults on first use."""
    have = {h.code: h for h in db.session.scalars(sa.select(DeductionHead).where(DeductionHead.market == market))}
    for code, name, prio, basis, kind, cap, consent, schedule in DEFAULT_HEADS:
        if code not in have:
            have[code] = DeductionHead(market=market, code=code, name=name, priority=prio, legal_basis=basis, cap_kind=kind,
                                       cap_value=Decimal(cap), consent=consent, schedule=schedule)
            db.session.add(have[code])
    db.session.flush()
    return sorted(have.values(), key=lambda h: (h.priority, h.name))


def head_cap(head: DeductionHead, wage: Decimal, frequency: str) -> Decimal | None:
    if head.cap_kind == "wage_pct":
        return wage * head.cap_value / 100
    if head.cap_kind == "wage_days":
        return wage / (7 if frequency == "weekly" else 30) * head.cap_value
    return None


@dataclass
class Ask:
    head: DeductionHead
    name: str
    asked: Decimal
    liability: LiabilityItem | None = None
    held_reason: str | None = None  # set: shown on the payslip, never taken


@dataclass
class Taken:
    ask: Ask
    taken: Decimal
    carried: Decimal
    held: bool


def deduct(wage: Decimal, floor: Decimal, total_pct: Decimal, frequency: str, asks: list[Ask]) -> list[Taken]:
    """Step 7, exactly as the design's calculator: in priority order, each head within its limit, and the room left is
    the smaller of (total % of wage - taken) and (wage - floor - taken). What is left over is carried."""
    taken_total, used, out = ZERO, {}, []
    for ask in sorted(asks, key=lambda a: (a.head.priority, a.head.name)):
        if ask.head.legal_basis != "listed" or ask.held_reason:
            out.append(Taken(ask, ZERO, ZERO, True))
            continue
        room = max(ZERO, min(wage * total_pct / 100 - taken_total, wage - floor - taken_total))
        limit = head_cap(ask.head, wage, frequency)
        head_room = ask.asked if limit is None else max(ZERO, limit - used.get(ask.head.code, ZERO))
        take = money(min(ask.asked, head_room, room))
        used[ask.head.code] = used.get(ask.head.code, ZERO) + take
        taken_total += take
        out.append(Taken(ask, take, money(ask.asked - take), False))
    return out


def floor_for(market: str, frequency: str) -> Decimal:
    monthly = settings.number(market, "net_floor_monthly")
    return monthly if frequency == "monthly" else money(monthly * 7 / 30)


def asks_for(rider: Rider, period: PayoutPeriod, by_code: dict[str, DeductionHead]) -> list[Ask]:
    """What the liability book asks of this cycle."""
    out = []
    days_in_month = calendar.monthrange(period.end_date.year, period.end_date.month)[1]
    for item in db.session.scalars(sa.select(LiabilityItem).where(
            LiabilityItem.rider_id == rider.id, LiabilityItem.status == "active", LiabilityItem.outstanding > 0,
            LiabilityItem.start_date <= period.end_date).order_by(LiabilityItem.created_at)):
        head = by_code.get(item.head_code) or by_code["penalty"]
        if item.start_date + timedelta(days=item.moratorium_days) > period.end_date:
            continue  # still in its moratorium
        if item.monthly_instalment:
            part = item.monthly_instalment if period.frequency == "monthly" else money(item.monthly_instalment * 7 / days_in_month)
            label = f"{item.description}, instalment" + ("" if period.frequency == "monthly" else
                                                            f" ({item.monthly_instalment:.0f} × 7 ÷ {days_in_month})")
            asked = min(part, item.outstanding)
        else:
            label, asked = item.description, item.outstanding
        held = None
        if head.legal_basis == "not_listed":
            held = "Held until legal decides"
        elif head.legal_basis == "not_allowed":
            held = "Not allowed by law"
        elif head.code == "loan" and not item.consent_on_file:
            held = "No written consent on file"
        out.append(Ask(head, label, asked, item, held))
    return out


# --- Runs -----------------------------------------------------------------------------------

def period_bounds(frequency: str, day: date) -> tuple[date, date]:
    if frequency == "weekly":  # Monday to Sunday
        start = day - timedelta(days=day.weekday())
        return start, start + timedelta(days=6)
    start = day.replace(day=1)
    return start, start.replace(day=calendar.monthrange(start.year, start.month)[1])


def period_for(market: str, frequency: str, day: date) -> PayoutPeriod:
    start, end = period_bounds(frequency, day)
    period = db.session.scalar(sa.select(PayoutPeriod).where(
        PayoutPeriod.market == market, PayoutPeriod.frequency == frequency, PayoutPeriod.start_date == start))
    if period is None:
        period = PayoutPeriod(market=market, frequency=frequency, start_date=start, end_date=end)
        db.session.add(period)
        db.session.flush()
    return period


PAID_STATUSES = ("active", "on_hold", "absconded", "exited")


def _riders(period: PayoutPeriod) -> list[Rider]:
    """Riders with a client on this run's frequency, or who worked for one in the cycle."""
    on_freq = sa.select(Client.id).where(Client.market == period.market, Client.pay_frequency == period.frequency)
    linked = sa.select(RiderClient.rider_id).where(RiderClient.client_id.in_(on_freq))
    worked = sa.select(DailyActivity.rider_id).where(DailyActivity.client_id.in_(on_freq),
                                                     DailyActivity.work_date.between(period.start_date, period.end_date))
    return db.session.scalars(sa.select(Rider).where(
        Rider.market == period.market, Rider.status.in_(PAID_STATUSES), sa.or_(Rider.id.in_(linked), Rider.id.in_(worked)),
        sa.or_(Rider.exit_date.is_(None), Rider.exit_date >= period.start_date)).order_by(Rider.staff_id)).all()


def _paid_leave_days(rider: Rider, start: date, end: date) -> int:
    days = 0
    for leave in db.session.scalars(sa.select(LeaveRequest).where(
            LeaveRequest.rider_id == rider.id, LeaveRequest.status == "approved", LeaveRequest.paid,
            LeaveRequest.start_date <= end, LeaveRequest.end_date >= start)):
        days += (min(end, leave.end_date) - max(start, leave.start_date)).days + 1
    return days


def _on_unpaid_leave(rider: Rider, start: date, end: date) -> bool:
    return bool(db.session.scalar(sa.select(LeaveRequest.id).where(
        LeaveRequest.rider_id == rider.id, LeaveRequest.status == "approved", ~LeaveRequest.paid,
        LeaveRequest.start_date <= end, LeaveRequest.end_date >= start).limit(1)))


def pay_rider(rider: Rider, period: PayoutPeriod, by_code: dict[str, DeductionHead], gate) -> Payout:
    """Steps 1 to 8 for one rider in one run."""
    payout = Payout(period_id=period.id, rider_id=rider.id, gross=ZERO, net=ZERO)
    flags = []
    clients = db.session.scalars(sa.select(Client).where(Client.market == period.market, Client.pay_frequency == period.frequency)
                                 .order_by(Client.name)).all()
    links = {link.client_id: link for link in rider.client_links}
    last_day = min(period.end_date, rider.exit_date or period.end_date)  # an exited rider is paid to the last day
    paid_leave = _paid_leave_days(rider, period.start_date, last_day)
    price = fuel_price(period.market, period.start_date)
    for client in clients:
        rows = db.session.scalars(sa.select(DailyActivity).where(
            DailyActivity.rider_id == rider.id, DailyActivity.client_id == client.id,
            DailyActivity.work_date.between(period.start_date, last_day))).all()
        if not rows and client.id not in links:
            continue
        store, _ = main_store(rows, links.get(client.id))
        present = sum(r.present for r in rows) + (paid_leave if client.id in links else 0)
        if any(r.reconciliation == "disputed" for r in rows):
            flags.append("Hours disputed")
        working = client.working_days_week if period.frequency == "weekly" else client.working_days_month
        earned, missing = client_earnings(rider, client, store, period.start_date, last_day, period.end_date, present, working, price)
        flags += missing
        for kind, label, amount in earned.lines:
            payout.lines.append(PayoutLine(client_name=client.name + (f" · {store}" if store else ""), kind=kind, label=label,
                                           amount=amount))
        if any(kind == "mg" for kind, _, _ in earned.lines):
            flags.append("MG top-up")
    payout.gross = sum((ln.amount for ln in payout.lines), ZERO)
    if gate.payout == "held":
        payout.held, payout.bank_status = True, "held"
        flags.insert(0, f"Held: {gate.payout_reason}")
    else:
        if gate.payout == "protected":
            flags.append(f"Protected: {gate.payout_reason}")
        taken = deduct(payout.gross, floor_for(period.market, period.frequency),
                       settings.number(period.market, "deduction_total_pct"), period.frequency, asks_for(rider, period, by_code))
        for t in taken:
            remaining = t.ask.liability.outstanding - t.taken if t.ask.liability else None
            payout.deductions.append(PayoutDeduction(
                name=t.ask.name + (f" ({t.ask.held_reason})" if t.ask.held_reason else ""), head_code=t.ask.head.code,
                liability_id=t.ask.liability.id if t.ask.liability else None, asked=money(t.ask.asked), amount=t.taken,
                carried=t.carried, held=t.held, remaining_after=remaining))
            if t.held and t.ask.head.code == "fine":
                flags.append("Fine held for legal")
    payout.net = payout.gross - sum((d.amount for d in payout.deductions), ZERO)
    if not payout.lines and _on_unpaid_leave(rider, period.start_date, period.end_date):
        flags.append("On unpaid leave")
    payout.flag = "; ".join(dict.fromkeys(flags)) or None
    return payout


def earlier_unpaid(period: PayoutPeriod) -> PayoutPeriod | None:
    """Runs settle in date order: an earlier run of the market that isn't paid yet."""
    return db.session.scalar(sa.select(PayoutPeriod).where(
        PayoutPeriod.market == period.market, PayoutPeriod.start_date < period.start_date, PayoutPeriod.state != "paid",
        sa.exists().where(Payout.period_id == PayoutPeriod.id)).order_by(PayoutPeriod.start_date).limit(1))


def calculate(period: PayoutPeriod, user_id=None) -> str | None:
    """Rebuild every payout of a run that isn't approved yet. Returns an error message, or None."""
    if period.state in ("approved", "paid"):
        return "This run is approved. Its figures can't change."
    for old in db.session.scalars(sa.select(Payout).where(Payout.period_id == period.id)):
        db.session.delete(old)
    db.session.flush()
    by_code = {h.code: h for h in heads(period.market)}
    riders = _riders(period)
    gates = compliance.gates_for(riders, period.end_date)
    for rider in riders:
        db.session.add(pay_rider(rider, period, by_code, gates[rider.id]))
    period.state, period.stale, period.prepared_by, period.prepared_at = "calculated", False, user_id, utcnow()
    period.approved_by = period.approved_at = None
    db.session.commit()
    return None


def approve(period: PayoutPeriod, user) -> str | None:
    if period.state != "calculated":
        return "Only a calculated run can be approved."
    if period.stale:
        return "Inputs changed after this run was calculated. Recalculate first."
    if not user.in_team("finance"):
        return "Approval needs a Finance user."
    if period.prepared_by == user.id and not user.is_super:  # only the mega operator may approve a run they prepared
        return "You prepared this run. Approval needs a different Finance user."
    if earlier := earlier_unpaid(period):
        return f"Pay {earlier.title} first: runs settle in date order."
    if n := open_disagreements(period):
        return (f"{n} day{'s' if n > 1 else ''} where the client's hours and the logins disagree. "
                "Accept or dispute {} on Attendance first.".format("it" if n == 1 else "them"))
    period.state, period.approved_by, period.approved_at, period.send_back_note = "approved", user.id, utcnow(), None
    db.session.commit()
    return None


def open_disagreements(period: PayoutPeriod) -> int:
    """Days in this run's cycle, for clients paid on its frequency, still waiting for someone to accept or dispute the hours."""
    return db.session.scalar(sa.select(sa.func.count(DailyActivity.id)).join(Client, DailyActivity.client_id == Client.id).where(
        Client.market == period.market, Client.pay_frequency == period.frequency,
        DailyActivity.work_date.between(period.start_date, period.end_date), DailyActivity.reconciliation == "flagged")) or 0


def send_back(period: PayoutPeriod, note: str) -> None:
    period.state, period.send_back_note = "draft", note
    db.session.commit()


def mark_paid(period: PayoutPeriod) -> str | None:
    """Step 8: the book takes what each payslip took, payslips go out, later runs must be recalculated."""
    if period.state != "approved":
        return "Only an approved run can be paid."
    for d in db.session.scalars(sa.select(PayoutDeduction).join(Payout).where(
            Payout.period_id == period.id, PayoutDeduction.liability_id.is_not(None), PayoutDeduction.amount > 0)):
        item = db.session.get(LiabilityItem, d.liability_id)
        item.outstanding = max(ZERO, item.outstanding - d.amount)
        if item.outstanding == 0:
            item.status = "cleared"
    for p in db.session.scalars(sa.select(Payout).where(Payout.period_id == period.id)):
        if not p.held and p.bank_status != "rejected":
            p.bank_status = "paid"
    period.state, period.closed_at = "paid", utcnow()
    db.session.execute(sa.update(PayoutPeriod).where(
        PayoutPeriod.market == period.market, PayoutPeriod.start_date > period.start_date, PayoutPeriod.state == "calculated"
    ).values(stale=True))
    db.session.commit()
    return None


def mark_stale(market: str, start: date, end: date) -> None:
    """A new import touched these dates: calculated runs covering them are out of date."""
    db.session.execute(sa.update(PayoutPeriod).where(
        PayoutPeriod.market == market, PayoutPeriod.state == "calculated",
        PayoutPeriod.start_date <= end, PayoutPeriod.end_date >= start).values(stale=True))
