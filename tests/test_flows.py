"""Version 2 through the pages: two-person payroll, gates on the roster, orders and fines imports, loans, migration dry run."""

from datetime import date, datetime, timedelta
from decimal import Decimal as D

import re
import sqlalchemy as sa

from app import fleet, pay
from app.models import (AuditEvent, Asset, Client, ClientOrder, DailyActivity, Document, DocumentType, Grievance, LiabilityItem, Payout, PayoutPeriod,
                        RateCard, Rider, RiderClient, RosterShift, TrafficFine, User, db, today)

from .conftest import login, make_rider, make_user


def setup_pay(rider_status="active"):
    client = Client(market="UAE", name="Test Client", pay_frequency="weekly", working_days_week=6)
    db.session.add(client)
    db.session.flush()
    db.session.add(RateCard(market="UAE", client_id=client.id, name="Flat", mode="biker", effective_from=date(2026, 1, 1),
                            status="active", per_order_rate=D("10.00")))
    rider = make_rider("Paid Rider")
    rider.status, rider.staff_id, rider.platform_id = rider_status, "FH-0001", "DA-1"
    rider.iban = "AE070331234567890123456"  # fake
    rider.client_links = [RiderClient(client_id=client.id, store="S1")]
    db.session.commit()
    return client, rider


def finance(email):
    user = make_user(email)
    user.team = "finance"
    db.session.commit()
    return user


def test_a_run_needs_a_second_finance_user_and_is_final_when_paid(app, client):
    shop, rider = setup_pay()
    monday = today() - timedelta(days=today().weekday() + 7)
    db.session.add(DailyActivity(rider_id=rider.id, client_id=shop.id, store="S1", work_date=monday, orders_count=20, login_minutes=480))
    db.session.add(LiabilityItem(market="UAE", rider_id=rider.id, head_code="penalty", description="Late bag", original_amount=D(30),
                                 outstanding=D(30), start_date=monday))
    maker, checker = finance("maker@example.com"), finance("checker@example.com")
    db.session.commit()
    period = pay.period_for("UAE", "weekly", monday)
    db.session.commit()

    login(client, "maker@example.com")
    client.post(f"/operator/pay/{period.id}/calculate")
    client.post(f"/operator/pay/{period.id}/approve")
    db.session.refresh(period)
    assert period.state == "calculated"  # the maker can't approve their own run
    assert client.get(f"/operator/pay/{period.id}/bank.csv").status_code == 404  # no bank file before approval

    other = app.test_client()
    login(other, "checker@example.com")
    other.post(f"/operator/pay/{period.id}/approve")
    db.session.refresh(period)
    assert period.state == "approved" and period.approved_by == checker.id
    run_page = other.get(f"/operator/pay/{period.id}").get_data(as_text=True)
    assert re.search(r'<td class="num">20<span class="on-phone"> orders</span></td>\s*<td class="num p2">200.00</td>', run_page)  # the rider's orders beside the pay for them
    assert "<dt>Orders</dt><dd>20</dd>" in run_page and "AED 200.00" in run_page  # the run's orders, and the money for them (20 x 10.00)
    assert '<td class="num">20</td>' in other.get("/operator/pay").get_data(as_text=True)
    bank = other.get(f"/operator/pay/{period.id}/bank.csv").get_data(as_text=True)
    assert "FH-0001" in bank and "190.00" in bank  # 20 x 10.00; a penalty is capped at 5% of the wage, so 10 of the 30
    other.post(f"/operator/pay/{period.id}/paid")
    db.session.expire_all()
    assert db.session.scalar(sa.select(LiabilityItem.outstanding)) == D(20)  # the rest is carried to the next pay
    payout = db.session.scalar(sa.select(Payout))
    page = other.get(f"/operator/payouts/{payout.id}").get_data(as_text=True)
    assert "200.00" in page and "190.00" in page and "Late bag" in page and "carried to next pay" in page
    assert maker.id != checker.id


def test_only_the_mega_operator_may_prepare_and_approve_a_run_alone(client):
    setup_pay()
    monday = today() - timedelta(days=today().weekday() + 7)
    admin = make_user("admin@example.com")
    admin.team = "admin"  # an operator admin can do anything Finance can, but is still one person
    mega = make_user("mega@example.com")
    mega.is_super = True
    period = pay.period_for("UAE", "weekly", monday)
    db.session.commit()
    login(client, "admin@example.com")
    client.post(f"/operator/pay/{period.id}/calculate")
    client.post(f"/operator/pay/{period.id}/approve")
    db.session.refresh(period)
    assert period.state == "calculated"
    client.post("/logout")
    login(client, "mega@example.com")
    client.post(f"/operator/pay/{period.id}/calculate")
    client.post(f"/operator/pay/{period.id}/approve")
    db.session.refresh(period)
    assert period.state == "approved" and period.prepared_by == period.approved_by == mega.id
    assert db.session.scalar(sa.select(AuditEvent).where(AuditEvent.event == "payroll_self_approved")) is not None


