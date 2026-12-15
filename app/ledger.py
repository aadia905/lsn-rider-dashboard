"""The deductions engine and the liability book.

Everything a rider owes is a *source*: a loan, a charged traffic fine, approved damage, an insurance recovery, an
advance, a penalty, a recurring deduction (accommodation, SIM...) or the balance carried forward. Each cycle the
engine lists what is due, takes it in head priority order, at most each head's cap per cycle, and never below the
market's net-pay floor. What a source still owes stays owed; the unpaid part of a recurring deduction carries
forward. A final settlement nets everything: no caps, no floor, every loan in full.
"""

from dataclasses import dataclass
from datetime import date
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
    if missing:  # shortcut: two first uses at the same instant could clash on the unique name; a reload fixes it
        db.session.add_all(missing)
        db.session.flush()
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


def carried(rider_id, cycle: PayoutPeriod | None = None) -> Decimal:
    """Recurring deductions that went unpaid, less what has since been taken as "carried forward". For a `cycle` being
    calculated: shortfalls of cycles that ended before it starts, less carry taken by cycles that started by its end.
    So recalculating a cycle sees what it saw the first time, not what later cycles did; two overlapping cycles (a week
    inside the month) each see the other's take, and a later cycle always sees an earlier one's, so nothing is taken
    twice."""
    def total(amount, *where):
        query = sa.select(sa.func.coalesce(sa.func.sum(amount), 0)).join(Payout).where(Payout.rider_id == rider_id, *where)
        if cycle is not None:
            query = query.join(PayoutPeriod, Payout.period_id == PayoutPeriod.id)
        return Decimal(db.session.scalar(query) or 0)
    if cycle is None:
        short = total(PayoutDeduction.owed - PayoutDeduction.amount, PayoutDeduction.source.like("rd:%"))
        took = total(PayoutDeduction.amount, PayoutDeduction.source == f"carry:{rider_id}")
    else:
        short = total(PayoutDeduction.owed - PayoutDeduction.amount, PayoutDeduction.source.like("rd:%"), PayoutPeriod.end_date < cycle.start_date)
        took = total(PayoutDeduction.amount, PayoutDeduction.source == f"carry:{rider_id}", PayoutPeriod.start_date <= cycle.end_date)
    return max(short - took, ZERO)


def _remaining(source: str, total: Decimal, rider_id) -> Decimal:
    return max(Decimal(total) - _taken(source, rider_id), ZERO)


def balances(rider: Rider, cycle: PayoutPeriod | None = None) -> list[tuple]:
    """Every open source with what it still owes: (head key, source, reference, remaining, the row or None).
    Approved recoveries and write-offs pay off the oldest debts first, so payroll never takes them again."""
    rid, out = rider.id, []  # (date owed from, row tuple)
    for loan in db.session.scalars(sa.select(Loan).where(Loan.rider_id == rid, Loan.status != "closed")):
        out.append((loan.start_date, ("loan", f"loan:{loan.id}", loan.name + (" (frozen)" if loan.status == "frozen" else ""),
                                      _remaining(f"loan:{loan.id}", loan.principal, rid), loan)))
    for fine in db.session.scalars(sa.select(TrafficFine).where(TrafficFine.rider_id == rid, TrafficFine.status == "charged")):
        out.append((fine.offence_at.date(), ("fine", f"fine:{fine.id}", f"Fine {fine.fine_number}",
                                             _remaining(f"fine:{fine.id}", fine.amount, rid), fine)))
    for dmg in db.session.scalars(sa.select(DamageCharge).where(DamageCharge.rider_id == rid, DamageCharge.status == "approved")):
        out.append((dmg.event_date, ("damage", f"damage:{dmg.id}", f"Damage {dmg.event_date:%d %b %Y}",
                                     _remaining(f"damage:{dmg.id}", dmg.chargeable, rid), dmg)))
    for claim in db.session.scalars(sa.select(InsuranceClaim).where(InsuranceClaim.rider_id == rid, InsuranceClaim.rider_recovery > 0,
                                                                    InsuranceClaim.status.in_(("approved", "settled")))):
        out.append((claim.created_at.date(), ("claim", f"claim:{claim.id}", f"Claim {claim.claim_number}",
                                              _remaining(f"claim:{claim.id}", claim.rider_recovery, rid), claim)))
    for adv in db.session.scalars(sa.select(Advance).where(Advance.rider_id == rid)):
        out.append((adv.taken_on, ("advance", f"advance:{adv.id}", f"Advance {adv.taken_on:%d %b %Y}",
                                   _remaining(f"advance:{adv.id}", adv.amount, rid), adv)))
    for pen in db.session.scalars(sa.select(Penalty).where(Penalty.rider_id == rid)):
        out.append((pen.on_date, ("penalty", f"penalty:{pen.id}", pen.reason, _remaining(f"penalty:{pen.id}", pen.amount, rid), pen)))
    if carry := carried(rid, cycle):
        out.append((date.min, ("carry", f"carry:{rid}", "Unpaid deductions from earlier cycles", carry, None)))
    left, rows = adjustments(rid), []
    for _, (key, source, reference, remaining, row) in sorted(out, key=lambda item: (item[0], item[1][1])):
        cut = min(left, remaining)
        left -= cut
        if remaining > cut:
            rows.append((key, source, reference, remaining - cut, row))
    return rows


def adjustments(rider_id) -> Decimal:
    """Recovered outside payroll or written off (approved only)."""
    return db.session.scalar(sa.select(sa.func.coalesce(sa.func.sum(LiabilityAdjustment.amount), 0))
                             .where(LiabilityAdjustment.rider_id == rider_id, LiabilityAdjustment.status == "approved")) or ZERO


def outstanding(rider: Rider) -> Decimal:
    """The rider's liability: everything still owed, after recoveries and write-offs."""
    return sum((b[3] for b in balances(rider)), ZERO)


def loan_outstanding(rider: Rider) -> Decimal:
    return sum((b[3] for b in balances(rider) if b[0] == "loan"), ZERO)


def due(rider: Rider, period: PayoutPeriod, final: bool) -> list[Due]:
    """What this cycle owes, before caps and the floor."""
    by_key = {h.key: h for h in heads(rider.market) if h.key}
    out = []
    for key, source, reference, remaining, row in balances(rider, cycle=period):
        if key == "loan" and not final:
            if row.status == "frozen" or period.end_date < row.first_deduction:
                continue  # frozen (absconded), or still in its moratorium
            remaining = min(row.instalment, remaining)
        if key in ("advance", "penalty") and not final and (row.taken_on if key == "advance" else row.on_date) > period.end_date:
            continue  # belongs to a later cycle
        out.append(Due(by_key[key], source, reference, remaining))
    # recurring deductions are monthly: in the monthly payout, or for a rider paid only weekly, the first week starting in the month
    monthly = period.frequency == "monthly" or (period.start_date.day <= 7 and
                                                not any(link.client.frequency == "monthly" for link in rider.client_links))
    for rd in db.session.scalars(sa.select(RiderDeduction).where(RiderDeduction.rider_id == rider.id)) if monthly else ():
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
