import json
import uuid
from datetime import UTC, date, datetime, time, timedelta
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
MARKET_CENTRE = {"UAE": (25.2048, 55.2708), "KSA": (24.7136, 46.6753)}  # Dubai, Riyadh city centres: where an empty map opens
CURRENCY = {"UAE": "AED", "KSA": "SAR"}
MODES = {"biker": "Motorcyclist", "cyclist": "Cyclist"}  # the build pack's "biker" rides a motorcycle
STATUSES = {"onboarding": "Onboarding", "active": "Active", "on_hold": "On hold", "inactive": "Inactive",
            "absconded": "Absconded", "exited": "Exited"}
PAID_STATUSES = ("active", "on_hold")  # on hold after an accident: the payout is protected
FREQUENCIES = {"monthly": "Monthly", "weekly": "Weekly"}


def today(market: str = "UAE") -> date:
    return datetime.now(MARKET_TZ[market]).date()


def utcnow() -> datetime:
    """Naive UTC: every timestamp column stores UTC without a zone."""
    return datetime.now(UTC).replace(tzinfo=None)


def choice(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=20)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(sa.Uuid, primary_key=True, default=uuid.uuid4)


Money = sa.Numeric(10, 2)


class Rider(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    full_name: Mapped[str] = mapped_column(sa.String(120))
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    nationality: Mapped[str] = mapped_column(sa.String(60))
    phone: Mapped[str | None] = mapped_column(EncryptedString)
    date_of_birth: Mapped[str | None] = mapped_column(EncryptedString)  # ISO YYYY-MM-DD; unlocks the contract PDF
    deployment_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(choice("status", *STATUSES), default="onboarding")
    manpower_partner: Mapped[str | None] = mapped_column(sa.String(120))
    mode: Mapped[str] = mapped_column(choice("mode", *MODES), default="biker", server_default="biker")
    staff_id: Mapped[str | None] = mapped_column(sa.String(20), unique=True)  # generated on save: UAE-00001
    phone_index: Mapped[str | None] = mapped_column(sa.String(64), index=True)  # keyed hash: log in by phone
    # Extended profile (the AMNET sheet). Bank details and the emergency number are encrypted.
    accommodation: Mapped[str | None] = mapped_column(sa.String(120))
    visa_sponsor: Mapped[str | None] = mapped_column(sa.String(120))
    emergency_contact_name: Mapped[str | None] = mapped_column(sa.String(120))
    emergency_contact_phone: Mapped[str | None] = mapped_column(EncryptedString)
    bank_name: Mapped[str | None] = mapped_column(sa.String(80))
    iban: Mapped[str | None] = mapped_column(EncryptedString)
    last_contact_on: Mapped[date | None]  # an operator reached the rider: resets the absconding clock
    blocked_at: Mapped[datetime | None]
    blocked_reason: Mapped[str | None] = mapped_column(sa.String(200))
    blocked_by_rule: Mapped[bool] = mapped_column(default=False, server_default=sa.false())  # rules may lift it again
    exit_date: Mapped[date | None]
    exit_checks: Mapped[str | None] = mapped_column(sa.String(200))  # ticked exit checklist keys, comma separated

    documents: Mapped[list["Document"]] = relationship(back_populates="rider")
    user: Mapped["User | None"] = relationship(back_populates="rider")
    client_links: Mapped[list["RiderClient"]] = relationship(cascade="all, delete-orphan", order_by="RiderClient.client_id")
    # Recurring deductions per pay cycle (accommodation, SIM, visa recovery...), each under a deduction head.
    deductions: Mapped[list["RiderDeduction"]] = relationship(cascade="all, delete-orphan", order_by="RiderDeduction.id")

    @validates("phone")
    def _index_phone(self, key, value):
        self.phone_index = blind_index(phone_key(value)) if value else None
        return value

    @property
    def clients(self) -> list["Client"]:
        return [link.client for link in self.client_links]

    @property
    def checks(self) -> set[str]:
        return set(filter(None, (self.exit_checks or "").split(",")))

    def missing_types(self) -> list["DocumentType"]:
        """Required document types of this rider's market and mode with no usable current document.
        A motorcyclist's licence counts only if its class is motorcycle."""
        have = sa.select(Document.document_type_id).where(Document.rider_id == self.id, Document.state == "current")
        types = list(db.session.scalars(
            sa.select(DocumentType).where(DocumentType.market == self.market, DocumentType.required,
                                          sa.or_(DocumentType.for_mode.is_(None), DocumentType.for_mode == self.mode))
            .order_by(DocumentType.name)
        ))
        missing = []
        for t in types:
            doc = db.session.scalar(sa.select(Document).where(Document.rider_id == self.id, Document.document_type_id == t.id,
                                                              Document.state == "current"))
            if doc is None or (t.for_mode == "biker" and doc.details.get("licence_class") != "Motorcycle"):
                missing.append(t)
        return missing


def phone_key(phone: str) -> str:
    """Digits only, so "+971 50 000 0001" and "971500000001" find the same rider."""
    return "".join(ch for ch in phone if ch.isdigit())


class RiderClient(db.Model):
    """A rider works for one or more clients; each client's rate card applies to that client's orders."""

    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), primary_key=True)
    client_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("client.id"), primary_key=True)
    store: Mapped[str | None] = mapped_column(sa.String(80))  # a card for this store beats the client-wide card

    client: Mapped["Client"] = relationship()


