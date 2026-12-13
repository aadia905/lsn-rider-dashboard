import uuid
from datetime import timedelta

import sqlalchemy as sa
from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from wtforms.fields import SelectChoice

from . import limiter
from .auth import check_password
from .files import accept_upload, birthday_password, lock_pdf, send
from .forms import PLATE_RE, UnlockForm, UploadForm, VehicleForm
from .models import Asset, Document, DocumentType, Payout, PayoutPeriod, Rider, db, today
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
    pay = db.session.scalars(  # closed months only: open ones can still change (open question 1)
        sa.select(Payout).join(PayoutPeriod)
        .where(Payout.rider_id == rider.id, PayoutPeriod.closed_at.is_not(None))
        .order_by(PayoutPeriod.start_date.desc()).limit(6)
    ).all()
    return render_template(
        "rider/home.html",
        rider=rider,
        documents=documents,
        pay=pay,
        todos=_todos(rider, documents, vehicle, now),
        vehicle=vehicle,
        today=now,
    )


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
            if asset is None:
                asset = Asset(market=rider.market, rider_id=rider.id, owner="unknown")
                db.session.add(asset)
            # Only these two fields come from the form: no mass assignment.
            asset.type, asset.identifier = form.type.data, identifier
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
