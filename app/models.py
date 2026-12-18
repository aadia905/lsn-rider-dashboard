import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, validates

from .crypto import EncryptedBytes, EncryptedString, blind_index


class Base(DeclarativeBase):
    metadata = sa.MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


db = SQLAlchemy(model_class=Base)

MARKET_TZ = {"UAE": ZoneInfo("Asia/Dubai"), "KSA": ZoneInfo("Asia/Riyadh")}
CURRENCY = {"UAE": "AED", "KSA": "SAR"}
NATIONAL_ID = {"UAE": "Emirates ID", "KSA": "Iqama"}  # the document type that is the national ID card
MODES = ("biker", "cyclist", "walker", "sedan")
VEHICLE_MODES = ("biker", "sedan")  # modes that drive: licence, vehicle slots, insurance


def today(market: str = "UAE") -> date:
    tz = MARKET_TZ.get(market, MARKET_TZ["UAE"])
    return datetime.now(tz).date()


def utcnow() -> datetime:
    """Naive UTC: every timestamp column stores UTC without a zone."""
    return datetime.now(UTC).replace(tzinfo=None)


def choice(name: str, *values: str, length: int = 20) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=length)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(sa.Uuid, primary_key=True, default=uuid.uuid4)


Money = sa.Numeric(10, 2)
ZERO = Decimal("0.00")


# --- People ---------------------------------------------------------------------------------

