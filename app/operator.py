import csv
import io
import uuid
from datetime import date, timedelta

import sqlalchemy as sa
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .auth import issue_temp_password
from wtforms.fields import SelectChoice

from . import compliance, fleet, settings
from .files import accept_upload, send
from .nationalities import NATIONALITIES
from .forms import AssetForm, DocumentForm, IssueLoginForm, NewAssetForm, OperatorForm, OverrideForm, ReviewForm, RiderForm, ServiceForm
from .models import (MARKET_TZ, TEAMS, Asset, AuditEvent, Client, ClientOrder, ComplianceCase, DailyActivity, DamageRecord, Document,
                     DocumentType, GateOverride, Grievance, InsuranceClaim, LeaveRequest, LiabilityItem, MaintenanceEvent, OperatorMarket,
                     Payout, PayoutPeriod, PerformanceFlag, Rider, RiderClient, RosterShift, TrafficFine, User, VehicleAssignment, db,
                     today, utcnow)
from .policy import audit, get_rider_or_404, riders_query, role_required, super_required

bp = Blueprint("operator", __name__, url_prefix="/operator")
bp.before_request(role_required("operator"))


def _current_documents():
    """Current documents of riders in this operator's markets."""
    return (
        sa.select(Document)
        .join(Rider)
        .where(Rider.market.in_(g.user.markets), Document.state == "current")
    )


@bp.context_processor
def urgent_counts():
    """The count bar shown on every operator page."""
    if g.get("user") is None or g.user.role != "operator":
        return {}  # e.g. the 403 page a rider gets here
    now = today()
    docs = _current_documents()

    def count(query):
        return db.session.scalar(sa.select(sa.func.count()).select_from(query.subquery()))

    return {
        "today": now,
        "to_check": count(_to_check()),
        "counts": {
            "expired": count(docs.where(Document.expiry_date < now)),
            "30": count(docs.where(Document.expiry_date.between(now, now + timedelta(days=30)))),
            "90": count(docs.where(Document.expiry_date.between(now + timedelta(days=31), now + timedelta(days=90)))),
        },
    }


def _to_check():
    """Rider uploads no operator has looked at yet."""
    return _current_documents().where(Document.file_uploaded_at.is_not(None), Document.reviewed_at.is_(None))


def _market() -> str | None:
    """?market= narrowed to one of this operator's own markets; anything else means all of them."""
    market = request.args.get("market")
    return market if market in g.user.markets else None


WINDOWS = {"expired": "Expired", "30": "0–30 days", "60": "31–60 days", "90": "61–90 days"}


@bp.get("/expiring")
def expiring():
    """Every current document that has expired or runs out within 90 days, soonest first."""
    now = today()
    query = _current_documents().where(Document.expiry_date <= now + timedelta(days=90))
    if market := _market():
        query = query.where(Rider.market == market)
    window = request.args.get("window") if request.args.get("window") in WINDOWS else None
    bounds = {"expired": (None, -1), "30": (0, 30), "60": (31, 60), "90": (61, 90)}.get(window)
    if bounds:
        low, high = bounds
        if low is not None:
            query = query.where(Document.expiry_date >= now + timedelta(days=low))
        query = query.where(Document.expiry_date <= now + timedelta(days=high))
    page = db.paginate(query.order_by(Document.expiry_date, Rider.full_name),
                       page=request.args.get("page", 1, type=int), per_page=50, max_per_page=50)
    return render_template("operator/expiring.html", page=page, windows=WINDOWS, window=window, market=market)


FILTERS = {"expired": "Expired", "30": "Renew within 30 days", "missing": "Missing documents", "nologin": "No login",
           "onboarding": "Onboarding"}


