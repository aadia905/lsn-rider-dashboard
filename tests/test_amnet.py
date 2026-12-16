"""The AMNET sheet: several clients per rider, weekly cycles, fixed salary and incentives, the deductions engine
(priority, caps, net-pay floor, carry-forward, loans with a moratorium), imports and the API, fines matched through
the vehicle log, roster gating, renewal tasks, blocking, absconding, write-offs, exits, the bank file and the rider app.
Every name, number and rate here is invented."""

import io
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import imports, ledger, payouts, settings, workflows
from app.models import (Advance, ApiKey, Asset, Client, DailyOrders, Document, DocumentType, Grievance, Incident, Leave, LiabilityAdjustment, Loan, Payout,
                        RateCard, Rider, RiderDeduction, RiderLocation, RosterShift, Task, TrafficFine, User, VehicleAssignment, assign_vehicle,
                        db, set_clients, today, utcnow)

from .conftest import login, make_rider, make_user, numbered, rule

NOV = date(2026, 11, 1)


@pytest.fixture(autouse=True)
def _app_context(app):
    yield


def flat_card(client, rate="10.00", fixed="0", mg="0", days=0, store=None, incentives=()):
    rules = [rule("per_order", "Orders", rate=rate)] + ([rule("fixed", "Fixed salary", amount=fixed)] if Decimal(fixed) else [])
    rules += [rule("incentive", n, amount=a, **{k: str(v) for k, v in (("min_orders", o), ("min_days", d)) if v is not None})
              for n, o, d, a in incentives]
    card = RateCard(market=client.market, client=client, mode="biker", effective_from=date(2026, 1, 1), currency="AED", store=store,
                    minimum_guarantee=Decimal(mg), mg_min_days=days, rules=numbered(rules))
    db.session.add(card)
    db.session.commit()
    return card


def active(*clients, name="Test Rider", stores=None) -> Rider:
    rider = make_rider(name)
    rider.status, rider.mode = "active", "biker"
    set_clients(rider, list(clients), stores)
    db.session.commit()
    return rider


def work(rider, client, start, days, orders):
    db.session.add_all(DailyOrders(rider_id=rider.id, client_id=client.id, order_date=start + timedelta(days=i), orders=orders)
                       for i in range(days))
    db.session.commit()


def payout(rider, period) -> Payout:
    return db.session.scalar(sa.select(Payout).where(Payout.rider_id == rider.id, Payout.period_id == period.id))


def no_floor(market="UAE"):
    settings.put(market, "net_pay_floor", "0")
    db.session.commit()


# --- Pay -----------------------------------------------------------------------------------------------

def test_one_payslip_split_by_client_and_weekly_clients_paid_weekly():
    a, b = Client(market="UAE", name="A"), Client(market="UAE", name="B")
    weekly = Client(market="UAE", name="W", frequency="weekly")
    for c in (a, b, weekly):
        flat_card(c, "10.00")
    rider = active(a, b, weekly)
    work(rider, a, NOV, 10, 10)       # 100 orders
    work(rider, b, NOV + timedelta(days=10), 5, 10)  # 50 orders
    work(rider, weekly, date(2026, 11, 2), 3, 20)   # Monday 2 Nov: 60 orders in that week
    month = payouts.period_for("UAE", NOV)
    payouts.calculate(month)
    slip = payout(rider, month)
    assert sorted((l.client.name, l.orders, l.amount) for l in slip.lines) == [("A", 100, Decimal("1000.00")), ("B", 50, Decimal("500.00"))]
    assert slip.gross == Decimal("1500.00")
    week = payouts.period_for("UAE", date(2026, 11, 4), "weekly")
    assert (week.start_date, week.end_date, week.label) == (date(2026, 11, 2), date(2026, 11, 8), "Week of 02 Nov 2026")
    payouts.calculate(week)
    assert [(l.client.name, l.amount) for l in payout(rider, week).lines] == [("W", Decimal("600.00"))]


