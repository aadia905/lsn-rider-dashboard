"""CSV imports: client order files, attendance timesheets, and the migration from the Google Sheets (dry run first).

Every import checks each row and reports what it would do; nothing from a file is trusted. Re-uploading a file is safe.
"""

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from . import pay, settings
from .crypto import blind_index
from .models import (MODES, NATIONAL_ID, Client, ClientOrder, DailyActivity, Document, DocumentType, LiabilityItem, Rider, RiderClient, RosterShift, db)

CANCELLED = "CANCELLED"


@dataclass
class Report:
    counts: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def add(self, key: str, n: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + n

    def problem(self, row: int, text: str) -> None:
        self.add("problems")
        if len(self.problems) < 20:
            self.problems.append(f"Row {row}: {text}")


def _rows(data: bytes, needed: tuple[str, ...], report: Report):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        report.problems.append("Save the file as CSV (UTF-8) and try again.")
        return []
    reader = csv.DictReader(io.StringIO(text))
    have = {(f or "").strip().lower() for f in reader.fieldnames or []}
    if not set(needed) <= have:
        report.problems.append(f"The file needs these columns: {', '.join(needed)}.")
        return []
    return [(n, {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}) for n, row in enumerate(reader, start=2)]


def parse_date(text: str) -> date:
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            day = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if 2000 <= day.year <= 2100:
            return day
    raise ValueError(text)


# --- Orders ---------------------------------------------------------------------------------

ORDER_COLUMNS = ("order_id", "order_date", "status", "da_id", "billing_mode")


def import_orders(client: Client, store: str | None, data: bytes) -> Report:
    """An order-level client file (the vendor billing sheet's Order_Data). Billable: completed and RTO-delivered orders with a
    rider. Cancelled and unfilled orders and duplicate rows are left out. Each rider-day's order count is rebuilt from the orders."""
    report = Report()
    riders = {r.platform_id: r for r in db.session.scalars(sa.select(Rider).where(Rider.market == client.market, Rider.platform_id.is_not(None)))}
    seen = set(db.session.scalars(sa.select(ClientOrder.order_ref).where(ClientOrder.client_id == client.id)))
    touched = set()
    for n, row in _rows(data, ORDER_COLUMNS, report):
        report.add("rows")
        status = row["status"].upper()
        if status == CANCELLED:
            report.add("cancelled")
            continue
        if not row["da_id"]:
            report.add("unfilled")
            continue
        if status not in pay.BILLABLE:
            report.problem(n, f"status {row['status'][:20]} is not billable or cancelled.")
            continue
        if row["order_id"] in seen:
            report.add("duplicates")
            continue
        rider = riders.get(row["da_id"])
        mode = row["billing_mode"].lower()
        try:
            day = parse_date(row["order_date"])
        except ValueError:
            report.problem(n, "the order date isn't a date.")
            continue
        if rider is None:
            report.problem(n, f"no rider has platform ID {row['da_id'][:20]}. Add it on the rider's page.")
            continue
        if not mode:  # the vendor sheet pays a blank-mode order as the rider's own mode, and says so
            mode = rider.mode
            report.add("blank mode, paid as the rider's mode")
        if mode not in MODES:
            report.problem(n, "billing_mode must be Biker, Cyclist, Walker or Sedan.")
            continue
        seen.add(row["order_id"])
        db.session.add(ClientOrder(client_id=client.id, order_ref=row["order_id"][:60], order_date=day, status=status,
                                   rider_id=rider.id, mode=mode, store=store))
        touched.add((rider.id, day))
        report.add("billed")
    db.session.flush()
    for rider_id, day in touched:
        activity = _activity(rider_id, client, day, store)
        activity.orders_count = db.session.scalar(sa.select(sa.func.count(ClientOrder.id)).where(
            ClientOrder.client_id == client.id, ClientOrder.rider_id == rider_id, ClientOrder.order_date == day))
    if touched:
        days = [d for _, d in touched]
        pay.mark_stale(client.market, min(days), max(days))
    return report


def _activity(rider_id, client: Client, day: date, store: str | None) -> DailyActivity:
    row = db.session.scalar(sa.select(DailyActivity).where(DailyActivity.rider_id == rider_id, DailyActivity.client_id == client.id,
                                                           DailyActivity.work_date == day))
    if row is None:
        row = DailyActivity(rider_id=rider_id, client_id=client.id, work_date=day, store=store, orders_count=0, login_minutes=0,
                            idle_minutes=0, rostered_minutes=0)
        db.session.add(row)
    return row


# --- Timesheets -----------------------------------------------------------------------------

TIMESHEET_COLUMNS = ("staff_id", "date", "orders", "login_minutes", "idle_minutes", "client_minutes")


def import_timesheet(client: Client, data: bytes) -> Report:
    """The standard template for clients without an integration: one row per rider-day. A day where the client's hours and
    the logins differ by more than the market's threshold is flagged for a person; the rest match by themselves."""
    report = Report()
    gap = int(settings.number(client.market, "recon_gap_minutes"))
    riders = {r.staff_id: r for r in db.session.scalars(sa.select(Rider).where(Rider.market == client.market))}
    days = []
    for n, row in _rows(data, TIMESHEET_COLUMNS, report):
        report.add("rows")
        rider = riders.get(row["staff_id"].upper())
        if rider is None:
            report.problem(n, "no rider with that staff ID.")
            continue
        try:
            day = parse_date(row["date"])
            numbers = [int(row[k]) if row[k] else None for k in ("orders", "login_minutes", "idle_minutes", "client_minutes")]
            if any(v is not None and not 0 <= v <= 100_000 for v in numbers):
                raise ValueError
        except ValueError:
            report.problem(n, "check the date and the numbers (whole numbers, minutes).")
            continue
        orders, login, idle, client_minutes = numbers
        link = next((lk for lk in rider.client_links if lk.client_id == client.id), None)
        activity = _activity(rider.id, client, day, link.store if link else None)
        if orders is not None and not client.orders_automatic:
            activity.orders_count = orders
        activity.login_minutes, activity.idle_minutes, activity.client_minutes = login or 0, idle or 0, client_minutes
        activity.rostered_minutes = sum(s.minutes for s in db.session.scalars(sa.select(RosterShift).where(
            RosterShift.rider_id == rider.id, RosterShift.shift_date == day)))
        if activity.reconciliation not in ("accepted", "disputed"):
            activity.reconciliation = "flagged" if activity.gap_minutes is not None and activity.gap_minutes > gap else "matched"
            report.add(activity.reconciliation)
        days.append(day)
    if days:
        pay.mark_stale(client.market, min(days), max(days))
    return report


# --- Migration from the sheets --------------------------------------------------------------

RIDER_COLUMNS = ("staff_id", "full_name", "nationality", "mode")
DOCS = {"visa": "Visa", "emirates_id": "Emirates ID", "licence": "Driving licence"}  # emirates_id columns hold the Iqama in KSA


def import_riders(market: str, data: bytes, save: bool) -> Report:
    """Riders from the sheet. Keeps legacy staff IDs. A duplicate phone or national ID is held until merged; a document with no
    expiry date is imported without it (so it shows as missing). With save=False nothing is written: a dry run."""
    report = Report()
    clients = {c.name.lower(): c for c in db.session.scalars(sa.select(Client).where(Client.market == market))}
    types = {t.name: t for t in db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market))}
    phones = set(db.session.scalars(sa.select(Rider.phone_index).where(Rider.phone_index.is_not(None))))
    doc_names = DOCS | {"emirates_id": NATIONAL_ID[market]}
    eids = set(db.session.scalars(sa.select(Document.document_number_index).join(DocumentType).where(DocumentType.name == doc_names["emirates_id"])))
    staff = set(db.session.scalars(sa.select(Rider.staff_id).where(Rider.staff_id.is_not(None))))
    for n, row in _rows(data, RIDER_COLUMNS, report):
        report.add("rows")
        sid, name, mode = row["staff_id"].upper()[:24], row["full_name"][:120], (row.get("mode") or "biker").lower()
        if not sid or not name or mode not in MODES:
            report.problem(n, "needs a staff ID, a name and a mode (biker, cyclist, walker or sedan).")
            continue
        phone_key = blind_index(row["phone"]) if row.get("phone") else None
        eid_key = blind_index(row["emirates_id_number"]) if row.get("emirates_id_number") else None
        if sid in staff or (phone_key and phone_key in phones) or (eid_key and eid_key in eids):
            report.add("duplicates")
            report.problem(n, f"{sid}: same staff ID, phone or national ID as a rider already here. Held until merged.")
            continue
        staff.add(sid)
        phones.add(phone_key)
        eids.add(eid_key)
        docs, missing_expiry = [], False
        for key, type_name in doc_names.items():
            number, expiry = row.get(f"{key}_number"), row.get(f"{key}_expiry")
            if not number:
                continue
            try:
                day = parse_date(expiry) if expiry else None
            except ValueError:
                day = None
            if day is None:
                missing_expiry = True
                continue
            docs.append((type_name, number[:40], day))
        report.add("missing_expiry" if missing_expiry else "ready")
        if not save:
            continue
        rider = Rider(staff_id=sid, full_name=name, market=market, nationality=(row.get("nationality") or "Not known")[:60], mode=mode,
                      phone=row.get("phone") or None, platform_id=row.get("platform_id") or None, status="active",
                      iban=(row.get("iban") or "").replace(" ", "") or None)
        if client := clients.get((row.get("client") or "").lower()):
            rider.client_links = [RiderClient(client_id=client.id, store=(row.get("store") or "").upper() or None)]
        db.session.add(rider)
        for type_name, number, expiry in docs:
            if type_name in types:
                # shortcut: the sheets hold no issue dates; two years before expiry stands in until the scan is checked
                db.session.add(Document(rider=rider, document_type=types[type_name], document_number=number,
                                        issue_date=expiry - timedelta(days=730), expiry_date=expiry))
    return report


