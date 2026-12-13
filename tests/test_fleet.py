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
    client.post("/me/vehicle", data={"type": "car", "plate": "  dxb  a 12345 ", "rider_id": str(other.id)})
    [asset] = my_assets(rider)
    assert (asset.type, asset.identifier, asset.market) == ("car", "DXB A 12345", "UAE")
    assert my_assets(other) == []

    client.post("/me/vehicle", data={"type": "bike", "plate": "TEST-BK-9"})
    [asset] = my_assets(rider)  # updated, not a second vehicle
    assert (asset.type, asset.identifier) == ("bike", "TEST-BK-9")
    assert "TEST-BK-9" in client.get("/me/").get_data(as_text=True)


def test_vehicle_form_refuses_bad_type_bad_plate_and_taken_plate(client):
    other = make_rider("Other")
    db.session.add(Asset(market="UAE", type="bike", identifier="TAKEN-1", rider=other))
    rider = make_rider("Me")
    make_user("me@example.com", rider=rider)
    db.session.commit()
    login(client, "me@example.com")
    for data in ({"type": "boat", "plate": "OK-1"}, {"type": "bike", "plate": "<b>x</b>"}, {"type": "bike", "plate": "taken-1"}):
        assert client.post("/me/vehicle", data=data).status_code == 200  # form shown again with an error
    assert my_assets(rider) == []
    assert db.session.scalar(sa.select(Asset.rider_id).where(Asset.identifier == "TAKEN-1")) == other.id


def test_operator_fleet_lists_only_own_market(client):
    uae, ksa = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    db.session.add_all([
        Asset(market="UAE", type="car", identifier="UAE-CAR-1", rider=uae),
        Asset(market="KSA", type="bike", identifier="KSA-BK-1", rider=ksa),
    ])
    make_user("op@example.com", role="operator", markets=("UAE",))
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
