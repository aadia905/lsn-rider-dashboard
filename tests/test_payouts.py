"""Payout maths, the orders CSV import, closing a month, and who sees which ledger."""

from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import payouts
from app.models import DailyOrders, OnboardingCost, Payout, PayoutPeriod, RateCard, Setting, db

from .conftest import login, make_rider, make_user


@pytest.fixture(autouse=True)
def _app_context(app):
    yield


def world(deployed=date(2026, 10, 15), cost="6120.00"):
    db.session.add(RateCard(market="UAE", per_order_rate=Decimal("9.00"), effective_from=date(2026, 1, 1)))
    rider = make_rider()
    rider.deployment_date = deployed
    db.session.add(OnboardingCost(rider=rider, item="Visa", amount=Decimal(cost), funded_date=deployed))
    make_user("rider@example.com", rider=rider)
    db.session.commit()
    return rider


def csv(*rows):
    return ("rider_email,date,orders\n" + "".join(f"{r}\n" for r in rows)).encode()


def month_of(email, year_month, total, days=20):
    """`total` orders spread evenly over `days` days of the month, as CSV lines."""
    return [f"{email},{year_month}-{d:02d},{total // days}" for d in range(1, days + 1)]


def payout_for(rider, month):
    return db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id, PayoutPeriod.start_date == month))


def set_rule(key, value):
    db.session.merge(Setting(key=key, market="UAE", value=value))
    db.session.commit()


def test_gross_minus_named_fixed_instalment_is_net():
    rider = world()
    imported, problems = payouts.import_orders(csv(*month_of("rider@example.com", "2026-11", 480), "RIDER@example.com,2026-11-30,20"), ["UAE"])
    assert (imported, problems) == (21, [])
    p = payout_for(rider, date(2026, 11, 1))
    assert (p.orders, p.gross) == (500, Decimal("4500.00"))
    assert [(d.name, d.amount) for d in p.deductions] == [("Onboarding cost recovery (2 of 12)", Decimal("510.00"))]
    assert p.net == Decimal("3990.00")


