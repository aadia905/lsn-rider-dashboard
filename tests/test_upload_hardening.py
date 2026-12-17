"""The document upload stays clear with real-world input: phone photos, a form left open, odd dates, long names."""

import io
from datetime import timedelta

import sqlalchemy as sa

from app.files import fake_pdf
from app.models import Document, DocumentType, db, today

from .conftest import login, make_rider, make_user

PDF = fake_pdf("TEST FILE")
HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64


def setup(client, name="Test Rider"):
    medical = DocumentType(market="UAE", name="Medical test")
    db.session.add(medical)
    rider = make_rider(name)
    make_user("op@example.com")
    login(client, "op@example.com")
    return medical, rider


def post(client, medical, rider, data=PDF, issued=None, expires=None):
    issued = issued or today() - timedelta(days=2)
    expires = expires or today() + timedelta(days=365)
    return client.post(f"/operator/riders/{rider.id}/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": "TEST-MED-1", "issue_date": issued.isoformat(),
        "expiry_date": expires.isoformat(), "file": (io.BytesIO(data), "photo.heic")})


def nothing_stored():
    return db.session.scalar(sa.select(sa.func.count(Document.id))) == 0


def test_iphone_heic_photo_gets_a_specific_message(client):
    medical, rider = setup(client)
    page = post(client, medical, rider, data=HEIC).get_data(as_text=True)
    assert "iPhone photos (HEIC)" in page and nothing_stored()


def test_file_picker_tells_phones_the_allowed_types(client):
    _, rider = setup(client)
    page = client.get(f"/operator/riders/{rider.id}/upload").get_data(as_text=True)
    assert 'accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"' in page


def test_impossible_dates_are_refused(client):
    medical, rider = setup(client)
    cases = [
        (today() + timedelta(days=1), today() + timedelta(days=400), "be in the future"),
        (today().replace(year=today().year - 40), today() + timedelta(days=10), "Check the year"),
        (today() - timedelta(days=1), today().replace(year=today().year + 60), "Check the year"),
        (today() - timedelta(days=10), today() - timedelta(days=20), "must be after the issue date"),
    ]
    for issued, expires, message in cases:
        page = post(client, medical, rider, issued=issued, expires=expires).get_data(as_text=True)
        assert message in page, message
    assert nothing_stored()
    assert post(client, medical, rider, expires=today()).status_code == 302


def test_photo_over_the_request_limit_gets_a_plain_answer(client):
    medical, rider = setup(client)
    response = post(client, medical, rider, data=PDF + b"0" * (7 * 1024 * 1024))
    assert response.status_code == 413 and "File too big" in response.get_data(as_text=True)


def test_form_left_open_past_the_timeout_explains_itself(app, client):
    medical, rider = setup(client)
    app.config["WTF_CSRF_ENABLED"] = True
    page = post(client, medical, rider).get_data(as_text=True)
    assert "This page timed out" in page and "Nothing was saved" in page and nothing_stored()


def test_long_and_right_to_left_names_render(client):
    _, rider = setup(client, name="محمد " + "X" * 110)
    page = client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    assert "محمد " in page and 'dir="auto"' in page