def _board_query():
    """Riders this operator sees, narrowed by ?q= (name) and ?show= (one of FILTERS)."""
    now = today()
    query = riders_query(g.user)
    if market := _market():
        query = query.where(Rider.market == market)
    if q := request.args.get("q", "").strip()[:80]:
        query = query.where(sa.or_(Rider.full_name.icontains(q, autoescape=True), Rider.staff_id.icontains(q, autoescape=True)))
    current = sa.select(Document.rider_id).where(Document.state == "current")
    show = request.args.get("show")
    if show == "expired":
        query = query.where(Rider.id.in_(current.where(Document.expiry_date < now)))
    elif show == "30":
        query = query.where(Rider.id.in_(current.where(Document.expiry_date.between(now, now + timedelta(days=30)))))
    elif show == "missing":
        types = (sa.select(sa.func.count(DocumentType.id)).where(DocumentType.market == Rider.market, DocumentType.required)
                 .correlate(Rider).scalar_subquery())
        have = (sa.select(sa.func.count(Document.id)).join(DocumentType)
                .where(Document.rider_id == Rider.id, Document.state == "current", DocumentType.required).correlate(Rider).scalar_subquery())
        query = query.where(have < types)
    elif show == "nologin":
        query = query.where(~Rider.user.has())
    elif show == "onboarding":
        query = query.where(Rider.status == "onboarding")
    soonest = (
        sa.select(Document.rider_id, sa.func.min(Document.expiry_date).label("soonest"))
        .where(Document.state == "current")
        .group_by(Document.rider_id)
        .subquery()
    )
    return (query.outerjoin(soonest, soonest.c.rider_id == Rider.id)
            .order_by(soonest.c.soonest.is_(None), soonest.c.soonest, Rider.full_name))


def _board_rows(riders):
    """Each rider's soonest-expiring current document and the document types they have none of."""
    ids = [rider.id for rider in riders]
    next_doc, have = {}, set()
    for doc in db.session.scalars(_current_documents().where(Document.rider_id.in_(ids)).order_by(Document.expiry_date)):
        next_doc.setdefault(doc.rider_id, doc)
        have.add((doc.rider_id, doc.document_type_id))
    types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market.in_(g.user.markets), DocumentType.required)
                               .order_by(DocumentType.name)).all()
    missing = {r.id: [t.name for t in types if t.market == r.market and (r.id, t.id) not in have] for r in riders}
    return next_doc, missing


def owed(rider_ids) -> dict:
    """What each rider still owes on the liability book."""
    return dict(db.session.execute(sa.select(LiabilityItem.rider_id, sa.func.sum(LiabilityItem.outstanding)).where(
        LiabilityItem.rider_id.in_(rider_ids), LiabilityItem.status.in_(("active", "frozen"))).group_by(LiabilityItem.rider_id)).all())


def funnel() -> list[tuple[str, str, int]]:
    """Onboarding, step by step (design: Riders and onboarding). A rider counts at the furthest step reached."""
    riders = db.session.scalars(riders_query(g.user).where(Rider.status.in_(("onboarding", "active")))).all()
    onboarding = [r for r in riders if r.status == "onboarding"]
    _, missing = _board_rows(onboarding)
    unchecked = {d.rider_id for d in db.session.scalars(_to_check())}
    vehicles = {a.rider_id for a in db.session.scalars(sa.select(Asset).where(Asset.rider_id.in_([r.id for r in onboarding])))}
    steps = {1: 0, 2: 0, 3: 0, 4: 0}
    for r in onboarding:
        step = 1 if r.user else 0
        if step and not missing[r.id]:
            step = 2
            if r.id not in unchecked:
                step = 3
                if r.iban and r.iban_verified and (r.mode != "biker" or r.id in vehicles):
                    step = 4
        if step:
            steps[step] += 1
    gates = compliance.gates_for([r for r in riders if r.status == "active"], today())
    return [("Invited", "Login sent", steps[1]), ("Documents uploaded", "Every required document", steps[2]),
            ("Verified", "Uploads checked", steps[3]), ("Bank and vehicle set", "IBAN checked, vehicle assigned", steps[4]),
            ("Ready to roster", "Active, every gate clear", sum(gt.can_roster for gt in gates.values()))]


@bp.get("/riders")
def riders():
    """Riders ranked by the date their next document runs out, soonest first, with the gate worked out for today."""
    page = db.paginate(_board_query(), page=request.args.get("page", 1, type=int), per_page=50, max_per_page=50)
    next_doc, missing = _board_rows(page.items)
    show = request.args.get("show") if request.args.get("show") in FILTERS else None
    return render_template("operator/riders.html", page=page, next_doc=next_doc, missing=missing, gates=compliance.gates_for(page.items, today()),
                           owes=owed([r.id for r in page.items]), funnel=funnel(),
                           filters=FILTERS, show=show, q=request.args.get("q", "").strip()[:80], market=_market())