def test_fixed_instalments_add_up_exactly_and_stop_after_twelve():
    rider = world(deployed=date(2026, 1, 20), cost="1000.00")  # 1000 / 12 = 83.33..., the last takes the remainder
    rules = payouts.settings("UAE")
    amounts = []
    for month in range(1, 14):
        period = payouts.period_for("UAE", date(2026 + (month - 1) // 12, (month - 1) % 12 + 1, 1))
        amounts.append(payouts.instalment(rider, period, Decimal("4000"), rules))
    assert [a[1] for a in amounts[:11]] == [Decimal("83.33")] * 11
    assert amounts[11] == ("Onboarding cost recovery (12 of 12)", Decimal("83.37"))
    assert sum(a[1] for a in amounts[:12]) == Decimal("1000.00")
    assert amounts[12] is None  # month 13: nothing owed


def test_common_date_clock_and_no_deduction_before_it():
    rider = world(deployed=date(2025, 1, 1))  # alone, the 12 months would be long over
    set_rule("instalment_clock", "common_date")
    set_rule("instalment_common_date", "2026-12-01")
    rules = payouts.settings("UAE")
    assert payouts.instalment(rider, payouts.period_for("UAE", date(2026, 11, 1)), Decimal("4000"), rules) is None
    assert payouts.instalment(rider, payouts.period_for("UAE", date(2026, 12, 1)), Decimal("4000"), rules)[0].endswith("(1 of 12)")


def test_earnings_linked_takes_a_share_and_never_more_than_owed():
    rider = world(cost="700.00")
    set_rule("instalment_mode", "earnings_linked")
    payouts.import_orders(csv(*month_of("rider@example.com", "2026-10", 500), *month_of("rider@example.com", "2026-11", 500)), ["UAE"])
    assert payout_for(rider, date(2026, 10, 1)).deductions[0].amount == Decimal("450.00")  # 10% of 4500
    assert payout_for(rider, date(2026, 11, 1)).deductions[0].amount == Decimal("250.00")  # only 250 still owed


def test_import_reports_bad_lines_and_replaces_rather_than_doubles():
    rider = world()
    make_rider("Ksa Rider", market="KSA")
    imported, problems = payouts.import_orders(csv(
        "rider@example.com,2026-11-02,10",
        "nobody@example.com,2026-11-02,10",
        "rider@example.com,02/11/2026,10",
        "rider@example.com,2026-11-03,ten",
        "rider@example.com,2026-11-04,9999",
        "rider@example.com,2026-11-05,-1",
    ), ["UAE"])
    assert imported == 1 and [p.split(":")[0] for p in problems] == ["Line 3", "Line 4", "Line 5", "Line 6", "Line 7"]
    payouts.import_orders(csv("rider@example.com,2026-11-02,30"), ["UAE"])
    assert db.session.scalar(sa.select(sa.func.sum(DailyOrders.orders))) == 30
    assert payout_for(rider, date(2026, 11, 1)).orders == 30
    assert payouts.import_orders(b"email,day,count\nx,y,z\n", ["UAE"]) == (0, ["The first line must be exactly: rider_email,date,orders"])
    assert payouts.import_orders(b"\xff\xfe junk", ["UAE"])[1] == ["The file isn't a UTF-8 CSV."]


def test_a_closed_month_cannot_change():
    rider = world()
    payouts.import_orders(csv("rider@example.com,2026-11-02,100"), ["UAE"])
    period = payout_for(rider, date(2026, 11, 1)).period
    payouts.close(period)
    imported, problems = payouts.import_orders(csv("rider@example.com,2026-11-03,100"), ["UAE"])
    assert imported == 0 and "closed" in problems[0]
    assert payouts.calculate(period) == "This period is closed. Its figures can't change."
    assert payout_for(rider, date(2026, 11, 1)).orders == 100


def test_operator_imports_closes_and_only_then_the_rider_sees_their_ledger(app, client):
    rider = world()
    other = make_rider("Other Rider")
    make_user("other@example.com", rider=other)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post("/operator/pay", content_type="multipart/form-data", data={
        "file": (__import__("io").BytesIO(csv(*month_of("rider@example.com", "2026-11", 500), "other@example.com,2026-11-02,123")), "orders.csv")})
    assert "Every line imported" in page.get_data(as_text=True)
    period = payout_for(rider, date(2026, 11, 1)).period

    client.post("/logout")
    login(client, "rider@example.com")
    assert "No pay to show yet" in client.get("/me/").get_data(as_text=True)  # open month: not shown

    client.post("/logout")
    login(client, "op@example.com")
    assert "This can't be undone." in client.get(f"/operator/pay/{period.id}/close").get_data(as_text=True)
    client.post(f"/operator/pay/{period.id}/close")

    client.post("/logout")
    login(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "November 2026" in home and "AED 4,500.00" in home and "Onboarding cost recovery (2 of 12)" in home and "AED 3,990.00" in home
    assert "1,107.00" not in home  # the other rider's 123 orders x 9


def test_pay_pages_are_scoped_to_the_operators_markets(client):
    ksa_period = PayoutPeriod(market="KSA", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
    db.session.add(ksa_period)
    db.session.commit()
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/pay/{ksa_period.id}").status_code == 404
    assert client.post(f"/operator/pay/{ksa_period.id}/close").status_code == 404
    assert "November 2026" not in client.get("/operator/pay").get_data(as_text=True)


def test_a_month_without_a_rate_is_reported_and_later_months_still_calculate():
    rider = world()
    db.session.execute(sa.update(RateCard).values(effective_from=date(2026, 12, 1)))
    db.session.commit()
    imported, problems = payouts.import_orders(csv("rider@example.com,2026-11-02,10", "rider@example.com,2026-12-02,10"), ["UAE"])
    assert imported == 2 and problems == ["No rate card covers November 2026, so it wasn't calculated."]
    assert payout_for(rider, date(2026, 11, 1)) is None and payout_for(rider, date(2026, 12, 1)).gross == Decimal("90.00")
