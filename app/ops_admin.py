"""Operator screens: the operations dashboard, imports and upload templates, API keys, and the index of every screen."""

import hashlib
import secrets
import uuid
from datetime import timedelta

import sqlalchemy as sa
from flask import Response, abort, flash, g, redirect, render_template, url_for
from flask_wtf import FlaskForm
from wtforms.fields import SelectChoice

from . import imports, ledger, workflows
from .forms import ApiKeyForm, ImportForm
from .models import (ApiKey, Attendance, Client, DailyOrders, Document, DocumentType, Grievance, Incident, LiabilityAdjustment, Rider,
                     RiderClient, Task, db, today, utcnow)
from .operator import _market, bp
from .policy import audit


@bp.get("/dashboard")
def dashboard():
    """Utilisation by client, orders a day, idle time, attrition, the activation funnel, the liability book, compliance ageing."""
    markets = [_market()] if _market() else g.user.markets
    for market in markets:
        workflows.sync(market)
    now = today()
    week = now - timedelta(days=6)
    riders = sa.select(Rider).where(Rider.market.in_(markets))
    status_counts = dict(db.session.execute(sa.select(Rider.status, sa.func.count()).where(Rider.market.in_(markets)).group_by(Rider.status)).all())
    first_order = db.session.scalar(sa.select(sa.func.count(sa.distinct(DailyOrders.rider_id))).join(Rider).where(Rider.market.in_(markets))) or 0
    by_client = db.session.execute(
        sa.select(Client.name, Client.market, sa.func.count(sa.distinct(RiderClient.rider_id)),
                  sa.select(sa.func.coalesce(sa.func.sum(DailyOrders.orders), 0)).where(DailyOrders.client_id == Client.id,
                                                                                         DailyOrders.order_date >= week).scalar_subquery(),
                  sa.select(sa.func.count(sa.distinct(DailyOrders.rider_id))).where(DailyOrders.client_id == Client.id,
                                                                                     DailyOrders.order_date >= week).scalar_subquery())
        .outerjoin(RiderClient, RiderClient.client_id == Client.id).where(Client.market.in_(markets))
        .group_by(Client.id, Client.name, Client.market).order_by(Client.market, Client.name)).all()
    orders_by_day = db.session.execute(sa.select(DailyOrders.order_date, sa.func.sum(DailyOrders.orders)).join(Rider)
                                       .where(Rider.market.in_(markets), DailyOrders.order_date >= week)
                                       .group_by(DailyOrders.order_date).order_by(DailyOrders.order_date)).all()
    idle = db.session.scalar(sa.select(sa.func.avg(Attendance.idle_minutes)).join(Rider).where(Rider.market.in_(markets), Attendance.work_date >= week))
    active = status_counts.get("active", 0) + status_counts.get("on_hold", 0)
    left = db.session.scalar(sa.select(sa.func.count()).select_from(Rider).where(
        Rider.market.in_(markets), Rider.status.in_(("exited", "absconded")),
        sa.or_(Rider.exit_date >= now - timedelta(days=30), Rider.blocked_at >= now - timedelta(days=30)))) or 0
    docs = sa.select(Document).join(Rider).join(DocumentType).where(Rider.market.in_(markets), Document.state == "current",
                                                                    Rider.status.in_(("onboarding", "active", "on_hold")))

    def count(query):
        return db.session.scalar(sa.select(sa.func.count()).select_from(query.subquery()))

    ageing = {"Expired": count(docs.where(Document.expiry_date < now)),
              "0–30 days": count(docs.where(Document.expiry_date.between(now, now + timedelta(days=30)))),
              "31–60 days": count(docs.where(Document.expiry_date.between(now + timedelta(days=31), now + timedelta(days=60)))),
              "61–90 days": count(docs.where(Document.expiry_date.between(now + timedelta(days=61), now + timedelta(days=90))))}
    book: dict = {}
    rows = db.session.execute(sa.select(Rider.id, Rider.market).where(Rider.market.in_(markets), Rider.status != "onboarding")).all()
    owed = ledger.outstanding_many([rid for rid, _ in rows])
    for rid, market in rows:
        book[market] = book.get(market, 0) + owed[rid]
    open_counts = {
        "Open tasks": (count(sa.select(Task).where(Task.market.in_(markets), Task.status == "open")), url_for("operator.tasks")),
        "Overdue tasks": (count(sa.select(Task).where(Task.market.in_(markets), Task.status == "open", Task.due_date < now)), url_for("operator.tasks")),
        "Open accidents": (count(sa.select(Incident).join(Rider).where(Rider.market.in_(markets), Incident.status == "open")), url_for("operator.incidents")),
        "Open rider issues": (count(sa.select(Grievance).join(Rider).where(Rider.market.in_(markets), Grievance.status == "open")), url_for("operator.grievances")),
        "Write-offs to approve": (count(sa.select(LiabilityAdjustment).join(Rider).where(Rider.market.in_(markets), LiabilityAdjustment.status == "pending")),
                                  url_for("operator.liabilities")),
    }
    return render_template("operator/dashboard.html", status_counts=status_counts, first_order=first_order, by_client=by_client,
                           orders_by_day=orders_by_day, idle=idle, attrition=(left, active), ageing=ageing, book=book,
                           open_counts=open_counts, market=_market(), week=week)


