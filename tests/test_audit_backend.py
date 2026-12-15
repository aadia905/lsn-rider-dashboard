"""Backend audit fixes: bounded queries, one-off block penalties, idempotent first-use inserts."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import documents, settings, workflows
from app.models import (Attendance, DailyOrders, Document, DocumentType, Loan, Penalty, Rider, RosterShift, Setting, TrafficFine, User, db,
                        today, utcnow)

from .conftest import login, make_rider, make_user


def _populate(count: int, start: int = 0) -> None:
    """`count` active riders with a login, documents, a loan, a fine, orders, attendance and a shift."""
    visa = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == documents.VISA))
    if visa is None:
        db.session.add_all([DocumentType(market="UAE", name=documents.VISA, required=True),
                            DocumentType(market="UAE", name=documents.EMIRATES_ID, required=True)])
        db.session.commit()
        visa = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == documents.VISA))
    eid = db.session.scalar(sa.select(DocumentType).where(DocumentType.name == documents.EMIRATES_ID))
    now = today()
    for i in range(start, start + count):
        rider = Rider(full_name=f"Bulk Rider {i:03d}", market="UAE", nationality="Testland", status="active",
                      deployment_date=now - timedelta(days=100), mode="cyclist")
        rider.user = User(email=f"bulk{i}@example.com", role="rider", password_hash="x")
        db.session.add(rider)
        db.session.flush()
        db.session.add_all([
            Document(rider=rider, document_type=visa, document_number=f"V{i}", expiry_date=now + timedelta(days=40 + i)),
            Document(rider=rider, document_type=eid, document_number=f"E{i}", expiry_date=now + timedelta(days=400)),
            Loan(rider_id=rider.id, name="Loan", principal=Decimal(1000), instalment=Decimal(100), start_date=now - timedelta(days=30)),
            TrafficFine(market="UAE", fine_number=f"F{i}", plate="P", offence_at=utcnow() - timedelta(days=3), amount=Decimal(50),
                        rider_id=rider.id, status="charged"),
            DailyOrders(rider_id=rider.id, order_date=now - timedelta(days=2), orders=10),
            Attendance(rider_id=rider.id, work_date=now - timedelta(days=1), login_at=time(8, 0)),
            RosterShift(rider_id=rider.id, shift_date=now, start_time=time(8, 0)),
        ])
    db.session.commit()


class Counter:
    def __enter__(self):
        self.n = 0
        sa.event.listen(db.engine, "before_cursor_execute", self._hit)
        return self

    def _hit(self, *args):
        self.n += 1

    def __exit__(self, *exc):
        sa.event.remove(db.engine, "before_cursor_execute", self._hit)


PAGES = ["/operator/dashboard", "/operator/liabilities", "/operator/roster", "/operator/absconding", "/operator/tasks",
         "/operator/riders.csv", "/operator/emirates-id", "/operator/"]


def _counts(client, pages):
    out = {}
    for page in pages:
        with Counter() as c:
            assert client.get(page).status_code == 200, page
        out[page] = c.n
    return out


def test_pages_use_a_bounded_number_of_queries(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    _populate(8)
    small = _counts(client, PAGES)
    _populate(60, start=100)
    big = _counts(client, PAGES)
    # 60 more riders may add a handful of statements (a page of rows), never one per rider
    grew = {p: (small[p], big[p]) for p in PAGES if big[p] > small[p] + 8}
    assert not grew, grew


# --- block / unblock / absconded / contacted / intervention / incident evidence routes -----------------------------

def _ops(client, markets=("UAE",)):
    make_user("op@example.com", role="operator", markets=markets)
    login(client, "op@example.com")


def _forbidden_for_rider(client, rider, method, path):
    make_user("rider@example.com", rider=rider)
    client.post("/logout")
    login(client, "rider@example.com")
    return getattr(client, method)(path).status_code


def test_block_and_unblock_routes(client):
    rider, other = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    settings.put("UAE", "blocking_enabled", "yes")
    settings.put("KSA", "blocking_enabled", "yes")
    db.session.commit()
    _ops(client)
    assert client.post(f"/operator/riders/{rider.id}/block", data={"reason": "Too many fines"}).status_code == 302
    db.session.refresh(rider)
    assert rider.blocked_at and rider.blocked_reason == "Too many fines" and not rider.blocked_by_rule
    assert client.post(f"/operator/riders/{rider.id}/unblock").status_code == 302
    db.session.refresh(rider)
    assert rider.blocked_at is None
    assert client.post(f"/operator/riders/{other.id}/block", data={"reason": "x"}).status_code == 404  # another market
    assert client.post(f"/operator/riders/{other.id}/unblock").status_code == 404


def test_block_refused_where_blocking_is_off(client):
    rider = make_rider()
    _ops(client)
    client.post(f"/operator/riders/{rider.id}/block", data={"reason": "x"})
    db.session.refresh(rider)
    assert rider.blocked_at is None


def test_contacted_and_absconded_routes(client):
    rider, other = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    rider.status = "active"
    db.session.commit()
    _ops(client)
    assert client.post(f"/operator/riders/{rider.id}/contacted").status_code == 302
    db.session.refresh(rider)
    assert rider.last_contact_on == today("UAE")
    assert client.post(f"/operator/riders/{rider.id}/absconded").status_code == 302
    db.session.refresh(rider)
    assert rider.status == "absconded" and rider.blocked_at
    assert client.post(f"/operator/riders/{other.id}/contacted").status_code == 404
    assert client.post(f"/operator/riders/{other.id}/absconded").status_code == 404
    db.session.refresh(other)
    assert other.status != "absconded"


def test_intervention_route(client):
    rider, other = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    _ops(client)
    data = {"flag": "Late to 3 shifts", "action_plan": "Agreed to start on time"}
    assert client.post(f"/operator/riders/{rider.id}/intervention", data=data).status_code == 302
    from app.models import Intervention
    assert db.session.scalar(sa.select(Intervention.flag).where(Intervention.rider_id == rider.id)) == "Late to 3 shifts"
    assert client.post(f"/operator/riders/{other.id}/intervention", data=data).status_code == 404


def test_incident_evidence_route(client):
    from app.files import fake_pdf
    from app.models import Incident
    rider, other = make_rider("Uae Rider"), make_rider("Ksa Rider", market="KSA")
    mine = Incident(rider_id=rider.id, occurred_on=today(), description="Fell", evidence_data=fake_pdf("EVIDENCE"),
                    evidence_type="application/pdf", evidence_name="evidence.pdf")
    theirs = Incident(rider_id=other.id, occurred_on=today(), description="Fell", evidence_data=fake_pdf("EVIDENCE"),
                      evidence_type="application/pdf", evidence_name="evidence.pdf")
    db.session.add_all([mine, theirs])
    db.session.commit()
    _ops(client)
    reply = client.get(f"/operator/incidents/{mine.id}/evidence")
    assert reply.status_code == 200 and reply.mimetype == "application/pdf"
    assert client.get(f"/operator/incidents/{theirs.id}/evidence").status_code == 404


@pytest.mark.parametrize("method,path", [("post", "block"), ("post", "unblock"), ("post", "contacted"), ("post", "absconded"),
                                         ("post", "intervention"), ("get", "intervention")])
def test_rider_cannot_use_the_operator_workflow_routes(client, method, path):
    rider = make_rider()
    assert _forbidden_for_rider(client, rider, method, f"/operator/riders/{rider.id}/{path}") == 403


def test_rider_cannot_read_incident_evidence(client):
    from app.files import fake_pdf
    from app.models import Incident
    rider = make_rider()
    row = Incident(rider_id=rider.id, occurred_on=today(), description="Fell", evidence_data=fake_pdf("E"),
                   evidence_type="application/pdf", evidence_name="evidence.pdf")
    db.session.add(row)
    db.session.commit()
    assert _forbidden_for_rider(client, rider, "get", f"/operator/incidents/{row.id}/evidence") == 403
