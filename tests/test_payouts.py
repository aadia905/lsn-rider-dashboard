"""The payout calculator against the build pack's sample biker card, effective dating, the operator's override,
partner deductions, closing a month, and who sees which ledger. Every rate is the build pack's invented sample."""

import io
from datetime import date, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import ledger, payouts
from app.formulas import FormulaError
from app.models import Client, DailyOrders, Leave, Payout, PayoutPeriod, RateCard, RiderDeduction, db, set_clients, today

from .conftest import login, make_rider, make_user, numbered, rule, sample_card

NOV = date(2026, 11, 1)


@pytest.fixture(autouse=True)
def _app_context(app):
    yield


@pytest.mark.parametrize("orders, days, rate, fuel, mg, payable", [
    (420, 26, "9.00", "189.00", False, "3969.00"),     # build pack: above the MG
    (240, 26, "8.00", "0.00", True, "3200.00"),        # build pack: below, topped up, no fuel on top
    (300, 26, "8.00", "0.00", True, "3200.00"),        # last order of the first band
    (301, 26, "9.00", "0.00", True, "3200.00"),        # first order of the second: the whole month at 9.00, still under
    (450, 26, "9.00", "202.50", False, "4252.50"),     # last order of the second band
    (451, 26, "10.00", "202.95", False, "4712.95"),    # first of the third: all 451 at 10.00
    (240, 23, "8.00", "108.00", False, "2028.00"),     # one day short: no MG
    (342, 26, "9.00", "153.90", False, "3231.90"),     # base 3,078 is under the MG but base + fuel is over it
])
def test_calculator_on_the_sample_biker_card(orders, days, rate, fuel, mg, payable):
    r = payouts.compute(sample_card(), figs(orders, days))
    assert (r.mg_applied, r.payable) == (mg, Decimal(payable))
    if not mg:
        assert dict(r.parts) == {"Orders": payouts.money(orders * Decimal(rate)), "Fuel per order": Decimal(fuel)}


def figs(orders, days, share="1", **more):
    return {"orders": Decimal(orders), "days": Decimal(days), "share": Decimal(share)} | {k: Decimal(v) for k, v in more.items()}


def card(*rules, mg="0", days=24, min_orders=None):
    return RateCard(minimum_guarantee=Decimal(mg), mg_min_days=days, mg_min_orders=min_orders, rules=numbered(rules))


def test_cards_with_one_rule_or_none_and_other_shapes_load():
    assert payouts.compute(card(rule("per_order", "Orders", rate="5.00")), figs(100, 30)).payable == Decimal("500.00")
    assert payouts.compute(card(mg="2000"), figs(50, 24)).payable == Decimal("2000.00")  # no rules: only the MG
    assert payouts.compute(card(mg="2000"), figs(50, 10)).payable == Decimal("0.00")
    slab = card(rule("tiers", "Orders", figure="orders", tiers="100 1\n5", mode="slab"))
    assert payouts.compute(slab, figs(150, 26)).payable == Decimal("350.00")  # 100 x 1 + 50 x 5
    needs_orders = card(rule("per_order", "Orders", rate="8.00"), mg="3200", min_orders=250)
    assert payouts.compute(needs_orders, figs(240, 26)).mg_applied is False  # enough days, too few orders


def test_mg_is_a_floor_against_penalties():
    r = payouts.compute(card(rule("per_order", "Orders", rate="10"), rule("formula", "Penalty", formula="0 - 5000"), mg="3000"),
                        figs(100, 26))
    assert (r.earned, r.payable, r.mg_applied) == (Decimal("-4000.00"), Decimal("3000.00"), True)


def test_after_mg_penalty_cannot_go_below_mg():
    r = payouts.compute(card(rule("fixed", "Fixed", amount="2000"), rule("formula", "Late", formula="-500", after_mg="y"), mg="3000"),
                        figs(0, 26))
    assert (r.payable, r.mg_applied) == (Decimal("3000.00"), True)


def test_mg_applied_when_the_floor_catches_an_after_mg_penalty():
    r = payouts.compute(card(rule("fixed", "Fixed", amount="2000"), rule("formula", "Late", formula="-800", after_mg="y"), mg="1500"),
                        figs(0, 26))
    assert (r.payable, r.mg_applied) == (Decimal("1500.00"), True)  # raised from 1200
    r = payouts.compute(card(rule("fixed", "Fixed", amount="2000"), rule("formula", "Late", formula="-300", after_mg="y"), mg="1500"),
                        figs(0, 26))
    assert (r.payable, r.mg_applied) == (Decimal("1700.00"), False)  # earned more, not needed


