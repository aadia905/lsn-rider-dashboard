"""Uploads are checked by their bytes and stored encrypted; operators reach only their own markets' files."""

import io
from datetime import date

import sqlalchemy as sa

from app.files import fake_pdf
from app.models import Document, DocumentType, db

from .conftest import login, make_rider, make_user

PDF = fake_pdf("TEST FILE")


def doc_type(name, **flags):
    t = DocumentType(market="UAE", name=name, **flags)
    db.session.add(t)
    db.session.commit()
    return t


def form(type_id, data=PDF, filename="scan.pdf", **extra):
    fields = {"document_type": str(type_id), "document_number": "TEST-MED-1", "issue_date": "2026-12-01",
              "expiry_date": "2027-12-01", "file": (io.BytesIO(data), filename)}
    fields.update(extra)
    return fields


def current(rider, t):
    return db.session.scalar(sa.select(Document).where(
        Document.rider_id == rider.id, Document.document_type_id == t.id, Document.state == "current"))


def operator(client, markets=("UAE",)):
    make_user("op@example.com", markets=markets)
    login(client, "op@example.com")


def upload(client, rider, data):
    return client.post(f"/operator/riders/{rider.id}/upload", data=data, content_type="multipart/form-data")


def test_a_new_upload_supersedes_the_old_one_and_is_stored_encrypted(client):
    medical = doc_type("Medical test")
    rider = make_rider()
    old = Document(rider=rider, document_type=medical, document_number="TEST-OLD", issue_date=date(2025, 1, 1), expiry_date=date(2026, 1, 1))
    db.session.add(old)
    db.session.commit()
    operator(client)

    assert upload(client, rider, form(medical.id, filename="../../etc/passwd.pdf")).status_code == 302
    new = current(rider, medical)
    assert new.id != old.id and db.session.get(Document, old.id).state == "superseded"
    assert new.file_type == "application/pdf" and new.file_name == "etc_passwd.pdf"  # name cleaned

    # Stored encrypted: the raw column is not the PDF.
    raw = db.session.execute(sa.text("select file_data from document where id = :id"), {"id": new.id.hex}).scalar()
    assert not raw.startswith(b"%PDF") and PDF not in raw

    response = client.get(f"/operator/documents/{new.id}/file")
    assert response.data == PDF and "attachment" in response.headers["Content-Disposition"]
    assert response.headers["Cache-Control"] == "no-store"


def test_upload_refuses_wrong_type_fake_extension_and_bad_dates(client):
    medical = doc_type("Medical test")
    rider = make_rider()
    operator(client)
    bad = [
        form(medical.id, data=b"<html><script>alert(1)</script>", filename="scan.pdf"),  # claims PDF, isn't
        form(medical.id, data=b"MZ\x90\x00 an exe", filename="scan.png"),
        form(medical.id, expiry_date="2026-01-01"),  # expires before issued
    ]
    for data in bad:
        assert upload(client, rider, data).status_code == 200
    assert db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_over_size_upload_is_refused(client):
    medical = doc_type("Medical test")
    rider = make_rider()
    operator(client)
    big = PDF + b"0" * (5 * 1024 * 1024)
    assert upload(client, rider, form(medical.id, data=big)).status_code == 200
    assert db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_an_operator_cannot_download_another_markets_file(client):
    medical = doc_type("Medical test")
    other = make_rider("Other", market="KSA")
    other_doc = Document(rider=other, document_type=medical, document_number="TEST-X", issue_date=date(2026, 1, 1),
                         expiry_date=date(2027, 1, 1), file_data=PDF, file_type="application/pdf", file_name="x.pdf")
    db.session.add(other_doc)
    db.session.commit()
    operator(client)
    assert client.get(f"/operator/documents/{other_doc.id}/file").status_code == 404


def test_operator_uploads_a_contract_sets_a_birthday_and_stays_in_market(app, client):
    contract = doc_type("Employment contract")
    rider, ksa = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com", markets=("UAE",))
    login(client, "op@example.com")

    assert client.post(f"/operator/riders/{rider.id}/upload", data=form(contract.id),
                       content_type="multipart/form-data").status_code == 302
    doc = current(rider, contract)
    assert client.get(f"/operator/documents/{doc.id}/file").data == PDF

    client.post(f"/operator/riders/{rider.id}/edit", data={"full_name": "Uae Rider", "market": "UAE", "nationality": "Testland",
                                                            "status": "active", "date_of_birth": "1990-02-01"})
    db.session.refresh(rider)
    assert rider.date_of_birth == "1990-02-01"
    raw = db.session.execute(sa.text("select date_of_birth from rider where id = :id"), {"id": rider.id.hex}).scalar()
    assert "1990" not in raw  # encrypted at rest

    assert client.post(f"/operator/riders/{ksa.id}/upload", data=form(contract.id),
                       content_type="multipart/form-data").status_code == 404
    assert client.post(f"/operator/riders/{ksa.id}/edit", data={"full_name": "X", "market": "UAE", "nationality": "X",
                                                                 "status": "active"}).status_code == 404


def test_fresh_install_offers_the_default_documents_and_other(client):
    rider = make_rider()
    make_user("op@example.com")
    login(client, "op@example.com")
    page = client.get(f"/operator/riders/{rider.id}/upload").get_data(as_text=True)
    for name in ("Emirates ID", "Employment contract", "Visa", "Other"):
        assert f">{name}</option>" in page
    contract = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Employment contract"))
    assert contract.required


def test_other_adds_a_named_document_that_no_one_else_is_missing(client):
    rider, other_rider = make_rider(), make_rider("Other Rider")
    make_user("op@example.com")
    login(client, "op@example.com")
    url = f"/operator/riders/{rider.id}/upload"
    no_name = client.post(url, data=form("other"), content_type="multipart/form-data").get_data(as_text=True)
    assert "Enter the name of the document." in no_name and '<option selected value="other">' in no_name

    bad_file = client.post(url, data=form("other", data=b"not a file", filename="x.pdf", other_name="Work permit"),
                           content_type="multipart/form-data").get_data(as_text=True)
    assert '<option selected value="other">' in bad_file and 'value="Work permit"' in bad_file
    assert db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Work permit")) is None  # rolled back

    assert client.post(url, data=form("other", other_name="Work permit"), content_type="multipart/form-data").status_code == 302
    permit = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Work permit"))
    assert current(rider, permit) is not None and not permit.required
    assert "Work permit" not in [t.name for t in other_rider.missing_types()]

    client.post(url, data=form("other", other_name="work PERMIT", document_number="TEST-2"), content_type="multipart/form-data")
    assert db.session.scalar(sa.select(sa.func.count()).where(DocumentType.name.ilike("work permit"))) == 1  # reused
