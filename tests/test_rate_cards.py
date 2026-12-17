"""Rate cards: the vendor sheet's convention through the whole engine, scope and versions, the form, two-person approval,
and Test on last cycle. Figures are the sheet's rate card (Rate_Card, Fuel_Surcharge); every order and rider here is fake."""

from datetime import date, timedelta
from decimal import Decimal as D

import sqlalchemy as sa

from app import pay, rates
from app.models import (Client, ClientOrder, DailyActivity, FuelPrice, Payout, PayoutPeriod, RateBucket, RateCard, RiderClient, db, today)

from .conftest import login, make_rider, make_user

CYCLIST = [(0, "9.50"), (100, "8.15"), (500, "8.00"), (700, "7.85"), (1000, "7.70")]


def shop(frequency="weekly"):
    c = Client(market="UAE", name="Shop", pay_frequency=frequency, working_days_week=6, working_days_month=26)
    db.session.add(c)
    db.session.flush()
    return c


def card(client, mode="biker", store=None, version=1, start=date(2026, 1, 1), status="active", **kw) -> RateCard:
    c = RateCard(market="UAE", client_id=client.id, name=f"{mode} card", mode=mode, store=store, version=version, effective_from=start,
                 status=status, **{"per_order_rate": D("0"), **kw})
    db.session.add(c)
    db.session.flush()
    return c


def rider_at(client, store="S1", mode="biker", sid="FH-0001"):
    r = make_rider(f"Rider {sid}")
    r.staff_id, r.mode, r.status = sid, mode, "active"
    r.client_links = [RiderClient(client_id=client.id, store=store)]
    db.session.commit()
    return r


def orders(client, rider, day, mode, n, store="S1", prefix="O"):
    for i in range(n):
        db.session.add(ClientOrder(client_id=client.id, order_ref=f"{prefix}-{rider.staff_id}-{day}-{mode}-{i}", order_date=day,
                                   status="COMPLETED", rider_id=rider.id, mode=mode, store=store))
    db.session.flush()


def finance(email):
    user = make_user(email)
    user.team = "finance"
    db.session.commit()
    return user


def test_each_order_is_paid_by_the_mode_that_delivered_it_and_each_mode_is_bucketed_on_its_own(app):
    """The sheet: payment follows the delivered mode; cyclists are bucketed on the store's cyclist orders a day only."""
    c = shop()
    card(c, "biker", per_order_rate=D("10.50"), fuel_percent=D("7"), fuel_baseline=D("2.40"))
    card(c, "cyclist", rate_kind="buckets", buckets=[RateBucket(min_opd=a, rate=D(r)) for a, r in CYCLIST])
    db.session.add(FuelPrice(market="UAE", month=date(2026, 11, 1), price=D("4.04")))
    rider = rider_at(c, mode="biker")
    other = rider_at(c, mode="cyclist", sid="FH-0002")
    monday = date(2026, 11, 2)
    orders(c, rider, monday, "biker", 10)
    orders(c, rider, monday, "cyclist", 4)  # the biker rode a cycle one shift
    for d in range(7):
        orders(c, other, monday + timedelta(days=d), "cyclist", 100)  # 700 + 4 cyclist orders in 7 days: 100.57 a day
    db.session.add(DailyActivity(rider_id=rider.id, client_id=c.id, store="S1", work_date=monday, orders_count=14, login_minutes=400))
    db.session.commit()

    assert pay.store_opd(c.id, "S1", "cyclist", monday, monday + timedelta(days=6)) == D(704) / 7
    earned, flags = pay.client_earnings(rider, c, "S1", monday, monday + timedelta(days=6), monday + timedelta(days=6), 1, 6, D("4.04"))
    lines = {label: amount for _, label, amount in earned.lines}
    assert lines["10 orders × 10.50"] == D("105.00")
    assert lines["Fuel surcharge, 10 × 0.50"] == D("5.00")  # the sheet's November surcharge
    assert lines["As cyclist: 4 orders × 8.15"] == D("32.60")  # bucket 2 on the cyclist average, no fuel on cycles
    assert not flags and earned.total == D("142.60")


def test_orders_in_a_mode_with_no_card_are_flagged_not_paid(app):
    c = shop()
    card(c, "biker", per_order_rate=D("10.00"))
    rider = rider_at(c)
    monday = date(2026, 11, 2)
    orders(c, rider, monday, "walker", 3)
    db.session.commit()
    earned, flags = pay.client_earnings(rider, c, "S1", monday, monday + timedelta(days=6), monday + timedelta(days=6), 1, 6, None)
    assert flags == ["No walker rate set for Shop"] and earned.total == D("0")
    assert (c.id, "S1", "walker") in {(cl.id, s, m) for cl, s, m, _ in rates.missing(["UAE"], monday + timedelta(days=3))}


