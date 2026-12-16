"""Operator screens for vehicles: traffic fines and who had the plate, damage charges, accidents, insurance claims."""

import uuid
from datetime import timedelta

import sqlalchemy as sa
from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import plates
from .files import read_upload, send
from .forms import ChecksForm, ClaimForm, DamageForm, DecisionForm, FineDecisionForm, IncidentForm, LookupForm
from .models import (INCIDENT_CHECKS, MARKET_CENTRE, Asset, DamageCharge, Incident, InsuranceClaim, Rider, RiderLocation, Task,
                     TrafficFine, VehicleAssignment, db, utcnow)
from .operator import _asset_or_404, _market, bp
from .policy import audit, get_rider_or_404, riders_query

FINE_STATUSES = {"unmatched": "No rider matched", "charged": "Charged", "disputed": "Disputed", "waived": "Waived"}


def _markets() -> list[str]:
    return [_market()] if _market() else g.user.markets


def _rider_choices(market: str, blank: str) -> list[SelectChoice]:
    riders = db.session.scalars(riders_query(g.user).where(Rider.market == market).order_by(Rider.full_name)).all()
    return [SelectChoice("", blank)] + [SelectChoice(str(r.id), f"{r.full_name} ({r.staff_id})") for r in riders]


def _rider_in(market: str, value: str) -> Rider | None:
    if not value:
        return None
    try:
        return db.session.scalar(riders_query(g.user).where(Rider.id == uuid.UUID(value), Rider.market == market))
    except ValueError:
        return None


# --- Traffic fines -----------------------------------------------------------------------------

@bp.get("/fines")
def fines():
    status = request.args.get("status") if request.args.get("status") in FINE_STATUSES else None
    query = sa.select(TrafficFine).where(TrafficFine.market.in_(_markets()))
    if status:
        query = query.where(TrafficFine.status == status)
    rows = db.session.scalars(query.order_by(TrafficFine.status.notin_(("unmatched", "disputed")), TrafficFine.offence_at.desc()).limit(200)).all()
    return render_template("operator/fines.html", rows=rows, statuses=FINE_STATUSES, status=status, market=_market())


@bp.route("/fines/<uuid:fine_id>", methods=["GET", "POST"])
def fine(fine_id: uuid.UUID):
    """Decide a disputed or unmatched fine: charge it (to the matched rider, or one you pick) or waive it."""
    row = db.session.scalar(sa.select(TrafficFine).where(TrafficFine.id == fine_id, TrafficFine.market.in_(g.user.markets))) or abort(404)
    form = FineDecisionForm()
    form.rider.choices = _rider_choices(row.market, "The matched rider" if row.rider_id else "Choose a rider")
    if form.validate_on_submit() and (form.charge.data or form.waive.data):
        if form.charge.data:
            picked = _rider_in(row.market, form.rider.data)
            if picked is None and row.rider_id is None:
                form.rider.errors.append("Choose who pays it.")
                return render_template("operator/fine.html", row=row, form=form, statuses=FINE_STATUSES)
            row.rider_id = picked.id if picked else row.rider_id
        row.status = "charged" if form.charge.data else "waived"
        row.resolved_by = g.user.id
        if form.note.data:
            row.dispute_note = ((row.dispute_note + " | ") if row.dispute_note else "") + f"Operator: {form.note.data}"
        db.session.commit()
        audit(f"fine_{row.status}", g.user.id, f"fine={row.id}")
        flash(f"Fine {row.fine_number}: {FINE_STATUSES[row.status].lower()}. Recalculate open cycles to update deductions.")
        return redirect(url_for("operator.fines"))
    return render_template("operator/fine.html", row=row, form=form, statuses=FINE_STATUSES)