def test_fixed_salary_less_unpaid_leave_plus_incentives_and_store_cards_win():
    a = Client(market="UAE", name="A")
    flat_card(a, "2.00", fixed="3000", incentives=[("400 orders", 400, None, "250"), ("Full month", None, 28, "100")])
    flat_card(a, "5.00", store="Store 7")
    rider = active(a)
    work(rider, a, NOV, 20, 20)  # 400 orders in 20 days: the orders incentive, not the attendance one
    db.session.add(Leave(rider_id=rider.id, start_date=date(2026, 11, 21), end_date=date(2026, 11, 23), status="approved", paid=False))
    db.session.commit()
    month = payouts.period_for("UAE", NOV)
    payouts.calculate(month)
    line = payout(rider, month).lines[0]
    # 3 unpaid days of 30 off the fixed salary: 2,700; 400 x 2.00 = 800; incentive 250
    assert line.rule_detail == [{"label": "Orders", "amount": "800.00"}, {"label": "Fixed salary", "amount": "2700.00"},
                                {"label": "400 orders", "amount": "250.00"}, {"label": "Full month", "amount": "0.00"}]
    assert line.amount == Decimal("3750.00")
    set_clients(rider, [a], {a.id: "Store 7"})
    db.session.commit()
    payouts.calculate(month)
    assert payout(rider, month).lines[0].amount == Decimal("2000.00")  # the store's own card: 400 x 5.00


def test_deductions_by_priority_cap_and_floor_carry_forward_into_the_next_cycle():
    a = Client(market="UAE", name="A")
    flat_card(a, "10.00")
    rider = active(a)
    heads = {h.name: h for h in ledger.heads("UAE")}
    heads["Accommodation"].cap = Decimal("300")
    rider.deductions = [RiderDeduction(name="Accommodation", head_id=heads["Accommodation"].id, amount=Decimal("400")),
                        RiderDeduction(name="SIM", head_id=heads["SIM"].id, amount=Decimal("50"))]
    db.session.add(TrafficFine(market="UAE", fine_number="F1", plate="X1", offence_at=datetime(2026, 11, 5, 10), amount=Decimal("500"),
                               rider_id=rider.id, status="charged"))
    settings.put("UAE", "net_pay_floor", "500")
    work(rider, a, NOV, 10, 10)  # gross 1,000
    month = payouts.period_for("UAE", NOV)
    payouts.calculate(month)
    taken = {d.name: (d.owed, d.amount) for d in payout(rider, month).deductions}
    # 500 available above the floor: the fine first (priority 4) takes it all, then nothing for the rest
    assert taken["Traffic fine"] == (Decimal("500"), Decimal("500"))
    assert taken["Accommodation"] == (Decimal("400"), Decimal("0")) and taken["SIM"] == (Decimal("50"), Decimal("0"))
    assert payout(rider, month).net == Decimal("500.00")
    payouts.close(month)

    work(rider, a, date(2026, 12, 1), 30, 10)  # gross 3,000
    dec = payouts.period_for("UAE", date(2026, 12, 1))
    payouts.calculate(dec)
    taken = {d.name: (d.owed, d.amount) for d in payout(rider, dec).deductions}
    assert taken["Carried forward"] == (Decimal("450"), Decimal("450"))   # November's shortfall, first in line
    assert taken["Accommodation"] == (Decimal("400"), Decimal("300"))     # capped at 300 a cycle; 100 carries on
    assert "Traffic fine" not in taken                                    # paid off
    assert ledger.carried(rider.id) == Decimal("100")


