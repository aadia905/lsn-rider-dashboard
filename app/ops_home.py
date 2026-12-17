"""Home: what is blocking riders, pay or payout right now. Exceptions only, most urgent first; clear rows never appear."""

from dataclasses import dataclass
from datetime import timedelta

import sqlalchemy as sa
from flask import g, render_template, url_for

from . import rates, compliance, pay
from .models import (TEAMS, Client, ComplianceCase, DailyActivity, Document, DocumentType, Grievance, LiabilityItem, PayoutPeriod,
                     RateCard, Rider, RiderClient, TrafficFine, db, today)
from .operator import bp
from .ops_pay import recon_open, run_steps
from .policy import riders_query

SEVERITY = {"block": ("30", "Blocking"), "soon": ("60", "Due soon"), "pay": ("90", "Payroll"), "payout": ("90", "Payout"),
            "grievance": ("90", "Grievance")}  # status box key and word: yellow only for blocking (act now)


@dataclass
class Item:
    severity: str
    title: str
    detail: str
    owner: str
    due: str
    link: str
    action: str


def work_queue(now) -> list[Item]:
    markets = g.user.markets
    items = []
    riders = db.session.scalars(riders_query(g.user).where(Rider.status.in_(("active", "on_hold", "absconded")))).all()
    gates = compliance.gates_for(riders, now)
    for r in riders:
        gate = gates[r.id]
        if gate.roster == "block" or gate.vehicle == "block" or gate.payout == "held":
            effect = ("Removed from roster" if gate.roster == "block" else "Removed from vehicle slots") + \
                     ("; payout held" if gate.payout == "held" else "; payout protected" if gate.payout == "protected" else "")
            items.append(Item("block", f"{gate.reasons[0]} · {r.code}", effect, "Ops", "Today",
                              url_for("operator.rider", rider_id=r.id), "Open rider"))
    soon = db.session.execute(sa.select(ComplianceCase.workflow, sa.func.count(), sa.func.min(ComplianceCase.due_date),
                                        sa.func.count(ComplianceCase.owner_user)).where(
        ComplianceCase.market.in_(markets), ComplianceCase.status == "open", ComplianceCase.due_date >= now)
        .group_by(ComplianceCase.workflow)).all()
    for wf, n, due, owned in soon:
        name, *_, team, _stages = compliance.WORKFLOWS[wf]
        unowned = f"; {n - owned} have no owner" if n > owned else ""
        items.append(Item("soon", f"{name} · {n} open", f"Next due {due:%d %b}{unowned}", TEAMS[team], f"{due:%d %b}",
                          url_for("operator.compliance_page", wf=wf), "Assign" if unowned else "Open"))
    unmatched = db.session.scalar(sa.select(sa.func.count(TrafficFine.id)).where(
        TrafficFine.market.in_(markets), TrafficFine.status.in_(("unmatched", "disputed"))))
    if unmatched:
        items.append(Item("soon", f"{unmatched} traffic fines not matched to a rider", "No handover covers the fine time, or disputed",
                          "Fleet", "This week", url_for("operator.fleet"), "Match fines"))
    for period in db.session.scalars(sa.select(PayoutPeriod).where(PayoutPeriod.market.in_(markets), PayoutPeriod.state == "calculated")):
        items.append(Item("pay", f"{period.title} awaiting approval",
                          "Inputs changed: recalculate first" if period.stale else "Prepared by a maker; needs a second Finance user",
                          "Finance checker", "Now", url_for("operator.run", period_id=period.id), "Review run"))
    flagged = db.session.scalar(sa.select(sa.func.count(DailyActivity.id)).join(Rider).where(
        Rider.market.in_(markets), DailyActivity.reconciliation == "flagged"))
    if flagged:
        items.append(Item("pay", f"{flagged} rider-days: client hours differ from logins", "More than the market's threshold apart",
                          "Ops", "Before calculating", url_for("operator.attendance"), "Resolve"))
    # A client, store and mode with riders or orders but no rate in force: their orders show as unpaid.
    for client, store, mode, orders in rates.missing(markets, now):
        items.append(Item("payout", f"{client.name}{' · ' + store if store else ''} {mode.capitalize()} has no rate set",
                          f"{orders} orders in the last 35 days show as unpaid until a rider rate is added" if orders
                          else "Orders will show as unpaid until a rider rate is added", "Finance", "Before the cycle closes",
                          url_for("operator.new_rate_card", client=client.id, mode=mode, store=store or ""), "Add rate"))
    # shortcut: "new" means drawn today or yesterday; add a sent flag on the liability if Finance needs to tick them off
    drawn = db.session.execute(sa.select(sa.func.count(LiabilityItem.id), sa.func.coalesce(sa.func.sum(LiabilityItem.original_amount), 0))
                               .join(Rider).where(Rider.market.in_(markets), LiabilityItem.head_code == "advance",
                                                  LiabilityItem.start_date >= now - timedelta(days=1))).one()
    if drawn[0]:
        items.append(Item("payout", f"{drawn[0]} earnings advance{'s' if drawn[0] > 1 else ''} to send · AED {drawn[1]:,.2f}",
                          "Riders drew part of this cycle's earnings; it comes off their next pay", "Finance", "Today",
                          url_for("operator.liabilities"), "Open book"))
    pending = db.session.scalar(sa.select(sa.func.count(RateCard.id)).where(RateCard.market.in_(markets), RateCard.status == "pending_approval"))
    if pending:
        items.append(Item("payout", f"{pending} rate card{'s' if pending > 1 else ''} waiting for approval", "A second person makes it active",
                          "Finance", "Now", url_for("operator.rates"), "Review"))
    for gr in db.session.scalars(sa.select(Grievance).join(Rider).where(Rider.market.in_(markets), Grievance.status == "open")
                                 .order_by(Grievance.created_at).limit(5)):
        items.append(Item("grievance", f"{gr.subject} · {gr.rider.code}", f"Raised in the rider app on {gr.created_at:%d %b}",
                          "Support", f"{gr.created_at + timedelta(days=2):%d %b}", url_for("operator.grievance", grievance_id=gr.id), "Reply"))
    order = list(SEVERITY)
    return sorted(items, key=lambda i: order.index(i.severity))


