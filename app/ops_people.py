"""Roster and attendance, and the imports that feed payroll (orders, timesheets, the migration from the sheets)."""

import uuid
from datetime import date, timedelta

import sqlalchemy as sa
from flask import Response, abort, flash, g, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import compliance, imports, pay
from .forms import CsvForm, ShiftForm
from .models import Client, DailyActivity, LeaveRequest, Rider, RiderClient, RosterShift, db, today
from .operator import bp
from .policy import audit, get_rider_or_404, riders_query


def _week(value: str | None) -> date:
    try:
        day = date.fromisoformat(value) if value else today()
    except ValueError:
        day = today()
    return day - timedelta(days=day.weekday())


def _stores() -> list[str]:
    stores = db.session.scalars(sa.select(RiderClient.store).join(Rider).where(
        Rider.market.in_(g.user.markets), RiderClient.store.is_not(None)).distinct()).all()
    return sorted(set(stores) | set(db.session.scalars(sa.select(RosterShift.store).where(RosterShift.market.in_(g.user.markets)).distinct())))


def _store_riders(store: str) -> list[Rider]:
    return db.session.scalars(riders_query(g.user).join(RiderClient).where(RiderClient.store == store,
                              Rider.status.notin_(("exited", "inactive"))).distinct().order_by(Rider.staff_id)).all()


@bp.get("/roster")
def roster():
    """Plan the week per store. A blocked rider can't be dropped into a slot: the gate comes from compliance."""
    stores = _stores()
    store = request.args.get("store") if request.args.get("store") in stores else (stores[0] if stores else None)
    monday = _week(request.args.get("week"))
    days = [monday + timedelta(days=i) for i in range(7)]
    riders = _store_riders(store) if store else []
    shifts = db.session.scalars(sa.select(RosterShift).where(RosterShift.market.in_(g.user.markets), RosterShift.store == store,
                                                             RosterShift.shift_date.between(days[0], days[-1]))).all()
    by_cell = {(s.rider_id, s.shift_date): s for s in shifts if s.rider_id}
    gates = {day: compliance.gates_for(riders, day) for day in days}
    open_shifts = sorted((s for s in shifts if s.rider_id is None), key=lambda s: (s.shift_date, s.start))
    counts = {"rostered": len(by_cell), "blocked": 0, "uncovered": len(open_shifts), "off": 0}
    for r in riders:
        for day in days:
            if (r.id, day) not in by_cell:
                gate = gates[day][r.id]
                counts["blocked" if not gate.can_roster and not gate.status_reason else "off"] += 1
    form = ShiftForm()
    form.rider.choices = [SelectChoice("", "Open shift (needs cover)")] + [SelectChoice(str(r.id), f"{r.code} · {r.full_name}") for r in riders]
    form.shift_date.data = max(monday, today()) if monday + timedelta(days=6) >= today() else monday
    return render_template("operator/roster.html", stores=stores, store=store, days=days, riders=riders, by_cell=by_cell, gates=gates,
                           open_shifts=open_shifts, counts=counts, form=form, monday=monday,
                           published=bool(shifts) and all(s.published for s in shifts))


def _back(store, day):
    return redirect(url_for("operator.roster", store=store, week=_week(day.isoformat()).isoformat()))


@bp.post("/roster/shifts")
def add_shift():
    store = request.form.get("store")
    if store not in _stores():
        abort(404)
    form = ShiftForm()
    form.rider.choices = [SelectChoice("", "")] + [SelectChoice(str(r.id), r.code) for r in _store_riders(store)]
    if not form.validate_on_submit():
        flash(next(iter(form.errors.values()))[0])
        return redirect(url_for("operator.roster", store=store))
    day, rider = form.shift_date.data, None
    if form.rider.data:
        rider = get_rider_or_404(g.user, uuid.UUID(form.rider.data))
        gate = compliance.gate_of(rider, day)
        if not gate.can_roster:
            flash(f"{rider.code} can't take a slot on {day:%a %d %b}: {gate.label.lower()}.")
            return _back(store, day)
        if db.session.scalar(sa.select(RosterShift.id).where(RosterShift.rider_id == rider.id, RosterShift.shift_date == day)):
            flash(f"{rider.code} already has a shift on {day:%a %d %b}.")
            return _back(store, day)
    db.session.add(RosterShift(market=rider.market if rider else g.user.markets[0], rider_id=rider.id if rider else None, store=store,
                               mode=rider.mode if rider else "biker", shift_date=day, start=form.start.data, end=form.end.data,
                               break_at=form.break_at.data or None))
    db.session.commit()
    return _back(store, day)


