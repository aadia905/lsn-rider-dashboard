"""Board search and filters, CSV export, the upload review queue, and the rider's to-do list."""

import io
from datetime import date, timedelta

import sqlalchemy as sa

from app.files import fake_pdf
from app.models import Document, DocumentType, db, today

from .conftest import login, make_rider, make_user

PDF = fake_pdf("TEST FILE")


def types(*names, uploads=("Medical test",)):
    made = [DocumentType(market="UAE", name=n, rider_uploads=n in uploads) for n in names]
    db.session.add_all(made)
    db.session.commit()
    return made


def doc(rider, doc_type, days, **extra):
    d = Document(rider=rider, document_type=doc_type, document_number=f"TEST-{rider.full_name[:3]}-{days}",
                 issue_date=today() - timedelta(days=400), expiry_date=today() + timedelta(days=days), **extra)
    db.session.add(d)
    db.session.commit()
    return d


def test_board_filters_and_search(client):
    visa, medical = types("Visa", "Medical test")
    late, fine, gap = make_rider("Late Rider"), make_rider("Fine Rider"), make_rider("Gap 100% Rider")
    make_rider("Ksa Rider", market="KSA")
    doc(late, visa, -5), doc(late, medical, 200)
    doc(fine, visa, 200), doc(fine, medical, 20)
    doc(gap, visa, 300)  # no medical test
    make_user("fine@example.com", rider=fine)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")

    def names(**args):
        html = client.get("/operator/", query_string=args).get_data(as_text=True)
        return {n for n in ("Late Rider", "Fine Rider", "Gap 100% Rider", "Ksa Rider") if f">{n}<" in html}

    assert names() == {"Late Rider", "Fine Rider", "Gap 100% Rider"}
    assert names(show="expired") == {"Late Rider"}
    assert names(show="30") == {"Fine Rider"}
    assert names(show="missing") == {"Gap 100% Rider"}
    assert names(show="nologin") == {"Late Rider", "Gap 100% Rider"}
    assert names(q="fine") == {"Fine Rider"}
    assert names(q="100%") == {"Gap 100% Rider"}  # % is literal, not a wildcard
    assert names(q="%") == {"Gap 100% Rider"}
    assert names(show="nonsense") == names()
    assert "Missing: Medical test" in client.get("/operator/").get_data(as_text=True)


def test_csv_export_is_filtered_scoped_and_formula_safe(client):
    (visa,) = types("Visa")
    evil, ok = make_rider("=HYPERLINK(1)"), make_rider("Okay Rider")
    evil.phone = "+971 50 000 9999"
    doc(evil, visa, -1, ), doc(ok, visa, 300)
    make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")

    response = client.get("/operator/riders.csv")
    text = response.get_data(as_text=True)
    assert response.mimetype == "text/csv" and "attachment" in response.headers["Content-Disposition"]
    assert "'=HYPERLINK(1)" in text and "\n=HYPERLINK" not in text
    assert "Ksa Rider" not in text and "9999" not in text and "TEST-" not in text
    assert "Okay Rider" not in client.get("/operator/riders.csv?show=expired").get_data(as_text=True)


def switch(client, email):
    client.post("/logout")
    login(client, email)


def upload_as_rider(client, medical, number="TEST-MED-NEW"):
    return client.post("/me/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": number, "issue_date": "2026-12-01",
        "expiry_date": "2027-12-01", "file": (io.BytesIO(PDF), "scan.pdf")})


def test_rider_upload_goes_to_the_queue_and_is_checked(client):
    (medical,) = types("Medical test")
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    login(client, "rider@example.com")
    upload_as_rider(client, medical)
    assert "Waiting for your operator to check it" in client.get("/me/").get_data(as_text=True)

    switch(client, "op@example.com")
    queue = client.get("/operator/uploads").get_data(as_text=True)
    assert "Test Rider" in queue and 'To check <span class="nav-count">1</span>' in queue
    new = db.session.scalar(sa.select(Document).where(Document.state == "current"))
    client.post(f"/operator/documents/{new.id}/review", data={"approve": "Looks right"})
    assert db.session.get(Document, new.id).verified_at is not None
    assert "Nothing to check" in client.get("/operator/uploads").get_data(as_text=True)
    # Once checked it is gone from the queue: reviewing again is a 404.
    assert client.post(f"/operator/documents/{new.id}/review", data={"approve": "Looks right"}).status_code == 404


def test_turning_down_needs_a_reason_restores_the_old_record_and_tells_the_rider(client):
    (medical,) = types("Medical test")
    rider = make_rider()
    old = doc(rider, medical, 10)
    make_user("rider@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    login(client, "rider@example.com")
    upload_as_rider(client, medical)
    new = db.session.scalar(sa.select(Document).where(Document.state == "current"))

    switch(client, "op@example.com")
    client.post(f"/operator/documents/{new.id}/review", data={"reject": "Turn down", "reason": ""})
    assert db.session.get(Document, new.id).state == "current"  # no reason, nothing happened
    client.post(f"/operator/documents/{new.id}/review", data={"reject": "Turn down", "reason": "Photo is blurry"})
    db.session.expire_all()
    assert db.session.get(Document, new.id).state == "revoked"
    assert db.session.get(Document, old.id).state == "current"

    switch(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "Your Medical test upload was turned down: Photo is blurry" in home
    upload_as_rider(client, medical, number="TEST-MED-AGAIN")
    assert "turned down" not in client.get("/me/").get_data(as_text=True)


def test_review_is_scoped_to_the_operators_markets(client):
    (medical,) = types("Medical test")
    ksa = make_rider("Ksa Rider", market="KSA")
    pending = doc(ksa, medical, 300, file_data=PDF, file_type="application/pdf", file_name="x.pdf", file_uploaded_at=date(2026, 12, 1))
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert "Ksa Rider" not in client.get("/operator/uploads").get_data(as_text=True)
    assert client.post(f"/operator/documents/{pending.id}/review", data={"approve": "Looks right"}).status_code == 404


def test_operator_upload_counts_as_checked(client):
    (medical,) = types("Medical test")
    rider = make_rider()
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    assert f'name="document_type" value="{medical.id}"' in client.get(f"/operator/riders/{rider.id}/upload?type={medical.id}").get_data(as_text=True)
    client.post(f"/operator/riders/{rider.id}/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": "TEST-OP", "issue_date": "2026-12-01",
        "expiry_date": "2027-12-01", "file": (io.BytesIO(PDF), "scan.pdf")})
    assert db.session.scalar(sa.select(Document)).verified_at is not None
    assert "nav-count" not in client.get("/operator/uploads").get_data(as_text=True)


def test_rider_to_do_list(client):
    visa, medical, licence = types("Visa", "Medical test", "Driving licence", uploads=("Medical test", "Driving licence"))
    rider = make_rider()
    doc(rider, visa, -3), doc(rider, medical, 12)  # licence missing, no vehicle
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "Your Visa has expired. Your operator renews it" in home
    assert "Your Medical test runs out on" in home and f"/me/upload?type={medical.id}" in home
    assert "have your Driving licence yet" in home and f"/me/upload?type={licence.id}" in home
    assert "Add your vehicle" in home
    assert f'name="document_type" value="{licence.id}"' in client.get(f"/me/upload?type={licence.id}").get_data(as_text=True)
