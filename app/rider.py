import uuid
from datetime import timedelta
from decimal import Decimal

import sqlalchemy as sa
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from wtforms.fields import SelectChoice

from . import documents, ledger, limiter, settings
from .auth import check_password
from .files import accept_upload, birthday_password, lock_pdf, send
from . import plates
from .forms import AdvanceForm, GrievanceForm, LeaveForm, NoteForm, UnlockForm, UploadForm, VehicleForm
from .models import (CURRENCY, GRIEVANCE_CATEGORIES, Advance, Asset, Document, DocumentType, Grievance, Leave, Payout, PayoutPeriod, Rider, TrafficFine,
                     assign_vehicle, db, today)
from .payouts import money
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
    ).order_by(Document.verified_at.desc())):
        cur = current_by_type.get(rejected.document_type_id)
        if cur and cur.file_uploaded_at and cur.file_uploaded_at > rejected.verified_at:
            continue  # already uploaded again
        if rejected.document_type_id in refused:
            continue  # only the latest refusal per document
        refused.add(rejected.document_type_id)
        todo.append((f"Your {rejected.document_type.name} upload was turned down: {rejected.rejection_reason}",
                     upload_link(rejected.document_type), "Upload again"))
    waiting = {d.document_type_id for d in db.session.scalars(sa.select(Document).where(Document.rider_id == rider.id, Document.state == "pending"))}
    for doc in documents:
        name = doc.document_type.name
        if doc.document_type_id in waiting:
            todo.append((f"Your new {name} is waiting for your operator to check it.", None, None))
            continue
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
    slips = db.session.scalars(
        sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id).order_by(PayoutPeriod.start_date.desc()).limit(12)
    ).all()
    return render_template(
        "rider/home.html",
        rider=rider,
        documents=documents,
        pay=[p for p in slips if p.fixed],  # closed cycles and settled exits: open ones can still change
        live=[p for p in slips if not p.fixed],  # the running estimate, as of the last payroll run
        todos=_todos(rider, documents, vehicle, now),
        vehicle=vehicle,
        today=now,
        owed=ledger.balances(rider),
        outstanding=ledger.outstanding(rider),
        fines=db.session.scalars(sa.select(TrafficFine).where(TrafficFine.rider_id == rider.id, TrafficFine.status.in_(("charged", "disputed")))
                                 .order_by(TrafficFine.offence_at.desc()).limit(10)).all(),
        leave=db.session.scalars(sa.select(Leave).where(Leave.rider_id == rider.id, Leave.end_date >= now).order_by(Leave.start_date)).all(),
        advance_limit=_advance_limit(rider),
    )


def _open_payouts(rider: Rider) -> list[Payout]:
    return [p for p in db.session.scalars(sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id, PayoutPeriod.closed_at.is_(None),
                                                                                     Payout.locked_at.is_(None))).all()]


def _advance_limit(rider: Rider) -> Decimal:
    """A share (Settings) of what the open cycles have earned so far, less advances already taken in them.
    shortcut: earnings are as of the last payroll run; run payroll daily (or on each import) for a fresher figure."""
    if rider.status != "active" or rider.blocked_at:
        return Decimal(0)
    slips = _open_payouts(rider)
    if not slips:
        return Decimal(0)
    start = min(p.period.start_date for p in slips)
    earned = sum((p.gross for p in slips), Decimal(0))
    taken = db.session.scalar(sa.select(sa.func.coalesce(sa.func.sum(Advance.amount), 0)).where(Advance.rider_id == rider.id,
                                                                                               Advance.taken_on >= start)) or 0
    return max(money(earned * settings.number(rider.market, "advance_percent") / 100 - Decimal(taken)), Decimal(0))


@bp.get("/payslips/<uuid:payout_id>")
def payslip(payout_id: uuid.UUID):
    rider = _me()
    payout = db.session.scalar(sa.select(Payout).where(Payout.id == payout_id, Payout.rider_id == rider.id)) or abort(404)
    if not payout.fixed:
        abort(404)  # an open cycle can still change
    audit("payslip_viewed", g.user.id, f"payout={payout.id}")
    return render_template("payslip.html", payout=payout, rider=rider, period=payout.period, loans=ledger.loan_outstanding(rider),
                           outstanding=ledger.outstanding(rider), operator=False)