def test_incentive_on_top_of_mg():
    r = payouts.compute(card(rule("fixed", "Fixed", amount="2000"), rule("incentive", "Bonus", amount="200", min_days="26"), mg="3000"),
                        figs(0, 26))
    assert (r.payable, r.mg_applied) == (Decimal("3200.00"), True)


def test_not_qualified_floor_is_zero():
    r = payouts.compute(card(rule("formula", "Penalty", formula="-50"), mg="3000"), figs(0, 10))
    assert (r.mg, r.payable, r.mg_applied) == (Decimal(0), Decimal("0.00"), False)


def rider_on(card_, email="rider@example.com", name="Test Rider"):
    rider = make_rider(name)
    rider.status, rider.mode = "active", card_.mode
    set_clients(rider, [card_.client])
    make_user(email, rider=rider)
    db.session.commit()
    return rider


def work(rider, month: date, orders_per_day: int, days: int):
    db.session.add_all(DailyOrders(rider_id=rider.id, client_id=rider.client_links[0].client_id, order_date=month + timedelta(days=i),
                                   orders=orders_per_day) for i in range(days))
    db.session.commit()


def payout_for(rider, month):
    return db.session.scalar(sa.select(Payout).join(PayoutPeriod).where(Payout.rider_id == rider.id, PayoutPeriod.start_date == month))


def test_a_month_is_paid_with_the_card_in_force_on_its_first_day(client):
    old = sample_card()
    rider = rider_on(old)
    work(rider, date(2026, 11, 1), 15, 28)   # 420 orders
    work(rider, date(2026, 12, 1), 15, 28)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    payouts.calculate(nov := payouts.period_for("UAE", date(2026, 11, 1)))
    payouts.close(nov)

    new = {"client": str(old.client_id), "mode": "biker", "minimum_guarantee": "3500", "mg_min_days": "24"}
    page = client.post("/operator/rate-cards/new", data=new | {"effective_from": "2026-11-15"}).get_data(as_text=True)
    assert "already closed and paid" in page  # can't rewrite a paid month
    assert client.post("/operator/rate-cards/new", data=new | {"effective_from": "2026-12-01"}).status_code == 302
    db.session.refresh(old)
    assert old.effective_to == date(2026, 11, 30)
    new_card = db.session.scalar(sa.select(RateCard).where(RateCard.effective_from == date(2026, 12, 1)))
    for r in list(new_card.rules):  # the copied rules go: the new card pays 11.00 an order, no fuel
        client.post(f"/operator/rate-cards/{new_card.id}/rules/{r.id}/delete")
    client.post(f"/operator/rate-cards/{new_card.id}/rules", data={"kind": "per_order", "rate": "11.00", "label": "Orders"})

    payouts.calculate(payouts.period_for("UAE", date(2026, 12, 1)))
    assert payout_for(rider, date(2026, 11, 1)).gross == Decimal("3969.00")      # old card, untouched
    assert payout_for(rider, date(2026, 12, 1)).gross == Decimal("4620.00")      # 420 x 11.00, no fuel on the new card
    client.post(f"/operator/rate-cards/{old.id}/delete")
    assert db.session.get(RateCard, old.id) is not None  # a closed month used it


def test_rate_card_form_rules(client):
    db.session.add(Client(market="UAE", name="Client A (fake)"))
    db.session.commit()
    client_id = str(db.session.scalar(sa.select(Client.id)))
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    base = {"client": client_id, "mode": "cyclist", "effective_from": "2026-01-01", "minimum_guarantee": "0", "mg_min_days": "24"}
    page = client.post("/operator/rate-cards/new", data=base | {"minimum_guarantee": ""}).get_data(as_text=True)
    assert "Enter the MG, or 0." in page
    page = client.post("/operator/rate-cards/new", data=base | {"mg_min_days": ""}).get_data(as_text=True)
    assert "Enter the days." in page
    page = client.post("/operator/rate-cards/new", data=base | {"mg_min_days": "32"}).get_data(as_text=True)
    assert "Use 1 to 31." in page
    assert db.session.scalar(sa.select(RateCard)) is None
    assert client.post("/operator/rate-cards/new", data=base | {"mg_min_orders": "250"}).status_code == 302
    saved = db.session.scalar(sa.select(RateCard))
    assert (saved.currency, saved.minimum_guarantee, saved.mg_min_days, saved.mg_min_orders, saved.rules) == ("AED", Decimal("0"), 24, 250, [])
    page = client.post(f"/operator/rate-cards/{saved.id}/mg", data={"minimum_guarantee": "-1", "mg_min_days": "32"}).get_data(as_text=True)
    assert "Use 1 to 31." in page and "Number must be between 0 and 1000000." in page


