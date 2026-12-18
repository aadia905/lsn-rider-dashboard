"""Compliance, part of the Riders section: the eight workflows and their open cases, the gate policy, performance, leave and grievances."""

import uuid

import sqlalchemy as sa
from flask import abort, flash, g, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import compliance
from .forms import CaseForm, GrievanceForm, LeaveForm, PerformanceForm, ReplyForm
from .models import TEAMS, ComplianceCase, GatePolicy, Grievance, LeaveRequest, PerformanceFlag, Rider, RosterShift, User, db, today
from .operator import bp
from .policy import audit, get_rider_or_404, riders_query

MANUAL = ("acc", "exit", "ins", "visa", "dl")  # what a person may open by hand; the rest come from the data


def _rider_choices() -> list[SelectChoice]:
    riders = db.session.scalars(riders_query(g.user).where(Rider.status.notin_(("exited",))).order_by(Rider.staff_id)).all()
    return [SelectChoice(str(r.id), f"{r.code} · {r.full_name}") for r in riders]


def _case_or_404(case_id: uuid.UUID) -> ComplianceCase:
    return db.session.scalar(sa.select(ComplianceCase).where(ComplianceCase.id == case_id,
                                                             ComplianceCase.market.in_(g.user.markets))) or abort(404)


@bp.get("/compliance")
def old_compliance():
    """Compliance was folded into Riders; old links keep working."""
    return redirect(url_for("operator.cases", wf=request.args.get("wf"), rider=request.args.get("rider")))


@bp.get("/riders/cases")
def cases():
    """Everyone's open cases, one workflow at a time, with the gate policy below."""
    for market in g.user.markets:
        compliance.sync(market)
    wf = request.args.get("wf") if request.args.get("wf") in compliance.WORKFLOWS else "visa"
    open_counts = dict(db.session.execute(sa.select(ComplianceCase.workflow, sa.func.count()).where(
        ComplianceCase.market.in_(g.user.markets), ComplianceCase.status == "open").group_by(ComplianceCase.workflow)).all())
    cases = db.session.scalars(sa.select(ComplianceCase).where(
        ComplianceCase.market.in_(g.user.markets), ComplianceCase.status == "open", ComplianceCase.workflow == wf)
        .order_by(ComplianceCase.due_date.is_(None), ComplianceCase.due_date)).all()
    owners = {u.id: u.email for u in db.session.scalars(sa.select(User).where(User.id.in_([c.owner_user for c in cases if c.owner_user])))}
    form = CaseForm()
    form.workflow.choices = [SelectChoice(k, compliance.WORKFLOWS[k][0]) for k in MANUAL]
    form.workflow.data = wf if wf in MANUAL else "acc"
    form.rider.choices = _rider_choices()
    form.rider.data = request.args.get("rider")  # "Start a case" on a rider's page
    form.due.data = today()
    flags = db.session.scalars(sa.select(PerformanceFlag).join(Rider).where(Rider.market.in_(g.user.markets), ~PerformanceFlag.resolved)
                               .order_by(PerformanceFlag.review_date)).all()
    perf_form = PerformanceForm(prefix="perf")
    perf_form.rider.choices = _rider_choices()
    market = g.user.markets[0]
    return render_template("operator/cases.html", wf=wf, workflows=compliance.WORKFLOWS, open_counts=open_counts, cases=cases,
                           owners=owners, form=form, flags=flags, perf_form=perf_form, policy=compliance.policy(market),
                           conditions=compliance.CONDITIONS, payout_words=compliance.PAYOUT_WORDS, teams=TEAMS, market=market,
                           can_edit=g.user.in_team())


@bp.post("/compliance/cases")
def new_case():
    form = CaseForm()
    form.workflow.choices = [SelectChoice(k, k) for k in MANUAL]
    form.rider.choices = _rider_choices()
    if not form.validate_on_submit():
        flash(next(iter(form.errors.values()))[0])
        return redirect(url_for("operator.cases", wf=request.form.get("workflow")))
    rider = get_rider_or_404(g.user, uuid.UUID(form.rider.data))
    case = compliance.open_case(rider.market, form.workflow.data, f"{form.title.data} · {rider.code}", rider=rider, due=form.due.data)
    db.session.commit()
    audit("case_opened", g.user.id, f"rider={rider.id} case={case.id}")
    flash(f"Case opened: {case.title}.")
    return redirect(url_for("operator.cases", wf=case.workflow))


@bp.post("/cases/<uuid:case_id>/<any(advance, close, take):action>")
def case_action(case_id: uuid.UUID, action: str):
    case = _case_or_404(case_id)
    if case.status != "open":
        abort(409)
    if action == "advance":
        compliance.advance(case)
    elif action == "close":
        compliance.close(case)
    else:
        case.owner_user = g.user.id
    db.session.commit()
    audit({"advance": "case_advanced", "close": "case_closed", "take": "case_taken"}[action], g.user.id,
          f"rider={case.rider_id} case={case.id}")
    back = request.form.get("back")
    if back == "rider" and case.rider_id:  # a fixed choice, never a URL from the form
        return redirect(url_for("operator.rider", rider_id=case.rider_id))
    return redirect(url_for("operator.cases", wf=case.workflow))


@bp.post("/compliance/policy")
def gate_policy():
    """Each operator chooses Block, Warn or Off. Operator admins only."""
    if not g.user.in_team():
        abort(403)
    market = request.form.get("market") if request.form.get("market") in g.user.markets else g.user.markets[0]
    allowed = {"roster": ("block", "warn", "off"), "vehicle": ("block", "warn", "off"), "payout": ("paid", "protected", "held"),
               "platform_id": ("block", "warn", "off"), "override_team": ("", *TEAMS)}
    for key, row in compliance.policy(market).items():
        for column, values in allowed.items():
            value = request.form.get(f"{key}-{column}")
            if value is not None and value in values:
                setattr(row, column, value or None)
    db.session.commit()
    audit("gate_policy_changed", g.user.id, f"market={market}")
    flash("Gate policy saved. The roster and payroll read it from now on.")
    return redirect(url_for("operator.cases"))


