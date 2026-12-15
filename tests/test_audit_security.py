"""Audit fixes: security, auth, rider self-service, API, imports."""

import base64
import io
import os
from datetime import timedelta

import pytest
import sqlalchemy as sa
from cryptography.exceptions import InvalidTag

from app import create_app, imports, limiter
from app.files import fake_pdf
from app.models import ApiKey, Asset, AuditEvent, Document, DocumentType, Rider, TrafficFine, db, today, utcnow
from app.ops_admin import hash_token

from .conftest import PASSWORD, login, make_rider, make_user

PDF = fake_pdf("TEST FILE")


def events():
    return db.session.scalars(sa.select(AuditEvent.event).order_by(AuditEvent.id)).all()


# --- I1 login limit ---------------------------------------------------------------------------------

def test_successful_logins_do_not_count_toward_the_limit(app):
    app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(app)
    for n in range(7):
        make_user(f"op{n}@example.com", role="operator")
    assert [login(app.test_client(), f"op{n}@example.com").status_code for n in range(7)] == [302] * 7


def test_one_accounts_failures_do_not_lock_another_account_on_the_same_address(app):
    app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(app)
    make_user("good@example.com", role="operator")
    codes = [login(app.test_client(), "victim@example.com", "wrong").status_code for _ in range(6)]
    assert codes[-1] == 429
    assert login(app.test_client(), "good@example.com").status_code == 302


# --- I2 verified document stays current ---------------------------------------------------------------

def _upload(client, medical, expires):
    return client.post("/me/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": "TEST-MED-9", "issue_date": (today() - timedelta(days=2)).isoformat(),
        "expiry_date": expires.isoformat(), "file": (io.BytesIO(PDF), "scan.pdf")})


