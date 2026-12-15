from decimal import Decimal as D

import pytest

from app.formulas import FormulaError, evaluate
from app.ratecards import KINDS, build, describe, parse_tiers


def run(kind, params, **figs):
    return evaluate(build(kind, params)[0], {k: D(str(v)) for k, v in figs.items()})


def test_kinds():
    assert "fuel_stipend" in KINDS and len(KINDS) == 8


def test_per_order():
    assert run("per_order", {"rate": "5"}, orders=412) == 2060


def test_per_km():
    p = {"rate": "0.5", "after": "100"}
    assert run("per_km", p, km=980) == 440
    assert run("per_km", p, km=50) == 0
    assert run("per_km", {"rate": "2", "after": "0"}, km=3) == 6


def test_tiers():
    t = {"figure": "orders", "tiers": "300 5\n6"}
    assert run("tiers", {**t, "mode": "slab"}, orders=400) == 2100
    assert run("tiers", {**t, "mode": "whole"}, orders=400) == 2400
    assert run("tiers", {**t, "mode": "slab"}, orders=200) == 1000
    assert run("tiers", {**t, "mode": "whole"}, orders=300) == 1500
    t3 = {"figure": "km", "tiers": "100 1\n200 2\n3", "mode": "slab"}
    assert run("tiers", t3, km=250) == 450
    assert run("tiers", {**t3, "mode": "whole"}, km=250) == 750


def test_fixed_and_fuel():
    assert run("fixed", {"amount": "3000"}, share=0.5) == 1500
    assert run("fuel_per_order", {"amount": "0.45"}, orders=420) == 189
    assert run("fuel_stipend", {"amount": "400", "per": "cycle"}, share=1) == 400
    assert run("fuel_stipend", {"amount": "15", "per": "day"}, days=26) == 390


def test_incentive():
    p = {"amount": "200", "min_orders": "500", "min_days": "24"}
    assert run("incentive", p, orders=500, days=24) == 200
    assert run("incentive", p, orders=499, days=24) == 0
    assert build("incentive", p)[1] is True
    assert run("incentive", {"amount": "200", "min_orders": "500", "min_days": ""}, orders=500) == 200
    assert run("incentive", {"amount": "200"}) == 200


def test_formula_kind():
    assert build("formula", {"formula": "hours * 12", "after_mg": "y"}) == ("hours * 12", True)
    assert build("formula", {"formula": "hours * 12", "after_mg": ""})[1] is False
    assert build("per_order", {"rate": "5"})[1] is False


@pytest.mark.parametrize("text", ["300 5\n200 6\n7", "abc", "", "300 5", "300 5\n300 6\n7", "300 -5\n6"])
def test_bad_tiers(text):
    with pytest.raises(FormulaError):
        parse_tiers(text)
    with pytest.raises(FormulaError):
        build("tiers", {"figure": "orders", "tiers": text, "mode": "slab"})


def test_parse_tiers():
    assert parse_tiers("300 5\n6") == [(D(300), D(5)), (None, D(6))]


def test_too_big_a_value_is_not_blamed_on_length():
    with pytest.raises(FormulaError) as e:
        build("per_order", {"rate": "1e13"})
    assert "too long" not in str(e.value)
    with pytest.raises(FormulaError, match="too long"):
        build("tiers", {"figure": "orders", "tiers": "\n".join(f"{i} 1" for i in range(1, 200)) + "\n1", "mode": "whole"})


@pytest.mark.parametrize("kind,params", [
    ("per_order", {"rate": "abc"}), ("per_order", {"rate": "-1"}), ("per_order", {"rate": "NaN"}),
    ("per_order", {}), ("tiers", {"figure": "Hours", "tiers": "5", "mode": "slab"}),
    ("tiers", {"figure": "orders", "tiers": "5", "mode": "x"}),
    ("fuel_stipend", {"amount": "1", "per": "week"}), ("formula", {"formula": "a = 1"}),
    ("nope", {}),
])
def test_bad_params(kind, params):
    with pytest.raises(FormulaError):
        build(kind, params)


def test_describe():
    assert describe("per_order", {"rate": "5"}, "AED") == "AED 5.00 per order"
    assert describe("fuel_stipend", {"amount": "400", "per": "cycle"}, "AED") == "Fuel stipend: AED 400.00 a cycle, less unpaid leave"
    assert describe("tiers", {"figure": "orders", "tiers": "300 5\n6", "mode": "slab"}, "AED") == \
        "Orders: up to 300 at AED 5.00, then AED 6.00 (each band at its own rate)"
    assert describe("incentive", {"amount": "200", "min_orders": "500", "min_days": "24"}, "AED") == \
        "Incentive: AED 200.00 at 500 orders and 24 days, on top of the guarantee"
    assert describe("formula", {"formula": "hours * 12"}, "AED") == "Formula: hours * 12"
