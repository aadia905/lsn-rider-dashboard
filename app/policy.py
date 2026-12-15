"""Who may see what, in one place.

Deny by default: every route needs a login unless its endpoint is in PUBLIC_ENDPOINTS.
Operators see riders in their own markets; a rider sees only themselves, always by
the id on their own login, never by an id from the URL or a form.
"""

import hashlib
import logging
import time
import uuid
from urllib.parse import urlsplit

import sqlalchemy as sa
from flask import abort, current_app, g, redirect, request, session, url_for

from .models import AuditEvent, Rider, User, db

PUBLIC_ENDPOINTS = {"auth.login", "health", "static", "api.upload"}  # the API checks its own bearer key
ALLOWED_BEFORE_PASSWORD_CHANGE = {"auth.change_password", "auth.logout", "static"}

audit_log = logging.getLogger("audit")


def audit(event: str, user_id: uuid.UUID | None = None, detail: str | None = None) -> None:
    """Record a security event. Pass ids and route names only, never personal data."""
    db.session.add(AuditEvent(event=event, user_id=user_id, detail=detail))
    db.session.commit()
    audit_log.info("%s user=%s %s", event, user_id, detail or "")


def audit_throttled(event: str, user_id: uuid.UUID | None = None, detail: str | None = None, limit: int = 10) -> None:
    """For events anyone can trigger (failed logins, denied API calls): the first `limit` per address per minute get a database
    row; the rest are only logged, so a flood can't fill the table. shortcut: per process; fine for one worker."""
    now = time.monotonic()
    slot = current_app.extensions.setdefault("audit_flood", {}).setdefault((event, request.remote_addr), [now, 0])
    if now - slot[0] > 60:
        slot[:] = [now, 0]
    slot[1] += 1
    if slot[1] <= limit:
        audit(event, user_id, detail)
    else:
        audit_log.info("%s user=%s %s (not stored: over %d a minute from one address)", event, user_id, detail or "", limit)


def session_fingerprint(user: User) -> str:
    # Changes whenever the password changes, which ends every older session.
    return hashlib.sha256(user.password_hash.encode()).hexdigest()[:16]


def start_session(user: User) -> None:
    session.clear()  # fresh session on login: no fixation
    session.permanent = True  # idle timeout = PERMANENT_SESSION_LIFETIME
    session["user_id"] = str(user.id)
    session["fp"] = session_fingerprint(user)


def _load_user() -> User | None:
    try:
        user = db.session.get(User, uuid.UUID(session.get("user_id", "")))
    except ValueError:
        user = None
    if user is not None and user.active and session.get("fp") == session_fingerprint(user):
        return user
    session.clear()
    return None


def enforce_login():
    """App-wide before_request hook."""
    g.user = _load_user() if "user_id" in session else None
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path if request.method == "GET" else None))
    if g.user.must_change_password and request.endpoint not in ALLOWED_BEFORE_PASSWORD_CHANGE:
        return redirect(url_for("auth.change_password"))
    return None


def role_required(role: str):
    """Blueprint-wide guard: bp.before_request(role_required("operator"))."""

    def guard():
        if g.user.role != role:
            audit("denied", g.user.id, request.endpoint)
            abort(403)

    return guard


def super_required():
    """Only the mega operator manages other operators."""
    if not g.user.is_super:
        audit("denied", g.user.id, request.endpoint)
        abort(403)


def home_url(user: User) -> str:
    return url_for("operator.home" if user.role == "operator" else "rider.home")


def riders_query(user: User) -> sa.Select:
    """Riders this user may see."""
    query = sa.select(Rider)
    if user.role == "operator":
        return query.where(Rider.market.in_(user.markets))
    return query.where(Rider.id == user.rider_id)


def get_rider_or_404(user: User, rider_id: uuid.UUID) -> Rider:
    """Out of scope looks exactly like missing, so ids can't be probed."""
    rider = db.session.scalar(riders_query(user).where(Rider.id == rider_id))
    if rider is None:
        abort(404)
    return rider


def safe_next(target: str | None) -> str | None:
    """Only same-site relative paths, so ?next= can't send anyone off-site."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return None
    parts = urlsplit(target)
    return target if not parts.scheme and not parts.netloc else None
