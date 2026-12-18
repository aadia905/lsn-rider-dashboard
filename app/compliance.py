"""One engine for every rule: trigger, case, gate, money, sign-off (design: Compliance).

Gates: each condition a rider can be in does what the market's gate policy says to roster slots, vehicle slots, payout
and platform ID. The roster, payroll and the riders board all read `gates_for`, so a gate is worked out, never typed.
Cases: the eight workflows, each a list of stages. `sync` opens the automatic ones (T-60 visa, T-30 licence and
insurance, service due, absconding) and closes them once their cause is gone; people open the rest.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

import click
import sqlalchemy as sa
from flask.cli import with_appcontext

from . import settings
from .models import (NATIONAL_ID, VEHICLE_MODES, Asset, ComplianceCase, DailyActivity, Document, DocumentType, GateOverride, GatePolicy, LeaveRequest,
                     LiabilityItem, PerformanceFlag, Rider, db, today, utcnow)

VISA, LICENCE = "Visa", "Driving licence"

# key: (label, roster, vehicle, payout, platform id, override team) - the design's defaults; each market edits its own
CONDITIONS = {
    "visa_expired": ("Visa expired", "block", "block", "paid", "off", "admin"),
    "eid_expired": ("National ID expired", "warn", "warn", "paid", "off", "ops_lead"),
    "licence_expired": ("Driving licence expired", "off", "block", "paid", "off", None),
    "insurance_lapsed": ("Vehicle insurance lapsed", "off", "block", "paid", "off", None),
    "accident_open": ("Accident open", "block", "block", "protected", "off", "fleet"),
    "absconding": ("Absconding flag", "block", "block", "held", "block", "ops_lead"),
    "low_performance": ("Low performance", "warn", "off", "paid", "off", "ops_lead"),
}
PAYOUT_WORDS = {"paid": "Paid as earned", "protected": "Protected", "held": "Held"}

# id: (name, trigger, gate, money, owner team, [(stage, what happens)]) - from the design, a draft to co-design
WORKFLOWS = {
    "visa": ("Visa expiry", "60 days before the visa expires", "Roster closed once expired, if the policy says Block",
             "Employer pays. Turning the cost into a rider loan is switched off (UAE law; Saudi rules not checked yet)", "hr",
             [("T-60 alert", "Queue item"), ("Renewal task", "Owner and due date set"),
              ("Cost recorded", "Booked to the operator"), ("Gate at expiry", "Block, warn or off"),
              ("New visa uploaded", "Gate lifts by itself")]),
    "dl": ("Driving licence expiry", "30 days before the licence expires", "Rider off vehicle slots once expired",
           "Optional licence loan: moratorium, then instalments. Legal to confirm", "ops",
           [("T-30 alert", "Queue item"), ("Renewal or test booking", "Task with date"),
            ("Gate at expiry", "Vehicle slots closed"), ("Licence loan", "Only with written consent"),
            ("New licence uploaded", "Gate lifts by itself")]),
    "ins": ("Insurance issue and renewal", "30 days before a policy ends, or an incident", "Vehicle closed if the policy lapses",
            "Rider-attributable recovery goes to deductions, within legal caps", "fleet",
            [("Policy on file", "Per vehicle or rider"), ("Renewal alert", "T-30"), ("Claim register", "Opened from the incident"),
             ("Claim status", "Amount claimed and recovered"), ("Recovery", "Deduction with evidence")]),
    "acc": ("Accident", "Incident logged by ops", "Rider on hold; vehicle to repair", "Payout already earned is protected",
            "fleet",
            [("Log with evidence", "Photos, police report, time"), ("Rider on hold", "Removed from roster"),
             ("Vehicle to repair", "Unavailable window"), ("Insurance claim", "Linked to policy"),
             ("Return-to-work checklist", "All ticks before roster")]),
    "leave": ("Vacation and leave", "Leave request approved", "Roster excludes the dates", "Paid or unpaid by policy", "ops",
              [("Request", "Logged by Ops"), ("Approval", "Ops"), ("Roster excluded", "Automatic"), ("Pay treatment", "Paid or unpaid"),
               ("Return date", "Re-slotted")]),
    "abs": ("Absconding with liabilities", "No login and no contact for X days (the operator sets X)", "ID blocked",
            "Liabilities frozen; recovery; a write-off needs a second approver", "ops_lead",
            [("Auto-flag", "Days without login"), ("Confirm", "Contact attempts logged"), ("Block and freeze", "ID and balances"),
             ("Recovery track", "Guarantor, settlement"), ("Write-off approval", "Second person")]),
    "exit": ("Exit and final settlement", "Resignation or termination recorded", "No new slots after the last day",
             "Final earnings, less liabilities within caps", "hr",
             [("Asset return", "Checklist from the registry"), ("Final earnings", "To the last day"),
              ("Net liabilities", "Within legal limits"), ("Settlement payslip", "Itemised"), ("Bank file", "Single row")]),
    "bike": ("Bike servicing", "Service due by km or date", "Bike unavailable during the service window", "Cost on the vehicle record",
             "fleet",
             [("Due alert", "km or date"), ("Booking task", "Workshop and slot"), ("Bike blocked in roster", "Window only"),
              ("Service done", "Cost and odometer"), ("History updated", "Next due set")]),
}
AUTOMATIC = ("visa", "dl", "ins", "bike", "abs")


# --- Gates ----------------------------------------------------------------------------------

def policy(market: str) -> dict[str, GatePolicy]:
    """The market's gate policy, made from the design's defaults on first use."""
    have = {p.condition: p for p in db.session.scalars(sa.select(GatePolicy).where(GatePolicy.market == market))}
    for key, (_, roster, vehicle, payout, platform, team) in CONDITIONS.items():
        if key not in have:
            have[key] = GatePolicy(market=market, condition=key, roster=roster, vehicle=vehicle, payout=payout,
                                   platform_id=platform, override_team=team)
            db.session.add(have[key])
    db.session.flush()
    return have


@dataclass
class Gate:
    """What a rider may do on a day, and why not."""

    roster: str = "ok"  # ok, warn, block
    vehicle: str = "ok"
    payout: str = "paid"  # paid, protected, held
    platform_id: str = "ok"
    reasons: list[str] = field(default_factory=list)  # the conditions, as words
    status_reason: str | None = None  # onboarding, on leave, exited...
    payout_reason: str = ""
    conditions: list[str] = field(default_factory=list)
    block_why: str = ""  # the first condition that closes the roster, or else vehicle slots
    warn_why: str = ""  # the first condition that only warns on the roster

    @property
    def label(self) -> str:
        """The riders board's word for it."""
        if self.status_reason:
            return self.status_reason
        if self.roster == "block":
            return f"Blocked: {self.block_why.lower()}"
        if self.vehicle == "block":
            return "Blocked from vehicle"
        return "Eligible"

    @property
    def can_roster(self) -> bool:
        return self.status_reason is None and self.roster != "block" and self.vehicle != "block"  # vehicle: bikers and sedans only