def test_rider_upload_waits_beside_a_verified_document_until_approved(client):
    medical = DocumentType(market="UAE", name="Medical test", rider_uploads=True)
    rider = make_rider()
    old = Document(rider=rider, document_type=medical, document_number="TEST-OLD", expiry_date=today() + timedelta(days=5), verified_at=utcnow())
    db.session.add_all([medical, old])
    make_user("rider@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    login(client, "rider@example.com")
    assert _upload(client, medical, today() + timedelta(days=300)).status_code == 302
    new = db.session.scalar(sa.select(Document).where(Document.id != old.id))
    assert db.session.get(Document, old.id).state == "current" and new.state == "pending"
    assert "waiting for your operator" in client.get("/me/").get_data(as_text=True)
    client.post("/logout")
    login(client, "op@example.com")
    assert "Test Rider" in client.get("/operator/uploads").get_data(as_text=True)
    client.post(f"/operator/documents/{new.id}/review", data={"approve": "ok"})
    assert (db.session.get(Document, old.id).state, db.session.get(Document, new.id).state) == ("superseded", "current")


def test_turning_down_a_pending_upload_leaves_the_verified_one(client):
    medical = DocumentType(market="UAE", name="Medical test", rider_uploads=True)
    rider = make_rider()
    old = Document(rider=rider, document_type=medical, document_number="TEST-OLD", expiry_date=today() + timedelta(days=5), verified_at=utcnow())
    db.session.add_all([medical, old])
    make_user("rider@example.com", rider=rider)
    make_user("op@example.com", role="operator")
    login(client, "rider@example.com")
    _upload(client, medical, today() + timedelta(days=300))
    new = db.session.scalar(sa.select(Document).where(Document.id != old.id))
    client.post("/logout")
    login(client, "op@example.com")
    client.post(f"/operator/documents/{new.id}/review", data={"reject": "1", "reason": "Blurry"})
    assert (db.session.get(Document, old.id).state, db.session.get(Document, new.id).state) == ("current", "revoked")


def test_far_future_expiry_is_refused(client):
    medical = DocumentType(market="UAE", name="Medical test", rider_uploads=True)
    db.session.add(medical)
    make_user("rider@example.com", rider=make_rider())
    login(client, "rider@example.com")
    page = _upload(client, medical, today().replace(year=today().year + 25)).get_data(as_text=True)
    assert "Check the year" in page


# --- I3 vehicles ----------------------------------------------------------------------------------------

def test_rider_cannot_rename_a_company_vehicle_but_can_edit_their_own(client):
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    asset = Asset(market="UAE", type="bike", identifier="A11111", owner="lsn", rider_id=rider.id)
    db.session.add(asset)
    db.session.commit()
    login(client, "rider@example.com")
    client.post("/me/vehicle", data={"type": "bike", "plate_code": "B", "plate_number": "2222"})
    assert db.session.get(Asset, asset.id).identifier == "A11111"
    asset.owner = "rider"
    db.session.commit()
    client.post("/me/vehicle", data={"type": "bike", "plate_code": "B", "plate_number": "2222"})
    assert db.session.get(Asset, asset.id).identifier == "B2222"
    assert "from=bike A11111" in db.session.scalars(sa.select(AuditEvent.detail).where(AuditEvent.event == "vehicle_saved")).one()


# --- I4 API scopes, JSON errors ------------------------------------------------------------------------------

def _key(kinds):
    token = "lsn_testtoken" + kinds.replace(",", "")
    db.session.add(ApiKey(name="Sys", market="UAE", token_hash=hash_token(token), prefix=token[:12], created_by=make_user(f"o{len(kinds)}{kinds[:3]}@example.com", "operator").id,
                          kinds=kinds))
    db.session.commit()
    return {"Authorization": f"Bearer {token}"}


def test_api_key_is_limited_to_its_kinds_and_errors_are_json(client):
    headers = _key("roster")
    denied = client.post("/api/v1/orders", data="rider,date,orders\n", headers=headers)
    assert denied.status_code == 403 and denied.is_json
    assert client.post("/api/v1/roster", data="rider,date,start\n", headers=headers).status_code == 200
    for response in (client.post("/api/v1/orders"), client.post("/api/v1/nope", headers=headers)):
        assert response.is_json and response.status_code in (401, 404)
    assert client.post("/api/v1/roster", data="x", headers={"Authorization": "Bearer lsn_testtoken"}).is_json


def test_api_too_large_answers_in_json(client):
    big = client.post("/api/v1/orders", data=b"x" * (7 * 1024 * 1024), headers=_key("orders"))
    assert big.status_code == 413 and big.is_json


def test_api_rate_limited_answers_in_json(app, client):
    app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(app)
    headers = _key("orders")
    codes = [client.post("/api/v1/orders", data="rider,date,orders\n", headers=headers) for _ in range(31)]
    assert codes[-1].status_code == 429 and codes[-1].is_json


def test_key_page_shows_scopes_and_form_default_is_none(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post("/operator/integrations", data={"name": "Sys", "market": "UAE"}).get_data(as_text=True)
    assert "nothing (no kinds were ticked)" in page
    assert db.session.scalar(sa.select(ApiKey.kinds)) == ""
    client.post("/operator/integrations", data={"name": "Sys2", "market": "UAE", "kinds": ["fines"]})
    assert "fines" in client.get("/operator/integrations").get_data(as_text=True)


# --- M1 CSV, M4 fines, backend 9 dates ----------------------------------------------------------------------

def test_orders_template_escapes_formulas():
    assert "'=HYPERLINK" in imports.template("orders", [{"rider": "=HYPERLINK(1)", "date": "2026-12-01", "orders": "1"}])


def test_fine_numbers_are_unique_per_market_only(app):
    for market, plate in (("UAE", "B1"), ("KSA", "K1")):
        db.session.add(Asset(market=market, type="bike", identifier=plate))
    db.session.commit()
    day = today().isoformat()
    row = lambda plate: f"fine_number,plate,offence_at,amount\nF-1,{plate},{day} 10:00,100\n".encode()
    assert imports.run("fines", row("B1"), ["UAE", "KSA"], None)[0] == 1
    assert imports.run("fines", row("K1"), ["UAE", "KSA"], None)[0] == 1  # same number, other market
    assert "already loaded" in imports.run("fines", row("B1"), ["UAE", "KSA"], None)[1][0]
    assert db.session.scalar(sa.select(sa.func.count(TrafficFine.id))) == 2


def test_imports_refuse_dates_far_from_today(app):
    make_rider()
    db.session.commit()
    rider = db.session.scalar(sa.select(Rider))
    rider.staff_id = "UAE-00001"
    db.session.commit()
    loaded, problems = imports.run("attendance", b"rider,date,login\nUAE-00001,2031-01-01,08:00\nUAE-00001,2020-01-01,08:00\n", ["UAE"], None)
    assert loaded == 0 and all("Check the year" in p for p in problems) and len(problems) == 2
    assert imports.run("attendance", f"rider,date,login\nUAE-00001,{today().isoformat()},08:00\n".encode(), ["UAE"], None)[0] == 1


# --- M2 phone ---------------------------------------------------------------------------------------------------

def test_phone_on_two_riders_asks_for_email_and_cannot_be_saved_twice(client):
    for n in (1, 2):
        rider = make_rider(f"Rider {n}")
        rider.phone = "+971 50 111 2222"
        make_user(f"r{n}@example.com", rider=rider)
    db.session.commit()
    assert "more than one account" in login(client, "+971 50 111 2222").get_data(as_text=True)
    assert login(client, "r1@example.com").status_code == 302
    client.post("/logout")
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    rider3 = make_rider("Rider 3")
    page = client.post(f"/operator/riders/{rider3.id}/edit", data={
        "full_name": "Rider 3", "market": "UAE", "nationality": "Testland", "status": "active", "mode": "biker",
        "phone": "+971 50 111 2222", "deployment_date": "2026-01-01"}).get_data(as_text=True)
    assert "already has this number" in page


# --- M3 HSTS, M5, M6, backend 8, 13 -------------------------------------------------------------------------------

def test_hsts_is_sent_when_enabled(app, monkeypatch):
    monkeypatch.setenv("HSTS", "true")
    other = create_app({**app.config})
    with other.app_context():
        assert "max-age" in other.test_client().get("/login").headers["Strict-Transport-Security"]
    assert "Strict-Transport-Security" not in app.test_client().get("/login").headers


def test_operator_payslip_view_is_audited(client):
    from .test_amnet import NOV, active, flat_card, payout, work
    from app import payouts
    from app.models import Client
    a = Client(market="UAE", name="Client Z")
    flat_card(a, "10.00")
    rider = active(a)
    work(rider, a, NOV, 3, 10)
    month = payouts.period_for("UAE", NOV)
    payouts.calculate(month)
    slip = payout(rider, month)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.get(f"/operator/payouts/{slip.id}")
    assert "payslip_viewed" in events()


def test_failed_login_rows_are_capped_per_address(client):
    for _ in range(15):
        login(client, "nobody@example.com", "wrong")
    assert events().count("login_failed") == 10


def test_super_operator_is_not_offered_to_other_operators(app, client, monkeypatch):
    from .test_team import make_mega
    make_mega(app, monkeypatch)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    assert "mega@example.com" not in client.get("/operator/tasks").get_data(as_text=True)


def test_health_checks_the_database(app, client, monkeypatch):
    assert client.get("/health").status_code == 200
    monkeypatch.setattr(db.session, "execute", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert client.get("/health").status_code == 503


def test_wrong_encryption_key_is_logged_plainly(app, client, caplog):
    rider = make_rider()
    rider.phone = "+971 50 000 1111"
    make_user("rider@example.com", rider=rider)
    db.session.commit()
    login(client, "rider@example.com")
    app.config["DATA_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(os.urandom(32)).decode()
    db.session.expire_all()
    assert client.get("/me/").status_code == 500
    assert "DATA_ENCRYPTION_KEY is not the key" in caplog.text


# --- workflow audit: medical test reachable with the real defaults ----------------------------------------------------

def test_rider_can_upload_a_medical_test_with_the_default_types(client):
    from app import documents
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    documents.ensure_types("UAE")
    medical = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == "Medical test"))
    assert medical.rider_uploads and not medical.required
    login(client, "rider@example.com")
    assert _upload(client, medical, today() + timedelta(days=300)).status_code == 302
    assert db.session.scalar(sa.select(Document).where(Document.document_type_id == medical.id)).state == "current"