@bp.get("/fleet/lookup")
def lookup():
    """Who had this plate at this moment? The answer fines are attributed by."""
    form = LookupForm(request.args)
    result = searched = None
    if request.args and form.validate():
        searched = True
        plate = next(filter(None, (plates.parse(m, form.plate.data) for m in g.user.markets)), form.plate.data.replace(" ", ""))
        result = db.session.scalar(sa.select(VehicleAssignment).join(Asset).where(
            Asset.identifier == plate, Asset.market.in_(g.user.markets), VehicleAssignment.start_at <= form.at.data,
            sa.or_(VehicleAssignment.end_at.is_(None), VehicleAssignment.end_at >= form.at.data)).limit(1))
        audit("plate_lookup", g.user.id)
    return render_template("operator/lookup.html", form=form, result=result, searched=searched)


# --- Damage -----------------------------------------------------------------------------------------

@bp.route("/assets/<uuid:asset_id>/damage", methods=["GET", "POST"])
def new_damage(asset_id: uuid.UUID):
    asset = _asset_or_404(asset_id)
    form = DamageForm(data={"rider": str(asset.rider_id) if asset.rider_id else ""} if request.method == "GET" else None)
    form.rider.choices = _rider_choices(asset.market, "Nobody (not chargeable)")
    if form.validate_on_submit():
        rider = _rider_in(asset.market, form.rider.data)
        if form.chargeable.data and rider is None:
            form.rider.errors.append("Choose the rider to charge, or set the chargeable amount to 0.")
        else:
            row = DamageCharge(asset_id=asset.id, rider_id=rider.id if rider else None, event_date=form.event_date.data,
                               description=form.description.data, repair_cost=form.repair_cost.data, chargeable=form.chargeable.data)
            db.session.add(row)
            db.session.commit()
            audit("damage_logged", g.user.id, f"damage={row.id}")
            flash("Damage logged. A charge to the rider waits for approval on Damage.")
            return redirect(url_for("operator.asset", asset_id=asset.id))
    return render_template("operator/form_page.html", form=form, heading=f"Damage to {asset.identifier}", submit="Log damage",
                           back=url_for("operator.asset", asset_id=asset.id),
                           intro="Once approved, the chargeable amount is recovered from the rider through the deductions engine.")


@bp.get("/damage")
def damage():
    rows = db.session.scalars(sa.select(DamageCharge).join(Asset).where(Asset.market.in_(_markets()))
                              .order_by(DamageCharge.status != "pending", DamageCharge.event_date.desc()).limit(200)).all()
    return render_template("operator/damage.html", rows=rows, form=DecisionForm())


@bp.post("/damage/<uuid:damage_id>")
def decide_damage(damage_id: uuid.UUID):
    row = db.session.scalar(sa.select(DamageCharge).join(Asset).where(DamageCharge.id == damage_id, Asset.market.in_(g.user.markets))) \
        or abort(404)
    form = DecisionForm()
    if form.validate_on_submit() and row.status == "pending" and (form.approve.data or form.reject.data):
        row.status, row.decided_by = ("approved" if form.approve.data else "rejected"), g.user.id
        db.session.commit()
        audit(f"damage_{row.status}", g.user.id, f"damage={row.id}")
    return redirect(url_for("operator.damage"))


# --- Accidents ---------------------------------------------------------------------------------------

@bp.get("/incidents")
def incidents():
    rows = db.session.scalars(sa.select(Incident).join(Rider).where(Rider.market.in_(_markets()))
                              .order_by(Incident.status != "open", Incident.occurred_on.desc()).limit(200)).all()
    return render_template("operator/incidents.html", rows=rows, checks=INCIDENT_CHECKS)


