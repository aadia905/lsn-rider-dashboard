import csv
import io
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .auth import issue_temp_password
from .crypto import blind_index
from wtforms.fields import SelectChoice

from flask_wtf import FlaskForm

from . import bulk, documents, imports, ledger, payouts, ratecards, workflows
from .files import accept_upload, send
from .nationalities import NATIONALITIES
from .formulas import FormulaError, figure_name
from .forms import (AssetForm, BulkUploadForm, DayOrdersForm, DocumentForm, IssueLoginForm, MgForm, NameSettingsForm, NewAssetForm, OperatorForm, OrdersForm,
                    OverrideForm, RateCardForm, RULE_PARAMS, ReviewForm, RiderForm, RuleForm, ServiceForm, TryForm)
from .models import (CURRENCY, EXIT_CHECKS, FREQUENCIES, MARKET_TZ, MODES, STATUSES, Advance, Asset, Attendance, Client, DailyOrders, DamageCharge,
                     Document, DocumentType, Grievance, Incident, InsuranceClaim, Intervention, Leave, LiabilityAdjustment, Loan, MaintenanceEvent,
                     OperatorMarket, Payout, PayoutLine, PayoutPeriod, Penalty, RateCard, RateRule, Rider, RiderClient, RiderDeduction,
                     RosterShift, RiderLocation, StagedFile, Task, TrafficFine, User, VehicleAssignment, assign_vehicle, db, set_clients, today, utcnow)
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
        "open_tasks": count(sa.select(Task).where(Task.market.in_(g.user.markets), Task.status == "open", Task.due_date <= now)),
        "counts": {
            "expired": count(docs.where(Document.expiry_date < now)),
            "30": count(docs.where(Document.expiry_date.between(now, now + timedelta(days=30)))),
            "90": count(docs.where(Document.expiry_date.between(now + timedelta(days=31), now + timedelta(days=90)))),
        },
    }


@bp.app_template_global()
def merge(base: dict, **changes) -> dict:
    """Query arguments for a link: `base` (a page's filters) with `changes` applied and empty values dropped."""
    return {k: v for k, v in {**base, **changes}.items() if v}


def _to_check():
    """Rider uploads no operator has looked at yet."""
    return (sa.select(Document).join(Rider).where(Rider.market.in_(g.user.markets), Document.file_uploaded_at.is_not(None),
                                                  Document.verified_at.is_(None), Document.state.in_(("current", "pending"))))


def _market() -> str | None:
    """?market= narrowed to one of this operator's own markets; anything else means all of them."""
    market = request.args.get("market")
    return market if market in g.user.markets else None


WINDOWS = {"expired": "Expired", "30": "0–30 days", "60": "31–60 days", "90": "61–90 days"}


@bp.get("/expiring")
def expiring():
    """Every current document that has expired or runs out within 90 days, soonest first."""
    now = today()
    options = _board_options()
    filters = {k: v for k, v in {
        "market": _market(),
        "window": _choice("window", WINDOWS),
        "q": request.args.get("q", "").strip()[:80] or None,
        "doc": _choice("doc", options["documents"]),
        "status": _choice("status", STATUSES),
        "partner": _choice("partner", [*options["partners"], NO_PARTNER]),
    }.items() if v}
    query = _current_documents().join(DocumentType).where(Document.expiry_date <= now + timedelta(days=90))
    if market := filters.get("market"):
        query = query.where(Rider.market == market)
    if q := filters.get("q"):
        query = query.where(Rider.full_name.icontains(q, autoescape=True))
    if doc := filters.get("doc"):
        query = query.where(DocumentType.name == doc)
    if status := filters.get("status"):
        query = query.where(Rider.status == status)
    if partner := filters.get("partner"):
        query = query.where(Rider.manpower_partner.is_(None) if partner == NO_PARTNER else Rider.manpower_partner == partner)
    bounds = {"expired": (None, -1), "30": (0, 30), "60": (31, 60), "90": (61, 90)}.get(filters.get("window"))
    if bounds:
        low, high = bounds
        if low is not None:
            query = query.where(Document.expiry_date >= now + timedelta(days=low))
        query = query.where(Document.expiry_date <= now + timedelta(days=high))
    page = db.paginate(query.order_by(Document.expiry_date, Rider.full_name, Document.id),
                       page=request.args.get("page", 1, type=int), per_page=50, max_per_page=50)
    return render_template("operator/expiring.html", page=page, windows=WINDOWS, filters=filters, options=options,
                           statuses=STATUSES, no_partner=NO_PARTNER, window=filters.get("window"), market=filters.get("market"),
                           q=filters.get("q", ""))


FILTERS = {"expired": "Expired", "30": "Renew within 30 days", "missing": "Missing documents", "nologin": "No login"}
VEHICLE = {"yes": "Has a vehicle", "no": "No vehicle"}
SORTS = {"expiry": "Soonest expiry", "name": "Name A–Z", "deployed": "Newest deployed", "partner": "Partner"}
NO_PARTNER = "none"


def _choice(name: str, allowed) -> str | None:
    """?name= if it is one of `allowed`, else nothing: a hand-typed value never widens or errors."""
    value = request.args.get(name)
    return value if value in allowed else None


def _board_options() -> dict:
    """What the filter menus offer: only values that exist among this operator's riders."""
    scope = riders_query(g.user).subquery()

    def distinct(column):
        return [v for v in db.session.scalars(sa.select(column).distinct().order_by(column)) if v]

    return {
        "partners": distinct(scope.c.manpower_partner),
        "nationalities": distinct(scope.c.nationality),
        "documents": distinct(sa.select(DocumentType.name).where(DocumentType.market.in_(g.user.markets)).subquery().c.name),
    }


def _board_filters(options: dict) -> dict:
    """The board's filters from the query string, each checked against what may be chosen. Empty ones left out."""
    filters = {
        "q": request.args.get("q", "").strip()[:80] or None,
        "show": _choice("show", FILTERS),
        "market": _market(),
        "status": _choice("status", STATUSES),
        "partner": _choice("partner", [*options["partners"], NO_PARTNER]),
        "nationality": _choice("nationality", options["nationalities"]),
        "doc": _choice("doc", options["documents"]),
        "vehicle": _choice("vehicle", VEHICLE),
        "sort": _choice("sort", [s for s in SORTS if s != "expiry"]),
    }
    return {k: v for k, v in filters.items() if v}


def _search(query: sa.Select, q: str) -> sa.Select:
    """Name or partner (part of it), a plate (part of it), or a document number (exact, through its keyed hash)."""
    plates = sa.select(Asset.rider_id).where(Asset.identifier.icontains(q.replace(" ", ""), autoescape=True))
    numbers = sa.select(Document.rider_id).where(Document.document_number_index == blind_index(q), Document.state == "current")
    return query.where(sa.or_(
        Rider.full_name.icontains(q, autoescape=True),
        Rider.manpower_partner.icontains(q, autoescape=True),
        Rider.id.in_(plates),
        Rider.id.in_(numbers),
    ))


