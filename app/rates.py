"""Rate cards, read for people: version history with what changed, the fuel surcharge worked out, buckets with both ends,
the bucket each store sits in now, scopes with no rate, and "Test on last week" (design: Rider pay rules; vendor sheet).

Money is never worked out here: every figure comes from `pay` (`fuel_surcharge`, `client_earnings`), so a preview can't
drift from what payroll pays.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import sqlalchemy as sa

from . import pay
from .models import ZERO, Client, ClientOrder, DailyActivity, FuelPrice, RateCard, Rider, RiderClient, db

MODES_ORDER = {"biker": 0, "cyclist": 1, "walker": 2, "sedan": 3}

# What a version history compares, in the order a person reads a card.
FIELDS = [
    ("effective_from", "In force from"), ("store", "Store"), ("fixed_salary", "Fixed salary"), ("rate_kind", "Per-order rate"),
    ("per_order_rate", "Flat rate"), ("buckets", "Buckets"), ("fuel_percent", "Fuel component %"), ("fuel_baseline", "Fuel baseline"),
    ("mg_amount", "Minimum guarantee"), ("mg_qualifying_days", "Guarantee after days"),
    ("attendance_incentive", "Attendance incentive"), ("attendance_target_days", "Incentive days"),
    ("milestone_orders", "Milestone orders"), ("milestone_bonus", "Milestone bonus"),
]


def show(card: RateCard, key: str) -> str:
    value = getattr(card, key) if key != "buckets" else card.buckets
    if key == "buckets":
        return ", ".join(f"{b.min_opd}+ {b.rate:.2f}" for b in value) or "None"
    if key == "store":
        return value or "Every store"
    if key == "rate_kind":
        return "Flat" if value == "flat" else "Buckets by orders a day"
    if isinstance(value, date):
        return f"{value:%d %b %Y}"
    if isinstance(value, Decimal):
        return f"{value:,.2f}"
    return "—" if value is None else str(value)


def versions(card: RateCard) -> list[RateCard]:
    """Every version for the card's client and mode, newest first (a store card and the client card are separate lines)."""
    return db.session.scalars(sa.select(RateCard).where(
        RateCard.market == card.market, RateCard.client_id == card.client_id, RateCard.mode == card.mode, RateCard.side == card.side,
        RateCard.store.is_(None) if card.store is None else RateCard.store == card.store,
    ).order_by(RateCard.version.desc(), RateCard.created_at.desc())).all()


def changes(old: RateCard | None, new: RateCard) -> list[tuple[str, str, str]]:
    """What a version changed against the one before it: (label, was, now)."""
    if old is None:
        return []
    return [(label, show(old, key), show(new, key)) for key, label in FIELDS if show(old, key) != show(new, key)]


def next_version(client_id, mode: str, store: str | None, market: str, side: str = "pay") -> int:
    top = db.session.scalar(sa.select(sa.func.max(RateCard.version)).where(
        RateCard.market == market, RateCard.client_id == client_id, RateCard.mode == mode, RateCard.side == side,
        RateCard.store.is_(None) if store is None else RateCard.store == store))
    return (top or 0) + 1


def standing(card: RateCard, day: date) -> tuple[str, str]:
    """(status-word key, word) for the card as of `day`: in force, coming, superseded, or its workflow state."""
    if card.status == "pending_approval":
        return "30", "To approve"
    if card.status == "draft":
        return "90", "Draft"
    if card.status == "archived":
        return "none", "Archived"
    if card.effective_from > day:
        return "60", f"From {card.effective_from:%d %b}"
    later = [v for v in versions(card) if v.status == "active" and v.effective_from <= day and
             (v.effective_from, v.version) > (card.effective_from, card.version)]
    return ("none", "Superseded") if later else ("later", "In force")