@bp.route("/riders/<uuid:rider_id>/incident", methods=["GET", "POST"])
def new_incident(rider_id: uuid.UUID):
    """An accident: the rider goes on hold (still paid), the vehicle to repair, and a return-to-work checklist opens."""
    rider = get_rider_or_404(g.user, rider_id)
    form = IncidentForm()
    assets = db.session.scalars(sa.select(Asset).where(Asset.market == rider.market, Asset.status != "retired").order_by(Asset.identifier)).all()
    form.asset.choices = [SelectChoice("", "None")] + [SelectChoice(str(a.id), a.identifier) for a in assets]
    if request.method == "GET":
        form.asset.data = next((str(a.id) for a in assets if a.rider_id == rider.id), "")
    if form.validate_on_submit():
        evidence = read_upload(form.evidence.data, pdf_only=False) if form.evidence.data else None
        if isinstance(evidence, str):
            form.evidence.errors.append(evidence)
        else:
            asset = next((a for a in assets if str(a.id) == form.asset.data), None)
            row = Incident(rider_id=rider.id, asset_id=asset.id if asset else None, occurred_on=form.occurred_on.data,
                           description=form.description.data, created_by=g.user.id)
            if evidence:
                row.evidence_data, row.evidence_type = evidence
                row.evidence_name = "evidence." + {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}[row.evidence_type]
            if rider.status == "active":
                rider.status = "on_hold"
            if asset:
                asset.status = "in_repair"
            db.session.add(row)
            db.session.flush()
            db.session.add(Task(market=rider.market, rider_id=rider.id, kind="return_to_work", source_key=f"incident:{row.id}",
                                title=f"Return-to-work checklist for {rider.full_name}", due_date=form.occurred_on.data))
            db.session.commit()
            audit("incident_logged", g.user.id, f"incident={row.id}")
            return redirect(url_for("operator.incident", incident_id=row.id))
    return render_template("operator/form_page.html", form=form, heading=f"Accident: {rider.full_name}", submit="Log accident",
                           back=url_for("operator.rider", rider_id=rider.id),
                           intro="The rider goes on hold (still paid) and off the roster; the vehicle goes to repair.")


def _incident_or_404(incident_id: uuid.UUID) -> Incident:
    return db.session.scalar(sa.select(Incident).join(Rider).where(Incident.id == incident_id, Rider.market.in_(g.user.markets))) or abort(404)


@bp.route("/incidents/<uuid:incident_id>", methods=["GET", "POST"])
def incident(incident_id: uuid.UUID):
    row = _incident_or_404(incident_id)
    form = ChecksForm(data={"checks": list(row.ticked)})
    form.checks.choices = [SelectChoice(k, v) for k, v in INCIDENT_CHECKS.items()]
    if row.status == "open" and form.validate_on_submit():
        row.checks = ",".join(k for k in INCIDENT_CHECKS if k in form.checks.data)
        if request.form.get("close"):
            if set(INCIDENT_CHECKS) - row.ticked:
                flash("Tick every item on the return-to-work checklist first.")
            else:
                row.status, row.closed_at = "closed", utcnow()
                if row.rider.status == "on_hold":
                    row.rider.status = "active"  # back on the roster
                if row.asset and row.asset.status == "in_repair":
                    row.asset.status = "active"
                task = db.session.scalar(sa.select(Task).where(Task.source_key == f"incident:{row.id}"))
                if task:
                    task.status, task.done_at, task.done_by = "done", utcnow(), g.user.id
        db.session.commit()
        audit("incident_closed" if row.status == "closed" else "incident_updated", g.user.id, f"incident={row.id}")
        return redirect(url_for("operator.incident", incident_id=row.id))
    claims = db.session.scalars(sa.select(InsuranceClaim).where(InsuranceClaim.incident_id == row.id)).all()
    return render_template("operator/incident.html", row=row, form=form, claims=claims)


@bp.get("/incidents/<uuid:incident_id>/evidence")
def incident_evidence(incident_id: uuid.UUID):
    row = _incident_or_404(incident_id)
    if not row.evidence_type:
        abort(404)
    audit("evidence_downloaded", g.user.id, f"incident={row.id}")
    return send(row.evidence_data, row.evidence_type, row.evidence_name)


# --- Insurance claims ---------------------------------------------------------------------------------

