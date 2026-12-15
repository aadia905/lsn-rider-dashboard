"""Rate card rule presets: each kind of rule is turned into a formula for app.formulas."""
from decimal import Decimal, InvalidOperation

from .formulas import MAX_LENGTH, FormulaError, check, figure_name

KINDS = ("per_order", "tiers", "per_km", "fixed", "fuel_per_order", "fuel_stipend", "incentive", "formula")


def _num(value, what="A number") -> str:
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation:
        raise FormulaError(f"{what} must be a number.") from None
    if not d.is_finite() or d < 0:
        raise FormulaError(f"{what} must be a number that is not negative.")
    return str(d)


def parse_tiers(text: str) -> list[tuple[Decimal | None, Decimal]]:
    lines = [(i, ln.split()) for i, ln in enumerate(text.splitlines(), 1) if ln.strip()]
    if not lines:
        raise FormulaError("Add at least one band, one 'UP_TO RATE' per line and a last line with just the rate.")
    out, prev = [], None
    for n, (i, parts) in enumerate(lines):
        last = n == len(lines) - 1
        if len(parts) != (1 if last else 2):
            raise FormulaError(f"Line {i}: " + ("the last line must be just a rate." if last else "write the limit then the rate, like '300 5'."))
        try:
            rate = Decimal(_num(parts[-1], "The rate"))
            limit = None if last else Decimal(_num(parts[0], "The limit"))
        except FormulaError as e:
            raise FormulaError(f"Line {i}: {e}") from None
        if limit is not None:
            if prev is not None and limit <= prev:
                raise FormulaError(f"Line {i}: the limit must be higher than the line before.")
            prev = limit
        out.append((limit, rate))
    return out


def _tiers(p) -> str:
    fig = p.get("figure", "")
    if fig != "orders" and figure_name(fig) != fig:
        raise FormulaError("Pick a valid figure for the bands.")
    if p.get("mode") not in ("slab", "whole"):
        raise FormulaError("Choose how the bands are paid.")
    bands = parse_tiers(p.get("tiers", ""))
    if len(bands) == 1:
        return f"{fig} * {bands[0][1]}"
    if p["mode"] == "whole":
        expr = f"{fig} * {bands[-1][1]}"
        for limit, rate in reversed(bands[:-1]):
            expr = f"if({fig} <= {limit}, {fig} * {rate}, {expr})"
        return expr
    terms = [f"min({fig}, {bands[0][0]}) * {bands[0][1]}"]
    for (lo, _), (hi, rate) in zip(bands, bands[1:]):
        top = f"{fig}" if hi is None else f"min({fig}, {hi})"
        terms.append(f"max(0, {top} - {lo}) * {rate}")
    return " + ".join(terms)


def _incentive(p) -> str:
    amount = _num(p.get("amount", ""), "The amount")
    conds = [f"{fig} >= {_num(p[key], 'The minimum')}"
             for key, fig in (("min_orders", "orders"), ("min_days", "days")) if str(p.get(key, "")).strip()]
    return f"if({' and '.join(conds)}, {amount}, 0)" if conds else amount


def build(kind: str, params: dict[str, str]) -> tuple[str, bool]:
    """Return (formula, after_mg) for a rule of this kind."""
    p, after_mg = params, False
    if kind == "per_order":
        f = f"orders * {_num(p.get('rate', ''), 'The rate')}"
    elif kind == "tiers":
        f = _tiers(p)
    elif kind == "per_km":
        rate, after = _num(p.get("rate", ""), "The rate"), _num(p.get("after") or "0", "The distance")
        f = f"max(0, km - {after}) * {rate}" if Decimal(after) > 0 else f"km * {rate}"
    elif kind == "fixed":
        f = f"{_num(p.get('amount', ''), 'The amount')} * share"
    elif kind == "fuel_per_order":
        f = f"orders * {_num(p.get('amount', ''), 'The amount')}"
    elif kind == "fuel_stipend":
        amount = _num(p.get("amount", ""), "The amount")
        if p.get("per") not in ("cycle", "day"):
            raise FormulaError("Choose whether the fuel stipend is paid a cycle or a day.")
        f = f"{amount} * share" if p["per"] == "cycle" else f"days * {amount}"
    elif kind == "incentive":
        f, after_mg = _incentive(p), True
    elif kind == "formula":
        f, after_mg = p.get("formula", "").strip(), p.get("after_mg") == "y"
    else:
        raise FormulaError("Unknown kind of rule.")
    if err := check(f):
        raise FormulaError(f"That rule is too long (at most {MAX_LENGTH} characters). Use fewer bands." if len(f) > MAX_LENGTH and kind != "formula" else err)
    return f, after_mg


def _amt(value, currency) -> str:
    from .payouts import money  # here, not at the top: payouts imports models, which imports KINDS from this module
    return f"{currency} {money(_num(value)):,.2f}"


def describe(kind: str, params: dict[str, str], currency: str) -> str:
    p = params
    if kind == "per_order":
        return f"{_amt(p['rate'], currency)} per order"
    if kind == "tiers":
        bands = parse_tiers(p["tiers"])
        parts = [f"up to {lim} at {_amt(rate, currency)}" if lim is not None else f"then {_amt(rate, currency)}" for lim, rate in bands]
        how = "each band at its own rate" if p["mode"] == "slab" else "the band reached sets the rate for every one"
        return f"{p['figure'].capitalize()}: {', '.join(parts)} ({how})"
    if kind == "per_km":
        after = Decimal(_num(p.get("after") or "0"))
        return f"{_amt(p['rate'], currency)} per km" + (f" after {after} km" if after > 0 else "")
    if kind == "fixed":
        return f"Fixed: {_amt(p['amount'], currency)} a cycle, less unpaid leave"
    if kind == "fuel_per_order":
        return f"Fuel: {_amt(p['amount'], currency)} per order"
    if kind == "fuel_stipend":
        return f"Fuel stipend: {_amt(p['amount'], currency)} " + ("a cycle, less unpaid leave" if p["per"] == "cycle" else "a day worked")
    if kind == "incentive":
        conds = [f"{_num(p[k])} {unit}" for k, unit in (("min_orders", "orders"), ("min_days", "days")) if str(p.get(k, "")).strip()]
        return f"Incentive: {_amt(p['amount'], currency)}" + (f" at {' and '.join(conds)}" if conds else "") + ", on top of the guarantee"
    return f"Formula: {p['formula']}"
