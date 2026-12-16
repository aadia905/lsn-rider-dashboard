"""Many scans at once: an operator uploads a batch, the app guesses whose and which document each one is,
and the operator confirms or corrects every row and files them together.

Staged scans are encrypted like every other file, seen only by the operator who uploaded them, and
removed once filed or discarded (or after STAGED_DAYS). Nothing is ever rendered inline: "Open" is a download.
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta

import sqlalchemy as sa
from werkzeug.datastructures import MultiDict

from .crypto import blind_index
from .files import MAX_UPLOAD_BYTES, read_upload, store
from . import documents
from .forms import DocumentDetailsForm
from .models import Document, DocumentType, Rider, StagedFile, User, db, utcnow

MAX_BATCH = 20  # files in one upload request
MAX_STAGED = 60  # waiting per operator: past this, file or discard some first
STAGED_DAYS = 7
BATCH_BYTES = MAX_BATCH * MAX_UPLOAD_BYTES + 1024 * 1024  # the request cap on the batch route only

# Words in a file name that point at a document type; the first name the rider's market has wins.
TYPE_WORDS = {
    "visa": ["Visa"], "residence": ["Visa"],
    "eid": ["Emirates ID"], "emirates": ["Emirates ID"], "emiratesid": ["Emirates ID"],
    "iqama": ["Iqama"],
    "contract": ["Labour contract", "Employment contract"], "labour": ["Labour contract"], "labor": ["Labour contract"],
    "employment": ["Labour contract", "Employment contract"],
    "licence": ["Driving licence"], "license": ["Driving licence"], "dl": ["Driving licence"], "driving": ["Driving licence"],
    "insurance": ["Insurance card"], "policy": ["Insurance card"],
    "medical": ["Medical test"], "fitness": ["Medical test"],
}


def words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def stem(filename: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]+$", "", filename)


def purge_old(user: User) -> None:
    """Staged scans nobody filed within STAGED_DAYS are dropped."""
    db.session.execute(sa.delete(StagedFile).where(StagedFile.uploaded_by == user.id,
                                                   StagedFile.uploaded_at < utcnow() - timedelta(days=STAGED_DAYS)))
    db.session.commit()


def staged_for(user: User) -> list[StagedFile]:
    return list(db.session.scalars(sa.select(StagedFile).where(StagedFile.uploaded_by == user.id)
                                   .order_by(StagedFile.uploaded_at, StagedFile.file_name)))


def stage(user: User, uploads, rider: Rider | None) -> tuple[int, list[str]]:
    """Check and keep each file of a batch. Returns how many were kept and one message per refused file."""
    waiting = db.session.scalar(sa.select(sa.func.count()).where(StagedFile.uploaded_by == user.id))
    kept, problems = 0, []
    uploads = [u for u in uploads if u and u.filename]
    if len(uploads) > MAX_BATCH:
        problems.append(f"Only the first {MAX_BATCH} files were taken; upload the rest in another batch.")
        uploads = uploads[:MAX_BATCH]
    for upload in uploads:
        name = (upload.filename or "scan").rsplit("/", 1)[-1].rsplit("\\", 1)[-1][:120]
        if waiting + kept >= MAX_STAGED:
            problems.append(f"{name}: {MAX_STAGED} scans are already waiting. File or discard some first.")
            continue
        result = read_upload(upload, pdf_only=False)  # a contract must be a PDF: checked when it is filed
        if isinstance(result, str):
            problems.append(f"{name}: {result}")
            continue
        data, mime = result
        db.session.add(StagedFile(uploaded_by=user.id, rider_id=rider.id if rider else None, file_data=data,
                                  file_type=mime, file_name=name, file_size=len(data)))
        kept += 1
    db.session.commit()
    return kept, problems


@dataclass
class Row:
    """One staged scan on the batch page: what is chosen (or guessed) and what went wrong."""

    staged: StagedFile
    rider: str = ""
    doc_type: str = ""
    other: str = ""
    number: str = ""
    issued: str = ""
    expires: str = ""
    attach_to: Document | None = None  # the current document this scan would complete, if its details are left empty
    guessed: list[str] = field(default_factory=list)  # what the app filled in from the file name
    errors: list[str] = field(default_factory=list)


def guess_rows(staged: list[StagedFile], riders: list[Rider], type_names: list[str]) -> list[Row]:
    """Pre-fill each row from the file name: a document number (exact), a rider's full name, a document word."""
    rows = [Row(s, rider=str(s.rider_id) if s.rider_id else "") for s in staged]
    by_id = {r.id: r for r in riders}
    # A document number in the file name finds the very document, so the rider and the type at once.
    candidates = {}
    for row in rows:
        base = stem(row.staged.file_name)
        for token in {base, *re.split(r"[_\s.]+", base)}:
            if len(token) >= 5:
                candidates.setdefault(blind_index(token), []).append(row)
    if candidates:
        found = db.session.scalars(sa.select(Document).where(
            Document.document_number_index.in_(candidates), Document.state == "current",
            Document.rider_id.in_(list(by_id)))).all()
        for doc in found:
            for row in candidates[doc.document_number_index]:
                if not row.rider or row.rider == str(doc.rider_id):
                    row.rider, row.doc_type = str(doc.rider_id), doc.document_type.name
                    row.guessed.append("document number")
    names = [(r, set(words(r.full_name))) for r in riders]
    for row in rows:
        text = set(words(stem(row.staged.file_name)))
        if not row.rider:
            matches = [r for r, parts in names if parts and parts <= text]
            if len(matches) == 1:
                row.rider = str(matches[0].id)
                row.guessed.append("rider name")
        if not row.doc_type:
            lowered = {n.casefold(): n for n in type_names}
            hit = next((n for n in type_names if set(words(n)) <= text), None)
            hit = hit or next((lowered[n.casefold()] for w in words(stem(row.staged.file_name))
                               for n in TYPE_WORDS.get(w, []) if n.casefold() in lowered), None)
            if hit:
                row.doc_type = hit
                row.guessed.append("document")
    return rows