def _csv_cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text  # spreadsheet formula injection


@bp.get("/riders.csv")
def export():
    """The board as it is filtered now, for a spreadsheet. No phone or document numbers."""
    riders = db.session.scalars(_board_query()).all()
    next_doc, missing = _board_rows(riders)
    now = today()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Rider", "Status", "Partner", "Next document", "Expires", "Days left", "Missing documents", "Login"])
    for r in riders:
        doc = next_doc.get(r.id)
        writer.writerow([_csv_cell(v) for v in (
            r.full_name, r.status, r.manpower_partner, doc.document_type.name if doc else "",
            doc.expiry_date.isoformat() if doc else "", (doc.expiry_date - now).days if doc else "",
            "; ".join(missing[r.id]), "yes" if r.user else "no",
        )])
    audit("riders_exported", g.user.id, f"rows={len(riders)}")
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=riders-{now.isoformat()}.csv"})


@bp.get("/uploads")
def uploads():
    """Rider uploads waiting for an operator to check them, oldest first."""
    docs = db.session.scalars(_to_check().order_by(Document.file_uploaded_at)).all()
    return render_template("operator/uploads.html", docs=docs, form=ReviewForm())


@bp.post("/documents/<uuid:doc_id>/review")
def review(doc_id: uuid.UUID):
    doc = db.session.scalar(_to_check().where(Document.id == doc_id)) or abort(404)
    form = ReviewForm()
    if not form.validate_on_submit() or not (form.approve.data or form.reject.data):
        flash(form.reason.errors[0] if form.reason.errors else "That didn't go through. Try again.")
        return redirect(url_for("operator.uploads"))
    doc.reviewed_at, doc.reviewed_by = utcnow(), g.user.id
    if form.reject.data:
        doc.state, doc.rejection_reason = "revoked", form.reason.data
        db.session.flush()  # the one-current index must see this row revoked first
        previous = db.session.scalar(
            sa.select(Document).where(Document.rider_id == doc.rider_id, Document.document_type_id == doc.document_type_id,
                                      Document.state == "superseded").order_by(Document.expiry_date.desc()).limit(1)
        )
        if previous:  # turning down a bad upload must not leave the rider with no record at all
            previous.state = "current"
    db.session.commit()
    audit("upload_rejected" if form.reject.data else "upload_checked", g.user.id, f"document={doc.id}")
    flash(f"{doc.document_type.name} for {doc.rider.full_name}: {'turned down' if form.reject.data else 'checked'}.")
    return redirect(url_for("operator.uploads"))


PROFILE = ("full_name", "market", "nationality", "deployment_date", "status", "mode", "manpower_partner", "visa_sponsor",
           "accommodation", "emergency_contact_name", "bank_name", "iban_verified", "bank_routing_code", "sim_assigned", "bag_assigned",
           "uniform_assigned")


def next_staff_id(market: str) -> str:
    """FH-0001, FH-0002...: unique, never reused (a migrated sheet keeps its own ids)."""
    prefix = settings.get(market, "staff_prefix")
    taken = db.session.scalars(sa.select(Rider.staff_id).where(Rider.staff_id.like(f"{prefix}-%"))).all()
    numbers = [int(t.rsplit("-", 1)[1]) for t in taken if t.rsplit("-", 1)[1].isdigit()]
    return f"{prefix}-{max(numbers, default=0) + 1:04d}"


def _save_rider(form: RiderForm, rider: Rider) -> bool:
    """Only these fields come from the form: no mass assignment. False if a unique value is taken."""
    for name in PROFILE:
        value = getattr(form, name).data
        setattr(rider, name, value if value != "" else None)
    rider.phone = form.phone.data or None
    rider.emergency_contact_phone = form.emergency_contact_phone.data or None
    rider.iban = form.iban.data or None
    rider.wps_person_id = form.wps_person_id.data or None
    rider.date_of_birth = form.date_of_birth.data.isoformat() if form.date_of_birth.data else None
    platform_id = form.platform_id.data or None
    if platform_id and db.session.scalar(sa.select(Rider.id).where(Rider.platform_id == platform_id, Rider.id != rider.id)):
        form.platform_id.errors.append("Another rider has this platform ID.")
        return False
    rider.platform_id = platform_id
    if rider.staff_id is None:
        rider.staff_id = next_staff_id(rider.market)
    keep = {link.client_id: link for link in rider.client_links}
    rider.client_links = [keep.get(uuid.UUID(c)) or RiderClient(client_id=uuid.UUID(c)) for c in form.clients.data]
    for link in rider.client_links:
        link.store = form.store.data or None
    return True


