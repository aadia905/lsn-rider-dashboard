"""Operator screens for people: tasks, roster, attendance, leave, performance and blocking, absconding, exit, grievances."""

import uuid
from datetime import date, time, timedelta

import sqlalchemy as sa
from flask import abort, flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms.fields import SelectChoice

from . import ledger, payouts, settings, workflows
from .formulas import FormulaError
from .forms import (BlockForm, ChecksForm, ExitForm, InterventionForm, LeaveDecisionForm, OperatorLeaveForm, OwnerForm, ReplyForm,
                    TaskDoneForm, TaskMarketForm)
from .models import (EXIT_CHECKS, GRIEVANCE_CATEGORIES, Asset, Attendance, Grievance, Intervention, Leave, Loan, OperatorMarket, Rider,
                     RosterShift, Task, User, assign_vehicle, db, today, utcnow)
from .operator import _market, bp
from .policy import audit, get_rider_or_404, riders_query


def _markets() -> list[str]:
    return [_market()] if _market() else g.user.markets


def _operators(market: str) -> list[User]:
    # the super operator is offered only to the super operator, not to every market's operators
    return db.session.scalars(sa.select(User).where(User.role == "operator", User.active, sa.or_(
        User.is_super & bool(g.user.is_super), User.id.in_(sa.select(OperatorMarket.user_id).where(OperatorMarket.market == market)))).order_by(User.email)).all()


def _owner_choices(market: str) -> list[SelectChoice]:
    return [SelectChoice("", "Nobody yet")] + [SelectChoice(str(u.id), u.email) for u in _operators(market)]


# --- Tasks -------------------------------------------------------------------------------

@bp.route("/tasks", methods=["GET", "POST"])
def tasks():
    """Open work, soonest due first: renewals (visa T-60, licence T-30...), service bookings, return-to-work checklists."""
    for market in g.user.markets:
        workflows.sync(market)
    form = TaskMarketForm()
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]
    form.owner.choices = _owner_choices(form.market.data or g.user.markets[0])
    if form.validate_on_submit():
        owner = uuid.UUID(form.owner.data) if form.owner.data else None
        db.session.add(Task(market=form.market.data, kind="other", title=form.title.data, due_date=form.due_date.data, owner_id=owner))
        db.session.commit()
        audit("task_created", g.user.id)
        return redirect(url_for("operator.tasks"))
    query = sa.select(Task).where(Task.market.in_(_markets()), Task.status == "open")
    if request.args.get("mine"):
        query = query.where(Task.owner_id == g.user.id)
    rows = db.session.scalars(query.order_by(Task.due_date, Task.title)).all()
    owners = {m: _owner_choices(m) for m in g.user.markets}
    return render_template("operator/tasks.html", rows=rows, form=form, owners=owners, mine=bool(request.args.get("mine")),
                           market=_market(), today=today())


def _task_or_404(task_id: uuid.UUID) -> Task:
    return db.session.scalar(sa.select(Task).where(Task.id == task_id, Task.market.in_(g.user.markets))) or abort(404)


@bp.post("/tasks/<uuid:task_id>/owner")
def task_owner(task_id: uuid.UUID):
    task = _task_or_404(task_id)
    form = OwnerForm()
    form.owner.choices = _owner_choices(task.market)
    if form.validate_on_submit():
        task.owner_id = uuid.UUID(form.owner.data) if form.owner.data else None
        db.session.commit()
        audit("task_assigned", g.user.id, f"task={task.id}")
    return redirect(url_for("operator.tasks"))


