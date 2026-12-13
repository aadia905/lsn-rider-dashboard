from datetime import date

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app.crypto import blind_index, decrypt, encrypt
from app.models import Asset, Document, DocumentType, db

from .conftest import make_rider


def add_doc(rider, doc_type, number="TEST-VIS-001", issue=date(2025, 1, 1), expiry=date(2027, 1, 1), state="current"):
    doc = Document(rider=rider, document_type=doc_type, document_number=number, issue_date=issue, expiry_date=expiry, state=state)
    db.session.add(doc)
    db.session.commit()
    return doc


@pytest.fixture
def visa(app):
    doc_type = DocumentType(market="UAE", name="Visa")
    db.session.add(doc_type)
    db.session.commit()
    return doc_type


def test_encryption_round_trip_and_random_nonce(app):
    assert decrypt(encrypt("TEST-123")) == "TEST-123"
    assert encrypt("TEST-123") != encrypt("TEST-123")


def test_blind_index_ignores_case_spaces_and_dashes(app):
    assert blind_index("test-vis 001") == blind_index("TESTVIS001")
    assert blind_index("TEST-VIS-001") != blind_index("TEST-VIS-002")


def test_document_number_is_encrypted_at_rest_and_searchable(app, visa):
    doc = add_doc(make_rider(), visa, number="TEST-VIS-777")
    raw = db.session.execute(sa.text("SELECT document_number FROM document")).scalar()
    assert "777" not in raw
    found = db.session.scalar(sa.select(Document).where(Document.document_number_index == blind_index("test vis 777")))
    assert found.id == doc.id and found.document_number == "TEST-VIS-777"


def test_expiry_must_be_after_issue(app, visa):
    with pytest.raises(IntegrityError):
        add_doc(make_rider(), visa, issue=date(2026, 1, 1), expiry=date(2026, 1, 1))


def test_one_current_document_per_type_but_history_kept(app, visa):
    rider = make_rider()
    old = add_doc(rider, visa)
    old.state = "superseded"
    add_doc(rider, visa, number="TEST-VIS-002")  # the renewal
    with pytest.raises(IntegrityError):
        add_doc(rider, visa, number="TEST-VIS-003")


def test_next_service_due():
    assert Asset(service_interval_days=30, last_service_date=date(2026, 12, 20)).next_service_due == date(2027, 1, 19)
    assert Asset(service_interval_days=30, last_service_date=None).next_service_due is None