class Rider(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    staff_id: Mapped[str | None] = mapped_column(sa.String(24), unique=True)  # FH-1042: generated, kept from a migrated sheet
    platform_id: Mapped[str | None] = mapped_column(sa.String(40), unique=True)  # the client platform's rider id (orders files)
    full_name: Mapped[str] = mapped_column(sa.String(120))
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    nationality: Mapped[str] = mapped_column(sa.String(60))
    phone: Mapped[str | None] = mapped_column(EncryptedString)
    phone_index: Mapped[str | None] = mapped_column(sa.String(64), index=True)  # exact-match duplicate check
    date_of_birth: Mapped[str | None] = mapped_column(EncryptedString)  # ISO YYYY-MM-DD
    deployment_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(
        choice("status", "onboarding", "active", "on_hold", "inactive", "absconded", "exited"), default="onboarding"
    )
    mode: Mapped[str] = mapped_column(choice("rider_mode", *MODES), default="biker", server_default="biker")
    manpower_partner: Mapped[str | None] = mapped_column(sa.String(120))
    # UAE profile (design: Riders, "UAE profile fields")
    visa_sponsor: Mapped[str | None] = mapped_column(sa.String(120))
    accommodation: Mapped[str | None] = mapped_column(sa.String(120))
    emergency_contact_name: Mapped[str | None] = mapped_column(sa.String(120))
    emergency_contact_phone: Mapped[str | None] = mapped_column(EncryptedString)
    bank_name: Mapped[str | None] = mapped_column(sa.String(80))
    iban: Mapped[str | None] = mapped_column(EncryptedString)
    iban_verified: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    wps_person_id: Mapped[str | None] = mapped_column(EncryptedString)  # MOHRE 14-digit person code (labour card)
    bank_routing_code: Mapped[str | None] = mapped_column(sa.String(9))  # the rider's bank, 9-digit UAE routing code
    sim_assigned: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    bag_assigned: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    uniform_assigned: Mapped[bool] = mapped_column(default=False, server_default=sa.false())
    last_contact_date: Mapped[date | None]  # a contact attempt resets the absconding clock
    exit_date: Mapped[date | None]

    documents: Mapped[list["Document"]] = relationship(back_populates="rider")
    client_links: Mapped[list["RiderClient"]] = relationship(back_populates="rider", cascade="all, delete-orphan")

    @validates("phone")
    def _index_phone(self, key, value):
        self.phone_index = blind_index(value) if value else None
        return value

    @property
    def code(self) -> str:
        return self.staff_id or f"{self.market}-{str(self.id)[:4].upper()}"

    @property
    def masked_iban(self) -> str | None:
        if not self.iban:
            return None
        clean = self.iban.replace(" ", "")
        return f"•••• {clean[-4:]}" if len(clean) >= 4 else "••••"

    def missing_types(self) -> list["DocumentType"]:
        """Document types of this rider's market with no current document."""
        have = sa.select(Document.document_type_id).where(Document.rider_id == self.id, Document.state == "current")
        return list(db.session.scalars(
            sa.select(DocumentType).where(DocumentType.market == self.market, DocumentType.required, DocumentType.id.not_in(have))
            .order_by(DocumentType.name)
        ))


class Client(db.Model):
    """Who the riders deliver for (Amazon Now, Client B). Each client has its own pay cycle."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    pay_frequency: Mapped[str] = mapped_column(choice("client_freq", "weekly", "monthly"), default="weekly")
    orders_automatic: Mapped[bool] = mapped_column(default=False, server_default=sa.false())  # orders arrive from LSN, no upload
    working_days_week: Mapped[int] = mapped_column(default=6, server_default="6")
    working_days_month: Mapped[int] = mapped_column(default=26, server_default="26")

    __table_args__ = (sa.UniqueConstraint("market", "name"),)


class RiderClient(db.Model):
    """One rider, many clients: each link names the store the rider works from for that client."""

    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("client.id"), primary_key=True)
    store: Mapped[str | None] = mapped_column(sa.String(32))

    rider: Mapped[Rider] = relationship(back_populates="client_links")
    client: Mapped[Client] = relationship()


# --- Documents ------------------------------------------------------------------------------

class DocumentType(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8))
    name: Mapped[str] = mapped_column(sa.String(80))
    renewal_cycle_months: Mapped[int | None]  # None: not known yet
    alert_days: Mapped[int] = mapped_column(default=30, server_default="30")  # the renewal case opens this many days out
    required_before: Mapped[str] = mapped_column(
        choice("required_before", "onboarding", "first_delivery", "unknown"), default="unknown"
    )
    required: Mapped[bool] = mapped_column(default=True, server_default=sa.true())  # False: typed in under "Other"; never "missing"

    __table_args__ = (sa.UniqueConstraint("market", "name"),)


class Document(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    document_type_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("document_type.id"))
    document_number: Mapped[str] = mapped_column(EncryptedString)
    document_number_index: Mapped[str] = mapped_column(sa.String(64), index=True)
    issue_date: Mapped[date]
    expiry_date: Mapped[date] = mapped_column(index=True)
    # Expiry status is derived from expiry_date; state only records a manual change.
    state: Mapped[str] = mapped_column(choice("state", "current", "superseded", "revoked"), default="current")
    card_ready_at: Mapped[datetime | None]  # operator holds the physical card for the rider to collect
    # The uploaded scan, encrypted. Type comes from the file's own bytes, never the client.
    file_data: Mapped[bytes | None] = mapped_column(EncryptedBytes, deferred=True)
    file_type: Mapped[str | None] = mapped_column(sa.String(40))
    file_name: Mapped[str | None] = mapped_column(sa.String(120))
    file_uploaded_at: Mapped[datetime | None]
    file_uploaded_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)  # no FK: the trail outlives the user

    rider: Mapped[Rider] = relationship(back_populates="documents")
    document_type: Mapped[DocumentType] = relationship()

    __table_args__ = (
        sa.CheckConstraint("expiry_date > issue_date", name="expiry_after_issue"),
        # A renewal is a new row; the old one becomes superseded, so history is kept.
        sa.Index(
            "uq_document_one_current",
            "rider_id",
            "document_type_id",
            unique=True,
            postgresql_where=sa.text("state = 'current'"),
            sqlite_where=sa.text("state = 'current'"),
        ),
    )

    @validates("document_number")
    def _index_number(self, key, value):
        self.document_number_index = blind_index(value)
        return value


# --- Fleet ----------------------------------------------------------------------------------

class Asset(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    type: Mapped[str] = mapped_column(choice("asset_type", "bike", "ebike", "cycle", "car"))
    identifier: Mapped[str] = mapped_column(sa.String(40), unique=True)  # the plate
    owner: Mapped[str] = mapped_column(choice("owner", "lsn", "operator", "leased", "partner", "rider", "unknown"), default="unknown")
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)  # the custodian now
    service_interval_days: Mapped[int | None]  # None: not known yet (rider-added vehicles)
    last_service_date: Mapped[date | None]
    odometer_km: Mapped[int | None]
    service_due_km: Mapped[int | None]  # the odometer reading the next service is due at
    insurance_expiry: Mapped[date | None]
    registration_expiry: Mapped[date | None]
    status: Mapped[str] = mapped_column(choice("asset_status", "ok", "in_repair", "retired"), default="ok", server_default="ok")

    rider: Mapped[Rider | None] = relationship()

    __table_args__ = (sa.CheckConstraint("service_interval_days > 0", name="interval_positive"),)

    @property
    def next_service_due(self) -> date | None:
        if self.last_service_date is None or self.service_interval_days is None:
            return None
        return self.last_service_date + timedelta(days=self.service_interval_days)

    @property
    def km_to_service(self) -> int | None:
        if self.odometer_km is None or self.service_due_km is None:
            return None
        return self.service_due_km - self.odometer_km

    @property
    def type_label(self) -> str:
        return {"bike": "Petrol bike", "ebike": "E-bike", "cycle": "Bicycle", "car": "Car"}.get(self.type, self.type)


class VehicleAssignment(db.Model):
    """Every handover, dated and timed, so a fine can find who had the plate at that minute."""

    id: Mapped[uuid.UUID] = uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    assigned_at: Mapped[datetime] = mapped_column(default=utcnow)
    returned_at: Mapped[datetime | None]

    asset: Mapped[Asset] = relationship()
    rider: Mapped[Rider] = relationship()


class MaintenanceEvent(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    event_date: Mapped[date]
    type: Mapped[str] = mapped_column(choice("event_type", "service", "repair", "inspection", "other"))
    notes: Mapped[str | None] = mapped_column(sa.Text)
    cost: Mapped[Decimal | None] = mapped_column(Money)
    odometer_km: Mapped[int | None]

    asset: Mapped[Asset] = relationship()

    __table_args__ = (sa.CheckConstraint("cost >= 0", name="cost_not_negative"),)


class TrafficFine(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    fine_number: Mapped[str] = mapped_column(sa.String(60))
    plate: Mapped[str] = mapped_column(sa.String(40), index=True)
    fine_at: Mapped[datetime]  # local time as printed on the government file
    amount: Mapped[Decimal] = mapped_column(Money)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    match_how: Mapped[str] = mapped_column(sa.String(120), default="No match")
    status: Mapped[str] = mapped_column(choice("fine_status", "matched", "unmatched", "disputed", "deduction_raised", "waived"),
                                        default="unmatched")
    dispute_note: Mapped[str | None] = mapped_column(sa.String(200))

    rider: Mapped[Rider | None] = relationship()

    __table_args__ = (sa.UniqueConstraint("market", "fine_number"), sa.CheckConstraint("amount >= 0", name="fine_not_negative"))


class DamageRecord(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    description: Mapped[str] = mapped_column(sa.String(120))
    event_date: Mapped[date]
    repair_cost: Mapped[Decimal] = mapped_column(Money)
    rider_charge: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    state: Mapped[str] = mapped_column(choice("damage_state", "pending", "approved", "insurance_claim", "waived"), default="pending")
    approved_at: Mapped[date | None]

    asset: Mapped[Asset] = relationship()
    rider: Mapped[Rider | None] = relationship()

    __table_args__ = (sa.CheckConstraint("repair_cost >= 0", name="repair_not_negative"),
                      sa.CheckConstraint("rider_charge >= 0", name="charge_not_negative"))


class InsuranceClaim(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    policy_label: Mapped[str] = mapped_column(sa.String(120))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("asset.id"))
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"))
    incident_date: Mapped[date]
    claimed_amount: Mapped[Decimal] = mapped_column(Money)
    recovered_amount: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    state: Mapped[str] = mapped_column(choice("claim_state", "to_file", "filed", "closed"), default="to_file")

    asset: Mapped[Asset | None] = relationship()
    rider: Mapped[Rider | None] = relationship()


# --- Roster and attendance ------------------------------------------------------------------

class RosterShift(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)  # None: an open shift needing cover
    store: Mapped[str] = mapped_column(sa.String(32))
    mode: Mapped[str] = mapped_column(choice("shift_mode", *MODES), default="biker")
    shift_date: Mapped[date] = mapped_column(index=True)
    start: Mapped[str] = mapped_column(sa.String(5), default="08:00")
    end: Mapped[str] = mapped_column(sa.String(5), default="17:00")
    break_at: Mapped[str | None] = mapped_column(sa.String(5))
    published: Mapped[bool] = mapped_column(default=False, server_default=sa.false())

    rider: Mapped[Rider | None] = relationship()

    @property
    def minutes(self) -> int:
        (h1, m1), (h2, m2) = (map(int, self.start.split(":")), map(int, self.end.split(":")))
        return ((h2 * 60 + m2) - (h1 * 60 + m1)) % (24 * 60)


class DailyActivity(db.Model):
    """One rider, one client, one day: orders, logins and what the client's timesheet says."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("client.id"), index=True)
    store: Mapped[str | None] = mapped_column(sa.String(32))
    work_date: Mapped[date] = mapped_column(index=True)
    orders_count: Mapped[int] = mapped_column(default=0, server_default="0")
    rostered_minutes: Mapped[int] = mapped_column(default=0, server_default="0")
    login_minutes: Mapped[int] = mapped_column(default=0, server_default="0")
    idle_minutes: Mapped[int] = mapped_column(default=0, server_default="0")
    client_minutes: Mapped[int | None]
    reconciliation: Mapped[str] = mapped_column(choice("recon_state", "matched", "flagged", "accepted", "disputed"), default="matched")

    rider: Mapped[Rider] = relationship()
    client: Mapped[Client] = relationship()

    __table_args__ = (sa.UniqueConstraint("rider_id", "client_id", "work_date"),
                      sa.CheckConstraint("orders_count >= 0", name="orders_not_negative"))

    @property
    def present(self) -> bool:
        return self.login_minutes > 0 or self.orders_count > 0

    @property
    def gap_minutes(self) -> int | None:
        return None if self.client_minutes is None else abs(self.client_minutes - self.login_minutes)


class ClientOrder(db.Model):
    """A billable order from a client's order file. Re-uploading the same file adds nothing: order ids are unique."""

    id: Mapped[int] = mapped_column(sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("client.id"), index=True)
    order_ref: Mapped[str] = mapped_column(sa.String(60))
    order_date: Mapped[date] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(sa.String(20))  # COMPLETED or RTO_DELIVERED: only billable orders are kept
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    mode: Mapped[str] = mapped_column(choice("order_mode", *MODES))
    store: Mapped[str | None] = mapped_column(sa.String(32))

    __table_args__ = (sa.UniqueConstraint("client_id", "order_ref"),)


class LeaveRequest(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    start_date: Mapped[date]
    end_date: Mapped[date]
    paid: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(choice("leave_status", "pending", "approved", "rejected"), default="pending")
    notes: Mapped[str | None] = mapped_column(sa.String(200))

    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.CheckConstraint("end_date >= start_date", name="leave_end_after_start"),)


# --- Compliance -----------------------------------------------------------------------------

class GatePolicy(db.Model):
    """What each condition does, per market: Roster slots | Vehicle slots | Payout | Platform ID. The roster reads this."""

    id: Mapped[int] = mapped_column(primary_key=True)
    market: Mapped[str] = mapped_column(sa.String(8))
    condition: Mapped[str] = mapped_column(sa.String(40))
    roster: Mapped[str] = mapped_column(choice("gate_roster", "block", "warn", "off"), default="off")
    vehicle: Mapped[str] = mapped_column(choice("gate_vehicle", "block", "warn", "off"), default="off")
    payout: Mapped[str] = mapped_column(choice("gate_payout", "paid", "protected", "held"), default="paid")
    platform_id: Mapped[str] = mapped_column(choice("gate_platform", "block", "warn", "off"), default="off")
    override_team: Mapped[str | None] = mapped_column(sa.String(20))  # None: no override

    __table_args__ = (sa.UniqueConstraint("market", "condition"),)


class GateOverride(db.Model):
    """A named person lets a rider past one gate until a date, with a reason."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    condition: Mapped[str] = mapped_column(sa.String(40))
    reason: Mapped[str] = mapped_column(sa.String(200))
    granted_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    until: Mapped[date]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class ComplianceCase(db.Model):
    """One case engine for the eight workflows (app/compliance.py names their stages)."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    workflow: Mapped[str] = mapped_column(choice("case_wf", "visa", "dl", "ins", "acc", "leave", "abs", "exit", "bike"))
    title: Mapped[str] = mapped_column(sa.String(140))
    detail: Mapped[str | None] = mapped_column(sa.String(240))
    stage: Mapped[int] = mapped_column(default=1)
    due_date: Mapped[date | None]
    owner_user: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)  # None: the workflow's team, nobody named yet
    status: Mapped[str] = mapped_column(choice("case_status", "open", "closed"), default="open")
    source_key: Mapped[str | None] = mapped_column(sa.String(120), unique=True)  # automatic cases open once per cause
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    closed_at: Mapped[datetime | None]

    rider: Mapped[Rider | None] = relationship()
    asset: Mapped[Asset | None] = relationship()


