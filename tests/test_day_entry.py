"""The operator's manual "Add or fix a day": types a day's orders and figures, upserts the row, never touches a closed cycle."""

from datetime import date

import pytest
import sqlalchemy as sa

from app import payouts
from app.models import AuditEvent, DailyOrders, db

from .conftest import login, make_user, rule
from .test_payouts import NOV, payout_for, rider_on, saved_card


@pytest.fixture
def setup(client):
    make_user("op@example.com", role="operator")
    rider = rider_on(saved_card(rule("per_km", "Distance", rate="1.00")))
    period = payouts.period_for("UAE", NOV)
    db.session.commit()
    login(client, "op@example.com")
    return client, rider, period


def post(c, rider, period, **more):
    data = {"rider": str(rider.id), "client": str(rider.client_links[0].client_id), "date": "2026-11-05", "orders": "10"} | more
    return c.post(f"/operator/pay/{period.id}/day", data=data)


def rows():
    return db.session.scalars(sa.select(DailyOrders)).all()


def test_save_then_recalculate_pays_the_km(setup):
    client, rider, period = setup
    r = post(client, rider, period, hours="9.5", figures="km=40.5")
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/operator/pay/{period.id}")
    assert "Saved. Recalculate to update pay." in client.get(r.headers["Location"]).get_data(as_text=True)
    [row] = rows()
    assert (row.orders, str(row.hours), row.figures) == (10, "9.50", {"km": "40.5"})
    payouts.calculate(period)
    assert payout_for(rider, NOV).lines[0].amount == payouts.money(40.5)
    audit = db.session.scalar(sa.select(AuditEvent).where(AuditEvent.event == "day_orders_saved"))
    assert audit.detail == f"period={period.id} rider={rider.id} client={rider.client_links[0].client_id} date=2026-11-05"


def test_same_day_is_updated_and_zero_deletes(setup):
    client, rider, period = setup
    post(client, rider, period, figures="km=40.5")
    post(client, rider, period, orders="12", figures="km=5")
    [row] = rows()
    assert (row.orders, row.figures) == (12, {"km": "5"})
    assert post(client, rider, period, orders="0").status_code == 302
    assert rows() == []


def test_correcting_only_the_orders_keeps_hours_and_figures(setup):
    client, rider, period = setup
    post(client, rider, period, hours="9.5", figures="km=40.5, tips=10")
    post(client, rider, period, orders="12")
    [row] = rows()
    assert (row.orders, str(row.hours), row.figures) == (12, "9.50", {"km": "40.5", "tips": "10"})
    post(client, rider, period, figures="km=5")  # a typed figure replaces that one, the others stay
    [row] = rows()
    assert (str(row.hours), row.figures) == ("9.50", {"km": "5", "tips": "10"})
    post(client, rider, period, figures="km=0")
    assert rows()[0].figures["km"] in ("0", "0.0")


@pytest.mark.parametrize("more", [{"figures": "km=abc"}, {"figures": "min=3"}, {"figures": "KM=1, km=2"}, {"figures": "days=2"},
                                  {"figures": "km=-1"}, {"orders": "201"}, {"hours": "25"}, {"date": "2026-12-01"}, {"date": "x"}])
def test_bad_input_is_refused_with_a_message(setup, more):
    client, rider, period = setup
    r = post(client, rider, period, **more)
    assert r.status_code == 200 and 'class="error"' in r.get_data(as_text=True)
    assert rows() == []


def test_closed_period_is_refused(setup):
    client, rider, period = setup
    period.closed_at = date(2026, 12, 1)
    db.session.commit()
    r = post(client, rider, period)
    assert "This period is closed. Its figures can&#39;t change." in client.get(r.headers["Location"]).get_data(as_text=True)
    assert rows() == []


def test_rider_not_linked_to_that_client_is_refused(setup):
    client, rider, period = setup
    r = post(client, rider, period, client="00000000-0000-0000-0000-000000000000")
    assert r.status_code == 200 and rows() == []


def test_other_market_404_and_rider_role_403(setup):
    client, rider, period = setup
    ksa = payouts.period_for("KSA", NOV)
    db.session.commit()
    assert post(client, rider, ksa).status_code == 404
    client.post("/logout")
    login(client, "rider@example.com")
    assert post(client, rider, period).status_code == 403
