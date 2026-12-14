"""Riders enter their own vehicle; operators see the fleet and mark Emirates ID cards ready."""

from datetime import date

import sqlalchemy as sa

from app.models import Asset, Document, DocumentType, db

from .conftest import login, make_rider, make_user


def my_assets(rider):
    return db.session.scalars(sa.select(Asset).where(Asset.rider_id == rider.id)).all()


def test_rider_adds_then_changes_own_vehicle(client):
    rider, other = make_rider("Me"), make_rider("Other")
    make_user("me@example.com", rider=rider)
    login(client, "me@example.com")

    # rider_id in the form is ignored: the vehicle always lands on the logged-in rider.
    client.post("/me/vehicle", data={"type": "bike", "plate_code": "B", "plate_number": " 87444 ", "rider_id": str(other.id)})
    [asset] = my_assets(rider)
    assert (asset.type, asset.identifier, asset.market) == ("bike", "B87444", "UAE")
    assert my_assets(other) == []
    assert 'value="87444"' in client.get("/me/vehicle").get_data(as_text=True)  # form shows the saved plate

    client.post("/me/vehicle", data={"type": "bike", "plate_code": "ZZ", "plate_number": "5"})
    [asset] = my_assets(rider)  # updated, not a second vehicle
    assert (asset.type, asset.identifier) == ("bike", "ZZ5")
    assert "ZZ5" in client.get("/me/").get_data(as_text=True)

    client.post("/me/vehicle", data={"type": "cycle"})  # cycles need no plate
    [asset] = my_assets(rider)
    assert (asset.type, asset.identifier) == ("cycle", f"CYCLE-{rider.id.hex[:8].upper()}")


def test_vehicle_form_refuses_bad_plates(client):
    other = make_rider("Other")
    db.session.add(Asset(market="UAE", type="bike", identifier="A1", rider=other))
    rider = make_rider("Me")
    make_user("me@example.com", rider=rider)
    db.session.commit()
    login(client, "me@example.com")
    bad = [
        {"type": "boat", "plate_code": "A", "plate_number": "12"},     # unknown type
        {"type": "bike", "plate_code": "AB", "plate_number": "12"},     # two different letters: not a UAE code
        {"type": "bike", "plate_code": "AAA", "plate_number": "12"},    # three letters
        {"type": "bike", "plate_code": "A", "plate_number": "123456"},  # six digits
        {"type": "bike", "plate_code": "A", "plate_number": "12a"},     # not digits
        {"type": "bike", "plate_code": "", "plate_number": "12"},       # letters missing
        {"type": "bike", "plate_code": "A", "plate_number": ""},       # number missing
        {"type": "bike"},                                               # only cycles may skip the plate
        {"type": "bike", "plate_code": "A", "plate_number": "1"},      # already registered
    ]
    for data in bad:
        assert client.post("/me/vehicle", data=data).status_code == 200, data  # form shown again
    assert my_assets(rider) == []
    assert db.session.scalar(sa.select(Asset.rider_id).where(Asset.identifier == "A1")) == other.id


def test_operator_fleet_lists_only_own_market(client):
    uae, ksa = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    db.session.add_all([
        Asset(market="UAE", type="bike", identifier="UAE-BK-2", rider=uae),
        Asset(market="KSA", type="bike", identifier="KSA-BK-1", rider=ksa),
    ])
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    page = client.get("/operator/fleet").get_data(as_text=True)
    assert "UAE-BK-2" in page and "Uae Rider" in page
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


def test_card_ready_shows_on_rider_page_until_handed_over(app, client):
    rider = make_rider("Me")
    doc = emirates_id(rider)
    make_user("me@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    operator = app.test_client()
    login(operator, "op@example.com")
    login(client, "me@example.com")
    message = "Your Emirates ID is now available"

    assert message not in client.get("/me/").get_data(as_text=True)
    operator.post(f"/operator/documents/{doc.id}/card", data={"ready": "1"})
    assert message in client.get("/me/").get_data(as_text=True)
    operator.post(f"/operator/documents/{doc.id}/card", data={"ready": "0"})
    assert message not in client.get("/me/").get_data(as_text=True)


def test_operator_cannot_mark_card_in_another_market(client):
    doc = emirates_id(make_rider("Ksa Rider", market="KSA"))
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert client.post(f"/operator/documents/{doc.id}/card", data={"ready": "1"}).status_code == 404
    assert "Ksa Rider" not in client.get("/operator/emirates-id").get_data(as_text=True)
    assert db.session.get(Document, doc.id).card_ready_at is None


def test_operator_rider_page_shows_everything_but_full_document_numbers(client):
    rider = make_rider("Detail Rider")
    rider.phone = "+971 50 000 0001"
    doc = emirates_id(rider)
    db.session.add(Asset(market="UAE", type="bike", identifier="B87444", rider=rider))
    make_user("detail@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    for text in ("Detail Rider", "+971 50 000 0001", "detail@example.com", "Emirates ID", "B87444", "Card received"):
        assert text in page, text
    assert doc.document_number not in page and doc.document_number[-4:] in page  # masked
    assert "rider_viewed" in events_logged()
    assert f'href="/operator/riders/{rider.id}"' in client.get("/operator/").get_data(as_text=True)


def test_operator_rider_page_is_market_scoped(client):
    ksa = make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/riders/{ksa.id}").status_code == 404


def events_logged():
    from app.models import AuditEvent
    return db.session.scalars(sa.select(AuditEvent.event)).all()