def bucket_table(card: RateCard) -> list[tuple[int, int, int | None, Decimal]]:
    """(bucket number, orders a day from, to or None for open-ended, rate), like the vendor sheet's Rate_Card."""
    rows = sorted(card.buckets, key=lambda b: b.min_opd)
    return [(i + 1, b.min_opd, rows[i + 1].min_opd - 1 if i + 1 < len(rows) else None, b.rate) for i, b in enumerate(rows)]


@dataclass
class FuelRow:
    month: date
    price: Decimal
    base: Decimal
    variation_pct: Decimal  # (price - baseline) / baseline x 100
    unrounded: Decimal
    applied: Decimal


def fuel_rows(card: RateCard, months: int = 3) -> list[FuelRow]:
    """The surcharge per order for the latest months with a price, worked out the vendor sheet's way."""
    if card.fuel_percent is None or not card.fuel_baseline:
        return []
    base = card.per_order_rate if card.rate_kind == "flat" else (card.buckets[0].rate if card.buckets else ZERO)
    out = []
    for row in db.session.scalars(sa.select(FuelPrice).where(FuelPrice.market == card.market)
                                  .order_by(FuelPrice.month.desc()).limit(months)):
        variation = (row.price - card.fuel_baseline) / card.fuel_baseline
        unrounded = base * card.fuel_percent / 100 * variation if row.price > card.fuel_baseline else ZERO
        out.append(FuelRow(row.month, row.price, base, (variation * 100).quantize(Decimal("0.01"), ROUND_HALF_UP), unrounded.quantize(Decimal("0.0001"), ROUND_HALF_UP),
                           pay.fuel_surcharge(base, card.fuel_percent, card.fuel_baseline, row.price)))
    return out


def last_cycle(client: Client, day: date) -> tuple[date, date]:
    """The client's last complete pay cycle before `day`."""
    start, _ = pay.period_bounds(client.pay_frequency, day)
    return pay.period_bounds(client.pay_frequency, start - timedelta(days=1))


def stores_for(card: RateCard) -> list[str | None]:
    if card.store:
        return [card.store]
    found = db.session.scalars(sa.select(RiderClient.store).distinct().where(RiderClient.client_id == card.client_id)).all()
    return sorted({s for s in found}, key=lambda s: s or "") or [None]


def bucket_now(card: RateCard, day: date) -> list[tuple[str | None, Decimal, int | None, Decimal]]:
    """For each store the card covers: last cycle's average orders a day for its mode, the bucket that lands in, its rate."""
    start, end = last_cycle(card.client, day)
    out = []
    for store in stores_for(card):
        opd = pay.store_opd(card.client_id, store, card.mode, start, end)
        number = None
        for n, low, _high, _rate in bucket_table(card):
            if opd >= low:
                number = n
        out.append((store, opd.quantize(Decimal("0.01"), ROUND_HALF_UP), number, pay.card_rate(card, opd)))
    return out


def missing(markets: list[str], day: date) -> list[tuple[Client, str | None, str, int]]:
    """Client, store and mode with active riders (or orders in the last 35 days) but no rate in force: those orders go unpaid."""
    since = day - timedelta(days=35)
    linked = db.session.execute(sa.select(Client, RiderClient.store, Rider.mode).distinct()
                                .join(RiderClient, RiderClient.client_id == Client.id).join(Rider, Rider.id == RiderClient.rider_id)
                                .where(Client.market.in_(markets), Rider.status == "active")).all()
    delivered = db.session.execute(sa.select(Client, ClientOrder.store, ClientOrder.mode).distinct()
                                   .join(ClientOrder, ClientOrder.client_id == Client.id)
                                   .where(Client.market.in_(markets), ClientOrder.order_date >= since)).all()
    out = []
    for client, store, mode in sorted(set(linked) | set(delivered), key=lambda r: (r[0].name, r[1] or "", MODES_ORDER.get(r[2], 9))):
        if pay.card_for(client.id, mode, store, day) is None:
            orders = db.session.scalar(sa.select(sa.func.count(ClientOrder.id)).where(
                ClientOrder.client_id == client.id, ClientOrder.mode == mode, ClientOrder.order_date >= since,
                ClientOrder.store.is_(None) if store is None else ClientOrder.store == store)) or 0
            out.append((client, store, mode, orders))
    return out


