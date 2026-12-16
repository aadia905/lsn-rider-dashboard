"""`flask seed`: a synthetic UAE and KSA data set. Fake names, numbers in the real formats that can't be real
(the check digit is deliberately wrong), the build pack's invented sample rate cards, printed dummy logins."""

import random
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import click
import sqlalchemy as sa
from flask.cli import with_appcontext

from . import documents, ledger, payouts, ratecards, workflows
from .bootstrap import ensure_super_operator
from .models import (
    Advance,
    Asset,
    Attendance,
    Client,
    CURRENCY,
    DailyOrders,
    DamageCharge,
    Document,
    DocumentType,
    EXIT_CHECKS,
    Grievance,
    Incident,
    InsuranceClaim,
    Intervention,
    Leave,
    LiabilityAdjustment,
    MARKET_CENTRE,
    Loan,
    MaintenanceEvent,
    OperatorMarket,
    RateCard,
    RateRule,
    Rider,
    RiderDeduction,
    RiderLocation,
    RosterShift,
    Setting,
    Task,
    TrafficFine,
    User,
    VehicleAssignment,
    assign_vehicle,
    db,
    set_clients,
    today,
    utcnow,
)
from .files import fake_pdf

FIRST = ["Arjun", "Bilal", "Chamath", "Deepak", "Faisal", "Gopal", "Hamid", "Imran", "Jomon", "Kiran",
         "Lakshan", "Manoj", "Nabin", "Omar", "Prakash", "Rashid", "Sanjay", "Tariq", "Umesh", "Vikram"]
LAST = ["Testwala", "Sampleton", "Demoraj", "Fakhri", "Placeholder", "Mockett", "Dummyar", "Fixture"]
NATIONALITIES = ["India", "Pakistan", "Nepal", "Sri Lanka", "Bangladesh"]
ARABIC_NAME = "اسم تجريبي"  # "test name": obviously not a person
RIDERS = {"UAE": 20, "KSA": 12}
# (name, paid, billing rate per order). Client E pays weekly. Every figure is invented.
CLIENTS = {"UAE": [("Client A (fake)", "monthly", "11.50"), ("Client B (fake)", "monthly", "10.75"), ("Client E (fake)", "weekly", "12.00")],
           "KSA": [("Client C (fake)", "monthly", None), ("Client D (fake)", "monthly", None)]}
ACCOMMODATION = ["Camp 1 (fake)", "Camp 2 (fake)", "Own arrangement"]
SPONSORS = {"UAE": ["Partner A (fake)", "Partner B (fake)", "LSN (fake)"], "KSA": ["Partner C (fake)"]}
BANKS = {"UAE": "Bank X (fake)", "KSA": "Bank Y (fake)"}
PARTNERS = {"UAE": ["Partner A (fake)", "Partner B (fake)"], "KSA": ["Partner C (fake)"]}
PHONE = {"UAE": "+971 50 000", "KSA": "+966 50 000"}
MISSING = {("UAE", 5, documents.INSURANCE), ("UAE", 11, documents.LICENCE), ("KSA", 4, documents.INSURANCE)}
WRONG_CLASS = {("UAE", 17)}  # a motorcyclist holding only a light-vehicle licence: shows as missing
PENDING = {("UAE", 1), ("UAE", 2)}  # these riders' new licences wait in "To check"
WITHOUT_LOGIN = 2  # the last riders of each market, to demo "create login"
# Where an annual document's expiry lands, in days from today: most papers are fine, a few need attention.
EXPIRY_OFFSETS = [-20, -3, 5, 12, 25, 40, 55, 70, 85, 150, 240, 330]
EXPIRY_WEIGHTS = [2, 3, 3, 3, 4, 4, 4, 4, 4, 18, 18, 18]
VALID_DAYS = {documents.EMIRATES_ID: 730, documents.IQAMA: 365, documents.LICENCE: 3650, documents.INSURANCE: 365, documents.VISA: 730,
              documents.LABOUR: 730}
# The build pack's sample cards. Every figure is invented: not a Loadshare or client rate. UAE only, from 1 Jan 2026.
SAMPLE_CARDS = {
    "biker": {"mg": "3200", "days": 24, "tiers": [(300, "8.00"), (450, "9.00"), (None, "10.00")], "fuel": "0.45"},
    "cyclist": {"mg": "2400", "days": 24, "tiers": [(350, "6.50"), (500, "7.25"), (None, "8.00")], "fuel": None},
}