def find_attach_targets(rows: list[Row], riders: list[Rider]) -> None:
    """For rows with a rider and a document picked: that rider's current document of the type, if it has no scan yet."""
    by_id = {str(r.id): r for r in riders}
    for row in rows:
        rider = by_id.get(row.rider)
        if rider is None or not row.doc_type:
            row.attach_to = None
            continue
        row.attach_to = db.session.scalar(
            sa.select(Document).join(DocumentType).where(
                Document.rider_id == rider.id, Document.state == "current", DocumentType.name == row.doc_type,
                Document.file_type.is_(None)))


def file_row(row: Row, rider: Rider, types: list[DocumentType], other: str, operator: User) -> Document | None:
    """File one staged scan: attach it to the rider's current document, or record a new one. None + row.errors on a problem."""
    has_details = any((row.number, row.issued, row.expires))
    doc_type = None
    if row.doc_type != other:
        doc_type = next((t for t in types if t.name == row.doc_type), None)
        if doc_type is None:
            row.errors.append(f"{rider.market} has no document called {row.doc_type}. Choose another.")
            return None
    elif not row.other:
        row.errors.append("Enter the name of the document.")
        return None
    else:
        doc_type = next((t for t in types if t.name.casefold() == row.other.casefold()), None)  # "visa" is Visa
    if doc_type is not None and doc_type.password_protected and row.staged.file_type != "application/pdf":
        row.errors.append(f"{doc_type.name} must be a PDF.")
        return None

    if not has_details:
        current = doc_type and db.session.scalar(sa.select(Document).where(
            Document.rider_id == rider.id, Document.document_type_id == doc_type.id, Document.state == "current"))
        if not current:
            row.errors.append(f"{rider.full_name} has no {doc_type.name if doc_type else row.other} on file yet. "
                              "Enter its number and dates.")
            return None
        if current.file_type:
            row.errors.append(f"{rider.full_name}'s {doc_type.name} already has a scan. "
                              "To record a renewal, enter the new number and dates.")
            return None
        current.file_data, current.file_type, current.file_name = row.staged.file_data, row.staged.file_type, row.staged.file_name
        current.file_uploaded_at = current.verified_at = utcnow()
        current.file_uploaded_by = current.verified_by = operator.id
        db.session.delete(row.staged)
        db.session.commit()
        return current

    name = doc_type.name if doc_type else row.other
    spec = documents.spec_for(rider.market, name)
    if needed := [e.label.lower() for e in spec.extras if e.required]:
        row.errors.append(f"A new {name} also needs the {' and '.join(needed)}: add it from {rider.full_name}'s page. "
                          "Or leave the number and dates empty to add this scan to the one on file.")
        return None
    form = documents.form_class(DocumentDetailsForm, spec)(
        formdata=MultiDict({"document_number": row.number, "issue_date": row.issued, "expiry_date": row.expires}),
        meta={"csrf": False})
    if not form.validate() or not documents.check(form, spec, rider, name):  # number format, as on the single upload
        row.errors.extend(e for f in (form.document_number, form.issue_date, form.expiry_date) for e in f.errors)
        return None
    if doc_type is None:  # a new "Other" type, created only now that the row is valid
        doc_type = DocumentType(market=rider.market, name=row.other[:80], required=False)
        db.session.add(doc_type)
        db.session.flush()
    data, mime, name = row.staged.file_data, row.staged.file_type, row.staged.file_name
    db.session.delete(row.staged)
    doc = store(rider, doc_type, form.document_number.data, form.issue_date.data, form.expiry_date.data,
                data, mime, name, operator.id)  # commits; the old current one becomes history
    doc.verified_at, doc.verified_by = utcnow(), operator.id  # an operator's own entry needs no second check
    db.session.commit()
    return doc


def size_text(size: int) -> str:
    return f"{size / 1024 / 1024:.1f} MB" if size >= 1024 * 1024 else f"{max(1, round(size / 1024))} KB"

