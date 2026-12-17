"""The WPS salary file: EDR lines for riders with every code, an SCR control line, the rest listed and left out."""

from datetime import datetime, timedelta

from app import pay, settings, wps
from app.models import DailyActivity, LeaveRequest, RiderClient, db, today

from .conftest import login, make_rider, make_user
from .test_rider_earnings import setup


def test_the_sif_file_pays_riders_with_codes_and_lists_the_rest(app, client):
    c, rider = setup()
    rider.iban, rider.wps_person_id, rider.bank_routing_code = "AE070331234567890123456", "12345678901234", "000000001"
    other = make_rider("No Codes")
    other.staff_id, other.status, other.iban = "FH-0101", "active", "AE070331234567890123457"
    other.client_links = [RiderClient(client_id=c.id, store="S1")]
    op = make_user("fin@example.com", role="operator")
    op.team = "finance"
    period = pay.period_for("UAE", "weekly", today() - timedelta(days=7))
    for r in (rider, other):
        db.session.add(DailyActivity(rider_id=r.id, client_id=c.id, store="S1", work_date=period.start_date, orders_count=5, login_minutes=60))
    db.session.add(LeaveRequest(rider_id=rider.id, start_date=period.start_date + timedelta(days=2),
                                end_date=period.end_date + timedelta(days=3), status="approved"))
    db.session.commit()
    pay.calculate(period, op.id)
    period.state = "approved"
    db.session.commit()

    login(client, "fin@example.com")
    page = client.get(f"/operator/pay/{period.id}").get_data(as_text=True)
    assert "13-digit MOHRE establishment ID" in page and "No MOHRE person code" in page
    assert client.get(f"/operator/pay/{period.id}/wps.sif").status_code == 302  # no company IDs yet

    settings.put("UAE", "wps_employer_id", "0000000000001")
    settings.put("UAE", "wps_bank_code", "000000009")
    db.session.commit()
    got = client.get(f"/operator/pay/{period.id}/wps.sif")
    assert got.status_code == 200 and "attachment; filename=0000000000001" in got.headers["Content-Disposition"]
    edr, scr = got.get_data(as_text=True).strip().split("\r\n")
    assert edr == (f"EDR,12345678901234,000000001,AE070331234567890123456,{period.start_date},{period.end_date},7,"
                   "0.00,50.00,5")  # 5 orders x 10.00, all variable; leave days 3-7 of the week
    assert scr.startswith("SCR,0000000000001,000000009,") and scr.endswith(f",{period.end_date:%m%Y},1,50.00,AED,PAY {period.start_date:%Y%m%d}")

    sif = wps.build(period, datetime(2026, 12, 17, 9, 5))
    assert sif.name == "0000000000001261217090500.SIF" and [why for _, why in sif.left_out] == ["No MOHRE person code"]


def test_company_codes_must_be_the_right_length(app, client):
    op = make_user("fin@example.com", role="operator")
    op.team = "finance"
    db.session.commit()
    login(client, "fin@example.com")
    client.post("/operator/pay/deductions", data={"net_floor_monthly": "500", "deduction_total_pct": "50", "wps_employer_id": "123",
                                                  "wps_bank_code": "000000001"})
    assert settings.get("UAE", "wps_employer_id") == ""
