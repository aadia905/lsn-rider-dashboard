import hashlib
import logging
import os
from functools import cache
from datetime import date, timedelta

from flask import Flask, g, render_template
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_migrate import Migrate
from flask_talisman import Talisman
from flask_wtf.csrf import CSRFError, CSRFProtect
from werkzeug.exceptions import HTTPException, InternalServerError

limiter = Limiter(get_remote_address, storage_uri="memory://")
csrf = CSRFProtect()
migrate = Migrate(render_as_batch=True)  # SQLite dev databases can alter tables too

CSP = {
    "default-src": "'self'",
    "object-src": "'none'",
    "base-uri": "'none'",
    "form-action": "'self'",
    "frame-ancestors": "'none'",
}


def create_app(test_config: dict | None = None) -> Flask:
    from . import auth, operator, ops_compliance, ops_fleet, ops_home, ops_pay, ops_people, reports  # noqa: F401 (routes on operator.bp)
    from .compliance import run_daily_command
    from .bootstrap import ensure_super_operator
    from .crypto import load_key
    from .expiry import bucket, days_left_text
    from .models import CURRENCY, NATIONAL_ID, db, today
    from .policy import enforce_login
    from .alerts import send_alerts_command
    from .seed import seed_command

    app = Flask(__name__)
    env = os.environ
    app.config.update(
        SECRET_KEY=env.get("SECRET_KEY"),
        SQLALCHEMY_DATABASE_URI=env.get("DATABASE_URL"),
        DATA_ENCRYPTION_KEY=env.get("DATA_ENCRYPTION_KEY"),
        SESSION_COOKIE_SECURE=env.get("SESSION_COOKIE_SECURE", "true") == "true",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=int(env.get("SESSION_IDLE_MINUTES", "30"))),
        MAX_CONTENT_LENGTH=6 * 1024 * 1024,  # uploads are capped at 5 MB in app/files.py
        ALERTS_EMAIL_ENABLED=env.get("ALERTS_EMAIL_ENABLED", "false").lower() == "true",  # stub sender either way
    )
    app.config.update(test_config or {})

    if len(app.config["SECRET_KEY"] or "") < 32:
        raise RuntimeError("SECRET_KEY must be set to at least 32 random characters")
    if not app.config["SQLALCHEMY_DATABASE_URI"]:
        raise RuntimeError("DATABASE_URL must be set")
    load_key(app.config["DATA_ENCRYPTION_KEY"])
    if hops := int(env.get("PROXY_HOPS", "0")):
        # Behind Cloudflare Tunnel (or another proxy): take the visitor's address and https from the
        # proxy's headers, so the login limit is per visitor. Only set it when the proxy is the sole way in.
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)
    limiter.init_app(app)
    Talisman(
        app,
        force_https=False,  # TLS ends at the proxy (tailscale serve); HSTS is still sent over HTTPS
        content_security_policy=CSP,
        frame_options="DENY",
        session_cookie_secure=app.config["SESSION_COOKIE_SECURE"],
    )

    app.before_request(enforce_login)
    for blueprint in (auth.bp, operator.bp):
        app.register_blueprint(blueprint)
    app.cli.add_command(seed_command)
    app.cli.add_command(ensure_super_operator)
    app.cli.add_command(send_alerts_command)
    app.cli.add_command(run_daily_command)
    app.add_template_global(bucket)

    @cache
    def fingerprint(filename: str) -> str:
        with open(os.path.join(app.static_folder, filename), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:10]

    @app.url_defaults
    def static_version(endpoint, values):
        """?v=<content hash> on static URLs: a release changes the URL, so no browser or CDN keeps an old stylesheet."""
        if endpoint == "static" and "filename" in values:
            values.setdefault("v", fingerprint(values["filename"]))
    app.add_template_filter(lambda iso: date.fromisoformat(iso).strftime("%d %b %Y"), "fmt_iso_date")
    app.add_template_global(days_left_text)
    from .fleet import to_local

    def market() -> str:
        return g.user.markets[0] if getattr(g, "user", None) else "UAE"

    def cash(v) -> str:
        c = CURRENCY[market()]
        return f"{c} {v:,.2f}".replace(f"{c} -", f"−{c} ")

    app.add_template_filter(cash, "cash")
    app.add_template_filter(lambda utc: to_local(utc, market()), "local")

    @app.context_processor
    def market_date():
        now = today(market())  # pages may pass their own today
        return {"dubai_today": now, "today": now, "timedelta": timedelta, "market": market(), "currency": CURRENCY[market()],
                "id_name": NATIONAL_ID[market()]}

    @app.get("/health")
    @limiter.exempt
    def health():
        return {"status": "ok"}

    @app.after_request
    def no_store_when_logged_in(response):
        if g.get("user") is not None:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        expired_form = isinstance(error, CSRFError)  # usually a page left open past the session timeout
        return render_template("error.html", code=error.code, name=error.name, expired_form=expired_form), error.code

    @app.errorhandler(Exception)
    def unhandled_error(error):
        db.session.rollback()
        app.logger.exception("Unhandled error")  # full detail in the server log only
        return render_template("error.html", code=500, name=InternalServerError().name), 500

    return app
