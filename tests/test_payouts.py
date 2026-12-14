"""Payout maths (salary minus a recovery split over 12 months), closing a month, and who sees which ledger."""

from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import payouts
from app.models import Payout, PayoutPeriod, Rider, db, today

from .conftest import login, make_rider, make_user


@pytest.fixture(autouse=True)
def _app_context(app):
    yield


def world(salary="4500.00", period="monthly", recovery="6120.00", start=date(2026, 10, 1)):
    rider = make_rider()
    rider.status, rider.salary, rider.salary_period = "active", Decimal(salary), period
    rider.recovery_amount, rider.recovery_start = (Decimal(recovery), start) if recovery else (None, None)
    make_user("rider@example.com", rider=rider)
    db.session.commit()
    return rider


def payout_for(rider, month):
    return db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id, PayoutPeriod.start_date == month))


def calc(month):
    period = payouts.period_for("UAE", month)
    assert payouts.calculate(period) is None
    return period


def test_salary_minus_named_recovery_is_net():
    rider = world()
    calc(date(2026, 11, 1))
    p = payout_for(rider, date(2026, 11, 1))
    assert p.gross == Decimal("4500.00")
    assert [(d.name, d.amount) for d in p.deductions] == [("Onboarding cost recovery (2 of 12)", Decimal("510.00"))]
    assert p.net == Decimal("3990.00")


def test_a_yearly_salary_is_paid_in_twelfths():
    rider = world(salary="50000.00", period="yearly", recovery=None)
    calc(date(2026, 11, 1))
    assert payout_for(rider, date(2026, 11, 1)).gross == Decimal("4166.67")


def test_recovery_adds_up_exactly_and_stops_after_twelve():
    rider = world(recovery="1000.00", start=date(2026, 1, 1))  # 1000 / 12 = 83.33..., the last takes the remainder
    amounts = [payouts.instalment(rider, payouts.period_for("UAE", date(2026 + (m - 1) // 12, (m - 1) % 12 + 1, 1))) for m in range(1, 14)]
    assert [a[1] for a in amounts[:11]] == [Decimal("83.33")] * 11
    assert amounts[11] == ("Onboarding cost recovery (12 of 12)", Decimal("83.37"))
    assert sum(a[1] for a in amounts[:12]) == Decimal("1000.00")
    assert amounts[12] is None
    assert payouts.instalment(rider, payouts.period_for("UAE", date(2025, 12, 1))) is None  # nothing before the start


def test_only_active_riders_with_a_salary_are_paid():
    world()
    db.session.add_all([make_rider("No Salary"), make_rider("Gone Rider")])
    gone = db.session.scalar(sa.select(Rider).where(Rider.full_name == "Gone Rider"))
    gone.status, gone.salary = "inactive", Decimal("4000")
    db.session.commit()
    period = calc(date(2026, 11, 1))
    assert db.session.scalar(sa.select(sa.func.count()).where(Payout.period_id == period.id)) == 1


def test_a_raise_changes_open_months_but_never_a_closed_one():
    rider = world()
    november = calc(date(2026, 11, 1))
    payouts.close(november)
    rider.salary = Decimal("5000.00")
    db.session.commit()
    assert payouts.calculate(november) == "This period is closed. Its figures can't change."
    calc(date(2026, 12, 1))
    assert payout_for(rider, date(2026, 11, 1)).gross == Decimal("4500.00")
    assert payout_for(rider, date(2026, 12, 1)).gross == Decimal("5000.00")


def test_operator_sets_pay_calculates_closes_and_only_then_the_rider_sees_it(client):
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    other = make_rider("Other Rider")
    other.status, other.salary = "active", Decimal("1234.00")
    make_user("op@example.com", role="operator")
    db.session.commit()
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/edit", data={
        "full_name": rider.full_name, "market": "UAE", "nationality": rider.nationality, "status": "active",
        "salary": "54000", "salary_period": "yearly", "recovery_amount": "1200"})
    db.session.refresh(rider)
    assert (rider.salary, rider.salary_period, rider.recovery_start) == (Decimal("54000.00"), "yearly", today().replace(day=1))
    page = client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    assert "AED 54,000.00 yearly (AED 4,500.00 a month)" in page and "AED 100.00 a month from" in page
    assert 'value="54000.00"' in client.get(f"/operator/riders/{rider.id}/edit").get_data(as_text=True)  # a raise starts from here
    client.post("/operator/pay")
    period = payout_for(rider, today().replace(day=1)).period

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
    assert "AED 4,500.00" in home and "Onboarding cost recovery (1 of 12)" in home and "AED 4,400.00" in home
    assert "1,234.00" not in home  # the other rider's salary


def test_clearing_the_recovery_clears_its_start(client):
    rider = world()
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/edit", data={
        "full_name": rider.full_name, "market": "UAE", "nationality": rider.nationality, "status": "active",
        "salary": "4500", "salary_period": "monthly", "recovery_amount": ""})
    db.session.refresh(rider)
    assert (rider.recovery_amount, rider.recovery_start) == (None, None)


def test_pay_pages_are_scoped_to_the_operators_markets(client):
    ksa_period = PayoutPeriod(market="KSA", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
    db.session.add(ksa_period)
    db.session.commit()
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/pay/{ksa_period.id}").status_code == 404
    assert client.post(f"/operator/pay/{ksa_period.id}/close").status_code == 404
    assert "November 2026" not in client.get("/operator/pay").get_data(as_text=True)
