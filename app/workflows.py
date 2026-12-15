"""Governance workflows (the AMNET sheet, part B): roster gating, renewal and service tasks, rule-based blocking,
absconding, performance flags. `sync(market)` brings tasks and rule blocks up to date; it runs when the dashboard or
the task list opens and from `flask run-daily`.
"""

import logging
import sys
import uuid
from datetime import date, datetime, timedelta

import click
import sqlalchemy as sa
from flask.cli import with_appcontext

from . import documents, settings
from .models import (Asset, AuditEvent, Attendance, DailyOrders, Document, DocumentType, Leave, Loan, Penalty, Rider, RiderLocation, RosterShift, Task,
                     TrafficFine, User, db, today, utcnow)

# document type -> days before expiry the renewal task opens (the sheet: visa T-60, licence T-30)
RENEWAL_DAYS = {documents.VISA: 60, documents.LICENCE: 30, documents.INSURANCE: 30, documents.EMIRATES_ID: 30,
                documents.IQAMA: 30, documents.LABOUR: 30}
VEHICLE_DAYS = 30
SERVICE_DAYS = 7

log = logging.getLogger("workflows")


def _current(rider: Rider, name: str) -> Document | None:
    return documents.current(rider, name)


def gate_data(riders: list[Rider], day: date) -> dict:
    """What rosterable() looks up per rider, loaded for all of them at once (pass it as `pre`)."""
    ids = [r.id for r in riders]
    docs = db.session.scalars(sa.select(Document).join(DocumentType).where(
        Document.rider_id.in_(ids), Document.state == "current", DocumentType.name.in_((documents.VISA, documents.LICENCE))))
    assets: dict = {}
    for asset in db.session.scalars(sa.select(Asset).where(Asset.rider_id.in_(ids))):
        assets.setdefault(asset.rider_id, asset)
    return {"leave": set(db.session.scalars(sa.select(Leave.rider_id).where(
                Leave.rider_id.in_(ids), Leave.status == "approved", Leave.start_date <= day, Leave.end_date >= day))),
            "docs": {(d.rider_id, d.document_type.name): d for d in docs}, "assets": assets,
            "gate": {m: settings.flag(m, "gate_expired_visa") for m in {r.market for r in riders}}}


def rosterable(rider: Rider, day: date, asset: Asset | None = None, pre: dict | None = None) -> str | None:
    """Why the rider can't be put on a shift that day, or None if they can."""
    if rider.status != "active":
        return {"on_hold": "On hold after an accident"}.get(rider.status, f"Not active ({rider.status.replace('_', ' ')})")
    if rider.blocked_at:
        return f"Blocked: {rider.blocked_reason}"
    if pre is not None:
        on_leave, doc_of = rider.id in pre["leave"], lambda name: pre["docs"].get((rider.id, name))
    else:
        on_leave = db.session.scalar(sa.select(Leave.id).where(Leave.rider_id == rider.id, Leave.status == "approved",
                                                               Leave.start_date <= day, Leave.end_date >= day).limit(1)) is not None
        doc_of = lambda name: _current(rider, name)  # noqa: E731
    if on_leave:
        return "On leave"
    if rider.market == "UAE" and (pre["gate"][rider.market] if pre is not None else settings.flag(rider.market, "gate_expired_visa")):
        visa = doc_of(documents.VISA)
        if visa is not None and visa.expiry_date < day:
            return "Visa expired"
    if rider.mode == "biker":
        licence = doc_of(documents.LICENCE)
        if licence is None or licence.expiry_date < day:
            return "No valid driving licence: off vehicle slots"
        if asset is None:
            asset = pre["assets"].get(rider.id) if pre is not None else db.session.scalar(
                sa.select(Asset).where(Asset.rider_id == rider.id).limit(1))
        if asset is not None and asset.status != "active":
            return f"Vehicle {asset.status.replace('_', ' ')}"
        if asset is not None and asset.service_booked_on == day:
            return "Vehicle booked in for service"
    return None


def _task(market: str, key: str, kind: str, title: str, due: date, rider_id=None, asset_id=None) -> int:
    if db.session.scalar(sa.select(Task.id).where(Task.source_key == key)):
        return 0
    try:
        with db.session.begin_nested():
            db.session.add(Task(market=market, source_key=key, kind=kind, title=title, due_date=due, rider_id=rider_id, asset_id=asset_id))
    except sa.exc.IntegrityError:  # another request or run-daily opened it between our check and insert
        return 0
    return 1