def test_the_narrowest_card_wins_and_later_versions_take_over_from_their_date(app):
    c = shop()
    v1 = card(c, per_order_rate=D("10.00"))
    v2 = card(c, version=2, start=date(2026, 6, 1), per_order_rate=D("10.50"))
    store = card(c, store="S2", start=date(2026, 3, 1), per_order_rate=D("11.00"))
    card(c, version=3, start=date(2026, 9, 1), status="pending_approval", per_order_rate=D("12.00"))
    assert pay.card_for(c.id, "biker", "S1", date(2026, 5, 31)) is v1
    assert pay.card_for(c.id, "biker", "S1", date(2026, 6, 1)) is v2
    assert pay.card_for(c.id, "biker", "S1", date(2026, 10, 1)) is v2  # an unapproved version never pays
    assert pay.card_for(c.id, "biker", "S2", date(2026, 10, 1)) is store
    assert rates.standing(v1, date(2026, 7, 1)) == ("none", "Superseded")
    assert rates.changes(v1, v2) == [("In force from", "01 Jan 2026", "01 Jun 2026"), ("Flat rate", "10.00", "10.50")]


def test_buckets_and_fuel_read_like_the_vendor_sheet(app):
    c = shop()
    cyc = card(c, "cyclist", rate_kind="buckets", buckets=[RateBucket(min_opd=a, rate=D(r)) for a, r in CYCLIST])
    assert rates.bucket_table(cyc) == [(1, 0, 99, D("9.50")), (2, 100, 499, D("8.15")), (3, 500, 699, D("8.00")),
                                       (4, 700, 999, D("7.85")), (5, 1000, None, D("7.70"))]
    bike = card(c, per_order_rate=D("10.50"), fuel_percent=D("7"), fuel_baseline=D("2.40"))
    db.session.add_all([FuelPrice(market="UAE", month=date(2026, 11, 1), price=D("4.04")),
                        FuelPrice(market="UAE", month=date(2026, 10, 1), price=D("4.28"))])
    nov, oct_ = rates.fuel_rows(bike)
    assert (nov.unrounded, nov.applied, oct_.applied) == (D("0.5023"), D("0.50"), D("0.58"))


def test_the_form_checks_buckets_and_a_card_goes_draft_test_submit_approve(app, client):
    c = shop()
    c.name = "Amazon Test"
    maker, checker = finance("maker@example.com"), finance("checker@example.com")
    db.session.commit()
    base = {"client": str(c.id), "name": "Cyclist", "mode": "cyclist", "effective_from": "2026-12-21", "rate_kind": "buckets"}
    login(client, "maker@example.com")
    midweek = client.post("/operator/pay/rates/new", data={**base, "effective_from": "2026-12-23", "buckets-0-start": "0",
                                                           "buckets-0-rate": "9.50"})
    assert midweek.status_code == 200 and "start on the first day of a cycle, such as Mon 21 Dec 2026" in midweek.get_data(as_text=True)
    bad = client.post("/operator/pay/rates/new", data={**base, "buckets-0-start": "10", "buckets-0-rate": "9.50"})
    assert "The first bucket starts at 0" in bad.get_data(as_text=True)
    bad = client.post("/operator/pay/rates/new", data={**base, "buckets-0-start": "0", "buckets-0-rate": "9.50", "buckets-1-start": "100"})
    assert "needs both its orders a day and its rate" in bad.get_data(as_text=True)
    ok = client.post("/operator/pay/rates/new", data={**base, "buckets-0-start": "0", "buckets-0-rate": "9.50",
                                                      "buckets-1-start": "100", "buckets-1-rate": "8.15"})
    new = db.session.scalar(sa.select(RateCard).where(RateCard.client_id == c.id))
    assert ok.status_code == 302 and new.status == "draft" and [(b.min_opd, b.rate) for b in new.buckets] == [(0, D("9.50")), (100, D("8.15"))]
    page = client.get(f"/operator/pay/rates/{new.id}").get_data(as_text=True)
    assert "Bucket 2" in page and "Test on last week" in page

    client.post(f"/operator/pay/rates/{new.id}/submit")
    client.post(f"/operator/pay/rates/{new.id}/approve")
    db.session.refresh(new)
    assert new.status == "pending_approval"  # the maker can't approve their own card
    assert client.get(f"/operator/pay/rates/{new.id}/edit").status_code == 302  # only drafts can be edited

    run = PayoutPeriod(market="UAE", frequency="weekly", start_date=date(2026, 12, 21), end_date=date(2026, 12, 27), state="calculated")
    db.session.add(run)
    db.session.commit()
    other = app.test_client()
    login(other, "checker@example.com")
    other.post(f"/operator/pay/rates/{new.id}/approve")
    db.session.refresh(new)
    db.session.refresh(run)
    assert new.status == "active" and new.approved_by == checker.id and run.stale  # unpaid runs from its date recalculate

    nxt = client.post(f"/operator/pay/rates/new?from={new.id}", data={**base, "client": str(c.id), "mode": "walker", "store": "S9",
                                                                       "buckets-0-start": "0", "buckets-0-rate": "9.75"})
    v2 = db.session.scalar(sa.select(RateCard).where(RateCard.client_id == c.id, RateCard.version == 2))
    assert nxt.status_code == 302 and (v2.mode, v2.store) == ("cyclist", None)  # a new version keeps its scope