def test_orders_override_deductions_close_and_only_then_the_rider_sees_it(client):
    card_ = sample_card()
    rider = rider_on(card_)
    other = rider_on(card_, "other@example.com", "Other Rider")
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    visa = next(h for h in ledger.heads("UAE") if h.name == "Visa recovery")
    db.session.commit()
    client.post(f"/operator/riders/{rider.id}/edit", data={
        "full_name": rider.full_name, "market": "UAE", "nationality": rider.nationality, "status": "active", "mode": "biker",
        "clients": str(card_.client_id), "deductions-0-head": str(visa.id), "deductions-0-amount": "510"})
    db.session.refresh(rider)
    assert [(d.name, d.amount, d.head_id) for d in rider.deductions] == [("Visa recovery", Decimal("510.00"), visa.id)]

    month = today().replace(day=1)
    lines = ["rider_email,date,orders"] + [f"rider@example.com,{month + timedelta(days=i)},10" for i in range(24)]
    lines += [f"rider@example.com,{month + timedelta(days=24)},0", f"other@example.com,{month},999", "nobody@example.com,2026-01-01,5"]
    page = client.post("/operator/pay", data={"file": (io.BytesIO("\n".join(lines).encode()), "orders.csv")},
                       content_type="multipart/form-data").get_data(as_text=True)
    assert "25 rows in" in page and "looks wrong" in page and "no rider in your markets" in page
    mine = payout_for(rider, month)
    assert (mine.orders, mine.attendance_days, mine.mg_applied, mine.gross, mine.net) == (240, 25, True, Decimal("3200.00"), Decimal("2690.00"))

    assert "Say why" in client.post(f"/operator/payouts/{mine.id}/override", data={"amount": "3300"}).get_data(as_text=True)
    client.post(f"/operator/payouts/{mine.id}/override", data={"amount": "3300", "reason": "Missed orders from a client outage"})
    client.post(f"/operator/pay/{mine.period_id}/recalculate")
    mine = payout_for(rider, month)
    assert (mine.gross, mine.calculated, mine.net, mine.override_reason) == (Decimal("3300.00"), Decimal("3200.00"), Decimal("2790.00"),
                                                                             "Missed orders from a client outage")
    assert "By hand" in client.get(f"/operator/pay/{mine.period_id}").get_data(as_text=True)

    client.post("/logout")
    login(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "No payslips yet" in home and "Estimate" in home  # open month: a live estimate, no payslip
    assert client.get(f"/me/payslips/{mine.id}").status_code == 404

    client.post("/logout")
    login(client, "op@example.com")
    client.post(f"/operator/pay/{mine.period_id}/close")
    mine = payout_for(rider, month)  # closing recalculates first, so the row is rebuilt (same figures)
    assert mine.period.closed_at and client.post(f"/operator/payouts/{mine.id}/override", data={"amount": "1", "reason": "x"}).status_code == 302
    db.session.add(RiderDeduction(rider_id=rider.id, name="Late change", amount=Decimal("99")))
    db.session.commit()
    payouts.calculate(payout_for(rider, month).period)  # refused: closed
    assert payout_for(rider, month).net == Decimal("2790.00")

    client.post("/logout")
    login(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "AED 3,300.00" in home and "AED 2,790.00" in home
    slip = client.get(f"/me/payslips/{mine.id}").get_data(as_text=True)
    assert "Visa recovery" in slip and "AED 2,790.00" in slip and "Audit trail" not in slip
    assert "Missed orders" not in home  # the reason is for operators
    assert other.full_name not in home
    assert client.get(f"/me/payslips/{payout_for(other, month).id}").status_code == 404  # someone else's


def test_riders_without_a_card_are_named_not_guessed():
    rider = make_rider()
    rider.status = "active"
    db.session.commit()
    note = payouts.calculate(payouts.period_for("UAE", date(2026, 11, 1)))
    assert "No rate card in force" in note and "Test Rider (no client linked)" in note and payout_for(rider, date(2026, 11, 1)) is None


def test_pay_pages_are_scoped_to_the_operators_markets(client):
    ksa_period = PayoutPeriod(market="KSA", start_date=date(2026, 11, 1), end_date=date(2026, 11, 30))
    db.session.add(ksa_period)
    db.session.commit()
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/pay/{ksa_period.id}").status_code == 404
    assert client.post(f"/operator/pay/{ksa_period.id}/close").status_code == 404
    assert "November 2026" not in client.get("/operator/pay").get_data(as_text=True)
    ksa_card = sample_card(market="KSA", client_name="Client C (fake)")
    assert "Client C" not in client.get("/operator/rate-cards").get_data(as_text=True)
    assert client.post(f"/operator/rate-cards/{ksa_card.id}/delete").status_code == 404


def saved_card(*rules, mg="0", days=0):
    card_ = RateCard(market="UAE", client=Client(market="UAE", name="Client B (fake)"), mode="biker", effective_from=date(2026, 1, 1),
                     currency="AED", minimum_guarantee=Decimal(mg), mg_min_days=days, rules=numbered(rules))
    db.session.add(card_)
    db.session.commit()
    return card_


def test_share_cuts_fixed_for_unpaid_leave():
    rider = rider_on(saved_card(rule("fixed", "Fixed salary", amount="3000")))
    db.session.add(Leave(rider_id=rider.id, start_date=date(2026, 11, 21), end_date=date(2026, 11, 23), status="approved", paid=False))
    db.session.commit()
    payouts.calculate(payouts.period_for("UAE", NOV))
    assert payout_for(rider, NOV).gross == Decimal("2700.00")  # 3 unpaid days of 30


def test_extra_figures_reach_formulas():
    rider = rider_on(saved_card(rule("per_km", "Distance", rate="1.00")))
    db.session.add_all([DailyOrders(rider_id=rider.id, client_id=rider.client_links[0].client_id, order_date=NOV + timedelta(days=i),
                                    orders=5, figures=f) for i, f in enumerate([{"km": "40.5"}, {"km": "10"}])])
    db.session.commit()
    payouts.calculate(payouts.period_for("UAE", NOV))
    assert payout_for(rider, NOV).lines[0].amount == Decimal("50.50")


def test_formula_error_reports_and_writes_nothing():
    card_ = saved_card(rule("per_order", "Orders", rate="10"))
    rider = rider_on(card_)
    work(rider, NOV, 10, 3)
    assert payouts.calculate(payouts.period_for("UAE", NOV)) is None
    assert payout_for(rider, NOV).gross == Decimal("300.00")
    card_.rules.append(rule("formula", "Orders per hour", formula="orders / hours"))
    card_.rules[-1].position = 1
    db.session.commit()
    note = payouts.calculate(payouts.period_for("UAE", NOV))  # no hours were reported: hours is 0
    assert note == "Test Rider: Client B (fake), Motorcyclist card from 01 Jan 2026, Orders per hour: This formula tried to divide by zero."
    assert payout_for(rider, NOV).gross == Decimal("300.00")  # the earlier run survives


def test_rule_detail_snapshot():
    rider = rider_on(sample_card())
    work(rider, NOV, 10, 3)  # 30 orders, too few days for the MG
    payouts.calculate(payouts.period_for("UAE", NOV))
    line = payout_for(rider, NOV).lines[0]
    assert line.rule_detail == [{"label": "Orders", "amount": "240.00"}, {"label": "Fuel per order", "amount": "13.50"}]
    assert line.amount == Decimal("253.50")


def test_formula_error_stops_the_settlement_and_locks_nothing():
    card_ = saved_card(rule("per_order", "Orders", rate="10"))
    rider = rider_on(card_)
    work(rider, NOV, 10, 3)
    rider.exit_date = date(2026, 11, 20)
    db.session.commit()
    payouts.calculate(payouts.period_for("UAE", NOV), [rider.id], final=True)  # an earlier final payout, not locked yet
    assert payout_for(rider, NOV).final
    card_.rules.append(rule("formula", "Orders per hour", formula="orders / hours"))
    card_.rules[-1].position = 1
    db.session.commit()
    with pytest.raises(FormulaError, match="Test Rider: Client B \\(fake\\), Motorcyclist card from 01 Jan 2026, Orders per hour: This formula tried to divide by zero."):
        payouts.final_settlement(rider)
    assert payout_for(rider, NOV).locked_at is None  # the stale figures are not taken as the settlement