def _board_query(filters: dict):
    """Riders this operator sees, narrowed by every filter at once."""
    now = today()
    query = riders_query(g.user)
    if market := filters.get("market"):
        query = query.where(Rider.market == market)
    if q := filters.get("q"):
        query = _search(query, q)
    if status := filters.get("status"):
        query = query.where(Rider.status == status)
    if partner := filters.get("partner"):
        query = query.where(Rider.manpower_partner.is_(None) if partner == NO_PARTNER else Rider.manpower_partner == partner)
    if nationality := filters.get("nationality"):
        query = query.where(Rider.nationality == nationality)
    if vehicle := filters.get("vehicle"):
        has = Rider.id.in_(sa.select(Asset.rider_id).where(Asset.rider_id.is_not(None)))
        query = query.where(has if vehicle == "yes" else ~has)

    # A chosen document narrows the expiry filters, "missing" and the ranking to that one document.
    current = sa.select(Document.rider_id).where(Document.state == "current")
    types = sa.select(DocumentType.id).where(DocumentType.market == Rider.market, DocumentType.required)
    if doc := filters.get("doc"):
        current = current.join(DocumentType).where(DocumentType.name == doc)
        types = sa.select(DocumentType.id).where(DocumentType.market == Rider.market, DocumentType.name == doc)
    show = filters.get("show")
    if show == "expired":
        query = query.where(Rider.id.in_(current.where(Document.expiry_date < now)))
    elif show == "30":
        query = query.where(Rider.id.in_(current.where(Document.expiry_date.between(now, now + timedelta(days=30)))))
    elif show == "missing":
        need = sa.select(sa.func.count()).select_from(types.correlate(Rider).subquery()).scalar_subquery()
        have = (sa.select(sa.func.count(Document.id)).where(Document.rider_id == Rider.id, Document.state == "current",
                                                           Document.document_type_id.in_(types.correlate(Rider)))
                .correlate(Rider).scalar_subquery())
        query = query.where(have < need)
    elif show == "nologin":
        query = query.where(~Rider.user.has())
    elif doc:  # just a document picked: riders who have it
        query = query.where(Rider.id.in_(current))

    soonest = sa.select(Document.rider_id, sa.func.min(Document.expiry_date).label("soonest")).where(Document.state == "current")
    if doc:
        soonest = soonest.join(DocumentType).where(DocumentType.name == doc)
    soonest = soonest.group_by(Document.rider_id).subquery()
    query = query.outerjoin(soonest, soonest.c.rider_id == Rider.id)
    by_expiry = (soonest.c.soonest.is_(None), soonest.c.soonest)
    order = {
        "name": (Rider.full_name,),
        "deployed": (Rider.deployment_date.is_(None), Rider.deployment_date.desc(), Rider.full_name),
        "partner": (Rider.manpower_partner.is_(None), Rider.manpower_partner, *by_expiry, Rider.full_name),
    }.get(filters.get("sort"), (*by_expiry, Rider.full_name))
    return query.order_by(*order, Rider.id).options(sa.orm.selectinload(Rider.user))  # id last: pages never shuffle


def _board_rows(riders, doc: str | None = None):
    """Each rider's soonest-expiring current document (of `doc` if chosen) and the required types they have none of."""
    ids = [rider.id for rider in riders]
    next_doc, have = {}, set()
    for d in db.session.scalars(_current_documents().where(Document.rider_id.in_(ids)).order_by(Document.expiry_date)
                        .options(sa.orm.joinedload(Document.document_type))):
        if doc is None or d.document_type.name == doc:
            next_doc.setdefault(d.rider_id, d)
        have.add((d.rider_id, d.document_type_id))
    types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market.in_(g.user.markets), DocumentType.required)
                               .order_by(DocumentType.name)).all()
    missing = {r.id: [t.name for t in types if t.market == r.market and (r.id, t.id) not in have] for r in riders}
    return next_doc, missing


@bp.get("/")
def home():
    """Riders ranked by the date their next document runs out, soonest first, narrowed by any filters."""
    options = _board_options()
    filters = _board_filters(options)
    page = db.paginate(_board_query(filters), page=request.args.get("page", 1, type=int), per_page=50, max_per_page=50)
    next_doc, missing = _board_rows(page.items, filters.get("doc"))
    more = {k for k in ("status", "partner", "nationality", "doc", "vehicle", "sort") if k in filters}
    return render_template("operator/home.html", page=page, next_doc=next_doc, missing=missing, filters=filters,
                           options=options, more=more, show_filters=FILTERS, statuses=STATUSES, vehicle_options=VEHICLE,
                           sorts=SORTS, sort_options=[(k, v) for k, v in SORTS.items() if k != "expiry"], no_partner=NO_PARTNER, show=filters.get("show"), q=filters.get("q", ""),
                           market=filters.get("market"))


_csv_cell = imports.csv_cell  # spreadsheet formula injection