def _rider_form(**prefill) -> RiderForm:
    form = RiderForm(**prefill)
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]  # never a market outside the operator's own
    if prefill.get("obj") and prefill["obj"].nationality not in NATIONALITIES:  # a value saved before the list existed stays valid
        form.nationality.choices.append(SelectChoice(prefill["obj"].nationality, prefill["obj"].nationality))
    clients = db.session.scalars(sa.select(Client).where(Client.market.in_(g.user.markets)).order_by(Client.name)).all()
    form.clients.choices = [SelectChoice(str(c.id), f"{c.name} ({c.pay_frequency})") for c in clients]
    return form


@bp.route("/riders/new", methods=["GET", "POST"])
def new_rider():
    form = _rider_form()
    if form.validate_on_submit():
        rider = Rider()
        db.session.add(rider)
        if not _save_rider(form, rider):
            db.session.rollback()
            return render_template("operator/rider_form.html", form=form, rider=None, next_id=next_staff_id(form.market.data or g.user.markets[0]))
        db.session.commit()
        audit("rider_created", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/rider_form.html", form=form, rider=None, next_id=next_staff_id(form.market.data or g.user.markets[0]))


@bp.route("/riders/<uuid:rider_id>/edit", methods=["GET", "POST"])
def edit_rider(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = _rider_form(obj=rider)
    if not form.is_submitted():  # stored as ISO text (encrypted); `obj` would hand the field a string
        form.date_of_birth.data = date.fromisoformat(rider.date_of_birth) if rider.date_of_birth else None
        form.clients.data = [str(link.client_id) for link in rider.client_links]
        form.store.data = next((link.store for link in rider.client_links if link.store), None)
    if form.validate_on_submit():
        if not _save_rider(form, rider):
            db.session.rollback()
            return render_template("operator/rider_form.html", form=form, rider=rider)
        db.session.commit()
        audit("rider_updated", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/rider_form.html", form=form, rider=rider)


HISTORY_WORDS = {
    "rider_created": "Rider added", "rider_updated": "Profile edited", "document_uploaded": "Document added",
    "upload_checked": "Upload checked", "upload_rejected": "Upload turned down", "temp_password_issued": "Temporary password issued",  # nosec B105: a history label, not a password
    "asset_assigned": "Vehicle assigned", "asset_returned": "Vehicle returned", "liability_added": "Liability added",
    "gate_override": "Gate override granted", "case_opened": "Case opened", "case_advanced": "Case moved on", "case_closed": "Case closed",
    "fine_matched": "Traffic fine matched", "damage_approved": "Damage charge approved", "leave_decided": "Leave decided",
    "writeoff_requested": "Write-off requested", "writeoff_approved": "Write-off approved", "grievance_replied": "Grievance answered",
}


def rider_history(rider: Rider) -> list[AuditEvent]:
    """The rider's audit trail: events naming this rider's id. Audit rows are never edited."""
    return db.session.scalars(sa.select(AuditEvent).where(
        AuditEvent.event.in_(list(HISTORY_WORDS)), AuditEvent.detail.like(f"%rider={rider.id}%"))
        .order_by(AuditEvent.at.desc()).limit(15)).all()


@bp.get("/riders/<uuid:rider_id>")
def rider(rider_id: uuid.UUID):
    """Everything about one rider on one page."""
    rider = get_rider_or_404(g.user, rider_id)
    documents = db.session.scalars(
        sa.select(Document).where(Document.rider_id == rider.id).order_by(Document.state != "current", Document.expiry_date.desc())
    ).all()
    assets = db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id).order_by(Asset.identifier)).all()
    held_since = {a.asset_id: a.assigned_at for a in db.session.scalars(sa.select(VehicleAssignment).where(
        VehicleAssignment.rider_id == rider.id, VehicleAssignment.returned_at.is_(None)))}
    latest = db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id)
                               .order_by(PayoutPeriod.start_date.desc()).limit(1))
    liabilities = db.session.scalars(sa.select(LiabilityItem).where(LiabilityItem.rider_id == rider.id)
                                     .order_by(LiabilityItem.status != "active", LiabilityItem.created_at.desc())).all()
    cases = db.session.scalars(sa.select(ComplianceCase).where(ComplianceCase.rider_id == rider.id, ComplianceCase.status == "open")
                               .order_by(ComplianceCase.due_date)).all()
    gate = compliance.gate_of(rider)
    pol = compliance.policy(rider.market)
    form = OverrideForm(prefix="override")
    form.condition.choices = [SelectChoice(k, compliance.CONDITIONS[k][0]) for k in gate.conditions
                              if pol[k].override_team and g.user.in_team(pol[k].override_team)]
    audit("rider_viewed", g.user.id, f"rider={rider.id}")  # the page shows phone numbers: keep a trail
    return render_template(
        "operator/rider.html", rider=rider, current=[d for d in documents if d.state == "current"],
        history=[d for d in documents if d.state != "current"], assets=assets, held_since=held_since, payout=latest,
        liabilities=liabilities, cases=cases, gate=gate, override_form=form, trail=rider_history(rider), history_words=HISTORY_WORDS,
        missing=rider.missing_types(), emirates_id=EMIRATES_ID, workflows=compliance.WORKFLOWS,
        overrides=db.session.scalars(sa.select(GateOverride).where(GateOverride.rider_id == rider.id, GateOverride.until >= today())).all(),
    )


