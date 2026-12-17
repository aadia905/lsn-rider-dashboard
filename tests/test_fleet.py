"""Operators see the fleet and mark Emirates ID cards ready."""

from datetime import date

import sqlalchemy as sa

from app.models import Asset, Document, DocumentType, db

from .conftest import login, make_rider, make_user


def my_assets(rider):
    return db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id)).all()


def test_operator_fleet_lists_only_own_market(client):
    uae, ksa = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    db.session.add_all([
        Asset(market="UAE", type="car", identifier="UAE-CAR-1", rider=uae),
        Asset(market="KSA", type="bike", identifier="KSA-BK-1", rider=ksa),
    ])
    make_user("op@example.com", markets=("UAE",))
    login(client, "op@example.com")
    page = client.get("/operator/fleet").get_data(as_text=True)
    assert "UAE-CAR-1" in page and "Uae Rider" in page
    assert "KSA-BK-1" not in page


def emirates_id(rider):
    doc_type = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Emirates ID")) or DocumentType(
        market="UAE", name="Emirates ID"
    )
    doc = Document(rider=rider, document_type=doc_type, document_number=f"TEST-EID-{rider.full_name}",
                   issue_date=date(2026, 1, 1), expiry_date=date(2028, 1, 1))
    db.session.add(doc)
    db.session.commit()
    return doc


def test_operator_marks_a_card_ready_and_then_handed_over(client):
    rider = make_rider("Me")
    doc = emirates_id(rider)
    make_user("op@example.com")
    login(client, "op@example.com")
    client.post(f"/operator/documents/{doc.id}/card", data={"ready": "1"})
    assert db.session.get(Document, doc.id).card_ready_at is not None
    client.post(f"/operator/documents/{doc.id}/card", data={"ready": "0"})
    assert db.session.get(Document, doc.id).card_ready_at is None


def test_operator_cannot_mark_card_in_another_market(client):
    doc = emirates_id(make_rider("Ksa Rider", market="KSA"))
    make_user("op@example.com", markets=("UAE",))
    login(client, "op@example.com")
    assert client.post(f"/operator/documents/{doc.id}/card", data={"ready": "1"}).status_code == 404
    assert "Ksa Rider" not in client.get("/operator/emirates-id").get_data(as_text=True)
    assert db.session.get(Document, doc.id).card_ready_at is None


def test_operator_rider_page_shows_everything_but_full_document_numbers(client):
    rider = make_rider("Detail Rider")
    rider.phone = "+971 50 000 0001"
    doc = emirates_id(rider)
    db.session.add(Asset(market="UAE", type="car", identifier="B87444", rider=rider))
    make_user("op@example.com")
    login(client, "op@example.com")
    page = client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    for text in ("Detail Rider", "+971 50 000 0001", "Emirates ID", "B87444", "Card received"):
        assert text in page, text
    assert doc.document_number not in page and doc.document_number[-4:] in page  # masked
    assert "rider_viewed" in events_logged()
    assert f'href="/operator/riders/{rider.id}"' in client.get("/operator/riders").get_data(as_text=True)


def test_operator_rider_page_is_market_scoped(client):
    ksa = make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/riders/{ksa.id}").status_code == 404


def events_logged():
    from app.models import AuditEvent
    return db.session.scalars(sa.select(AuditEvent.event)).all()