def _fake_plate(market: str, n: int) -> str:
    """A plate in the market's real format, with a T code so it still reads as test data."""
    return f"T{90000 + n}" if market == "UAE" else f"TST{n:04d}"


def rule(kind: str, label: str, position: int, **params: str) -> RateRule:
    formula, after_mg = ratecards.build(kind, params)
    return RateRule(position=position, kind=kind, label=label, params=params, formula=formula, after_mg=after_mg)
DEDUCTIONS = [("Visa recovery", Decimal("510.00")), ("Accommodation", Decimal("350.00"))]  # names of deduction heads


def check_digit(digits: str) -> int:
    """Luhn check digit of `digits`."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 == 0 else 1)
        total += d - 9 if d > 9 else d
    return (10 - total % 10) % 10


def not_real(digits: str) -> str:
    """`digits` plus a check digit that is deliberately wrong, so the number can't be anyone's."""
    return digits + str((check_digit(digits) + 1) % 10)


def fake_iban(rng: random.Random, market: str) -> str:
    """An IBAN in the market's shape whose check digits are deliberately wrong (mod 97), so it's nobody's account."""
    country, length = ("AE", 19) if market == "UAE" else ("SA", 20)
    bban = "".join(str(rng.randint(0, 9)) for _ in range(length))
    numeric = int(bban + "".join(str(ord(c) - 55) for c in country) + "00")
    right = 98 - numeric % 97
    return f"{country}{(right % 97) + 1:02d}{bban}"


def emirates_id(rng: random.Random, birth: date) -> str:
    body = f"784{birth.year}{rng.randint(0, 9_999_999):07d}"
    full = not_real(body)
    return f"{full[:3]}-{full[3:7]}-{full[7:14]}-{full[14]}"


def iqama(rng: random.Random) -> str:
    return not_real(f"2{rng.randint(0, 99_999_999):08d}")


def details(rng: random.Random, market: str, name: str, rider: Rider, birth: date, n: int) -> dict[str, str]:
    """Plausible fake values for a type's own fields."""
    values = {"name": rider.full_name, "name_en": rider.full_name, "name_ar": ARABIC_NAME, "nationality": rider.nationality,
              "date_of_birth": birth.isoformat(), "sex": "Male", "card_number": f"{rng.randint(100_000_000, 999_999_999)}",
              "licence_class": "Light vehicle" if (market, n) in WRONG_CLASS else documents.MOTORCYCLE,
              "insurer": "Insurer X (fake)", "insured_party": rider.full_name, "cover_type": "Third party",
              "vehicle": f"TEST-BK-{n:03d}" if rider.mode == "biker" else "", "place_of_birth": rider.nationality,
              "occupation": "Delivery driver", "employer_id": f"7{rng.randint(0, 999_999_999):09d}",
              "employer_name": rider.manpower_partner, "place_of_issue": "Riyadh", "place_of_work": "Riyadh region",
              "version_number": str(rng.randint(1, 4)), "blood_type": rng.choice(documents.BLOOD_TYPES),
              "uid": f"{rng.randint(100_000_000, 999_999_999)}", "visa_type": "Employment", "sponsor": rider.visa_sponsor,
              "profession": "Delivery driver", "employer": rider.manpower_partner, "job_title": "Delivery rider", "contract_type": "Limited"}
    if market == "UAE":
        values["place_of_issue"] = "Dubai"
    return {e.key: values[e.key] for e in documents.spec_for(market, name).extras if values.get(e.key)}


def number(rng: random.Random, market: str, name: str, birth: date, iqama_number: str) -> str:
    if name == documents.EMIRATES_ID:
        return emirates_id(rng, birth)
    if name == documents.IQAMA or (market, name) == ("KSA", documents.LICENCE):
        return iqama_number  # a Saudi licence carries the Iqama number
    if name == documents.LICENCE:
        return f"{rng.randint(1_000_000, 9_999_999)}"
    if name == documents.VISA:
        return f"201/{rng.randint(2022, 2026)}/{rng.randint(1_000_000, 9_999_999)}"
    return f"{rng.randint(10_000_000, 99_999_999)}"  # insurance policy