@bp.post("/riders/<uuid:rider_id>/override")
def override(rider_id: uuid.UUID):
    """A named person lets a rider past one gate for a while; the policy says who may."""
    rider = get_rider_or_404(g.user, rider_id)
    gate, pol = compliance.gate_of(rider), compliance.policy(rider.market)
    form = OverrideForm(prefix="override")
    form.condition.choices = [SelectChoice(k, k) for k in gate.conditions if pol[k].override_team and g.user.in_team(pol[k].override_team)]
    if not form.validate_on_submit():
        flash(next(iter(form.errors.values()))[0] if form.errors else "Nothing to override.")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    db.session.add(GateOverride(rider_id=rider.id, condition=form.condition.data, reason=form.reason.data, granted_by=g.user.id,
                                until=form.until.data))
    db.session.commit()
    audit("gate_override", g.user.id, f"rider={rider.id} condition={form.condition.data}")
    flash(f"{rider.code} may pass “{compliance.CONDITIONS[form.condition.data][0]}” until {form.until.data:%d %b}.")
    return redirect(url_for("operator.rider", rider_id=rider.id))


@bp.route("/riders/<uuid:rider_id>/login", methods=["GET", "POST"])
def create_login(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if rider.user is not None:
        return redirect(url_for("operator.riders"))
    form = IssueLoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if db.session.scalar(sa.select(User.id).where(User.email == email)):
            form.email.errors.append("Another login already uses that email.")
        else:
            user = User(email=email, role="rider", rider=rider)
            temp = issue_temp_password(user)
            db.session.add(user)
            db.session.commit()
            audit("temp_password_issued", g.user.id, f"user={user.id}")
            return render_template("operator/temp_password.html", name=rider.full_name, email=email, temp=temp)
    return render_template("operator/create_login.html", rider=rider, form=form)


@bp.route("/riders/<uuid:rider_id>/delete", methods=["GET", "POST"])
def delete_rider(rider_id: uuid.UUID):
    """Delete a rider and everything that is only theirs. Their vehicle goes back to the pool."""
    rider = get_rider_or_404(g.user, rider_id)
    documents = db.session.scalars(sa.select(Document).where(Document.rider_id == rider.id)).all()
    payslips = db.session.scalars(sa.select(Payout).where(Payout.rider_id == rider.id)).all()
    vehicle = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id))
    if request.method == "GET":
        return render_template("operator/delete_rider.html", rider=rider, documents=len(documents),
                               payslips=len(payslips), vehicle=vehicle)
    name = rider.full_name
    for row in [*documents, *payslips]:  # payslips take their lines with them
        db.session.delete(row)
    for model in (DailyActivity, ClientOrder, LeaveRequest, GateOverride, ComplianceCase, PerformanceFlag, Grievance, LiabilityItem,
                  VehicleAssignment, RosterShift):
        db.session.execute(sa.delete(model).where(model.rider_id == rider.id))
    for model in (TrafficFine, DamageRecord, InsuranceClaim, Asset):
        db.session.execute(sa.update(model).where(model.rider_id == rider.id).values(rider_id=None))
    if rider.user:
        db.session.delete(rider.user)  # their sessions stop working at the next request
    db.session.delete(rider)
    db.session.commit()
    audit("rider_deleted", g.user.id, f"rider={rider_id}")
    flash(f"{name} was deleted.")
    return redirect(url_for("operator.riders"))