@bp.get("/riders.csv")
def export():
    """The board as it is filtered now, for a spreadsheet. No phone or document numbers."""
    filters = _board_filters(_board_options())
    riders = db.session.scalars(_board_query(filters)).all()
    next_doc, missing = _board_rows(riders, filters.get("doc"))
    now = today()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Rider", "Status", "Partner", "Nationality", "Next document", "Expires", "Days left", "Missing documents", "Login"])
    for r in riders:
        doc = next_doc.get(r.id)
        writer.writerow([_csv_cell(v) for v in (
            r.full_name, r.status, r.manpower_partner, r.nationality, doc.document_type.name if doc else "",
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
        flash(form.reason.errors[0] if form.reason.errors else "That didn't go through. Try again.", "error")
        return redirect(url_for("operator.uploads"))
    doc.verified_at, doc.verified_by = utcnow(), g.user.id
    if doc.state == "pending" and form.approve.data:  # it replaces the verified document it was held beside
        for old in db.session.scalars(sa.select(Document).where(Document.rider_id == doc.rider_id, Document.document_type_id == doc.document_type_id,
                                                                Document.state == "current")):
            old.state = "superseded"
        db.session.flush()  # the one-current index must see the old row superseded first
        doc.state = "current"
    if form.reject.data:
        was_pending = doc.state == "pending"
        doc.state, doc.rejection_reason = "revoked", form.reason.data
        db.session.flush()  # the one-current index must see this row revoked first
        previous = db.session.scalar(
            sa.select(Document).where(Document.rider_id == doc.rider_id, Document.document_type_id == doc.document_type_id,
                                      Document.state == "superseded").order_by(Document.expiry_date.desc()).limit(1)
        )
        if previous and not was_pending:  # turning down a bad upload must not leave the rider with no record at all
            previous.state = "current"
    db.session.commit()
    audit("upload_rejected" if form.reject.data else "upload_checked", g.user.id, f"document={doc.id}")
    flash(f"{doc.document_type.name} for {doc.rider.full_name}: {'turned down' if form.reject.data else 'checked'}.")
    return redirect(url_for("operator.uploads"))


def _save_rider(form: RiderForm, rider: Rider) -> None:
    # Only these fields come from the form: no mass assignment.
    rider.full_name, rider.market, rider.nationality = form.full_name.data, form.market.data, form.nationality.data
    rider.phone = form.phone.data or None
    rider.date_of_birth = form.date_of_birth.data.isoformat() if form.date_of_birth.data else None
    rider.deployment_date, rider.status = form.deployment_date.data, form.status.data
    rider.manpower_partner = form.manpower_partner.data or None
    rider.mode = form.mode.data
    for key in ("accommodation", "visa_sponsor", "emergency_contact_name", "emergency_contact_phone", "bank_name", "iban"):
        setattr(rider, key, getattr(form, key).data or None)
    picked = [c for c in _clients([rider.market]) if str(c.id) in form.clients.data]  # a client of another market doesn't apply
    set_clients(rider, picked, {c.id: form.store.data for c in picked})
    heads = {str(h.id): h for h in ledger.heads(rider.market)}
    # Only open cycles pick these up when recalculated; closed ones keep the deductions they were paid with.
    rider.deductions = [RiderDeduction(name=heads[row.form.head.data].name, head_id=heads[row.form.head.data].id, amount=row.form.amount.data,
                                       ends_on=row.form.ends_on.data)
                        for row in form.deductions if row.form.head.data in heads]


def _clients(markets) -> list[Client]:
    return db.session.scalars(sa.select(Client).where(Client.market.in_(markets)).order_by(Client.market, Client.name)).all()


def _client_choices() -> list[SelectChoice]:
    many = len(g.user.markets) > 1
    return [SelectChoice(str(c.id), f"{c.name} ({c.market})" if many else c.name) for c in _clients(g.user.markets)]


def _rider_form(**prefill) -> RiderForm:
    rider = prefill.pop("obj", None)
    form = RiderForm(obj=rider, **prefill) if rider else RiderForm(**prefill)
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]  # never a market outside the operator's own
    form.clients.choices = _client_choices()
    market = form.market.data or (rider.market if rider else g.user.markets[0])
    # shortcut: heads come from the market shown first; switching market in the form drops rows of the other market's heads
    head_choices = [SelectChoice("", "Choose")] + [SelectChoice(str(h.id), h.name) for h in ledger.heads(market) if h.key in (None, "other")]
    for row in form.deductions:
        row.form.head.choices = head_choices
    if rider is not None and not form.is_submitted():
        # not the rider attributes: `obj` would hand these fields rows instead of ids
        form.clients.data = [str(link.client_id) for link in rider.client_links]
        form.store.data = next((link.store for link in rider.client_links if link.store), "")
        for row, saved in zip(form.deductions, rider.deductions + [None] * len(form.deductions)):
            row.form.head.data = str(saved.head_id) if saved and saved.head_id else ""
            row.form.amount.data = saved.amount if saved else None
            row.form.ends_on.data = saved.ends_on if saved else None
    if rider is not None and rider.nationality not in NATIONALITIES:  # a value saved before the list existed stays valid
        form.nationality.choices.append(SelectChoice(rider.nationality, rider.nationality))
    return form


def _phone_free(form: RiderForm, rider: Rider | None) -> bool:
    """False, with a message on the form, when another rider of the market already has this number (phone login needs it unique)."""
    if form.phone.data and imports._phone_taken(form.market.data, form.phone.data, rider):
        form.phone.errors.append("Another rider in this market already has this number.")
        return False
    return True


@bp.route("/riders/new", methods=["GET", "POST"])
def new_rider():
    form = _rider_form()
    if form.validate_on_submit() and _phone_free(form, None):
        rider = Rider()
        _save_rider(form, rider)
        db.session.add(rider)
        db.session.commit()
        audit("rider_created", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/rider_form.html", form=form, rider=None)


@bp.route("/riders/<uuid:rider_id>/edit", methods=["GET", "POST"])
def edit_rider(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    form = _rider_form(obj=rider)
    if rider.status not in ("onboarding", "active", "inactive"):  # set by workflows (on hold, absconded, exited), not this form
        form.status.choices = [SelectChoice(rider.status, STATUSES[rider.status])]
    if not form.is_submitted():  # stored as ISO text (encrypted); `obj` would hand the field a string
        form.date_of_birth.data = date.fromisoformat(rider.date_of_birth) if rider.date_of_birth else None
    if form.validate_on_submit() and _phone_free(form, rider):
        _save_rider(form, rider)
        db.session.commit()
        audit("rider_updated", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/rider_form.html", form=form, rider=rider)


@bp.get("/riders/<uuid:rider_id>")
def rider(rider_id: uuid.UUID):
    """Everything about one rider in one place."""
    rider = get_rider_or_404(g.user, rider_id)
    docs = db.session.scalars(
        sa.select(Document).where(Document.rider_id == rider.id).order_by(Document.state != "current", Document.expiry_date.desc())
    ).all()
    assets = db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id).order_by(Asset.identifier)).all()
    events = db.session.scalars(
        sa.select(MaintenanceEvent)
        .where(MaintenanceEvent.asset_id.in_([a.id for a in assets]))
        .order_by(MaintenanceEvent.event_date.desc())
        .limit(10)
    ).all()
    slips = db.session.scalars(
        sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id).order_by(PayoutPeriod.start_date.desc()).limit(12)
    ).all()
    owed = ledger.balances(rider)
    audit("rider_viewed", g.user.id, f"rider={rider.id}")  # the page shows phone numbers: keep a trail
    return render_template(
        "operator/rider.html",
        rider=rider,
        current=[d for d in docs if d.state == "current"],
        history=[d for d in docs if d.state != "current"],
        assets=assets,
        events=events,
        payouts=slips,
        missing=rider.missing_types(),
        emirates_id=documents.EMIRATES_ID,
        modes=MODES,
        statuses=STATUSES,
        owed=owed,
        outstanding=ledger.outstanding(rider),
        loans=db.session.scalars(sa.select(Loan).where(Loan.rider_id == rider.id).order_by(Loan.start_date.desc())).all(),
        fines=db.session.scalars(sa.select(TrafficFine).where(TrafficFine.rider_id == rider.id).order_by(TrafficFine.offence_at.desc()).limit(10)).all(),
        incidents=db.session.scalars(sa.select(Incident).where(Incident.rider_id == rider.id).order_by(Incident.occurred_on.desc())).all(),
        leave=db.session.scalars(sa.select(Leave).where(Leave.rider_id == rider.id).order_by(Leave.start_date.desc()).limit(5)).all(),
        interventions=db.session.scalars(sa.select(Intervention).where(Intervention.rider_id == rider.id)
                                         .order_by(Intervention.logged_on.desc()).limit(5)).all(),
        last_seen=db.session.scalar(sa.select(RiderLocation).where(RiderLocation.rider_id == rider.id)
                                    .order_by(RiderLocation.recorded_at.desc()).limit(1)),
        vehicle_history=db.session.scalars(sa.select(VehicleAssignment).where(VehicleAssignment.rider_id == rider.id)
                                           .order_by(VehicleAssignment.start_at.desc()).limit(5)).all(),
        roster_reason=workflows.rosterable(rider, today(rider.market)),
        exit_checks=EXIT_CHECKS,
        csrf_form=FlaskForm(),
    )


@bp.route("/riders/<uuid:rider_id>/login", methods=["GET", "POST"])
def create_login(rider_id: uuid.UUID):
    rider = get_rider_or_404(g.user, rider_id)
    if rider.user is not None:
        return redirect(url_for("operator.home"))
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
    docs = db.session.scalars(sa.select(Document).where(Document.rider_id == rider.id)).all()
    payslips = db.session.scalars(sa.select(Payout).where(Payout.rider_id == rider.id)).all()
    vehicle = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id))
    fixed = sum(1 for p in payslips if p.fixed)  # closed or settled pay is history: it is never deleted
    if request.method == "GET" or fixed:
        return render_template("operator/delete_rider.html", rider=rider, documents=len(docs),
                               payslips=len(payslips), fixed=fixed, vehicle=vehicle), 409 if fixed and request.method == "POST" else 200
    name = rider.full_name
    for row in [*docs, *payslips]:  # payslips take their lines and deductions with them
        db.session.delete(row)
    for model in (DailyOrders, Attendance, RosterShift, Leave, Loan, Advance, Penalty, LiabilityAdjustment, Task, Intervention, Grievance,
                  VehicleAssignment, RiderLocation):
        db.session.execute(sa.delete(model).where(model.rider_id == rider.id))
    for model in (TrafficFine, DamageCharge, InsuranceClaim):  # the vehicle's records stay; nobody is charged now
        db.session.execute(sa.update(model).where(model.rider_id == rider.id).values(rider_id=None))
    db.session.execute(sa.update(TrafficFine).where(TrafficFine.rider_id.is_(None), TrafficFine.status == "charged").values(status="unmatched"))
    for row in db.session.scalars(sa.select(Incident).where(Incident.rider_id == rider.id)):
        db.session.execute(sa.update(InsuranceClaim).where(InsuranceClaim.incident_id == row.id).values(incident_id=None))
        db.session.delete(row)
    if vehicle:
        vehicle.rider_id = None
    db.session.execute(sa.update(StagedFile).where(StagedFile.rider_id == rider.id).values(rider_id=None))
    if rider.user:
        db.session.delete(rider.user)  # their sessions stop working at the next request
    db.session.delete(rider)
    db.session.commit()
    audit("rider_deleted", g.user.id, f"rider={rider_id}")
    flash(f"{name} was deleted.")
    return redirect(url_for("operator.home"))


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


