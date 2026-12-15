"""Uploaded document files: check, store encrypted, hand back.

The file type is read from the file's first bytes, never from its name or the browser's
claim. Downloads are always attachments, so nothing uploaded is ever rendered as a page.
"""

import io
import re
import secrets
import uuid
from datetime import date

import sqlalchemy as sa
from flask import send_file
from pypdf import PdfReader, PdfWriter
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from .models import Document, DocumentType, Rider, db, utcnow

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
SIGNATURES = {b"%PDF-": "application/pdf", b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}
EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


def sniff(data: bytes) -> str | None:
    return next((mime for magic, mime in SIGNATURES.items() if data.startswith(magic)), None)


def read_upload(upload: FileStorage, pdf_only: bool) -> tuple[bytes, str] | str:
    """The file's bytes and type, or an error message for the form."""
    data = upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return "The file is over 5 MB."
    mime = sniff(data)
    if mime is None and data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc"):
        return "iPhone photos (HEIC) don't work here. Take a screenshot of the photo and upload that, or upload a PDF."
    if mime is None:
        return "Upload a PDF, PNG or JPG."
    if pdf_only and mime != "application/pdf":
        return "This document must be a PDF."
    return data, mime


def store(rider: Rider, doc_type: DocumentType, number: str, issued: date | None, expires: date,
          data: bytes | None, mime: str | None, filename: str | None, uploaded_by: uuid.UUID, details: dict | None = None,
          commit: bool = True, by_rider: bool = False) -> Document:
    """A new upload is a renewal: it becomes the current document and the old one is kept as history.
    A rider's upload never displaces a document an operator has verified: it waits as "pending" until an operator approves it,
    and the verified one stays current (and keeps driving expiry alerts)."""
    rows = db.session.scalars(sa.select(Document).where(
        Document.rider_id == rider.id, Document.document_type_id == doc_type.id, Document.state.in_(("current", "pending")))).all()
    hold = by_rider and any(d.state == "current" and d.verified_at for d in rows)
    for old in rows:
        if old.state == "pending" or not hold:
            old.state = "superseded"
    db.session.flush()  # the one-current index must see the old row superseded first
    doc = Document(rider=rider, document_type=doc_type, document_number=number, issue_date=issued, expiry_date=expires,
                   state="pending" if hold else "current")
    doc.details = details or {}
    if data is not None:
        stem = re.sub(r"\.[A-Za-z0-9]+$", "", secure_filename(filename or ""))[:80] or "document"
        doc.file_data, doc.file_type, doc.file_name = data, mime, f"{stem}.{EXTENSIONS[mime]}"
        doc.file_uploaded_at, doc.file_uploaded_by = utcnow(), uploaded_by
    db.session.add(doc)
    if commit:
        db.session.commit()
    return doc


def lock_pdf(data: bytes, password: str) -> bytes:
    """The same PDF, AES-256 encrypted; opening it needs `password`."""
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    writer.encrypt(user_password=password, owner_password=secrets.token_urlsafe(24), algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def birthday_password(date_of_birth: str) -> str:
    """ISO YYYY-MM-DD to DDMMYYYY."""
    born = date.fromisoformat(date_of_birth)
    return born.strftime("%d%m%Y")


def send(data: bytes, mime: str, name: str):
    response = send_file(io.BytesIO(data), mimetype=mime, as_attachment=True, download_name=name)
    response.headers["Cache-Control"] = "no-store"  # no copy left in shared or browser caches
    return response


def fake_pdf(text: str) -> bytes:
    """A one-page PDF with a line of text, for seed data. Hand-built so seeding needs nothing else."""
    safe = text.replace("\\", "").replace("(", "").replace(")", "")
    stream = f"BT /F1 20 Tf 72 720 Td ({safe}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


def accept_upload(form, rider: Rider, allowed: list[DocumentType], uploaded_by: uuid.UUID, details: dict | None = None,
                  by_rider: bool = False) -> Document | None:
    """Store a validated UploadForm; on a problem, put the message on the form and return None."""
    doc_type = next((t for t in allowed if str(t.id) == form.document_type.data), None)
    if doc_type is None:
        form.document_type.errors.append("Choose a document.")
        return None
    data = mime = filename = None
    if form.file.data:  # optional only on the operator's form, where FileRequired is absent
        result = read_upload(form.file.data, pdf_only=doc_type.password_protected)
        if isinstance(result, str):
            form.file.errors.append(result)
            return None
        (data, mime), filename = result, form.file.data.filename
    return store(rider, doc_type, form.document_number.data, form.issue_date.data, form.expiry_date.data,
                 data, mime, filename, uploaded_by, details, by_rider=by_rider)
