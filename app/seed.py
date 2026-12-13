"""`flask seed`: a synthetic UAE data set. Fake names, fake ID formats, printed dummy logins."""

import random
import secrets
from datetime import date, timedelta
from pathlib import Path
from decimal import Decimal

import click
import sqlalchemy as sa
from flask.cli import with_appcontext

from . import payouts
from .files import fake_pdf
from .models import (
    Asset,
    Document,
    DocumentType,
    MaintenanceEvent,
    OnboardingCost,
    OperatorMarket,
    PayoutPeriod,
    RateCard,
    Rider,
    Setting,
    User,
    db,
    today,
    utcnow,
)

MARKET = "UAE"
SAMPLE_ORDERS = Path(__file__).resolve().parent.parent / "data" / "sample-orders.csv"
FIRST = ["Arjun", "Bilal", "Chamath", "Deepak", "Faisal", "Gopal", "Hamid", "Imran", "Jomon", "Kiran",
         "Lakshan", "Manoj", "Nabin", "Omar", "Prakash", "Rashid", "Sanjay", "Tariq", "Umesh", "Vikram"]
LAST = ["Testwala", "Sampleton", "Demoraj", "Fakhri", "Placeholder", "Mockett", "Dummyar", "Fixture"]
NATIONALITIES = ["India", "Pakistan", "Nepal", "Sri Lanka", "Bangladesh"]
PARTNERS = ["Partner A (fake)", "Partner B (fake)"]
DOCUMENT_TYPES = ["Visa", "Medical test", "Emirates ID", "Driving licence", "Employment contract"]
RIDER_UPLOADS = {"Medical test", "Driving licence"}  # riders upload these themselves
MISSING = {(5, "Visa"), (11, "Medical test"), (17, "Driving licence")}  # (rider number, type) never recorded
PENDING = {1, 2}  # these riders' medical tests are fresh uploads waiting for an operator
PASSWORD_PROTECTED = {"Employment contract"}  # downloaded as a PDF locked with the rider's birthday
# Where each document's expiry lands, in days from today, and how often: most papers are
# fine, a few need attention, so the demo looks like a real roster rather than a fire.
EXPIRY_OFFSETS = [-20, -3, 5, 12, 25, 40, 55, 70, 85, 150, 240, 330, 420, 510]
EXPIRY_WEIGHTS = [2, 3, 3, 3, 4, 4, 4, 4, 4, 15, 15, 15, 12, 12]
SETTINGS = {
    "payout_period": "calendar_month",  # placeholder: unconfirmed, see docs/open-questions.md
    "instalment_clock": "deployment_date",  # or "common_date"
    "instalment_common_date": "",
    "instalment_mode": "fixed",  # or "earnings_linked"
    "instalment_months": "12",
}
ONBOARDING_COSTS = {"Visa": "3000.00", "Medical test": "350.00", "Emirates ID": "370.00", "Driving licence": "2400.00"}
RIDERS = 25
WITHOUT_LOGIN = 2  # left without a login to demo "create login"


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

    def add_login(email: str, role: str, **fields) -> None:
        password = secrets.token_urlsafe(9)
        db.session.add(User(email=email, role=role, password_hash=hasher.hash(password), must_change_password=False, **fields))
        logins.append((role, email, password))

    types = [  # renewal cycles and timing: unknown
        DocumentType(market=MARKET, name=name, rider_uploads=name in RIDER_UPLOADS, password_protected=name in PASSWORD_PROTECTED)
        for name in DOCUMENT_TYPES
    ]
    contract_pdf = fake_pdf("FAKE EMPLOYMENT CONTRACT - TEST DATA ONLY")
    medical_pdf = fake_pdf("FAKE MEDICAL TEST - TEST DATA ONLY")
    db.session.add_all(types)
    db.session.add(RateCard(market=MARKET, per_order_rate=Decimal("9.00"), effective_from=date(now.year - 1, 1, 1), is_placeholder=True))
    db.session.add_all(Setting(key=k, market=MARKET, value=v) for k, v in SETTINGS.items())

    add_login("operator@example.com", "operator", operator_markets=[OperatorMarket(market=MARKET)])

    names = rng.sample([f"{first} {last}" for first in FIRST for last in LAST], RIDERS)
    for n, name in enumerate(names, start=1):
        rider = Rider(
            full_name=name,
            market=MARKET,
            nationality=rng.choice(NATIONALITIES),
            phone=f"+971 50 000 {n:04d}",
            date_of_birth=(now - timedelta(days=rng.randint(21 * 365, 45 * 365))).isoformat(),
            deployment_date=now - timedelta(days=rng.randint(10, 600)),
            status="onboarding" if n % 8 == 0 else "active",
            manpower_partner=rng.choice(PARTNERS),
        )
        db.session.add(rider)
        for doc_type in types:
            expiry = now + timedelta(days=rng.choices(EXPIRY_OFFSETS, EXPIRY_WEIGHTS)[0])
            if (n, doc_type.name) in MISSING:
                continue
            contract = contract_pdf if doc_type.password_protected else None
            if n in PENDING and doc_type.name == "Medical test":
                db.session.add(Document(
                    rider=rider, document_type=doc_type, document_number=f"TEST-MED-{n:03d}NEW",
                    issue_date=now - timedelta(days=3), expiry_date=now + timedelta(days=362),
                    file_data=medical_pdf, file_type="application/pdf", file_name="medical-test.pdf", file_uploaded_at=utcnow(),
                ))
                continue
            db.session.add(Document(
                rider=rider,
                document_type=doc_type,
                document_number=f"TEST-{doc_type.name[:3].upper()}-{n:03d}{rng.randint(100, 999)}",
                issue_date=expiry - timedelta(days=730),
                expiry_date=expiry,
                file_data=contract,
                file_type="application/pdf" if contract else None,
                file_name="employment-contract.pdf" if contract else None,
            ))
        for item, amount in ONBOARDING_COSTS.items():
            db.session.add(OnboardingCost(rider=rider, item=item, amount=Decimal(amount), funded_date=rider.deployment_date))
        if n <= RIDERS - 3:  # the last three riders have no asset yet
            interval = rng.choice([30, 60, 90])
            last = now - timedelta(days=rng.randint(0, interval + 20))
            asset = Asset(
                market=MARKET,
                type="bike" if n % 4 else "cycle",
                identifier=f"TEST-{'BK' if n % 4 else 'CY'}-{n:03d}",
                owner="unknown",
                rider=rider,
                service_interval_days=interval,
                last_service_date=last,
            )
            db.session.add_all([asset, MaintenanceEvent(asset=asset, event_date=last, type="service", notes="Seed data")])
        if n <= RIDERS - WITHOUT_LOGIN:
            add_login(f"rider{n:02d}@example.com", "rider", rider=rider)

    for n in range(RIDERS - 2, RIDERS + 1):  # three spare bikes in the pool
        db.session.add(Asset(market=MARKET, type="bike", identifier=f"TEST-BK-P{n:02d}", service_interval_days=60, last_service_date=now))

    db.session.commit()
    # Fake order counts (data/sample-orders.csv, static): the earliest month is closed so riders see a final ledger.
    imported, problems = payouts.import_orders(SAMPLE_ORDERS.read_bytes(), [MARKET])
    first = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.market == MARKET).order_by(PayoutPeriod.start_date))
    if first:
        payouts.close(first)
    click.echo("Seeded fake UAE data. Dummy logins (shown once, not stored anywhere):")
    for role, email, password in logins:
        click.echo(f"  {role:<8} {email:<26} {password}")
    click.echo(f"Imported {imported} fake order rows ({len(problems)} skipped).")
