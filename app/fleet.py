"""Who had which vehicle when, and the traffic fines that follows from it."""

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import sqlalchemy as sa

from .models import MARKET_TZ, Asset, TrafficFine, VehicleAssignment, db, utcnow


def hand_over(asset: Asset, rider_id) -> None:
    """Move a vehicle to a rider (or the pool), closing the open handover and opening the next: the log is never rewritten."""
    if asset.rider_id == rider_id:
        return
    now = utcnow()
    db.session.execute(sa.update(VehicleAssignment).where(
        VehicleAssignment.asset_id == asset.id, VehicleAssignment.returned_at.is_(None)).values(returned_at=now))
    if rider_id is not None:
        db.session.add(VehicleAssignment(asset_id=asset.id, rider_id=rider_id, assigned_at=now))
    asset.rider_id = rider_id


def to_utc(local: datetime, market: str) -> datetime:
    """Fine files and people give the market's local time; handovers are stored in naive UTC."""
    return local.replace(tzinfo=MARKET_TZ[market]).astimezone(UTC).replace(tzinfo=None)


def to_local(utc: datetime, market: str) -> datetime:
    return utc.replace(tzinfo=UTC).astimezone(MARKET_TZ[market]).replace(tzinfo=None)


def who_had(plate: str, local: datetime, market: str) -> VehicleAssignment | None:
    """The handover covering that minute (local time; a handover in the same minute counts)."""
    at = to_utc(local, market).replace(second=59, microsecond=999999)
    return db.session.scalar(sa.select(VehicleAssignment).join(Asset).where(
        Asset.identifier == plate, VehicleAssignment.assigned_at <= at,
        sa.or_(VehicleAssignment.returned_at.is_(None), VehicleAssignment.returned_at > at)).limit(1))


def match(fine: TrafficFine) -> None:
    held = who_had(fine.plate, fine.fine_at, fine.market)
    if held is None:
        fine.rider_id, fine.status, fine.match_how = None, "unmatched", "No handover covers the fine time"
    else:
        fine.rider_id, fine.status = held.rider_id, "matched"
        fine.match_how = f"Assignment from {to_local(held.assigned_at, fine.market):%d %b %H:%M}"


FINE_COLUMNS = ("fine_number", "plate", "fine_at", "amount")


def import_fines(market: str, data: bytes) -> tuple[dict, list[str]]:
    """The government fines file: fine_number, plate, fine_at (YYYY-MM-DD HH:MM), amount. Re-uploads are safe."""
    counts, problems = {"rows": 0, "matched": 0, "need_person": 0, "duplicates": 0}, []
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not reader.fieldnames or not set(FINE_COLUMNS) <= {f.strip() for f in reader.fieldnames}:
        return counts, [f"The file needs these columns: {', '.join(FINE_COLUMNS)}."]
    for n, row in enumerate(reader, start=2):
        row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
        counts["rows"] += 1
        try:
            at = datetime.strptime(row["fine_at"], "%Y-%m-%d %H:%M")
            amount = Decimal(row["amount"])
            if amount < 0 or not row["fine_number"] or not row["plate"]:
                raise ValueError
        except (ValueError, InvalidOperation):
            problems.append(f"Row {n}: check the fine number, plate, time (YYYY-MM-DD HH:MM) and amount.")
            continue
        if db.session.scalar(sa.select(TrafficFine.id).where(TrafficFine.market == market, TrafficFine.fine_number == row["fine_number"])):
            counts["duplicates"] += 1
            continue
        fine = TrafficFine(market=market, fine_number=row["fine_number"][:60], plate=row["plate"].upper()[:40], fine_at=at, amount=amount)
        match(fine)
        db.session.add(fine)
        db.session.flush()
        counts["matched" if fine.status == "matched" else "need_person"] += 1
    return counts, problems
