import re
from datetime import timedelta

import sqlalchemy as sa
from markupsafe import escape

from app import create_app, limiter
from app.auth import LOGIN_FAILED as _LOGIN_FAILED
from app.models import AuditEvent, User, db, utcnow

from .conftest import PASSWORD, login, make_user
from .test_team import MEGA_PW, make_mega

LOGIN_FAILED = str(escape(_LOGIN_FAILED))  # as it appears in the HTML


def events():
    return db.session.scalars(sa.select(AuditEvent.event).order_by(AuditEvent.id)).all()


def test_login_goes_home_and_ignores_email_case(client):
    make_user("op@example.com")
    assert login(client, "op@example.com").headers["Location"] == "/operator/"
    client.post("/logout")
    assert login(client, "OP@example.com ").headers["Location"] == "/operator/"
    assert events() == ["login", "logout", "login"]
    assert client.get("/me/").status_code == 404  # there is no rider app


def test_wrong_password_and_unknown_email_look_the_same(client):
    make_user("op@example.com")
    wrong = login(client, "op@example.com", "not the password").get_data(as_text=True)
    unknown = login(client, "nobody@example.com").get_data(as_text=True)
    assert LOGIN_FAILED in wrong and LOGIN_FAILED in unknown
    assert events() == ["login_failed", "login_failed"]


def test_login_ignores_offsite_next(client):
    make_user("op@example.com")
    response = login(client, "op@example.com", query_string={"next": "//evil.example/"})
    assert response.headers["Location"] == "/operator/"


def test_temp_password_flow(app, client, monkeypatch):
    make_mega(app, monkeypatch)
    login(client, "mega@example.com", MEGA_PW)
    page = client.post("/operator/team", data={"email": "New@Example.com", "markets": ["UAE"], "team": "ops"}).get_data(as_text=True)
    temp = re.search(r"<code>(.+?)</code>", page).group(1)
    client.post("/logout")

    login(client, "new@example.com", temp)
    response = client.get("/operator/")
    assert response.headers["Location"] == "/password"  # nothing else until the password is changed
    response = client.post("/password", data={"current_password": temp, "new_password": "my own password 1", "confirm": "my own password 1"})
    assert response.headers["Location"] == "/operator/"
    assert client.get("/operator/").status_code == 200
    user = db.session.scalar(sa.select(User).where(User.email == "new@example.com"))
    assert not user.must_change_password and user.temp_password_expires_at is None


def test_expired_temp_password_is_refused(client):
    user = make_user("new@example.com", must_change=True)
    user.temp_password_expires_at = utcnow() - timedelta(minutes=1)
    db.session.commit()
    assert LOGIN_FAILED in login(client, "new@example.com").get_data(as_text=True)


def test_reset_ends_the_operators_open_sessions(app, client, monkeypatch):
    make_mega(app, monkeypatch)
    op = make_user("op@example.com")
    login(client, "op@example.com")
    assert client.get("/operator/").status_code == 200

    mega = app.test_client()
    login(mega, "mega@example.com", MEGA_PW)
    assert mega.post(f"/operator/team/{op.id}/reset-password").status_code == 200
    assert client.get("/operator/").headers["Location"].startswith("/login")


def test_password_change_rejects_wrong_current_and_short_new(client):
    make_user("op@example.com")
    login(client, "op@example.com")
    page = client.post("/password", data={"current_password": "wrong", "new_password": "long enough pw", "confirm": "long enough pw"})
    assert "isn&#39;t your current password" in page.get_data(as_text=True)
    page = client.post("/password", data={"current_password": PASSWORD, "new_password": "short", "confirm": "short"})
    assert "at least 12 characters" in page.get_data(as_text=True)


def test_csrf_is_enforced(app, client):
    app.config["WTF_CSRF_ENABLED"] = True
    make_user("op@example.com")
    assert login(client, "op@example.com").status_code == 400


def test_login_is_rate_limited(app, client):
    app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(app)
    codes = [login(client, "nobody@example.com").status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]


def test_behind_a_proxy_each_visitor_has_their_own_login_limit(app, monkeypatch):
    def attempts(app, ip):
        client = app.test_client()
        return [client.post("/login", data={"email": "nobody@example.com", "password": "x" * 12},
                            headers={"X-Forwarded-For": ip}).status_code for _ in range(6)]

    app.config["RATELIMIT_ENABLED"] = True
    limiter.init_app(app)
    assert attempts(app, "203.0.113.1")[-1] == 429
    assert attempts(app, "203.0.113.2")[0] == 429  # no PROXY_HOPS: the header is ignored, one shared limit

    monkeypatch.setenv("PROXY_HOPS", "1")
    proxied = create_app({**app.config, "RATELIMIT_ENABLED": True})
    with proxied.app_context():
        db.create_all()
        assert attempts(proxied, "203.0.113.3")[-1] == 429
        assert attempts(proxied, "203.0.113.4")[0] == 200  # a second visitor isn't locked out by the first


def test_security_headers(client):
    make_user("op@example.com")
    headers = client.get("/login").headers
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["X-Content-Type-Options"] == "nosniff"
    login(client, "op@example.com")
    assert client.get("/operator/").headers["Cache-Control"] == "no-store"


def test_health_is_public(client):
    assert client.get("/health").json == {"status": "ok"}