def test_a_run_cant_be_approved_while_its_hours_disagree(app, client):
    shop, rider = setup_pay()
    monday = today() - timedelta(days=today().weekday() + 7)
    day = DailyActivity(rider_id=rider.id, client_id=shop.id, store="S1", work_date=monday, orders_count=20, login_minutes=480,
                        client_minutes=600, reconciliation="flagged")
    other = Client(market="UAE", name="Monthly Client", pay_frequency="monthly")  # another cycle's disagreement doesn't count
    db.session.add_all([day, other])
    db.session.flush()
    db.session.add(DailyActivity(rider_id=rider.id, client_id=other.id, work_date=monday, login_minutes=480, reconciliation="flagged"))
    finance("maker@example.com"), finance("checker@example.com")
    period = pay.period_for("UAE", "weekly", monday)
    db.session.commit()
    login(client, "maker@example.com")
    client.post(f"/operator/pay/{period.id}/calculate")
    checker = app.test_client()
    login(checker, "checker@example.com")
    page = checker.post(f"/operator/pay/{period.id}/approve", follow_redirects=True).get_data(as_text=True)
    db.session.refresh(period)
    assert period.state == "calculated" and "1 day where the client" in page

    checker.post(f"/operator/attendance/{day.id}/dispute")
    db.session.refresh(period)
    assert period.stale  # the dispute adds a flag, so the run must be recalculated before anyone approves it
    client.post(f"/operator/pay/{period.id}/calculate")
    checker.post(f"/operator/pay/{period.id}/approve")
    db.session.refresh(period)
    assert period.state == "approved"


def test_new_orders_make_a_calculated_run_out_of_date_and_only_billable_orders_count(client):
    shop, rider = setup_pay()
    finance("maker@example.com")
    day = today() - timedelta(days=today().weekday() + 7)
    period = pay.period_for("UAE", "weekly", day)
    pay.calculate(period)
    login(client, "maker@example.com")
    csv = ("order_id,order_date,status,da_id,billing_mode\n"
           f"O1,{day},COMPLETED,DA-1,Biker\nO1,{day},COMPLETED,DA-1,Biker\nO2,{day},CANCELLED,DA-1,Biker\n"
           f"O3,{day},RTO_DELIVERED,DA-1,Biker\nO4,{day},COMPLETED,,Biker\nO5,{day},COMPLETED,DA-9,Biker\n")
    from io import BytesIO
    client.post("/operator/imports/orders", data={"client": str(shop.id), "store": "S1", "file": (BytesIO(csv.encode()), "o.csv")},
                content_type="multipart/form-data")
    db.session.expire_all()
    assert db.session.scalar(sa.select(sa.func.count(ClientOrder.id))) == 2  # O1 once, O3; not cancelled, unassigned or unknown
    assert db.session.scalar(sa.select(DailyActivity.orders_count)) == 2
    assert db.session.get(PayoutPeriod, period.id).stale


def test_an_expired_visa_keeps_a_rider_off_the_roster_until_overridden(client):
    _, rider = setup_pay()
    visa = DocumentType(market="UAE", name="Visa")
    db.session.add(Document(rider=rider, document_type=visa, document_number="TEST-V", issue_date=date(2024, 1, 1),
                            expiry_date=today() - timedelta(days=1)))
    admin = make_user("op@example.com")
    db.session.commit()
    login(client, "op@example.com")
    day = today() + timedelta(days=1)
    page = client.post("/operator/roster/shifts", data={"store": "S1", "rider": str(rider.id), "shift_date": day.isoformat(),
                                                        "start": "08:00", "end": "17:00"}, follow_redirects=True)
    assert "can&#39;t take a slot" in page.get_data(as_text=True)
    assert db.session.scalar(sa.select(sa.func.count(RosterShift.id))) == 0
    client.post(f"/operator/riders/{rider.id}/override", data={"override-condition": "visa_expired",
                                                               "override-reason": "Renewal stamped, card coming",
                                                               "override-until": (today() + timedelta(days=7)).isoformat()})
    client.post("/operator/roster/shifts", data={"store": "S1", "rider": str(rider.id), "shift_date": day.isoformat(),
                                                 "start": "08:00", "end": "17:00"})
    assert db.session.scalar(sa.select(RosterShift.rider_id)) == rider.id
    assert admin.team == "admin"