def sync_tasks(market: str) -> int:
    """Open renewal and service tasks that are due; close the ones the world has already resolved. Returns new tasks."""
    now, made = today(market), 0
    for doc in db.session.scalars(sa.select(Document).join(DocumentType).join(Rider).where(
            Rider.market == market, Rider.status.in_(("onboarding", "active", "on_hold")), Document.state == "current",
            DocumentType.name.in_(list(RENEWAL_DAYS))).options(sa.orm.contains_eager(Document.document_type),
                                                                sa.orm.joinedload(Document.rider))):
        if doc.expiry_date <= now + timedelta(days=RENEWAL_DAYS[doc.document_type.name]):
            made += _task(market, f"doc:{doc.id}", "renewal", f"Renew {doc.rider.full_name}'s {doc.document_type.name}",
                          doc.expiry_date, rider_id=doc.rider_id)
    for asset in db.session.scalars(sa.select(Asset).where(Asset.market == market, Asset.status != "retired")):
        for label, expiry in (("registration", asset.registration_expiry), ("insurance", asset.insurance_expiry)):
            if expiry and expiry <= now + timedelta(days=VEHICLE_DAYS):
                made += _task(market, f"{label}:{asset.id}:{expiry}", f"vehicle_{label}", f"Renew {asset.identifier}'s {label}",
                              expiry, rider_id=asset.rider_id, asset_id=asset.id)
        due = asset.next_service_due
        if (due and due <= now + timedelta(days=SERVICE_DAYS)) or (asset.km_to_service is not None and asset.km_to_service <= 200):
            made += _task(market, f"service:{asset.id}:{asset.last_service_date}:{asset.last_service_km}", "service",
                          f"Book {asset.identifier} in for a service", due or now, rider_id=asset.rider_id, asset_id=asset.id)
    # A renewal task closes itself once a newer document replaces the one it was about; a service task once serviced.
    open_tasks = sa.select(Task).where(Task.market == market, Task.status == "open", Task.source_key.is_not(None)).options(
        sa.orm.selectinload(Task.asset))
    for task in db.session.scalars(open_tasks):
        kind, _, rest = task.source_key.partition(":")
        if kind == "doc":
            doc = db.session.get(Document, uuid.UUID(rest))
            resolved = doc is None or doc.state != "current"
        elif kind == "service":
            asset = task.asset
            resolved = asset is None or f"{asset.id}:{asset.last_service_date}:{asset.last_service_km}" != rest
        elif kind in ("registration", "insurance"):
            asset = task.asset
            resolved = asset is None or f"{asset.id}:{getattr(asset, kind + '_expiry')}" != rest
        else:
            resolved = False
        if resolved:
            task.status, task.done_at = "done", utcnow()
    db.session.commit()
    return made


def block(rider: Rider, reason: str, by_rule: bool = False) -> None:
    rider.blocked_at, rider.blocked_reason, rider.blocked_by_rule = utcnow(), reason, by_rule


def unblock(rider: Rider) -> None:
    rider.blocked_at = rider.blocked_reason = None
    rider.blocked_by_rule = False


def apply_block_rules(market: str) -> tuple[int, int]:
    """Rule blocks (only where the market allows blocking): too many fines in 30 days blocks, with an optional
    penalty; a rule block lifts itself after the configured days. Returns (blocked, lifted)."""
    if not settings.flag(market, "blocking_enabled"):
        return 0, 0
    now, blocked, lifted = today(market), 0, 0
    limit = int(settings.number(market, "block_after_fines"))
    if limit > 0:
        since = datetime.combine(now - timedelta(days=30), datetime.min.time())
        # Fines already punished by an earlier rule block don't count again: only those recorded after the rider's last one.
        last = dict(db.session.execute(sa.select(AuditEvent.detail, sa.func.max(AuditEvent.at)).where(AuditEvent.event == "rule_block")
                                       .group_by(AuditEvent.detail)).all())
        fines = db.session.execute(sa.select(TrafficFine.rider_id, TrafficFine.created_at).where(
            TrafficFine.market == market, TrafficFine.rider_id.is_not(None), TrafficFine.status != "waived",
            TrafficFine.offence_at >= since)).all()
        counts: dict = {}
        for rider_id, created in fines:
            if created > last.get(f"rider={rider_id}", datetime.min):
                counts[rider_id] = counts.get(rider_id, 0) + 1
        penalty = settings.number(market, "block_penalty")
        for rider_id, count in counts.items():
            rider = db.session.get(Rider, rider_id)
            if count >= limit and rider.blocked_at is None and rider.status == "active":
                block(rider, f"{count} traffic fines in 30 days", by_rule=True)
                db.session.add(AuditEvent(event="rule_block", detail=f"rider={rider.id}"))
                if penalty > 0:
                    db.session.add(Penalty(rider_id=rider.id, on_date=now, amount=penalty, reason="Block rule: traffic fines"))
                blocked += 1
    days = int(settings.number(market, "block_days"))
    for rider in db.session.scalars(sa.select(Rider).where(Rider.market == market, Rider.blocked_by_rule, Rider.blocked_at.is_not(None))):
        if rider.blocked_at.date() + timedelta(days=days) <= now:
            unblock(rider)
            lifted += 1
    db.session.commit()
    return blocked, lifted


