"""Validated CSV uploads: the migration toolkit (riders, vehicles, assignments, opening balances, documents) and the
recurring client data (orders, attendance, fines, rosters). The Imports page and the API both call `run`.

Every importer checks each row on its own and reports the line of every problem; good rows load, bad rows don't.
A rider is named by staff ID (UAE-00001) or login email. Google Sheets: File > Download > CSV, then upload.
"""

import csv
import io
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from . import documents, payouts, plates
from .formulas import figure_name
from .models import (MODES, STATUSES, Asset, Attendance, Client, DailyOrders, DocumentType, Loan, PayoutPeriod, Rider, RiderClient,
                     RiderLocation, RosterShift, TrafficFine, User, VehicleAssignment, db, phone_key, set_clients, today, utcnow)
from .crypto import blind_index
from .nationalities import NATIONALITIES

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_DAILY_ORDERS = 200  # a sanity bound per rider per day; anything above is a typo
IBAN_RE = re.compile(r"^(AE\d{21}|SA\d{22})$")  # format only, like the ID numbers: the check digits aren't verified
PHONE_RE = re.compile(r"^\+?[0-9 ]{7,20}$")
CYCLE_ID_RE = re.compile(r"^[A-Z0-9-]{1,40}$")  # a cycle has no plate: any fleet id

# kind -> (label, required columns, optional columns, example row). The example is fake and shows the format.
KINDS = {
    "riders": ("Riders (onboarding and bulk edits)", ["full_name", "market", "nationality"],
               ["staff_id", "mode", "status", "phone", "date_of_birth", "joined_on", "clients", "manpower_partner", "accommodation",
                "visa_sponsor", "emergency_contact_name", "emergency_contact_phone", "bank_name", "iban"],
               {"full_name": "Test Rider", "market": "UAE", "nationality": "Nepal", "mode": "biker", "status": "onboarding",
                "phone": "+971 50 000 0000", "date_of_birth": "1995-04-03", "joined_on": "2026-12-01", "clients": "Client A (fake)",
                "accommodation": "Camp 1 (fake)", "visa_sponsor": "Sponsor (fake)", "iban": "AE000000000000000000000"}),
    "vehicles": ("Vehicles", ["plate", "market", "type"],
                 ["owner", "status", "odometer_km", "service_interval_days", "service_interval_km", "last_service_date",
                  "last_service_km", "registration_expiry", "insurance_policy", "insurance_expiry"],
                 {"plate": "B12345", "market": "UAE", "type": "bike", "owner": "lsn", "status": "active", "odometer_km": "12000",
                  "service_interval_km": "3000", "last_service_km": "10500", "registration_expiry": "2027-06-30"}),
    "assignments": ("Rider and vehicle history", ["plate", "rider", "start_at"], ["end_at"],
                    {"plate": "B12345", "rider": "UAE-00001", "start_at": "2026-11-01 08:00", "end_at": ""}),
    "liabilities": ("Opening balances (loans owed)", ["rider", "name", "amount", "instalment"], ["start_date", "moratorium_days"],
                    {"rider": "UAE-00001", "name": "Opening balance: DL loan", "amount": "6000", "instalment": "500",
                     "start_date": "2026-12-01", "moratorium_days": "0"}),
    "documents": ("Documents (details only, no scans)", ["rider", "document", "number", "expiry_date"], ["issue_date"],
                  {"rider": "UAE-00001", "document": "Visa", "number": "201/2026/1234567", "issue_date": "2026-01-10",
                   "expiry_date": "2028-01-09"}),
    "orders": ("Orders (client timesheets; the client column is the rate card name)", ["rider", "date", "orders"], ["client", "hours"],
               {"rider": "UAE-00001", "date": "2026-12-01", "client": "Client A (fake)", "orders": "14", "hours": "9.5",
                "km": "42.5"}),
    "attendance": ("Attendance (logins, logouts, idle time)", ["rider", "date", "login"], ["logout", "idle_minutes"],
                   {"rider": "UAE-00001", "date": "2026-12-01", "login": "08:02", "logout": "17:30", "idle_minutes": "25"}),
    "fines": ("Traffic fines", ["fine_number", "plate", "offence_at", "amount"], ["description"],
              {"fine_number": "TEST-F-0001", "plate": "B12345", "offence_at": "2026-12-01 14:20", "amount": "300",
               "description": "Speeding (fake)"}),
    # end is optional (empty = 10 hours after the start); break_minutes is still accepted, and ignored, for older files
    "roster": ("Roster shifts", ["rider", "date", "start"], ["end", "break_minutes"],
               {"rider": "UAE-00001", "date": "2026-12-02", "start": "08:00"}),
    "locations": ("Rider locations (from the riders' app)", ["rider", "at", "latitude", "longitude"], ["accuracy_m"],
                  {"rider": "UAE-00001", "at": "2026-12-01T14:20:05+04:00", "latitude": "25.204800", "longitude": "55.270800",
                   "accuracy_m": "12"}),
}
API_KINDS = ("orders", "attendance", "fines", "roster", "locations")  # what a client system may push through the API
# Aliases kept so files made for the first orders import still load.
ALIASES = {"rider_email": "rider"}