def test_the_gate_names_the_condition_that_blocks_or_warns_not_just_the_first_one(app):
    from app import compliance
    from app.models import ComplianceCase, PerformanceFlag
    _, rider = setup_pay()  # a biker
    eid, licence = DocumentType(market="UAE", name="Emirates ID"), DocumentType(market="UAE", name="Driving licence")
    for kind in (eid, licence):
        db.session.add(Document(rider=rider, document_type=kind, document_number="TEST-1", issue_date=date(2024, 1, 1),
                                expiry_date=today() - timedelta(days=1)))
    db.session.add(PerformanceFlag(rider_id=rider.id, flag="Slow"))
    db.session.commit()
    gate = compliance.gate_of(rider)  # Emirates ID warns, licence closes vehicle slots only, low performance warns
    assert gate.roster == "warn" and gate.vehicle == "block" and gate.label == "Blocked from vehicle"
    assert gate.warn_why == "Emirates ID expired" and gate.block_why == "Driving licence expired"
    db.session.add(ComplianceCase(market="UAE", workflow="acc", title="Accident", rider=rider, status="open"))
    db.session.commit()
    gate = compliance.gate_of(rider)
    assert gate.label == "Blocked: accident open"  # the accident blocks; the Emirates ID before it only warns


def test_a_fine_matches_whoever_held_the_plate_that_minute(app):
    from app.models import VehicleAssignment, utcnow
    a, b = make_rider("First"), make_rider("Second")
    bike = Asset(market="UAE", type="bike", identifier="TEST-1")
    db.session.add(bike)
    db.session.flush()
    fleet.hand_over(bike, a.id)
    db.session.scalar(sa.select(VehicleAssignment)).assigned_at = utcnow() - timedelta(hours=3)  # a took it 3 hours ago
    fleet.hand_over(bike, b.id)  # and handed it to b now
    db.session.commit()
    local = fleet.to_local(utcnow(), "UAE")  # the fines file prints Dubai time
    rows = [("F1", local - timedelta(hours=1)), ("F2", local - timedelta(hours=5)), ("F3", local + timedelta(minutes=5))]
    data = "fine_number,plate,fine_at,amount\n" + "".join(f"{n},TEST-1,{t:%Y-%m-%d %H:%M},400\n" for n, t in rows) + "F1,TEST-1,2026-01-01 10:00,1\n"
    counts, _ = fleet.import_fines("UAE", data.encode())
    db.session.commit()
    fines = {f.fine_number: f for f in db.session.scalars(sa.select(TrafficFine))}
    assert counts["duplicates"] == 1
    assert fines["F1"].rider_id == a.id  # a held it then, though the bike has moved on
    assert fines["F3"].rider_id == b.id
    assert fines["F2"].status == "unmatched" and fines["F2"].rider_id is None  # before anyone held it


def test_a_loan_needs_written_consent(client):
    rider = make_rider()
    make_user("op@example.com")
    login(client, "op@example.com")
    data = {"head": "loan", "description": "Licence loan", "amount": "3000", "monthly_instalment": "250",
            "start_date": today().isoformat(), "moratorium_days": "30"}
    assert "written consent" in client.post(f"/operator/riders/{rider.id}/liabilities", data=data).get_data(as_text=True)
    assert db.session.scalar(sa.select(LiabilityItem)) is None
    client.post(f"/operator/riders/{rider.id}/liabilities", data=data | {"consent_on_file": "y"})
    assert db.session.scalar(sa.select(LiabilityItem)).outstanding == D(3000)


def test_bulk_onboarding_saves_nothing_until_the_dry_run_is_clean(client):
    make_rider("Existing").phone = "+971 50 000 0001"
    db.session.commit()
    make_user("op@example.com")
    login(client, "op@example.com")
    from io import BytesIO
    csv = ("staff_id,full_name,nationality,mode,phone\nFH-0500,New One,Nepal,biker,+971 50 000 0002\n"
           "FH-0501,Dupe,Nepal,biker,+971 50 000 0001\n")

    def send(save):
        return client.post("/operator/riders/import", data={"kind": "riders", "file": (BytesIO(csv.encode()), "r.csv"),
                                                            **({"save": "yes"} if save else {})}, content_type="multipart/form-data")
    assert "same staff ID, phone or national ID" in send(False).get_data(as_text=True)
    send(True)
    assert db.session.scalar(sa.select(sa.func.count(Rider.id))) == 1  # the duplicate blocks the whole file
    csv = csv.splitlines()[0] + "\n" + csv.splitlines()[1] + "\n"
    send(True)
    assert db.session.scalar(sa.select(Rider.full_name).where(Rider.staff_id == "FH-0500")) == "New One"


def test_an_operator_logs_a_riders_question_and_answers_it(client):
    rider = make_rider()
    make_user("op@example.com")
    login(client, "op@example.com")
    assert "Log a question" in client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    client.post(f"/operator/riders/{rider.id}/question", data={"category": "pay", "subject": "Bonus missing", "message": "Six days."})
    question = db.session.scalar(sa.select(Grievance))
    assert question.rider_id == rider.id and question.status == "open"
    assert "Bonus missing" in client.get("/operator/").get_data(as_text=True)  # on the Home queue
    client.post(f"/operator/grievances/{question.id}", data={"reply": "Added to next week."})
    db.session.refresh(question)
    assert question.status == "resolved" and question.reply == "Added to next week."
    assert db.session.scalar(sa.select(User.team).where(User.email == "op@example.com")) == "admin"