@bp.post("/roster/shifts/<uuid:shift_id>/delete")
def delete_shift(shift_id: uuid.UUID):
    shift = db.session.scalar(sa.select(RosterShift).where(RosterShift.id == shift_id, RosterShift.market.in_(g.user.markets))) or abort(404)
    store, day = shift.store, shift.shift_date
    db.session.delete(shift)
    db.session.commit()
    return _back(store, day)


@bp.post("/roster/<any(copy, publish):action>")
def roster_week(action: str):
    store, monday = request.form.get("store"), _week(request.form.get("week"))
    if store not in _stores():
        abort(404)
    week = sa.and_(RosterShift.market.in_(g.user.markets), RosterShift.store == store,
                   RosterShift.shift_date.between(monday, monday + timedelta(days=6)))
    if action == "publish":
        db.session.execute(sa.update(RosterShift).where(week).values(published=True))
        flash("Published: the week is final. Send riders their shifts.")
    else:
        if db.session.scalar(sa.select(RosterShift.id).where(week).limit(1)):
            flash("This week already has shifts. Clear them first or edit them.")
            return redirect(url_for("operator.roster", store=store, week=monday.isoformat()))
        last = db.session.scalars(sa.select(RosterShift).where(RosterShift.market.in_(g.user.markets), RosterShift.store == store,
                                  RosterShift.shift_date.between(monday - timedelta(days=7), monday - timedelta(days=1)))).all()
        gaps = 0
        for s in last:
            day = s.shift_date + timedelta(days=7)
            rider_id = s.rider_id
            if s.rider and not compliance.gate_of(s.rider, day).can_roster:
                rider_id, gaps = None, gaps + 1  # blocked now: the slot stays, as an open shift
            db.session.add(RosterShift(market=s.market, rider_id=rider_id, store=store, mode=s.mode, shift_date=day, start=s.start,
                                       end=s.end, break_at=s.break_at))
        flash(f"Copied {len(last)} shifts from last week" + (f"; {gaps} became open shifts because the rider is blocked." if gaps else "."))
    db.session.commit()
    return redirect(url_for("operator.roster", store=store, week=monday.isoformat()))


# --- Attendance and imports -----------------------------------------------------------------

def _clients() -> list[Client]:
    return db.session.scalars(sa.select(Client).where(Client.market.in_(g.user.markets)).order_by(Client.name)).all()


@bp.get("/attendance")
def attendance():
    """Attendance against client timesheets: only days far enough apart need a person."""
    rows = db.session.scalars(sa.select(DailyActivity).join(Rider).where(
        Rider.market.in_(g.user.markets), DailyActivity.reconciliation.in_(("flagged", "disputed")))
        .order_by(DailyActivity.reconciliation != "flagged", DailyActivity.work_date.desc()).limit(100)).all()
    recent = db.session.scalars(sa.select(DailyActivity).join(Rider).where(Rider.market.in_(g.user.markets))
                                .order_by(DailyActivity.work_date.desc(), Rider.staff_id).limit(30)).all()
    return render_template("operator/attendance.html", rows=rows, recent=recent, clients=_clients(), form=CsvForm(),
                           leave_pending=db.session.scalar(sa.select(sa.func.count(LeaveRequest.id)).join(Rider).where(
                               Rider.market.in_(g.user.markets), LeaveRequest.status == "pending")))


