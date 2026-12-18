"""`flask seed`: a synthetic UAE and Saudi data set. Fake names, fake ID formats, fake stores, printed dummy logins.

The rate cards follow the vendor billing convention (flat biker rate plus fuel surcharge; cyclist and walker buckets by
orders per day). No order or rider data from any real file is used: every order count here comes from a seeded random.
"""

import random
import secrets
from datetime import datetime, timedelta
from decimal import Decimal

import click
import sqlalchemy as sa
from flask.cli import with_appcontext

from . import compliance, fleet, pay, settings
from .bootstrap import ensure_super_operator
from .files import fake_pdf
from .models import (Asset, Client, DailyActivity, Document, DocumentType, FuelPrice, Grievance, LeaveRequest, LiabilityItem,
                     MaintenanceEvent, OperatorMarket, PerformanceFlag, RateBucket, RateCard, Rider, RiderClient, RosterShift,
                     TrafficFine, User, db, today)

MARKET = "UAE"
FIRST = ["Arjun", "Bilal", "Chamath", "Deepak", "Faisal", "Gopal", "Hamid", "Imran", "Jomon", "Kiran",
         "Lakshan", "Manoj", "Nabin", "Omar", "Prakash", "Rashid", "Sanjay", "Tariq", "Umesh", "Vikram"]
LAST = ["Testwala", "Sampleton", "Demoraj", "Fakhri", "Placeholder", "Mockett", "Dummyar", "Fixture"]
NATIONALITIES = ["India", "Pakistan", "Nepal", "Sri Lanka", "Bangladesh"]
PARTNERS = ["Partner A (fake)", "Partner B (fake)"]
DOCUMENT_TYPES = {"Visa": 60, "Medical test": 30, "Emirates ID": 30, "Driving licence": 30, "Employment contract": 30}
MISSING = {(5, "Visa"), (11, "Medical test"), (17, "Driving licence")}  # (rider number, type) never recorded
# Where each document's expiry lands, in days from today: most papers are fine, a few need attention.
EXPIRY_OFFSETS = [-20, -3, 5, 12, 25, 40, 55, 70, 85, 150, 240, 330, 420, 510]
EXPIRY_WEIGHTS = [1, 1, 2, 3, 4, 4, 4, 4, 4, 18, 18, 15, 12, 12]
RIDERS = 25
STORES = ["DXB-01", "DXB-02"]  # fake store codes
CYCLIST_BUCKETS = [(0, "9.50"), (100, "8.15"), (500, "8.00"), (700, "7.85"), (1000, "7.70")]
WALKER_BUCKETS = [(0, "9.00"), (100, "7.65"), (500, "7.50"), (700, "7.35"), (1000, "7.20")]
ORDERS_A_DAY = {"biker": (16, 30), "cyclist": (10, 20), "walker": (7, 14), "sedan": (12, 22)}
KSA = "KSA"
KSA_STORES = ["RUH-01", "JED-01"]  # fake store codes
KSA_DOCUMENT_TYPES = {"Visa": 60, "Medical test": 30, "Iqama": 30, "Driving licence": 30, "Employment contract": 30}