def orders_for(rng: random.Random, rider: Rider, clients: list[Client], month_start: date, last_day: date, n: int) -> list[DailyOrders]:
    """A month of daily orders. Most riders turn up 24-28 days; every seventh is short of the MG days. A rider with
    several clients works for one of them each day."""
    days = [month_start + timedelta(days=i) for i in range((last_day - month_start).days + 1)]
    present = rng.sample(days, min(len(days), 20 if n % 7 == 0 else rng.randint(24, 28)))
    per_day = (6, 12) if n % 5 == 0 else (18, 25) if n % 6 == 0 else (10, 19) if rider.mode == "biker" else (12, 21)  # every band and the MG
    return [DailyOrders(rider=rider, client=rng.choice(clients), order_date=d, orders=rng.randint(*per_day),
                        hours=Decimal(rng.randint(80, 110)) / 10,
                        figures={"km": str(rng.randint(40, 120))}) for d in present]  # km: invented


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
    logins: list[tuple[str, str, str]] = []

    def add_login(email: str, role: str, **fields) -> None:
        password = secrets.token_urlsafe(9)
        db.session.add(User(email=email, role=role, password_hash=hasher.hash(password), must_change_password=False, **fields))
        logins.append((role, email, password))

    add_login("operator@example.com", "operator", operator_markets=[OperatorMarket(market=m) for m in RIDERS])
    licence_pdf = fake_pdf("FAKE DRIVING LICENCE - TEST DATA ONLY")
    for market, count in RIDERS.items():
        now = today(market)
        db.session.add(Setting(key="payout_period", market=market, value="calendar_month"))  # placeholder: open question 1
        types = {name: DocumentType(market=market, name=name, for_mode=documents.FOR_MODE.get(name),
                                    rider_uploads=name in documents.RIDER_UPLOADS, required=name not in documents.NOT_REQUIRED) for name in documents.tracked(market)}
        clients = [Client(market=market, name=name, frequency=freq, billing_rate=rate and Decimal(rate)) for name, freq, rate in CLIENTS[market]]
        db.session.add_all([*types.values(), *clients])
        db.session.flush()
        heads = {h.name: h for h in ledger.heads(market)}
        if market == "UAE":  # the build pack has no KSA figures: KSA cards are added by an operator (open question 14)
            for client in clients:
                weekly = client.frequency == "weekly"
                for mode, card in SAMPLE_CARDS.items():
                    # a weekly client's MG and bands are per week: a quarter of the monthly figures, invented
                    q = 4 if weekly else 1
                    tiers = "\n".join(f"{hi // q} {rate}" if hi else rate for hi, rate in card["tiers"])
                    rules = [rule("tiers", "Orders", 0, figure="orders", tiers=tiers, mode="whole")]
                    if card["fuel"]:
                        rules.append(rule("fuel_per_order", "Fuel per order", len(rules), amount=card["fuel"]))
                    if mode == "biker" and client is clients[0] and not weekly:  # one card shows the stipend and the per-km rule
                        rules.append(rule("fuel_stipend", "Fuel stipend (fake)", len(rules), amount="5.00", per="day"))
                        rules.append(rule("per_km", "Distance (fake)", len(rules), rate="0.10", after="50"))
                        rules.append(rule("formula", "Hours bonus (fake)", len(rules), formula="hours * 0.5"))
                    if not weekly:
                        rules.append(rule("incentive", "Full attendance (fake)", len(rules), amount="150.00", min_days="26"))
                    db.session.add(RateCard(
                        market=market, client=client, mode=mode, effective_from=date(2026, 1, 1), currency=CURRENCY[market],
                        minimum_guarantee=Decimal(card["mg"]) / q, mg_min_days=5 if weekly else card["days"], rules=rules))
            # A store with its own card: fixed salary plus a flat per-order rate (the sheet's UAE shape), invented figures
            db.session.add(RateCard(market=market, client=clients[0], store="Store 7 (fake)", mode="biker", effective_from=date(2026, 1, 1),
                                    currency=CURRENCY[market], minimum_guarantee=Decimal("0"), mg_min_days=0,
                                    rules=[rule("fixed", "Fixed salary (fake)", 0, amount="1500.00"),
                                           rule("per_order", "Orders", 1, rate="5.50")]))

        names = rng.sample([f"{first} {last}" for first in FIRST for last in LAST], count)
        for n, name in enumerate(names, start=1):
            birth = now - timedelta(days=rng.randint(21 * 365, 45 * 365))
            rider = Rider(
                full_name=name, market=market, nationality=rng.choice(NATIONALITIES), phone=f"{PHONE[market]} {n:04d}",
                date_of_birth=birth.isoformat(), deployment_date=now - timedelta(days=rng.randint(10, 600)),
                status="onboarding" if n % 8 == 0 else "active", manpower_partner=rng.choice(PARTNERS[market]),
                mode="cyclist" if n % 4 == 0 else "biker",
                deductions=[RiderDeduction(name=d, head_id=heads[d].id, amount=a) for d, a in DEDUCTIONS[: 1 + (n % 3 == 0)]],
                accommodation=rng.choice(ACCOMMODATION), visa_sponsor=rng.choice(SPONSORS[market]),
                emergency_contact_name=f"Contact of {name.split()[0]} (fake)", emergency_contact_phone=f"{PHONE[market]} 9{n:03d}",
                bank_name=BANKS[market], iban=None if n == 3 else fake_iban(rng, market),  # one without an IBAN: left out of the bank file
            )
            # On UAE rider 2: the store with its own card.
            # (every tenth: two monthly clients, so one payslip with two lines; other fifths in the UAE: a weekly client too)
            mine = [clients[n % 2]] + ([clients[(n + 1) % 2] if n % 10 == 0 or market == "KSA" else clients[2]] if n % 5 == 0 else [])
            set_clients(rider, mine, {clients[0].id: "Store 7 (fake)"} if (market, n) == ("UAE", 2) else None)
            db.session.add(rider)
            iqama_number = iqama(rng)
            for doc_name, doc_type in types.items():
                if doc_name in documents.NOT_REQUIRED or (market, n, doc_name) in MISSING or (doc_type.for_mode and doc_type.for_mode != rider.mode):
                    continue
                cycle = VALID_DAYS[doc_name]
                offset = rng.choices(EXPIRY_OFFSETS, EXPIRY_WEIGHTS)[0]
                if cycle > 365 and offset > 90:
                    offset = rng.randint(400, cycle - 30)  # long cadences sit quiet for years
                expiry = now + timedelta(days=offset)
                doc = Document(rider=rider, document_type=doc_type, expiry_date=expiry,
                               issue_date=None if doc_name == documents.IQAMA else expiry - timedelta(days=cycle),
                               document_number=number(rng, market, doc_name, birth, iqama_number),
                               verified_at=utcnow())
                doc.details = details(rng, market, doc_name, rider, birth, n)
                if (market, n) in PENDING and doc_name == documents.LICENCE:  # a fresh rider upload, not checked yet
                    doc.issue_date, doc.expiry_date, doc.verified_at = now - timedelta(days=3), now + timedelta(days=3647), None
                    doc.file_data, doc.file_type, doc.file_name, doc.file_uploaded_at = licence_pdf, "application/pdf", "licence.pdf", utcnow()
                db.session.add(doc)
            if n <= count - 2:  # the last two riders have no vehicle yet
                kind = "bike" if rider.mode == "biker" else "cycle"
                interval = rng.choice([30, 60, 90])
                last = now - timedelta(days=rng.randint(0, interval + 20))
                km = rng.randint(4_000, 30_000) if kind == "bike" else None
                asset = Asset(market=market, type=kind, identifier=_fake_plate(market, n) if kind == "bike" else f"TEST-{market[0]}CY-{n:03d}",
                              owner="unknown", service_interval_days=interval, last_service_date=last,
                              odometer_km=km, service_interval_km=3000 if km else None, last_service_km=km and km - rng.randint(500, 3400),
                              registration_expiry=now + timedelta(days=rng.choice([20, 120, 300])) if kind == "bike" else None,
                              insurance_policy=f"POL-{rng.randint(100000, 999999)}" if kind == "bike" else None,
                              insurance_expiry=now + timedelta(days=rng.choice([25, 200, 340])) if kind == "bike" else None)
                db.session.add_all([asset, MaintenanceEvent(asset=asset, event_date=last, type="service", notes="Seed data")])
                asset.rider = rider  # the log starts on the day they joined, so older fines still match
                db.session.add(VehicleAssignment(asset=asset, rider=rider, start_at=datetime.combine(rider.deployment_date, time(8))))
            if n <= count - WITHOUT_LOGIN:
                add_login(f"{market.lower()}-rider{n:02d}@example.com", "rider", rider=rider)
            last_month = (now.replace(day=1) - timedelta(days=1)).replace(day=1)
            db.session.add_all(orders_for(rng, rider, mine, last_month, now.replace(day=1) - timedelta(days=1), n))
            if now.day > 1:
                db.session.add_all(orders_for(rng, rider, mine, now.replace(day=1), now - timedelta(days=1), n))
            if rider.status == "active":
                for back in range(1, 8):  # the last week's roster and logins; every ninth rider runs late and idles
                    day = now - timedelta(days=back)
                    db.session.add(RosterShift(rider=rider, shift_date=day, start_time=time(9)))
                    late = n % 9 == 0
                    db.session.add(Attendance(rider=rider, work_date=day, login_at=time(9, 25 if late else rng.randint(0, 5)),
                                              logout_at=time(19, rng.randint(0, 10)), idle_minutes=rng.randint(70, 120) if late else rng.randint(5, 45)))
                db.session.flush()
                lat, lng = MARKET_CENTRE[market]  # a fake last position from the riders' app somewhere in the city; a third are off shift
                minutes = rng.randint(1, 10) if n % 3 else rng.randint(120, 300)
                db.session.add(RiderLocation(rider_id=rider.id, recorded_at=utcnow() - timedelta(minutes=minutes),
                                             latitude=Decimal(f"{lat + rng.uniform(-0.05, 0.05):.6f}"),
                                             longitude=Decimal(f"{lng + rng.uniform(-0.05, 0.05):.6f}"), accuracy_m=rng.randint(5, 30)))
        db.session.add(Asset(market=market, type="bike", identifier=_fake_plate(market, 999), service_interval_days=60,
                             last_service_date=now, odometer_km=1200, service_interval_km=3000, last_service_km=1200))  # a spare bike in the pool
        db.session.flush()
        _workflow_examples(rng, market, now)

    db.session.commit()
    # Last month is calculated and closed so riders see a final ledger; this month stays open.
    for market in RIDERS:
        now = today(market)
        last_month = payouts.period_for(market, now.replace(day=1) - timedelta(days=1))
        payouts.calculate(last_month)
        payouts.close(last_month)
        payouts.calculate(payouts.period_for(market, now))
        if any(frequency == "weekly" for _, frequency, _ in CLIENTS[market]):  # last week closed, this week open
            last_week = payouts.period_for(market, now - timedelta(days=7), "weekly")
            payouts.calculate(last_week)
            payouts.close(last_week)
            payouts.calculate(payouts.period_for(market, now, "weekly"))
        _settle_and_abscond(market)
        workflows.sync(market)
    db.session.commit()
    click.echo("Seeded fake UAE and KSA data. Dummy logins (shown once, not stored anywhere):")
    for role, email, password in logins:
        click.echo(f"  {role:<8} {email:<26} {password}")
    if reset:  # --reset deleted the mega operator too; bring it back from the environment (after the logins are shown)
        click.get_current_context().invoke(ensure_super_operator)