@bp.get("/riders/<uuid:rider_id>/reset-password")
def confirm_reset(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if rider.user is None:
        abort(404)
    return render_template("operator/confirm_reset.html", rider=rider)


@bp.post("/riders/<uuid:rider_id>/reset-password")
def reset_password(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if rider.user is None:
        abort(404)
    temp = issue_temp_password(rider.user)  # also ends the rider's open sessions
    db.session.commit()
    audit("temp_password_issued", g.user.id, f"user={rider.user.id}")
    return render_template("operator/temp_password.html", name=rider.full_name, email=rider.user.email, temp=temp)


EMIRATES_ID = "Emirates ID"  # shortcut: matched by name, add a type code if names get translated
DEFAULT_TYPES = {"Employment contract": True, "Visa": False, EMIRATES_ID: False, "Driving licence": False}  # name: locked PDF
OTHER = "other"


def document_types(market: str) -> list[DocumentType]:
    """The market's document types, creating the defaults on first use (a fresh install has none)."""
    types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market).order_by(DocumentType.name)).all()
    missing = [name for name in DEFAULT_TYPES if name not in {t.name for t in types}]
    if missing:  # shortcut: two operators opening this at the same instant could clash on the unique name; a reload fixes it
        db.session.add_all(DocumentType(market=market, name=n, password_protected=DEFAULT_TYPES[n], alert_days=60 if n == 'Visa' else 30)
                           for n in missing)
        db.session.commit()
        types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market).order_by(DocumentType.name)).all()
    return list(types)


@bp.get("/emirates-id")
def cards():
    """Current Emirates IDs; the operator marks when the physical card arrives and is handed over."""
    docs = db.session.scalars(
        _current_documents()
        .join(DocumentType)
        .where(DocumentType.name == EMIRATES_ID)
        .order_by(Document.card_ready_at.is_(None), Rider.full_name)
    ).all()
    return render_template("operator/cards.html", docs=docs)


@bp.post("/documents/<uuid:doc_id>/card")
def card(doc_id: uuid.UUID):
    doc = db.session.scalar(_current_documents().where(Document.id == doc_id)) or abort(404)
    ready = request.form.get("ready") == "1"
    doc.card_ready_at = utcnow() if ready else None
    db.session.commit()
    audit("card_ready" if ready else "card_collected", g.user.id, f"document={doc.id}")
    if request.form.get("next") == "rider":  # a fixed choice, never a URL from the form
        return redirect(url_for("operator.rider", rider_id=doc.rider_id))
    return redirect(url_for("operator.cards"))


# --- Team: the mega operator manages operators ---------------------------------------

def _operator_or_404(user_id: uuid.UUID) -> User:
    user = db.session.get(User, user_id)
    if user is None or user.role != "operator" or user.is_super:
        abort(404)  # the mega operator is managed only from the environment
    return user


@bp.route("/team", methods=["GET", "POST"])
def team():
    super_required()
    form = OperatorForm()
    form.markets.choices = list(MARKET_TZ)
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        if db.session.scalar(sa.select(User.id).where(User.email == email)):
            form.email.errors.append("Another login already uses that email.")
        else:
            user = User(email=email, role="operator", team=form.team.data)  # issue_temp_password sets the hash below
            user.operator_markets = [OperatorMarket(market=m) for m in form.markets.data]
            temp = issue_temp_password(user)
            db.session.add(user)
            db.session.commit()
            audit("operator_created", g.user.id, f"user={user.id}")
            return render_template("operator/temp_password.html", name="New operator", email=email, temp=temp,
                                   back=url_for("operator.team"))
    operators = db.session.scalars(sa.select(User).where(User.role == "operator").order_by(User.is_super.desc(), User.email)).all()
    return render_template("operator/team.html", form=form, operators=operators)


