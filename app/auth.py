import secrets
from datetime import timedelta

import sqlalchemy as sa
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for

from flask_limiter.util import get_remote_address

from . import limiter
from .forms import ChangePasswordForm, LoginForm
from .crypto import blind_index
from .models import Rider, User, db, phone_key, utcnow
from .policy import audit, audit_throttled, home_url, safe_next, session_fingerprint, start_session

bp = Blueprint("auth", __name__)

hasher = PasswordHasher()  # Argon2id
_DUMMY_HASH = hasher.hash(secrets.token_urlsafe(16))  # verified when the email is unknown, so timing reveals nothing
TEMP_PASSWORD_LIFETIME = timedelta(hours=72)
REMEMBER_EMAIL_COOKIE = "login_email"  # holds the email or phone as typed
LOGIN_FAILED = "That email or phone and password don't match, or your temporary password has expired."


def check_password(user: User | None, password: str) -> bool:
    try:
        hasher.verify(user.password_hash if user else _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return False
    return user is not None


def issue_temp_password(user: User) -> str:
    """Set a fresh temporary password. The caller shows it once and never stores or logs it."""
    temp = secrets.token_urlsafe(12)
    user.password_hash = hasher.hash(temp)
    user.must_change_password = True
    user.temp_password_expires_at = utcnow() + TEMP_PASSWORD_LIFETIME
    return temp


def _temp_expired(user: User) -> bool:
    expires = user.temp_password_expires_at
    return user.must_change_password and expires is not None and expires < utcnow()


AMBIGUOUS_PHONE = "That phone number is on more than one account. Sign in with your email instead."


def _find(login: str) -> tuple[User | None, bool]:
    """(user, ambiguous): by email, or for a rider by the phone number on their profile (digits compared, through its keyed
    hash). A phone on more than one rider matches nobody: which account is meant can't be told."""
    if "@" in login:
        return db.session.scalar(sa.select(User).where(User.email == login.lower())), False
    digits = phone_key(login)
    if len(digits) < 7:
        return None, False
    found = db.session.scalars(sa.select(User).join(Rider, User.rider_id == Rider.id).where(Rider.phone_index == blind_index(digits)).limit(2)).all()
    return (found[0], False) if len(found) == 1 else (None, len(found) > 1)


@bp.get("/")
def index():
    return redirect(home_url(g.user))


def _typed_login() -> str:
    return f"{request.form.get('email', '').strip().lower()[:254]}|{get_remote_address()}"


def _failed(response) -> bool:
    return response.status_code != 302  # only failed attempts count: successful logins never lock anyone out


# Failed attempts only: 5 a minute per account and address, and a looser ceiling per address. Behind a proxy set PROXY_HOPS
# (README), or every visitor shares one address. shortcut: in-memory counts per process; move to Redis with several workers.
@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"], key_func=_typed_login, deduct_when=_failed)
@limiter.limit("30 per minute", methods=["POST"], deduct_when=_failed)
def login():
    if g.user:
        return redirect(home_url(g.user))
    form = LoginForm()
    error = None
    if form.validate_on_submit():
        user, ambiguous = _find(form.email.data.strip())
        if check_password(user, form.password.data) and user.active and not _temp_expired(user):
            if hasher.check_needs_rehash(user.password_hash):
                user.password_hash = hasher.hash(form.password.data)
            user.last_login = utcnow()
            db.session.commit()
            start_session(user)
            audit("login", user.id)
            response = redirect(safe_next(request.args.get("next")) or home_url(user))
            # Remembered past logout and the idle timeout, so only the password needs retyping.
            typed = form.email.data.strip()
            response.set_cookie(REMEMBER_EMAIL_COOKIE, user.email if "@" in typed else typed, max_age=365 * 24 * 3600, httponly=True,
                                samesite="Lax", secure=current_app.config["SESSION_COOKIE_SECURE"])
            return response
        audit_throttled("login_failed", user.id if user else None)
        error = AMBIGUOUS_PHONE if ambiguous else LOGIN_FAILED
    elif not form.is_submitted():
        form.email.data = request.cookies.get(REMEMBER_EMAIL_COOKIE, "")[:254]
    return render_template("auth/login.html", form=form, error=error)


@bp.post("/logout")
def logout():  # POST only, so CSRFProtect covers it
    audit("logout", g.user.id)
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/password", methods=["GET", "POST"])
def change_password():
    form = ChangePasswordForm()
    if form.validate_on_submit():
        if not check_password(g.user, form.current_password.data):
            form.current_password.errors.append("That isn't your current password.")
        elif form.new_password.data == form.current_password.data:
            form.new_password.errors.append("Choose a password different from the current one.")
        else:
            g.user.password_hash = hasher.hash(form.new_password.data)
            g.user.must_change_password = False
            g.user.temp_password_expires_at = None
            db.session.commit()
            session["fp"] = session_fingerprint(g.user)
            audit("password_changed", g.user.id)
            flash("Your password is changed.")
            return redirect(home_url(g.user))
    return render_template("auth/change_password.html", form=form, first_time=g.user.must_change_password)