class PerformanceFlag(db.Model):
    """Engage before blocking: a flag records the intervention and the plan."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    flag: Mapped[str] = mapped_column(sa.String(140))
    intervention: Mapped[str | None] = mapped_column(sa.String(140))
    action_plan: Mapped[str | None] = mapped_column(sa.String(140))
    review_date: Mapped[date | None]
    resolved: Mapped[bool] = mapped_column(default=False)

    rider: Mapped[Rider] = relationship()


class Grievance(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    category: Mapped[str] = mapped_column(choice("griev_cat", "pay", "incentive", "deduction", "fine", "roster", "other"), default="pay")
    subject: Mapped[str] = mapped_column(sa.String(140))
    message: Mapped[str] = mapped_column(sa.Text)
    reply: Mapped[str | None] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(choice("griev_status", "open", "resolved"), default="open")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider] = relationship()


# --- Pay: rate cards ------------------------------------------------------------------------

class RateCard(db.Model):
    """A pay plan for one client and mode (`side` pay: what riders earn; bill: what the client is billed for the same work).
    A store card overrides the client card; the narrowest wins.

    Per-order pay is a flat rate, or a bucket picked by the store's average orders per day for that mode over the cycle
    (the vendor billing convention). A fuel component adds base x fuel% x (price now - baseline) / baseline per order.
    Changes are new versions: closed cycles keep the figures they were paid on.
    """

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    client_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("client.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    version: Mapped[int] = mapped_column(default=1)
    mode: Mapped[str] = mapped_column(choice("card_mode", *MODES))
    side: Mapped[str] = mapped_column(choice("card_side", "pay", "bill"), default="pay", server_default="pay")
    store: Mapped[str | None] = mapped_column(sa.String(32))  # None: every store of the client
    effective_from: Mapped[date]
    status: Mapped[str] = mapped_column(choice("card_status", "draft", "pending_approval", "active", "archived"), default="draft")
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    fixed_salary: Mapped[Decimal] = mapped_column(Money, default=ZERO)  # per cycle, pro-rated by days present
    rate_kind: Mapped[str] = mapped_column(choice("rate_kind", "flat", "buckets"), default="flat")
    per_order_rate: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    fuel_percent: Mapped[Decimal | None] = mapped_column(sa.Numeric(5, 2))  # e.g. 7.00; None: no fuel surcharge
    fuel_baseline: Mapped[Decimal | None] = mapped_column(sa.Numeric(6, 2))  # local currency a litre at contract signing
    mg_amount: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    mg_qualifying_days: Mapped[int] = mapped_column(default=4)
    attendance_incentive: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    attendance_target_days: Mapped[int] = mapped_column(default=6)
    milestone_orders: Mapped[int] = mapped_column(default=0)
    milestone_bonus: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    change_note: Mapped[str | None] = mapped_column(sa.String(200))  # why this version exists, shown in the version history
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    client: Mapped[Client] = relationship()
    buckets: Mapped[list["RateBucket"]] = relationship(cascade="all, delete-orphan", order_by="RateBucket.min_opd")

    __table_args__ = (
        sa.CheckConstraint("per_order_rate >= 0", name="rate_not_negative"),
        sa.CheckConstraint("fixed_salary >= 0", name="fixed_not_negative"),
        sa.CheckConstraint("mg_amount >= 0", name="mg_not_negative"),
        sa.CheckConstraint("approved_by IS NULL OR submitted_by IS NULL OR approved_by != submitted_by", name="card_four_eyes"),
    )


class RateBucket(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rate_card.id"), index=True)
    min_opd: Mapped[int]  # orders per day from; the bucket runs up to the next one's start
    rate: Mapped[Decimal] = mapped_column(Money)


class FuelPrice(db.Model):
    """95 petrol (UAE Special 95, KSA Gasoline 95), local currency per litre, for a month: drives every card's fuel surcharge."""

    market: Mapped[str] = mapped_column(sa.String(8), primary_key=True)
    month: Mapped[date] = mapped_column(primary_key=True)  # first day of the month
    price: Mapped[Decimal] = mapped_column(sa.Numeric(6, 2))


