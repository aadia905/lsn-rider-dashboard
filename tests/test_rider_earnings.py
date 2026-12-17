"""The rider's live earnings and incentive progress, instant withdrawal netted next run, the register export, Start a case."""

from datetime import timedelta
from decimal import Decimal as D

import sqlalchemy as sa

from app import pay
from app.models import Client, DailyActivity, LiabilityItem, PayoutPeriod, RateCard, RiderClient, db, today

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
    make_user("earner@example.com", rider=rider)
    db.session.commit()
    return c, rider


def test_a_rider_sees_this_cycle_so_far_with_progress_and_can_draw_half(app, client):
    c, rider = setup()
    login(client, "earner@example.com")
    page = client.get("/me/pay").get_data(as_text=True)
    assert "this week so far" in page and "200.00" in page and "1 of 6 days" in page
    assert "up to <strong>AED 100.00</strong>" in page  # half of the 200 earned so far

    too_much = client.post("/me/pay", data={"amount": "150"})
    assert too_much.status_code == 422 and "up to AED 100.00" in too_much.get_data(as_text=True)
    assert client.post("/me/pay", data={"amount": "80"}).status_code == 302
    advance = db.session.scalar(sa.select(LiabilityItem).where(LiabilityItem.head_code == "advance"))
    assert advance.outstanding == D("80") and advance.consent_on_file
    assert pay.advance_available(rider, pay.earnings_so_far(rider, today())) == D("20.00")  # 100 less what was drawn

    period = pay.period_for("UAE", "weekly", today())
    db.session.commit()
    payout = pay.pay_rider(rider, period, {h.code: h for h in pay.heads("UAE")}, type("G", (), {"payout": "paid"})())
    taken = {d.head_code: d.amount for d in payout.deductions}
    assert taken["advance"] == D("80.00") and payout.net == D("120.00")  # netted first, in full


def test_the_register_exports_without_bank_details_and_start_a_case_picks_the_rider(app, client):
    c, rider = setup()
    rider.iban = "AE070331234567890123456"
    op = make_user("ops@example.com", role="operator")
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

    page = client.get(f"/operator/compliance?wf=acc&rider={rider.id}").get_data(as_text=True)
    assert f'<option selected value="{rider.id}">' in page