@dataclass
class TestRow:
    rider: Rider
    store: str | None
    orders: int
    present: int
    now: Decimal
    with_card: Decimal
    flags: list[str]

    @property
    def change(self) -> Decimal:
        return self.with_card - self.now


def test_on_last_cycle(card: RateCard, day: date) -> tuple[date, date, list[TestRow]]:
    """Every rider this card would have priced in the client's last complete cycle: paid now (the cards in force)
    against paid with this card standing in. Nothing is saved."""
    client = card.client
    start, end = last_cycle(client, day)
    working = client.working_days_week if client.pay_frequency == "weekly" else client.working_days_month
    price = pay.fuel_price(card.market, start)
    out = []
    for rider_id, rows in _activity_by_rider(client.id, start, end).items():
        stores = {a.store for a in rows}
        if card.store is not None and card.store not in stores:
            continue
        rider = db.session.get(Rider, rider_id)
        counts = pay.orders_by_store_mode(rider, client.id, start, end)
        if rider.mode != card.mode and not any(m == card.mode for _, m in counts):
            continue
        store, _ = pay.main_store(rows, None)  # the same main store payroll uses
        orders, present = sum(a.orders_count for a in rows), sum(int(a.present) for a in rows)
        now, _ = pay.client_earnings(rider, client, store, start, end, end, present, working, price, side=card.side)
        new, flags = pay.client_earnings(rider, client, store, start, end, end, present, working, price, override=card, side=card.side)
        out.append(TestRow(rider, store, orders, present, now.total, new.total, flags))
    out.sort(key=lambda r: (r.change, r.rider.staff_id))
    return start, end, out


def _activity_by_rider(client_id, start: date, end: date) -> dict:
    """Each rider's activity rows for the client in the cycle, at every store."""
    out: dict = {}
    for a in db.session.scalars(sa.select(DailyActivity).where(DailyActivity.client_id == client_id,
                                                               DailyActivity.work_date.between(start, end))):
        out.setdefault(a.rider_id, []).append(a)
    return out


@dataclass
class MarginRow:
    client: Client
    store: str | None
    start: date
    end: date
    riders: int = 0
    orders: int = 0
    billed: Decimal = ZERO
    paid: Decimal = ZERO
    unbilled: int = 0  # riders with work but no billing card in force

    @property
    def margin(self) -> Decimal:
        return self.billed - self.paid

    @property
    def percent(self) -> Decimal | None:
        return (self.margin * 100 / self.billed).quantize(Decimal("0.1")) if self.billed else None


def margin(client: Client, start: date, end: date) -> list[MarginRow]:
    """Billed against rider pay for one client's cycle, by store: the same engine and work, billing cards then pay cards.
    Pay is earnings before deductions; employer costs (visa, insurance, the vehicle) are not in it."""
    working = client.working_days_week if client.pay_frequency == "weekly" else client.working_days_month
    price = pay.fuel_price(client.market, start)
    rows: dict = {}
    for rider_id, acts in _activity_by_rider(client.id, start, end).items():
        rider = db.session.get(Rider, rider_id)
        store, _ = pay.main_store(acts, None)  # shortcut: a rider at two stores counts at their main store; split per store if that's common
        present = sum(int(a.present) for a in acts)
        paid, _ = pay.client_earnings(rider, client, store, start, end, end, present, working, price)
        billed, _ = pay.client_earnings(rider, client, store, start, end, end, present, working, price, side="bill")
        row = rows.setdefault(store, MarginRow(client, store, start, end))
        row.riders += 1
        row.orders += sum(a.orders_count for a in acts)
        row.paid += paid.total
        row.billed += billed.total
        row.unbilled += int(not billed.lines and bool(paid.lines))
    return [rows[k] for k in sorted(rows, key=lambda s: s or "")]