@bp.route("/tasks/<uuid:task_id>/done", methods=["GET", "POST"])
def task_done(task_id: uuid.UUID):
    """Close a task. A renewal's cost can become a loan the rider repays after a moratorium."""
    task = _task_or_404(task_id)
    form = TaskDoneForm()
    if not task.rider_id:
        del form.to_loan, form.instalment, form.moratorium_days
    if form.validate_on_submit():
        task.status, task.done_at, task.done_by = "done", utcnow(), g.user.id
        if task.rider_id and form.to_loan.data:
            db.session.add(Loan(rider_id=task.rider_id, name=task.title.replace("Renew ", "")[:80], principal=form.cost.data,
                                instalment=form.instalment.data, start_date=today(task.market),
                                moratorium_days=form.moratorium_days.data or 0, created_by=g.user.id))
        db.session.commit()
        audit("task_done", g.user.id, f"task={task.id}")
        flash(f"Done: {task.title}." + (" The cost is now a loan on the rider." if task.rider_id and form.to_loan.data else ""))
        return redirect(url_for("operator.tasks"))
    return render_template("operator/form_page.html", form=form, heading=task.title, back=url_for("operator.tasks"), submit="Mark done",
                           intro="Record what it cost, if anything. Renewal costs can be recovered from the rider as a loan.")


# --- Roster and attendance -----------------------------------------------------------------

def _day() -> date:
    try:
        return date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        return today()


def _hhmm(value: str) -> time | None:
    try:
        return time.fromisoformat(value) if value else None
    except ValueError:
        return None


@bp.route("/roster", methods=["GET", "POST"])
def roster():
    """One day's shifts, edited directly: a start time, and an end only when it isn't 10 hours later. Riders who can't work that day say why (gating)."""
    day = _day()
    riders = db.session.scalars(riders_query(g.user).where(Rider.market.in_(_markets()), Rider.status.in_(("active", "on_hold")))
                                .order_by(Rider.full_name)).all()
    shifts = {s.rider_id: s for s in db.session.scalars(sa.select(RosterShift).where(RosterShift.shift_date == day,
                                                                                     RosterShift.rider_id.in_([r.id for r in riders])))}
    pre = workflows.gate_data(riders, day)
    reasons = {r.id: workflows.rosterable(r, day, pre=pre) for r in riders}
    back_today = set(db.session.scalars(sa.select(Leave.rider_id).where(Leave.status == "approved", Leave.end_date == day - timedelta(days=1))))
    errors = {}
    if request.method == "POST" and FlaskForm().validate_on_submit():
        for rider in riders:
            start = request.form.get(f"start-{rider.id}", "")
            end = request.form.get(f"end-{rider.id}", "")
            shift = shifts.get(rider.id)
            if not start:
                if shift:
                    db.session.delete(shift)
                continue
            s, e = _hhmm(start), _hhmm(end) if end else None
            if s is None or (end and e is None):
                errors[rider.id] = "Use a time like 08:00."
            elif e == s:
                errors[rider.id] = "The end can't be the start time. Leave the end empty for a 10-hour shift."
            elif reasons[rider.id]:
                errors[rider.id] = f"Can't be rostered: {reasons[rider.id]}."
            else:
                if shift is None:
                    shift = RosterShift(rider_id=rider.id, shift_date=day)
                    db.session.add(shift)
                shift.start_time, shift.end_set = s, e
        if errors:
            db.session.rollback()
        else:
            db.session.commit()
            audit("roster_saved", g.user.id, f"date={day}")
            flash(f"Roster for {day:%d %b %Y} saved.")
            return redirect(url_for("operator.roster", date=day.isoformat(), market=_market()))
    return render_template("operator/roster.html", day=day, riders=riders, shifts=shifts, reasons=reasons, errors=errors,
                           back_today=back_today, form=FlaskForm(), market=_market(), timedelta=timedelta)


@bp.get("/attendance")
def attendance():
    """Shift adherence for a day: the roster against logins, logouts and idle time."""
    day = _day()
    riders = db.session.scalars(riders_query(g.user).where(Rider.market.in_(_markets())).order_by(Rider.full_name)).all()
    ids = [r.id for r in riders]
    shifts = {s.rider_id: s for s in db.session.scalars(sa.select(RosterShift).where(RosterShift.shift_date == day, RosterShift.rider_id.in_(ids)))}
    seen = {a.rider_id: a for a in db.session.scalars(sa.select(Attendance).where(Attendance.work_date == day, Attendance.rider_id.in_(ids)))}
    rows = [(r, shifts.get(r.id), seen.get(r.id)) for r in riders if r.id in shifts or r.id in seen]
    return render_template("operator/attendance.html", day=day, rows=rows, market=_market(), timedelta=timedelta)


