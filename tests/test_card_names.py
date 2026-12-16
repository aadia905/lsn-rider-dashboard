"""A rate card is named, and the name is the group: no separate clients to set up first. Every figure is made up."""

from datetime import date

import pytest
import sqlalchemy as sa

from app import payouts
from app.models import AuditEvent, Client, RateCard, db

from .conftest import login, make_user, sample_card
from .test_payouts import rider_on, work

BASE = {"market": "UAE", "mode": "biker", "effective_from": "2026-01-01", "minimum_guarantee": "3500", "mg_min_days": "24"}


@pytest.fixture
def op(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    return client


def test_a_new_name_creates_the_group_and_the_card(op):
    r = op.post("/operator/rate-cards/new", data=BASE | {"name": "  Fake Foods  ", "frequency": "weekly", "billing_rate": "7.50"})
    assert r.status_code == 302
    group = db.session.scalar(sa.select(Client))
    assert (group.name, group.market, group.frequency, str(group.billing_rate)) == ("Fake Foods", "UAE", "weekly", "7.50")
    assert db.session.scalar(sa.select(RateCard)).client_id == group.id


def test_a_name_in_any_case_reuses_the_group_and_the_old_card_ends(op):
    op.post("/operator/rate-cards/new", data=BASE | {"name": "Fake Foods"})
    old = db.session.scalar(sa.select(RateCard))
    assert op.post("/operator/rate-cards/new", data=BASE | {"name": "fake FOODS", "effective_from": "2026-06-01"}).status_code == 302
    assert db.session.scalar(sa.select(sa.func.count(Client.id))) == 1
    db.session.refresh(old)
    assert old.effective_to == date(2026, 5, 31)


def test_a_typed_billing_rate_updates_an_existing_name_and_blank_keeps_it(op):
    op.post("/operator/rate-cards/new", data=BASE | {"name": "Fake Foods", "billing_rate": "7"})
    op.post("/operator/rate-cards/new", data=BASE | {"name": "Fake Foods", "effective_from": "2026-03-01"})
    assert str(db.session.scalar(sa.select(Client)).billing_rate) == "7.00"
    op.post("/operator/rate-cards/new", data=BASE | {"name": "Fake Foods", "effective_from": "2026-04-01", "billing_rate": "8"})
    assert str(db.session.scalar(sa.select(Client)).billing_rate) == "8.00"


def test_paid_cannot_change_once_the_name_has_payout_lines(op):
    card = sample_card()
    work(rider_on(card), date(2026, 11, 1), 15, 5)
    payouts.calculate(payouts.period_for("UAE", date(2026, 11, 1)))
    name = card.client.name
    page = op.post("/operator/rate-cards/new", data=BASE | {"name": name, "effective_from": "2027-02-01", "frequency": "weekly"}).get_data(as_text=True)
    assert "already been paid" in page
    assert db.session.scalar(sa.select(Client)).frequency == "monthly"
    assert db.session.scalar(sa.select(sa.func.count(RateCard.id))) == 1
    page = op.post(f"/operator/rate-cards/{card.id}/name", data={"name": name, "frequency": "weekly"}).get_data(as_text=True)
    assert "already been paid" in page
    assert db.session.scalar(sa.select(Client)).frequency == "monthly"


def test_the_clients_page_is_gone(op):
    assert op.get("/operator/clients").status_code == 404
    assert "/operator/clients" not in op.get("/operator/more").get_data(as_text=True)
    assert "/operator/clients" not in op.get("/operator/rate-cards").get_data(as_text=True)


def test_the_new_card_form_asks_for_a_name_with_suggestions(op):
    sample_card()
    page = op.get("/operator/rate-cards/new").get_data(as_text=True)
    assert 'name="name"' in page and "<datalist" in page and "Client A (fake)" in page
    assert 'name="client"' not in page and "Add a client first" not in page


def test_name_settings_rename_and_billing(op):
    card = sample_card()
    name = card.client.name
    other = Client(market="UAE", name="Other Co")
    db.session.add(other)
    db.session.commit()
    page = op.post(f"/operator/rate-cards/{card.id}/name", data={"name": "other co", "frequency": "monthly"}).get_data(as_text=True)
    assert "already has a rate card named" in page
    assert op.post(f"/operator/rate-cards/{card.id}/name", data={"name": "Renamed Co", "frequency": "monthly", "billing_rate": "6.25"}).status_code == 302
    db.session.refresh(card.client)
    assert card.client.name == "Renamed Co" != name
    assert str(card.client.billing_rate) == "6.25"
    event = db.session.scalar(sa.select(AuditEvent).where(AuditEvent.event == "rate_card_name_changed"))
    assert "Renamed" not in (event.detail or "")
    assert "Renamed Co" in op.get(f"/operator/rate-cards/{card.id}").get_data(as_text=True)


def test_the_rider_form_lists_rate_cards_by_name(op):
    sample_card()
    page = op.get("/operator/riders/new").get_data(as_text=True)
    assert "Client A (fake)" in page and "Rate cards" in page
    assert "add one" not in page


def _paid_then_closed(card):
    work(rider_on(card), date(2026, 11, 1), 15, 5)
    payouts.calculate(period := payouts.period_for("UAE", date(2026, 11, 1)))
    payouts.close(period)


def test_a_name_paid_in_a_closed_cycle_cannot_be_renamed_but_billing_still_edits(op):
    card = sample_card()
    _paid_then_closed(card)
    for new in ("Renamed Co", card.client.name.upper()):  # a case-only change counts
        page = op.post(f"/operator/rate-cards/{card.id}/name", data={"name": new, "frequency": "monthly"}).get_data(as_text=True)
        assert "be renamed" in page
    assert db.session.get(Client, card.client_id).name == "Client A (fake)"
    assert op.post(f"/operator/rate-cards/{card.id}/name", data={"name": "Client A (fake)", "frequency": "monthly", "billing_rate": "9"}).status_code == 302
    assert str(db.session.get(Client, card.client_id).billing_rate) == "9.00"


def test_a_name_clash_at_the_database_is_a_message_not_a_500(op, monkeypatch):
    card = sample_card()
    db.session.add(Client(market="UAE", name="Other Co"))
    db.session.commit()
    from app import operator as o
    # hide the clash from the up-front check so only the unique constraint can catch it
    monkeypatch.setattr(o, "_name_taken", lambda *a, **k: False)
    page = op.post(f"/operator/rate-cards/{card.id}/name", data={"name": "Other Co", "frequency": "monthly"}).get_data(as_text=True)
    assert "already exists" in page and db.session.get(Client, card.client_id).name == "Client A (fake)"


def test_a_race_on_a_new_name_reuses_the_group(op, monkeypatch):
    from app import operator as o
    db.session.add(Client(market="UAE", name="Fake Foods"))
    db.session.commit()
    calls = iter([None])  # the first look-up misses, as if the other request had not committed yet
    real = o._find_client
    monkeypatch.setattr(o, "_find_client", lambda m, n: next(calls, None) or real(m, n))
    assert op.post("/operator/rate-cards/new", data=BASE | {"name": "Fake Foods"}).status_code == 302
    assert db.session.scalar(sa.select(sa.func.count(Client.id))) == 1 and db.session.scalar(sa.select(RateCard)) is not None


def test_names_collapse_inner_whitespace(op):
    op.post("/operator/rate-cards/new", data=BASE | {"name": "Fake   Foods \t Ltd"})
    assert db.session.scalar(sa.select(Client)).name == "Fake Foods Ltd"