@bp.get("/claims")
def claims():
    rows = db.session.scalars(sa.select(InsuranceClaim).where(InsuranceClaim.market.in_(_markets()))
                              .order_by(InsuranceClaim.status.in_(("rejected", "settled")), InsuranceClaim.created_at.desc()).limit(200)).all()
    return render_template("operator/claims.html", rows=rows)


@bp.route("/claims/new", methods=["GET", "POST"])
@bp.route("/claims/<uuid:claim_id>", methods=["GET", "POST"])
def claim(claim_id: uuid.UUID | None = None):
    row = None
    if claim_id:
        row = db.session.scalar(sa.select(InsuranceClaim).where(InsuranceClaim.id == claim_id, InsuranceClaim.market.in_(g.user.markets))) or abort(404)
        source = row.incident
    else:
        try:
            source = _incident_or_404(uuid.UUID(request.args.get("incident", "")))
        except ValueError:  # no ?incident=: claims start from an accident
            flash("Open the accident first, then choose Add claim.", "error")
            return redirect(url_for("operator.incidents"))
    form = ClaimForm(obj=row)
    if form.validate_on_submit():
        if row is None:
            row = InsuranceClaim(market=source.rider.market, incident_id=source.id, asset_id=source.asset_id, rider_id=source.rider_id)
            db.session.add(row)
        form.populate_obj(row)
        db.session.commit()
        audit("claim_saved", g.user.id, f"claim={row.id}")
        flash("Claim saved." + (" The rider's share is recovered through deductions." if row.rider_recovery and row.status in ("approved", "settled") else ""))
        return redirect(url_for("operator.claims"))
    heading = f"Insurance claim: {source.rider.full_name}, {source.occurred_on:%d %b %Y}" if source else f"Insurance claim {row.claim_number}"
    return render_template("operator/form_page.html", form=form, heading=heading,  # source is None once its rider was deleted
                           submit="Save claim", back=url_for("operator.incident", incident_id=source.id) if source else url_for("operator.claims"),
                           intro="Track the claim to settlement. The rider's share, once the claim is approved or settled, is recovered "
                                 "through the deductions engine.")


LIVE_MINUTES = 15  # the app's GPS is on only during a shift, so a point this recent means the rider is on shift now


def _on_shift() -> list:
    """(rider, latest location) for riders in the chosen markets seen in the last LIVE_MINUTES."""
    markets = [_market()] if _market() else g.user.markets
    latest = (sa.select(RiderLocation.rider_id, sa.func.max(RiderLocation.recorded_at).label("at"))
              .where(RiderLocation.recorded_at >= utcnow() - timedelta(minutes=LIVE_MINUTES)).group_by(RiderLocation.rider_id).subquery())
    return db.session.execute(
        sa.select(Rider, RiderLocation).join(latest, latest.c.rider_id == Rider.id)
        .join(RiderLocation, sa.and_(RiderLocation.rider_id == Rider.id, RiderLocation.recorded_at == latest.c.at))
        .where(Rider.market.in_(markets)).order_by(Rider.full_name)).all()


@bp.get("/map")
def live_map():
    rows = _on_shift()
    audit("map_viewed", g.user.id, f"riders={len(rows)}")
    market = _market()
    return render_template("operator/map.html", rows=rows, market=market, live=LIVE_MINUTES,
                           centre=MARKET_CENTRE[market or g.user.markets[0]], now=utcnow())


@bp.get("/map.json")
def map_feed():
    """What the map polls every 30 seconds. Operator-only like every page here; not audited per poll (the page view is)."""
    now = utcnow()
    return jsonify(riders=[{"name": r.full_name, "staff_id": r.staff_id, "lat": float(loc.latitude), "lng": float(loc.longitude),
                            "minutes": int((now - loc.recorded_at).total_seconds() // 60), "url": url_for("operator.rider", rider_id=r.id)}
                           for r, loc in _on_shift()])