# --- Leave -----------------------------------------------------------------------------------

@bp.get("/leave")
def leave():
    rows = db.session.scalars(sa.select(Leave).join(Rider).where(Rider.market.in_(_markets()), sa.or_(
        Leave.status == "requested", sa.and_(Leave.status == "approved", Leave.end_date >= today() - timedelta(days=7))))
        .order_by(Leave.status != "requested", Leave.start_date)).all()
    return render_template("operator/leave.html", rows=rows, form=LeaveDecisionForm(), today=today())


@bp.post("/leave/<uuid:leave_id>")
def decide_leave(leave_id: uuid.UUID):
    row = db.session.scalar(sa.select(Leave).join(Rider).where(Leave.id == leave_id, Rider.market.in_(g.user.markets))) or abort(404)
    form = LeaveDecisionForm()
    if form.validate_on_submit() and row.status == "requested" and (form.approve.data or form.reject.data):
        row.status = "approved" if form.approve.data else "rejected"
        row.paid, row.decided_by = bool(form.paid.data) and form.approve.data, g.user.id
        if form.approve.data:  # the roster excludes them; drop shifts already planned on those days
            db.session.execute(sa.delete(RosterShift).where(RosterShift.rider_id == row.rider_id,
                                                            RosterShift.shift_date.between(row.start_date, row.end_date)))
        db.session.commit()
        audit("leave_" + row.status, g.user.id, f"leave={row.id}")
        flash(f"Leave for {row.rider.full_name}: {row.status}.")
    return redirect(url_for("operator.leave"))