ASSET_TYPES = {"bike": "Bikes", "cycle": "Cycles"}
ASSET_STATUSES = {"active": "Active", "in_repair": "In repair", "off_road": "Off road", "retired": "Retired"}
ASSIGNED = {"rider": "With a rider", "pool": "In the pool"}
SERVICE = {"overdue": "Service overdue", "30": "Service within 30 days", "unknown": "Service date not known"}


@bp.get("/fleet")
def fleet():
    """Every vehicle in this operator's markets, soonest service first, narrowed by any filters."""
    filters = {k: v for k, v in {
        "q": request.args.get("q", "").strip()[:80] or None,
        "type": _choice("type", ASSET_TYPES),
        "assigned": _choice("assigned", ASSIGNED),
        "service": _choice("service", SERVICE),
        "owner": _choice("owner", ("lsn", "partner", "rider", "unknown")),
        "status": _choice("status", ASSET_STATUSES),
    }.items() if v}
    query = sa.select(Asset).outerjoin(Rider).where(Asset.market.in_(g.user.markets))
    if q := filters.get("q"):
        query = query.where(sa.or_(Asset.identifier.icontains(q.replace(" ", ""), autoescape=True),
                                   Rider.full_name.icontains(q, autoescape=True)))
    if kind := filters.get("type"):
        query = query.where(Asset.type == kind)
    if assigned := filters.get("assigned"):
        query = query.where(Asset.rider_id.is_not(None) if assigned == "rider" else Asset.rider_id.is_(None))
    if owner := filters.get("owner"):
        query = query.where(Asset.owner == owner)
    if status := filters.get("status"):
        query = query.where(Asset.status == status)
    every = db.session.scalars(sa.select(Asset).where(Asset.market.in_(g.user.markets))).all()
    assets = db.session.scalars(query).all()
    now = today()
    if service := filters.get("service"):  # next_service_due is computed in Python, so this filter is too
        due = {
            "overdue": lambda d: d is not None and d < now,
            "30": lambda d: d is not None and now <= d <= now + timedelta(days=30),
            "unknown": lambda d: d is None,
        }[service]
        assets = [a for a in assets if due(a.next_service_due)]
    # Soonest service first; unknown dates last.
    assets.sort(key=lambda a: (a.next_service_due is None, a.next_service_due or date.max, a.identifier))
    by_type = {t: sum(a.type == t for a in every) for t in ASSET_TYPES}
    by_status = {s: sum(a.status == s for a in every) for s in ASSET_STATUSES}
    return render_template("operator/fleet.html", assets=assets, by_type=by_type, by_status=by_status, today=now, filters=filters,
                           asset_types=ASSET_TYPES, asset_statuses=ASSET_STATUSES, assigned_options=ASSIGNED,
                           service_options=SERVICE, total=len(every))


OTHER = "other"