def _latest_activity(rider_ids) -> dict:
    return dict(db.session.execute(sa.select(DailyActivity.rider_id, sa.func.max(DailyActivity.work_date)).where(
        DailyActivity.rider_id.in_(rider_ids), DailyActivity.login_minutes > 0).group_by(DailyActivity.rider_id)).all())


def gates_for(riders: list[Rider], day: date) -> dict:
    """Every rider's gate on `day`, in a handful of queries."""
    ids = [r.id for r in riders]
    if not ids:
        return {}
    expired = {}  # rider id -> document type names expired on `day`
    for rider_id, name in db.session.execute(sa.select(Document.rider_id, DocumentType.name).join(DocumentType).where(
            Document.rider_id.in_(ids), Document.state == "current", Document.expiry_date < day)):
        expired.setdefault(rider_id, set()).add(name)
    lapsed = {r for (r,) in db.session.execute(sa.select(Asset.rider_id).where(
        Asset.rider_id.in_(ids), Asset.insurance_expiry < day))}
    open_cases = {}
    for rider_id, wf in db.session.execute(sa.select(ComplianceCase.rider_id, ComplianceCase.workflow).where(
            ComplianceCase.rider_id.in_(ids), ComplianceCase.status == "open")):
        open_cases.setdefault(rider_id, set()).add(wf)
    flagged = {r for (r,) in db.session.execute(sa.select(PerformanceFlag.rider_id).where(
        PerformanceFlag.rider_id.in_(ids), ~PerformanceFlag.resolved))}
    overrides = {}
    for o in db.session.scalars(sa.select(GateOverride).where(GateOverride.rider_id.in_(ids), GateOverride.until >= day)):
        overrides.setdefault(o.rider_id, set()).add(o.condition)
    on_leave = {r for (r,) in db.session.execute(sa.select(LeaveRequest.rider_id).where(
        LeaveRequest.rider_id.in_(ids), LeaveRequest.status == "approved", LeaveRequest.start_date <= day,
        LeaveRequest.end_date >= day))}
    leave_until = dict(db.session.execute(sa.select(LeaveRequest.rider_id, sa.func.max(LeaveRequest.end_date)).where(
        LeaveRequest.rider_id.in_(on_leave), LeaveRequest.status == "approved", LeaveRequest.end_date >= day)
        .group_by(LeaveRequest.rider_id)).all()) if on_leave else {}
    policies = {}
    out = {}
    for rider in riders:
        pol = policies.get(rider.market) or policies.setdefault(rider.market, policy(rider.market))
        now = []
        docs = expired.get(rider.id, set())
        if VISA in docs:
            now.append("visa_expired")
        if NATIONAL_ID.get(rider.market) in docs:
            now.append("eid_expired")
        if LICENCE in docs:
            now.append("licence_expired")
        if rider.id in lapsed:
            now.append("insurance_lapsed")
        if "acc" in open_cases.get(rider.id, ()):
            now.append("accident_open")
        if rider.status == "absconded":
            now.append("absconding")
        if rider.id in flagged:
            now.append("low_performance")
        gate = Gate(conditions=now)
        order = {"ok": 0, "off": 0, "warn": 1, "block": 2}
        for key in now:
            if key in overrides.get(rider.id, ()):
                continue  # a named person let this rider past this gate
            p = pol[key]
            name = f"{NATIONAL_ID[rider.market]} expired" if key == "eid_expired" else CONDITIONS[key][0]
            gate.reasons.append(name)
            if p.roster == "block" and gate.roster != "block":  # a roster block outranks a vehicle block named earlier
                gate.block_why = name
            elif rider.mode in VEHICLE_MODES and p.vehicle == "block" and not gate.block_why:
                gate.block_why = name
            if p.roster == "warn" and not gate.warn_why:
                gate.warn_why = name
            gate.roster = max(gate.roster, p.roster if p.roster != "off" else "ok", key=order.get)
            if rider.mode in VEHICLE_MODES:  # vehicle slots are for riders on a vehicle
                gate.vehicle = max(gate.vehicle, p.vehicle if p.vehicle != "off" else "ok", key=order.get)
            gate.platform_id = max(gate.platform_id, p.platform_id if p.platform_id != "off" else "ok", key=order.get)
            if p.payout == "held" or (p.payout == "protected" and gate.payout == "paid"):
                gate.payout, gate.payout_reason = p.payout, CONDITIONS[key][0].lower()
        if rider.status == "onboarding":
            gate.status_reason = "Onboarding"
        elif rider.status in ("inactive", "exited"):
            gate.status_reason = rider.status.capitalize()
        elif rider.status == "on_hold":
            gate.status_reason = "On hold: accident" if "accident_open" in now else "On hold"
        elif rider.id in on_leave:
            gate.status_reason = f"On leave to {leave_until[rider.id]:%d %b}"
        out[rider.id] = gate
    return out


