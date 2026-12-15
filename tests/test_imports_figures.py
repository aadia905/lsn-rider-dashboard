"""Extra number columns in the orders import (km, tips...) are kept as figures for rate card formulas."""
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import imports
from app.models import ApiKey, Client, DailyOrders, db
from .conftest import login, make_user
from .test_amnet import active, flat_card


@pytest.fixture(autouse=True)
def _app_context(app):
    yield


def setup_rider():
    a = Client(market="UAE", name="A")
    db.session.add(a)
    db.session.commit()
    flat_card(a)
    return active(a)


def rows():
    return db.session.scalars(sa.select(DailyOrders)).all()


def test_orders_import_keeps_extra_figures():
    r = setup_rider()
    body = f"rider,date,orders,KM,Tips (AED)\n{r.staff_id},2026-11-02,12,42.5,10\n{r.staff_id},2026-11-03,5,,\n"
    loaded, problems = imports.run("orders", body.encode(), ["UAE"], None)
    assert (loaded, problems) == (2, [])
    by_day = {d.order_date.day: d.figures for d in rows()}
    assert by_day[2] == {"km": "42.5", "tips_aed": "10"} and by_day[3] is None
    imports.run("orders", f"rider,date,orders,km\n{r.staff_id},2026-11-02,12,50\n".encode(), ["UAE"], None)
    assert {d.order_date.day: d.figures for d in rows()}[2] == {"km": "50"}  # re-import replaces


@pytest.mark.parametrize("header", ["KM,km", "min", "share", "Days", "1st"])
def test_orders_import_refuses_bad_headers(header):
    r = setup_rider()
    cols = header.split(",")
    body = "rider,date,orders," + ",".join(cols) + f"\n{r.staff_id},2026-11-02,12," + ",".join("1" for _ in cols) + "\n"
    loaded, problems = imports.run("orders", body.encode(), ["UAE"], None)
    assert loaded == 0 and len(problems) == 1 and rows() == []
    assert any(c.strip().lower() in problems[0].lower() for c in cols)


def test_orders_import_refuses_reserved_header():
    r = setup_rider()
    loaded, problems = imports.run("orders", f"rider,date,orders,min,share,days\n{r.staff_id},2026-11-02,1,1,1,1\n".encode(), ["UAE"], None)
    assert loaded == 0 and rows() == []
    assert len(problems) == 1 and all(n in problems[0] for n in ("min", "share", "days"))


def test_orders_import_bad_figure_fails_that_row_only():
    r = setup_rider()
    body = f"rider,date,orders,km\n{r.staff_id},2026-11-02,12,abc\n{r.staff_id},2026-11-03,5,100001\n{r.staff_id},2026-11-04,5,7\n"
    loaded, problems = imports.run("orders", body.encode(), ["UAE"], None)
    assert loaded == 1 and len(problems) == 2
    assert problems[0].startswith("Line 2: km") and problems[1].startswith("Line 3: km")
    assert [d.figures for d in rows()] == [{"km": "7"}]


def test_template_example_has_km():
    assert imports.template("orders").splitlines()[0].endswith("km")


def test_api_orders_push_with_km(client):
    r = setup_rider()
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post("/operator/integrations", data={"name": "Sys", "market": "UAE", "kinds": ["orders", "locations"]}).get_data(as_text=True)
    token = page.split("<code>")[1].split("</code>")[0]
    client.post("/logout")
    body = f"rider,date,orders,km\n{r.staff_id},2026-11-03,9,42.5\n"
    ok = client.post("/api/v1/orders", data=body, headers={"Authorization": f"Bearer {token}"})
    assert ok.json == {"loaded": 1, "problems": []}
    assert rows()[0].figures == {"km": "42.5"}


def test_settle_rider_shows_a_formula_error_and_keeps_the_rider(client, monkeypatch):
    from app import payouts
    from app.formulas import FormulaError
    r = setup_rider()
    from app.models import today
    start = today().replace(day=1)
    make_user("op2@example.com", role="operator")
    login(client, "op2@example.com")
    client.post(f"/operator/riders/{r.id}/exit", data={"exit-exit_date": start.isoformat()})
    client.post(f"/operator/riders/{r.id}/exit", data={"checks-checks": ["vehicle", "sim", "uniform", "documents"], "save_checks": "1"})

    def boom(rider):
        raise FormulaError("Test Rider: Client A, Bad rule: This formula tried to divide by zero.")
    monkeypatch.setattr(payouts, "final_settlement", boom)
    page = client.post(f"/operator/riders/{r.id}/settle", follow_redirects=True).get_data(as_text=True)
    db.session.refresh(r)
    assert "Bad rule: This formula tried to divide by zero." in page and r.status != "exited"