@bp.get("/emirates-id")
def cards():
    """Current Emirates IDs; the operator marks when the physical card arrives and is handed over."""
    docs = db.session.scalars(
        _current_documents()
        .join(DocumentType)
        .where(DocumentType.name == documents.EMIRATES_ID)
        .order_by(Document.card_ready_at.is_(None), Rider.full_name)
        .options(sa.orm.contains_eager(Document.rider))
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
            user = User(email=email, role="operator")  # issue_temp_password sets the hash below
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
    allowed = documents.ensure_types(rider.market)
    page = {"heading": f"Add a document for {rider.full_name}", "back": url_for("operator.rider", rider_id=rider.id),
            "intro": "This becomes the rider's current document; the previous one is kept as history. The scan is optional."}
    picked = request.form.get("document_type") or request.args.get("type")  # preselected from a "missing" link
    doc_type = next((t for t in allowed if str(t.id) == picked), None)
    if doc_type is None and picked != OTHER:
        return render_template("upload.html", form=None, chooser=[(str(t.id), t.name) for t in allowed] + [(OTHER, "Other")], **page)
    form, spec = documents.typed_form(DocumentForm, rider, doc_type, picked)
    form.document_type.choices = [SelectChoice(str(t.id), t.name) for t in allowed] + [SelectChoice(OTHER, "Other")]
    if (form.validate_on_submit() and documents.check(form, spec, rider, doc_type.name if doc_type else "")
            and _resolve_other(form, rider.market, allowed)
            and (doc := accept_upload(form, rider, allowed, g.user.id, documents.details_from(form, spec)))):
        doc.verified_at, doc.verified_by = utcnow(), g.user.id  # an operator's own entry is verified by them
        db.session.commit()
        audit("document_uploaded", g.user.id, f"document={doc.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    if picked == OTHER:
        db.session.rollback()  # drop a document type made for an upload that didn't save
        form.document_type.data = OTHER
    return render_template("upload.html", form=form, picked=doc_type.name if doc_type else "Other", **page)


# --- Many scans at once ------------------------------------------------------------------

def _bulk_page(rows: list[bulk.Row] | None = None):
    """The batch page: the upload box, then one row per waiting scan, pre-filled from guesses or what was typed."""
    bulk.purge_old(g.user)
    riders = db.session.scalars(riders_query(g.user).order_by(Rider.full_name)).all()
    type_names = sorted({t.name for m in g.user.markets for t in documents.ensure_types(m)}, key=str.casefold)
    form = BulkUploadForm()
    form.rider.choices = [SelectChoice("", "Work it out from the file names")] + [SelectChoice(str(r.id), r.full_name) for r in riders]
    if (chosen := request.args.get("rider")) in {str(r.id) for r in riders}:
        form.rider.data = chosen
    if rows is None:
        rows = bulk.guess_rows(bulk.staged_for(g.user), riders, type_names)
    bulk.find_attach_targets(rows, riders)
    return render_template("operator/bulk_upload.html", form=form, rows=rows, riders=riders, type_names=type_names,
                           other=OTHER, max_batch=bulk.MAX_BATCH, max_staged=bulk.MAX_STAGED, staged_days=bulk.STAGED_DAYS,
                           size_text=bulk.size_text)


@bp.get("/bulk-upload")
def bulk_upload():
    return _bulk_page()


@bp.post("/bulk-upload")
def bulk_stage():
    """Keep a batch of scans for matching. Each is checked like a single upload; refused ones are named."""
    form = BulkUploadForm()
    form.rider.choices = [SelectChoice("", "")] + [SelectChoice(str(r.id), "") for r in db.session.scalars(riders_query(g.user))]
    if not form.validate_on_submit():
        flash("That didn't go through. Choose the files again.")
        return redirect(url_for("operator.bulk_upload"))
    rider = get_rider_or_404(g.user, uuid.UUID(form.rider.data)) if form.rider.data else None
    kept, problems = bulk.stage(g.user, request.files.getlist(form.files.name), rider)
    if kept:
        audit("scans_staged", g.user.id, f"files={kept}")
    if not kept and not problems:
        problems = ["Choose at least one file."]
    flash(" ".join([f"{kept} {'scan' if kept == 1 else 'scans'} ready to match below." if kept else "", *problems]).strip())
    return redirect(url_for("operator.bulk_upload", rider=form.rider.data or None))


@bp.post("/bulk-upload/file")
def bulk_file():
    """File every row that has a rider and a document; rows left blank keep waiting; rows with a problem say why."""
    staged = bulk.staged_for(g.user)
    if discard := request.form.get("discard"):
        db.session.execute(sa.delete(StagedFile).where(StagedFile.uploaded_by == g.user.id, StagedFile.id == _uuid_or_none(discard)))
        db.session.commit()
        flash("Scan discarded.")
        return redirect(url_for("operator.bulk_upload"))
    if request.form.get("discard_all"):
        db.session.execute(sa.delete(StagedFile).where(StagedFile.uploaded_by == g.user.id))
        db.session.commit()
        audit("scans_discarded", g.user.id, f"files={len(staged)}")
        flash("Every waiting scan was discarded.")
        return redirect(url_for("operator.bulk_upload"))

    riders = {str(r.id): r for r in db.session.scalars(riders_query(g.user))}
    types = {m: documents.ensure_types(m) for m in g.user.markets}
    rows, filed = [], 0
    for item in staged:
        key = str(item.id)
        row = bulk.Row(item, **{f: request.form.get(f"{f}-{key}", "").strip()[:80] for f in
                                ("rider", "doc_type", "other", "number", "issued", "expires")})
        if not row.rider and not row.doc_type:
            rows.append(row)  # not matched yet: keeps waiting
            continue
        rider = riders.get(row.rider)
        if rider is None:
            row.errors.append("Choose the rider.")
        elif not row.doc_type:
            row.errors.append("Choose the document.")
        elif doc := bulk.file_row(row, rider, list(types[rider.market]), OTHER, g.user):
            filed += 1
            audit("document_uploaded", g.user.id, f"document={doc.id}")
            continue
        db.session.rollback()  # nothing half-done from a refused row stays in the session
        rows.append(row)
    problems = sum(bool(r.errors) for r in rows)
    message = f"{filed} {'scan' if filed == 1 else 'scans'} filed." if filed else ""
    if problems:
        flash(f"{message} {problems} {'needs' if problems == 1 else 'need'} a fix: see the rows marked below.".strip())
        return _bulk_page(rows)
    flash(message or "Nothing was filed: choose a rider and a document for at least one scan.")
    return redirect(url_for("operator.bulk_upload"))


def _uuid_or_none(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


@bp.get("/bulk-upload/<uuid:staged_id>/file")
def staged_download(staged_id: uuid.UUID):
    item = db.session.scalar(sa.select(StagedFile).where(StagedFile.id == staged_id, StagedFile.uploaded_by == g.user.id)) or abort(404)
    audit("staged_scan_downloaded", g.user.id, f"staged={item.id}")
    return send(item.file_data, item.file_type, item.file_name)


@bp.get("/documents/<uuid:doc_id>/file")
def download(doc_id: uuid.UUID):
    doc = db.session.scalar(
        sa.select(Document).join(Rider).where(
            Document.id == doc_id, Rider.market.in_(g.user.markets), Document.file_type.is_not(None)
        )
    ) or abort(404)
    audit("document_downloaded", g.user.id, f"document={doc.id}")
    return send(doc.file_data, doc.file_type, doc.file_name)


# --- Payouts ---------------------------------------------------------------------------

def _period_or_404(period_id: uuid.UUID) -> PayoutPeriod:
    period = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.id == period_id, PayoutPeriod.market.in_(g.user.markets)))
    return period or abort(404)


@bp.route("/pay", methods=["GET", "POST"])
def pay():
    """Pay periods, newest first; the orders CSV import; one-click payroll for the current cycles."""
    form = OrdersForm()
    result = None
    if request.form.get("calculate") and FlaskForm().validate_on_submit():
        notes = []
        for market in g.user.markets:
            weekly = db.session.scalar(sa.select(Client.id).where(Client.market == market, Client.frequency == "weekly").limit(1))
            for frequency in ("monthly", "weekly") if weekly else ("monthly",):
                if note := payouts.calculate(payouts.period_for(market, today(market), frequency)):
                    notes.append(note)
        audit("payouts_calculated", g.user.id)
        flash(" ".join(notes) or "This cycle's payroll is calculated from the imported orders, the rate cards in force and the deductions engine.")
        return redirect(url_for("operator.pay"))
    if form.validate_on_submit():
        imported, problems = imports.run("orders", form.file.data.read(imports.MAX_CSV_BYTES + 1), g.user.markets, g.user.id)
        audit("orders_imported", g.user.id, f"rows={imported} problems={len(problems)}")
        result = {"imported": imported, "problems": problems}
    totals = (
        sa.select(Payout.period_id, sa.func.count(Payout.id), sa.func.sum(Payout.orders), sa.func.sum(Payout.gross), sa.func.sum(Payout.net))
        .group_by(Payout.period_id).subquery()
    )
    periods = db.session.execute(
        sa.select(PayoutPeriod, totals.c[1], totals.c[2], totals.c[3], totals.c[4])
        .outerjoin(totals, totals.c.period_id == PayoutPeriod.id)
        .where(PayoutPeriod.market.in_(g.user.markets)).order_by(PayoutPeriod.start_date.desc())
    ).all()
    return render_template("operator/pay.html", form=form, result=result, periods=periods, month=today(), csrf_form=FlaskForm())


def _day_form(period: PayoutPeriod) -> DayOrdersForm:
    day_form = DayOrdersForm()
    links = db.session.execute(
        sa.select(Rider, Client).join(RiderClient, RiderClient.rider_id == Rider.id).join(Client, Client.id == RiderClient.client_id)
        .where(Rider.market == period.market, Client.frequency == period.frequency).order_by(Rider.full_name, Client.name)).all()
    day_form.rider.choices = [("", "Choose a rider")] + list(dict.fromkeys((str(r.id), f"{r.full_name} ({r.staff_id})") for r, _ in links))
    day_form.client.choices = list(dict.fromkeys((str(c.id), c.name) for _, c in links))
    day_form.links = {(str(r.id), str(c.id)) for r, c in links}
    day_form.date.render_kw = {"min": period.start_date.isoformat(), "max": period.end_date.isoformat()}
    if request.method == "GET":
        day_form.date.data = min(max(today(), period.start_date), period.end_date)
    return day_form


def _period_page(period: PayoutPeriod, day_form: DayOrdersForm | None = None):
    rows = db.session.scalars(
        sa.select(Payout).join(Rider).where(Payout.period_id == period.id).order_by(Rider.full_name)
    ).all()
    return render_template("operator/period.html", period=period, rows=rows, modes=MODES, day_form=day_form or _day_form(period))


@bp.get("/pay/<uuid:period_id>")
def period(period_id: uuid.UUID):
    return _period_page(_period_or_404(period_id))


@bp.post("/pay/<uuid:period_id>/day")
def day_orders(period_id: uuid.UUID):
    """Type or correct one rider's day for one client: the same checks as the orders import, then Recalculate."""
    period = _period_or_404(period_id)
    if period.closed_at:
        flash("This period is closed. Its figures can't change.", "error")
        return redirect(url_for("operator.period", period_id=period.id))
    form = _day_form(period)
    if not form.validate_on_submit():
        return _period_page(period, form)
    if not period.start_date <= form.date.data <= period.end_date:
        form.date.errors.append(f"Pick a day from {period.start_date:%d %b %Y} to {period.end_date:%d %b %Y}.")
    if not form.rider.data:
        form.rider.errors.append("Choose a rider.")
    elif (form.rider.data, form.client.data) not in form.links:
        form.client.errors.append("That rider isn't on that rate card.")
    hours, figures = None, {}
    try:
        hours = imports.hours_value(form.hours.data or "")
    except imports.RowError as e:
        form.hours.errors.append(str(e))
    try:
        for item in filter(None, (part.strip() for part in (form.figures.data or "").split(","))):
            name, _, value = (x.strip() for x in item.partition("="))
            key = figure_name(name)
            if key is None or key in ("orders", "days", "hours", "share") or key in figures:
                raise imports.RowError(f"Figures: '{name}' can't be used (reserved, starts with a digit, or written twice).")
            figures[key] = value
        figures = imports.figure_values(figures)
    except imports.RowError as e:
        form.figures.errors.append(str(e))
    if any(f.errors for f in (form.date, form.rider, form.client, form.hours, form.figures)):
        return _period_page(period, form)
    row = db.session.scalar(sa.select(DailyOrders).where(DailyOrders.rider_id == uuid.UUID(form.rider.data), DailyOrders.order_date == form.date.data,
                                                         DailyOrders.client_id == uuid.UUID(form.client.data)))
    if form.orders.data == 0 and hours is None and not figures:
        if row:
            db.session.delete(row)
    else:
        if row is None:
            row = DailyOrders(rider_id=uuid.UUID(form.rider.data), client_id=uuid.UUID(form.client.data), order_date=form.date.data)
            db.session.add(row)
        # blank hours keep the stored hours; typed figures overwrite by name, the others stay
        row.orders, row.hours = form.orders.data, hours if hours is not None else row.hours
        row.figures = {**(row.figures or {}), **figures} or None
    db.session.commit()
    audit("day_orders_saved", g.user.id, f"period={period.id} rider={form.rider.data} client={form.client.data} date={form.date.data.isoformat()}")
    flash("Saved. Recalculate to update pay.")
    return redirect(url_for("operator.period", period_id=period.id))


@bp.post("/pay/<uuid:period_id>/recalculate")
def recalculate(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    note = payouts.calculate(period)
    flash(note or "Recalculated from the imported orders and the rate cards in force.")
    if note is None:  # a note means nothing was written
        audit("payouts_recalculated", g.user.id, f"period={period.id}")
    return redirect(url_for("operator.period", period_id=period.id))


@bp.route("/payouts/<uuid:payout_id>/override", methods=["GET", "POST"])
def override(payout_id: uuid.UUID):
    """The exception: the operator types the final payout for one rider's open month, with a reason."""
    payout = db.session.scalar(
        sa.select(Payout).join(PayoutPeriod).where(Payout.id == payout_id, PayoutPeriod.market.in_(g.user.markets))
    ) or abort(404)
    back = redirect(url_for("operator.period", period_id=payout.period_id))
    if payout.fixed:
        flash("This payout is closed (or a settled exit). Its figures can't change.", "error")
        return back
    if payout.transfer_status in payouts.SENT:
        flash("This payout was already sent to the bank (or paid another way). Its figures can't change.")
        return back
    if request.form.get("clear"):
        payouts.override(payout, None, None, g.user.id)
        audit("payout_override_cleared", g.user.id, f"payout={payout.id}")
        return back
    form = OverrideForm(data={"amount": payout.gross, "reason": payout.override_reason})
    if form.validate_on_submit():
        payouts.override(payout, form.amount.data, form.reason.data, g.user.id)
        audit("payout_overridden", g.user.id, f"payout={payout.id}")
        flash(f"{payout.rider.full_name}: final payout set by hand.")
        return back
    return render_template("operator/override.html", payout=payout, form=form)


# --- Rate cards (their names are the groups): configured by operators, never in code ----------------------

def _cards():
    return sa.select(RateCard).join(Client).where(RateCard.market.in_(g.user.markets))


@bp.get("/rate-cards")
def rate_cards():
    cards = db.session.scalars(_cards().order_by(RateCard.market, Client.name, RateCard.mode, RateCard.effective_from.desc())).all()
    locked = {c.id for c in cards if _card_used_by_closed_month(c)}
    return render_template("operator/rate_cards.html", cards=cards, modes=MODES, today=today(), locked=locked)


def _card_used_by_closed_month(card: RateCard) -> bool:
    return bool(db.session.scalar(sa.select(PayoutLine.id).join(Payout).join(PayoutPeriod).where(
        PayoutLine.rate_card_id == card.id, sa.or_(PayoutPeriod.closed_at.is_not(None), Payout.locked_at.is_not(None))).limit(1)))


_FREQUENCY_LOCKED = "{name} has already been paid, and cycles follow how often it is paid, so Paid can't change now."


def _name_paid_closed(client: Client) -> bool:
    """Payslips read the name live, so a name a closed cycle or locked payout was paid under keeps it."""
    return bool(db.session.scalar(sa.select(PayoutLine.id).join(Payout).join(PayoutPeriod).where(
        PayoutLine.client_id == client.id, sa.or_(PayoutPeriod.closed_at.is_not(None), Payout.locked_at.is_not(None))).limit(1)))


def _find_client(market: str, name: str) -> Client | None:
    return db.session.scalar(sa.select(Client).where(Client.market == market, sa.func.lower(Client.name) == name.lower()))


def _name_taken(client: Client, name: str) -> bool:
    return bool(db.session.scalar(sa.select(Client.id).where(Client.market == client.market, Client.id != client.id, sa.func.lower(Client.name) == name.lower())))


def _frequency_ok(client: Client, frequency: str) -> bool:
    return frequency == client.frequency or not db.session.scalar(sa.select(PayoutLine.id).where(PayoutLine.client_id == client.id).limit(1))


@bp.route("/rate-cards/new", methods=["GET", "POST"])
def new_rate_card():
    """A new card for a market, rate card name and mode. The name's group is created on first use; the card it follows ends the day before."""
    form = RateCardForm()
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]
    if request.method == "GET":
        form.market.data = g.user.markets[0]
    if form.validate_on_submit():
        client = _find_client(form.market.data, form.name.data)
        if client and form.frequency.data and not _frequency_ok(client, form.frequency.data):
            form.frequency.errors.append(_FREQUENCY_LOCKED.format(name=client.name))
            client = None
        elif not client:
            try:
                with db.session.begin_nested():  # a request that created the name a moment ago wins: use its group
                    client = Client(market=form.market.data, name=form.name.data, frequency=form.frequency.data or "monthly")
                    db.session.add(client)
            except sa.exc.IntegrityError:
                client = _find_client(form.market.data, form.name.data)
        if client and form.billing_rate.data is not None:
            client.billing_rate = form.billing_rate.data
    else:
        client = None
    if client:
        start = form.effective_from.data
        store = form.store.data or None
        same = sa.select(RateCard).where(RateCard.market == client.market, RateCard.client_id == client.id, RateCard.mode == form.mode.data,
                                         RateCard.store.is_(None) if store is None else RateCard.store == store)
        later = db.session.scalar(same.where(RateCard.effective_from >= start).limit(1))
        closed = db.session.scalar(sa.select(PayoutPeriod.id).where(PayoutPeriod.market == client.market, PayoutPeriod.closed_at.is_not(None),
                                                                    PayoutPeriod.end_date >= start).limit(1))
        if later:
            form.effective_from.errors.append(f"A card named {client.name} for this mode already starts on {later.effective_from:%d %b %Y}. "
                                              "Start the new one after it.")
        elif closed:
            form.effective_from.errors.append("A month from this date on is already closed and paid. Start the card after the last closed month.")
        else:
            previous = db.session.scalar(same.where(RateCard.effective_to.is_(None)))
            if previous:
                previous.effective_to = start - timedelta(days=1)
            card = RateCard(market=client.market, client_id=client.id, mode=form.mode.data, effective_from=start,
                            currency=CURRENCY[client.market], minimum_guarantee=form.minimum_guarantee.data,
                            mg_min_days=form.mg_min_days.data, mg_min_orders=form.mg_min_orders.data, store=store,
                            rules=[RateRule(position=r.position, kind=r.kind, label=r.label, params=dict(r.params), formula=r.formula,
                                            after_mg=r.after_mg) for r in (previous.rules if previous else [])])
            db.session.add(card)
            db.session.commit()
            audit("rate_card_created", g.user.id, f"card={card.id}")
            flash("Rate card saved" + (" with the rules of the card before it" if card.rules else "") + ". Recalculate any open cycle it covers.")
            return redirect(url_for("operator.rate_card", card_id=card.id))
    return render_template("operator/rate_card_new.html", form=form, names=sorted({c.name for c in _clients(g.user.markets)}, key=str.lower))


def _card_or_404(card_id: uuid.UUID) -> RateCard:
    return db.session.scalar(_cards().where(RateCard.id == card_id)) or abort(404)


def _describe(rule: RateRule, currency: str) -> str:
    try:
        ratecards.build(rule.kind, rule.params)  # describe() trusts its params: check them first
        return ratecards.describe(rule.kind, rule.params, currency)
    except (FormulaError, KeyError):
        return f"Formula: {rule.formula}"


def _card_page(card: RateCard, rule_form=None, mg_form=None, try_form=None, tried=None, name_form=None):
    return render_template("operator/rate_card.html", card=card, modes=MODES, today=today(), locked=_card_used_by_closed_month(card),
                           rules=[(r, _describe(r, card.currency)) for r in card.rules], rule_form=rule_form or RuleForm(),
                           mg_form=mg_form or MgForm(obj=card), try_form=try_form or TryForm(), tried=tried,
                           name_form=name_form or NameSettingsForm(name=card.client.name, frequency=card.client.frequency, billing_rate=card.client.billing_rate))


@bp.get("/rate-cards/<uuid:card_id>")
def rate_card(card_id: uuid.UUID):
    return _card_page(_card_or_404(card_id))


def _editable_card(card_id: uuid.UUID) -> RateCard | None:
    """The card, or None (with a flash) when a closed cycle was paid with it."""
    card = _card_or_404(card_id)
    if _card_used_by_closed_month(card):
        flash("A closed cycle was paid with this card, so it can't change. Add a new card instead.", "error")
        return None
    return card


def _rule_error_field(form: RuleForm, message: str):
    """The field a build error is about, so it prints under it (the kind radios when it is not about one field)."""
    kind, names = form.kind.data, RULE_PARAMS.get(form.kind.data, ())
    if kind == "tiers":
        name = "figure" if message.startswith("Pick a valid figure") else "mode" if message.startswith("Choose how") else "tiers"
    elif kind == "per_km" and "distance" in message:
        name = "after"
    elif kind == "incentive" and "minimum" in message:
        name = "min_orders"
    elif kind == "fuel_stipend" and message.startswith("Choose whether"):
        name = "per"
    else:
        name = names[0] if names and not message.startswith("Only motorcyclists") and not message.startswith("That rule is too long") else "kind"
    return form[name]


@bp.post("/rate-cards/<uuid:card_id>/rules")
def add_rule(card_id: uuid.UUID):
    if not (card := _editable_card(card_id)):
        return redirect(url_for("operator.rate_card", card_id=card_id))
    form = RuleForm()
    if form.validate_on_submit():
        params = form.params()
        try:
            if form.kind.data == "fuel_stipend" and card.mode != "biker":
                raise FormulaError("Only motorcyclists get a fuel stipend.")
            formula, after_mg = ratecards.build(form.kind.data, params)
        except FormulaError as e:
            _rule_error_field(form, str(e)).errors.append(str(e))
        else:
            label = form.label.data or ratecards.describe(form.kind.data, params, card.currency)[:80]
            card.rules.append(RateRule(position=max((r.position for r in card.rules), default=-1) + 1, kind=form.kind.data, label=label,
                                       params=params, formula=formula, after_mg=after_mg))
            db.session.commit()
            audit("rate_rule_added", g.user.id, f"card={card.id}")
            flash("Rule added. Recalculate any open cycle this card covers.")
            return redirect(url_for("operator.rate_card", card_id=card.id))
    return _card_page(card, rule_form=form)


def _rule_or_404(card: RateCard, rule_id: int) -> RateRule:
    return next((r for r in card.rules if r.id == rule_id), None) or abort(404)


@bp.post("/rate-cards/<uuid:card_id>/rules/<int:rule_id>/move")
def move_rule(card_id: uuid.UUID, rule_id: int):
    if (card := _editable_card(card_id)) and FlaskForm().validate_on_submit():
        rules = list(card.rules)
        i = rules.index(_rule_or_404(card, rule_id))
        j = i - 1 if request.form.get("direction") == "up" else i + 1
        if 0 <= j < len(rules):
            rules[i], rules[j] = rules[j], rules[i]
            for n, r in enumerate(rules):
                r.position = n
            db.session.commit()
            audit("rate_rule_moved", g.user.id, f"card={card.id}")
    return redirect(url_for("operator.rate_card", card_id=card_id))


@bp.post("/rate-cards/<uuid:card_id>/rules/<int:rule_id>/delete")
def delete_rule(card_id: uuid.UUID, rule_id: int):
    if (card := _editable_card(card_id)) and FlaskForm().validate_on_submit():
        card.rules.remove(_rule_or_404(card, rule_id))
        for n, r in enumerate(card.rules):
            r.position = n
        db.session.commit()
        audit("rate_rule_deleted", g.user.id, f"card={card.id}")
        flash("Rule deleted. Recalculate any open cycle this card covers.")
    return redirect(url_for("operator.rate_card", card_id=card_id))


@bp.post("/rate-cards/<uuid:card_id>/mg")
def card_mg(card_id: uuid.UUID):
    if not (card := _editable_card(card_id)):
        return redirect(url_for("operator.rate_card", card_id=card_id))
    form = MgForm()
    if not form.validate_on_submit():
        return _card_page(card, mg_form=form)
    card.minimum_guarantee, card.mg_min_days, card.mg_min_orders = form.minimum_guarantee.data, form.mg_min_days.data, form.mg_min_orders.data
    db.session.commit()
    audit("rate_card_mg_changed", g.user.id, f"card={card.id}")
    flash("Minimum guarantee saved. Recalculate any open cycle this card covers.")
    return redirect(url_for("operator.rate_card", card_id=card.id))


@bp.post("/rate-cards/<uuid:card_id>/name")
def card_name(card_id: uuid.UUID):
    """Edit the card's name settings: the name, how often it is paid, what it is billed per order. Applies to every card of the name."""
    card = _card_or_404(card_id)
    client, form = card.client, NameSettingsForm()
    if not form.validate_on_submit():
        return _card_page(card, name_form=form)
    if form.name.data != client.name and _name_paid_closed(client):
        form.name.errors.append("A closed cycle was paid under this name, so it can't be renamed. Add a new rate card name instead.")
    elif _name_taken(client, form.name.data):
        form.name.errors.append(f"This market already has a rate card named {form.name.data}.")
    elif not _frequency_ok(client, form.frequency.data):
        form.frequency.errors.append(_FREQUENCY_LOCKED.format(name=client.name))
    else:
        client.name, client.frequency, client.billing_rate = form.name.data, form.frequency.data, form.billing_rate.data
        try:
            db.session.commit()
        except sa.exc.IntegrityError:  # another request took the name between the check and the save
            db.session.rollback()
            form.name.errors.append(f"A rate card named {form.name.data} already exists.")
            return _card_page(db.session.get(RateCard, card_id), name_form=form)
        audit("rate_card_name_changed", g.user.id, f"card={card.id} client={client.id}")
        flash("Name settings saved. Recalculate any open cycle it covers.")
        return redirect(url_for("operator.rate_card", card_id=card.id))
    return _card_page(card, name_form=form)


# A refresh or Back after a failed submit asks for these URLs with GET: send it to the page the form is on
for _path in ("rules", "mg", "try", "name"):
    bp.add_url_rule(f"/rate-cards/<uuid:card_id>/{_path}", f"{_path}_get", lambda card_id: redirect(url_for("operator.rate_card", card_id=card_id)))
bp.add_url_rule("/pay/<uuid:period_id>/day", "day_orders_get", lambda period_id: redirect(url_for("operator.period", period_id=period_id)))


def _parse_figures(text: str) -> dict[str, Decimal]:
    out = {}
    for item in filter(None, (part.strip() for part in text.split(","))):
        name, _, value = (x.strip() for x in item.partition("="))
        if figure_name(name) != name:
            raise FormulaError(f"'{name}' is not a figure name. Write figures like orders=400, days=26.")
        try:
            out[name] = Decimal(value)
        except InvalidOperation:
            out[name] = Decimal("NaN")
        if not out[name].is_finite():
            raise FormulaError(f"The value of {name} must be a number.")
    return out


@bp.post("/rate-cards/<uuid:card_id>/try")
def try_card(card_id: uuid.UUID):
    """Work the card out on figures the operator types; nothing is saved."""
    card = _card_or_404(card_id)
    form, tried = TryForm(), None
    if form.validate_on_submit():
        try:
            tried = payouts.compute(card, _parse_figures(form.figures.data))
        except FormulaError as e:
            form.figures.errors.append(str(e))
    return _card_page(card, try_form=form, tried=tried)


@bp.post("/rate-cards/<uuid:card_id>/delete")
def delete_rate_card(card_id: uuid.UUID):
    """Undo a mistake: only a card no closed month used. The card before it comes back into force."""
    card = db.session.scalar(_cards().where(RateCard.id == card_id)) or abort(404)
    if _card_used_by_closed_month(card):
        flash("A closed month was paid with this card, so it stays. Add a new card instead.", "error")
        return redirect(url_for("operator.rate_cards"))
    previous = db.session.scalar(sa.select(RateCard).where(
        RateCard.market == card.market, RateCard.client_id == card.client_id, RateCard.mode == card.mode,
        RateCard.store.is_(None) if card.store is None else RateCard.store == card.store,
        RateCard.effective_to == card.effective_from - timedelta(days=1)))
    if previous:
        previous.effective_to = card.effective_to
    for line in db.session.scalars(sa.select(PayoutLine).where(PayoutLine.rate_card_id == card.id)):
        line.rate_card_id = None  # open cycles only; recalculating picks the card now in force
    db.session.delete(card)
    db.session.commit()
    audit("rate_card_deleted", g.user.id, f"card={card_id}")
    flash("Rate card deleted. Recalculate any open month it covered.")
    return redirect(url_for("operator.rate_cards"))


@bp.route("/pay/<uuid:period_id>/close", methods=["GET", "POST"])
def close_period(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    if period.closed_at:
        return redirect(url_for("operator.period", period_id=period.id))
    def pay():
        return {p.rider_id: (p.gross, p.net, p.calculated) for p in db.session.scalars(sa.select(Payout).where(Payout.period_id == period.id))}
    if request.method == "POST":
        before = pay()
        try:  # close what the inputs say now, never figures left stale by a later edit
            note = payouts._recalculate(period, None, False)
        except FormulaError as e:
            flash(f"Not closed: {e}")
            return redirect(url_for("operator.period", period_id=period.id))
        after = pay()
        if before != after:
            audit("payouts_recalculated", g.user.id, f"period={period.id}")
            changed = sum(1 for r in before.keys() | after.keys() if before.get(r) != after.get(r))
            flash(f"Not closed: pay changed for {changed} rider{'s' if changed != 1 else ''} since the last calculation (orders, a rate "
                  f"card or deductions changed). It's recalculated now: check the figures, then close again. {note or ''}".strip())
            return redirect(url_for("operator.period", period_id=period.id))
        if not after and not request.form.get("empty"):
            flash("Nobody has pay in this cycle. Tick the box to close it empty.")
            return render_template("operator/close_period.html", period=period, empty=True)
        if note:
            flash(note)
        payouts.close(period)
        audit("payout_period_closed", g.user.id, f"period={period.id}")
        flash(f"{period.label} is closed. Riders can now see their pay for it.")
        return redirect(url_for("operator.period", period_id=period.id))
    return render_template("operator/close_period.html", period=period, empty=not pay())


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
        assign_vehicle(asset, None)
        return True
    rider = db.session.scalar(riders_query(g.user).where(Rider.id == uuid.UUID(rider_value), Rider.market == asset.market))
    if rider is None:
        form_field.errors.append("Choose a rider from the list.")
        return False
    other = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id, Asset.id != asset.id))
    if other:
        form_field.errors.append(f"{rider.full_name} already rides {other.identifier}. Move that one to the pool first.")
        return False
    assign_vehicle(asset, rider.id)
    return True


