"""Payout lines show each card rule on the period page, the rider home and the payslip; the seed builds rule cards."""

from datetime import timedelta
from decimal import Decimal

import sqlalchemy as sa

from app import payouts
from app.models import Client, DailyOrders, PayoutLine, RateCard, db
from .conftest import login, make_user
from .test_amnet import NOV, active, flat_card, payout, work


def test_period_page_and_payslip_show_rule_lines(client):
    a = Client(market="UAE", name="Client Z")
    flat_card(a, "10.00", fixed="900", mg="5000", days=2, incentives=[("Perfect month", None, 2, "40.00")])
    rider = active(a)
    work(rider, a, NOV, 3, 10)
    month = payouts.period_for("UAE", NOV)
    payouts.calculate(month)
    payouts.close(month)
    slip = payout(rider, month)
    make_user("op@example.com", role="operator")
    make_user("rider@example.com", rider=rider)
    login(client, "op@example.com")
    for url in (f"/operator/pay/{month.id}", f"/operator/payouts/{slip.id}"):
        page = client.get(url).get_data(as_text=True)
        assert "Client Z" in page and "Orders: AED 300.00" in page and "Fixed salary: AED 900.00" in page
        assert "Perfect month: AED 40.00" in page and "Minimum guarantee applied" in page
    client.post("/logout")
    login(client, "rider@example.com")
    page = client.get(f"/me/payslips/{slip.id}").get_data(as_text=True)  # the home page lists only open cycles' lines
    assert "Fixed salary: AED 900.00" in page and "Minimum guarantee applied" in page


def test_seed_runs_and_every_card_has_rules(app):
    result = app.test_cli_runner().invoke(args=["seed"])
    assert result.exit_code == 0, result.output
    cards = db.session.scalars(sa.select(RateCard)).all()
    assert cards and all(c.rules for c in cards)
    kinds = {r.kind for c in cards for r in c.rules}
    assert {"tiers", "fixed", "per_order", "fuel_stipend", "per_km", "fuel_per_order", "incentive", "formula"} <= kinds
    assert db.session.scalar(sa.select(DailyOrders).where(DailyOrders.figures.is_not(None)).limit(1))
    lines = db.session.scalars(sa.select(PayoutLine)).all()  # the seed calculates last and this month
    assert lines and all(l.rule_detail for l in lines)


def test_a_line_from_before_the_rule_model_renders_without_a_breakdown(client):
    a = Client(market="UAE", name="Client Old")
    flat_card(a, "10.00")
    rider = active(a)
    work(rider, a, NOV, 3, 10)
    month = payouts.period_for("UAE", NOV)
    payouts.calculate(month)
    payouts.close(month)
    slip = payout(rider, month)
    for line in slip.lines:
        line.rule_detail, line.rate_card_id = [], None  # what the migration leaves on closed payslips
    db.session.commit()
    make_user("op@example.com", role="operator")
    make_user("rider@example.com", rider=rider)
    login(client, "op@example.com")
    for url in (f"/operator/pay/{month.id}", f"/operator/payouts/{slip.id}"):
        r = client.get(url)
        assert r.status_code == 200 and "Client Old" in r.get_data(as_text=True) and "AED 300.00" in r.get_data(as_text=True)
    client.post("/logout")
    login(client, "rider@example.com")
    for url in ("/me/", f"/me/payslips/{slip.id}"):
        assert client.get(url).status_code == 200


def test_rider_home_shows_rule_lines_for_an_open_cycle(client):
    a = Client(market="UAE", name="Client Live")
    flat_card(a, "10.00", fixed="900", mg="5000", days=2, incentives=[("Perfect month", None, 2, "40.00")])
    rider = active(a)
    work(rider, a, NOV, 3, 10)
    payouts.calculate(payouts.period_for("UAE", NOV))  # not closed: the home page shows the running estimate
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    page = client.get("/me/").get_data(as_text=True)
    assert "Orders: AED 300.00" in page and "Fixed salary: AED 900.00" in page
    assert "Perfect month: AED 40.00" in page and "Minimum guarantee applied" in page
