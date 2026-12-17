import uuid
from datetime import timedelta

import sqlalchemy as sa
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import fleet, limiter
from . import pay as earn
from .auth import check_password
from .files import accept_upload, birthday_password, lock_pdf, send
from .forms import PLATE_RE, AdvanceForm, GrievanceForm, LeaveForm, UnlockForm, UploadForm, VehicleForm
from .models import Asset, Document, DocumentType, Grievance, LeaveRequest, LiabilityItem, Payout, PayoutPeriod, Rider, db, today
from .policy import audit, riders_query, role_required

bp = Blueprint("rider", __name__, url_prefix="/me")
bp.before_request(role_required("rider"))


# Never takes an id: everything hangs off the logged-in rider.
def _me() -> Rider:
    return db.session.scalar(riders_query(g.user))


def _my_vehicle(rider: Rider) -> Asset | None:
    # shortcut: one vehicle per rider, upgrade to a list if riders ever run two
    return db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id).order_by(Asset.identifier).limit(1))


def _todos(rider: Rider, documents: list[Document], vehicle: Asset | None, now) -> list[tuple[str, str | None, str | None]]:
    """What this rider should do next, most urgent first: (text, link, link text)."""
    todo = []

    def upload_link(t):
        return url_for("rider.upload", type=t.id) if t.rider_uploads else None

    current_by_type = {d.document_type_id: d for d in documents}
    refused = set()  # types already listed as turned down: don't list them again as missing
    for rejected in db.session.scalars(sa.select(Document).where(
        Document.rider_id == rider.id, Document.state == "revoked", Document.rejection_reason.is_not(None)
    ).order_by(Document.reviewed_at.desc())):
        cur = current_by_type.get(rejected.document_type_id)
        if cur and cur.file_uploaded_at and cur.file_uploaded_at > rejected.reviewed_at:
            continue  # already uploaded again
        if rejected.document_type_id in refused:
            continue  # only the latest refusal per document
        refused.add(rejected.document_type_id)
        todo.append((f"Your {rejected.document_type.name} upload was turned down: {rejected.rejection_reason}",
                     upload_link(rejected.document_type), "Upload again"))
    for doc in documents:
        name = doc.document_type.name
        if doc.card_ready_at:
            todo.append((f"Your {name} is now available. Collect it from your operator.", None, None))
        if (doc.expiry_date - now).days <= 30:
            when = "has expired" if doc.expiry_date < now else f"runs out on {doc.expiry_date.strftime('%d %b %Y')}"
            if doc.document_type.rider_uploads:
                todo.append((f"Your {name} {when}. Upload the new one when you have it.", upload_link(doc.document_type), "Upload"))
            else:
                todo.append((f"Your {name} {when}. Your operator renews it: check with them.", None, None))
    for t in rider.missing_types():
        if t.id in refused:
            continue
        if t.rider_uploads:
            todo.append((f"We don't have your {t.name} yet.", upload_link(t), "Upload"))
        else:
            todo.append((f"Your operator still needs your {t.name}.", None, None))
    if vehicle is None:
        todo.append(("Add your vehicle so its servicing can be tracked.", url_for("rider.vehicle"), "Add vehicle"))
    elif vehicle.next_service_due and vehicle.next_service_due <= now + timedelta(days=7):
        when = "was due on" if vehicle.next_service_due < now else "is due on"
        todo.append((f"Your {vehicle.type} {when} {vehicle.next_service_due.strftime('%d %b %Y')} for a service. Take it to your operator.", None, None))
    return todo


@bp.get("/")
def home():
    rider = _me()
    documents = db.session.scalars(
        sa.select(Document)
        .where(Document.rider_id == rider.id, Document.state == "current")
        .order_by(Document.expiry_date)
    ).all()
    vehicle = _my_vehicle(rider)
    now = today(rider.market)
    pay = _payslips(rider, 1)
    return render_template(
        "rider/home.html",
        rider=rider,
        documents=documents,
        pay=pay,
        todos=_todos(rider, documents, vehicle, now),
        vehicle=vehicle,
        today=now,
    )


def _payslips(rider: Rider, limit: int) -> list[Payout]:
    """Paid runs only: a calculated run can still change before the second Finance user approves it."""
    return db.session.scalars(sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id, PayoutPeriod.state == "paid")
                              .order_by(PayoutPeriod.start_date.desc()).limit(limit)).all()


@bp.route("/pay", methods=["GET", "POST"])
def pay():
    """Earnings so far this cycle with incentive progress, instant withdrawal, what they owe, and paid payslips."""
    rider = _me()
    day = today()
    so_far = earn.earnings_so_far(rider, day)
    available = earn.advance_available(rider, so_far)
    form = AdvanceForm()
    if form.validate_on_submit():
        amount = form.amount.data
        if amount <= 0 or amount > available:
            form.amount.errors.append(f"You can draw up to AED {available:,.2f} now." if available else "Nothing to draw yet this cycle.")
        else:
            db.session.add(LiabilityItem(market=rider.market, rider_id=rider.id, head_code="advance", consent_on_file=True,
                                         description=f"Earnings advance, {day:%d %b}", original_amount=amount, outstanding=amount,
                                         start_date=day))
            db.session.commit()
            audit("advance_drawn", g.user.id, f"rider={rider.id}")
            flash(f"AED {amount:,.2f} requested. Finance sends it to your bank; it comes off your next pay.")
            return redirect(url_for("rider.pay"))
    owed = db.session.scalars(sa.select(LiabilityItem).where(LiabilityItem.rider_id == rider.id,
                              LiabilityItem.status.in_(("active", "frozen"))).order_by(LiabilityItem.start_date)).all()
    return render_template("rider/pay.html", payslips=_payslips(rider, 8), owed=owed, so_far=so_far, available=available,
                           form=form), 422 if form.errors else 200


