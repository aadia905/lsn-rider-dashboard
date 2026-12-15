from decimal import Decimal as D

import pytest

from app.formulas import FormulaError, check, evaluate, figure_name, names


def ev(f, **figs):
    return evaluate(f, {k: D(str(v)) for k, v in figs.items()})


def test_a_formula_over_several_lines_works():
    assert ev("orders *\n  2\n+ 1", orders=3) == D(7)
    assert check("x" * 501 + "\n") is not None


def test_arithmetic_and_functions():
    assert ev("orders * 5 + 2 - 1", orders=10) == 51
    assert ev("-orders + +3", orders=1) == 2
    assert ev("min(4, 2, 9)") == 2
    assert ev("max(4, 2, 9)") == 9
    assert ev("round(2.345, 2)") == D("2.35")
    assert ev("round(2.5)") == 3
    assert ev("floor(2.9)") == 2
    assert ev("ceil(2.1)") == 3
    assert ev("if(orders > 5, 10, 20)", orders=6) == 10
    assert ev("if (orders > 5, 10, 20)", orders=5) == 20


def test_booleans_are_one_and_zero():
    assert ev("1 < 2") == 1
    assert ev("2 <= 1") == 0
    assert ev("1 == 1 and 2 != 2") == 0
    assert ev("1 > 2 or not 0") == 1
    assert ev("(orders >= 5) * 10", orders=5) == 10


def test_missing_figure_is_zero_and_decimal_exact():
    assert ev("orders + hours", orders=2) == 2
    assert evaluate("0.1 + 0.2", {}) == D("0.3")


@pytest.mark.parametrize("f", [
    "2 ** 99999", "__import__('os')", "orders.real", "x[0]", "(lambda: 1)()",
    "open('f')", "min(a=1)", "'text'", "orders if 1 else 2", "1; 2", "a = 1",
    "round(1,2,3)", "x" * 501, "min(1)", "floor(1, 2)", "if(1, 2)", "True", "min + 1",
])
def test_rejected(f):
    assert check(f)
    with pytest.raises(FormulaError):
        evaluate(f, {})


def test_check_does_not_evaluate():
    assert check("orders / (km - 1)") is None


def test_divide_by_zero():
    with pytest.raises(FormulaError, match="divide by zero"):
        evaluate("orders / km", {"orders": D(1)})
    with pytest.raises(FormulaError, match="divide by zero"):
        evaluate("0 / 0", {})


def test_brackets_message():
    assert "brackets" in check("min(orders, 5")


def test_names():
    assert names("min(orders, km) + if(hours > 1, share, 0)") == {"orders", "km", "hours", "share"}


@pytest.mark.parametrize("header,want", [
    (" Orders ", "orders"), ("Distance (km)", "distance_km"), ("2nd", None),
    ("min", None), ("if", None), ("", None), ("and", None),
])
def test_figure_name(header, want):
    assert figure_name(header) == want


@pytest.mark.parametrize("f", ["round(1, 1e999)", "round(1, 99999999999)", "1e999999", "1e999999 - 1e999999",
                               "1e999999 * 0", "1e12 * 1e12 * 1e12", "999999999999 * 999999999999"])
def test_huge_or_nonfinite_is_formula_error(f):
    with pytest.raises(FormulaError) as e:
        evaluate(f, {})
    assert "divide by zero" not in str(e.value)


def test_plain_decimals_still_work():
    assert evaluate("0.45 * 420 + 0.00001", {}) == D("189.00001")
