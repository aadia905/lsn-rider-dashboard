"""Operators add and edit riders, and record documents with or without a scan."""

from datetime import date

import sqlalchemy as sa

from app.models import Document, DocumentType, Rider, db

from .conftest import login, make_rider, make_user

NEW = {"full_name": "New Test Rider", "market": "UAE", "nationality": "Nepal", "phone": "+971 50 000 1234",
       "date_of_birth": "1995-04-03", "deployment_date": "2026-11-01", "status": "onboarding", "manpower_partner": "Partner Z (fake)"}


def operator(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")


def test_operator_adds_a_rider_with_encrypted_phone_and_birthday(client):
    operator(client)
    response = client.post("/operator/riders/new", data=NEW)
    rider = db.session.scalar(sa.select(Rider))
    assert response.headers["Location"].endswith(f"/operator/riders/{rider.id}")
    assert (rider.full_name, rider.phone, rider.date_of_birth, rider.status) == ("New Test Rider", "+971 50 000 1234", "1995-04-03", "onboarding")
    raw = db.session.execute(sa.text("select phone, date_of_birth from rider")).one()
    assert "1234" not in raw[0] and "1995" not in raw[1]


def test_bad_input_and_foreign_markets_are_refused(client):
    operator(client)
    for change in ({"phone": "call me"}, {"full_name": ""}, {"market": "KSA"}, {"date_of_birth": "2020-01-01"}, {"status": "boss"}):
        assert client.post("/operator/riders/new", data=NEW | change).status_code == 200, change
    assert db.session.scalar(sa.select(sa.func.count(Rider.id))) == 0


def test_edit_changes_only_form_fields_and_stays_in_market(client):
    rider, ksa = make_rider("Old Name"), make_rider("Ksa Rider", market="KSA")
    operator(client)
    page = client.get(f"/operator/riders/{rider.id}/edit").get_data(as_text=True)
    assert 'value="Old Name"' in page and '="None"' not in page  # no stray attributes from empty values
    client.post(f"/operator/riders/{rider.id}/edit", data=NEW | {"full_name": "Fixed Name", "phone": "", "id": "x"})
    db.session.refresh(rider)
    assert rider.full_name == "Fixed Name" and rider.phone is None
    assert client.get(f"/operator/riders/{ksa.id}/edit").status_code == 404


def test_operator_records_a_document_without_a_scan(client):
    visa = DocumentType(market="UAE", name="Visa")
    db.session.add(visa)
    rider = make_rider()
    operator(client)
    response = client.post(f"/operator/riders/{rider.id}/upload", content_type="multipart/form-data", data={
        "document_type": str(visa.id), "document_number": "TEST-VISA-9", "issue_date": "2026-01-01", "expiry_date": "2028-01-01"})
    assert response.status_code == 302
    doc = db.session.scalar(sa.select(Document))
    assert doc.document_number == "TEST-VISA-9" and doc.file_type is None and doc.file_uploaded_at is None
    assert "Nothing to check" in client.get("/operator/uploads").get_data(as_text=True)


def test_riders_still_must_attach_a_file(client):
    medical = DocumentType(market="UAE", name="Medical test", rider_uploads=True)
    db.session.add(medical)
    make_user("rider@example.com", rider=make_rider())
    login(client, "rider@example.com")
    page = client.post("/me/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": "TEST-M", "issue_date": "2026-12-01", "expiry_date": "2027-12-01"})
    assert "Choose a file." in page.get_data(as_text=True)
    assert db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_edit_page_shows_a_stored_birthday(client):
    rider = make_rider()
    rider.date_of_birth = "1995-04-03"
    make_user("op@example.com", role="operator")
    db.session.commit()
    login(client, "op@example.com")
    assert 'value="1995-04-03"' in client.get(f"/operator/riders/{rider.id}/edit").get_data(as_text=True)


def test_nationality_comes_from_the_list_and_an_older_value_survives_an_edit(client):
    rider = make_rider()  # nationality "Testland", saved before the list
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.get(f"/operator/riders/{rider.id}/edit").get_data(as_text=True)
    assert '<option selected value="Testland">' in page and '<option value="Nepal">' in page
    assert "Choose the nationality." in client.post("/operator/riders/new", data={**NEW, "nationality": ""}).get_data(as_text=True)
    assert "Not a valid choice" in client.post("/operator/riders/new", data={**NEW, "nationality": "Atlantis"}).get_data(as_text=True)


def test_deleting_a_rider_removes_their_data_and_frees_the_vehicle(client):
    from app.models import Asset, AuditEvent, Payout, PayoutPeriod, User
    rider = make_rider()
    rider.status = "active"
    other = make_rider("Other Rider")
    visa = DocumentType(market="UAE", name="Visa")
    db.session.add_all([Document(rider=rider, document_type=visa, document_number="TEST-1", issue_date=date(2025, 1, 1),
                                 expiry_date=date(2027, 1, 1), file_data=b"%PDF", file_type="application/pdf", file_name="v.pdf"),
                        Asset(market="UAE", type="bike", identifier="B1", rider=rider, service_interval_days=30)])
    db.session.commit()
    period = PayoutPeriod(market="UAE", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
    db.session.add(Payout(period=period, rider=rider, gross=100, net=100))
    db.session.commit()
    make_user("rider@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")

    page = client.get(f"/operator/riders/{rider.id}/delete").get_data(as_text=True)
    assert "1 document," in page and "1 payslip" in page and "rider@example.com" in page and "B1 goes back to the pool" in page
    rider_id = rider.id
    assert client.post(f"/operator/riders/{rider_id}/delete").status_code == 302

    db.session.expire_all()
    assert db.session.get(Rider, rider_id) is None and db.session.get(Rider, other.id) is not None
    assert db.session.scalar(sa.select(sa.func.count()).select_from(Document)) == 0
    assert db.session.scalar(sa.select(sa.func.count()).select_from(Payout)) == 0
    assert db.session.scalar(sa.select(User).where(User.email == "rider@example.com")) is None
    assert db.session.scalar(sa.select(Asset)).rider_id is None
    assert db.session.scalar(sa.select(AuditEvent.detail).where(AuditEvent.event == "rider_deleted")) == f"rider={rider_id}"


def test_a_rider_cannot_delete_and_an_operator_cannot_reach_another_market(client):
    ksa = make_rider("Ksa Rider", market="KSA")
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "rider@example.com")
    assert client.post(f"/operator/riders/{rider.id}/delete").status_code == 403
    client.post("/logout")
    login(client, "op@example.com")
    assert client.post(f"/operator/riders/{ksa.id}/delete").status_code == 404
    assert db.session.get(Rider, ksa.id) is not None