def test_loan_waits_out_its_moratorium_then_instalments_until_repaid():
    a = Client(market="UAE", name="A")
    flat_card(a, "10.00")
    rider = active(a)
    no_floor()
    loan = Loan(rider_id=rider.id, name="Driving licence", principal=Decimal("6000"), start_date=date(2026, 11, 10), moratorium_days=30,
                instalment=Decimal("2500"))
    db.session.add(loan)
    db.session.commit()
    assert loan.first_deduction == date(2026, 12, 10)
    work(rider, a, NOV, 30, 20)
    nov = payouts.period_for("UAE", NOV)
    payouts.calculate(nov)
    assert not [d for d in payout(rider, nov).deductions if d.source.startswith("loan:")]  # still in the moratorium
    payouts.close(nov)
    for month in (date(2026, 12, 1), date(2027, 1, 1), date(2027, 2, 1)):
        work(rider, a, month, 28, 20)
        period = payouts.period_for("UAE", month)
        payouts.calculate(period)
        payouts.close(period)
    assert [d.amount for p in db.session.scalars(sa.select(Payout)) for d in p.deductions if d.source.startswith("loan:")] \
        == [Decimal("2500"), Decimal("2500"), Decimal("1000")]
    assert ledger.loan_outstanding(rider) == 0


def test_absconding_freezes_loans_and_a_write_off_needs_a_second_operator(client):
    rider = active(Client(market="UAE", name="A"))
    db.session.add(Loan(rider_id=rider.id, name="Deposit", principal=Decimal("900"), start_date=date(2026, 1, 1), moratorium_days=0,
                        instalment=Decimal("100")))
    user = make_user("rider@example.com", rider=rider)
    workflows.mark_absconded(rider)
    db.session.commit()
    assert (rider.status, user.active, rider.blocked_at is not None) == ("absconded", False, True)
    assert db.session.scalar(sa.select(Loan.status)) == "frozen" and ledger.outstanding(rider) == Decimal("900")

    first = make_user("op1@example.com", role="operator")
    make_user("op2@example.com", role="operator")
    login(client, "op1@example.com")
    client.post(f"/operator/riders/{rider.id}/adjust", data={"kind": "write_off", "amount": "900", "note": "Unreachable"})
    row = db.session.scalar(sa.select(LiabilityAdjustment))
    assert (row.status, row.requested_by) == ("pending", first.id)
    client.post(f"/operator/adjustments/{row.id}/approve")
    assert db.session.scalar(sa.select(LiabilityAdjustment.status)) == "pending"  # not by the one who asked
    client.post("/logout")
    login(client, "op2@example.com")
    client.post(f"/operator/adjustments/{row.id}/approve")
    db.session.refresh(row)
    assert row.status == "approved" and ledger.outstanding(rider) == 0
    with pytest.raises(sa.exc.IntegrityError):  # the database refuses it too
        db.session.add(LiabilityAdjustment(rider_id=rider.id, kind="write_off", amount=Decimal("1"), note="x", status="approved",
                                           requested_by=first.id, approved_by=first.id))
        db.session.commit()
    db.session.rollback()


def test_exit_settlement_nets_everything_and_goes_in_the_bank_file(client):
    a = Client(market="UAE", name="A")
    flat_card(a, "10.00")
    rider = active(a)
    rider.iban, rider.bank_name = "AE070331234567890123456", "Bank X (fake)"
    db.session.add(Loan(rider_id=rider.id, name="Visa", principal=Decimal("2000"), start_date=today(), moratorium_days=60,
                        instalment=Decimal("100")))
    db.session.commit()
    start = today().replace(day=1)
    work(rider, a, start, 1, 300)  # 3,000 on the first of the month
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/exit", data={"exit-exit_date": start.isoformat()})
    assert "finish the checklist" in client.post(f"/operator/riders/{rider.id}/settle", follow_redirects=True).get_data(as_text=True)
    client.post(f"/operator/riders/{rider.id}/exit", data={"checks-checks": ["vehicle", "sim", "uniform", "documents"], "save_checks": "1"})
    client.post(f"/operator/riders/{rider.id}/settle")
    db.session.refresh(rider)
    slip = db.session.scalar(sa.select(Payout).where(Payout.rider_id == rider.id))
    assert rider.status == "exited" and slip.final and slip.locked_at
    assert slip.net == slip.gross - Decimal("2000")  # the whole loan, moratorium or not, no floor
    page = client.get(f"/operator/pay/{slip.period_id}/bank").get_data(as_text=True)
    assert "•••• 3456" in page and "AE070331234567890123456" not in page  # masked on screen
    csv = client.post(f"/operator/pay/{slip.period_id}/bank.csv").get_data(as_text=True)
    assert "AE070331234567890123456" in csv and f"{slip.net:.2f}" in csv and "SETTLEMENT" in csv
    db.session.refresh(slip)
    assert slip.transfer_status == "sent"
    client.post(f"/operator/payouts/{slip.id}/transfer", data={"action": "rejected", "note": "IBAN closed"})
    db.session.refresh(slip)
    assert (slip.transfer_status, slip.transfer_note) == ("rejected", "IBAN closed")
    client.post(f"/operator/payouts/{slip.id}/transfer", data={"action": "pending", "note": "New IBAN"})
    db.session.refresh(slip)
    assert slip.transfer_status == "pending"  # back in the next bank file


