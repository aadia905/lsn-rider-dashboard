"""Saudi Arabia: its own currency, its own national ID, no UAE WPS file; and sedans, which drive like bikers."""
from datetime import date, timedelta
from decimal import Decimal as D

from app import compliance, pay
from app.models import Client, DailyActivity, Document, DocumentType, RateCard, RiderClient, db, today

from .conftest import login, make_rider, make_user


def ksa_sedan():
    shop = Client(market="KSA", name="Test KSA Client", pay_frequency="weekly", working_days_week=6)
    db.session.add(shop)
    db.session.flush()
    db.session.add(RateCard(market="KSA", client_id=shop.id, name="Sedan flat", mode="sedan", effective_from=date(2026, 1, 1),
                            status="active", per_order_rate=D("12.00")))
    rider = make_rider("Sedan Rider", market="KSA")
    rider.mode, rider.status, rider.staff_id, rider.platform_id = "sedan", "active", "FH-2001", "DA-2001"
    rider.iban, rider.bank_name = "SA0380000000608010167519", "Test Bank"
    rider.client_links = [RiderClient(client_id=shop.id, store="RUH-01")]
    db.session.commit()
    return shop, rider


def test_a_ksa_run_pays_in_riyals_through_the_bank_file_not_the_uae_wps_file(app, client):
    shop, rider = ksa_sedan()
    monday = today() - timedelta(days=today().weekday() + 7)
    db.session.add(DailyActivity(rider_id=rider.id, client_id=shop.id, store="RUH-01", work_date=monday, orders_count=10, login_minutes=480))
    no_iban = make_rider("No Iban Rider", market="KSA")
    no_iban.mode, no_iban.status, no_iban.staff_id = "sedan", "active", "FH-2002"
    no_iban.client_links = [RiderClient(client_id=shop.id, store="RUH-01")]
    db.session.add(DailyActivity(rider_id=no_iban.id, client_id=shop.id, store="RUH-01", work_date=monday, orders_count=5, login_minutes=480))
    for email in ("maker@example.com", "checker@example.com"):
        make_user(email, markets=("KSA",)).team = "finance"
    period = pay.period_for("KSA", "weekly", monday)
    db.session.commit()
    login(client, "maker@example.com")
    client.post(f"/operator/pay/{period.id}/calculate")
    checker = app.test_client()
    login(checker, "checker@example.com")
    approved = checker.post(f"/operator/pay/{period.id}/approve", follow_redirects=True).get_data(as_text=True)
    assert "Download the bank file" in approved and "WPS" not in approved.split("Download the")[1][:20]
    db.session.refresh(period)
    assert period.state == "approved"
    page = checker.get(f"/operator/pay/{period.id}").get_data(as_text=True)
    assert "WPS salary file" not in page and "Bank file" in page
    assert "The bank file leaves out 1 rider (SAR 60.00)" in page and "No Iban Rider" in page
    assert checker.get(f"/operator/pay/{period.id}/wps.sif").status_code == 404
    bank = checker.get(f"/operator/pay/{period.id}/bank.csv").get_data(as_text=True)
    assert "FH-2001" in bank and "120.00,SAR" in bank and "FH-2002" not in bank  # 10 sedan orders x 12.00; no IBAN, not in the file


def test_a_sedan_needs_a_licence_and_a_ksa_rider_an_iqama(app):
    _, rider = ksa_sedan()
    for name in ("Iqama", "Driving licence"):
        kind = DocumentType(market="KSA", name=name)
        db.session.add(Document(rider=rider, document_type=kind, document_number="TEST-1", issue_date=date(2024, 1, 1),
                                expiry_date=today() - timedelta(days=1)))
    db.session.commit()
    gate = compliance.gate_of(rider)
    assert gate.vehicle == "block" and gate.label == "Blocked from vehicle"  # a sedan drives, so an expired licence keeps it off
    assert gate.warn_why == "Iqama expired"


def test_static_files_carry_a_content_fingerprint_so_releases_bust_caches(client):
    page = client.get("/login").get_data(as_text=True)
    assert "/static/app.css?v=" in page
    href = page.split("/static/app.css?v=")[1].split('"')[0]
    assert len(href) == 10 and client.get(f"/static/app.css?v={href}").status_code == 200
