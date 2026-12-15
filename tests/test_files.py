"""Uploads are checked and encrypted; riders reach only their own files; contracts download locked."""

import io
from datetime import date

import sqlalchemy as sa
from pypdf import PdfReader

from app.files import fake_pdf
from app.models import Document, DocumentType, db

from .conftest import PASSWORD, login, make_rider, make_user

PDF = fake_pdf("TEST FILE")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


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


def test_rider_uploads_medical_test_which_supersedes_the_old_one(client):
    medical = doc_type("Medical test", rider_uploads=True)
    rider = make_rider()
    old = Document(rider=rider, document_type=medical, document_number="TEST-OLD", issue_date=date(2025, 1, 1), expiry_date=date(2026, 1, 1))
    db.session.add(old)
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")

    assert client.post("/me/upload", data=form(medical.id, filename="../../etc/passwd.pdf"),
                       content_type="multipart/form-data").status_code == 302
    new = current(rider, medical)
    assert new.id != old.id and db.session.get(Document, old.id).state == "superseded"
    assert new.file_type == "application/pdf" and new.file_name == "etc_passwd.pdf"  # name cleaned

    # Stored encrypted: the raw column is not the PDF.
    raw = db.session.execute(sa.text("select file_data from document where id = :id"), {"id": new.id.hex}).scalar()
    assert not raw.startswith(b"%PDF") and PDF not in raw

    response = client.get(f"/me/documents/{new.id}/file")
    assert response.data == PDF and "attachment" in response.headers["Content-Disposition"]
    assert response.headers["Cache-Control"] == "no-store"


def test_upload_refuses_wrong_type_fake_extension_and_operator_only_types(client):
    medical = doc_type("Medical test", rider_uploads=True)
    contract = doc_type("Employment contract", password_protected=True)
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    bad = [
        form(medical.id, data=b"<html><script>alert(1)</script>", filename="scan.pdf"),  # claims PDF, isn't
        form(medical.id, data=b"MZ\x90\x00 an exe", filename="scan.png"),
        form(contract.id),  # riders can't upload contracts
        form(medical.id, expiry_date="2026-01-01"),  # expires before issued
    ]
    for data in bad:
        assert client.post("/me/upload", data=data, content_type="multipart/form-data").status_code == 200
    assert db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_over_size_upload_is_refused(app, client):
    medical = doc_type("Medical test", rider_uploads=True)
    make_user("rider@example.com", rider=make_rider())
    login(client, "rider@example.com")
    big = PDF + b"0" * (5 * 1024 * 1024)
    assert client.post("/me/upload", data=form(medical.id, data=big), content_type="multipart/form-data").status_code == 200
    assert db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_rider_cannot_download_another_riders_file(app, client):
    medical = doc_type("Medical test", rider_uploads=True)
    me, other = make_rider("Me"), make_rider("Other")
    make_user("me@example.com", rider=me)
    other_doc = Document(rider=other, document_type=medical, document_number="TEST-X", issue_date=date(2026, 1, 1),
                         expiry_date=date(2027, 1, 1), file_data=PDF, file_type="application/pdf", file_name="x.pdf")
    db.session.add(other_doc)
    db.session.commit()
    login(client, "me@example.com")
    assert client.get(f"/me/documents/{other_doc.id}/file").status_code == 404
    assert client.get(f"/me/documents/{other_doc.id}/unlock").status_code == 404
    assert client.get(f"/operator/documents/{other_doc.id}/file").status_code == 403


def contract_for(rider, dob="1994-03-05"):
    contract = doc_type("Employment contract", password_protected=True)
    rider.date_of_birth = dob
    doc = Document(rider=rider, document_type=contract, document_number="TEST-EMP-1", issue_date=date(2026, 1, 1),
                   expiry_date=date(2028, 1, 1), file_data=PDF, file_type="application/pdf", file_name="contract.pdf")
    db.session.add(doc)
    db.session.commit()
    return doc