# --- Imports ------------------------------------------------------------------------------------------

@bp.route("/imports", methods=["GET", "POST"])
def imports_page():
    form = ImportForm()
    form.kind.choices = [SelectChoice(k, v[0]) for k, v in imports.KINDS.items()]
    result = None
    if form.validate_on_submit():
        loaded, problems = imports.run(form.kind.data, form.file.data.read(imports.MAX_CSV_BYTES + 1), g.user.markets, g.user.id)
        audit("import_" + form.kind.data, g.user.id, f"rows={loaded} problems={len(problems)}")
        result = {"loaded": loaded, "problems": problems, "kind": imports.KINDS[form.kind.data][0]}
    clients = db.session.scalars(sa.select(Client).where(Client.market.in_(g.user.markets)).order_by(Client.market, Client.name)).all()
    return render_template("operator/imports.html", form=form, result=result, kinds=imports.KINDS, clients=clients)


@bp.get("/imports/<kind>.csv")
def import_template(kind: str):
    if kind not in imports.KINDS:
        abort(404)
    return Response(imports.template(kind), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=template-{kind}.csv"})


@bp.get("/clients/<uuid:client_id>/orders.csv")
def client_template(client_id: uuid.UUID):
    client = db.session.scalar(sa.select(Client).where(Client.id == client_id, Client.market.in_(g.user.markets))) or abort(404)
    return Response(imports.client_template(client), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=orders-template-{client.market}.csv"})


# --- API keys --------------------------------------------------------------------------------------------

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@bp.route("/integrations", methods=["GET", "POST"])
def integrations():
    form = ApiKeyForm()
    form.market.choices = [SelectChoice(m, m) for m in g.user.markets]
    if form.validate_on_submit():
        token = "lsn_" + secrets.token_urlsafe(32)
        key = ApiKey(name=form.name.data, market=form.market.data, token_hash=hash_token(token), prefix=token[:12], created_by=g.user.id,
                     kinds=",".join(form.kinds.data))
        db.session.add(key)
        db.session.commit()
        audit("api_key_created", g.user.id, f"key={key.id}")
        return render_template("operator/api_key.html", key=key, token=token)  # shown once, never stored
    keys = db.session.scalars(sa.select(ApiKey).where(ApiKey.market.in_(g.user.markets)).order_by(ApiKey.revoked_at.is_not(None), ApiKey.created_at.desc())).all()
    return render_template("operator/integrations.html", form=form, keys=keys, revoke=FlaskForm(), kinds=imports.API_KINDS)


@bp.post("/integrations/<uuid:key_id>/revoke")
def revoke_key(key_id: uuid.UUID):
    key = db.session.scalar(sa.select(ApiKey).where(ApiKey.id == key_id, ApiKey.market.in_(g.user.markets))) or abort(404)
    if FlaskForm().validate_on_submit() and key.revoked_at is None:
        key.revoked_at = utcnow()
        db.session.commit()
        audit("api_key_revoked", g.user.id, f"key={key.id}")
        flash(f"Key {key.prefix}… revoked.")
    return redirect(url_for("operator.integrations"))


@bp.get("/more")
def more():
    return render_template("operator/more.html")