# --- Pay: deductions and the liability book -------------------------------------------------

class DeductionHead(db.Model):
    """What may come out of pay, in priority order, each within its legal limit."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    code: Mapped[str] = mapped_column(sa.String(32))
    name: Mapped[str] = mapped_column(sa.String(80))
    priority: Mapped[int] = mapped_column(default=1)
    legal_basis: Mapped[str] = mapped_column(choice("head_basis", "listed", "not_listed", "not_allowed"), default="listed")
    cap_kind: Mapped[str] = mapped_column(choice("cap_kind", "wage_pct", "wage_days", "total_only"), default="total_only")
    cap_value: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    consent: Mapped[str] = mapped_column(sa.String(60), default="—")
    schedule: Mapped[str] = mapped_column(sa.String(80), default="Once")

    __table_args__ = (sa.UniqueConstraint("market", "code"),)


class LiabilityItem(db.Model):
    """The liability book: loans (with moratorium), damage, penalties, fines, carried balances."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    head_code: Mapped[str] = mapped_column(sa.String(32))
    description: Mapped[str] = mapped_column(sa.String(140))
    original_amount: Mapped[Decimal] = mapped_column(Money)
    monthly_instalment: Mapped[Decimal | None] = mapped_column(Money)  # None: taken in one go (within limits)
    outstanding: Mapped[Decimal] = mapped_column(Money)
    start_date: Mapped[date]
    moratorium_days: Mapped[int] = mapped_column(default=0)
    consent_on_file: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(choice("liab_status", "active", "frozen", "cleared", "written_off"), default="active")
    writeoff_requested_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    writeoff_approved_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider] = relationship()

    __table_args__ = (
        sa.CheckConstraint("original_amount >= 0", name="original_not_negative"),
        sa.CheckConstraint("outstanding >= 0", name="outstanding_not_negative"),
        sa.CheckConstraint("writeoff_approved_by IS NULL OR writeoff_approved_by != writeoff_requested_by", name="writeoff_four_eyes"),
    )