def test_contract_needs_account_password_and_opens_with_birthday(client):
    rider = make_rider()
    doc = contract_for(rider)
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")

    assert client.get(f"/me/documents/{doc.id}/file").headers["Location"].endswith(f"/me/documents/{doc.id}/unlock")
    wrong = client.post(f"/me/documents/{doc.id}/unlock", data={"password": "not my password"})
    assert wrong.status_code == 200 and wrong.data != PDF

    locked = client.post(f"/me/documents/{doc.id}/unlock", data={"password": PASSWORD})
    assert locked.mimetype == "application/pdf"
    reader = PdfReader(io.BytesIO(locked.data))
    assert reader.is_encrypted
    assert reader.decrypt("00000000").name == "NOT_DECRYPTED"
    assert reader.decrypt("05031994").name != "NOT_DECRYPTED"  # DDMMYYYY
    assert "TEST FILE" in reader.pages[0].extract_text()


def test_contract_without_birthday_on_file_is_not_handed_out(client):
    rider = make_rider()
    doc = contract_for(rider, dob=None)
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    page = client.post(f"/me/documents/{doc.id}/unlock", data={"password": PASSWORD})
    assert page.mimetype == "text/html" and "date of birth" in page.get_data(as_text=True)


def test_operator_uploads_contract_sets_birthday_and_downloads_within_market(app, client):
    contract = doc_type("Employment contract", password_protected=True)
    rider, ksa = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")

    assert client.post(f"/operator/riders/{rider.id}/upload", data=form(contract.id, data=PNG, filename="c.png"),
                       content_type="multipart/form-data").status_code == 200  # contracts must be PDF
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


def test_fresh_install_offers_each_markets_tracked_documents_and_other(client):
    rider, ksa = make_rider(), make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com", role="operator", markets=("UAE", "KSA"))
    login(client, "op@example.com")
    page = client.get(f"/operator/riders/{rider.id}/upload").get_data(as_text=True)
    for name in ("Emirates ID", "Driving licence", "Insurance card", "Other"):
        assert f">{name}</option>" in page
    assert ">Employment contract</option>" not in page and ">Iqama</option>" not in page
    assert ">Iqama</option>" in client.get(f"/operator/riders/{ksa.id}/upload").get_data(as_text=True)
    licence = db.session.scalar(sa.select(DocumentType).where(DocumentType.market == "UAE", DocumentType.name == "Driving licence"))
    assert licence.for_mode == "biker" and licence.rider_uploads and licence.required


def test_other_adds_a_named_document_that_no_one_else_is_missing(client):
    rider, other_rider = make_rider(), make_rider("Other Rider")
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    url = f"/operator/riders/{rider.id}/upload"
    no_name = client.post(url, data=form("other"), content_type="multipart/form-data").get_data(as_text=True)
    assert "Enter the name of the document." in no_name and 'name="document_type" value="other"' in no_name

    bad_file = client.post(url, data=form("other", data=b"not a file", filename="x.pdf", other_name="Work permit"),
                           content_type="multipart/form-data").get_data(as_text=True)
    assert 'name="document_type" value="other"' in bad_file and 'value="Work permit"' in bad_file
    assert db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Work permit")) is None  # rolled back

    assert client.post(url, data=form("other", other_name="Work permit"), content_type="multipart/form-data").status_code == 302
    permit = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Work permit"))
    assert current(rider, permit) is not None and not permit.required
    assert "Work permit" not in [t.name for t in other_rider.missing_types()]

    client.post(url, data=form("other", other_name="work PERMIT", document_number="TEST-2"), content_type="multipart/form-data")
    assert db.session.scalar(sa.select(sa.func.count()).where(DocumentType.name.ilike("work permit"))) == 1  # reused


def test_startup_gives_a_fresh_install_each_markets_tracked_documents(app):
    from app import documents
    app.test_cli_runner().invoke(args=["ensure-super-operator"])
    for market in ("UAE", "KSA"):
        names = set(db.session.scalars(sa.select(DocumentType.name).where(DocumentType.market == market)))
        assert names == set(documents.tracked(market))


def test_a_rider_on_a_fresh_install_can_upload_a_licence(client):
    make_user("rider@example.com", rider=make_rider())
    login(client, "rider@example.com")
    assert "Driving licence" in client.get("/me/upload").get_data(as_text=True)