@bp.post("/team/<uuid:user_id>/reset-password")
def reset_operator(user_id: uuid.UUID):
    super_required()
    user = _operator_or_404(user_id)
    temp = issue_temp_password(user)  # also ends their open sessions
    db.session.commit()
    audit("temp_password_issued", g.user.id, f"user={user.id}")
    return render_template("operator/temp_password.html", name="Operator", email=user.email, temp=temp,
                           back=url_for("operator.team"))


@bp.post("/team/<uuid:user_id>/active")
def set_operator_active(user_id: uuid.UUID):
    super_required()
    user = _operator_or_404(user_id)
    user.active = request.form.get("active") == "1"
    db.session.commit()
    audit("operator_enabled" if user.active else "operator_disabled", g.user.id, f"user={user.id}")
    return redirect(url_for("operator.team"))


# --- Document files -------------------------------------------------------------------

def _resolve_other(form: DocumentForm, market: str, allowed: list[DocumentType]) -> bool:
    """"Other" + a typed name becomes a document type of that market (reused when the name exists). False on a problem."""
    if form.document_type.data != OTHER:
        return True
    if not form.other_name.data:
        form.other_name.errors.append("Enter the name of the document.")
        return False
    doc_type = next((t for t in allowed if t.name.casefold() == form.other_name.data.casefold()), None)  # "visa" is Visa
    if doc_type is None:
        doc_type = DocumentType(market=market, name=form.other_name.data, required=False)
        db.session.add(doc_type)
        db.session.flush()  # committed only with the document
        allowed.append(doc_type)
    form.document_type.data = str(doc_type.id)
    return True


@bp.route("/riders/<uuid:rider_id>/upload", methods=["GET", "POST"])
def upload(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    allowed = document_types(rider.market)
    form = DocumentForm()
    form.document_type.choices = [SelectChoice(str(t.id), t.name) for t in allowed] + [SelectChoice(OTHER, "Other")]
    if request.method == "GET":
        form.document_type.data = request.args.get("type")  # preselect from a "missing" link; unknown ids select nothing
    picked_other = form.document_type.data == OTHER
    if form.validate_on_submit() and _resolve_other(form, rider.market, allowed) and (doc := accept_upload(form, rider, allowed, g.user.id)):
        doc.reviewed_at, doc.reviewed_by = utcnow(), g.user.id  # an operator's own entry needs no second check
        db.session.commit()
        audit("document_uploaded", g.user.id, f"document={doc.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    if picked_other:
        db.session.rollback()  # drop a document type made for an upload that didn't save
        form.document_type.data = OTHER  # shown again as picked; the typed name is still in its box
    return render_template("upload.html", form=form, heading=f"Add a document for {rider.full_name}",
                           back=url_for("operator.rider", rider_id=rider.id),
                           intro="This becomes the rider's current document; the previous one is kept as history. "
                                 "The scan is optional. Contracts must be PDFs: riders download them locked with their date of birth.")


@bp.get("/documents/<uuid:doc_id>/file")
def download(doc_id: uuid.UUID):
    doc = db.session.scalar(
        sa.select(Document).join(Rider).where(
            Document.id == doc_id, Rider.market.in_(g.user.markets), Document.file_type.is_not(None)
        )
    ) or abort(404)
    audit("document_downloaded", g.user.id, f"document={doc.id}")
    return send(doc.file_data, doc.file_type, doc.file_name)


# --- Vehicles ----------------------------------------------------------------------------

def _asset_or_404(asset_id: uuid.UUID) -> Asset:
    asset = db.session.scalar(sa.select(Asset).where(Asset.id == asset_id, Asset.market.in_(g.user.markets)))
    return asset or abort(404)


def _rider_choices(market: str) -> list[SelectChoice]:
    riders = db.session.scalars(riders_query(g.user).where(Rider.market == market).order_by(Rider.full_name)).all()
    return [SelectChoice("", "Pool (not assigned)")] + [SelectChoice(str(r.id), r.full_name) for r in riders]


def _assign(asset: Asset, rider_value: str, form_field) -> bool:
    """Point the vehicle at a rider of its market, or the pool. One vehicle per rider: the rider page shows one."""
    if not rider_value:
        fleet.hand_over(asset, None)
        return True
    rider = db.session.scalar(riders_query(g.user).where(Rider.id == uuid.UUID(rider_value), Rider.market == asset.market))
    if rider is None:
        form_field.errors.append("Choose a rider from the list.")
        return False
    other = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id, Asset.id != asset.id))
    if other:
        form_field.errors.append(f"{rider.full_name} already rides {other.identifier}. Move that one to the pool first.")
        return False
    fleet.hand_over(asset, rider.id)
    return True