@bp.post("/compliance/performance")
def new_flag():
    form = PerformanceForm(prefix="perf")
    form.rider.choices = _rider_choices()
    if form.validate_on_submit():
        rider = get_rider_or_404(g.user, uuid.UUID(form.rider.data))
        db.session.add(PerformanceFlag(rider_id=rider.id, flag=form.flag.data, intervention=form.intervention.data or None,
                                       action_plan=form.action_plan.data or None, review_date=form.review_date.data))
        db.session.commit()
        audit("performance_flagged", g.user.id, f"rider={rider.id}")
    else:
        flash(next(iter(form.errors.values()))[0])
    return redirect(url_for("operator.cases", _anchor="performance"))


@bp.post("/performance/<uuid:flag_id>/resolve")
def resolve_flag(flag_id: uuid.UUID):
    flag = db.session.scalar(sa.select(PerformanceFlag).join(Rider).where(PerformanceFlag.id == flag_id, Rider.market.in_(g.user.markets)))
    if flag is None:
        abort(404)
    flag.resolved = True
    db.session.commit()
    audit("performance_resolved", g.user.id, f"rider={flag.rider_id}")
    return redirect(url_for("operator.cases", _anchor="performance"))


# --- Leave ----------------------------------------------------------------------------------

@bp.get("/leave")
def leave():
    rows = db.session.scalars(sa.select(LeaveRequest).join(Rider).where(
        Rider.market.in_(g.user.markets), sa.or_(LeaveRequest.status == "pending", LeaveRequest.end_date >= today()))
        .order_by(LeaveRequest.status != "pending", LeaveRequest.start_date)).all()
    return render_template("operator/leave.html", rows=rows)


@bp.route("/riders/<uuid:rider_id>/leave", methods=["GET", "POST"])
def add_leave(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = LeaveForm()
    if form.validate_on_submit():
        db.session.add(LeaveRequest(rider_id=rider.id, start_date=form.start_date.data, end_date=form.end_date.data,
                                    notes=form.notes.data or None))
        db.session.commit()
        return redirect(url_for("operator.leave"))
    return render_template("operator/form_page.html", form=form, title=f"Leave for {rider.code}", submit="Add request",
                           intro="It waits on the Leave page to be approved as paid or unpaid.", back=url_for("operator.rider", rider_id=rider.id))


@bp.post("/leave/<uuid:leave_id>/<any(paid, unpaid, reject):decision>")
def decide_leave(leave_id: uuid.UUID, decision: str):
    """Approving takes the rider off the roster for those dates; their shifts become open shifts to cover."""
    row = db.session.scalar(sa.select(LeaveRequest).join(Rider).where(LeaveRequest.id == leave_id, Rider.market.in_(g.user.markets),
                                                                       LeaveRequest.status == "pending"))
    if row is None:
        abort(404)
    if decision == "reject":
        row.status = "rejected"
    else:
        row.status, row.paid = "approved", decision == "paid"
        db.session.execute(sa.update(RosterShift).where(
            RosterShift.rider_id == row.rider_id, RosterShift.shift_date.between(row.start_date, row.end_date)).values(rider_id=None))
        case = compliance.open_case(row.rider.market, "leave", f"Leave {row.start_date:%d %b}–{row.end_date:%d %b} · {row.rider.code}",
                                    rider=row.rider, due=row.end_date, source_key=f"leave:{row.id}")
        case.stage = 4  # request, approval and roster are done; pay treatment is set
    db.session.commit()
    audit("leave_decided", g.user.id, f"rider={row.rider_id} decision={decision}")
    return redirect(url_for("operator.leave"))


# --- Grievances -----------------------------------------------------------------------------

@bp.route("/riders/<uuid:rider_id>/question", methods=["GET", "POST"])
def add_question(rider_id: uuid.UUID):
    """A question a rider raised by phone or at the office, logged so Support answers and tracks it."""
    rider = get_rider_or_404(g.user, rider_id)
    form = GrievanceForm()
    if form.validate_on_submit():
        db.session.add(Grievance(rider_id=rider.id, category=form.category.data, subject=form.subject.data, message=form.message.data))
        db.session.commit()
        audit("grievance_logged", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.grievances"))
    return render_template("operator/form_page.html", form=form, title=f"Question from {rider.code}", submit="Log question",
                           intro="It waits on the Grievances page for an answer.", back=url_for("operator.rider", rider_id=rider.id))


@bp.get("/grievances")
def grievances():
    rows = db.session.scalars(sa.select(Grievance).join(Rider).where(Rider.market.in_(g.user.markets))
                              .order_by(Grievance.status != "open", Grievance.created_at.desc()).limit(100)).all()
    return render_template("operator/grievances.html", rows=rows)


@bp.route("/grievances/<uuid:grievance_id>", methods=["GET", "POST"])
def grievance(grievance_id: uuid.UUID):
    row = db.session.scalar(sa.select(Grievance).join(Rider).where(Grievance.id == grievance_id, Rider.market.in_(g.user.markets)))
    if row is None:
        abort(404)
    form = ReplyForm(obj=row)
    if form.validate_on_submit():
        row.reply, row.status = form.reply.data, "resolved"
        db.session.commit()
        audit("grievance_replied", g.user.id, f"rider={row.rider_id}")
        flash("Answer saved and the question closed.")
        return redirect(url_for("operator.grievances"))
    return render_template("operator/grievance.html", row=row, form=form)

