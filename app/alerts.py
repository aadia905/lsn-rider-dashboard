"""Email alerts: who would be told what. Off by default; the sender is a stub that logs instead of sending.

Run daily with `flask send-alerts` (from cron or a scheduler; nothing here schedules it). No real email
provider is wired in: when LSN picks one, replace `send()` and keep the rest.
"""

import logging
import sys
from datetime import timedelta

import click
import sqlalchemy as sa
from flask import current_app
from flask.cli import with_appcontext

from .models import Document, Rider, User, db, today

log = logging.getLogger("alerts")
WINDOW_DAYS = 30


def build_alerts() -> list[tuple[User, str, list[str]]]:
    """(recipient, subject, lines) for every rider with a document expired or due within 30 days,
    and a digest for every operator whose markets have any."""
    now = today()
    due = (sa.select(Document).join(Rider)
           .where(Document.state == "current", Document.expiry_date <= now + timedelta(days=WINDOW_DAYS))
           .order_by(Document.expiry_date))
    alerts = []  # shortcut: one query per user, fine for hundreds of riders; group in SQL past that
    for user in db.session.scalars(sa.select(User).where(User.active, User.role == "rider")):
        lines = [f"{d.document_type.name}: {'expired' if d.expiry_date < now else 'runs out'} {d.expiry_date:%d %b %Y}"
                 for d in db.session.scalars(due.where(Document.rider_id == user.rider_id))]
        if lines:
            alerts.append((user, "A document needs renewing", lines))
    for user in db.session.scalars(sa.select(User).where(User.active, User.role == "operator")):
        docs = db.session.scalars(due.where(Rider.market.in_(user.markets))).all()
        expired = sum(d.expiry_date < now for d in docs)
        if docs:
            alerts.append((user, "Documents expiring", [f"{expired} expired", f"{len(docs) - expired} due within {WINDOW_DAYS} days"]))
    return alerts


def send(user: User, subject: str, lines: list[str]) -> None:
    """Stub sender: logs that a message would go out. Ids and counts only, never the address or the contents."""
    log.info("alert_email_stub user=%s lines=%d", user.id, len(lines))


@click.command("send-alerts")
@with_appcontext
def send_alerts_command():
    """Email riders and operators about expired and soon-due documents (a logging stub)."""
    if not current_app.config["ALERTS_EMAIL_ENABLED"]:
        click.echo("Email alerts are off (ALERTS_EMAIL_ENABLED=false). Nothing sent.")
        return
    try:
        alerts = build_alerts()
        for user, subject, lines in alerts:
            send(user, subject, lines)
    except Exception:
        log.exception("send-alerts FAILED")
        click.echo("send-alerts FAILED (see the traceback above).", err=True)
        sys.exit(1)
    click.echo(f"{len(alerts)} alert email(s) passed to the stub sender (logged, not sent).")