def test_test_on_last_cycle_compares_without_saving(app):
    c = shop()
    live = card(c, per_order_rate=D("10.00"))
    rider = rider_at(c)
    start, end = rates.last_cycle(c, today())
    db.session.add(DailyActivity(rider_id=rider.id, client_id=c.id, store="S1", work_date=start, orders_count=20, login_minutes=400))
    draft = card(c, version=2, start=today(), status="draft", per_order_rate=D("10.50"))
    db.session.commit()
    s, e, rows = rates.test_on_last_cycle(draft, today())
    assert (s, e) == (start, end) and len(rows) == 1
    assert (rows[0].now, rows[0].with_card, rows[0].change) == (D("200.00"), D("210.00"), D("10.00"))
    assert pay.card_for(c.id, "biker", "S1", today()) is live and draft.status == "draft"


def test_a_rider_at_two_stores_is_paid_on_each_stores_card(app):
    """Each store's orders use that store's card and its own orders a day; fixed pay and the guarantee stay on the main store."""
    c = shop()
    card(c, store="S1", per_order_rate=D("10"), fixed_salary=D("600"), mg_amount=D("400"), mg_qualifying_days=1)
    card(c, store="S2", per_order_rate=D("12"), fixed_salary=D("999"))  # S2's fixed pay must not be paid on top
    rider = rider_at(c, store="S1")
    start = date(2026, 12, 7)
    for i, (store, n) in enumerate([("S2", 5), ("S1", 20), ("S1", 18)]):
        db.session.add(DailyActivity(rider_id=rider.id, client_id=c.id, store=store, work_date=start + timedelta(days=i),
                                     orders_count=n, login_minutes=300))
    db.session.commit()
    rows = db.session.scalars(sa.select(DailyActivity).where(DailyActivity.rider_id == rider.id)).all()
    assert pay.main_store(rows, None) == ("S1", ["S2"])
    assert pay.main_store([], rider.client_links[0]) == ("S1", [])

    end = start + timedelta(days=6)
    earned, flags = pay.client_earnings(rider, c, "S1", start, end, end, 3, 6, None)
    labels = {label: amount for _, label, amount in earned.lines}
    assert labels["38 orders × 10.00"] == D("380.00")
    assert labels["At S2: 5 orders × 12.00"] == D("60.00")
    assert labels["Fixed salary, 3 of 6 days"] == D("300.00")  # S1's 600, not S2's 999
    assert "Minimum guarantee top-up to 400.00" not in labels  # 380 + 60 from both stores clears the 400 guarantee
    assert earned.total == D("740.00") and flags == []

    period = pay.period_for("UAE", "weekly", start)
    assert pay.calculate(period) is None
    payout = db.session.scalar(sa.select(Payout).where(Payout.rider_id == rider.id))
    assert payout.gross == D("740.00") and "At S2: 5 orders × 12.00" in [ln.label for ln in payout.lines]

def test_billing_cards_bill_the_client_without_touching_pay_and_show_the_margin(client, app):
    c = shop()
    card(c, per_order_rate=D("10"))
    bill = card(c, per_order_rate=D("13"), side="bill")
    rider = rider_at(c, store="S1")
    monday = date(2026, 11, 2)
    db.session.add(DailyActivity(rider_id=rider.id, client_id=c.id, store="S1", work_date=monday, orders_count=20, login_minutes=400))
    db.session.commit()
    end = monday + timedelta(days=6)
    assert pay.card_for(c.id, "biker", "S1", monday).per_order_rate == D("10")  # payroll never picks a billing card
    assert pay.card_for(c.id, "biker", "S1", monday, "bill") == bill
    [row] = rates.margin(c, monday, end)
    assert (row.store, row.riders, row.orders, row.paid, row.billed, row.margin, row.percent) == \
        ("S1", 1, 20, D("200.00"), D("260.00"), D("60.00"), D("23.1"))
    assert rates.next_version(c.id, "biker", None, "UAE", "bill") == 2 and rates.next_version(c.id, "biker", None, "UAE") == 2

    login(client, finance("money@example.com").email)
    page = client.get("/operator/pay/margin?back=0").get_data(as_text=True)
    assert "Margin · UAE" in page
    assert "Billing card" in client.get("/operator/pay/rates").get_data(as_text=True)
    other = app.test_client()
    make_user("ops@example.com").team = "ops"
    db.session.commit()
    login(other, "ops@example.com")
    assert other.get("/operator/pay/margin").status_code == 403  # Finance only