def _riders(market: str) -> list[Rider]:
    return db.session.scalars(sa.select(Rider).where(Rider.market == market).order_by(Rider.staff_id)).all()


def _workflow_examples(rng: random.Random, market: str, now: date) -> None:
    """One or two of everything the sheet's workflows produce, on fake riders."""
    riders = [r for r in _riders(market) if r.status == "active"]
    operator = db.session.scalar(sa.select(User).where(User.role == "operator"))
    with_bike = [r for r in riders if db.session.scalar(sa.select(Asset).where(Asset.rider_id == r.id, Asset.type == "bike"))]
    # A driving-licence loan, still in its 30-day moratorium, and an older one being repaid. Invented amounts.
    db.session.add(Loan(rider=riders[0], name="Driving licence (fake)", principal=Decimal("6000.00"), start_date=now - timedelta(days=10),
                        moratorium_days=30, instalment=Decimal("500.00"), created_by=operator.id))
    db.session.add(Loan(rider=riders[1], name="Visa renewal (fake)", principal=Decimal("1200.00"), start_date=now - timedelta(days=75),
                        moratorium_days=30, instalment=Decimal("300.00"), created_by=operator.id))
    db.session.add(Advance(rider_id=riders[2].id, taken_on=now - timedelta(days=2), amount=Decimal("200.00")))
    # Traffic fines: matched through the vehicle log, one disputed, one on a pool bike nobody had.
    for i, rider in enumerate(with_bike[:3]):
        asset = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id))
        db.session.add(TrafficFine(market=market, fine_number=f"FINE-{market}-{i + 1:04d}", plate=asset.identifier, asset=asset, rider=rider,
                                   offence_at=datetime.combine(now - timedelta(days=4 + i), time(14, 30)), amount=Decimal("300.00"),
                                   description="Speeding (fake)", status="disputed" if i == 2 else "charged",
                                   dispute_note="Rider: I was on leave that day (fake)" if i == 2 else None))
    pool = db.session.scalar(sa.select(Asset).where(Asset.market == market, Asset.rider_id.is_(None)))
    db.session.add(TrafficFine(market=market, fine_number=f"FINE-{market}-0099", plate=pool.identifier, asset=pool,
                               offence_at=datetime.combine(now - timedelta(days=1), time(22)), amount=Decimal("500.00"), status="unmatched"))
    if with_bike:
        bike = db.session.scalar(sa.select(Asset).where(Asset.rider_id == with_bike[0].id))
        db.session.add(DamageCharge(asset=bike, rider=with_bike[0], event_date=now - timedelta(days=12), description="Broken mirror (fake)",
                                    repair_cost=Decimal("180.00"), chargeable=Decimal("90.00"), status="approved", decided_by=operator.id))
        db.session.add(DamageCharge(asset=bike, rider=with_bike[0], event_date=now - timedelta(days=1), description="Scratched panel (fake)",
                                    repair_cost=Decimal("250.00"), chargeable=Decimal("100.00")))
    # An accident: rider on hold (still paid), bike in repair, the return-to-work checklist half done, a claim filed.
    if len(with_bike) > 3:
        hurt = with_bike[3]
        bike = db.session.scalar(sa.select(Asset).where(Asset.rider_id == hurt.id))
        hurt.status, bike.status = "on_hold", "in_repair"
        incident = Incident(rider=hurt, asset=bike, occurred_on=now - timedelta(days=3), description="Minor collision at a junction (fake)",
                            checks="medical", created_by=operator.id)
        db.session.add(incident)
        db.session.flush()
        db.session.add(InsuranceClaim(market=market, incident=incident, asset=bike, rider=hurt, insurer="Insurer X (fake)",
                                      claim_number=f"CLM-{rng.randint(10000, 99999)}", claim_amount=Decimal("2200.00"),
                                      rider_recovery=Decimal("250.00")))
        db.session.add(Task(market=market, rider=hurt, kind="return_to_work", source_key=f"incident:{incident.id}",
                            title=f"Return-to-work checklist for {hurt.full_name}", due_date=incident.occurred_on))
    db.session.add(Leave(rider=riders[4], start_date=now + timedelta(days=5), end_date=now + timedelta(days=9), reason="Family visit (fake)"))
    db.session.add(Leave(rider=riders[5], start_date=now - timedelta(days=2), end_date=now + timedelta(days=1), status="approved", paid=True,
                         decided_by=operator.id))
    db.session.add(Intervention(rider=riders[6], logged_on=now - timedelta(days=6), flag="Late 3 times this month",
                                action_plan="Agreed to start from the nearer hub (fake)", follow_up_on=now + timedelta(days=7), logged_by=operator.id))
    db.session.add(Grievance(rider=riders[7], category="pay", subject="Orders missing on one day (fake)",
                             body="My orders for one day don't show. (fake)"))
    db.session.add(Grievance(rider=riders[1], category="vehicle", subject="Brakes feel soft (fake)", body="Can I bring the bike in? (fake)",
                             status="answered", reply="Yes, bring it to the workshop tomorrow. (fake)", replied_by=operator.id, replied_at=utcnow()))


def _settle_and_abscond(market: str) -> None:
    """An exited rider with a final settlement, and an absconded rider whose debt waits for a write-off."""
    riders = [r for r in _riders(market) if r.status == "active"]
    if len(riders) < 10 or market != "UAE":
        return
    leaver, gone = riders[-1], riders[-2]
    leaver.exit_date = today(market) - timedelta(days=1)
    leaver.exit_checks = ",".join(EXIT_CHECKS)
    for asset in db.session.scalars(sa.select(Asset).where(Asset.rider_id == leaver.id)):
        assign_vehicle(asset, None)
    payouts.final_settlement(leaver)
    leaver.status = "exited"
    db.session.add(Loan(rider=gone, name="Bike deposit (fake)", principal=Decimal("900.00"), start_date=today(market) - timedelta(days=90),
                        moratorium_days=0, instalment=Decimal("150.00")))
    workflows.mark_absconded(gone)
    operator = db.session.scalar(sa.select(User).where(User.role == "operator"))
    db.session.add(LiabilityAdjustment(rider=gone, kind="write_off", amount=Decimal("900.00"), note="Unreachable for 60 days (fake)",
                                       requested_by=operator.id))