def last_activity_many(riders: list[Rider]) -> dict:
    """rider id -> the latest sign of life (an order, a login to work, a rider-app login, an operator's contact), or None."""
    ids = [r.id for r in riders]
    orders = dict(db.session.execute(sa.select(DailyOrders.rider_id, sa.func.max(DailyOrders.order_date))
                                     .where(DailyOrders.rider_id.in_(ids)).group_by(DailyOrders.rider_id)).all())
    worked = dict(db.session.execute(sa.select(Attendance.rider_id, sa.func.max(Attendance.work_date))
                                     .where(Attendance.rider_id.in_(ids)).group_by(Attendance.rider_id)).all())
    logins = {uid: at.date() for uid, at in db.session.execute(sa.select(User.rider_id, User.last_login).where(
        User.rider_id.in_(ids), User.last_login.is_not(None)))}
    return {r.id: max((d for d in (orders.get(r.id), worked.get(r.id), logins.get(r.id), r.last_contact_on, r.deployment_date) if d),
                      default=None) for r in riders}


def last_activity(rider: Rider) -> date | None:
    return last_activity_many([rider])[rider.id]


def suspected_absconding(market: str) -> list[tuple[Rider, date | None]]:
    """Active riders with no activity and no contact for the market's absconding days."""
    cutoff = today(market) - timedelta(days=int(settings.number(market, "absconding_days")))
    riders = db.session.scalars(sa.select(Rider).where(Rider.market == market, Rider.status.in_(("active", "on_hold")))
                                .order_by(Rider.full_name)).all()
    seen = last_activity_many(riders)
    return [(r, seen[r.id]) for r in riders if seen[r.id] is None or seen[r.id] < cutoff]


def mark_absconded(rider: Rider) -> None:
    """Flag, block the ID (no login), freeze liabilities (no instalments) until recovered or written off."""
    rider.status = "absconded"
    block(rider, "Absconded")
    if rider.user:
        rider.user.active = False
    for loan in db.session.scalars(sa.select(Loan).where(Loan.rider_id == rider.id, Loan.status == "active")):
        loan.status = "frozen"


def performance_flags(market: str) -> dict:
    """rider id -> reasons worth a conversation, from the last 30 days. Flags lead to interventions, not blocks."""
    now = today(market)
    since = now - timedelta(days=30)
    flags: dict = {}
    for rider_id, late in db.session.execute(
            sa.select(Attendance.rider_id, sa.func.count())
            .join(RosterShift, sa.and_(RosterShift.rider_id == Attendance.rider_id, RosterShift.shift_date == Attendance.work_date))
            .join(Rider, Rider.id == Attendance.rider_id)
            .where(Rider.market == market, Attendance.work_date >= since, Attendance.login_at > RosterShift.start_time)
            .group_by(Attendance.rider_id)):
        if late >= 3:
            flags.setdefault(rider_id, []).append(f"Late to {late} shifts")
    for rider_id, idle in db.session.execute(sa.select(Attendance.rider_id, sa.func.avg(Attendance.idle_minutes)).join(Rider)
                                             .where(Rider.market == market, Attendance.work_date >= since).group_by(Attendance.rider_id)):
        if idle and idle > 60:
            flags.setdefault(rider_id, []).append(f"Idle {int(idle)} minutes a day on average")
    for rider_id, count in db.session.execute(sa.select(TrafficFine.rider_id, sa.func.count()).where(
            TrafficFine.market == market, TrafficFine.rider_id.is_not(None), TrafficFine.offence_at >= datetime.combine(since, datetime.min.time()))
            .group_by(TrafficFine.rider_id)):
        if count >= 2:
            flags.setdefault(rider_id, []).append(f"{count} traffic fines")
    for rider_id, days in db.session.execute(sa.select(DailyOrders.rider_id, sa.func.count(sa.distinct(DailyOrders.order_date))).join(Rider)
                                             .where(Rider.market == market, Rider.status == "active", DailyOrders.order_date >= since)
                                             .group_by(DailyOrders.rider_id)):
        if days < 15:
            flags.setdefault(rider_id, []).append(f"Worked {days} of the last 30 days")
    return flags


def sync(market: str) -> None:
    sync_tasks(market)
    apply_block_rules(market)


def prune_locations(market: str) -> int:
    """Delete app locations older than the market's `location_days`: keep a trail only as long as it is useful."""
    cutoff = utcnow() - timedelta(days=int(settings.number(market, "location_days")))
    riders = sa.select(Rider.id).where(Rider.market == market)
    done = db.session.execute(sa.delete(RiderLocation).where(RiderLocation.rider_id.in_(riders), RiderLocation.recorded_at < cutoff))
    db.session.commit()
    return done.rowcount


@click.command("run-daily")
@with_appcontext
def run_daily_command():
    """Open renewal and service tasks, apply block rules, prune old locations (run it daily from cron).
    A market that fails is logged with its traceback and the others still run; the exit code is 1 if any failed."""
    failed = False
    for market in sorted({m for (m,) in db.session.execute(sa.select(Rider.market).distinct())}):
        try:
            made = sync_tasks(market)
            blocked, lifted = apply_block_rules(market)
            pruned = prune_locations(market)
        except Exception:
            db.session.rollback()
            log.exception("run-daily FAILED for market %s", market)
            click.echo(f"{market}: FAILED (see the traceback above).", err=True)
            failed = True
            continue
        click.echo(f"{market}: {made} new task(s), {blocked} blocked, {lifted} block(s) lifted, {pruned} old location(s) deleted.")
    if failed:
        sys.exit(1)