# --- People and vehicles -----------------------------------------------------------------------------------

def test_staff_ids_per_market_and_phone_login(client):
    a, b, k = make_rider("A"), make_rider("B"), make_rider("K", market="KSA")
    assert (a.staff_id, b.staff_id, k.staff_id) == ("UAE-00001", "UAE-00002", "KSA-00001")
    a.phone = "+971 50 111 2222"
    make_user("a@example.com", rider=a)
    assert login(client, "971-50-111-2222").status_code == 302  # any spacing, same digits
    client.post("/logout")
    assert login(client, "+971 50 000 0000").status_code == 200  # no such phone: the form again


def test_fines_are_matched_to_whoever_had_the_plate_then():
    first, second = make_rider("First"), make_rider("Second")
    bike = Asset(market="UAE", type="bike", identifier="TEST1")
    db.session.add(bike)
    db.session.flush()
    db.session.add_all([VehicleAssignment(asset_id=bike.id, rider_id=first.id, start_at=datetime(2026, 11, 1, 8), end_at=datetime(2026, 11, 10, 18)),
                        VehicleAssignment(asset_id=bike.id, rider_id=second.id, start_at=datetime(2026, 11, 10, 18, 1))])
    db.session.commit()
    data = ("fine_number,plate,offence_at,amount\nF1,TEST1,2026-11-05 12:00,300\nF2,test1,2026-11-12 09:00,200\n"
            "F3,TEST1,2026-10-01 09:00,100\nF1,TEST1,2026-11-05 12:00,300\n").encode()
    loaded, problems = imports.run("fines", data, ["UAE"], None)
    assert loaded == 3 and "already loaded" in problems[0]
    got = {f.fine_number: (f.rider_id, f.status) for f in db.session.scalars(sa.select(TrafficFine))}
    assert got == {"F1": (first.id, "charged"), "F2": (second.id, "charged"), "F3": (None, "unmatched")}


def test_assigning_a_vehicle_closes_the_previous_holder():
    a, b = make_rider("A"), make_rider("B")
    bike = Asset(market="UAE", type="bike", identifier="TEST2")
    db.session.add(bike)
    db.session.commit()
    assign_vehicle(bike, a.id)
    db.session.commit()
    assign_vehicle(bike, b.id)
    db.session.commit()
    rows = db.session.scalars(sa.select(VehicleAssignment).order_by(VehicleAssignment.id)).all()
    assert [(r.rider_id, r.end_at is None) for r in rows] == [(a.id, False), (b.id, True)]


def visa_for(rider, expires):
    visa = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Visa")) or DocumentType(market="UAE", name="Visa")
    doc = Document(rider=rider, document_type=visa, document_number="201/2026/1234567", expiry_date=expires, issue_date=date(2024, 1, 1))
    db.session.add(doc)
    db.session.commit()
    return doc