BALANCE_COLUMNS = ("staff_id", "head", "description", "amount")


def import_balances(market: str, data: bytes, save: bool) -> Report:
    """Opening balances: what each rider owes from the sheets. Each row must name its head (loan, damage, penalty...)."""
    report = Report()
    heads = {h.code: h for h in pay.heads(market) if h.legal_basis != "not_allowed"}
    riders = {r.staff_id: r for r in db.session.scalars(sa.select(Rider).where(Rider.market == market))}
    for n, row in _rows(data, BALANCE_COLUMNS, report):
        report.add("rows")
        rider, head = riders.get(row["staff_id"].upper()), heads.get(row["head"].lower())
        if head is None:
            report.add("no_head")
            report.problem(n, f"pick a head: {', '.join(heads)}.")
            continue
        try:
            amount = Decimal(row["amount"])
            instalment = Decimal(row["monthly_instalment"]) if row.get("monthly_instalment") else None
            if amount <= 0 or (instalment is not None and instalment <= 0):
                raise InvalidOperation
        except InvalidOperation:
            report.problem(n, "the amount must be a positive number.")
            continue
        if rider is None:
            report.problem(n, "no rider with that staff ID (import riders first).")
            continue
        report.add("ready")
        if save:
            db.session.add(LiabilityItem(market=market, rider_id=rider.id, head_code=head.code, description=(row["description"] or head.name)[:140],
                                         original_amount=amount, outstanding=amount, monthly_instalment=instalment, start_date=date.today(),
                                         consent_on_file=(row.get("consent") or "").lower() in ("yes", "y", "true", "1")))
    return report
