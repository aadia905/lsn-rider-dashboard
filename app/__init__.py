import logging
import os
from datetime import date, timedelta, timezone

from flask import Flask, g, jsonify, render_template, request, session
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.middleware.proxy_fix import ProxyFix
from flask_migrate import Migrate
from flask_talisman import Talisman
from flask_wtf.csrf import CSRFError, CSRFProtect
from cryptography.exceptions import InvalidTag
import sqlalchemy as sa
from werkzeug.exceptions import HTTPException, InternalServerError

limiter = Limiter(get_remote_address, storage_uri="memory://")
csrf = CSRFProtect()
migrate = Migrate()

CSP = {
    "default-src": "'self'",
    "object-src": "'none'",
    "base-uri": "'none'",
    "form-action": "'self'",
    "frame-ancestors": "'none'",
    # shortcut: OpenStreetMap's free tiles allow light use only; switch to a paid tile provider before many operators use the map
    "img-src": "'self' https://tile.openstreetmap.org",
}


def create_app(test_config: dict | None = None) -> Flask:
    from . import api, auth, operator, rider
    from .bootstrap import ensure_super_operator
    from .crypto import load_key
    from .documents import shown
    from .expiry import bucket, days_left_text
    from .models import CURRENCY, MARKET_TZ, db, today
    from .policy import enforce_login
    from .alerts import send_alerts_command
    from .seed import seed_command
    from .workflows import run_daily_command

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
    # HSTS is only sent on requests that look like https, which needs PROXY_HOPS. Set HSTS=true to send it regardless
    # when TLS ends at the proxy (tailscale serve, Cloudflare Tunnel) and the site is only ever reached over https.
    send_hsts = env.get("HSTS", "false").lower() == "true"

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    db.init_app(app)
    migrate.init_app(app, db)

    @app.before_request
    def batch_upload_limit():
        # Registered before CSRFProtect, which reads the form first: the batch route takes up to 20 files of 5 MB.
        from .bulk import BATCH_BYTES
        if request.endpoint == "operator.bulk_stage" and "user_id" in session:  # signed cookie: anonymous posts keep 6 MB
            request.max_content_length = BATCH_BYTES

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
    for blueprint in (auth.bp, operator.bp, rider.bp, api.bp):
        app.register_blueprint(blueprint)
    app.cli.add_command(seed_command)
    app.cli.add_command(ensure_super_operator)
    app.cli.add_command(send_alerts_command)
    app.cli.add_command(run_daily_command)
    app.add_template_global(bucket)
    app.add_template_filter(lambda iso: date.fromisoformat(iso).strftime("%d %b %Y"), "fmt_iso_date")
    app.add_template_global(days_left_text)
    app.add_template_global(shown, "doc_details")
    app.add_template_filter(lambda v: f"•••• {v[-4:]}" if v else "—", "mask")
    app.add_template_filter(lambda utc, market: utc.replace(tzinfo=timezone.utc).astimezone(MARKET_TZ[market]).strftime("%d %b %Y %H:%M"),
                            "local_time")  # a stored UTC time, shown in the market's own zone  # IBANs on screen: the last four only
    app.add_template_filter(lambda v, market="UAE": f"{CURRENCY[market]} {v:,.2f}".replace(f"{CURRENCY[market]} -", f"−{CURRENCY[market]} "), "money")

    @app.context_processor
    def dubai_date():
        return {"dubai_today": today()}

    @app.get("/health")
    @limiter.exempt
    def health():
        try:
            db.session.execute(sa.text("SELECT 1"))
        except Exception:  # the database is down: the compose healthcheck and the scheduler should see that
            app.logger.exception("Health check: database unreachable")
            return {"status": "database unreachable"}, 503
        return {"status": "ok"}

    @app.after_request
    def no_store_when_logged_in(response):
        if g.get("user") is not None:
            response.headers["Cache-Control"] = "no-store"
        if send_hsts:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):  # client systems get JSON, never an HTML page
            return jsonify(error=error.name, detail=error.description), error.code
        expired_form = isinstance(error, CSRFError)  # usually a page left open past the session timeout
        return render_template("error.html", code=error.code, name=error.name, expired_form=expired_form), error.code

    @app.errorhandler(Exception)
    def unhandled_error(error):
        db.session.rollback()
        if any(isinstance(e, InvalidTag) for e in (error, error.__cause__, error.__context__)):
            app.logger.critical("Stored data can't be decrypted: DATA_ENCRYPTION_KEY is not the key it was written with")
        app.logger.exception("Unhandled error")  # full detail in the server log only
        if request.path.startswith("/api/"):
            return jsonify(error="Internal Server Error"), 500
        return render_template("error.html", code=500, name=InternalServerError().name), 500

    return app