def test_roster_gating_visa_licence_leave_and_service():
    rider = active(Client(market="UAE", name="A"))
    day = today()
    lic = DocumentType(market="UAE", name="Driving licence", for_mode="biker")
    db.session.add(Document(rider=rider, document_type=lic, document_number="1234567", expiry_date=day + timedelta(days=400)))
    bike = Asset(market="UAE", type="bike", identifier="TEST3", rider_id=rider.id)
    db.session.add(bike)
    db.session.commit()
    assert workflows.rosterable(rider, day) is None
    visa = visa_for(rider, day - timedelta(days=1))
    assert workflows.rosterable(rider, day) == "Visa expired"
    settings.put("UAE", "gate_expired_visa", "no")  # org-configurable
    assert workflows.rosterable(rider, day) is None
    settings.put("UAE", "gate_expired_visa", "yes")
    visa.expiry_date = day + timedelta(days=700)  # renewed: the gate lifts
    bike.service_booked_on = day
    assert workflows.rosterable(rider, day) == "Vehicle booked in for service"
    bike.service_booked_on = None
    db.session.add(Leave(rider_id=rider.id, start_date=day, end_date=day, status="approved"))
    assert workflows.rosterable(rider, day) == "On leave"
    assert workflows.rosterable(rider, day + timedelta(days=1)) is None  # back the day after
    rider.mode = "biker"
    db.session.execute(sa.delete(Document).where(Document.document_type_id == lic.id))
    assert "licence" in workflows.rosterable(rider, day + timedelta(days=1))


def test_a_shift_lasts_ten_hours_unless_the_operator_sets_an_end(client):
    rider = active(Client(market="UAE", name="A"))
    rider.mode = "cyclist"  # no licence needed to be rostered
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    day = today()
    url = f"/operator/roster?date={day}"
    client.post(url, data={f"start-{rider.id}": "16:30"})
    shift = db.session.scalar(sa.select(RosterShift))
    assert (shift.start_time, shift.end_time, shift.end_set) == (time(16, 30), time(2, 30), None)  # default 10 h, past midnight wraps
    client.post(url, data={f"start-{rider.id}": "09:00", f"end-{rider.id}": "15:00"})
    db.session.refresh(shift)
    assert (shift.start_time, shift.end_time) == (time(9), time(15))  # a set end wins
    client.post(url, data={f"start-{rider.id}": "09:00", f"end-{rider.id}": ""})
    db.session.refresh(shift)
    assert shift.end_time == time(19)  # cleared: back to 10 hours
    page = client.post(url, data={f"start-{rider.id}": "09:00", f"end-{rider.id}": "09:00"}).get_data(as_text=True)
    assert "can&#39;t be the start time" in page or "can't be the start time" in page
    db.session.refresh(shift)
    assert shift.end_time == time(19)  # nothing saved
    client.post(url, data={f"start-{rider.id}": "", f"end-{rider.id}": "15:00"})
    assert db.session.scalar(sa.select(RosterShift).where(RosterShift.shift_date == day)) is None  # no start = day off
    csv = (f"rider,date,start,end,break_minutes\n{rider.staff_id},{day + timedelta(days=1)},08:00,17:00,60\n"
           f"{rider.staff_id},{day + timedelta(days=2)},08:00,,\n").encode()
    assert imports.run("roster", csv, ["UAE"], None) == (2, [])  # break_minutes still accepted and ignored
    ends = [s.end_time for s in db.session.scalars(sa.select(RosterShift).order_by(RosterShift.shift_date))]
    assert ends == [time(17), time(18)]  # imported end kept; blank end = 10 hours


def test_renewal_tasks_open_at_t_minus_60_and_close_on_renewal(client):
    rider = active(Client(market="UAE", name="A"))
    old = visa_for(rider, today() + timedelta(days=59))
    workflows.sync_tasks("UAE")
    task = db.session.scalar(sa.select(Task))
    assert task.title.startswith("Renew") and task.status == "open"
    old.state = "superseded"
    visa_for(rider, today() + timedelta(days=730))
    workflows.sync_tasks("UAE")
    assert db.session.scalar(sa.select(Task.status)) == "done"

    # A renewal's cost becomes a loan on the rider.
    task2 = Task(market="UAE", rider_id=rider.id, kind="renewal", title="Renew Visa", due_date=today())
    db.session.add(task2)
    db.session.commit()
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/tasks/{task2.id}/done", data={"cost": "1200", "to_loan": "y", "instalment": "300", "moratorium_days": "30"})
    loan = db.session.scalar(sa.select(Loan))
    assert (loan.principal, loan.instalment, loan.moratorium_days) == (Decimal("1200"), Decimal("300"), 30)


