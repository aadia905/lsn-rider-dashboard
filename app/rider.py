import uuid

import sqlalchemy as sa
from flask import Blueprint, abort, g, redirect, render_template, url_for
from wtforms.fields import SelectChoice

from . import limiter
from .auth import check_password
from .files import accept_upload, birthday_password, lock_pdf, send
from .forms import PLATE_RE, UnlockForm, UploadForm, VehicleForm
from .models import Asset, Document, DocumentType, Rider, db, today
from .policy import audit, riders_query, role_required

bp = Blueprint("rider", __name__, url_prefix="/me")
bp.before_request(role_required("rider"))


# Never takes an id: everything hangs off the logged-in rider.
def _me() -> Rider:
    return db.session.scalar(riders_query(g.user))


def _my_vehicle(rider: Rider) -> Asset | None:
    # shortcut: one vehicle per rider, upgrade to a list if riders ever run two
    return db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id).order_by(Asset.identifier).limit(1))


@bp.get("/")
def home():
    rider = _me()
    documents = db.session.scalars(
        sa.select(Document)
        .where(Document.rider_id == rider.id, Document.state == "current")
        .order_by(Document.expiry_date)
    ).all()
    return render_template(
        "rider/home.html",
        rider=rider,
        documents=documents,
        ready_cards=[d for d in documents if d.card_ready_at],
        vehicle=_my_vehicle(rider),
        today=today(rider.market),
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
    if form.validate_on_submit() and (doc := accept_upload(form, rider, allowed, g.user.id)):
        audit("document_uploaded", g.user.id, f"document={doc.id}")
        return redirect(url_for("rider.home"))
    return render_template("upload.html", form=form, heading="Upload a document", back=url_for("rider.home"),
                           intro="After your medical test or a new licence, upload it here. Your operator sees it straight away.")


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
