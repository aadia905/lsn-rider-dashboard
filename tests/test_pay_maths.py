"""The money functions against the two worked examples we were given: the vendor billing sheet (rate cards) and the
design's deduction calculator and FH-1042 payslip (deductions). Synthetic counts only: no order data from the sheet."""

from decimal import Decimal as D

import pytest

from app.models import DeductionHead, RateBucket, RateCard
from app.pay import DEFAULT_HEADS, Ask, bucket_rate, deduct, fuel_surcharge, money, price_card

NON_MMOT = [(0, D("9.50")), (100, D("8.15")), (500, D("8.00")), (700, D("7.85")), (1000, D("7.70"))]  # cyclist
WALKER = [(0, D("9.00")), (100, D("7.65")), (500, D("7.50")), (700, D("7.35")), (1000, D("7.20"))]


@pytest.fixture(autouse=True)
def _ctx(app):
    yield


def card(**kw) -> RateCard:
    buckets = kw.pop("buckets", None)
    c = RateCard(**{"fixed_salary": D(0), "per_order_rate": D(0), "mg_amount": D(0), "attendance_incentive": D(0), "milestone_bonus": D(0),
                    "milestone_orders": 0, "mg_qualifying_days": 4, "attendance_target_days": 6,
                    "rate_kind": "buckets" if buckets else "flat"} | kw)
    c.buckets = [RateBucket(min_opd=a, rate=r) for a, r in (buckets or [])]
    return c


def test_fuel_surcharge_matches_the_sheet_and_its_october_check():
    assert fuel_surcharge(D("10.50"), D("7"), D("2.40"), D("4.04")) == D("0.50")  # November
    assert fuel_surcharge(D("10.50"), D("7"), D("2.40"), D("4.28")) == D("0.58")  # October
    assert fuel_surcharge(D("10.50"), D("7"), D("2.40"), D("2.40")) == D("0")  # nil at or below the baseline


def test_buckets_pick_the_band_the_average_lands_in():
    assert bucket_rate(NON_MMOT, D(4081) / 30) == D("8.15")  # 136.03 orders a day
    assert bucket_rate(WALKER, D(2027) / 30) == D("9.00")  # 67.57
    assert bucket_rate(NON_MMOT, D(1000)) == D("7.70")
    assert bucket_rate(NON_MMOT, D(99.99)) == D("9.50")


def test_the_vendor_sheet_total_for_november():
    biker = price_card(card(per_order_rate=D("10.50"), fuel_percent=D("7"), fuel_baseline=D("2.40")), 12768, 0, 26,
                       D(12768) / 30, D("4.04"))
    cyclist = price_card(card(buckets=NON_MMOT), 4081, 0, 26, D(4081) / 30, D("4.04"))
    walker = price_card(card(buckets=WALKER), 2027, 0, 26, D(2027) / 30, D("4.04"))
    assert [a for _, _, a in biker.lines] == [D("134064.00"), D("6384.00")]
    assert cyclist.total == D("33260.15") and walker.total == D("18243.00")  # no fuel on cyclist and walker cards
    assert biker.total + cyclist.total + walker.total == D("191951.15")


def test_fixed_pro_rated_mg_top_up_and_incentives():
    c = card(per_order_rate=D("8.50"), fixed_salary=D("400"), mg_amount=D("600"), attendance_incentive=D("50"),
             milestone_orders=100, milestone_bonus=D("75"))
    lines = {k: a for k, _, a in price_card(c, 30, 5, 6, D(0), None).lines}
    assert lines == {"fixed": D("333.33"), "orders": D("255.00"), "mg": D("345.00")}  # 5 of 6 days: no incentive
    full = price_card(c, 120, 6, 6, D(0), None)
    assert [k for k, _, _ in full.lines] == ["fixed", "orders", "incentive", "incentive"]
    assert full.total == D("400") + D("1020") + D("50") + D("75")  # variable pay above the MG: no top-up


def heads():
    return {code: DeductionHead(code=code, name=name, priority=prio, legal_basis=basis, cap_kind=kind, cap_value=D(cap))
            for code, name, prio, basis, kind, cap, *_ in DEFAULT_HEADS}


def test_the_design_calculator_defaults():
    h = heads()
    asks = [Ask(h["penalty"], "Penalty", D(150)), Ask(h["loan"], "Loan", D(500)), Ask(h["damage"], "Damage", D(600))]
    rows = {t.ask.name: (t.taken, t.carried) for t in deduct(D(2000), D(500), D(50), "monthly", asks)}
    assert rows == {"Penalty": (D("100.00"), D("50.00")), "Loan": (D("500.00"), D("0.00")), "Damage": (D("333.33"), D("266.67"))}


def test_never_past_half_the_wage_or_below_the_floor():
    h = heads()
    big = [Ask(h["court"], "Court", D(5000)), Ask(h["loan"], "Loan", D(5000))]
    assert sum(t.taken for t in deduct(D(2000), D(500), D(50), "monthly", big)) == D(1000)  # 50%
    assert sum(t.taken for t in deduct(D(800), D(500), D(50), "monthly", big)) == D(300)  # floor


def test_the_design_payslip_for_fh_1042():
    h = heads()
    asks = [Ask(h["loan"], "Loan instalment 4", money(D(500) * 7 / 31)), Ask(h["damage"], "Damage: mirror", D(180)),
            Ask(h["fine"], "Traffic fine", D(400), held_reason="Held until legal decides")]
    rows = deduct(D("1464.00"), money(D(500) * 7 / 30), D(50), "weekly", asks)
    assert [(t.ask.name, t.taken, t.held) for t in rows] == [
        ("Loan instalment 4", D("112.90"), False), ("Damage: mirror", D("180.00"), False), ("Traffic fine", D(0), True)]
    assert D("1464.00") - sum(t.taken for t in rows) == D("1171.10")


def test_visa_cost_is_never_taken():
    h = heads()
    rows = deduct(D(4000), D(500), D(50), "monthly", [Ask(h["visa"], "Visa cost", D(3000))])
    assert rows[0].taken == 0 and rows[0].held