def _asset_page(asset: Asset, form: AssetForm | None = None, service_form: ServiceForm | None = None):
    if form is None:
        form = AssetForm(prefix="asset", obj=asset)
        form.rider.data = str(asset.rider_id) if asset.rider_id else ""  # `obj` would hand it the Rider row
    form.rider.choices = _rider_choices(asset.market)
    events = db.session.scalars(
        sa.select(MaintenanceEvent).where(MaintenanceEvent.asset_id == asset.id).order_by(MaintenanceEvent.event_date.desc())
    ).all()
    history = db.session.scalars(sa.select(VehicleAssignment).where(VehicleAssignment.asset_id == asset.id)
                                 .order_by(VehicleAssignment.start_at.desc()).limit(20)).all()
    damage = db.session.scalars(sa.select(DamageCharge).where(DamageCharge.asset_id == asset.id).order_by(DamageCharge.event_date.desc())).all()
    fines = db.session.scalars(sa.select(TrafficFine).where(TrafficFine.asset_id == asset.id).order_by(TrafficFine.offence_at.desc()).limit(10)).all()
    return render_template("operator/asset.html", asset=asset, form=form, service_form=service_form or ServiceForm(prefix="service"),
                           events=events, history=history, damage=damage, fines=fines, today=today(asset.market))


