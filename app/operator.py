import uuid
from datetime import timedelta

import sqlalchemy as sa
from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from .auth import issue_temp_password
from .forms import IssueLoginForm
from .models import Asset, Document, DocumentType, MaintenanceEvent, OnboardingCost, Payout, Rider, User, db, today, utcnow
from .policy import audit, get_rider_or_404, riders_query, role_required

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
        "counts": {
            "expired": count(docs.where(Document.expiry_date < now)),
            "30": count(docs.where(Document.expiry_date.between(now, now + timedelta(days=30)))),
            "90": count(docs.where(Document.expiry_date.between(now + timedelta(days=31), now + timedelta(days=90)))),
        },
    }


@bp.get("/")
def home():
    """Riders ranked by the date their next document runs out, soonest first."""
    soonest = (
        sa.select(Document.rider_id, sa.func.min(Document.expiry_date).label("soonest"))
        .where(Document.state == "current")
        .group_by(Document.rider_id)
        .subquery()
    )
    page = db.paginate(
        riders_query(g.user)
        .outerjoin(soonest, soonest.c.rider_id == Rider.id)
        .order_by(soonest.c.soonest.is_(None), soonest.c.soonest, Rider.full_name),
        page=request.args.get("page", 1, type=int),
        per_page=50,
        max_per_page=50,
    )
    next_doc = {}
    ids = [rider.id for rider in page.items]
    for doc in db.session.scalars(_current_documents().where(Document.rider_id.in_(ids)).order_by(Document.expiry_date)):
        next_doc.setdefault(doc.rider_id, doc)
    return render_template("operator/home.html", page=page, next_doc=next_doc)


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
    costs = db.session.scalars(sa.select(OnboardingCost).where(OnboardingCost.rider_id == rider.id).order_by(OnboardingCost.funded_date)).all()
    payouts = db.session.scalars(sa.select(Payout).where(Payout.rider_id == rider.id).limit(12)).all()
    audit("rider_viewed", g.user.id, f"rider={rider.id}")  # the page shows phone numbers: keep a trail
    return render_template(
        "operator/rider.html",
        rider=rider,
        current=[d for d in documents if d.state == "current"],
        history=[d for d in documents if d.state != "current"],
        assets=assets,
        events=events,
        costs=costs,
        cost_total=sum((c.amount for c in costs), start=0),
        payouts=payouts,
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
            return render_template("operator/temp_password.html", rider=rider, email=email, temp=temp)
    return render_template("operator/create_login.html", rider=rider, form=form)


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
    return render_template("operator/temp_password.html", rider=rider, email=rider.user.email, temp=temp)


@bp.get("/fleet")
def fleet():
    """Every vehicle in this operator's markets, with who rides it."""
    assets = db.session.scalars(
        sa.select(Asset)
        .outerjoin(Rider)
        .where(Asset.market.in_(g.user.markets))
        .order_by(Asset.rider_id.is_(None), Asset.type, Asset.identifier)
    ).all()
    by_type = {t: sum(a.type == t for a in assets) for t in ("bike", "cycle", "car")}
    return render_template("operator/fleet.html", assets=assets, by_type=by_type)


EMIRATES_ID = "Emirates ID"  # shortcut: matched by name, add a type code if names get translated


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