@bp.route("/help", methods=["GET", "POST"])
def help():
    """Raise a question about pay (it goes to Support's queue) or ask for leave (it goes to Ops)."""
    rider = _me()
    question, leave = GrievanceForm(prefix="q"), LeaveForm(prefix="leave")
    if request.method == "POST":
        if request.form.get("kind") == "question" and question.validate_on_submit():
            db.session.add(Grievance(rider_id=rider.id, category=question.category.data, subject=question.subject.data,
                                     message=question.message.data))
        elif request.form.get("kind") == "leave" and leave.validate_on_submit():
            db.session.add(LeaveRequest(rider_id=rider.id, start_date=leave.start_date.data, end_date=leave.end_date.data,
                                        notes=leave.notes.data or None))
        else:
            return render_template("rider/help.html", question=question, leave=leave, **_requests(rider)), 422
        db.session.commit()
        audit("rider_request", g.user.id, f"rider={rider.id} kind={request.form.get('kind')}")
        return redirect(url_for("rider.help"))
    return render_template("rider/help.html", question=question, leave=leave, **_requests(rider))


def _requests(rider: Rider) -> dict:
    return {"asked": db.session.scalars(sa.select(Grievance).where(Grievance.rider_id == rider.id).order_by(Grievance.created_at.desc()).limit(10)).all(),
            "leaves": db.session.scalars(sa.select(LeaveRequest).where(LeaveRequest.rider_id == rider.id).order_by(LeaveRequest.start_date.desc()).limit(5)).all()}


@bp.route("/vehicle", methods=["GET", "POST"])
def vehicle():
    rider = _me()
    asset = _my_vehicle(rider)
    form = VehicleForm()
    if not form.is_submitted() and asset:
        form.type.data = asset.type
        if match := PLATE_RE.match(asset.identifier):
            form.plate_code.data, form.plate_number.data = match.groups()
    if form.validate_on_submit():
        # A cycle without a plate still needs a unique fleet id: derive one from the rider.
        identifier = form.plate or f"CYCLE-{rider.id.hex[:8].upper()}"
        taken = db.session.scalar(
            sa.select(Asset.id).where(Asset.identifier == identifier, Asset.id != (asset.id if asset else None))
        )
        if taken:
            form.plate_number.errors.append("This number plate is already registered. Ask your operator.")
        else:
            new = asset is None
            if new:
                asset = Asset(market=rider.market, owner="unknown")
                db.session.add(asset)
            # Only these two fields come from the form: no mass assignment.
            asset.type, asset.identifier = form.type.data, identifier
            if new:
                db.session.flush()
                fleet.hand_over(asset, rider.id)  # the handover log starts now
            db.session.commit()
            audit("vehicle_saved", g.user.id, f"asset={asset.id}")
            return redirect(url_for("rider.home"))
    return render_template("rider/vehicle.html", form=form, is_new=asset is None)


def _my_file(rider: Rider, doc_id: uuid.UUID) -> Document:
    # Filtered by the rider's own id: another rider's document looks exactly like a missing one.
    doc = db.session.scalar(
        sa.select(Document).where(Document.id == doc_id, Document.rider_id == rider.id, Document.file_type.is_not(None))
    )
    return doc or abort(404)


@bp.route("/upload", methods=["GET", "POST"])
def upload():
    rider = _me()
    allowed = db.session.scalars(
        sa.select(DocumentType).where(DocumentType.market == rider.market, DocumentType.rider_uploads).order_by(DocumentType.name)
    ).all()
    form = UploadForm()
    form.document_type.choices = [SelectChoice(str(t.id), t.name) for t in allowed]
    if request.method == "GET":
        form.document_type.data = request.args.get("type")  # preselect from a to-do link; unknown ids select nothing
    valid = form.validate_on_submit()
    if valid and form.expiry_date.data < today(rider.market):
        form.expiry_date.errors.append("This one has already expired. Upload your new document once you have it.")
        valid = False
    if valid and (doc := accept_upload(form, rider, allowed, g.user.id)):
        audit("document_uploaded", g.user.id, f"document={doc.id}")
        return redirect(url_for("rider.home"))
    return render_template("upload.html", form=form, heading="Upload a document", back=url_for("rider.home"),
                           intro="After your medical test or a new licence, upload it here. Your operator checks it and you see the result on your page.")


@bp.get("/documents/<uuid:doc_id>/file")
def download(doc_id: uuid.UUID):
    doc = _my_file(_me(), doc_id)
    if doc.document_type.password_protected:
        return redirect(url_for("rider.unlock", doc_id=doc.id))
    audit("document_downloaded", g.user.id, f"document={doc.id}")
    return send(doc.file_data, doc.file_type, doc.file_name)


@bp.route("/documents/<uuid:doc_id>/unlock", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])  # it checks a password
def unlock(doc_id: uuid.UUID):
    rider = _me()
    doc = _my_file(rider, doc_id)
    if not doc.document_type.password_protected:
        return redirect(url_for("rider.download", doc_id=doc.id))
    form = UnlockForm()
    if rider.date_of_birth and form.validate_on_submit():
        if check_password(g.user, form.password.data):
            audit("document_downloaded", g.user.id, f"document={doc.id}")
            return send(lock_pdf(doc.file_data, birthday_password(rider.date_of_birth)), "application/pdf", doc.file_name)
        audit("unlock_failed", g.user.id, f"document={doc.id}")
        form.password.errors.append("That isn't your account password.")
    return render_template("rider/unlock.html", form=form, doc=doc, has_birthday=bool(rider.date_of_birth))
