import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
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

MARKET_TZ = {"UAE": ZoneInfo("Asia/Dubai")}  # KSA later: Asia/Riyadh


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
    status: Mapped[str] = mapped_column(choice("status", "onboarding", "active", "inactive"), default="onboarding")
    manpower_partner: Mapped[str | None] = mapped_column(sa.String(120))
    salary: Mapped[Decimal | None] = mapped_column(Money)  # as the operator typed it, per salary_period; changed only for a raise
    salary_period: Mapped[str] = mapped_column(choice("salary_period", "monthly", "yearly"), default="monthly")
    recovery_amount: Mapped[Decimal | None] = mapped_column(Money)  # onboarding cost to win back, in 12 equal months
    recovery_start: Mapped[date | None]  # first day of the first month a recovery deduction is taken

    documents: Mapped[list["Document"]] = relationship(back_populates="rider")
    user: Mapped["User | None"] = relationship(back_populates="rider")

    __table_args__ = (
        sa.CheckConstraint("salary >= 0", name="salary_not_negative"),
        sa.CheckConstraint("recovery_amount > 0", name="recovery_positive"),
    )

    @property
    def monthly_salary(self) -> Decimal | None:
        """Each month's gross: a yearly salary is paid in twelve equal parts."""
        if self.salary is None:
            return None
        return self.salary if self.salary_period == "monthly" else (self.salary / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def missing_types(self) -> list["DocumentType"]:
        """Document types of this rider's market with no current document."""
        have = sa.select(Document.document_type_id).where(Document.rider_id == self.id, Document.state == "current")
        return list(db.session.scalars(
            sa.select(DocumentType).where(DocumentType.market == self.market, DocumentType.required, DocumentType.id.not_in(have))
            .order_by(DocumentType.name)
        ))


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
    # A rider's upload waits for an operator: checked (reviewed_at set) or turned down (revoked, with a reason).
    reviewed_at: Mapped[datetime | None]
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(sa.Uuid)
    rejection_reason: Mapped[str | None] = mapped_column(sa.String(200))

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


class Asset(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    market: Mapped[str] = mapped_column(sa.String(8), index=True)
    type: Mapped[str] = mapped_column(choice("asset_type", "bike", "cycle", "car"))
    identifier: Mapped[str] = mapped_column(sa.String(40), unique=True)
    owner: Mapped[str] = mapped_column(choice("owner", "lsn", "partner", "rider", "unknown"), default="unknown")
    rider_id: Mapped[uuid.UUID | None] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    service_interval_days: Mapped[int | None]  # None: not known yet (rider-added vehicles)
    last_service_date: Mapped[date | None]

    rider: Mapped[Rider | None] = relationship()

    __table_args__ = (sa.CheckConstraint("service_interval_days > 0", name="interval_positive"),)

    @property
    def next_service_due(self) -> date | None:
        if self.last_service_date is None or self.service_interval_days is None:
            return None
        return self.last_service_date + timedelta(days=self.service_interval_days)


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
    start_date: Mapped[date]
    end_date: Mapped[date]
    closed_at: Mapped[datetime | None]  # None: still open, figures can change

    __table_args__ = (
        sa.UniqueConstraint("market", "start_date"),
        sa.CheckConstraint("end_date >= start_date", name="end_after_start"),
    )


class Payout(db.Model):
    id: Mapped[uuid.UUID] = uuid_pk()
    period_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout_period.id"))
    rider_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("rider.id"), index=True)
    gross: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)  # may go negative; see docs/open-questions.md

    deductions: Mapped[list["PayoutDeduction"]] = relationship(cascade="all, delete-orphan")
    period: Mapped[PayoutPeriod] = relationship()
    rider: Mapped[Rider] = relationship()

    __table_args__ = (
        sa.UniqueConstraint("period_id", "rider_id"),
        sa.CheckConstraint("gross >= 0", name="gross_not_negative"),
    )


class PayoutDeduction(db.Model):
    id: Mapped[int] = mapped_column(primary_key=True)
    payout_id: Mapped[uuid.UUID] = mapped_column(sa.ForeignKey("payout.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(80))
    amount: Mapped[Decimal] = mapped_column(Money)

    __table_args__ = (sa.CheckConstraint("amount >= 0", name="amount_not_negative"),)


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


# The documents every market starts with. Operators add others under "Other" on the upload form.
DEFAULT_DOCUMENT_TYPES = {
    "Employment contract": {"password_protected": True},  # nosec B105: a flag, not a password. Downloads as a PDF locked with the birthday
    "Visa": {},
    "Emirates ID": {},  # the Emirates ID card page finds these by this name
    "Medical test": {"rider_uploads": True},
    "Driving licence": {"rider_uploads": True},
}


def ensure_document_types(market: str) -> list[DocumentType]:
    """The market's document types, adding any missing default first (a fresh install has none)."""
    def load():
        return list(db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market).order_by(DocumentType.name)))
    types = load()
    have = {t.name for t in types}
    missing = [name for name in DEFAULT_DOCUMENT_TYPES if name not in have]
    if not missing:
        return types
    # shortcut: two first-time requests at the same instant could clash on the unique name; a reload fixes it
    db.session.add_all(DocumentType(market=market, name=n, **DEFAULT_DOCUMENT_TYPES[n]) for n in missing)
    db.session.commit()
    return load()
