"""The rate card pages: a new card, its rules from presets or a formula, the MG, Try it, and a successor card. Every figure is made up."""

from datetime import date
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import payouts
from app.models import AuditEvent, Client, RateCard, RateRule, db

from .conftest import login, make_user, sample_card
from .test_payouts import payout_for, rider_on, work

NOV = date(2026, 11, 1)


@pytest.fixture
def op(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    return client


def new_card(op, mode="biker", **more):
    if not db.session.scalar(sa.select(Client.id).where(Client.name == "Client A (fake)")):
        db.session.add(Client(market="UAE", name="Client A (fake)"))
        db.session.commit()
    client_id = db.session.scalar(sa.select(Client.id).where(Client.name == "Client A (fake)"))
    data = {"name": "Client A (fake)", "market": "UAE", "mode": mode, "effective_from": "2026-01-01", "minimum_guarantee": "3500", "mg_min_days": "24"}
    r = op.post("/operator/rate-cards/new", data=data | more)
    assert r.status_code == 302, r.get_data(as_text=True)
    card = db.session.scalar(sa.select(RateCard).order_by(RateCard.effective_from.desc()).limit(1))
    assert r.headers["Location"].endswith(f"/operator/rate-cards/{card.id}")
    return card


def add(op, card, **data):
    return op.post(f"/operator/rate-cards/{card.id}/rules", data=data)


def test_new_card_then_add_every_preset_and_try_it(op):
    card = new_card(op)
    presets = [
        {"kind": "per_order", "rate": "2"},                                                       # 400 x 2 = 800.00
        {"kind": "tiers", "figure": "orders", "tiers": "300 1\n2", "mode": "slab"},              # 300 x 1 + 100 x 2 = 500.00
        {"kind": "per_km", "rate": "0.5", "after": "100"},                                       # 800 x 0.5 = 400.00
        {"kind": "fixed", "amount": "1000", "label": "Fixed salary"},                            # 1,000 x 1 = 1,000.00
        {"kind": "fuel_per_order", "amount": "0.25"},                                            # 400 x 0.25 = 100.00
        {"kind": "fuel_stipend", "amount": "150", "per": "cycle"},                               # 150.00
        {"kind": "incentive", "amount": "200", "min_orders": "350", "label": "Bonus"},           # 200.00, on top of the MG
        {"kind": "formula", "formula": "if(days >= 26, 50, 0)", "label": "Full month"},          # 50.00
    ]
    for p in presets:
        assert add(op, card, **p).status_code == 302
    db.session.refresh(card)
    assert [r.kind for r in card.rules] == [p["kind"] for p in presets]
    assert card.rules[0].label == "AED 2.00 per order"  # an empty label is the describe line
    assert card.rules[6].after_mg and not card.rules[7].after_mg

    page = op.get(f"/operator/rate-cards/{card.id}").get_data(as_text=True)
    assert "AED 0.50 per km after 100 km" in page and "max(0, km - 100) * 0.5" in page  # describe line and formula

    page = op.post(f"/operator/rate-cards/{card.id}/try", data={"figures": "orders=400, days=26, km=900, share=1"}).get_data(as_text=True)
    for amount in ("AED 800.00", "AED 500.00", "AED 400.00", "AED 1,000.00", "AED 100.00", "AED 150.00", "AED 200.00", "AED 50.00"):
        assert amount in page
    assert "AED 3,000.00" in page  # earned towards the MG
    assert "AED 3,500.00" in page  # the MG applies
    assert "AED 3,700.00" in page  # MG + the bonus on top

    page = op.post(f"/operator/rate-cards/{card.id}/try", data={"figures": "orders=x"}).get_data(as_text=True)
    assert "must be a number" in page
    page = op.post(f"/operator/rate-cards/{card.id}/try", data={"figures": "if=3"}).get_data(as_text=True)
    assert "not a figure name" in page
    add(op, card, kind="formula", formula="orders / hours", label="Per hour")
    page = op.post(f"/operator/rate-cards/{card.id}/try", data={"figures": "orders=400"}).get_data(as_text=True)
    assert "Per hour: This formula tried to divide by zero." in page


def test_recalculate_audits_only_when_it_worked(op):
    card = new_card(op)
    add(op, card, kind="formula", formula="orders / hours", label="Per hour")
    rider = rider_on(card)
    work(rider, NOV, 10, 3)
    period = payouts.period_for("UAE", NOV)
    page = op.post(f"/operator/pay/{period.id}/recalculate", follow_redirects=True).get_data(as_text=True)
    assert "divide by zero" in page
    assert db.session.scalar(sa.select(AuditEvent).where(AuditEvent.event == "payouts_recalculated")) is None


def test_cyclist_card_refuses_fuel_stipend(op):
    card = new_card(op, mode="cyclist")
    r = add(op, card, kind="fuel_stipend", amount="150", per="cycle")
    assert r.status_code == 200 and "Only motorcyclists get a fuel stipend." in r.get_data(as_text=True)
    assert db.session.scalar(sa.select(sa.func.count(RateRule.id))) == 0


def test_bad_formula_shows_error_and_saves_nothing(op):
    card = new_card(op)
    r = add(op, card, kind="formula", formula="2 ** 9")
    assert r.status_code == 200 and "not allowed" in r.get_data(as_text=True)
    r = add(op, card, kind="tiers", figure="orders", tiers="300 1\n200 2\n3", mode="slab")
    assert "higher than the line before" in r.get_data(as_text=True)
    assert db.session.scalar(sa.select(sa.func.count(RateRule.id))) == 0


def test_rules_move_and_delete(op):
    card = new_card(op)
    for rate in ("1", "2", "3"):
        add(op, card, kind="per_order", rate=rate, label=f"R{rate}")
    ids = {r.label: r.id for r in card.rules}
    page = op.get(f"/operator/rate-cards/{card.id}").get_data(as_text=True)
    assert page.count(">Move up<") == 2 and page.count(">Move down<") == 2  # not up from the first, nor down from the last

    def order():
        db.session.expire_all()
        return [(r.label, r.position) for r in db.session.get(RateCard, card.id).rules]

    op.post(f"/operator/rate-cards/{card.id}/rules/{ids['R3']}/move", data={"direction": "up"})
    assert order() == [("R1", 0), ("R3", 1), ("R2", 2)]
    op.post(f"/operator/rate-cards/{card.id}/rules/{ids['R1']}/move", data={"direction": "up"})  # already first
    op.post(f"/operator/rate-cards/{card.id}/rules/{ids['R1']}/move", data={"direction": "down"})
    assert order() == [("R3", 0), ("R1", 1), ("R2", 2)]
    op.post(f"/operator/rate-cards/{card.id}/rules/{ids['R3']}/delete")
    assert order() == [("R1", 0), ("R2", 1)]


def test_successor_copies_rules_and_closed_cycle_is_unchanged(op):
    a = sample_card()
    rider = rider_on(a)
    work(rider, NOV, 15, 28)  # 420 orders
    payouts.calculate(nov := payouts.period_for("UAE", NOV))
    payouts.close(nov)
    paid = payout_for(rider, NOV)
    before = (paid.gross, [dict(d) for d in paid.lines[0].rule_detail])

    r = op.post("/operator/rate-cards/new", data={"name": a.client.name, "market": "UAE", "mode": "biker", "effective_from": "2026-12-01",
                                                  "minimum_guarantee": "3200", "mg_min_days": "24"})
    assert r.status_code == 302
    b = db.session.scalar(sa.select(RateCard).where(RateCard.effective_from == date(2026, 12, 1)))
    assert [(x.kind, x.label, x.params, x.formula, x.after_mg, x.position) for x in b.rules] == \
           [(x.kind, x.label, x.params, x.formula, x.after_mg, x.position) for x in a.rules]
    assert {x.id for x in b.rules}.isdisjoint({x.id for x in a.rules})
    op.post(f"/operator/rate-cards/{b.id}/rules/{b.rules[0].id}/delete")
    add(op, b, kind="per_order", rate="20")

    db.session.expire_all()
    paid = payout_for(rider, NOV)
    assert (paid.gross, paid.lines[0].rule_detail) == before
    assert len(db.session.get(RateCard, a.id).rules) == 2

    page = op.get(f"/operator/rate-cards/{a.id}").get_data(as_text=True)
    assert "read-only" in page and "Add a rule" not in page and "/rules" not in page and "/mg" not in page
    r = add(op, a, kind="per_order", rate="20")
    assert r.status_code == 302 and len(db.session.get(RateCard, a.id).rules) == 2
    r = op.post(f"/operator/rate-cards/{a.id}/mg", data={"minimum_guarantee": "1", "mg_min_days": "1"})
    assert r.status_code == 302 and db.session.get(RateCard, a.id).minimum_guarantee == Decimal("3200")


def test_card_pages_are_market_scoped(op):
    ksa = sample_card(market="KSA")
    rule_id = ksa.rules[0].id
    base = f"/operator/rate-cards/{ksa.id}"
    assert op.get(base).status_code == 404
    for url, data in [("/rules", {"kind": "per_order", "rate": "1"}), (f"/rules/{rule_id}/move", {"direction": "up"}),
                      (f"/rules/{rule_id}/delete", {}), ("/mg", {"minimum_guarantee": "1", "mg_min_days": "1"}),
                      ("/try", {"figures": "orders=1"})]:
        assert op.post(base + url, data=data).status_code == 404, url
    assert len(db.session.get(RateCard, ksa.id).rules) == 2


def test_changes_are_audited(op):
    card = new_card(op)
    add(op, card, kind="per_order", rate="1")
    add(op, card, kind="per_order", rate="2")
    first = card.rules[0].id
    op.post(f"/operator/rate-cards/{card.id}/rules/{first}/move", data={"direction": "down"})
    op.post(f"/operator/rate-cards/{card.id}/rules/{first}/delete")
    op.post(f"/operator/rate-cards/{card.id}/mg", data={"minimum_guarantee": "3000", "mg_min_days": "20", "mg_min_orders": "100"})
    db.session.refresh(card)
    assert (card.minimum_guarantee, card.mg_min_days, card.mg_min_orders) == (Decimal("3000"), 20, 100)
    events = db.session.execute(sa.select(AuditEvent.event, AuditEvent.detail).where(AuditEvent.event.like("rate_%"))
                                .order_by(AuditEvent.id)).all()
    assert [e for e, _ in events] == ["rate_card_created", "rate_rule_added", "rate_rule_added", "rate_rule_moved", "rate_rule_deleted",
                                      "rate_card_mg_changed"]
    assert all(d == f"card={card.id}" for _, d in events)


def test_list_links_each_card_with_its_rule_count(op):
    card = sample_card()
    page = op.get("/operator/rate-cards").get_data(as_text=True)
    assert f"/operator/rate-cards/{card.id}" in page and "2 rules" in page


def test_exit_with_a_formula_error_shows_it_and_does_not_exit(op):
    card = sample_card()
    card.rules.append(RateRule(position=2, kind="formula", label="Per hour", params={"formula": "orders / hours"}, formula="orders / hours",
                               after_mg=False))
    rider = rider_on(card)
    work(rider, NOV, 10, 3)
    rider.exit_date, rider.exit_checks = date(2026, 11, 20), "vehicle,sim,uniform,documents"
    db.session.commit()
    page = op.post(f"/operator/riders/{rider.id}/settle", follow_redirects=True).get_data(as_text=True)
    assert "Per hour: This formula tried to divide by zero." in page
    assert "no rate card" not in page
    db.session.refresh(rider)
    assert rider.status != "exited"
