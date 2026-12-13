"""Operators assign vehicles, record maintenance and add pool vehicles, within their own markets."""

from datetime import date, timedelta
from decimal import Decimal

import sqlalchemy as sa

from app.models import Asset, MaintenanceEvent, db, today

from .conftest import login, make_rider, make_user


def bike(identifier="B12345", market="UAE", **extra):
    a = Asset(market=market, type="bike", identifier=identifier, **extra)
    db.session.add(a)
    db.session.commit()
    return a


def operator(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")


def test_assign_to_a_rider_and_back_to_the_pool(client):
    a, rider = bike(), make_rider()
    operator(client)
    client.post(f"/operator/assets/{a.id}", data={"asset-rider": str(rider.id), "asset-owner": "lsn", "asset-service_interval_days": "60"})
    db.session.refresh(a)
    assert (a.rider_id, a.owner, a.service_interval_days) == (rider.id, "lsn", 60)
    client.post(f"/operator/assets/{a.id}", data={"asset-rider": "", "asset-owner": "lsn", "asset-service_interval_days": ""})
    db.session.refresh(a)
    assert a.rider_id is None and a.service_interval_days is None


def test_one_vehicle_per_rider_and_no_riders_from_other_markets(client):
    rider, ksa = make_rider(), make_rider("Ksa Rider", market="KSA")
    first, second = bike("B11111", rider_id=rider.id), bike("B22222")
    operator(client)
    page = client.post(f"/operator/assets/{second.id}", data={"asset-rider": str(rider.id), "asset-owner": "unknown"})
    assert "already rides B11111" in page.get_data(as_text=True)
    client.post(f"/operator/assets/{second.id}", data={"asset-rider": str(ksa.id), "asset-owner": "unknown"})
    db.session.refresh(second)
    assert second.rider_id is None
    assert "Ksa Rider" not in client.get(f"/operator/assets/{second.id}").get_data(as_text=True)


def test_a_service_restarts_the_countdown_but_a_repair_does_not(client):
    a = bike(service_interval_days=30, last_service_date=today() - timedelta(days=40))
    operator(client)
    client.post(f"/operator/assets/{a.id}/service", data={"service-event_date": (today() - timedelta(days=2)).isoformat(),
                                                           "service-type": "repair", "service-cost": "120.50", "service-notes": "Brake pads"})
    db.session.refresh(a)
    assert a.last_service_date == today() - timedelta(days=40)
    client.post(f"/operator/assets/{a.id}/service", data={"service-event_date": today().isoformat(), "service-type": "service"})
    db.session.refresh(a)
    assert a.next_service_due == today() + timedelta(days=30)
    events = db.session.scalars(sa.select(MaintenanceEvent).order_by(MaintenanceEvent.event_date)).all()
    assert [(e.type, e.cost) for e in events] == [("repair", Decimal("120.50")), ("service", None)]
    page = client.post(f"/operator/assets/{a.id}/service", data={"service-event_date": (today() + timedelta(days=1)).isoformat(),
                                                                  "service-type": "service", "service-cost": "-5"})
    assert "in the future" in page.get_data(as_text=True) and "Use 0 to 100,000." in page.get_data(as_text=True)


def test_add_pool_vehicle_with_plate_rules(client):
    bike("B12345")
    operator(client)
    assert "already registered" in client.post("/operator/assets/new", data={
        "type": "bike", "plate_code": "B", "plate_number": "12345", "owner": "lsn"}).get_data(as_text=True)
    client.post("/operator/assets/new", data={"type": "cycle", "owner": "lsn", "service_interval_days": "90",
                                              "last_service_date": date(2026, 12, 1).isoformat()})
    cycle = db.session.scalar(sa.select(Asset).where(Asset.type == "cycle"))
    assert cycle.identifier.startswith("CYCLE-") and cycle.market == "UAE" and cycle.next_service_due == date(2027, 3, 1)


def test_vehicles_in_other_markets_are_404(client):
    a = bike(market="KSA")
    operator(client)
    assert client.get(f"/operator/assets/{a.id}").status_code == 404
    assert client.post(f"/operator/assets/{a.id}/service", data={"service-event_date": "2026-12-01", "service-type": "service"}).status_code == 404