@click.command("seed")
@click.option("--reset", is_flag=True, help="Delete every row first.")
@with_appcontext
def seed_command(reset: bool) -> None:
    from .auth import hasher

    if reset:
        for table in reversed(db.metadata.sorted_tables):
            db.session.execute(table.delete())
    elif db.session.scalar(sa.select(sa.func.count()).select_from(Rider)):
        raise click.ClickException("Data already exists. Run `flask seed --reset` to start over.")

    # Repeatable fake data, not security: passwords below use secrets.
    rng = random.Random(42)  # nosec B311
    now = today(MARKET)
    logins: list[tuple[str, str, str]] = []

    def add_login(email: str, **fields) -> User:
        password = secrets.token_urlsafe(9)
        user = User(email=email, password_hash=hasher.hash(password), must_change_password=False, **fields)
        db.session.add(user)
        logins.append((fields["team"], email, password))
        return user

    types = [DocumentType(market=MARKET, name=name, alert_days=alert) for name, alert in DOCUMENT_TYPES.items()]
    db.session.add_all(types)
    contract_pdf = fake_pdf("FAKE EMPLOYMENT CONTRACT - TEST DATA ONLY")

    def operator(email: str, team: str, markets=(MARKET,)) -> User:
        return add_login(email, team=team, operator_markets=[OperatorMarket(market=m) for m in markets])

    operator("operator@example.com", "admin", (MARKET, KSA))  # both markets: the header shows the switch
    finance_maker = operator("finance1@example.com", "finance", (MARKET, KSA))
    finance_checker = operator("finance2@example.com", "finance", (MARKET, KSA))
    operator("fleet@example.com", "fleet")
    operator("ops-ksa@example.com", "ops", (KSA,))

    # Clients and their pay plans
    amazon = Client(market=MARKET, name="Amazon Now", pay_frequency="weekly", orders_automatic=True, working_days_week=6)
    client_b = Client(market=MARKET, name="Client B", pay_frequency="monthly", working_days_month=26)
    db.session.add_all([amazon, client_b])
    db.session.flush()
    start = pay.period_bounds("weekly", now - timedelta(days=90))[0]  # cards start on a cycle's first day
    two = {"submitted_by": finance_maker.id, "approved_by": finance_checker.id}  # every active card had two people
    cards = [
        RateCard(market=MARKET, client=amazon, name="Biker per order", mode="biker", effective_from=start, status="active",
                 per_order_rate=Decimal("10.00"), fuel_percent=Decimal("7"), fuel_baseline=Decimal("2.40"),
                 change_note="First Amazon Now biker card.", **two),
        RateCard(market=MARKET, client=amazon, name="Biker per order", version=2, mode="biker", effective_from=start + timedelta(weeks=6),
                 status="active", per_order_rate=Decimal("10.50"), fuel_percent=Decimal("7"), fuel_baseline=Decimal("2.40"),
                 attendance_incentive=Decimal("50"), attendance_target_days=6,
                 change_note="New client terms: 10.50 an order, and 50 for six days present.", **two),
        RateCard(market=MARKET, client=amazon, name="Cyclist buckets", mode="cyclist", effective_from=start, status="active",
                 rate_kind="buckets", buckets=[RateBucket(min_opd=m, rate=Decimal(r)) for m, r in CYCLIST_BUCKETS], **two),
        RateCard(market=MARKET, client=amazon, name="Walker buckets", mode="walker", effective_from=start, status="active",
                 rate_kind="buckets", buckets=[RateBucket(min_opd=m, rate=Decimal(r)) for m, r in WALKER_BUCKETS], **two),
        RateCard(market=MARKET, client=client_b, name="Biker salary plus orders", mode="biker", effective_from=pay.period_bounds("monthly", start)[0], status="active",
                 fixed_salary=Decimal("1800"), per_order_rate=Decimal("3.00"), mg_amount=Decimal("120"), mg_qualifying_days=4,
                 milestone_orders=500, milestone_bonus=Decimal("150"), **two),
        RateCard(market=MARKET, client=amazon, name="Biker, busy store", version=1, mode="biker", store=STORES[1],
                 effective_from=pay.period_bounds("weekly", now + timedelta(days=7))[0], status="pending_approval", per_order_rate=Decimal("10.75"),
                 fuel_percent=Decimal("7"), fuel_baseline=Decimal("2.40"), attendance_incentive=Decimal("50"), attendance_target_days=6,
                 submitted_by=finance_maker.id, change_note=f"{STORES[1]} is busier: 0.25 more an order from next week."),
    ]
    bill = {"side": "bill", "change_note": "Client contract rates (fake).", **two}
    cards += [  # what each client is billed for the same work, for the margin page
        RateCard(market=MARKET, client=amazon, name="Biker billing", mode="biker", effective_from=start, status="active",
                 per_order_rate=Decimal("13.25"), fuel_percent=Decimal("7"), fuel_baseline=Decimal("2.40"), **bill),
        RateCard(market=MARKET, client=amazon, name="Cyclist billing", mode="cyclist", effective_from=start, status="active",
                 rate_kind="buckets", buckets=[RateBucket(min_opd=m, rate=Decimal(r) + 2) for m, r in CYCLIST_BUCKETS], **bill),
        RateCard(market=MARKET, client=amazon, name="Walker billing", mode="walker", effective_from=start, status="active",
                 rate_kind="buckets", buckets=[RateBucket(min_opd=m, rate=Decimal(r) + Decimal("1.50")) for m, r in WALKER_BUCKETS], **bill),
        RateCard(market=MARKET, client=client_b, name="Biker monthly fee", mode="biker", effective_from=pay.period_bounds("monthly", start)[0],
                 status="active", fixed_salary=Decimal("2600"), per_order_rate=Decimal("4.00"), **bill),
    ]
    db.session.add_all(cards)
    month = now.replace(day=1)
    for back, price in enumerate(["4.04", "4.28", "4.15", "3.98"]):  # fake monthly Special 95 prices
        first = (month - timedelta(days=28 * back)).replace(day=1)
        db.session.merge(FuelPrice(market=MARKET, month=first, price=Decimal(price)))

    riders = []
    names = rng.sample([f"{first} {last}" for first in FIRST for last in LAST], RIDERS)
    for n, name in enumerate(names, start=1):
        mode = "walker" if n % 7 == 0 else "cyclist" if n % 4 == 0 else "biker"
        rider = Rider(
            staff_id=f"FH-{1030 + n}", platform_id=f"TEST-DA-{n:04d}", full_name=name, market=MARKET, mode=mode,
            nationality=rng.choice(NATIONALITIES), phone=f"+971 50 000 {n:04d}",
            date_of_birth=(now - timedelta(days=rng.randint(21 * 365, 45 * 365))).isoformat(),
            deployment_date=now - timedelta(days=rng.randint(40, 600)),
            status="onboarding" if n % 8 == 0 else "active", manpower_partner=rng.choice(PARTNERS),
            visa_sponsor="Fountainhead (fake)" if n % 3 else "Partner A (fake)", accommodation=f"Fake Camp {1 + n % 3}",
            emergency_contact_name=None if n % 9 == 0 else f"Contact of {name.split()[0]}",
            emergency_contact_phone=None if n % 9 == 0 else f"+91 90000 {n:05d}",
            bank_name="Test Bank", iban=None if n % 10 == 0 else f"AE07 0331 2345 6789 0{n:03d} 456",
            iban_verified=n % 6 != 0, sim_assigned=True, bag_assigned=True, uniform_assigned=n % 5 != 0,
            wps_person_id=None if n % 7 == 0 else f"{99_000_000_000_000 + n}", bank_routing_code="000000001",  # fake WPS codes
        )
        rider.client_links = [RiderClient(client_id=amazon.id, store=STORES[n % 2])]
        if n % 6 == 0 and mode == "biker":
            rider.client_links.append(RiderClient(client_id=client_b.id))
        db.session.add(rider)
        riders.append(rider)
        for doc_type in types:
            if (n, doc_type.name) in MISSING or (mode != "biker" and doc_type.name == "Driving licence"):
                continue
            expiry = now + timedelta(days=rng.choices(EXPIRY_OFFSETS, EXPIRY_WEIGHTS)[0])
            contract = contract_pdf if doc_type.name == "Employment contract" else None
            db.session.add(Document(
                rider=rider, document_type=doc_type, issue_date=expiry - timedelta(days=730), expiry_date=expiry,
                document_number=f"TEST-{doc_type.name[:3].upper()}-{n:03d}{rng.randint(100, 999)}",
                file_data=contract, file_type="application/pdf" if contract else None,
                file_name="employment-contract.pdf" if contract else None))
    for n, (months, served, status) in enumerate([(1, 140, "exited"), (2, 45, "absconded"), (4, 400, "exited"), (7, 95, "exited")], 1):
        left = now - timedelta(days=30 * months)  # former riders, for the attrition report
        db.session.add(Rider(staff_id=f"FH-{1000 + n}", full_name=f"Former Rider {n}", market=MARKET, mode="biker", status=status,
                             nationality=rng.choice(NATIONALITIES), deployment_date=left - timedelta(days=served), exit_date=left,
                             manpower_partner=rng.choice(PARTNERS)))
    db.session.flush()

    # Vehicles, handed over a month ago so traffic fines match by plate and minute
    assets = []
    for n, rider in enumerate(riders, start=1):
        if n > RIDERS - 3:
            continue  # the last three riders have no vehicle yet
        interval = rng.choice([30, 60, 90])
        last = now - timedelta(days=rng.randint(0, interval + 10))
        asset = Asset(market=MARKET, type="bike" if rider.mode == "biker" else "cycle", owner="operator",
                      identifier=f"TEST-{'BK' if rider.mode == 'biker' else 'CY'}-{n:03d}", service_interval_days=interval,
                      last_service_date=last, odometer_km=rng.randint(4000, 30000) if rider.mode == "biker" else None,
                      insurance_expiry=now + timedelta(days=rng.choice([12, 200, 300])) if rider.mode == "biker" else None)
        db.session.add_all([asset, MaintenanceEvent(asset=asset, event_date=last, type="service", notes="Seed data")])
        db.session.flush()
        fleet.hand_over(asset, rider.id)
        assets.append(asset)
    for n in range(1, 4):  # spare bikes in the pool
        db.session.add(Asset(market=MARKET, type="bike", identifier=f"TEST-BK-P{n:02d}", owner="leased", service_interval_days=60,
                             last_service_date=now))
    db.session.flush()
    month_ago = datetime.combine(now - timedelta(days=30), datetime.min.time())
    db.session.execute(sa.text("UPDATE vehicle_assignment SET assigned_at = :at"), {"at": month_ago})

    # Five weeks of work: orders, logins, idle; a few days where the client's hours disagree
    for rider in riders:
        if rider.status != "active":
            continue
        low, high = ORDERS_A_DAY[rider.mode]
        quiet = rider is riders[2]  # one rider has stopped logging in: an absconding case
        for back in range(1, 36):
            day = now - timedelta(days=back)
            if day.weekday() == int(rider.staff_id[-2:]) % 7 or (quiet and back < 7):
                continue  # their day off
            login = rng.randint(480, 600)
            client_minutes = login + (rng.choice([-95, 80]) if rng.random() < 0.02 else rng.randint(-15, 15))
            for k, link in enumerate(rider.client_links):
                db.session.add(DailyActivity(
                    rider_id=rider.id, client_id=link.client_id, store=link.store, work_date=day,
                    orders_count=rng.randint(low, high) if k == 0 else rng.randint(4, 10), rostered_minutes=540,
                    login_minutes=login if k == 0 else 0, idle_minutes=int(login * rng.uniform(0.06, 0.2)) if k == 0 else 0,
                    client_minutes=client_minutes if k == 0 else None,
                    reconciliation="flagged" if k == 0 and abs(client_minutes - login) > 60 else "matched"))

    # This week's roster at the first store
    monday = now - timedelta(days=now.weekday())
    for rider in riders[:12]:
        if rider.client_links[0].store != STORES[0] or rider.status != "active":
            continue
        for d in range(6):
            db.session.add(RosterShift(market=MARKET, rider_id=rider.id, store=STORES[0], mode=rider.mode,
                                       shift_date=monday + timedelta(days=d), start="08:00", end="17:00", break_at="13:00"))
    db.session.add(RosterShift(market=MARKET, store=STORES[0], mode="biker", shift_date=monday + timedelta(days=5), start="12:00", end="21:00"))

    # The liability book
    def owe(rider, head, text, amount, monthly=None, **extra):
        db.session.add(LiabilityItem(market=MARKET, rider_id=rider.id, head_code=head, description=text, original_amount=Decimal(amount),
                                     outstanding=Decimal(extra.pop("left", amount)), monthly_instalment=Decimal(monthly) if monthly else None,
                                     start_date=extra.pop("since", now - timedelta(days=60)), **extra))
    owe(riders[0], "loan", "Licence loan, 12 months", "3000", "250", left="2250", consent_on_file=True, moratorium_days=30)
    owe(riders[3], "loan", "Salary advance", "1000", "500", consent_on_file=True)
    owe(riders[5], "loan", "Licence loan (consent form missing)", "2400", "200")
    owe(riders[1], "damage", "Damage: broken mirror", "180", since=now - timedelta(days=10))
    owe(riders[6], "penalty", "Late return of bag", "100", since=now - timedelta(days=10))
    owe(riders[8], "sim", "SIM top-up recovery", "60", since=now - timedelta(days=10))

    # Traffic fines: two match a handover, one falls outside any
    fines = [("TEST-FINE-001", assets[0].identifier, now - timedelta(days=12), "400"),
             ("TEST-FINE-002", assets[4].identifier, now - timedelta(days=4), "300"),
             ("TEST-FINE-003", "TEST-BK-999", now - timedelta(days=6), "600")]
    for number, plate, day, amount in fines:
        fine = TrafficFine(market=MARKET, fine_number=number, plate=plate, fine_at=datetime.combine(day, datetime.min.time()).replace(hour=14),
                           amount=Decimal(amount))
        db.session.add(fine)
        fleet.match(fine)

    # Leave, performance, grievances, a manual accident case
    db.session.add(LeaveRequest(rider_id=riders[9].id, start_date=now + timedelta(days=10), end_date=now + timedelta(days=16), notes="Family visit"))
    db.session.add(PerformanceFlag(rider_id=riders[10].id, flag="Idle share above 25% for two weeks", intervention="Coaching call",
                                   action_plan="Ride along with a lead", review_date=now + timedelta(days=7)))
    db.session.add(Grievance(rider_id=riders[0].id, category="deduction", subject="Loan instalment taken twice?",
                             message="I think the licence loan came out twice this month."))
    db.session.add(Grievance(rider_id=riders[4].id, category="incentive", subject="Attendance bonus missing",
                             message="I worked six days last week but got no bonus."))
    db.session.flush()
    compliance.open_case(MARKET, "acc", f"Minor accident · {riders[7].code}", rider=riders[7], due=now + timedelta(days=3))
    compliance.sync(MARKET)
    settings.put(MARKET, "wps_employer_id", "0000000000001")  # fake: a real MOHRE ID never goes in the seed
    settings.put(MARKET, "wps_bank_code", "000000001")
    db.session.commit()

    # Two paid weeks with payslips (their disagreeing days were accepted first); last week is calculated, and its
    # disagreeing days still wait on Attendance, so approval is blocked until someone accepts or disputes them
    for back in (3, 2):
        run = pay.period_for(MARKET, "weekly", now - timedelta(days=7 * back))
        db.session.execute(sa.update(DailyActivity).where(DailyActivity.work_date.between(run.start_date, run.end_date),
                                                          DailyActivity.reconciliation == "flagged").values(reconciliation="accepted"))
        pay.calculate(run, finance_maker.id)
        if error := pay.approve(run, finance_checker):
            raise click.ClickException(f"Seed: {error}")
        pay.mark_paid(run)
    pay.calculate(pay.period_for(MARKET, "weekly", now - timedelta(days=7)), finance_maker.id)
    seed_ksa(rng, now, finance_maker, finance_checker, contract_pdf)

    click.echo("Seeded fake UAE and Saudi data. Dummy logins (shown once, not stored anywhere):")
    for team, email, password in logins:
        click.echo(f"  {team:<8} {email:<26} {password}")
    if reset:  # --reset deleted the mega operator too; bring it back from the environment (after the logins are shown)
        click.get_current_context().invoke(ensure_super_operator)


