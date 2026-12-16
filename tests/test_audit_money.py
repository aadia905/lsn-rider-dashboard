"""Audit round 1, money lane: recoveries and write-offs in the engine, exits keeping earlier pay, cards, leave, fixed
pay from the join date, monthly recurring deductions, sent transfers, the bank file again, margin, rounding, closing,
deleting riders. Every name and number is invented."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app import ledger, payouts, settings
from app.models import (AuditEvent, Client, DailyOrders, LiabilityAdjustment, Leave, Loan, Payout, PayoutPeriod, Penalty, RateCard,
                        RiderDeduction, db, set_clients)

from .conftest import login, make_rider, make_user, numbered, rule

NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)


@pytest.fixture(autouse=True)
def _app_context(app):
    settings.put("UAE", "net_pay_floor", "0")
    db.session.commit()
    yield


def card(client, *rules, mg="0", days=0, effective_from=date(2026, 1, 1), effective_to=None):
    c = RateCard(market=client.market, client=client, mode="biker", effective_from=effective_from, effective_to=effective_to,
                 currency="AED", minimum_guarantee=Decimal(mg), mg_min_days=days,
                 rules=numbered(rules or [rule("per_order", "Orders", rate="10")]))
    db.session.add(c)
    db.session.commit()
    return c


def client_(name="A", frequency="monthly"):
    c = Client(market="UAE", name=name, frequency=frequency)
    db.session.add(c)
    db.session.commit()
    return c


def active(*clients, name="Test Rider"):
    r = make_rider(name)
    r.status, r.mode = "active", "biker"
    set_clients(r, list(clients))
    db.session.commit()
    return r


def work(rider, client, start, days, orders=10):
    db.session.add_all(DailyOrders(rider_id=rider.id, client_id=client.id, order_date=start + timedelta(days=i), orders=orders)
                       for i in range(days))
    db.session.commit()


def slip(rider, period):
    return db.session.scalar(sa.select(Payout).where(Payout.rider_id == rider.id, Payout.period_id == period.id))


def nov():
    return payouts.period_for("UAE", NOV)


def taken(p, prefix):
    return [d.amount for d in p.deductions if d.source.startswith(prefix)]


# --- C1, I7: recoveries and write-offs ------------------------------------------------------------------

def test_an_approved_recovery_stops_payroll_taking_the_debt_and_pays_the_oldest_first():
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 20)  # 2,000
    op1, op2 = make_user("op1@example.com", role="operator"), make_user("op2@example.com", role="operator")
    db.session.add(Loan(rider_id=rider.id, name="L", principal=Decimal(1000), instalment=Decimal(300), start_date=date(2026, 9, 1),
                        moratorium_days=0))
    db.session.add(Penalty(rider_id=rider.id, on_date=date(2026, 11, 5), amount=Decimal(800), reason="Late"))
    db.session.add(LiabilityAdjustment(rider_id=rider.id, kind="recovery", amount=Decimal(1000), note="cash", status="approved",
                                       requested_by=op1.id, approved_by=op2.id))
    db.session.commit()
    assert ledger.outstanding(rider) == Decimal(800)
    assert [b[1].split(":")[0] for b in ledger.balances(rider)] == ["penalty"]  # the older loan is the one paid off
    payouts.calculate(nov())
    p = slip(rider, nov())
    assert taken(p, "loan:") == [] and taken(p, "penalty:") == [Decimal(800)] and p.net == Decimal(1200)


def test_a_write_off_stops_payroll_taking_it():
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 20)
    op1, op2 = make_user("op1@example.com", role="operator"), make_user("op2@example.com", role="operator")
    db.session.add(Loan(rider_id=rider.id, name="L", principal=Decimal(600), instalment=Decimal(300), start_date=date(2026, 9, 1),
                        moratorium_days=0))
    db.session.add(LiabilityAdjustment(rider_id=rider.id, kind="write_off", amount=Decimal(600), note="x", status="approved",
                                       requested_by=op1.id, approved_by=op2.id))
    db.session.commit()
    payouts.calculate(nov())
    assert slip(rider, nov()).net == Decimal(2000)


def test_a_recovery_needs_a_second_operator_and_is_capped_at_what_is_owed(client):
    rider = active(client_())
    db.session.add(Loan(rider_id=rider.id, name="L", principal=Decimal(500), instalment=Decimal(100), start_date=date(2026, 9, 1)))
    db.session.commit()
    make_user("op1@example.com", role="operator")
    make_user("op2@example.com", role="operator")
    login(client, "op1@example.com")
    page = client.post(f"/operator/riders/{rider.id}/adjust", data={"kind": "recovery", "amount": "600", "note": "cash"}).get_data(as_text=True)
    assert "more than the rider owes" in page and db.session.scalar(sa.select(LiabilityAdjustment)) is None
    client.post(f"/operator/riders/{rider.id}/adjust", data={"kind": "recovery", "amount": "500", "note": "cash"})
    row = db.session.scalar(sa.select(LiabilityAdjustment))
    assert row.status == "pending" and ledger.outstanding(rider) == Decimal(500)
    client.post(f"/operator/adjustments/{row.id}/approve")
    assert db.session.scalar(sa.select(LiabilityAdjustment.status)) == "pending"  # not by the one who asked
    client.post("/logout")
    login(client, "op2@example.com")
    client.post(f"/operator/adjustments/{row.id}/approve")
    db.session.refresh(row)
    assert row.status == "approved" and ledger.outstanding(rider) == 0
    assert db.session.scalar(sa.select(AuditEvent.event).where(AuditEvent.event == "recovery_approved"))


# --- C2, backend 1: what a recalculation keeps ---------------------------------------------------------------

def test_an_exited_rider_keeps_an_earlier_open_cycles_pay():
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 26)
    payouts.calculate(nov())
    rider.status = "exited"
    db.session.commit()
    payouts.calculate(nov())
    assert slip(rider, nov()).gross == Decimal(2600)


def test_a_sent_payout_is_not_rebuilt_and_a_rejected_one_keeps_its_state(client):
    a = client_()
    card(a)
    sent, bounced = active(a, name="Sent"), active(a, name="Bounced")
    work(sent, a, NOV, 10)
    work(bounced, a, NOV, 10)
    payouts.calculate(nov())
    s, b = slip(sent, nov()), slip(bounced, nov())
    s.transfer_status, s.transfer_note = "sent", "ref 123"
    b.transfer_status, b.transfer_note = "rejected", "IBAN closed"
    db.session.commit()
    work(sent, a, NOV + timedelta(days=20), 1)  # a late order
    payouts.calculate(nov())
    s, b = slip(sent, nov()), slip(bounced, nov())
    assert (s.transfer_status, s.transfer_note, s.gross) == ("sent", "ref 123", Decimal(1000))  # left as it was paid
    assert (b.transfer_status, b.transfer_note) == ("rejected", "IBAN closed")
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/payouts/{s.id}/override", data={"amount": "1", "reason": "x"})
    db.session.refresh(s)
    assert s.gross == Decimal(1000) and s.override_reason is None


# --- I1, I2: cards ---------------------------------------------------------------------------------------------

def test_a_client_without_a_card_is_named_in_the_note():
    a, b = client_("Alpha"), client_("Beta")
    card(a)
    rider = active(a, b)
    work(rider, a, NOV, 5)
    work(rider, b, NOV, 20)
    note = payouts.calculate(nov())
    assert "Test Rider (Beta)" in note and slip(rider, nov()).gross == Decimal(500)


def test_a_first_card_starting_mid_cycle_covers_that_cycle_and_a_replacement_waits_for_the_next():
    a, b = client_("Alpha"), client_("Beta")
    card(a, rule("per_order", "Orders", rate="10"), effective_to=date(2026, 11, 15))
    card(a, rule("per_order", "Orders", rate="20"), effective_from=date(2026, 11, 16))
    card(b, rule("per_order", "Orders", rate="5"), effective_from=date(2026, 11, 16))
    rider = active(a, b)
    work(rider, a, date(2026, 11, 16), 15)
    work(rider, b, date(2026, 11, 16), 15)
    assert payouts.calculate(nov()) is None
    assert sorted(line.amount for line in slip(rider, nov()).lines) == [Decimal(750), Decimal(1500)]  # Beta at 5, Alpha still at 10


# --- I3, I4: leave and fixed pay --------------------------------------------------------------------------------

def test_paid_leave_counts_toward_one_clients_mg_only():
    a, b = client_("Alpha"), client_("Beta")
    card(a, rule("per_order", "Orders", rate="1"), mg="3200", days=24)
    card(b, rule("per_order", "Orders", rate="1"), mg="3200", days=24)
    rider = active(a, b)
    work(rider, b, NOV, 5)  # Beta is the client worked most
    work(rider, a, NOV + timedelta(days=5), 1)
    db.session.add(Leave(rider_id=rider.id, start_date=date(2026, 11, 1), end_date=date(2026, 11, 25), paid=True, status="approved",
                         reason="x"))
    db.session.commit()
    payouts.calculate(nov())
    lines = {line.client_id: line for line in slip(rider, nov()).lines}
    assert (lines[b.id].days, lines[b.id].amount) == (25, Decimal(3200))  # 5 worked days overlap the leave: counted once
    assert (lines[a.id].days, lines[a.id].amount) == (1, Decimal(10))


def test_fixed_pay_is_cut_for_days_before_the_join_date():
    a = client_()
    card(a, rule("fixed", "Basic", amount="3000"))
    rider = active(a)
    rider.deployment_date = date(2026, 11, 20)
    db.session.commit()
    work(rider, a, date(2026, 11, 20), 5, orders=0)
    payouts.calculate(nov())
    assert slip(rider, nov()).gross == Decimal("1100.00")  # 11 of 30 days


# --- I6: recurring deductions once a month ---------------------------------------------------------------------

def test_a_recurring_deduction_is_taken_once_a_month():
    weekly, monthly = client_("W", "weekly"), client_("M")
    card(weekly)
    card(monthly)
    only_weekly, both = active(weekly, name="Weekly"), active(weekly, monthly, name="Both")
    for r in (only_weekly, both):
        work(r, weekly, date(2026, 11, 2), 28)
        db.session.add(RiderDeduction(rider_id=r.id, name="Room", amount=Decimal(500)))
    work(both, monthly, NOV, 5)
    db.session.commit()
    weeks = [payouts.period_for("UAE", date(2026, 11, 2) + timedelta(weeks=i), "weekly") for i in range(4)]
    for period in [*weeks, nov()]:
        payouts.calculate(period)
    rooms = lambda r: [taken(p, "rd:") for p in (slip(r, period) for period in [*weeks, nov()]) if p]  # noqa: E731
    assert rooms(only_weekly) == [[Decimal(500)], [], [], []]  # the first week starting in November
    assert rooms(both) == [[], [], [], [], [Decimal(500)]]  # the monthly payout


# --- I8: an earlier cycle recalculated ---------------------------------------------------------------------------

def test_recalculating_an_earlier_cycle_does_not_carry_in_a_later_shortfall():
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 10)  # 1,000 a month
    work(rider, a, DEC, 10)
    db.session.add(RiderDeduction(rider_id=rider.id, name="Room", amount=Decimal(1500)))
    db.session.commit()
    payouts.calculate(nov())
    before = [(d.source, d.amount, d.owed) for d in slip(rider, nov()).deductions]
    payouts.calculate(payouts.period_for("UAE", DEC))
    payouts.calculate(nov())
    assert [(d.source, d.amount, d.owed) for d in slip(rider, nov()).deductions] == before


# --- I5, I9, M1, M4, M5: overrides --------------------------------------------------------------------------------

def test_an_override_reason_stays_with_operators_and_the_margin_uses_the_paid_figure(client):
    a = client_()
    a.billing_rate = Decimal(10)
    card(a, rule("per_order", "Orders", rate="5"), mg="100", days=1)
    rider = active(a)
    work(rider, a, NOV, 30)  # 1,500, above the MG
    payouts.calculate(nov())
    make_user("op@example.com", role="operator")
    make_user("rider@example.com", rider=rider)
    login(client, "op@example.com")
    p = slip(rider, nov())
    client.post(f"/operator/payouts/{p.id}/override", data={"amount": "5000", "reason": "SECRET internal note"})
    assert "5,000.00" in client.get(f"/operator/margin?period={p.period_id}").get_data(as_text=True)
    client.post("/logout")
    login(client, "rider@example.com")
    home = client.get("/me/").get_data(as_text=True)
    assert "Set by your operator" in home and "SECRET" not in home
    assert "reached, and you earned more than it" in home and "0 more days" not in home
    payouts.close(nov())
    page = client.get(f"/me/payslips/{p.id}").get_data(as_text=True)
    assert "Set by hand" in page and "SECRET" not in page
    client.post("/logout")
    login(client, "op@example.com")
    assert "SECRET internal note" in client.get(f"/operator/payouts/{p.id}").get_data(as_text=True)


def test_an_override_can_be_zero(client):
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 3)
    payouts.calculate(nov())
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    p = slip(rider, nov())
    client.post(f"/operator/payouts/{p.id}/override", data={"amount": "0", "reason": "Did not work for us"})
    db.session.refresh(p)
    assert (p.gross, p.override_reason) == (Decimal(0), "Did not work for us")


# --- M2, M7: rounding and size -------------------------------------------------------------------------------------

@pytest.mark.parametrize("orders, parts, payable", [(3, ["0.38", "0.37"], "0.75"), (1, ["0.13", "0.12"], "0.25")])
def test_the_line_is_rounded_once_and_the_rules_shown_add_up_to_it(orders, parts, payable):
    c = card(client_(), rule("per_order", "One", rate="0.125"), rule("per_order", "Two", rate="0.125"))
    r = payouts.compute(c, {"orders": Decimal(orders), "days": Decimal(1), "share": Decimal(1), "hours": Decimal(0)})
    assert [amount for _, amount in r.parts] == [Decimal(p) for p in parts] and r.payable == Decimal(payable)


def test_a_line_too_large_for_the_money_columns_is_a_formula_note():
    a = client_()
    card(a, rule("formula", "Huge", formula="orders * 10000000"))
    rider = active(a)
    work(rider, a, NOV, 1)
    note = payouts.calculate(nov())
    assert "Test Rider" in note and "99,999,999.99" in note and slip(rider, nov()) is None


# --- M3: loan wording ------------------------------------------------------------------------------------------------

def test_the_loan_flash_names_the_first_cycle(client):
    rider = active(client_())
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post(f"/operator/riders/{rider.id}/loans/new", follow_redirects=True, data={
        "name": "Licence", "principal": "1000", "instalment": "300", "start_date": "2026-10-31", "moratorium_days": "30"}).get_data(as_text=True)
    assert "pay cycle that includes 30 Nov 2026" in page


# --- M6: the bank file again ------------------------------------------------------------------------------------------

def test_the_sent_rows_can_be_downloaded_again_without_marking_anything(client):
    a = client_()
    card(a)
    rider = active(a)
    rider.iban, rider.bank_name = "AE070331234567890123456", "Bank X (fake)"
    work(rider, a, NOV, 10)
    payouts.calculate(nov())
    payouts.close(nov())
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    first = client.post(f"/operator/pay/{nov().id}/bank.csv").get_data(as_text=True)
    assert "AE070331234567890123456" in first
    assert "Download the sent rows again" in client.get(f"/operator/pay/{nov().id}/bank").get_data(as_text=True)
    assert "AE070331234567890123456" not in client.post(f"/operator/pay/{nov().id}/bank.csv").get_data(as_text=True)
    again = client.post(f"/operator/pay/{nov().id}/bank.csv", data={"again": "1"}).get_data(as_text=True)
    assert again == first and slip(rider, nov()).transfer_status == "sent"
    assert db.session.scalar(sa.select(AuditEvent.event).where(AuditEvent.event == "bank_file_downloaded_again"))


# --- backend 3: deleting a rider --------------------------------------------------------------------------------------

def test_a_rider_with_closed_pay_cannot_be_deleted(client):
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 10)
    payouts.calculate(nov())
    payouts.close(nov())
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    assert "mark them exited" in client.get(f"/operator/riders/{rider.id}/delete").get_data(as_text=True)
    response = client.post(f"/operator/riders/{rider.id}/delete")
    assert response.status_code == 409 and "can't be deleted" in response.get_data(as_text=True)
    assert db.session.get(type(rider), rider.id) and slip(rider, nov())


# --- workflows 1, 2: exits into a closed cycle, closing with stale pay ----------------------------------------------------

def test_an_exit_in_a_closed_cycle_settles_in_the_next_open_one(client):
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 10)
    db.session.add(Loan(rider_id=rider.id, name="L", principal=Decimal(500), instalment=Decimal(100), start_date=date(2026, 9, 1),
                        moratorium_days=0))
    db.session.commit()
    payouts.calculate(nov())
    payouts.close(nov())
    work(rider, a, DEC, 2)  # stray December orders after the exit are not paid
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/exit", data={"exit-exit_date": "2026-11-20"})
    client.post(f"/operator/riders/{rider.id}/exit", data={"checks-checks": ["vehicle", "sim", "uniform", "documents"], "save_checks": "1"})
    client.post(f"/operator/riders/{rider.id}/settle")
    db.session.refresh(rider)
    dec = payouts.period_for("UAE", DEC)
    settlement = slip(rider, dec)
    assert rider.status == "exited" and settlement.final and settlement.locked_at and settlement.gross == 0
    assert [d.owed for d in settlement.deductions] == [Decimal(400)]  # what's left of the loan is listed, nothing to take it from


def test_close_recalculates_first_and_stops_when_pay_changed(client):
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 10)
    payouts.calculate(nov())
    work(rider, a, NOV + timedelta(days=20), 1)  # typed after the last calculation
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    page = client.post(f"/operator/pay/{nov().id}/close", follow_redirects=True).get_data(as_text=True)
    assert "Not closed: pay changed for 1 rider" in page and not nov().closed_at and slip(rider, nov()).gross == Decimal(1100)
    client.post(f"/operator/pay/{nov().id}/close")
    assert nov().closed_at


def test_closing_a_cycle_with_no_pay_asks_first(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    period = nov()
    db.session.commit()
    assert "Nobody has pay in this cycle" in client.get(f"/operator/pay/{period.id}/close").get_data(as_text=True)
    assert "Tick the box" in client.post(f"/operator/pay/{period.id}/close", follow_redirects=True).get_data(as_text=True)
    assert not db.session.get(PayoutPeriod, period.id).closed_at
    client.post(f"/operator/pay/{period.id}/close", data={"empty": "1"})
    assert db.session.get(PayoutPeriod, period.id).closed_at


# --- Review round: exits, absconding, leave by frequency, carry, settlement message, MG top-up line ---------------------

def test_a_stray_order_after_an_exit_is_not_paid_in_a_later_cycle(client):
    a = client_()
    card(a, rule("fixed", "Basic", amount="3000"), rule("per_order", "Orders", rate="10"))
    rider = active(a)
    work(rider, a, DEC, 10)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/exit", data={"exit-exit_date": "2026-12-10"})
    client.post(f"/operator/riders/{rider.id}/exit", data={"checks-checks": ["vehicle", "sim", "uniform", "documents"], "save_checks": "1"})
    client.post(f"/operator/riders/{rider.id}/settle")
    work(rider, a, date(2027, 1, 5), 1)
    jan = payouts.period_for("UAE", date(2027, 1, 1))
    payouts.calculate(jan)
    payouts.calculate(payouts.period_for("UAE", DEC))
    assert slip(rider, jan) is None and slip(rider, payouts.period_for("UAE", DEC)).locked_at


def test_an_exited_rider_is_paid_only_to_the_exit_date_in_a_regular_cycle():
    a = client_()
    card(a, rule("fixed", "Basic", amount="3000"), rule("per_order", "Orders", rate="10"))
    rider = active(a)
    work(rider, a, NOV, 20)
    rider.status, rider.exit_date = "exited", date(2026, 11, 15)
    db.session.commit()
    payouts.calculate(nov())
    assert slip(rider, nov()).gross == Decimal("3000.00")  # 15 days x 10 orders x 10 + 3000 x 15/30 (5,000 uncut)


def test_an_absconded_rider_gets_no_regular_payout():
    a = client_()
    card(a)
    rider = active(a)
    db.session.add(Loan(rider_id=rider.id, name="L", principal=Decimal(2000), instalment=Decimal(100), start_date=date(2026, 9, 1),
                        moratorium_days=0))
    work(rider, a, NOV, 20)
    from app import workflows
    workflows.mark_absconded(rider)
    db.session.commit()
    payouts.calculate(nov())
    assert slip(rider, nov()) is None


def test_paid_leave_goes_to_a_client_of_the_cycles_frequency():
    m, w = client_("M"), client_("W", "weekly")
    card(m, rule("per_order", "Orders", rate="1"), mg="3200", days=24)
    card(w)
    rider = active(m, w)
    work(rider, w, date(2026, 11, 2), 10)  # weekly is worked most, but this is the monthly cycle
    db.session.add(Leave(rider_id=rider.id, start_date=NOV, end_date=date(2026, 11, 25), paid=True, status="approved", reason="x"))
    db.session.commit()
    payouts.calculate(nov())
    line = slip(rider, nov()).lines[0]
    assert (line.days, line.amount) == (25, Decimal(3200))


def test_recalculating_a_cycle_carries_what_was_short_before_it_even_after_later_cycles_took_some():
    a = client_()
    card(a)
    rider = active(a)
    oct_ = payouts.period_for("UAE", date(2026, 10, 1))
    work(rider, a, date(2026, 10, 1), 5)  # 500: the room is 500 short
    work(rider, a, NOV, 13)  # 1,300: carry 500, room 800 (200 short)
    work(rider, a, DEC, 20)  # 2,000: carry 200, room 1,000
    db.session.add(RiderDeduction(rider_id=rider.id, name="Room", amount=Decimal(1000)))
    db.session.commit()
    payouts.calculate(oct_)
    payouts.calculate(nov())
    assert taken(slip(rider, nov()), "carry:") == [Decimal(500)]
    payouts.calculate(payouts.period_for("UAE", DEC))
    assert taken(slip(rider, payouts.period_for("UAE", DEC)), "carry:") == [Decimal(200)]
    payouts.calculate(nov())
    assert taken(slip(rider, nov()), "carry:") == [Decimal(500)]
    payouts.calculate(payouts.period_for("UAE", DEC))  # and nothing is taken twice
    assert taken(slip(rider, payouts.period_for("UAE", DEC)), "carry:") == [Decimal(200)]


def test_a_settlement_with_nothing_to_pay_says_so(client):
    a = client_()
    card(a)
    rider = active(a)
    work(rider, a, NOV, 10)
    payouts.calculate(nov())
    payouts.close(nov())
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post(f"/operator/riders/{rider.id}/exit", data={"exit-exit_date": "2026-11-20"})
    client.post(f"/operator/riders/{rider.id}/exit", data={"checks-checks": ["vehicle", "sim", "uniform", "documents"], "save_checks": "1"})
    page = client.post(f"/operator/riders/{rider.id}/settle", follow_redirects=True).get_data(as_text=True)
    assert "nothing to pay" in page and "next bank file" not in page


@pytest.mark.parametrize("rules, mg, days, label, extra", [
    ([rule("per_order", "Orders", rate="10")], "3200", 1, "Minimum guarantee top-up", "3100.00"),
    ([rule("formula", "Penalty", formula="0 - 50")], "0", 0, "Floored at 0", "50.00"),
])
def test_a_raised_line_shows_the_difference_so_the_amounts_add_up(client, rules, mg, days, label, extra):
    a = client_()
    card(a, *rules, mg=mg, days=days)
    rider = active(a)
    work(rider, a, NOV, 1)
    payouts.calculate(nov())
    line = slip(rider, nov()).lines[0]
    assert line.rule_detail[-1] == {"label": label, "amount": extra}
    assert sum(Decimal(d["amount"]) for d in line.rule_detail) == line.amount
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    assert label in client.get(f"/operator/payouts/{slip(rider, nov()).id}").get_data(as_text=True)
