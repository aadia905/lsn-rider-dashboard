"""A tiny, safe formula language for rate card rules.

Numbers, figure names, + - * /, brackets, comparisons, and/or/not, and
min max round floor ceil if(cond, then, else). Nothing else is evaluated:
the formula is parsed to an AST and walked against an allow-list.
"""
import ast
import decimal
import keyword
import operator
import re
from collections.abc import Mapping
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

MAX_LENGTH = 500
FUNCTIONS = frozenset({"min", "max", "round", "floor", "ceil", "if"})
RESERVED = FUNCTIONS | {"and", "or", "not"} | set(keyword.kwlist)

# 'if' is a Python keyword, so it is parsed as if_. Value: (min, max) argument counts.
_ARITY = {"min": (2, None), "max": (2, None), "round": (1, 2), "floor": (1, 1), "ceil": (1, 1), "if_": (3, 3)}
_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_CMPS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
         ast.Eq: operator.eq, ast.NotEq: operator.ne}
_ONE, _ZERO = Decimal(1), Decimal(0)
MAX_VALUE = 10 ** 12  # keeps every result safely roundable to 0.01


_TOO_BIG = "This formula gives a number too large or invalid to pay."


class FormulaError(ValueError):
    """A problem with a formula, worded for the person editing the rate card."""


def _parse(formula: str) -> ast.Expression:
    if len(formula) > MAX_LENGTH:
        raise FormulaError(f"A formula can be at most {MAX_LENGTH} characters.")
    try:
        tree = ast.parse(re.sub(r"\bif\s*\(", "if_(", formula.replace("\n", " ").replace("\r", " ").strip()), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        if formula.count("(") != formula.count(")"):
            raise FormulaError("The brackets in this formula do not match.") from None
        raise FormulaError("This formula is not valid. Use numbers, figure names, + - * /, brackets and the listed functions.") from None
    _vet(tree.body)
    return tree


def _vet(node) -> None:
    """Allow-list walk: raise FormulaError on anything outside the language."""
    t = type(node)
    if t is ast.BinOp and type(node.op) in _BINOPS:
        kids = [node.left, node.right]
    elif t is ast.UnaryOp and isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
        kids = [node.operand]
    elif t is ast.Compare and all(type(o) in _CMPS for o in node.ops):
        kids = [node.left, *node.comparators]
    elif t is ast.BoolOp:
        kids = node.values
    elif t is ast.Call:
        fn = node.func.id if isinstance(node.func, ast.Name) else None
        if fn not in _ARITY or node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            raise FormulaError("Only min, max, round, floor, ceil and if can be used as functions.")
        lo, hi = _ARITY[fn]
        if len(node.args) < lo or (hi is not None and len(node.args) > hi):
            raise FormulaError(f"{'if' if fn == 'if_' else fn} was given the wrong number of values.")
        kids = node.args
    elif t is ast.Name:
        if node.id in RESERVED or node.id == "if_":
            raise FormulaError(f"'{node.id}' is a reserved word and cannot be used as a figure.")
        kids = []
    elif t is ast.Constant and type(node.value) in (int, float):
        if not abs(node.value) <= MAX_VALUE:  # also rejects inf/nan from literals like 1e999
            raise FormulaError("A number in this formula is too large.")
        kids = []
    else:
        raise FormulaError("This formula uses something that is not allowed. Use numbers, figure names, + - * /, brackets and the listed functions.")
    for k in kids:
        _vet(k)


def check(formula: str) -> str | None:
    """None if the formula is valid, else a message. Never evaluates it."""
    try:
        _parse(formula)
    except FormulaError as e:
        return str(e)
    return None


def names(formula: str) -> set[str]:
    tree = _parse(formula)
    called = {c.func for c in ast.walk(tree) if isinstance(c, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n not in called}


def evaluate(formula: str, figures: Mapping[str, Decimal]) -> Decimal:
    tree = _parse(formula)
    try:
        result = _ev(tree.body, figures)
    except decimal.DivisionByZero:
        raise FormulaError("This formula tried to divide by zero.") from None
    except (decimal.DecimalException, OverflowError, ValueError):
        raise FormulaError(_TOO_BIG) from None
    if not abs(result) <= MAX_VALUE:  # False for NaN too
        raise FormulaError(_TOO_BIG)
    return result


def _ev(node, fig) -> Decimal:
    t = type(node)
    if t is ast.Constant:
        return Decimal(repr(node.value))
    if t is ast.Name:
        return Decimal(fig.get(node.id, 0))
    if t is ast.BinOp:
        left, right = _ev(node.left, fig), _ev(node.right, fig)
        if isinstance(node.op, ast.Div) and not right:  # also covers 0 / 0
            raise decimal.DivisionByZero
        return _BINOPS[type(node.op)](left, right)
    if t is ast.UnaryOp:
        v = _ev(node.operand, fig)
        if isinstance(node.op, ast.Not):
            return _ZERO if v else _ONE
        return -v if isinstance(node.op, ast.USub) else v
    if t is ast.Compare:
        left = _ev(node.left, fig)
        for op, right in zip(node.ops, node.comparators):
            right = _ev(right, fig)
            if not _CMPS[type(op)](left, right):
                return _ZERO
            left = right
        return _ONE
    if t is ast.BoolOp:
        for v in node.values:
            truthy = bool(_ev(v, fig))
            if truthy == isinstance(node.op, ast.Or):
                return _ONE if truthy else _ZERO
        return _ZERO if isinstance(node.op, ast.Or) else _ONE
    fn = node.func.id
    if fn == "if_":  # only the chosen branch runs, so a guarded division is safe
        return _ev(node.args[1] if _ev(node.args[0], fig) else node.args[2], fig)
    args = [_ev(a, fig) for a in node.args]
    if fn == "min":
        return min(args)
    if fn == "max":
        return max(args)
    if fn == "floor":
        return args[0].to_integral_value(ROUND_FLOOR)
    if fn == "ceil":
        return args[0].to_integral_value(ROUND_CEILING)
    places = int(args[1]) if len(args) > 1 else 0
    return args[0].quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def figure_name(header: str) -> str | None:
    """Turn an import column header into a figure name, or None if unusable."""
    name = re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")
    if not name or name[0].isdigit() or name in RESERVED:
        return None
    return name