def gate_of(rider: Rider, day: date | None = None) -> Gate:
    return gates_for([rider], day or today(rider.market))[rider.id]


# --- Cases ----------------------------------------------------------------------------------

def stages(case: ComplianceCase) -> list[tuple[str, str]]:
    return WORKFLOWS[case.workflow][5]


def open_case(market: str, workflow: str, title: str, *, rider: Rider | None = None, asset: Asset | None = None,
              due: date | None = None, detail: str | None = None, source_key: str | None = None) -> ComplianceCase | None:
    if source_key and db.session.scalar(sa.select(ComplianceCase.id).where(ComplianceCase.source_key == source_key)):
        return None
    case = ComplianceCase(market=market, workflow=workflow, title=title, rider=rider, asset=asset, due_date=due, detail=detail,
                          source_key=source_key)
    db.session.add(case)
    if workflow == "acc" and rider is not None and rider.status == "active":
        rider.status = "on_hold"  # stage 2, "Rider on hold", follows straight from logging the accident
        case.stage = 2
    if workflow == "exit" and rider is not None and rider.exit_date is None:
        rider.exit_date = due
    return case


def advance(case: ComplianceCase) -> None:
    """Next stage; past the last one the case closes. Some stages change the rider (design: money and gate columns)."""
    if case.stage >= len(stages(case)):
        close(case)
        return
    case.stage += 1
    rider = case.rider
    if case.workflow == "abs" and case.stage == 3 and rider is not None:  # Block and freeze
        rider.status = "absconded"
        db.session.execute(sa.update(LiabilityItem).where(LiabilityItem.rider_id == rider.id, LiabilityItem.status == "active")
                           .values(status="frozen"))


