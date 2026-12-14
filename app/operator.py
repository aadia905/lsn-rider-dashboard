import csv
import io
import uuid
from datetime import date, timedelta

import sqlalchemy as sa
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .auth import issue_temp_password
from .crypto import blind_index
from wtforms.fields import SelectChoice

from . import bulk, payouts
from .files import accept_upload, send
from .nationalities import NATIONALITIES
from .forms import AssetForm, BulkUploadForm, DocumentForm, IssueLoginForm, NewAssetForm, OperatorForm, ReviewForm, RiderForm, ServiceForm
from .models import MARKET_TZ, OperatorMarket, PayoutPeriod, Asset, Document, DocumentType, MaintenanceEvent, Payout, Rider, StagedFile, User, db, today, utcnow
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


@bp.app_template_global()
def merge(base: dict, **changes) -> dict:
    """Query arguments for a link: `base` (a page's filters) with `changes` applied and empty values dropped."""
    return {k: v for k, v in {**base, **changes}.items() if v}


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
STATUSES = {"onboarding": "Onboarding", "active": "Active", "inactive": "Inactive"}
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
    return query.order_by(*order, Rider.id)  # id last: pages never shuffle between equal rows


def _board_rows(riders, doc: str | None = None):
    """Each rider's soonest-expiring current document (of `doc` if chosen) and the required types they have none of."""
    ids = [rider.id for rider in riders]
    next_doc, have = {}, set()
    for d in db.session.scalars(_current_documents().where(Document.rider_id.in_(ids)).order_by(Document.expiry_date)):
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


def _csv_cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text  # spreadsheet formula injection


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


def _save_rider(form: RiderForm, rider: Rider) -> None:
    # Only these fields come from the form: no mass assignment.
    rider.full_name, rider.market, rider.nationality = form.full_name.data, form.market.data, form.nationality.data
    rider.phone = form.phone.data or None
    rider.date_of_birth = form.date_of_birth.data.isoformat() if form.date_of_birth.data else None
    rider.deployment_date, rider.status = form.deployment_date.data, form.status.data
    rider.manpower_partner = form.manpower_partner.data or None
    rider.salary, rider.salary_period = form.salary.data, form.salary_period.data  # a raise: closed months keep the old figure
    rider.recovery_amount = form.recovery_amount.data or None
    if rider.recovery_amount is None:
        rider.recovery_start = None
    elif rider.recovery_start is None:  # the 12 months start in the month the amount is first entered
        rider.recovery_start = today(rider.market).replace(day=1)


def _rider_form(**prefill) -> RiderForm:
    form = RiderForm(**prefill)
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]  # never a market outside the operator's own
    if prefill.get("obj") and prefill["obj"].nationality not in NATIONALITIES:  # a value saved before the list existed stays valid
        form.nationality.choices.append(SelectChoice(prefill["obj"].nationality, prefill["obj"].nationality))
    return form


@bp.route("/riders/new", methods=["GET", "POST"])
def new_rider():
    form = _rider_form()
    if form.validate_on_submit():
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
    if not form.is_submitted():  # stored as ISO text (encrypted); `obj` would hand the field a string
        form.date_of_birth.data = date.fromisoformat(rider.date_of_birth) if rider.date_of_birth else None
    if form.validate_on_submit():
        _save_rider(form, rider)
        db.session.commit()
        audit("rider_updated", g.user.id, f"rider={rider.id}")
        return redirect(url_for("operator.rider", rider_id=rider.id))
    return render_template("operator/rider_form.html", form=form, rider=rider)


@bp.get("/riders/<uuid:rider_id>")
def rider(rider_id: uuid.UUID):
    """Everything about one rider in one place."""
    rider = get_rider_or_404(g.user, rider_id)
    documents = db.session.scalars(
        sa.select(Document).where(Document.rider_id == rider.id).order_by(Document.state != "current", Document.expiry_date.desc())
    ).all()
    assets = db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id).order_by(Asset.identifier)).all()
    events = db.session.scalars(
        sa.select(MaintenanceEvent)
        .where(MaintenanceEvent.asset_id.in_([a.id for a in assets]))
        .order_by(MaintenanceEvent.event_date.desc())
        .limit(10)
    ).all()
    ledger = db.session.scalars(
        sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id).order_by(PayoutPeriod.start_date.desc()).limit(12)
    ).all()
    audit("rider_viewed", g.user.id, f"rider={rider.id}")  # the page shows phone numbers: keep a trail
    return render_template(
        "operator/rider.html",
        rider=rider,
        current=[d for d in documents if d.state == "current"],
        history=[d for d in documents if d.state != "current"],
        assets=assets,
        events=events,
        recovery_part=payouts.monthly_part(rider.recovery_amount) if rider.recovery_amount else None,
        payouts=ledger,
        missing=rider.missing_types(),
        emirates_id=EMIRATES_ID,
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
    documents = db.session.scalars(sa.select(Document).where(Document.rider_id == rider.id)).all()
    payslips = db.session.scalars(sa.select(Payout).where(Payout.rider_id == rider.id)).all()
    vehicle = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id))
    if request.method == "GET":
        return render_template("operator/delete_rider.html", rider=rider, documents=len(documents),
                               payslips=len(payslips), vehicle=vehicle)
    name = rider.full_name
    for row in [*documents, *payslips]:  # payslips take their deduction lines with them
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


