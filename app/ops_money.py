"""Operator screens for money: loans, deduction heads, settings, the liability book, payslips, the bank file, margins."""

import csv
import io
import uuid
from decimal import Decimal

import sqlalchemy as sa
from flask import Response, abort, flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms import DecimalField, SelectField
from wtforms.fields import SelectChoice
from wtforms.validators import InputRequired, NumberRange

from . import ledger, settings
from .forms import AdjustmentForm, HeadForm, LoanForm, TransferForm
from .models import (CURRENCY, AuditEvent, DeductionHead, LiabilityAdjustment, Loan, Payout, PayoutLine, PayoutPeriod, Rider, db, today)
from .operator import _csv_cell, _market, _period_or_404, bp
from .policy import audit, get_rider_or_404, riders_query


def _payout_or_404(payout_id: uuid.UUID) -> Payout:
    return db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.id == payout_id, PayoutPeriod.market.in_(g.user.markets))) \
        or abort(404)


# --- Loans -----------------------------------------------------------------------------------

@bp.route("/riders/<uuid:rider_id>/loans/new", methods=["GET", "POST"])
def new_loan(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = LoanForm(start_date=today(rider.market))
    if form.validate_on_submit():
        if form.instalment.data > form.principal.data:
            form.instalment.errors.append("The instalment can't be more than the loan.")
        else:
            loan = Loan(rider_id=rider.id, name=form.name.data, principal=form.principal.data, instalment=form.instalment.data,
                        start_date=form.start_date.data, moratorium_days=form.moratorium_days.data, created_by=g.user.id)
            db.session.add(loan)
            db.session.commit()
            audit("loan_created", g.user.id, f"rider={rider.id} loan={loan.id}")
            flash(f"Loan added. The first instalment comes off the pay cycle that includes {loan.first_deduction:%d %b %Y}.")
            return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/form_page.html", form=form, heading=f"Lend to {rider.full_name}", submit="Add loan",
                           back=url_for("operator.rider", rider_id=rider.id),
                           intro="E.g. a driving licence loan. Nothing is deducted during the moratorium; then one instalment each pay cycle "
                                 "until it's repaid. The rider sees what's left in their app.")


# --- Deduction heads and settings ----------------------------------------------------------------

def _one_market() -> str:
    return _market() or g.user.markets[0]


@bp.route("/deductions", methods=["GET", "POST"])
def deduction_heads():
    market = _one_market()
    form = HeadForm(prefix="new")
    if form.validate_on_submit():
        if db.session.scalar(sa.select(DeductionHead.id).where(DeductionHead.market == market, sa.func.lower(DeductionHead.name) == form.name.data.lower())):
            form.name.errors.append("That head already exists.")
        else:
            db.session.add(DeductionHead(market=market, name=form.name.data, priority=form.priority.data, cap=form.cap.data))
            db.session.commit()
            audit("deduction_head_created", g.user.id)
            return redirect(url_for("operator.deduction_heads", market=market))
    heads = ledger.heads(market)
    db.session.commit()
    return render_template("operator/deductions.html", heads=heads, form=form, market=market, edit=FlaskForm())


@bp.post("/deductions/<uuid:head_id>")
def edit_head(head_id: uuid.UUID):
    head = db.session.scalar(sa.select(DeductionHead).where(DeductionHead.id == head_id, DeductionHead.market.in_(g.user.markets))) or abort(404)
    if FlaskForm().validate_on_submit():
        try:
            priority = int(request.form.get("priority", ""))
            cap = Decimal(request.form["cap"]) if request.form.get("cap") else None
            if not 1 <= priority <= 999 or (cap is not None and not 0 <= cap <= 1_000_000):
                raise ValueError
        except (ValueError, ArithmeticError):
            flash("Use a priority of 1 to 999 and a cap of 0 or more (or leave the cap empty).")
        else:
            head.priority, head.cap = priority, cap
            db.session.commit()
            audit("deduction_head_updated", g.user.id, f"head={head.id}")
            flash(f"{head.name} saved. Recalculate open cycles to apply it.")
    return redirect(url_for("operator.deduction_heads", market=head.market))


@bp.route("/settings", methods=["GET", "POST"])
def market_settings():
    market = _one_market()
    attrs = {}
    for key, (label, _, kind) in settings.SETTINGS.items():
        if kind == "yes":
            attrs[key] = SelectField(label, choices=[SelectChoice("yes", "Yes"), SelectChoice("no", "No")], default=settings.get(market, key))
        else:
            attrs[key] = DecimalField(label, default=settings.number(market, key), places=None,
                                      validators=[InputRequired(message="Enter a number."), NumberRange(min=0, max=100_000)])
    form = type("SettingsForm", (FlaskForm,), attrs)()
    if form.validate_on_submit():
        for key, (_, _, kind) in settings.SETTINGS.items():
            value = getattr(form, key).data
            settings.put(market, key, value if kind == "yes" else str(value.normalize() if value % 1 else int(value)))
        db.session.commit()
        audit("settings_changed", g.user.id, f"market={market}")
        flash(f"{market} settings saved.")
        return redirect(url_for("operator.market_settings", market=market))
    return render_template("operator/settings.html", form=form, market=market)