class RiderDeduction(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    amount: Mapped[Decimal] = mapped_column(Money)  # per pay cycle
    head_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("deduction_head.id"))  # None: the "Other" head
    ends_on: Mapped[date | None]  # None: until removed

    head: Mapped["DeductionHead | None"] = relationship()

    __table_args__ = (sa.CheckConstraint("amount > 0", name="amount_positive"),)


class Client(db.Model):
    """A delivery client LSN works for; rate cards differ per client."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    frequency: Mapped[str] = mapped_column(choice("frequency", *FREQUENCIES), default="monthly", server_default="monthly")
    billing_rate: Mapped[Decimal | None] = mapped_column(Money)  # what the client pays LSN per order: the margin report

    __table_args__ = (sa.UniqueConstraint("market", "name"),)


class DocumentType(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8))
    name: Mapped[str] = mapped_column(sa.String(80))
    renewal_cycle_months: Mapped[int | None]  # None: not known yet
    required_before: Mapped[str] = mapped_column(
        choice("required_before", "onboarding", "first_delivery", "unknown"), default="unknown"
    )
    rider_uploads: Mapped[bool] = mapped_column(default=False)  # riders upload this one themselves
    required: Mapped[bool] = mapped_column(default=True, server_default=sa.true())  # False: typed in under "Other"; never "missing"
    password_protected: Mapped[bool] = mapped_column(default=False)  # download is a PDF locked with the rider's birthday
    for_mode: Mapped[str | None] = mapped_column(sa.String(20))  # required only for riders of this mode; None: everyone

    __table_args__ = (sa.UniqueConstraint("market", "name"),)


class Document(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    document_type_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("document_type.id"))
    document_number: Mapped[str] = mapped_column(EncryptedString)
    document_number_index: Mapped[str] = mapped_column(sa.String(64), index=True)
    issue_date: Mapped[date | None]  # not every document has one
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
    # The type's own extra fields (names, class, employer...) as JSON, encrypted: they are personal data.
    details_json: Mapped[str | None] = mapped_column("details", EncryptedString)
    # Who confirmed the document, and when. An operator's own entry is verified on entry; a rider's upload waits
    # in "To check" until an operator verifies it or turns it down (revoked, with a reason).
    verified_at: Mapped[datetime | None]
    verified_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    rejection_reason: Mapped[str | None] = mapped_column(sa.String(200))

    rider: Mapped[Rider] = relationship(back_populates="documents")
    document_type: Mapped[DocumentType] = relationship()

    __table_args__ = (
        sa.CheckConstraint("issue_date IS NULL OR expiry_date > issue_date", name="expiry_after_issue"),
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

    @property
    def details(self) -> dict[str, str]:
        return json.loads(self.details_json) if self.details_json else {}

    @details.setter
    def details(self, value: dict[str, str]) -> None:
        self.details_json = json.dumps(value) if value else None


class StagedFile(db.Model):
    """A scan an operator uploaded in a batch, waiting to be matched to a rider's document.

    Seen only by the operator who uploaded it. Encrypted like every other file; deleted once it is filed or discarded.
    """

    id: Mapped[uuid.UUID] = uuid_pk()
    uploaded_by: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("user.id", ondelete="CASCADE"), index=True)
    uploaded_at: Mapped[datetime] = mapped_column(default=utcnow)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id", ondelete="SET NULL"))  # picked or guessed
    file_data: Mapped[bytes] = mapped_column(EncryptedBytes, deferred=True)
    file_type: Mapped[str] = mapped_column(sa.String(40))
    file_name: Mapped[str] = mapped_column(sa.String(120))
    file_size: Mapped[int]

    rider: Mapped[Rider | None] = relationship()


class Asset(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    type: Mapped[str] = mapped_column(choice("asset_type", "bike", "cycle"))
    identifier: Mapped[str] = mapped_column(sa.String(40), unique=True)
    owner: Mapped[str] = mapped_column(choice("owner", "lsn", "partner", "rider", "unknown"), default="unknown")
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    service_interval_days: Mapped[int | None]  # None: not known yet (rider-added vehicles)
    last_service_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(choice("asset_status", "active", "in_repair", "off_road", "retired"),
                                        default="active", server_default="active")
    registration_expiry: Mapped[date | None]
    insurance_policy: Mapped[str | None] = mapped_column(sa.String(60))
    insurance_expiry: Mapped[date | None]
    odometer_km: Mapped[int | None]
    service_interval_km: Mapped[int | None]
    last_service_km: Mapped[int | None]
    service_booked_on: Mapped[date | None]  # the bike is off the roster that day

    rider: Mapped[Rider | None] = relationship()

    __table_args__ = (sa.CheckConstraint("service_interval_days > 0", name="interval_positive"),
                      sa.CheckConstraint("service_interval_km > 0", name="km_interval_positive"))

    @property
    def next_service_due(self) -> date | None:
        if self.last_service_date is None or self.service_interval_days is None:
            return None
        return self.last_service_date + timedelta(days=self.service_interval_days)

    @property
    def km_to_service(self) -> int | None:
        if None in (self.odometer_km, self.service_interval_km, self.last_service_km):
            return None
        return self.last_service_km + self.service_interval_km - self.odometer_km

    def service_overdue(self, on: date) -> bool:
        """Due by date or by distance, whichever comes first."""
        return bool((self.next_service_due and self.next_service_due < on) or (self.km_to_service is not None and self.km_to_service < 0))


class VehicleAssignment(db.Model):
    """Who had which vehicle when: a fine at a time on a plate finds its rider here."""

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    start_at: Mapped[datetime]
    end_at: Mapped[datetime | None]  # None: still has it

    asset: Mapped[Asset] = relationship()
    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.CheckConstraint("end_at IS NULL OR end_at >= start_at", name="end_after_start"),)


class RiderLocation(db.Model):
    """A position reported by the riders' app (through the API). Kept `location_days`, then pruned by the daily job."""

    id: Mapped[int] = mapped_column(primary_key=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"))
    recorded_at: Mapped[datetime]  # UTC
    latitude: Mapped[Decimal] = mapped_column(sa.Numeric(9, 6))
    longitude: Mapped[Decimal] = mapped_column(sa.Numeric(9, 6))
    accuracy_m: Mapped[int | None]
    received_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (sa.UniqueConstraint("rider_id", "recorded_at"),  # a resent point is refused, not doubled
                      sa.CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
                      sa.CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"))


class MaintenanceEvent(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    event_date: Mapped[date]
    type: Mapped[str] = mapped_column(choice("event_type", "service", "repair", "inspection", "other"))
    notes: Mapped[str | None] = mapped_column(sa.Text)
    cost: Mapped[Decimal | None] = mapped_column(Money)

    asset: Mapped[Asset] = relationship()

    __table_args__ = (sa.CheckConstraint("cost >= 0", name="cost_not_negative"),)


class PayoutPeriod(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8))
    frequency: Mapped[str] = mapped_column(choice("frequency", *FREQUENCIES), default="monthly", server_default="monthly")
    start_date: Mapped[date]
    end_date: Mapped[date]
    closed_at: Mapped[datetime | None]  # None: still open, figures can change

    __table_args__ = (
        sa.UniqueConstraint("market", "frequency", "start_date", name="uq_payout_period_cycle"),
        sa.CheckConstraint("end_date >= start_date", name="end_after_start"),
    )

    @property
    def label(self) -> str:
        if self.frequency == "weekly":
            return f"Week of {self.start_date:%d %b %Y}"
        return f"{self.start_date:%B %Y}"


class Payout(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    period_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout_period.id"))
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    gross: Mapped[Decimal] = mapped_column(Money)  # payable by LSN: the override when set, else the calculated figure
    net: Mapped[Decimal] = mapped_column(Money)  # gross minus what the deductions engine took; never below the floor
    orders: Mapped[int | None]
    attendance_days: Mapped[int | None]
    calculated: Mapped[Decimal | None] = mapped_column(Money)  # the sum of the client lines
    # The exception: an operator typed the final payout by hand. Kept through recalculation.
    override_reason: Mapped[str | None] = mapped_column(sa.String(200))
    overridden_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    final: Mapped[bool] = mapped_column(default=False, server_default=sa.false())  # an exit's final settlement
    locked_at: Mapped[datetime | None]  # a final settlement is fixed on its own, before its period closes
    transfer_status: Mapped[str] = mapped_column(choice("transfer_status", "pending", "sent", "rejected", "resolved"),
                                                 default="pending", server_default="pending")
    transfer_note: Mapped[str | None] = mapped_column(sa.String(200))

    lines: Mapped[list["PayoutLine"]] = relationship(cascade="all, delete-orphan", order_by="PayoutLine.id")
    deductions: Mapped[list["PayoutDeduction"]] = relationship(cascade="all, delete-orphan", order_by="PayoutDeduction.id")
    period: Mapped[PayoutPeriod] = relationship()
    rider: Mapped[Rider] = relationship()

    __table_args__ = (
        sa.UniqueConstraint("period_id", "rider_id"),
        sa.CheckConstraint("gross >= 0", name="gross_not_negative"),
    )

    @property
    def fixed(self) -> bool:
        """Closed, or a locked final settlement: figures can't change and the rider may see it."""
        return bool(self.locked_at or self.period.closed_at)

    @property
    def mg_applied(self) -> bool:
        return any(line.mg_applied for line in self.lines)


class PayoutLine(db.Model):
    """One client's part of a rider's payout, and how it was reached: kept so a closed period reads the same forever."""

    id: Mapped[int] = mapped_column(primary_key=True)
    payout_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout.id"), index=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("client.id"))
    rate_card_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rate_card.id"))
    orders: Mapped[int] = mapped_column(default=0)
    days: Mapped[int] = mapped_column(default=0)
    rate: Mapped[Decimal] = mapped_column(Money, default=0)
    base: Mapped[Decimal] = mapped_column(Money, default=0)
    fuel: Mapped[Decimal] = mapped_column(Money, default=0)
    fixed: Mapped[Decimal] = mapped_column(Money, default=0)
    incentives: Mapped[Decimal] = mapped_column(Money, default=0)
    mg_applied: Mapped[bool] = mapped_column(default=False)
    amount: Mapped[Decimal] = mapped_column(Money)

    client: Mapped["Client | None"] = relationship()
    rate_card: Mapped["RateCard | None"] = relationship()


class PayoutDeduction(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    payout_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))  # the deduction head
    amount: Mapped[Decimal] = mapped_column(Money)  # what was taken
    owed: Mapped[Decimal | None] = mapped_column(Money)  # what was due this cycle; the rest carries forward
    source: Mapped[str | None] = mapped_column(sa.String(60), index=True)  # what it pays off: loan:<id>, fine:<id>...
    reference: Mapped[str | None] = mapped_column(sa.String(120))  # shown on the payslip: fine number, loan name

    __table_args__ = (sa.CheckConstraint("amount >= 0", name="amount_not_negative"),)


class RateCard(db.Model):
    """What LSN pays per order for one market, client and mode over an effective period. Set by operators, never in code."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8))
    client_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("client.id"), index=True)
    mode: Mapped[str] = mapped_column(choice("card_mode", *MODES))
    effective_from: Mapped[date]
    effective_to: Mapped[date | None]  # None: currently in force
    currency: Mapped[str] = mapped_column(sa.String(3))
    minimum_guarantee: Mapped[Decimal] = mapped_column(Money)  # monthly floor
    # The MG qualifying rule: what a rider must do to be eligible for the MG.
    mg_min_days: Mapped[int]
    mg_min_orders: Mapped[int | None]
    # Fuel surcharge (motorcyclists only): flat amount per order, or a percentage of the per-order rate,
    # reviewed when the pump price leaves the band.
    fuel_type: Mapped[str | None] = mapped_column(choice("fuel_type", "flat", "percent"))
    fuel_value: Mapped[Decimal | None] = mapped_column(Money)
    fuel_review_floor: Mapped[Decimal | None] = mapped_column(Money)
    fuel_review_ceiling: Mapped[Decimal | None] = mapped_column(Money)
    fixed_salary: Mapped[Decimal] = mapped_column(Money, default=0, server_default="0")  # paid per cycle on top of orders
    store: Mapped[str | None] = mapped_column(sa.String(80))  # None: every store of the client

    client: Mapped[Client] = relationship()
    slabs: Mapped[list["RateSlab"]] = relationship(cascade="all, delete-orphan", order_by="RateSlab.min_orders")
    incentives: Mapped[list["RateIncentive"]] = relationship(cascade="all, delete-orphan", order_by="RateIncentive.id")

    __table_args__ = (
        sa.CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="to_after_from"),
        sa.CheckConstraint("minimum_guarantee >= 0", name="mg_not_negative"),
        sa.CheckConstraint("mg_min_days >= 0", name="days_not_negative"),
        sa.CheckConstraint("fuel_type IS NULL OR fuel_value >= 0", name="fuel_value_set"),
    )


class RateSlab(db.Model):
    """A band of monthly orders and its per-order rate. max_orders None: and above."""

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rate_card.id"), index=True)
    min_orders: Mapped[int]
    max_orders: Mapped[int | None]
    rate: Mapped[Decimal] = mapped_column(Money)

    __table_args__ = (sa.CheckConstraint("rate >= 0", name="rate_not_negative"),)


class RateIncentive(db.Model):
    """A conditional bonus on a card: paid when the cycle's orders and days reach the thresholds."""

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rate_card.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    min_orders: Mapped[int | None]
    min_days: Mapped[int | None]
    amount: Mapped[Decimal] = mapped_column(Money)

    __table_args__ = (sa.CheckConstraint("amount > 0", name="amount_positive"),)


class DailyOrders(db.Model):
    """One rider's orders for one client on one day, as the client reported them. A row counts as a day attended."""

    id: Mapped[int] = mapped_column(primary_key=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    client_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("client.id"), index=True)
    order_date: Mapped[date]
    orders: Mapped[int]
    hours: Mapped[Decimal | None] = mapped_column(sa.Numeric(5, 2))  # client-reported hours, for reconciliation

    rider: Mapped[Rider] = relationship()
    client: Mapped["Client | None"] = relationship()

    __table_args__ = (
        sa.UniqueConstraint("rider_id", "order_date", "client_id", name="uq_daily_orders_rider_day_client"),
        sa.CheckConstraint("orders >= 0", name="orders_not_negative"),
    )


class Attendance(db.Model):
    """A rider's login and logout for a day and how long they sat idle (from the rider app's export)."""

    id: Mapped[int] = mapped_column(primary_key=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    work_date: Mapped[date] = mapped_column(index=True)
    login_at: Mapped[time]
    logout_at: Mapped[time | None]
    idle_minutes: Mapped[int] = mapped_column(default=0)

    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.UniqueConstraint("rider_id", "work_date", name="uq_attendance_rider_day"),
                      sa.CheckConstraint("idle_minutes >= 0", name="idle_not_negative"))

    @property
    def hours(self) -> Decimal | None:
        if self.logout_at is None:
            return None
        minutes = (self.logout_at.hour * 60 + self.logout_at.minute) - (self.login_at.hour * 60 + self.login_at.minute)
        return Decimal(minutes % (24 * 60)) / 60  # past midnight wraps


SHIFT_HOURS = 10


class RosterShift(db.Model):
    """A rider's shift on a day. One per rider per day. Every shift is SHIFT_HOURS long; breaks aren't tracked (pay is by rate card)."""

    id: Mapped[int] = mapped_column(primary_key=True)
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    shift_date: Mapped[date] = mapped_column(index=True)
    start_time: Mapped[time]

    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.UniqueConstraint("rider_id", "shift_date", name="uq_roster_shift_rider_day"),)

    @property
    def end_time(self) -> time:
        return (datetime.combine(self.shift_date, self.start_time) + timedelta(hours=SHIFT_HOURS)).time()


class Leave(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    start_date: Mapped[date]
    end_date: Mapped[date]
    reason: Mapped[str | None] = mapped_column(sa.String(200))
    status: Mapped[str] = mapped_column(choice("leave_status", "requested", "approved", "rejected"), default="requested")
    paid: Mapped[bool] = mapped_column(default=False)  # set by the operator on approval, per policy
    decided_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.CheckConstraint("end_date >= start_date", name="end_after_start"),)


class TrafficFine(db.Model):
    """A government fine on a plate at a time, matched to the rider who had the vehicle then."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    fine_number: Mapped[str] = mapped_column(sa.String(40), unique=True)
    plate: Mapped[str] = mapped_column(sa.String(40), index=True)
    offence_at: Mapped[datetime]
    amount: Mapped[Decimal] = mapped_column(Money)
    description: Mapped[str | None] = mapped_column(sa.String(200))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("asset.id"))
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    # unmatched: no rider had the plate then; charged: deducted; disputed: paused until an operator decides.
    status: Mapped[str] = mapped_column(choice("fine_status", "unmatched", "charged", "disputed", "waived"))
    dispute_note: Mapped[str | None] = mapped_column(sa.String(300))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider | None] = relationship()
    asset: Mapped[Asset | None] = relationship()

    __table_args__ = (sa.CheckConstraint("amount > 0", name="amount_positive"),)


class DamageCharge(db.Model):
    """Damage to a vehicle; once approved, the chargeable part is deducted from the rider."""

    id: Mapped[uuid.UUID] = uuid_pk()
    asset_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("asset.id"), index=True)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    event_date: Mapped[date]
    description: Mapped[str] = mapped_column(sa.String(300))
    repair_cost: Mapped[Decimal] = mapped_column(Money)
    chargeable: Mapped[Decimal] = mapped_column(Money, default=0)
    status: Mapped[str] = mapped_column(choice("damage_status", "pending", "approved", "rejected"), default="pending")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)

    asset: Mapped[Asset] = relationship()
    rider: Mapped[Rider | None] = relationship()

    __table_args__ = (sa.CheckConstraint("repair_cost >= 0 AND chargeable >= 0", name="amounts_not_negative"),)


INCIDENT_CHECKS = {"medical": "Medical clearance", "vehicle": "Vehicle repaired or replaced", "briefing": "Safety briefing done"}
EXIT_CHECKS = {"vehicle": "Vehicle returned", "sim": "SIM returned", "uniform": "Uniform and bag returned",
               "documents": "Original documents handed back"}


class Incident(db.Model):
    """An accident: the rider goes on hold (still paid), the vehicle to repair, until the return-to-work checklist is done."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("asset.id"))
    occurred_on: Mapped[date]
    description: Mapped[str] = mapped_column(sa.Text)
    evidence_data: Mapped[bytes | None] = mapped_column(EncryptedBytes, deferred=True)
    evidence_type: Mapped[str | None] = mapped_column(sa.String(40))
    evidence_name: Mapped[str | None] = mapped_column(sa.String(120))
    checks: Mapped[str | None] = mapped_column(sa.String(200))  # ticked INCIDENT_CHECKS keys, comma separated
    status: Mapped[str] = mapped_column(choice("incident_status", "open", "closed"), default="open")
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    closed_at: Mapped[datetime | None]

    rider: Mapped[Rider] = relationship()
    asset: Mapped[Asset | None] = relationship()

    @property
    def ticked(self) -> set[str]:
        return set(filter(None, (self.checks or "").split(",")))


class InsuranceClaim(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    incident_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("incident.id"))
    asset_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("asset.id"))
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    insurer: Mapped[str] = mapped_column(sa.String(80))
    claim_number: Mapped[str] = mapped_column(sa.String(60))
    status: Mapped[str] = mapped_column(choice("claim_status", "filed", "approved", "rejected", "settled"), default="filed")
    claim_amount: Mapped[Decimal] = mapped_column(Money)
    settled_amount: Mapped[Decimal | None] = mapped_column(Money)
    rider_recovery: Mapped[Decimal | None] = mapped_column(Money)  # the rider's share, recovered through deductions
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider | None] = relationship()
    asset: Mapped[Asset | None] = relationship()
    incident: Mapped[Incident | None] = relationship()