DETAILS = ("owner", "service_interval_days", "odometer_km", "service_due_km", "insurance_expiry", "registration_expiry")


def _asset_page(asset: Asset, form: AssetForm | None = None, service_form: ServiceForm | None = None):
    if form is None:
        form = AssetForm(prefix="asset", data={"rider": str(asset.rider_id) if asset.rider_id else "", "status": asset.status,
                                               **{k: getattr(asset, k) for k in DETAILS}})
    form.rider.choices = _rider_choices(asset.market)
    events = db.session.scalars(
        sa.select(MaintenanceEvent).where(MaintenanceEvent.asset_id == asset.id).order_by(MaintenanceEvent.event_date.desc())
    ).all()
    return render_template("operator/asset.html", asset=asset, form=form, service_form=service_form or ServiceForm(prefix="service"),
                           events=events)


@bp.route("/assets/<uuid:asset_id>", methods=["GET", "POST"])
def asset(asset_id: uuid.UUID):
    asset = _asset_or_404(asset_id)
    if request.method == "GET":
        return _asset_page(asset)
    form = AssetForm(prefix="asset")
    form.rider.choices = _rider_choices(asset.market)
    if form.validate_on_submit() and _assign(asset, form.rider.data, form.rider):
        for k in DETAILS:
            setattr(asset, k, getattr(form, k).data)
        asset.status = form.status.data
        db.session.commit()
        audit("asset_updated", g.user.id, f"asset={asset.id}")
        flash(f"{asset.identifier} saved.")
        return redirect(url_for("operator.asset", asset_id=asset.id))
    db.session.rollback()  # a refused change must not linger in the session
    return _asset_page(asset, form=form)


@bp.post("/assets/<uuid:asset_id>/service")
def record_service(asset_id: uuid.UUID):
    asset = _asset_or_404(asset_id)
    form = ServiceForm(prefix="service")
    if not form.validate_on_submit():
        return _asset_page(asset, service_form=form)
    db.session.add(MaintenanceEvent(asset_id=asset.id, event_date=form.event_date.data, type=form.type.data,
                                    notes=form.notes.data or None, cost=form.cost.data, odometer_km=form.odometer_km.data))
    if form.odometer_km.data:
        asset.odometer_km = form.odometer_km.data
    if form.next_due_km.data:
        asset.service_due_km = form.next_due_km.data
    if form.type.data == "service" and (asset.last_service_date is None or form.event_date.data > asset.last_service_date):
        asset.last_service_date = form.event_date.data  # the next-service date counts from here
    db.session.commit()
    audit("maintenance_recorded", g.user.id, f"asset={asset.id}")
    flash(f"{form.type.data.capitalize()} recorded for {asset.identifier}.")
    return redirect(url_for("operator.asset", asset_id=asset.id))


@bp.route("/assets/new", methods=["GET", "POST"])
def new_asset():
    form = NewAssetForm()
    market = g.user.markets[0]  # shortcut: new vehicles go to the operator's first market; add a market choice with KSA
    if form.validate_on_submit():
        identifier = form.plate or f"CYCLE-{uuid.uuid4().hex[:8].upper()}"
        if db.session.scalar(sa.select(Asset.id).where(Asset.identifier == identifier)):
            form.plate_number.errors.append("This number plate is already registered.")
        else:
            asset = Asset(market=market, type=form.type.data, identifier=identifier, last_service_date=form.last_service_date.data,
                          **{k: getattr(form, k).data for k in DETAILS})
            db.session.add(asset)
            db.session.commit()
            audit("asset_created", g.user.id, f"asset={asset.id}")
            return redirect(url_for("operator.asset", asset_id=asset.id))
    return render_template("operator/asset_new.html", form=form)
