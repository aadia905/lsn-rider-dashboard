"""Fleet pages: vehicles and who holds them, traffic fines matched by plate and minute, damage, insurance claims."""

import uuid
from datetime import date, datetime

import sqlalchemy as sa
from flask import abort, flash, g, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import fleet as fleet_rules
from .forms import ClaimForm, CsvForm, DamageForm
from .models import Asset, DamageRecord, InsuranceClaim, LiabilityItem, Rider, TrafficFine, VehicleAssignment, db, today
from .operator import bp
from .policy import audit, get_rider_or_404, riders_query


@bp.get("/fleet")
def fleet():
    """Fines first (they need people), then every vehicle soonest service first, damage and claims."""
    markets = g.user.markets
    assets = db.session.scalars(sa.select(Asset).where(Asset.market.in_(markets))).all()
    assets.sort(key=lambda a: (a.status == "retired", a.next_service_due is None, a.next_service_due or date.max, a.identifier))
    fines = db.session.scalars(sa.select(TrafficFine).where(TrafficFine.market.in_(markets)).order_by(
        TrafficFine.status.notin_(("unmatched", "disputed")), TrafficFine.fine_at.desc()).limit(50)).all()
    counts = dict(db.session.execute(sa.select(TrafficFine.status, sa.func.count()).where(TrafficFine.market.in_(markets))
                                     .group_by(TrafficFine.status)).all())
    damage = db.session.scalars(sa.select(DamageRecord).join(Asset).where(Asset.market.in_(markets))
                                .order_by(DamageRecord.state != "pending", DamageRecord.event_date.desc()).limit(20)).all()
    claims = db.session.scalars(sa.select(InsuranceClaim).where(InsuranceClaim.market.in_(markets))
                                .order_by(InsuranceClaim.state == "closed", InsuranceClaim.incident_date.desc()).limit(20)).all()
    since = {a.asset_id: a.assigned_at for a in db.session.scalars(sa.select(VehicleAssignment).where(VehicleAssignment.returned_at.is_(None)))}
    lookup = None
    if (plate := request.args.get("plate", "").strip().upper()[:40]) and request.args.get("at"):
        try:
            at = datetime.strptime(request.args["at"], "%Y-%m-%dT%H:%M")
            held = fleet_rules.who_had(plate, at, g.user.markets[0])
            lookup = (plate, at, held)
        except ValueError:
            flash("Give the time as a date and time.")
    return render_template("operator/fleet.html", assets=assets, fines=fines, counts=counts, damage=damage, claims=claims,
                           since=since, form=CsvForm(), lookup=lookup)


@bp.post("/fleet/fines")
def upload_fines():
    form = CsvForm()
    if not form.validate_on_submit():
        flash(form.file.errors[0] if form.file.errors else "Choose a CSV file.")
        return redirect(url_for("operator.fleet"))
    counts, problems = fleet_rules.import_fines(g.user.markets[0], form.file.data.read())
    db.session.commit()
    audit("fines_imported", g.user.id, " ".join(f"{k}={v}" for k, v in counts.items()))
    flash(f"{counts['rows']} fines in the file: {counts['matched']} matched by plate and time, {counts['need_person']} need a person, "
          f"{counts['duplicates']} already here." + (" " + " ".join(problems[:5]) if problems else ""))
    return redirect(url_for("operator.fleet"))


def _fine_or_404(fine_id: uuid.UUID) -> TrafficFine:
    return db.session.scalar(sa.select(TrafficFine).where(TrafficFine.id == fine_id, TrafficFine.market.in_(g.user.markets))) or abort(404)


@bp.route("/fines/<uuid:fine_id>", methods=["GET", "POST"])
def fine(fine_id: uuid.UUID):
    """Pick a rider, raise the deduction (held until legal sets a basis), record a dispute, or waive it."""
    fine = _fine_or_404(fine_id)
    riders = db.session.scalars(riders_query(g.user).where(Rider.market == fine.market).order_by(Rider.staff_id)).all()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "pick" and request.form.get("rider"):
            rider = get_rider_or_404(g.user, uuid.UUID(request.form["rider"]))
            fine.rider_id, fine.status, fine.match_how = rider.id, "matched", f"Picked by hand on {today():%d %b}"
        elif action == "raise" and fine.rider_id and fine.status == "matched":
            db.session.add(LiabilityItem(market=fine.market, rider_id=fine.rider_id, head_code="fine", original_amount=fine.amount,
                                         outstanding=fine.amount, description=f"Traffic fine {fine.fine_number}", start_date=today()))
            fine.status = "deduction_raised"
        elif action == "dispute":
            fine.status, fine.dispute_note = "disputed", (request.form.get("note") or "")[:200] or None
        elif action == "waive":
            fine.status = "waived"
        else:
            flash("That can't be done to this fine.")
            return redirect(url_for("operator.fine", fine_id=fine.id))
        db.session.commit()
        audit("fine_matched" if action == "pick" else f"fine_{action}", g.user.id, f"rider={fine.rider_id} fine={fine.id}")
        return redirect(url_for("operator.fleet"))
    return render_template("operator/fine.html", fine=fine, riders=riders)