# --- Pay: runs and payslips -----------------------------------------------------------------

class PayoutPeriod(db.Model):
    """One payroll run: a week or a month of one market's clients on that frequency."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8))
    frequency: Mapped[str] = mapped_column(choice("period_freq", "weekly", "monthly"), default="monthly", server_default="monthly")
    start_date: Mapped[date]
    end_date: Mapped[date]
    state: Mapped[str] = mapped_column(choice("run_state", "draft", "calculated", "approved", "paid"), default="draft",
                                       server_default="draft")
    stale: Mapped[bool] = mapped_column(default=False, server_default=sa.false())  # inputs changed after calculating
    prepared_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    prepared_at: Mapped[datetime | None]
    approved_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    approved_at: Mapped[datetime | None]
    send_back_note: Mapped[str | None] = mapped_column(sa.String(240))
    closed_at: Mapped[datetime | None]  # paid: figures final

    __table_args__ = (
        sa.UniqueConstraint("market", "frequency", "start_date", name="uq_payout_period_market_freq_start"),
        sa.CheckConstraint("end_date >= start_date", name="end_after_start"),
    )

    @property
    def title(self) -> str:
        if self.frequency == "weekly":
            same = self.start_date.month == self.end_date.month
            return f"Week {self.start_date.day if same else self.start_date.strftime('%d %b')}–{self.end_date.strftime('%d %b %Y')}"
        return self.start_date.strftime("%B %Y")


class Payout(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    period_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout_period.id"))
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    gross: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    held: Mapped[bool] = mapped_column(default=False)  # the gate policy holds this rider's pay (absconding)
    flag: Mapped[str | None] = mapped_column(sa.String(80))  # why a person should look; None: clear
    bank_status: Mapped[str] = mapped_column(choice("bank_status", "ready", "exported", "paid", "rejected", "held"), default="ready")

    lines: Mapped[list["PayoutLine"]] = relationship(cascade="all, delete-orphan", order_by="PayoutLine.id")
    deductions: Mapped[list["PayoutDeduction"]] = relationship(cascade="all, delete-orphan", order_by="PayoutDeduction.id")
    period: Mapped[PayoutPeriod] = relationship()
    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.UniqueConstraint("period_id", "rider_id"), sa.CheckConstraint("gross >= 0", name="gross_not_negative"))

    def total(self, *kinds: str) -> Decimal:
        return sum((ln.amount for ln in self.lines if ln.kind in kinds), ZERO)


class PayoutLine(db.Model):
    """An earning on the payslip: one client's fixed pay, orders, fuel, MG top-up or incentive."""

    id: Mapped[int] = mapped_column(primary_key=True)
    payout_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout.id"), index=True)
    client_name: Mapped[str] = mapped_column(sa.String(80))
    kind: Mapped[str] = mapped_column(choice("line_kind", "fixed", "orders", "fuel", "mg", "incentive"))
    label: Mapped[str] = mapped_column(sa.String(160))
    amount: Mapped[Decimal] = mapped_column(Money)