def expiry_matrix(now) -> list[tuple[str, list[int]]]:
    """Documents by days to expiry: Expired, 30 days or less, 31-60, and riders with none."""
    riders = riders_query(g.user).where(Rider.status.in_(("onboarding", "active", "on_hold"))).subquery()
    total = db.session.scalar(sa.select(sa.func.count()).select_from(riders))
    out = []
    for name in ("Visa", "Emirates ID", "Driving licence", "Medical test", "Employment contract"):
        docs = db.session.scalars(sa.select(Document.expiry_date).join(DocumentType).join(riders, riders.c.id == Document.rider_id).where(
            DocumentType.name == name, Document.state == "current")).all()
        if not docs and not db.session.scalar(sa.select(DocumentType.id).where(DocumentType.name == name).limit(1)):
            continue
        out.append((name, [sum(d < now for d in docs), sum(now <= d <= now + timedelta(days=30) for d in docs),
                           sum(now + timedelta(days=30) < d <= now + timedelta(days=60) for d in docs), total - len(docs)]))
    return out


@bp.get("/")
def home():
    now = today()
    for market in g.user.markets:
        compliance.sync(market)
    riders = db.session.scalars(riders_query(g.user).where(Rider.status == "active")).all()
    gates = compliance.gates_for(riders, now)
    two_weeks = sa.and_(DailyActivity.work_date >= now - timedelta(days=15), DailyActivity.work_date < now)
    orders, days, login, idle = db.session.execute(sa.select(
        sa.func.coalesce(sa.func.sum(DailyActivity.orders_count), 0), sa.func.count(sa.distinct(DailyActivity.work_date)),
        sa.func.coalesce(sa.func.sum(DailyActivity.login_minutes), 0), sa.func.coalesce(sa.func.sum(DailyActivity.idle_minutes), 0))
        .join(Rider).where(Rider.market.in_(g.user.markets), two_weeks)).one()
    owed = db.session.scalar(sa.select(sa.func.coalesce(sa.func.sum(LiabilityItem.outstanding), 0)).where(
        LiabilityItem.market.in_(g.user.markets), LiabilityItem.status.in_(("active", "frozen"))))
    run = db.session.scalar(sa.select(PayoutPeriod).where(PayoutPeriod.market.in_(g.user.markets), PayoutPeriod.state != "paid")
                            .order_by(PayoutPeriod.start_date).limit(1))
    steps = run_steps(run, 0, recon_open(run)) if run else None
    return render_template("operator/home.html", queue=work_queue(now), severity=SEVERITY, eligible=sum(gt.can_roster for gt in gates.values()),
                           active=len(riders), blocked=sum(not gt.can_roster and not gt.status_reason for gt in gates.values()),
                           opd=round(orders / days) if days else None, idle=round(100 * idle / login) if login else None,
                           owed=owed, run=run, steps=steps, matrix=expiry_matrix(now))
