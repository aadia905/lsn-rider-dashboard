"""`flask ensure-super-operator`: create or update the mega operator from the environment,
and make sure every market has its tracked document types.

SUPER_OPERATOR_EMAIL and SUPER_OPERATOR_PASSWORD come from .env (scripts/init-env.sh writes
them), never from the repo. The container runs this on every start, so .env is the source
of truth: change the values there and restart. Any other account loses mega rights.
"""

import os

import click
import sqlalchemy as sa
from flask.cli import with_appcontext

from .auth import check_password, hasher
from .forms import PASSWORD_MIN
from .documents import ensure_types
from .models import MARKET_TZ, User, db
from .policy import audit


@click.command("ensure-super-operator")
@with_appcontext
def ensure_super_operator() -> None:
    for market in MARKET_TZ:  # also on every start, so riders on a fresh install can upload before any operator has
        ensure_types(market)
    email = os.environ.get("SUPER_OPERATOR_EMAIL", "").strip().lower()
    password = os.environ.get("SUPER_OPERATOR_PASSWORD", "")
    if not email:
        click.echo("SUPER_OPERATOR_EMAIL not set: no mega operator.")
        return
    if len(password) < PASSWORD_MIN:
        raise click.ClickException(f"SUPER_OPERATOR_PASSWORD must be at least {PASSWORD_MIN} characters.")

    user = db.session.scalar(sa.select(User).where(User.email == email))
    if user is None:
        user = User(email=email, role="operator", password_hash=hasher.hash(password))
        db.session.add(user)
    elif user.role != "operator":
        raise click.ClickException("That email belongs to a rider login. Pick another SUPER_OPERATOR_EMAIL.")
    elif not check_password(user, password):
        user.password_hash = hasher.hash(password)  # .env changed: the old password stops working
    user.is_super, user.active, user.must_change_password = True, True, False
    db.session.flush()  # gives a new user its id, so the query below can't match it
    for other in db.session.scalars(sa.select(User).where(User.is_super, User.id != user.id)):
        other.is_super = False
    db.session.commit()
    audit("super_operator_ensured", user.id)
    click.echo("Mega operator ready.")