@bp.post("/attendance/<uuid:activity_id>/<any(accept, dispute):decision>")
def resolve_day(activity_id: uuid.UUID, decision: str):
    row = db.session.scalar(sa.select(DailyActivity).join(Rider).where(DailyActivity.id == activity_id, Rider.market.in_(g.user.markets)))
    if row is None:
        abort(404)
    row.reconciliation = "accepted" if decision == "accept" else "disputed"
    if row.reconciliation == "disputed":  # a dispute adds a flag to the rider's payout
        pay.mark_stale(row.rider.market, row.work_date, row.work_date)
    db.session.commit()
    audit(f"attendance_{row.reconciliation}", g.user.id, f"rider={row.rider_id}")
    return redirect(url_for("operator.attendance"))


def _client_or_404(value) -> Client:
    try:
        client = db.session.get(Client, uuid.UUID(value or ""))
    except ValueError:
        client = None
    if client is None or client.market not in g.user.markets:
        abort(404)
    return client


def _report_flash(report: imports.Report, words: dict) -> None:
    parts = [f"{report.counts.get(k, 0)} {w}" for k, w in words.items() if report.counts.get(k)]
    flash(("; ".join(parts) or "Nothing imported") + "." + (" " + " ".join(report.problems[:5]) if report.problems else ""))


@bp.post("/imports/<any(orders, timesheet):kind>")
def import_activity(kind: str):
    client, form = _client_or_404(request.form.get("client")), CsvForm()
    if not form.validate_on_submit():
        flash(form.file.errors[0] if form.file.errors else "Choose a CSV file.")
        return redirect(url_for("operator.attendance"))
    data = form.file.data.read()
    if kind == "orders":
        report = imports.import_orders(client, (request.form.get("store") or "").strip().upper()[:32] or None, data)
        words = {"billed": "billable orders added", "duplicates": "already here", "cancelled": "cancelled (left out)",
                 "unfilled": "with no rider (left out)", "problems": "rows with a problem"}
    else:
        report = imports.import_timesheet(client, data)
        words = {"matched": "days matched", "flagged": "days for a person to check", "problems": "rows with a problem"}
    db.session.commit()
    audit(f"{kind}_imported", g.user.id, f"client={client.id} " + " ".join(f"{k}={v}" for k, v in report.counts.items()))
    _report_flash(report, words)
    return redirect(url_for("operator.attendance"))


TEMPLATES = {"timesheet": imports.TIMESHEET_COLUMNS, "orders": imports.ORDER_COLUMNS,
             "riders": imports.RIDER_COLUMNS + ("phone", "platform_id", "client", "store", "iban", "visa_number", "visa_expiry",
                                                "emirates_id_number", "emirates_id_expiry", "licence_number", "licence_expiry"),
             "balances": imports.BALANCE_COLUMNS + ("monthly_instalment", "consent")}


@bp.get("/imports/<any(timesheet, orders, riders, balances):kind>-template.csv")
def import_template(kind: str):
    return Response(",".join(TEMPLATES[kind]) + "\n", mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={kind}-template.csv"})


@bp.route("/riders/import", methods=["GET", "POST"])
def migrate():
    """The migration from the sheets: a dry run first; nothing is saved until the file passes."""
    market, form, report, kind = g.user.markets[0], CsvForm(), None, request.form.get("kind", "riders")
    if form.validate_on_submit() and kind in ("riders", "balances"):
        save = request.form.get("save") == "yes"
        data = form.file.data.read()
        report = (imports.import_riders if kind == "riders" else imports.import_balances)(market, data, save=False)
        if save and report.problems:
            flash("Not saved: the file still has problems. Fix them and run it again.")
            save = False
        if save:
            (imports.import_riders if kind == "riders" else imports.import_balances)(market, data, save=True)
            db.session.commit()
            audit(f"{kind}_migrated", g.user.id, " ".join(f"{k}={v}" for k, v in report.counts.items()))
            flash(f"Imported. {report.counts.get('ready', 0) + report.counts.get('missing_expiry', 0)} rows saved.")
            return redirect(url_for("operator.riders"))
        db.session.rollback()
    return render_template("operator/import.html", form=form, report=report, kind=kind)