def close(case: ComplianceCase) -> None:
    case.status, case.closed_at = "closed", utcnow()
    rider = case.rider
    if rider is None:
        return
    if case.workflow == "acc" and rider.status == "on_hold":
        rider.status = "active"  # the return-to-work checklist is done
    if case.workflow == "exit":
        rider.status = "exited"


def sync(market: str) -> int:
    """Open the automatic cases that are due and close the ones whose cause is gone. Returns how many were opened."""
    now, made, live = today(market), 0, set()
    docs = db.session.scalars(sa.select(Document).join(DocumentType).join(Rider).where(
        Rider.market == market, Rider.status.in_(("onboarding", "active", "on_hold")), Document.state == "current",
        DocumentType.name.in_((VISA, LICENCE)))).all()
    for doc in docs:
        name = doc.document_type.name
        if doc.expiry_date <= now + timedelta(days=doc.document_type.alert_days or (60 if name == VISA else 30)):
            key = f"doc:{doc.id}"
            live.add(key)
            wf = "visa" if name == VISA else "dl"
            made += open_case(market, wf, f"{name} expires {doc.expiry_date:%d %b %Y} · {doc.rider.code}", rider=doc.rider,
                              due=doc.expiry_date, source_key=key) is not None
    for asset in db.session.scalars(sa.select(Asset).where(Asset.market == market, Asset.status != "retired")):
        if asset.insurance_expiry and asset.insurance_expiry <= now + timedelta(days=30):
            key = f"ins:{asset.id}:{asset.insurance_expiry}"
            live.add(key)
            made += open_case(market, "ins", f"Insurance ends {asset.insurance_expiry:%d %b %Y} · {asset.identifier}",
                              asset=asset, rider=asset.rider, due=asset.insurance_expiry, source_key=key) is not None
        due = asset.next_service_due
        km = asset.km_to_service
        if (due and due <= now + timedelta(days=7)) or (km is not None and km <= 200):
            key = f"service:{asset.id}:{asset.last_service_date}:{asset.service_due_km}"
            live.add(key)
            made += open_case(market, "bike", f"Service due · {asset.identifier}", asset=asset, rider=asset.rider,
                              due=due or now, detail=f"{km} km to go" if km is not None else None, source_key=key) is not None
    quiet_days = int(settings.number(market, "absconding_days"))
    active = db.session.scalars(sa.select(Rider).where(Rider.market == market, Rider.status == "active")).all()
    last_seen = _latest_activity([r.id for r in active])
    for rider in active:
        seen = max(filter(None, (last_seen.get(rider.id), rider.last_contact_date, rider.deployment_date)), default=None)
        if seen and (now - seen).days >= quiet_days:
            key = f"abs:{rider.id}:{seen}"
            live.add(key)
            made += open_case(market, "abs", f"No login for {(now - seen).days} days · {rider.code}", rider=rider, due=now,
                              source_key=key) is not None
    for case in db.session.scalars(sa.select(ComplianceCase).where(
            ComplianceCase.market == market, ComplianceCase.status == "open", ComplianceCase.workflow.in_(AUTOMATIC),
            ComplianceCase.source_key.is_not(None))):
        if case.source_key not in live and not (case.workflow == "abs" and case.stage >= 3):
            close(case)  # the new document arrived, the bike was serviced, the rider logged in again
    db.session.commit()
    return made


@click.command("run-daily")
@with_appcontext
def run_daily_command() -> None:
    """Open and close automatic cases for every market (cron it daily)."""
    for market in sorted({m for (m,) in db.session.execute(sa.select(Rider.market).distinct())}):
        click.echo(f"{market}: {sync(market)} new cases")
