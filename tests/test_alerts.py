"""Email alerts: off by default; when on, a stub logs ids and counts, never addresses or contents."""

import logging
from datetime import timedelta

from app.alerts import build_alerts
from app.models import Document, DocumentType, db, today

from .conftest import make_rider, make_user


def setup():
    visa = DocumentType(market="UAE", name="Visa")
    late, fine = make_rider("Late Rider"), make_rider("Fine Rider")
    for rider, days in ((late, -2), (fine, 200)):
        db.session.add(Document(rider=rider, document_type=visa, document_number=f"TEST-{days}",
                                issue_date=today() - timedelta(days=800), expiry_date=today() + timedelta(days=days)))
    db.session.commit()
    return make_user("late@example.com", rider=late), make_user("fine@example.com", rider=fine), make_user("op@example.com", role="operator")


def test_off_by_default_sends_nothing(app, caplog):
    setup()
    result = app.test_cli_runner().invoke(args=["send-alerts"])
    assert "Email alerts are off" in result.output
    assert "alert_email_stub" not in caplog.text


def test_only_people_with_something_due_get_one(app):
    late, fine, op = setup()
    alerts = {user.id: lines for user, _, lines in build_alerts()}
    assert set(alerts) == {late.id, op.id}
    assert alerts[late.id][0].startswith("Visa: expired")
    assert alerts[op.id] == ["1 expired", "0 due within 30 days"]


def test_when_on_the_stub_logs_ids_only(app, caplog):
    late, _, op = setup()
    app.config["ALERTS_EMAIL_ENABLED"] = True
    with caplog.at_level(logging.INFO, logger="alerts"):
        result = app.test_cli_runner().invoke(args=["send-alerts"])
    assert "2 alert email(s) passed to the stub sender" in result.output
    assert f"user={late.id}" in caplog.text and f"user={op.id}" in caplog.text
    assert "@example.com" not in caplog.text and "Late Rider" not in caplog.text and "Visa" not in caplog.text