@bp.route("/riders/<uuid:rider_id>/leave", methods=["GET", "POST"])
def add_leave(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = OperatorLeaveForm()
    if form.validate_on_submit():
        db.session.add(Leave(rider_id=rider.id, start_date=form.start_date.data, end_date=form.end_date.data, reason=form.reason.data or None,
                             status="approved", paid=form.paid.data, decided_by=g.user.id))
        db.session.execute(sa.delete(RosterShift).where(RosterShift.rider_id == rider.id,
                                                        RosterShift.shift_date.between(form.start_date.data, form.end_date.data)))
        db.session.commit()
        audit("leave_approved", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/form_page.html", form=form, heading=f"Leave for {rider.full_name}", submit="Approve leave",
                           back=url_for("operator.rider", rider_id=rider.id),
                           intro="Approved at once. The rider comes off the roster for these days and goes back on after.")


# --- Performance, interventions, blocking ------------------------------------------------------

@bp.get("/performance")
def performance():
    """Engagement first: flags lead to a logged conversation and action plan. Blocking only where a market allows it."""
    flagged = []
    for market in _markets():
        for rider_id, reasons in workflows.performance_flags(market).items():
            flagged.append((db.session.get(Rider, rider_id), reasons))
    flagged.sort(key=lambda row: row[0].full_name)
    recent = db.session.scalars(sa.select(Intervention).join(Rider).where(Rider.market.in_(_markets()))
                                .order_by(Intervention.logged_on.desc()).limit(30)).all()
    blocked = db.session.scalars(riders_query(g.user).where(Rider.market.in_(_markets()), Rider.blocked_at.is_not(None),
                                                            Rider.status != "absconded").order_by(Rider.full_name)).all()
    allowed = {m: settings.flag(m, "blocking_enabled") for m in g.user.markets}
    return render_template("operator/performance.html", flagged=flagged, recent=recent, blocked=blocked, allowed=allowed,
                           form=FlaskForm(), today=today())


@bp.route("/riders/<uuid:rider_id>/intervention", methods=["GET", "POST"])
def intervention(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = InterventionForm(flag=request.args.get("flag", "")[:120] or None)
    if form.validate_on_submit():
        db.session.add(Intervention(rider_id=rider.id, logged_on=today(rider.market), flag=form.flag.data, action_plan=form.action_plan.data,
                                    follow_up_on=form.follow_up_on.data, outcome=form.outcome.data or None, logged_by=g.user.id))
        db.session.commit()
        audit("intervention_logged", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/form_page.html", form=form, heading=f"Log a conversation with {rider.full_name}", submit="Save",
                           back=url_for("operator.performance"), intro="What the flag was, what you agreed, and when to check again.")


@bp.route("/riders/<uuid:rider_id>/block", methods=["GET", "POST"])
def block_rider(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if not settings.flag(rider.market, "blocking_enabled"):
        flash(f"Blocking is off in {rider.market}. Log an intervention instead, or turn blocking on in Settings.")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    form = BlockForm()
    if form.validate_on_submit():
        workflows.block(rider, form.reason.data)
        db.session.commit()
        audit("rider_blocked", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/form_page.html", form=form, heading=f"Block {rider.full_name}", submit="Block",
                           back=url_for("operator.rider", rider_id=rider.id), intro="A blocked rider can't be rostered. They're still paid for work done.")


@bp.post("/riders/<uuid:rider_id>/unblock")
def unblock_rider(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if FlaskForm().validate_on_submit() and rider.status != "absconded":
        workflows.unblock(rider)
        db.session.commit()
        audit("rider_unblocked", g.user.id, f"rider={rider.id}")
    return redirect(url_for("operator.rider", rider_id=rider.id))


# --- Absconding --------------------------------------------------------------------------------

@bp.get("/absconding")
def absconding():
    suspects = [row for m in _markets() for row in workflows.suspected_absconding(m)]
    gone = db.session.scalars(riders_query(g.user).where(Rider.market.in_(_markets()), Rider.status == "absconded").order_by(Rider.full_name)).all()
    owed = ledger.outstanding_many([r.id for r in gone])
    return render_template("operator/absconding.html", suspects=suspects, gone=[(r, owed[r.id]) for r in gone], form=FlaskForm(),
                           days={m: int(settings.number(m, "absconding_days")) for m in g.user.markets})


@bp.post("/riders/<uuid:rider_id>/contacted")
def contacted(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if FlaskForm().validate_on_submit():
        rider.last_contact_on = today(rider.market)
        db.session.commit()
        audit("rider_contacted", g.user.id, f"rider={rider.id}")
    back = url_for("operator.rider", rider_id=rider.id) if request.form.get("next") == "rider" else url_for("operator.absconding")
    return redirect(back)  # a fixed choice, never a URL from the form


@bp.post("/riders/<uuid:rider_id>/absconded")
def mark_absconded(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if FlaskForm().validate_on_submit() and rider.status in ("active", "on_hold", "inactive"):
        workflows.mark_absconded(rider)
        db.session.commit()
        audit("rider_absconded", g.user.id, f"rider={rider.id}")
        flash(f"{rider.full_name} is marked absconded: login blocked, loans frozen. Record recoveries or ask for a write-off on Liabilities.")
    return redirect(url_for("operator.absconding"))


# --- Exit and final settlement ---------------------------------------------------------------------

@bp.route("/riders/<uuid:rider_id>/exit", methods=["GET", "POST"])
def exit_rider(rider_id: uuid.UUID):
    """Exit: last day -> asset return checklist -> final settlement (earnings to the last day, every liability netted)."""
    rider = get_rider_or_404(g.user, rider_id)
    form = ExitForm(prefix="exit", data={"exit_date": rider.exit_date})
    checks = ChecksForm(prefix="checks", data={"checks": list(rider.checks)})
    checks.checks.choices = [SelectChoice(k, v) for k, v in EXIT_CHECKS.items()]
    if rider.status == "exited":
        return redirect(url_for("operator.rider", rider_id=rider.id))
    if request.form.get("exit-exit_date") is not None and form.validate_on_submit():
        rider.exit_date = form.exit_date.data
        db.session.commit()
        audit("exit_started", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.exit_rider", rider_id=rider.id))
    if request.form.get("save_checks") and checks.validate_on_submit():
        ticked = set(checks.checks.data)
        if "vehicle" in ticked:
            for asset in db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id)):
                assign_vehicle(asset, None)  # back to the pool
        rider.exit_checks = ",".join(k for k in EXIT_CHECKS if k in ticked)
        db.session.commit()
        audit("exit_checklist", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.exit_rider", rider_id=rider.id))
    return render_template("operator/exit.html", rider=rider, form=form, checks=checks, exit_checks=EXIT_CHECKS,
                           owed=ledger.balances(rider), outstanding=ledger.outstanding(rider), settle=FlaskForm())


@bp.post("/riders/<uuid:rider_id>/settle")
def settle_rider(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if not FlaskForm().validate_on_submit() or rider.status == "exited":
        return redirect(url_for("operator.rider", rider_id=rider.id))
    if rider.exit_date is None or set(EXIT_CHECKS) - rider.checks:
        flash("Set the last working day and finish the checklist first.")
        return redirect(url_for("operator.exit_rider", rider_id=rider.id))
    try:
        slips = payouts.final_settlement(rider)
    except FormulaError as error:  # a rule failed: nothing is locked and the rider stays on the books
        db.session.rollback()
        flash(str(error))
        return redirect(url_for("operator.exit_rider", rider_id=rider.id))
    rider.status = "exited"
    db.session.commit()
    audit("final_settlement", g.user.id, f"rider={rider.id} payouts={len(slips)}")
    if not slips:
        flash("No settlement payout: no client of the rider has a rate card in force for the settlement cycle. "
              "What they still owe stays on the liability book.")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    flash("Final settlement done. It goes in the next bank file." if any(s.net > 0 for s in slips)
          else "Final settlement done. There is nothing to pay: what the rider still owes stays on the liability book.")
    return redirect(url_for("operator.payslip", payout_id=slips[-1].id))


# --- Grievances ---------------------------------------------------------------------------------------

SUGGESTED = {  # agent-assisted: a starting reply per category, edited by the operator before sending
    "pay": "Thanks for raising this. We've checked your payslip for the period: ",
    "documents": "Thanks. Please upload the new document from your page, or bring the original to the office on ",
    "vehicle": "Thanks for telling us. Please bring the vehicle to the workshop on ",
    "roster": "Thanks. We've looked at your shifts and ",
    "other": "Thanks for getting in touch. ",
}


@bp.get("/grievances")
def grievances():
    rows = db.session.scalars(sa.select(Grievance).join(Rider).where(Rider.market.in_(_markets()))
                              .order_by(Grievance.status != "open", Grievance.created_at.desc()).limit(100)).all()
    return render_template("operator/grievances.html", rows=rows, categories=GRIEVANCE_CATEGORIES)


@bp.route("/grievances/<uuid:grievance_id>", methods=["GET", "POST"])
def grievance(grievance_id: uuid.UUID):
    row = db.session.scalar(sa.select(Grievance).join(Rider).where(Grievance.id == grievance_id, Rider.market.in_(g.user.markets))) or abort(404)
    form = ReplyForm(data={"reply": row.reply or SUGGESTED[row.category]})
    if form.validate_on_submit():
        row.reply, row.replied_by, row.replied_at = form.reply.data, g.user.id, utcnow()
        row.status = "closed" if form.close.data else "answered"
        db.session.commit()
        audit("grievance_answered", g.user.id, f"grievance={row.id}")
        return redirect(url_for("operator.grievances"))
    return render_template("operator/grievance.html", row=row, form=form, categories=GRIEVANCE_CATEGORIES)