class DeductionHead(db.Model):
    """A kind of deduction, taken in priority order (1 first), at most `cap` a cycle. System heads have a key."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8))
    name: Mapped[str] = mapped_column(sa.String(80))
    key: Mapped[str | None] = mapped_column(sa.String(20))  # loan, fine, damage, claim, advance, penalty, carry, other
    priority: Mapped[int] = mapped_column(default=50)
    cap: Mapped[Decimal | None] = mapped_column(Money)  # None: no cap

    __table_args__ = (sa.UniqueConstraint("market", "name"), sa.CheckConstraint("cap IS NULL OR cap >= 0", name="cap_not_negative"))


class Loan(db.Model):
    """Money LSN lent a rider (a driving-licence loan, a visa cost, an opening balance from migration).
    Nothing is deducted until the moratorium ends; then one instalment a cycle until it is paid off."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    principal: Mapped[Decimal] = mapped_column(Money)
    start_date: Mapped[date]
    moratorium_days: Mapped[int] = mapped_column(default=30)
    instalment: Mapped[Decimal] = mapped_column(Money)
    status: Mapped[str] = mapped_column(choice("loan_status", "active", "frozen", "closed"), default="active")
    created_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)

    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.CheckConstraint("principal > 0 AND instalment > 0", name="amounts_positive"),
                      sa.CheckConstraint("moratorium_days >= 0", name="moratorium_not_negative"))

    @property
    def first_deduction(self) -> date:
        return self.start_date + timedelta(days=self.moratorium_days)