@bp.route("/assets/<uuid:asset_id>", methods=["GET", "POST"])
def asset(asset_id: uuid.UUID):
    asset = _asset_or_404(asset_id)
    if request.method == "GET":
        return _asset_page(asset)
    form = AssetForm(prefix="asset")
    form.rider.choices = _rider_choices(asset.market)
    if form.validate_on_submit() and _assign(asset, form.rider.data, form.rider):
        for key in ("owner", "status", "service_interval_days", "service_interval_km", "odometer_km", "service_booked_on",
                    "registration_expiry", "insurance_policy", "insurance_expiry"):
            value = getattr(form, key).data
            setattr(asset, key, None if value == "" else value)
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
                                    notes=form.notes.data or None, cost=form.cost.data))
    if form.km.data is not None and (asset.odometer_km or 0) < form.km.data:
        asset.odometer_km = form.km.data
    if form.type.data == "service" and (asset.last_service_date is None or form.event_date.data >= asset.last_service_date):
        asset.last_service_date = form.event_date.data  # the next-service date counts from here
        asset.last_service_km = form.km.data if form.km.data is not None else asset.last_service_km
        asset.service_booked_on = None
    db.session.commit()
    audit("maintenance_recorded", g.user.id, f"asset={asset.id}")
    flash(f"{form.type.data.capitalize()} recorded for {asset.identifier}.")
    return redirect(url_for("operator.asset", asset_id=asset.id))


@bp.route("/assets/new", methods=["GET", "POST"])
def new_asset():
    form = NewAssetForm()
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]
    form.plate_markets = list(g.user.markets)
    if len(g.user.markets) == 1:
        form.market.data = g.user.markets[0]  # nothing to choose
    if form.validate_on_submit():
        market = form.market.data
        identifier = form.plate or f"CYCLE-{uuid.uuid4().hex[:8].upper()}"
        if db.session.scalar(sa.select(Asset.id).where(Asset.identifier == identifier)):
            form.plate_number.errors.append("This number plate is already registered.")
        else:
            asset = Asset(market=market, type=form.type.data, identifier=identifier, owner=form.owner.data,
                          service_interval_days=form.service_interval_days.data, last_service_date=form.last_service_date.data)
            db.session.add(asset)
            db.session.commit()
            audit("asset_created", g.user.id, f"asset={asset.id}")
            return redirect(url_for("operator.asset", asset_id=asset.id))
    return render_template("operator/asset_new.html", form=form)


# The other operator screens register their routes on this blueprint.
from . import ops_admin, ops_fleet, ops_money, ops_people  # noqa: E402,F401