class PayoutDeduction(db.Model):
    """A deduction on the payslip, naming its source record; what didn't fit is carried, a held one isn't taken at all."""

    id: Mapped[int] = mapped_column(primary_key=True)
    payout_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(160))
    head_code: Mapped[str | None] = mapped_column(sa.String(32))
    liability_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    asked: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    amount: Mapped[Decimal] = mapped_column(Money)  # taken
    carried: Mapped[Decimal] = mapped_column(Money, default=ZERO)
    held: Mapped[bool] = mapped_column(default=False)
    remaining_after: Mapped[Decimal | None] = mapped_column(Money)

    __table_args__ = (sa.CheckConstraint("amount >= 0", name="amount_not_negative"),)


# --- Settings and access --------------------------------------------------------------------

class Setting(db.Model):
    """Business rules LSN has not confirmed yet, kept as data so they change without a deploy."""

    key: Mapped[str] = mapped_column(sa.String(60), primary_key=True)
    market: Mapped[str] = mapped_column(sa.String(8), primary_key=True)
    value: Mapped[str] = mapped_column(sa.String(200))


TEAMS = {"admin": "Operator admin", "ops": "Ops", "ops_lead": "Ops lead", "hr": "HR", "finance": "Finance", "fleet": "Fleet"}


class User(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(sa.String(254), unique=True)  # stored lower-case
    password_hash: Mapped[str] = mapped_column(sa.String(255))
    team: Mapped[str] = mapped_column(choice("team", *TEAMS), default="admin", server_default="admin")
    must_change_password: Mapped[bool] = mapped_column(default=True)
    temp_password_expires_at: Mapped[datetime | None]
    last_login: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    active: Mapped[bool] = mapped_column(default=True)  # disabled logins are refused
    is_super: Mapped[bool] = mapped_column(default=False)  # a mega operator: the original from the environment, or one it made
    super_granted_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)  # who made this one a mega operator; None for the original

    operator_markets: Mapped[list["OperatorMarket"]] = relationship(cascade="all, delete-orphan")
    view_market = None  # not stored: the market picked in the header for this request (policy.enforce_login sets it)

    @property
    def is_original_super(self) -> bool:
        """The mega operator from the server's environment: no one can disable, reset or demote it here."""
        return self.is_super and self.super_granted_by is None

    @property
    def all_markets(self) -> list[str]:
        mine = {m.market for m in self.operator_markets}
        return [m for m in MARKET_TZ if self.is_super or m in mine]  # a fixed order, so the default view is always the same

    @property
    def markets(self) -> list[str]:
        """The market in view: pages work one market at a time, so money never mixes currencies."""
        every = self.all_markets
        return [self.view_market] if self.view_market in every else every[:1]

    def in_team(self, *teams: str) -> bool:
        """Admins and the mega operator can do anything a team can."""
        return self.is_super or self.team == "admin" or self.team in teams


class OperatorMarket(db.Model):
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("user.id"), primary_key=True)
    market: Mapped[str] = mapped_column(sa.String(8), primary_key=True)


class AuditEvent(db.Model):
    """Security and money events. Ids and route names only: never emails, names or document numbers. Never edited."""

    id: Mapped[int] = mapped_column(sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    event: Mapped[str] = mapped_column(sa.String(40))
    user_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    detail: Mapped[str | None] = mapped_column(sa.String(200))