ASSET_TYPES = {"bike": "Bikes", "cycle": "Cycles", "car": "Cars"}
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
    return render_template("operator/fleet.html", assets=assets, by_type=by_type, filters=filters, asset_types=ASSET_TYPES,
                           assigned_options=ASSIGNED, service_options=SERVICE, total=len(every))


EMIRATES_ID = "Emirates ID"  # shortcut: matched by name, add a type code if names get translated
DEFAULT_TYPES = {"Employment contract": True, "Visa": False, EMIRATES_ID: False}  # name: locked PDF download
OTHER = "other"


def _document_types(market: str) -> list[DocumentType]:
    """The market's document types, creating the defaults on first use (a fresh install has none)."""
    types = db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market).order_by(DocumentType.name)).all()
    missing = [name for name in DEFAULT_TYPES if name not in {t.name for t in types}]
    if missing:  # shortcut: two operators opening this at the same instant could clash on the unique name; a reload fixes it
        db.session.add_all(DocumentType(market=market, name=n, password_protected=DEFAULT_TYPES[n]) for n in missing)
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
    allowed = _document_types(rider.market)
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


# --- Many scans at once ------------------------------------------------------------------

def _bulk_page(rows: list[bulk.Row] | None = None):
    """The batch page: the upload box, then one row per waiting scan, pre-filled from guesses or what was typed."""
    bulk.purge_old(g.user)
    riders = db.session.scalars(riders_query(g.user).order_by(Rider.full_name)).all()
    type_names = sorted({t.name for m in g.user.markets for t in _document_types(m)}, key=str.casefold)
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
    types = {m: _document_types(m) for m in g.user.markets}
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
    """Pay periods, newest first; POST calculates this month from each active rider's salary."""
    if request.method == "POST":
        errors = [e for market in g.user.markets if (e := payouts.calculate(payouts.period_for(market, today())))]
        audit("payouts_calculated", g.user.id)
        flash(" ".join(errors) or f"{today():%B %Y} calculated from each active rider's salary.")
        return redirect(url_for("operator.pay"))
    totals = (
        sa.select(Payout.period_id, sa.func.count(Payout.id), sa.func.sum(Payout.gross), sa.func.sum(Payout.net))
        .group_by(Payout.period_id).subquery()
    )
    periods = db.session.execute(
        sa.select(PayoutPeriod, totals.c[1], totals.c[2], totals.c[3])
        .outerjoin(totals, totals.c.period_id == PayoutPeriod.id)
        .where(PayoutPeriod.market.in_(g.user.markets)).order_by(PayoutPeriod.start_date.desc())
    ).all()
    return render_template("operator/pay.html", periods=periods, month=today())


@bp.get("/pay/<uuid:period_id>")
def period(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    rows = db.session.scalars(
        sa.select(Payout).join(Rider).where(Payout.period_id == period.id).order_by(Rider.full_name)
    ).all()
    return render_template("operator/period.html", period=period, rows=rows)


@bp.post("/pay/<uuid:period_id>/recalculate")
def recalculate(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    flash(payouts.calculate(period) or "Recalculated from each active rider's salary and recovery amount.")
    audit("payouts_recalculated", g.user.id, f"period={period.id}")
    return redirect(url_for("operator.period", period_id=period.id))


@bp.route("/pay/<uuid:period_id>/close", methods=["GET", "POST"])
def close_period(period_id: uuid.UUID):
    period = _period_or_404(period_id)
    if period.closed_at:
        return redirect(url_for("operator.period", period_id=period.id))
    if request.method == "POST":
        payouts.close(period)
        audit("payout_period_closed", g.user.id, f"period={period.id}")
        flash(f"{period.start_date:%B %Y} is closed. Riders can now see their pay for it.")
        return redirect(url_for("operator.period", period_id=period.id))
    return render_template("operator/close_period.html", period=period)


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
        asset.rider_id = None
        return True
    rider = db.session.scalar(riders_query(g.user).where(Rider.id == uuid.UUID(rider_value), Rider.market == asset.market))
    if rider is None:
        form_field.errors.append("Choose a rider from the list.")
        return False
    other = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id, Asset.id != asset.id))
    if other:
        form_field.errors.append(f"{rider.full_name} already rides {other.identifier}. Move that one to the pool first.")
        return False
    asset.rider_id = rider.id
    return True


def _asset_page(asset: Asset, form: AssetForm | None = None, service_form: ServiceForm | None = None):
    if form is None:
        form = AssetForm(prefix="asset", data={"rider": str(asset.rider_id) if asset.rider_id else "", "owner": asset.owner,
                                               "service_interval_days": asset.service_interval_days})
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
        asset.owner, asset.service_interval_days = form.owner.data, form.service_interval_days.data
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
            asset = Asset(market=market, type=form.type.data, identifier=identifier, owner=form.owner.data,
                          service_interval_days=form.service_interval_days.data, last_service_date=form.last_service_date.data)
            db.session.add(asset)
            db.session.commit()
            audit("asset_created", g.user.id, f"asset={asset.id}")
            return redirect(url_for("operator.asset", asset_id=asset.id))
    return render_template("operator/asset_new.html", form=form)