def test_block_rules_only_where_blocking_is_on():
    rider = active(Client(market="UAE", name="A"))
    for i in range(3):
        db.session.add(TrafficFine(market="UAE", fine_number=f"B{i}", plate="X", offence_at=datetime.combine(today(), time(9)),
                                   amount=Decimal("100"), rider_id=rider.id, status="charged"))
    settings.put("UAE", "block_after_fines", "3")
    settings.put("UAE", "block_penalty", "50")
    db.session.commit()
    assert workflows.apply_block_rules("UAE") == (0, 0)  # blocking is off by default: engagement first
    settings.put("UAE", "blocking_enabled", "yes")
    assert workflows.apply_block_rules("UAE") == (1, 0)
    assert rider.blocked_by_rule and "3 traffic fines" in rider.blocked_reason
    assert [b[2] for b in ledger.balances(rider) if b[0] == "penalty"]


def test_absconding_suspects_have_no_login_and_no_contact():
    rider = active(Client(market="UAE", name="A"))
    work(rider, rider.clients[0], today() - timedelta(days=20), 1, 5)
    assert [r for r, _ in workflows.suspected_absconding("UAE")] == [rider]
    rider.last_contact_on = today()
    assert workflows.suspected_absconding("UAE") == []


# --- Imports, API, rider app, pages ---------------------------------------------------------------------------

def test_bulk_onboarding_and_orders_import_each_row_checked_alone():
    a = Client(market="UAE", name="A")
    db.session.add(a)
    db.session.commit()
    riders = ("full_name,market,nationality,clients,iban,phone\nNew One,UAE,Nepal,A,AE070331234567890123456,+971 50 123 4567\n"
              "Bad Row,UAE,Atlantis,,,\nOther,KSA,Nepal,,,\n").encode()
    loaded, problems = imports.run("riders", riders, ["UAE"], None)
    assert loaded == 1 and len(problems) == 2
    new = db.session.scalar(sa.select(Rider))
    assert (new.staff_id, [c.name for c in new.clients], new.iban) == ("UAE-00001", ["A"], "AE070331234567890123456")
    assert "AE07" not in db.session.execute(sa.text("select iban from rider")).scalar()  # encrypted at rest
    orders = f"rider,date,orders\n{new.staff_id},2026-11-02,12\n{new.staff_id},2026-11-02,14\nUAE-09999,2026-11-02,3\n".encode()
    loaded, problems = imports.run("orders", orders, ["UAE"], None)
    assert loaded == 2 and db.session.scalar(sa.select(DailyOrders.orders)) == 14  # re-importing a day replaces it
    assert "no rider" in problems[0]
    assert imports.template("fines").splitlines()[0] == "fine_number,plate,offence_at,amount,description"


