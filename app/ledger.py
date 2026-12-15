"""The deductions engine and the liability book.

Everything a rider owes is a *source*: a loan, a charged traffic fine, approved damage, an insurance recovery, an
advance, a penalty, a recurring deduction (accommodation, SIM...) or the balance carried forward. Each cycle the
engine lists what is due, takes it in head priority order, at most each head's cap per cycle, and never below the
market's net-pay floor. What a source still owes stays owed; the unpaid part of a recurring deduction carries
forward. A final settlement nets everything: no caps, no floor, every loan in full.
"""

from dataclasses import dataclass
from decimal import Decimal

import sqlalchemy as sa

from . import settings
from .models import (Advance, DamageCharge, DeductionHead, InsuranceClaim, LiabilityAdjustment, Loan, Payout, PayoutDeduction,
                     PayoutPeriod, Penalty, Rider, RiderDeduction, TrafficFine, db)

ZERO = Decimal(0)
# (key, name, priority). Keyed heads are the system's own; the unkeyed ones are common recurring deductions.
DEFAULT_HEADS = [("carry", "Carried forward", 1), ("advance", "Advance", 2), ("loan", "Loan instalment", 3),
                 ("fine", "Traffic fine", 4), ("damage", "Vehicle damage", 5), ("claim", "Insurance recovery", 6),
                 ("penalty", "Penalty", 7), (None, "Accommodation", 10), (None, "SIM", 11), (None, "Visa recovery", 12),
                 ("other", "Other", 99)]


def heads(market: str) -> list[DeductionHead]:
    """The market's heads in priority order, creating the defaults on first use."""
    have = db.session.scalars(sa.select(DeductionHead).where(DeductionHead.market == market)).all()
    names = {h.name for h in have}
    missing = [DeductionHead(market=market, key=k, name=n, priority=p) for k, n, p in DEFAULT_HEADS if n not in names]
    if missing:
        try:
            with db.session.begin_nested():
                db.session.add_all(missing)
        except sa.exc.IntegrityError:  # two first uses at the same instant: the other one won, read what it made
            return heads(market)
        have = [*have, *missing]
    return sorted(have, key=lambda h: (h.priority, h.name))


@dataclass
class Due:
    head: DeductionHead
    source: str
    reference: str
    owed: Decimal


def _taken(source: str, rider_id) -> Decimal:
    """Already taken for this source by payouts that still exist (the one being rebuilt is deleted first)."""
    return db.session.scalar(sa.select(sa.func.coalesce(sa.func.sum(PayoutDeduction.amount), 0)).join(Payout)
                             .where(PayoutDeduction.source == source, Payout.rider_id == rider_id)) or ZERO


def carried(rider_id) -> Decimal:
    """Recurring deductions that went unpaid, less what has since been taken as "carried forward"."""
    short = db.session.scalar(sa.select(sa.func.coalesce(sa.func.sum(PayoutDeduction.owed - PayoutDeduction.amount), 0))
                              .join(Payout).where(Payout.rider_id == rider_id, PayoutDeduction.source.like("rd:%"))) or ZERO
    return max(Decimal(short) - _taken(f"carry:{rider_id}", rider_id), ZERO)


CHUNK = 500  # riders per IN list: well inside every database's bind-parameter limit


def balances_many(rider_ids) -> dict:
    """balances() for many riders in a fixed number of queries: rider id -> [(head key, source, reference, remaining, row)]."""
    ids, out = list(rider_ids), {}
    for i in range(0, len(ids), CHUNK):
        out.update(_balances_chunk(ids[i:i + CHUNK]))
    return out


def _balances_chunk(ids: list) -> dict:
    taken = {(rid, src): Decimal(amt) for rid, src, amt in db.session.execute(
        sa.select(Payout.rider_id, PayoutDeduction.source, sa.func.sum(PayoutDeduction.amount)).join(Payout)
        .where(Payout.rider_id.in_(ids)).group_by(Payout.rider_id, PayoutDeduction.source))}
    short = {rid: Decimal(amt) for rid, amt in db.session.execute(
        sa.select(Payout.rider_id, sa.func.sum(PayoutDeduction.owed - PayoutDeduction.amount)).join(Payout)
        .where(Payout.rider_id.in_(ids), PayoutDeduction.source.like("rd:%")).group_by(Payout.rider_id))}

    def remaining(source, total, rid):
        return max(Decimal(total) - taken.get((rid, source), ZERO), ZERO)

    def rows(model, *where):
        return db.session.scalars(sa.select(model).where(model.rider_id.in_(ids), *where))

    out = {rid: [] for rid in ids}
    for loan in rows(Loan, Loan.status != "closed"):
        out[loan.rider_id].append(("loan", f"loan:{loan.id}", loan.name + (" (frozen)" if loan.status == "frozen" else ""),
                                   remaining(f"loan:{loan.id}", loan.principal, loan.rider_id), loan))
    for fine in rows(TrafficFine, TrafficFine.status == "charged"):
        out[fine.rider_id].append(("fine", f"fine:{fine.id}", f"Fine {fine.fine_number}", remaining(f"fine:{fine.id}", fine.amount, fine.rider_id), fine))
    for dmg in rows(DamageCharge, DamageCharge.status == "approved"):
        out[dmg.rider_id].append(("damage", f"damage:{dmg.id}", f"Damage {dmg.event_date:%d %b %Y}",
                                  remaining(f"damage:{dmg.id}", dmg.chargeable, dmg.rider_id), dmg))
    for claim in rows(InsuranceClaim, InsuranceClaim.rider_recovery > 0, InsuranceClaim.status.in_(("approved", "settled"))):
        out[claim.rider_id].append(("claim", f"claim:{claim.id}", f"Claim {claim.claim_number}",
                                    remaining(f"claim:{claim.id}", claim.rider_recovery, claim.rider_id), claim))
    for adv in rows(Advance):
        out[adv.rider_id].append(("advance", f"advance:{adv.id}", f"Advance {adv.taken_on:%d %b %Y}",
                                  remaining(f"advance:{adv.id}", adv.amount, adv.rider_id), adv))
    for pen in rows(Penalty):
        out[pen.rider_id].append(("penalty", f"penalty:{pen.id}", pen.reason, remaining(f"penalty:{pen.id}", pen.amount, pen.rider_id), pen))
    for rid in ids:
        if carry := max(short.get(rid, ZERO) - taken.get((rid, f"carry:{rid}"), ZERO), ZERO):
            out[rid].append(("carry", f"carry:{rid}", "Unpaid deductions from earlier cycles", carry, None))
        out[rid] = [row for row in out[rid] if row[3] > 0]
    return out