class RowError(ValueError):
    pass


def csv_cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text  # spreadsheet formula injection


def template(kind: str, rows: list[dict] | None = None) -> str:
    _, required, optional, example = KINDS[kind]
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=required + optional + [k for k in example if k not in required + optional], extrasaction="ignore")
    writer.writeheader()
    for row in rows or [example]:
        writer.writerow({k: csv_cell(v) for k, v in row.items()})
    return out.getvalue()


def _read(data: bytes, kind: str):
    if len(data) > MAX_CSV_BYTES:
        raise RowError("The file is over 2 MB.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise RowError("The file isn't a UTF-8 CSV.") from None
    reader = csv.DictReader(io.StringIO(text))
    _, required, optional, _ = KINDS[kind]
    header = [ALIASES.get(h.strip().lower(), h.strip().lower()) for h in (reader.fieldnames or [])]
    missing = [c for c in required if c not in header]
    unknown = [c for c in header if c not in required + optional]
    figures = {}  # orders only: any other number column (km, tips...) is a figure for rate card formulas
    if kind == "orders":
        figures, unknown = {c: figure_name(c) for c in unknown}, []
        # KM and km both land on one column key, so count the headers as written
        names = [figure_name(h) for h in (reader.fieldnames or [])]
        bad = [c for c, n in figures.items() if n is None or n in ("orders", "days", "hours", "share") or names.count(n) > 1]
        if bad:
            raise RowError(f"These columns can't be used as figures (reserved, starts with a digit, or the same name twice): {', '.join(bad)}.")
    if missing or unknown:
        raise RowError(f"The first line must name these columns: {', '.join(required)}"
                       + (f" (and optionally {', '.join(optional)})" if optional else "")
                       + (f". Not known: {', '.join(unknown)}." if unknown else "."))
    for line, raw in enumerate(reader, start=2):
        row = {ALIASES.get(k.strip().lower(), k.strip().lower()): (v or "").strip() for k, v in raw.items() if k}
        if figures:
            row["figures"] = {figures[k]: row.pop(k) for k in figures if k in row}
        yield line, row


def _date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise RowError(f"{label}: use a date like 2026-12-01.") from None


def _near(value: str, label: str, ahead_years: int = 2) -> date:
    """A date within two years of today (more ahead where `ahead_years` says): a year typed wrong is a typo, not data."""
    day = _date(value, label)
    now = date.today()
    low, high = now.replace(year=now.year - 2, day=min(now.day, 28)), now.replace(year=now.year + ahead_years, day=min(now.day, 28))
    if not low <= day <= high:
        raise RowError(f"{label}: {day} is more than {'two years back' if day < low else f'{ahead_years} years ahead'}. Check the year.")
    return day


def _time(value: str, label: str) -> time:
    try:
        return time.fromisoformat(value)
    except ValueError:
        raise RowError(f"{label}: use a time like 08:30.") from None


def _datetime(value: str, label: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise RowError(f"{label}: use a date and time like 2026-12-01 14:20.") from None


def _int(value: str, label: str, low: int, high: int) -> int:
    try:
        number = int(value)
    except ValueError:
        raise RowError(f"{label}: use a whole number.") from None
    if not low <= number <= high:
        raise RowError(f"{label}: {number} looks wrong ({low} to {high}).")
    return number


def _money(value: str, label: str, low: str = "0.01") -> Decimal:
    try:
        amount = payouts.money(Decimal(value))
    except InvalidOperation:
        raise RowError(f"{label}: use an amount like 250.00.") from None
    if not Decimal(low) <= amount <= Decimal("1000000"):
        raise RowError(f"{label}: {amount} looks wrong.")
    return amount


def _choice(value: str, label: str, choices) -> str:
    if value not in choices:
        raise RowError(f"{label}: use one of {', '.join(choices)}.")
    return value


class Context:
    def __init__(self, markets: list[str]):
        self.markets = markets
        self.by_email = {email: rider for email, rider in db.session.execute(
            sa.select(User.email, Rider).join(Rider, User.rider_id == Rider.id).where(Rider.market.in_(markets)))}
        self.touched: set = set()

    def rider(self, value: str) -> Rider:
        rider = (self.by_email.get(value.lower()) if "@" in value
                 else db.session.scalar(sa.select(Rider).where(Rider.staff_id == value.upper(), Rider.market.in_(self.markets))))
        if rider is None:
            raise RowError("no rider in your markets has that staff ID or email.")
        return rider

    def market(self, value: str) -> str:
        if value not in self.markets:
            raise RowError(f"market: use one of your markets ({', '.join(self.markets)}).")
        return value

    def asset(self, plate: str) -> Asset:
        wanted = {p for m in self.markets if (p := plates.parse(m, plate))} | {plate.replace(" ", "").upper()}
        asset = db.session.scalar(sa.select(Asset).where(Asset.identifier.in_(wanted), Asset.market.in_(self.markets)).limit(1))
        if asset is None:
            raise RowError("no vehicle in your markets has that plate.")
        return asset


def _client(rider: Rider, name: str) -> Client:
    links = rider.client_links
    if not name:
        if len(links) != 1:
            raise RowError("name the rate card: this rider is on " + ("no rate card yet." if not links else "more than one."))
        return links[0].client
    link = next((link for link in links if link.client.name.casefold() == name.casefold()), None)
    if link is None:
        raise RowError(f"{rider.staff_id} isn't on a rate card named {name}. Add it on the rider first.")
    return link.client


def _phone_taken(market: str, phone: str, rider: Rider | None) -> bool:
    """Another rider of the market with the same number: phone login couldn't tell them apart."""
    key = blind_index(phone_key(phone))
    query = sa.select(Rider.id).where(Rider.market == market, Rider.phone_index == key)
    if rider is not None and rider.id is not None:
        query = query.where(Rider.id != rider.id)
    with db.session.no_autoflush:
        return db.session.scalar(query.limit(1)) is not None


def _riders(row: dict, ctx: Context) -> None:
    rider = None
    if row.get("staff_id"):
        rider = ctx.rider(row["staff_id"])
    market = ctx.market(row["market"])
    nationality = _choice(row["nationality"], "nationality", NATIONALITIES) if row["nationality"] else None
    if rider is None:
        if not row["full_name"] or not nationality:
            raise RowError("a new rider needs full_name and nationality.")
        rider = Rider(market=market, full_name=row["full_name"][:120], nationality=nationality)
        db.session.add(rider)
    elif rider.market != market:
        raise RowError("a rider can't move market here.")
    if row["full_name"]:
        rider.full_name = row["full_name"][:120]
    if nationality:
        rider.nationality = nationality
    if row.get("mode"):
        rider.mode = _choice(row["mode"], "mode", list(MODES))
    if row.get("status"):
        rider.status = _choice(row["status"], "status", [s for s in STATUSES if s not in ("absconded", "exited")])
    for key in ("phone", "emergency_contact_phone"):
        if row.get(key):
            if not PHONE_RE.match(row[key]):
                raise RowError(f"{key}: use digits, spaces and an optional + at the start.")
            if key == "phone" and _phone_taken(market, row[key], rider):
                raise RowError("phone: another rider in this market already has that number.")
            setattr(rider, key, row[key])
    if row.get("date_of_birth"):
        rider.date_of_birth = _date(row["date_of_birth"], "date_of_birth").isoformat()
    if row.get("joined_on"):
        rider.deployment_date = _date(row["joined_on"], "joined_on")
    for key in ("manpower_partner", "accommodation", "visa_sponsor", "emergency_contact_name", "bank_name"):
        if row.get(key):
            setattr(rider, key, row[key][:120])
    if row.get("iban"):
        iban = row["iban"].replace(" ", "").upper()
        if not IBAN_RE.match(iban):
            raise RowError("iban: use AE followed by 21 digits, or SA followed by 22.")
        rider.iban = iban
    if row.get("clients"):
        wanted = [n.strip() for n in row["clients"].split(";") if n.strip()]
        found = db.session.scalars(sa.select(Client).where(Client.market == market, sa.func.lower(Client.name).in_([n.lower() for n in wanted]))).all()
        if len(found) != len(wanted):
            raise RowError("clients: every rate card name must already have a card in the market (separate several with ;).")
        set_clients(rider, found)


def _vehicles(row: dict, ctx: Context) -> None:
    market = ctx.market(row["market"])
    kind = _choice(row["type"], "type", ["bike", "cycle"])
    plate = plates.parse(market, row["plate"])
    if plate is None and kind == "cycle" and CYCLE_ID_RE.match(row["plate"].replace(" ", "").upper()):
        plate = row["plate"].replace(" ", "").upper()
    if plate is None:
        raise RowError(f"plate: not a {market} plate. {plates.CODE_HINT[market]} Then {plates.NUMBER_HINT[market].lower()}")
    asset = db.session.scalar(sa.select(Asset).where(Asset.identifier == plate))
    if asset is not None and asset.market not in ctx.markets:
        raise RowError("that plate belongs to another market.")
    if asset is None:
        asset = Asset(identifier=plate, market=market)
        db.session.add(asset)
    asset.type = kind
    if row.get("owner"):
        asset.owner = _choice(row["owner"], "owner", ["lsn", "partner", "rider", "unknown"])
    if row.get("status"):
        asset.status = _choice(row["status"], "status", ["active", "in_repair", "off_road", "retired"])
    for key, high in (("odometer_km", 2_000_000), ("service_interval_days", 730), ("service_interval_km", 100_000), ("last_service_km", 2_000_000)):
        if row.get(key):
            setattr(asset, key, _int(row[key], key, 1 if "interval" in key else 0, high))
    for key in ("last_service_date", "registration_expiry", "insurance_expiry"):
        if row.get(key):
            setattr(asset, key, _date(row[key], key))
    if row.get("insurance_policy"):
        asset.insurance_policy = row["insurance_policy"][:60]


def _assignments(row: dict, ctx: Context) -> None:
    asset, rider = ctx.asset(row["plate"]), ctx.rider(row["rider"])
    if rider.market != asset.market:
        raise RowError("the rider and the vehicle are in different markets.")
    start = _datetime(row["start_at"], "start_at")
    end = _datetime(row["end_at"], "end_at") if row.get("end_at") else None
    for label, when in (("start_at", start), ("end_at", end)):
        if when:
            _near(when.date().isoformat(), label)
    if end and end < start:
        raise RowError("end_at is before start_at.")
    clash = db.session.scalar(sa.select(VehicleAssignment.id).where(
        VehicleAssignment.asset_id == asset.id, VehicleAssignment.start_at <= (end or datetime.max),
        sa.or_(VehicleAssignment.end_at.is_(None), VehicleAssignment.end_at >= start)).limit(1))
    if clash:
        raise RowError("overlaps a period someone else had this vehicle.")
    db.session.add(VehicleAssignment(asset_id=asset.id, rider_id=rider.id, start_at=start, end_at=end))
    if end is None:
        asset.rider_id = rider.id


def _liabilities(row: dict, ctx: Context) -> None:
    rider = ctx.rider(row["rider"])
    amount, instalment = _money(row["amount"], "amount"), _money(row["instalment"], "instalment")
    start = _near(row["start_date"], "start_date") if row.get("start_date") else today(rider.market)
    moratorium = _int(row["moratorium_days"], "moratorium_days", 0, 365) if row.get("moratorium_days") else 0
    db.session.add(Loan(rider_id=rider.id, name=row["name"][:80] or "Opening balance", principal=amount, instalment=instalment,
                        start_date=start, moratorium_days=moratorium))


def _documents(row: dict, ctx: Context, by) -> None:
    from .files import store
    rider = ctx.rider(row["rider"])
    doc_type = db.session.scalar(sa.select(DocumentType).where(DocumentType.market == rider.market,
                                                               sa.func.lower(DocumentType.name) == row["document"].lower()))
    if doc_type is None:
        raise RowError(f"document: {rider.market} has no document called {row['document']}.")
    spec = documents.spec_for(rider.market, doc_type.name)
    number = row["number"]
    if not number or len(number) > 40 or (spec.number_re and not spec.number_re.match(number)):
        raise RowError(f"number: write it as {spec.number_hint or 'it is printed, up to 40 characters'}.")
    issued = _date(row["issue_date"], "issue_date") if row.get("issue_date") else None
    expires = _near(row["expiry_date"], "expiry_date", ahead_years=15)  # a passport or visa can run for years
    if issued and expires <= issued:
        raise RowError("expiry_date must be after issue_date.")
    doc = store(rider, doc_type, number, issued, expires, None, None, None, by, commit=False)
    doc.verified_by = by


def hours_value(value: str) -> Decimal | None:
    if not value:
        return None
    try:
        hours = Decimal(value)
    except InvalidOperation:
        raise RowError("hours: use a number like 9.5.") from None
    if not (hours.is_finite() and 0 <= hours <= 24):
        raise RowError("hours: 0 to 24.")
    return hours


def figure_values(raw: dict) -> dict:
    """Extra figures (km, tips...) as name -> decimal string; blanks are dropped."""
    figures = {}
    for name, value in raw.items():
        if value:
            try:
                number = Decimal(value)
            except InvalidOperation:
                number = None
            if number is None or not number.is_finite() or not 0 <= number <= 100000:
                raise RowError(f"{name}: use a number from 0 to 100000.")
            figures[name] = str(number)
    return figures


def _orders(row: dict, ctx: Context) -> None:
    rider = ctx.rider(row["rider"])
    client = _client(rider, row.get("client", ""))
    day = _near(row["date"], "date")
    orders = _int(row["orders"], "orders", 0, MAX_DAILY_ORDERS)
    hours = hours_value(row.get("hours", ""))
    figures = figure_values(row.get("figures", {}))
    period = payouts.period_for(rider.market, day, client.frequency)
    if period.closed_at:
        raise RowError(f"{period.label} is closed, so it can't change.")
    # shortcut: one lookup per row, fine for a month of one market's riders; batch it past ~50k rows
    existing = db.session.scalar(sa.select(DailyOrders).where(DailyOrders.rider_id == rider.id, DailyOrders.order_date == day,
                                                              DailyOrders.client_id == client.id))
    if existing is None:
        existing = DailyOrders(rider_id=rider.id, order_date=day, client_id=client.id)
        db.session.add(existing)
    existing.orders, existing.hours, existing.figures = orders, hours, figures or None
    ctx.touched.add(period.id)


def _attendance(row: dict, ctx: Context) -> None:
    rider = ctx.rider(row["rider"])
    day = _near(row["date"], "date")
    login = _time(row["login"], "login")
    logout = _time(row["logout"], "logout") if row.get("logout") else None
    idle = _int(row["idle_minutes"], "idle_minutes", 0, 24 * 60) if row.get("idle_minutes") else 0
    existing = db.session.scalar(sa.select(Attendance).where(Attendance.rider_id == rider.id, Attendance.work_date == day))
    if existing is None:
        existing = Attendance(rider_id=rider.id, work_date=day)
        db.session.add(existing)
    existing.login_at, existing.logout_at, existing.idle_minutes = login, logout, idle


def _fines(row: dict, ctx: Context) -> None:
    number = row["fine_number"][:40]
    asset = ctx.asset(row["plate"])  # the plate's market is the fine's market, and fine numbers are unique within it
    if db.session.scalar(sa.select(TrafficFine.id).where(TrafficFine.fine_number == number, TrafficFine.market == asset.market)):
        raise RowError("this fine is already loaded.")
    at = _datetime(row["offence_at"], "offence_at")
    _near(at.date().isoformat(), "offence_at")
    holder = db.session.scalar(sa.select(VehicleAssignment).where(
        VehicleAssignment.asset_id == asset.id, VehicleAssignment.start_at <= at,
        sa.or_(VehicleAssignment.end_at.is_(None), VehicleAssignment.end_at >= at)).limit(1))
    db.session.add(TrafficFine(market=asset.market, fine_number=number, plate=asset.identifier, offence_at=at,
                               amount=_money(row["amount"], "amount"), description=(row.get("description") or "")[:200] or None,
                               asset_id=asset.id, rider_id=holder.rider_id if holder else None,
                               status="charged" if holder else "unmatched"))


def _roster(row: dict, ctx: Context) -> None:
    from .workflows import rosterable
    rider = ctx.rider(row["rider"])
    day = _near(row["date"], "date")
    start = _time(row["start"], "start")
    end = _time(row["end"], "end") if row.get("end") else None
    if end == start:
        raise RowError("end can't be the start time; leave it empty for a 10-hour shift.")
    if reason := rosterable(rider, day):
        raise RowError(f"{rider.staff_id} can't be rostered on {day}: {reason}.")
    shift = db.session.scalar(sa.select(RosterShift).where(RosterShift.rider_id == rider.id, RosterShift.shift_date == day))
    if shift is None:
        shift = RosterShift(rider_id=rider.id, shift_date=day)
        db.session.add(shift)
    shift.start_time, shift.end_set = start, end


def _coordinate(value: str, label: str, limit: int) -> Decimal:
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise RowError(f"{label}: use decimal degrees like 25.2048.") from None
    if not -limit <= number <= limit:
        raise RowError(f"{label}: between -{limit} and {limit}.")
    return number.quantize(Decimal("0.000001"))


def _locations(row: dict, ctx: Context) -> None:
    rider = ctx.rider(row["rider"])
    at = _datetime(row["at"], "at")
    if at.tzinfo is None:  # a bare time could be Dubai or UTC: four hours wrong either way, so refuse it
        raise RowError("at: include the zone, like 2026-12-01T14:20:05+04:00 or ...Z.")
    at = at.astimezone(timezone.utc).replace(tzinfo=None)
    if at > utcnow() + timedelta(minutes=5):
        raise RowError("at: in the future.")
    accuracy = _int(row["accuracy_m"], "accuracy_m", 0, 100_000) if row.get("accuracy_m") else None
    db.session.add(RiderLocation(rider_id=rider.id, recorded_at=at, latitude=_coordinate(row["latitude"], "latitude", 90),
                                 longitude=_coordinate(row["longitude"], "longitude", 180), accuracy_m=accuracy))


HANDLERS = {"riders": _riders, "vehicles": _vehicles, "assignments": _assignments, "liabilities": _liabilities,
            "orders": _orders, "attendance": _attendance, "fines": _fines, "roster": _roster, "locations": _locations}


def run(kind: str, data: bytes, markets: list[str], by) -> tuple[int, list[str]]:
    """Load a CSV of `kind`: (rows loaded, problems). Each row is its own savepoint: one bad row never takes others down."""
    ctx, loaded, problems = Context(markets), 0, []
    try:
        rows = list(_read(data, kind))
    except RowError as error:
        return 0, [str(error)]
    for line, row in rows:
        savepoint = db.session.begin_nested()
        try:
            if kind == "documents":
                _documents(row, ctx, by)
            else:
                HANDLERS[kind](row, ctx)
            db.session.flush()
            savepoint.commit()
            loaded += 1
        except RowError as error:
            savepoint.rollback()
            problems.append(f"Line {line}: {error}")
        except sa.exc.IntegrityError:
            savepoint.rollback()
            problems.append(f"Line {line}: clashes with a record that already exists.")
    db.session.commit()
    for period_id in ctx.touched:  # orders changed: the open cycles they fall in are recalculated
        if note := payouts.calculate(db.session.get(PayoutPeriod, period_id)):
            problems.append(note)
    if kind == "fines":
        from .workflows import apply_block_rules
        for market in markets:
            apply_block_rules(market)
    return loaded, problems


def client_template(client: Client) -> str:
    """The orders template for one rate card name, one row per rider on it, dated today."""
    riders = db.session.scalars(sa.select(Rider).join(RiderClient).where(RiderClient.client_id == client.id,
                                                                         Rider.status.in_(("active", "on_hold"))).order_by(Rider.staff_id))
    day = today(client.market).isoformat()
    return template("orders", [{"rider": r.staff_id, "date": day, "client": client.name, "orders": "", "hours": ""} for r in riders]
                    or None)

