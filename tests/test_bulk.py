"""Many scans at once: staged privately and encrypted, guessed from file names, filed row by row."""

import io
from datetime import date, timedelta

import sqlalchemy as sa

from app.files import fake_pdf
from app.models import Document, DocumentType, StagedFile, db, today, utcnow

from .conftest import login, make_rider, make_user

PDF = fake_pdf("TEST FILE")
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def types():
    made = {n: DocumentType(market="UAE", name=n, password_protected=n == "Labour contract")
            for n in ("Visa", "Emirates ID", "Labour contract", "Driving licence")}
    db.session.add_all(made.values())
    db.session.commit()
    return made


def operator(client, email="op@example.com", markets=("UAE",)):
    make_user(email, role="operator", markets=markets)
    login(client, email)


def stage(client, *files, rider=""):
    return client.post("/operator/bulk-upload", content_type="multipart/form-data",
                       data={"files": [(io.BytesIO(data), name) for name, data in files], "rider": rider})


def staged():
    return db.session.scalars(sa.select(StagedFile).order_by(StagedFile.file_name)).all()


def test_batch_is_checked_encrypted_and_guessed_from_names(client):
    t = types()
    arjun, other = make_rider("Arjun Testwala"), make_rider("Bilal Sampleton")
    db.session.add(Document(rider=other, document_type=t["Emirates ID"], document_number="784-1990-1234567-1",
                            issue_date=date(2025, 1, 1), expiry_date=date(2027, 1, 1)))
    db.session.commit()
    operator(client)

    response = stage(client, ("arjun_testwala_visa.pdf", PDF), ("784-1990-1234567-1.png", PNG),
                     ("notes.txt", b"hello"), ("photo.heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 20))
    assert response.status_code == 302
    assert [s.file_name for s in staged()] == ["784-1990-1234567-1.png", "arjun_testwala_visa.pdf"]
    raw = db.session.execute(sa.text("select file_data from staged_file")).scalars().all()
    assert all(b"TEST FILE" not in r for r in raw)  # encrypted at rest

    page = client.get("/operator/bulk-upload").get_data(as_text=True)
    assert "notes.txt: Upload a PDF, PNG or JPG." in page and "photo.heic: iPhone photos" in page
    s = {x.file_name: str(x.id) for x in staged()}
    assert f'<option value="{arjun.id}" selected>' in page.split(f"rider-{s['arjun_testwala_visa.pdf']}", 1)[1].split("</li>")[0]
    eid_row = page.split(f'rider-{s["784-1990-1234567-1.png"]}', 1)[1].split("</li>")[0]
    assert f'<option value="{other.id}" selected>' in eid_row and '<option value="Emirates ID" selected>' in eid_row
    assert "add this scan to the Emirates ID on file" in eid_row


def test_filing_attaches_records_and_keeps_bad_rows(client):
    t = types()
    rider = make_rider("Arjun Testwala")
    eid = Document(rider=rider, document_type=t["Emirates ID"], document_number="784-1990-7654321-1",
                   issue_date=date(2025, 1, 1), expiry_date=date(2027, 1, 1))
    db.session.add(eid)
    db.session.commit()
    operator(client)
    stage(client, ("a-eid.png", PNG), ("b-visa.pdf", PDF), ("c-contract.png", PNG), ("d-later.pdf", PDF))
    a, b, c, d = (str(x.id) for x in staged())
    r = str(rider.id)
    response = client.post("/operator/bulk-upload/file", data={
        f"rider-{a}": r, f"doc_type-{a}": "Emirates ID",  # no details: attached to the one on file
        f"rider-{b}": r, f"doc_type-{b}": "Visa", f"number-{b}": "201/2026/1234567", f"issued-{b}": "2026-01-01",
        f"expires-{b}": "2028-01-01",
        f"rider-{c}": r, f"doc_type-{c}": "Labour contract", f"number-{c}": "TEST-C", f"issued-{c}": "2026-01-01",
        f"expires-{c}": "2027-01-01",  # an image: contracts must be PDFs
        # d left blank: keeps waiting
    })
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "2 scans filed. 1 needs a fix" in html and "Labour contract must be a PDF." in html
    assert 'value="TEST-C"' in html  # what was typed is kept
    assert db.session.get(Document, eid.id).file_type == "image/png"
    visa = db.session.scalar(sa.select(Document).where(Document.document_type_id == t["Visa"].id))
    assert visa.file_type == "application/pdf" and visa.verified_at and visa.document_number == "201/2026/1234567"
    assert [x.file_name for x in staged()] == ["c-contract.png", "d-later.pdf"]

    # The Emirates ID now has a scan: a blank row can't silently replace it.
    stage(client, ("e-eid.png", PNG))
    e = str(next(x.id for x in staged() if x.file_name == "e-eid.png"))
    html = client.post("/operator/bulk-upload/file", data={f"rider-{e}": r, f"doc_type-{e}": "Emirates ID"}).get_data(as_text=True)
    assert "already has a scan" in html


def test_bad_details_and_other_documents(client):
    types()
    rider = make_rider()
    operator(client)
    stage(client, ("a.pdf", PDF), ("b.pdf", PDF), ("c.pdf", PDF), ("d.pdf", PDF))
    a, b, c, d = (str(x.id) for x in staged())
    r = str(rider.id)
    html = client.post("/operator/bulk-upload/file", data={
        f"rider-{a}": r, f"doc_type-{a}": "Visa", f"number-{a}": "201/2026/1", f"issued-{a}": "2026-05-01", f"expires-{a}": "2026-01-01",
        f"rider-{c}": r, f"doc_type-{c}": "Emirates ID", f"number-{c}": "12345", f"expires-{c}": "2030-01-01",  # same rules as one upload
        f"rider-{d}": r, f"doc_type-{d}": "Driving licence", f"number-{d}": "L1", f"expires-{d}": "2030-01-01",
        f"rider-{b}": r, f"doc_type-{b}": "other", f"other-{b}": "Passport", f"number-{b}": "P123",
        f"issued-{b}": "2026-01-01", f"expires-{b}": "2036-01-01",
    }).get_data(as_text=True)
    assert "The expiry date must be after the issue date." in html
    assert "Write it as 784-YYYY-NNNNNNN-C." in html
    assert "A new Driving licence also needs the vehicle class" in html  # its required field isn't on the batch row
    passport = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Passport"))
    assert passport is not None and passport.required is False
    assert db.session.scalar(sa.select(sa.func.count(Document.id))) == 1


def test_staged_scans_are_private_to_their_operator_and_market(client):
    types()
    ksa = make_rider("Ksa Rider", market="KSA")
    make_user("other@example.com", role="operator")
    operator(client)
    stage(client, ("mine.pdf", PDF))
    mine = staged()[0]
    # A rider from another market can't be the target, through the batch form or the preselect.
    assert stage(client, ("x.pdf", PDF), rider=str(ksa.id)).status_code == 302
    assert len(staged()) == 1
    html = client.post("/operator/bulk-upload/file",
                       data={f"rider-{mine.id}": str(ksa.id), f"doc_type-{mine.id}": "Visa"}).get_data(as_text=True)
    assert "Choose the rider." in html

    client.post("/logout")
    login(client, "other@example.com")
    assert "mine.pdf" not in client.get("/operator/bulk-upload").get_data(as_text=True)
    assert client.get(f"/operator/bulk-upload/{mine.id}/file").status_code == 404
    client.post("/operator/bulk-upload/file", data={"discard": str(mine.id)})
    client.post("/operator/bulk-upload/file", data={"discard_all": "1"})
    assert db.session.get(StagedFile, mine.id) is not None  # someone else's discard touches only their own


def test_discard_download_and_expiry(client):
    types()
    operator(client)
    stage(client, ("a.pdf", PDF), ("b.pdf", PDF))
    a, b = staged()
    response = client.get(f"/operator/bulk-upload/{a.id}/file")
    assert response.data == PDF and "attachment" in response.headers["Content-Disposition"]
    client.post("/operator/bulk-upload/file", data={"discard": str(a.id)})
    assert [x.file_name for x in staged()] == ["b.pdf"]
    b.uploaded_at = utcnow() - timedelta(days=8)
    db.session.commit()
    client.get("/operator/bulk-upload")
    assert staged() == []


def test_preselected_rider_and_batch_size_limit(app, client):
    types()
    rider = make_rider("Arjun Testwala")
    operator(client)
    assert f'<option selected value="{rider.id}">' in client.get(f"/operator/bulk-upload?rider={rider.id}").get_data(as_text=True)
    stage(client, ("scan1.pdf", PDF), rider=str(rider.id))
    assert staged()[0].rider_id == rider.id
    big = b"%PDF-" + b"0" * (4 * 1024 * 1024)
    assert stage(client, *[(f"big{i}.pdf", big) for i in range(3)]).status_code == 302  # 12 MB: over the 6 MB app limit
    assert len(staged()) == 4


def test_deleting_a_rider_unlinks_their_staged_scans(client):
    types()
    rider = make_rider()
    operator(client)
    stage(client, ("a.pdf", PDF), rider=str(rider.id))
    client.post(f"/operator/riders/{rider.id}/delete")
    assert staged()[0].rider_id is None