def balances(rider: Rider) -> list[tuple]:
    """Every open source with what it still owes: (head key, source, reference, remaining, the row or None)."""
    return balances_many([rider.id])[rider.id]


def adjustments_many(rider_ids) -> dict:
    """adjustments() for many riders: rider id -> Decimal (riders with none are absent)."""
    ids, out = list(rider_ids), {}
    for i in range(0, len(ids), CHUNK):
        out.update({rid: Decimal(amt) for rid, amt in db.session.execute(
            sa.select(LiabilityAdjustment.rider_id, sa.func.sum(LiabilityAdjustment.amount))
            .where(LiabilityAdjustment.rider_id.in_(ids[i:i + CHUNK]), LiabilityAdjustment.status == "approved")
            .group_by(LiabilityAdjustment.rider_id))})
    return out


def adjustments(rider_id) -> Decimal:
    """Recovered outside payroll or written off (approved only)."""
    return adjustments_many([rider_id]).get(rider_id, ZERO)


def outstanding_many(rider_ids) -> dict:
    """outstanding() for many riders: rider id -> Decimal."""
    ids = list(rider_ids)
    owed, adjusted = balances_many(ids), adjustments_many(ids)
    return {rid: max(sum((b[3] for b in owed[rid]), ZERO) - adjusted.get(rid, ZERO), ZERO) for rid in ids}


def outstanding(rider: Rider) -> Decimal:
    """The rider's liability: everything still owed, less recoveries and write-offs. Never below zero."""
    return outstanding_many([rider.id])[rider.id]


def loan_outstanding(rider: Rider) -> Decimal:
    return sum((b[3] for b in balances(rider) if b[0] == "loan"), ZERO)


def due(rider: Rider, period: PayoutPeriod, final: bool) -> list[Due]:
    """What this cycle owes, before caps and the floor."""
    by_key = {h.key: h for h in heads(rider.market) if h.key}
    out = []
    for key, source, reference, remaining, row in balances(rider):
        if key == "loan" and not final:
            if row.status == "frozen" or period.end_date < row.first_deduction:
                continue  # frozen (absconded), or still in its moratorium
            remaining = min(row.instalment, remaining)
        if key in ("advance", "penalty") and not final and (row.taken_on if key == "advance" else row.on_date) > period.end_date:
            continue  # belongs to a later cycle
        out.append(Due(by_key[key], source, reference, remaining))
    for rd in db.session.scalars(sa.select(RiderDeduction).where(RiderDeduction.rider_id == rider.id)):
        if rd.ends_on is None or rd.ends_on >= period.start_date:
            out.append(Due(rd.head or by_key["other"], f"rd:{rd.id}", rd.name, rd.amount))
    return sorted(out, key=lambda d: (d.head.priority, d.head.name, d.reference))


def apply(payout: Payout, rider: Rider, period: PayoutPeriod, final: bool = False) -> None:
    """Take this cycle's deductions from payout.gross and set payout.net."""
    floor = ZERO if final else settings.number(rider.market, "net_pay_floor")
    available = max(payout.gross - floor, ZERO)
    used: dict = {}
    payout.deductions = []
    for d in due(rider, period, final):
        cap_left = d.owed if final or d.head.cap is None else max(d.head.cap - used.get(d.head.id, ZERO), ZERO)
        take = min(d.owed, available, cap_left)
        used[d.head.id] = used.get(d.head.id, ZERO) + take
        available -= take
        payout.deductions.append(PayoutDeduction(name=d.head.name, amount=take, owed=d.owed, source=d.source, reference=d.reference))
    payout.net = payout.gross - sum((d.amount for d in payout.deductions), ZERO)