@bp.route("/advance", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def advance():
    """Instant withdrawal of part of what's earned so far; it comes off the next payout."""
    rider = _me()
    limit = _advance_limit(rider)
    form = AdvanceForm()
    if form.validate_on_submit():
        if form.amount.data > limit:
            form.amount.errors.append(f"You can take up to {CURRENCY[rider.market]} {limit:,.2f} now.")
        else:
            row = Advance(rider_id=rider.id, taken_on=today(rider.market), amount=form.amount.data)
            db.session.add(row)
            db.session.commit()
            audit("advance_taken", g.user.id, f"advance={row.id}")
            flash(f"Advance of {CURRENCY[rider.market]} {row.amount:,.2f} requested. It comes off your next payout.")
            return redirect(url_for("rider.home"))
    return render_template("rider/form.html", form=form, heading="Take an advance", submit="Request advance",
                           intro=f"You can take up to {CURRENCY[rider.market]} {limit:,.2f} of what you've earned so far this cycle. It comes off your next payout.")


@bp.route("/leave", methods=["GET", "POST"])
def leave():
    rider = _me()
    form = LeaveForm()
    if form.validate_on_submit():
        if form.end_date.data < form.start_date.data:
            form.end_date.errors.append("The last day can't be before the first.")
        elif form.start_date.data < today(rider.market):
            form.start_date.errors.append("Ask for leave from today on.")
        else:
            row = Leave(rider_id=rider.id, start_date=form.start_date.data, end_date=form.end_date.data, reason=form.reason.data or None)
            db.session.add(row)
            db.session.commit()
            audit("leave_requested", g.user.id, f"leave={row.id}")
            flash("Leave requested. You'll see here when your operator answers.")
            return redirect(url_for("rider.home"))
    return render_template("rider/form.html", form=form, heading="Ask for leave", submit="Ask for leave",
                           intro="Your operator approves it as paid or unpaid. You're off the roster for those days.")


@bp.route("/help", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def help():
    rider = _me()
    form = GrievanceForm()
    if form.validate_on_submit():
        row = Grievance(rider_id=rider.id, category=form.category.data, subject=form.subject.data, body=form.body.data)
        db.session.add(row)
        db.session.commit()
        audit("grievance_raised", g.user.id, f"grievance={row.id}")
        flash("Sent. Your operator's reply appears here.")
        return redirect(url_for("rider.help"))
    rows = db.session.scalars(sa.select(Grievance).where(Grievance.rider_id == rider.id).order_by(Grievance.created_at.desc()).limit(20)).all()
    return render_template("rider/help.html", form=form, rows=rows, categories=GRIEVANCE_CATEGORIES)


@bp.route("/fines/<uuid:fine_id>/dispute", methods=["GET", "POST"])
def dispute(fine_id: uuid.UUID):
    rider = _me()
    fine = db.session.scalar(sa.select(TrafficFine).where(TrafficFine.id == fine_id, TrafficFine.rider_id == rider.id,
                                                          TrafficFine.status == "charged")) or abort(404)
    form = NoteForm()
    form.note.label.text = "Why it wasn't you"
    if form.validate_on_submit():
        fine.status, fine.dispute_note = "disputed", f"Rider: {form.note.data}"
        db.session.commit()
        audit("fine_disputed", g.user.id, f"fine={fine.id}")
        flash("Dispute sent. The fine isn't deducted while your operator looks at it.")
        return redirect(url_for("rider.home"))
    return render_template("rider/form.html", form=form, heading=f"Dispute fine {fine.fine_number}", submit="Send dispute",
                           intro=f"{fine.offence_at:%d %b %Y %H:%M}, plate {fine.plate}, {fine.amount:,.2f}. Our records say you had the vehicle then.")


@bp.route("/vehicle", methods=["GET", "POST"])
def vehicle():
    rider = _me()
    asset = _my_vehicle(rider)
    if asset is not None and asset.owner in ("lsn", "partner"):  # a company vehicle: its plate and type are the operator's records
        flash("This vehicle belongs to the company. Ask your operator if its details are wrong.")
        return redirect(url_for("rider.home"))
    form = VehicleForm()
    form.plate_markets = [rider.market]
    if not form.is_submitted() and asset:
        form.type.data = asset.type
        if parts := plates.split(asset.identifier):
            form.plate_code.data, form.plate_number.data = parts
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
                asset = Asset(market=rider.market, owner="unknown")
                db.session.add(asset)
                assign_vehicle(asset, rider.id)
            # Only these two fields come from the form: no mass assignment.
            before = f"{asset.type} {asset.identifier}" if asset.identifier else ""
            asset.type, asset.identifier = form.type.data, identifier
            db.session.commit()
            audit("vehicle_saved", g.user.id, f"asset={asset.id} from={before or 'new'} to={asset.type} {identifier}")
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
    allowed = [t for t in documents.ensure_types(rider.market) if t.rider_uploads]
    page = {"heading": "Upload a document", "back": url_for("rider.home"),
            "intro": "Got a new licence? Upload it here. Your operator checks it and you see the result on your page."}
    picked = request.form.get("document_type") or request.args.get("type")  # preselected from a to-do link
    doc_type = next((t for t in allowed if str(t.id) == picked), allowed[0] if len(allowed) == 1 else None)
    if doc_type is None:
        return render_template("upload.html", form=None, chooser=[(str(t.id), t.name) for t in allowed], **page)
    form, spec = documents.typed_form(UploadForm, rider, doc_type, str(doc_type.id))
    form.document_type.choices = [SelectChoice(str(t.id), t.name) for t in allowed]
    valid = form.validate_on_submit()
    if valid and form.expiry_date.data < today(rider.market):
        form.expiry_date.errors.append("This one has already expired. Upload your new document once you have it.")
        valid = False
    if (valid and documents.check(form, spec, rider, doc_type.name)
            and (doc := accept_upload(form, rider, allowed, g.user.id, documents.details_from(form, spec), by_rider=True))):
        audit("document_uploaded", g.user.id, f"document={doc.id}")
        return redirect(url_for("rider.home"))
    return render_template("upload.html", form=form, picked=doc_type.name, **page)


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