class Advance(db.Model):
    """An instant withdrawal against earnings already accrued this cycle; netted off the next payout."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    taken_on: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Money)

    __table_args__ = (sa.CheckConstraint("amount > 0", name="amount_positive"),)


class Penalty(db.Model):
    """A penalty from a block rule (or typed by an operator), deducted like any other head."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    on_date: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Money)
    reason: Mapped[str] = mapped_column(sa.String(200))

    __table_args__ = (sa.CheckConstraint("amount > 0", name="amount_positive"),)


class LiabilityAdjustment(db.Model):
    """Money recovered outside payroll, or a write-off. A write-off needs a second operator to approve it."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    kind: Mapped[str] = mapped_column(choice("adjustment_kind", "recovery", "write_off"))
    amount: Mapped[Decimal] = mapped_column(Money)
    note: Mapped[str] = mapped_column(sa.String(200))
    status: Mapped[str] = mapped_column(choice("adjustment_status", "pending", "approved", "rejected"), default="pending")
    requested_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider] = relationship()

    __table_args__ = (sa.CheckConstraint("amount > 0", name="amount_positive"),
                      sa.CheckConstraint("approved_by IS NULL OR approved_by != requested_by", name="four_eyes"))


class Task(db.Model):
    """Work for an operator: a renewal, a service booking, a return-to-work checklist. source_key stops duplicates."""

    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    asset_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("asset.id"))
    kind: Mapped[str] = mapped_column(sa.String(30))
    title: Mapped[str] = mapped_column(sa.String(200))
    due_date: Mapped[date]
    owner_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("user.id"))
    status: Mapped[str] = mapped_column(choice("task_status", "open", "done"), default="open")
    source_key: Mapped[str | None] = mapped_column(sa.String(80), unique=True)
    done_at: Mapped[datetime | None]
    done_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider | None] = relationship()
    asset: Mapped[Asset | None] = relationship()
    owner: Mapped["User | None"] = relationship()


class Intervention(db.Model):
    """Engagement first: a performance flag answered with a conversation and an action plan, not a block."""

    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    logged_on: Mapped[date]
    flag: Mapped[str] = mapped_column(sa.String(120))
    action_plan: Mapped[str] = mapped_column(sa.String(500))
    follow_up_on: Mapped[date | None]
    outcome: Mapped[str | None] = mapped_column(sa.String(300))
    logged_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)

    rider: Mapped[Rider] = relationship()


GRIEVANCE_CATEGORIES = {"pay": "Pay", "documents": "Documents", "vehicle": "Vehicle", "roster": "Roster and shifts", "other": "Other"}


class Grievance(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    category: Mapped[str] = mapped_column(choice("grievance_category", *GRIEVANCE_CATEGORIES))
    subject: Mapped[str] = mapped_column(sa.String(120))
    body: Mapped[str] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(choice("grievance_status", "open", "answered", "closed"), default="open")
    reply: Mapped[str | None] = mapped_column(sa.Text)
    replied_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    replied_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    rider: Mapped[Rider] = relationship()


class ApiKey(db.Model):
    """A key for a client system to push CSV data for one market. Only a hash is stored; the key is shown once."""

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(sa.String(80))
    market: Mapped[str] = mapped_column(sa.String(8))
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True)
    prefix: Mapped[str] = mapped_column(sa.String(12))
    created_by: Mapped[uuid.UUID] = mapped_column(sa.Uuid)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class Setting(db.Model):
    """Business rules LSN has not confirmed yet, kept as data so they change without a deploy."""

    key: Mapped[str] = mapped_column(sa.String(60), primary_key=True)
    market: Mapped[str] = mapped_column(sa.String(8), primary_key=True)
    value: Mapped[str] = mapped_column(sa.String(200))


class User(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(sa.String(254), unique=True)  # stored lower-case
    password_hash: Mapped[str] = mapped_column(sa.String(255))
    role: Mapped[str] = mapped_column(choice("role", "rider", "operator"))
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), unique=True)
    must_change_password: Mapped[bool] = mapped_column(default=True)
    temp_password_expires_at: Mapped[datetime | None]
    last_login: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    active: Mapped[bool] = mapped_column(default=True)  # disabled logins are refused
    is_super: Mapped[bool] = mapped_column(default=False)  # the mega operator, set only from the environment

    rider: Mapped[Rider | None] = relationship(back_populates="user")
    operator_markets: Mapped[list["OperatorMarket"]] = relationship(cascade="all, delete-orphan")

    __table_args__ = (
        sa.CheckConstraint("(role = 'rider') = (rider_id IS NOT NULL)", name="rider_link_matches_role"),
    )

    @property
    def markets(self) -> list[str]:
        if self.is_super:
            return list(MARKET_TZ)
        return [m.market for m in self.operator_markets]


class OperatorMarket(db.Model):
    user_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("user.id"), primary_key=True)
    market: Mapped[str] = mapped_column(sa.String(8), primary_key=True)


class AuditEvent(db.Model):
    """Security events. Ids and route names only: never emails, names or document numbers."""

    id: Mapped[int] = mapped_column(sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    event: Mapped[str] = mapped_column(sa.String(40))
    user_id: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)  # no FK: the trail outlives the user
    detail: Mapped[str | None] = mapped_column(sa.String(200))


@sa.event.listens_for(Rider, "before_insert")
def _staff_id(mapper, connection, rider: Rider) -> None:
    """Every new rider gets the next staff ID of their market, e.g. UAE-00042."""
    if rider.staff_id:
        return
    prefix = f"{rider.market}-"
    last = connection.scalar(sa.select(sa.func.max(Rider.staff_id)).where(Rider.staff_id.like(prefix + "%")))
    number = max(int(last[len(prefix):]) if last else 0, connection.info.get(("staff_id", prefix), 0)) + 1
    connection.info[("staff_id", prefix)] = number  # several riders in one flush must not get the same number
    rider.staff_id = f"{prefix}{number:05d}"


def set_clients(rider: Rider, clients: list[Client], stores: dict | None = None) -> None:
    """Replace the rider's clients, keeping the links (and stores) that stay. stores: client id -> store name."""
    keep = {link.client_id: link for link in rider.client_links}
    rider.client_links = [keep.get(c.id) or RiderClient(client_id=c.id, client=c) for c in clients]
    if stores is not None:
        for link in rider.client_links:
            link.store = stores.get(link.client_id) or None


def assign_vehicle(asset: Asset, rider_id: uuid.UUID | None) -> None:
    """Point the vehicle at a rider (or the pool) and keep the dated history fines are matched against."""
    if asset.rider_id == rider_id and asset.id is not None:
        return
    now = utcnow()
    if asset.id is not None:
        for open_row in db.session.scalars(sa.select(VehicleAssignment).where(VehicleAssignment.asset_id == asset.id,
                                                                              VehicleAssignment.end_at.is_(None))):
            open_row.end_at = now
    asset.rider_id = rider_id
    if rider_id is not None:
        db.session.add(VehicleAssignment(asset=asset, rider_id=rider_id, start_at=now))