def test_api_takes_a_bearer_key_for_its_market_only(client):
    a = Client(market="UAE", name="A")
    flat_card(a)
    rider = active(a)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post("/operator/integrations", data={"name": "Client A system", "market": "UAE", "kinds": ["orders", "locations"]}).get_data(as_text=True)
    token = page.split("<code>")[1].split("</code>")[0]
    client.post("/logout")
    body = f"rider,date,orders\n{rider.staff_id},2026-11-03,9\n"
    assert client.post("/api/v1/orders", data=body).status_code == 401
    assert client.post("/api/v1/orders", data=body, headers={"Authorization": "Bearer nope"}).status_code == 401
    ok = client.post("/api/v1/orders", data=body, headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.json == {"loaded": 1, "problems": []}
    assert client.post("/api/v1/riders", data=body, headers={"Authorization": f"Bearer {token}"}).status_code == 404  # not pushable
    login(client, "op@example.com")
    key = db.session.scalar(sa.select(ApiKey))
    assert token not in (key.token_hash, key.prefix)
    client.post(f"/operator/integrations/{key.id}/revoke")
    assert client.post("/api/v1/orders", data=body, headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_riders_app_pushes_locations_operators_see_the_last_one(client):
    rider = active(Client(market="UAE", name="A"))
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post("/operator/integrations", data={"name": "Riders' app", "market": "UAE", "kinds": ["orders", "locations"]}).get_data(as_text=True)
    token = page.split("<code>")[1].split("</code>")[0]
    assert "no location received yet" in client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    sid = rider.staff_id
    body = (f"rider,at,latitude,longitude,accuracy_m\n"
            f"{sid},2026-12-01T14:20:05+04:00,25.2048,55.2708,12\n"   # Dubai time: stored as 10:20:05 UTC
            f"{sid},2026-12-01T11:00:00Z,25.21,55.28,\n"              # UTC, newer
            f"{sid},2026-12-01T14:20:05+04:00,25.2048,55.2708,12\n"   # resent: refused, not doubled
            f"{sid},2026-12-01 12:00,25.2,55.2,\n"                    # no zone
            f"{sid},2026-12-01T12:00:00Z,95,55.2,\n"                  # off the planet
            f"{sid},2099-01-01T00:00:00Z,25.2,55.2,\n"                # the future
            f"UAE-09999,2026-12-01T12:00:00Z,25.2,55.2,\n")
    got = client.post("/api/v1/locations", data=body, headers={"Authorization": f"Bearer {token}"}).json
    assert got["loaded"] == 2 and len(got["problems"]) == 5
    assert "include the zone" in got["problems"][1] and "between -90 and 90" in got["problems"][2]
    assert db.session.scalars(sa.select(RiderLocation.recorded_at).order_by(RiderLocation.recorded_at)).all() == \
        [datetime(2026, 12, 1, 10, 20, 5), datetime(2026, 12, 1, 11, 0)]
    page = client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    assert "25.210000, 55.280000" in page and "01 Dec 2026 15:00" in page  # the newest, in Dubai time

    db.session.add(RiderLocation(rider_id=rider.id, recorded_at=utcnow() - timedelta(days=91), latitude=Decimal("25"),
                                 longitude=Decimal("55")))
    db.session.commit()
    assert workflows.prune_locations("UAE") == 1  # past the default 90 days; the recent points stay
    assert db.session.scalar(sa.select(sa.func.count()).select_from(RiderLocation)) == 2


def test_live_map_shows_only_riders_seen_on_shift_in_your_markets(client):
    on, off, ksa = make_rider("On Shift"), make_rider("Off Shift"), make_rider("Other Market", market="KSA")
    for rider, ago in ((on, 3), (off, 200), (ksa, 2)):
        db.session.add(RiderLocation(rider_id=rider.id, recorded_at=utcnow() - timedelta(minutes=ago), latitude=Decimal("25.2"),
                                     longitude=Decimal("55.3")))
    db.session.add(RiderLocation(rider_id=on.id, recorded_at=utcnow() - timedelta(minutes=9), latitude=Decimal("1"), longitude=Decimal("1")))
    make_user("rider@example.com", rider=on)
    login(client, "rider@example.com")
    assert client.get("/operator/map.json").status_code == 403  # riders never see the map
    client.post("/logout")
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.get("/operator/map").get_data(as_text=True)
    assert "On Shift" in page and "Off Shift" not in page and "Other Market" not in page and "map.js" in page
    feed = client.get("/operator/map.json").json["riders"]
    assert [(r["name"], r["lat"], r["minutes"]) for r in feed] == [("On Shift", 25.2, 3)]  # the newest point only
    assert "tile.openstreetmap.org" in client.get("/operator/map").headers["Content-Security-Policy"]


def test_rider_advance_leave_help_and_fine_dispute(client):
    a = Client(market="UAE", name="A")
    flat_card(a, "10.00")
    rider = active(a)
    work(rider, a, today().replace(day=1), 1, 100)  # 1,000 so far this month
    payouts.calculate(payouts.period_for("UAE", today()))
    fine = TrafficFine(market="UAE", fine_number="D1", plate="X", offence_at=datetime(2026, 11, 1, 9), amount=Decimal("300"),
                       rider_id=rider.id, status="charged")
    db.session.add(fine)
    db.session.commit()
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "AED 500.00" in home and "Not me" in home  # 50% of 1,000 by default
    assert "up to AED 500.00" in client.post("/me/advance", data={"amount": "600"}).get_data(as_text=True)
    client.post("/me/advance", data={"amount": "300"})
    assert db.session.scalar(sa.select(Advance.amount)) == Decimal("300")
    assert "up to AED 200.00" in client.post("/me/advance", data={"amount": "250"}).get_data(as_text=True)  # less what's taken
    client.post("/me/leave", data={"start_date": (today() + timedelta(days=3)).isoformat(), "end_date": (today() + timedelta(days=4)).isoformat()})
    assert db.session.scalar(sa.select(Leave.status)) == "requested"
    client.post("/me/help", data={"category": "pay", "subject": "Missing day", "body": "One day is missing."})
    assert db.session.scalar(sa.select(Grievance.subject)) == "Missing day"
    client.post(f"/me/fines/{fine.id}/dispute", data={"note": "I was on leave"})
    db.session.refresh(fine)
    assert fine.status == "disputed" and not [b for b in ledger.balances(rider) if b[0] == "fine"]  # not deducted while checked


def test_every_new_operator_page_renders(client):
    a = Client(market="UAE", name="A", billing_rate=Decimal("12"))
    flat_card(a, "10.00")
    rider = active(a)
    work(rider, a, NOV, 3, 10)
    nov = payouts.period_for("UAE", NOV)
    payouts.calculate(nov)
    bike = Asset(market="UAE", type="bike", identifier="TEST9", rider_id=rider.id)
    db.session.add(bike)
    db.session.commit()
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/incident", data={"occurred_on": "2026-11-20", "asset": str(bike.id), "description": "Fell"})
    db.session.refresh(rider)
    assert rider.status == "on_hold" and db.session.get(Asset, bike.id).status == "in_repair"
    slip = payout(rider, nov)
    pages = ["/operator/dashboard", "/operator/tasks", "/operator/roster", "/operator/attendance", "/operator/leave",
             "/operator/performance", "/operator/absconding", "/operator/grievances", "/operator/fines", "/operator/fleet/lookup",
             "/operator/fleet/lookup?plate=TEST9&at=2026-11-02T10:00", "/operator/damage", "/operator/incidents", "/operator/claims",
             "/operator/deductions", "/operator/settings", "/operator/liabilities", "/operator/margin", "/operator/imports",
             "/operator/integrations", "/operator/more", f"/operator/payouts/{slip.id}", f"/operator/pay/{nov.id}", f"/operator/pay/{nov.id}/bank",
             f"/operator/riders/{rider.id}", f"/operator/riders/{rider.id}/edit", f"/operator/riders/{rider.id}/exit",
             f"/operator/riders/{rider.id}/loans/new", f"/operator/riders/{rider.id}/leave", f"/operator/riders/{rider.id}/adjust",
             f"/operator/assets/{bike.id}", f"/operator/assets/{bike.id}/damage", "/operator/imports/fines.csv", "/operator/pay",
             "/operator/rate-cards", "/operator/rate-cards/new", "/operator/clients", "/operator/fleet"]
    for url in pages:
        assert client.get(url).status_code == 200, url
    incident = db.session.scalar(sa.select(Incident))
    assert client.get(f"/operator/incidents/{incident.id}").status_code == 200
    assert client.get(f"/operator/claims/new?incident={incident.id}").status_code == 200