# --- Liability book ---------------------------------------------------------------------------------

@bp.get("/liabilities")
def liabilities():
    """Everything riders owe LSN, absconded riders included; write-offs waiting for a second operator."""
    rows = []
    riders = db.session.scalars(riders_query(g.user).where(Rider.market.in_([_market()] if _market() else g.user.markets))
                                .order_by(Rider.full_name)).all()
    balances, adjustments = ledger.balances_many([r.id for r in riders]), ledger.adjustments_many([r.id for r in riders])
    for rider in riders:
        if owed := balances[rider.id]:  # recoveries and write-offs are already taken off
            rows.append((rider, owed, adjustments.get(rider.id, Decimal(0)), sum((b[3] for b in owed), Decimal(0))))
    pending = db.session.scalars(sa.select(LiabilityAdjustment).join(Rider).where(Rider.market.in_(g.user.markets),
                                                                                  LiabilityAdjustment.status == "pending")).all()
    totals: dict = {}
    for rider, _, _, total in rows:
        totals[rider.market] = totals.get(rider.market, Decimal(0)) + total
    return render_template("operator/liabilities.html", rows=rows, pending=pending, totals=totals, form=FlaskForm(), market=_market())


@bp.route("/riders/<uuid:rider_id>/adjust", methods=["GET", "POST"])
def adjust(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = AdjustmentForm()
    owed = ledger.outstanding(rider)
    if form.validate_on_submit():
        if form.amount.data > owed:
            form.amount.errors.append(f"That's more than the rider owes ({owed:,.2f}).")
        else:
            row = LiabilityAdjustment(rider_id=rider.id, kind=form.kind.data, amount=form.amount.data, note=form.note.data,
                                      requested_by=g.user.id, status="pending")
            db.session.add(row)
            db.session.commit()
            audit("liability_" + form.kind.data, g.user.id, f"rider={rider.id} adjustment={row.id}")
            flash(f"{'Recovery' if form.kind.data == 'recovery' else 'Write-off'} requested. Another operator must approve it on Liabilities.")
            return redirect(url_for("operator.liabilities"))
    return render_template("operator/form_page.html", form=form, heading=f"Recovery or write-off: {rider.full_name}", submit="Save",
                           back=url_for("operator.liabilities"), intro=f"Owed now: {owed:,.2f}. "
                                                                       "A recovery or write-off needs a second operator's approval.")


@bp.post("/adjustments/<uuid:adjustment_id>/<any(approve, reject):decision>")
def decide_adjustment(adjustment_id: uuid.UUID, decision: str):
    row = db.session.scalar(sa.select(LiabilityAdjustment).join(Rider).where(LiabilityAdjustment.id == adjustment_id,
                                                                             Rider.market.in_(g.user.markets))) or abort(404)
    if FlaskForm().validate_on_submit() and row.status == "pending":
        if row.requested_by == g.user.id:
            flash("You asked for this, so another operator must approve it.")
        elif decision == "approve" and row.amount > ledger.outstanding(row.rider):
            flash(f"The rider now owes {ledger.outstanding(row.rider):,.2f}, less than this. Turn it down and ask again for the right amount.")
        else:
            row.status, row.approved_by = ("approved" if decision == "approve" else "rejected"), g.user.id
            db.session.commit()
            audit(f"{row.kind}_{row.status}", g.user.id, f"adjustment={row.id}")
    return redirect(url_for("operator.liabilities"))


# --- Payslips, the bank file, transfers ----------------------------------------------------------------

def payslip_context(payout: Payout) -> dict:
    return {"payout": payout, "rider": payout.rider, "period": payout.period, "loans": ledger.loan_outstanding(payout.rider),
            "outstanding": ledger.outstanding(payout.rider)}


@bp.get("/payouts/<uuid:payout_id>")
def payslip(payout_id: uuid.UUID):
    payout = _payout_or_404(payout_id)
    audit("payslip_viewed", g.user.id, f"payout={payout.id}")  # shows money and the IBAN's last four: keep a trail
    history = db.session.scalars(sa.select(AuditEvent).where(sa.or_(
        AuditEvent.detail.contains(f"payout={payout.id}"), AuditEvent.detail.contains(f"period={payout.period_id}"),
        AuditEvent.detail.contains(f"rider={payout.rider_id} payouts"))).order_by(AuditEvent.at)).all()
    return render_template("payslip.html", **payslip_context(payout), history=history, operator=True, transfer=TransferForm())


def _bank_rows(period: PayoutPeriod):
    """Fixed payouts (closed period, or a locked final settlement) not yet sent, with something to pay."""
    query = sa.select(Payout).join(Rider).where(Payout.period_id == period.id, Payout.transfer_status == "pending", Payout.net > 0)
    if not period.closed_at:
        query = query.where(Payout.locked_at.is_not(None))  # an open period: only final settlements are ready
    rows = db.session.scalars(query.order_by(Rider.staff_id)).all()
    return [p for p in rows if p.rider.iban], [p for p in rows if not p.rider.iban]


@bp.get("/pay/<uuid:period_id>/bank")
def bank(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    ready, no_iban = _bank_rows(period)
    tracked = db.session.scalars(sa.select(Payout).join(Rider).where(Payout.period_id == period.id, Payout.transfer_status != "pending")
                                 .order_by(Payout.transfer_status, Rider.full_name)).all()
    return render_template("operator/bank.html", period=period, ready=ready, no_iban=no_iban, tracked=tracked, form=FlaskForm(),
                           transfer=TransferForm())


@bp.post("/pay/<uuid:period_id>/bank.csv")
def bank_file(period_id: uuid.UUID):
    """A bank-ready salary transfer file. shortcut: a generic CSV; the WPS SIF layout is still being confirmed (open question).
    With `again`, the rows already marked sent (and not since rejected or resolved), for a lost download; nothing changes."""
    period = _period_or_404(period_id)
    if not FlaskForm().validate_on_submit():
        abort(400)
    again = bool(request.form.get("again"))
    if again:
        ready = db.session.scalars(sa.select(Payout).join(Rider).where(Payout.period_id == period.id, Payout.transfer_status == "sent")
                                   .order_by(Rider.staff_id)).all()
    else:
        ready, _ = _bank_rows(period)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["staff_id", "name", "bank", "iban", "amount", "currency", "reference"])
    currency = CURRENCY[period.market]
    for p in ready:
        writer.writerow([_csv_cell(v) for v in (p.rider.staff_id, p.rider.full_name, p.rider.bank_name, p.rider.iban, f"{p.net:.2f}",
                                                 currency, f"{'SETTLEMENT' if p.final else 'SALARY'} {period.label}")])
        p.transfer_status = "sent"
    db.session.commit()
    audit("bank_file_downloaded_again" if again else "bank_file_exported", g.user.id, f"period={period.id} rows={len(ready)}")
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=bank-{period.market}-{period.start_date}.csv"})


@bp.post("/payouts/<uuid:payout_id>/transfer")
def transfer(payout_id: uuid.UUID):
    """Track a bank rejection to closure: rejected -> fixed and resent (pending), or resolved another way."""
    payout = _payout_or_404(payout_id)
    form = TransferForm()
    if form.validate_on_submit():
        payout.transfer_status, payout.transfer_note = form.action.data, form.note.data
        db.session.commit()
        audit(f"transfer_{form.action.data}", g.user.id, f"payout={payout.id}")
    else:
        flash("Choose what happened and add a note.")
    return redirect(url_for("operator.bank", period_id=payout.period_id))


# --- Margin --------------------------------------------------------------------------------------------

@bp.get("/margin")
def margin():
    """Payroll cost against what each client is billed (orders x the client's billing rate), per client and per rider."""
    periods = db.session.scalars(sa.select(PayoutPeriod).where(PayoutPeriod.market.in_(g.user.markets))
                                 .order_by(PayoutPeriod.start_date.desc()).limit(24)).all()
    picked = next((p for p in periods if str(p.id) == request.args.get("period")), periods[0] if periods else None)
    by_client, by_rider = {}, []
    if picked:
        rows = db.session.execute(sa.select(PayoutLine, Payout, Rider.full_name, Rider.id).select_from(PayoutLine)
                                  .join(Payout, PayoutLine.payout_id == Payout.id).join(Rider, Payout.rider_id == Rider.id)
                                  .where(Payout.period_id == picked.id).order_by(Rider.full_name, PayoutLine.id)).all()
        for line, payout, rider_name, rider_id in rows:
            client = line.client
            cost = line.amount
            if payout.override_reason:  # what LSN actually pays: the typed figure, shared over the lines like the calculated one
                count = sum(1 for row in rows if row[1] is payout)
                cost = payout.gross * line.amount / payout.calculated if payout.calculated else payout.gross / count
            billed = (client.billing_rate or Decimal(0)) * line.orders if client else Decimal(0)
            row = by_client.setdefault(client.name if client else "No rate card", [0, Decimal(0), Decimal(0), client and client.billing_rate is not None])
            row[0] += line.orders
            row[1] += billed
            row[2] += cost
            by_rider.append((rider_id, rider_name, client.name if client else "", line.orders, billed, cost))
    return render_template("operator/margin.html", periods=periods, picked=picked, by_client=by_client, by_rider=by_rider)