@bp.route("/fleet/damage/new", methods=["GET", "POST"])
def new_damage():
    form = DamageForm()
    assets = db.session.scalars(sa.select(Asset).where(Asset.market.in_(g.user.markets)).order_by(Asset.identifier)).all()
    form.asset.choices = [SelectChoice(str(a.id), a.identifier + (f" · {a.rider.code}" if a.rider else "")) for a in assets]
    if not form.is_submitted():
        form.event_date.data = today()
    if form.validate_on_submit():
        asset = next(a for a in assets if str(a.id) == form.asset.data)
        held = fleet_rules.who_had(asset.identifier, datetime.combine(form.event_date.data, datetime.min.time()).replace(hour=12), asset.market)
        record = DamageRecord(asset_id=asset.id, rider_id=held.rider_id if held else asset.rider_id, description=form.description.data,
                              event_date=form.event_date.data, repair_cost=form.repair_cost.data, rider_charge=form.rider_charge.data or 0)
        db.session.add(record)
        db.session.commit()
        audit("damage_logged", g.user.id, f"asset={asset.id}")
        return redirect(url_for("operator.fleet", _anchor="damage"))
    return render_template("operator/form_page.html", form=form, title="Log damage", submit="Log damage", back=url_for("operator.fleet"),
                           intro="The rider who held the vehicle that day is charged once a second step approves it, "
                                 "within the 5 days' wage limit.")


@bp.post("/damage/<uuid:damage_id>/<any(approve, waive, claim):action>")
def damage_action(damage_id: uuid.UUID, action: str):
    record = db.session.scalar(sa.select(DamageRecord).join(Asset).where(DamageRecord.id == damage_id, Asset.market.in_(g.user.markets),
                                                                         DamageRecord.state == "pending"))
    if record is None:
        abort(404)
    if action == "approve":
        record.state, record.approved_at = "approved", today()
        if record.rider_id and record.rider_charge > 0:
            db.session.add(LiabilityItem(market=record.asset.market, rider_id=record.rider_id, head_code="damage",
                                         description=f"Damage: {record.description.lower()}, approved {today():%d %b}",
                                         original_amount=record.rider_charge, outstanding=record.rider_charge, start_date=today()))
    elif action == "claim":
        record.state = "insurance_claim"
        db.session.add(InsuranceClaim(market=record.asset.market, policy_label=f"Vehicle, {record.asset.identifier}", asset_id=record.asset_id,
                                      rider_id=record.rider_id, incident_date=record.event_date, claimed_amount=record.repair_cost))
    else:
        record.state = "waived"
    db.session.commit()
    audit("damage_approved" if action == "approve" else f"damage_{action}", g.user.id, f"rider={record.rider_id} damage={record.id}")
    return redirect(url_for("operator.fleet", _anchor="damage"))


@bp.route("/fleet/claims/new", methods=["GET", "POST"])
@bp.route("/fleet/claims/<uuid:claim_id>", methods=["GET", "POST"])
def claim(claim_id: uuid.UUID | None = None):
    row = None
    if claim_id:
        row = db.session.scalar(sa.select(InsuranceClaim).where(InsuranceClaim.id == claim_id, InsuranceClaim.market.in_(g.user.markets)))
        if row is None:
            abort(404)
    form = ClaimForm(obj=row)
    if not form.is_submitted() and row is None:
        form.incident_date.data = today()
    if form.validate_on_submit():
        row = row or InsuranceClaim(market=g.user.markets[0])
        form.populate_obj(row)
        row.recovered_amount = row.recovered_amount or 0
        db.session.add(row)
        db.session.commit()
        audit("claim_saved", g.user.id, f"claim={row.id}")
        return redirect(url_for("operator.fleet", _anchor="claims"))
    return render_template("operator/form_page.html", form=form, title="Insurance claim", submit="Save", back=url_for("operator.fleet"),
                           intro="Amounts claimed and recovered. A rider-attributable part is recovered through the deduction rules.")
