"""The rider's screens stay clear with real-world input: phone photos, slow fingers, odd dates, long names."""

import io
from datetime import timedelta

import sqlalchemy as sa

from app.files import fake_pdf
from app.models import Document, DocumentType, Rider, db, today

from .conftest import login, make_rider, make_user

PDF = fake_pdf("TEST FILE")
HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64


def setup(client, name="Test Rider"):
    medical = DocumentType(market="UAE", name="Medical test", rider_uploads=True)
    db.session.add(medical)
    rider = make_rider(name)
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    return medical


def post(client, medical, data=PDF, issued=None, expires=None):
    issued = issued or today() - timedelta(days=2)
    expires = expires or today() + timedelta(days=365)
    return client.post("/me/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": "TEST-MED-1", "issue_date": issued.isoformat(),
        "expiry_date": expires.isoformat(), "file": (io.BytesIO(data), "photo.heic")})


def nothing_stored():
    return db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_iphone_heic_photo_gets_a_specific_message(client):
    medical = setup(client)
    page = post(client, medical, data=HEIC).get_data(as_text=True)
    assert "iPhone photos (HEIC)" in page and nothing_stored()


def test_file_picker_tells_phones_the_allowed_types(client):
    medical = setup(client)  # the licence is uploadable too, so the form opens for a picked type
    assert 'accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"' in client.get(f"/me/upload?type={medical.id}").get_data(as_text=True)


def test_impossible_or_expired_dates_are_refused(client):
    medical = setup(client)
    cases = [
        (today() - timedelta(days=400), today() - timedelta(days=1), "already expired"),
        (today() + timedelta(days=1), today() + timedelta(days=400), "be in the future"),
        (today().replace(year=today().year - 40), today() + timedelta(days=10), "Check the year"),
        (today() - timedelta(days=1), today().replace(year=today().year + 60), "Check the year"),
    ]
    for issued, expires, message in cases:
        page = post(client, medical, issued=issued, expires=expires).get_data(as_text=True)
        assert message in page, message
    assert nothing_stored()
    assert post(client, medical, expires=today()).status_code == 302  # expiring today still counts


def test_photo_over_the_request_limit_gets_a_plain_answer(client):
    medical = setup(client)
    response = post(client, medical, data=PDF + b"0" * (7 * 1024 * 1024))
    assert response.status_code == 413 and "File too big" in response.get_data(as_text=True)


def test_form_left_open_past_the_timeout_explains_itself(app, client):
    medical = setup(client)
    app.config["WTF_CSRF_ENABLED"] = True
    page = post(client, medical).get_data(as_text=True)
    assert "This page timed out" in page and "Nothing was saved" in page and nothing_stored()


def test_long_and_right_to_left_names_render(client):
    setup(client, name="محمد " + "X" * 110)
    page = client.get("/me/").get_data(as_text=True)
    assert '<h1 dir="auto">محمد ' in page


def test_turned_down_document_is_listed_once(client):
    medical = setup(client)
    rider = db.session.scalar(sa.select(Rider))
    db.session.add(Document(rider=rider, document_type=medical, document_number="TEST-R", issue_date=today() - timedelta(days=3),
                            expiry_date=today() + timedelta(days=300), state="revoked", verified_at=today(), rejection_reason="Blurry"))
    db.session.commit()
    page = client.get("/me/").get_data(as_text=True)
    assert "turned down: Blurry" in page and "have your Medical test yet" not in page


def test_service_due_shows_in_things_to_do(client):
    from app.models import Asset
    setup(client)
    rider = db.session.scalar(sa.select(Rider))
    db.session.add(Asset(market="UAE", type="bike", identifier="B1", rider_id=rider.id, service_interval_days=30,
                         last_service_date=today() - timedelta(days=35)))
    db.session.commit()
    assert "Your bike was due on" in client.get("/me/").get_data(as_text=True)