def seed_ksa(rng: random.Random, now, finance_maker: User, finance_checker: User, contract_pdf: bytes) -> None:
    """A smaller Saudi set: riyals, Iqamas, bikers and sedans at two fake stores, last week calculated."""
    types = [DocumentType(market=KSA, name=name, alert_days=alert) for name, alert in KSA_DOCUMENT_TYPES.items()]
    client = Client(market=KSA, name="Client K (fake)", pay_frequency="weekly", orders_automatic=True, working_days_week=6)
    db.session.add_all([*types, client])
    db.session.flush()
    start = pay.period_bounds("weekly", now - timedelta(days=90))[0]
    two = {"submitted_by": finance_maker.id, "approved_by": finance_checker.id, "status": "active", "effective_from": start}
    fuel = {"fuel_percent": Decimal("6"), "fuel_baseline": Decimal("2.18")}
    db.session.add_all([
        RateCard(market=KSA, client=client, name="Biker per order", mode="biker", per_order_rate=Decimal("9.00"), **fuel, **two),
        RateCard(market=KSA, client=client, name="Sedan per order", mode="sedan", per_order_rate=Decimal("12.00"), **fuel,
                 attendance_incentive=Decimal("60"), attendance_target_days=6, **two),
        RateCard(market=KSA, client=client, name="Biker billing", mode="biker", side="bill", per_order_rate=Decimal("11.50"), **fuel, **two),
        RateCard(market=KSA, client=client, name="Sedan billing", mode="sedan", side="bill", per_order_rate=Decimal("15.00"), **fuel, **two),
    ])
    month = now.replace(day=1)
    for back, price in enumerate(["2.33", "2.33", "2.18"]):  # fake monthly 95 petrol prices, SAR a litre
        db.session.merge(FuelPrice(market=KSA, month=(month - timedelta(days=28 * back)).replace(day=1), price=Decimal(price)))
    names = rng.sample([f"{first} {last}" for first in FIRST for last in LAST], 10)
    for n, name in enumerate(names, start=1):
        mode = "sedan" if n % 3 == 0 else "biker"
        rider = Rider(
            staff_id=f"FH-{2000 + n}", platform_id=f"TEST-KSA-{n:04d}", full_name=name, market=KSA, mode=mode,
            nationality=rng.choice(NATIONALITIES), phone=f"+966 50 000 {n:04d}",
            deployment_date=now - timedelta(days=rng.randint(40, 400)), status="active", manpower_partner=rng.choice(PARTNERS),
            visa_sponsor="Fountainhead KSA (fake)", accommodation=f"Fake Compound {1 + n % 2}",
            bank_name="Test Bank", iban=None if n == 4 else f"SA03 8000 0000 6080 1016 7{n:03d}", iban_verified=n != 7,
            sim_assigned=True, bag_assigned=mode == "biker", uniform_assigned=True)
        rider.client_links = [RiderClient(client_id=client.id, store=KSA_STORES[n % 2])]
        db.session.add(rider)
        for doc_type in types:
            expiry = now + timedelta(days=rng.choices(EXPIRY_OFFSETS, EXPIRY_WEIGHTS)[0])
            contract = contract_pdf if doc_type.name == "Employment contract" else None
            db.session.add(Document(rider=rider, document_type=doc_type, issue_date=expiry - timedelta(days=730), expiry_date=expiry,
                                    document_number=f"TEST-{doc_type.name[:3].upper()}-K{n:02d}{rng.randint(100, 999)}",
                                    file_data=contract, file_type="application/pdf" if contract else None,
                                    file_name="employment-contract.pdf" if contract else None))
        car = mode == "sedan"
        asset = Asset(market=KSA, type="car" if car else "bike", owner="operator", identifier=f"TEST-{'CR' if car else 'BK'}-K{n:02d}",
                      service_interval_days=60, last_service_date=now - timedelta(days=rng.randint(0, 50)), odometer_km=rng.randint(5000, 60000),
                      insurance_expiry=now + timedelta(days=rng.choice([20, 200, 300])))
        db.session.add(asset)
        db.session.flush()
        fleet.hand_over(asset, rider.id)
        low, high = ORDERS_A_DAY[mode]
        for back in range(1, 22):
            day = now - timedelta(days=back)
            if day.weekday() == 4:  # Friday off
                continue
            login = rng.randint(480, 600)
            db.session.add(DailyActivity(rider_id=rider.id, client_id=client.id, store=rider.client_links[0].store, work_date=day,
                                         orders_count=rng.randint(low, high), rostered_minutes=540, login_minutes=login,
                                         idle_minutes=int(login * rng.uniform(0.05, 0.18)), client_minutes=login + rng.randint(-15, 15)))
    db.session.flush()
    compliance.sync(KSA)
    db.session.commit()
    pay.calculate(pay.period_for(KSA, "weekly", now - timedelta(days=7)), finance_maker.id)

