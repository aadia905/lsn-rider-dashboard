"""The payroll register export, and Start a case from a rider's page."""

from datetime import timedelta
from decimal import Decimal as D

from app import pay
from app.models import Client, DailyActivity, RateCard, RiderClient, db, today

from .conftest import login, make_rider, make_user


def setup():
    c = Client(market="UAE", name="Shop", pay_frequency="weekly", working_days_week=6)
    db.session.add(c)
    db.session.flush()
    db.session.add(RateCard(market="UAE", client_id=c.id, name="Flat", mode="biker", effective_from=today() - timedelta(days=60),
                            status="active", per_order_rate=D("10.00"), attendance_incentive=D("50"), attendance_target_days=6))
    rider = make_rider("Earning Rider")
    rider.staff_id, rider.status = "FH-0100", "active"
    rider.client_links = [RiderClient(client_id=c.id, store="S1")]
    start, _ = pay.period_bounds("weekly", today())
    db.session.add(DailyActivity(rider_id=rider.id, client_id=c.id, store="S1", work_date=start, orders_count=20, login_minutes=300))
    db.session.commit()
    return c, rider


def test_the_register_exports_without_bank_details_and_start_a_case_picks_the_rider(app, client):
    c, rider = setup()
    rider.iban = "AE070331234567890123456"
    op = make_user("ops@example.com")
    op.team = "finance"
    db.session.commit()
    period = pay.period_for("UAE", "weekly", today() - timedelta(days=7))
    db.session.add(DailyActivity(rider_id=rider.id, client_id=c.id, store="S1", work_date=period.start_date, orders_count=5,
                                 login_minutes=60))
    db.session.commit()
    pay.calculate(period, op.id)
    db.session.commit()
    login(client, "ops@example.com")
    csv_text = client.get(f"/operator/pay/{period.id}/register.csv").get_data(as_text=True)
    assert csv_text.splitlines()[0].startswith("staff_id,fixed,per_order_and_fuel") and "FH-0100" in csv_text
    assert "AE07" not in csv_text

    page = client.get(f"/operator/riders/cases?wf=acc&rider={rider.id}").get_data(as_text=True)
    assert f'<option selected value="{rider.id}">' in page
