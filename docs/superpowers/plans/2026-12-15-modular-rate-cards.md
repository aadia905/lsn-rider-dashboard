# Modular Rate Cards Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Operators build rate cards from preset rules and formulas, apply them to groups of riders, feed in monthly figures per company (CSV or by hand), and pay is salary + every card that reaches the rider, minus the existing recovery.

**Architecture:** A safe formula engine (`app/formulas.py`, Python `ast` with an allow-list, `Decimal` maths) is the only thing that computes card pay. Presets are forms that write formulas (`app/ratecards.py`). `app/payouts.py` gains activity import and a rebuilt `calculate` that snapshots one `PayoutLine` per salary and rule. Operator pages follow the existing Flask blueprint, WTForms and Jinja patterns. No JavaScript.

**Tech Stack:** Flask, SQLAlchemy 2, Alembic (Flask-Migrate), WTForms, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-15-modular-rate-cards-design.md`

## Global Constraints

- Everything is scoped to a market. Operators only see and change rows where `market in g.user.markets`; anything else returns 404 (copy `_period_or_404`).
- Money is `Decimal`, stored as `Money = sa.Numeric(10, 2)`, rounded with `payouts.money()` (ROUND_HALF_UP to 0.01).
- Formula: at most 500 characters. Allowed: numbers, figure names, `+ - * /`, brackets, `< <= > >= == !=`, `and or not`, `min max round(x, n) floor ceil if(cond, then, else)`. Nothing else: no `**`, attributes, subscripts, lambdas, keywords or other names.
- A missing figure counts as 0. A card total is floored at 0. A card reached through two groups counts once.
- Closed periods never change: calculating, importing and manual edits all refuse them with "This period is closed. Its figures can't change."
- CSV: UTF-8 (BOM allowed), at most 2 MB (`MAX_CSV_BYTES = 2 * 1024 * 1024`), `rider_email` column required, riders matched by login email within the operator's markets, problems listed per line.
- Every create, edit and delete of a company, group, card, rule, membership or figures calls `audit(event, g.user.id, detail)` with ids only, never names or personal data.
- Every page works on phone and desktop (PRODUCT.md). Reuse existing classes (`page-head`, `board list compact`, `facts`, `btn`, `scroll`) and `_macros.html`.
- The salary field and the recovery logic stay unchanged.

## Review Focus

1. **CSV headers that collide after normalising** (`KM` and `km`, or `Orders ` and `orders`): the import should refuse the file with a message naming both columns, not silently keep one. Pinned in Task 5.
2. **A CSV column named like a function or keyword** (`min`, `if`, `and`): it can't be used as a figure, so the import should refuse with a clear message. Pinned in Task 1 (`figure_name`) and Task 5.
3. **A formula using a figure no file supplies** (a typo like `oders`): saving should warn "oders isn't a figure in any file for this company yet", but still save, because the file may arrive later. Pinned in Task 6.
4. **Deleting a company, group or card that is still in use**: a company with cards or figures can't be deleted. Deleting a group or card removes its links only, and closed months keep their stored lines. Pinned in Task 6.
5. **A rider who leaves a group or turns inactive after a month closed**: the closed month's lines and totals are unchanged on both the operator and rider pages. Pinned in Task 4.

---

### Task 1: Formula engine

**Files:**
- Create: `app/formulas.py`
- Test: `tests/test_formulas.py`

**Interfaces:**
- Produces:
  - `class FormulaError(ValueError)`: its message is plain English, ready for an operator to read.
  - `MAX_LENGTH = 500`
  - `FUNCTIONS: frozenset[str] = {"min", "max", "round", "floor", "ceil", "if"}`
  - `evaluate(formula: str, figures: Mapping[str, Decimal]) -> Decimal`: raises `FormulaError`.
  - `check(formula: str) -> str | None`: the error message, or None. It parses and evaluates once with every name set to `Decimal(1)`.
  - `names(formula: str) -> set[str]`: the figure names a formula uses. Assumes the formula already passed `check`.
  - `figure_name(header: str) -> str | None`: a CSV header made into a figure name (strip, lowercase, runs of non-alphanumerics become `_`, edges trimmed). None if the result is empty, doesn't start with a letter, or is in `FUNCTIONS`, `{"and", "or", "not"}` or `keyword.kwlist`.

- [ ] **Step 1: Write the failing tests** in `tests/test_formulas.py` (no app fixture needed):

```python
D = Decimal
def test_arithmetic_and_functions():
    assert evaluate("orders * 5 + max(0, km - 100) * 0.5", {"orders": D(10), "km": D(120)}) == D("60.0")
    assert evaluate("if(orders > 300, orders * 6, orders * 5)", {"orders": D(400)}) == D(2400)
    assert evaluate("round(10 / 3, 2)", {}) == D("3.33")
    assert evaluate("floor(2.7) + ceil(2.1)", {}) == D(5)
    assert evaluate("min(orders, 300) * 5", {}) == D(0)  # missing figure is 0
    assert evaluate("orders > 1 and not km", {"orders": D(2)}) == D(1)  # booleans are 1 / 0
def test_decimal_not_float():
    assert evaluate("0.1 + 0.2", {}) == D("0.3")
@pytest.mark.parametrize("bad", ["2 ** 99999", "__import__('os')", "orders.real", "x[0]", "(lambda: 1)()",
                                 "open('f')", "min(a=1)", "'text'", "orders if 1 else 2", "1; 2", "a = 1", "x" * 501])
def test_rejected(bad):
    assert check(bad) is not None
    with pytest.raises(FormulaError): evaluate(bad, {})
def test_division_by_zero_is_a_formula_error():
    with pytest.raises(FormulaError, match="divide by zero"): evaluate("orders / km", {"orders": D(1)})
def test_check_and_names():
    assert check("orders * 5") is None
    assert "brackets" in check("min(orders, 5")  # unbalanced: a message an operator understands
    assert names("if(orders > 300, km, hours)") == {"orders", "km", "hours"}
@pytest.mark.parametrize("header,name", [(" Orders ", "orders"), ("Distance (km)", "distance_km"), ("2nd", None),
                                         ("min", None), ("if", None), ("and", None), ("", None)])
def test_figure_name(header, name):
    assert figure_name(header) == name
```

- [ ] **Step 2: Run** `python -m pytest tests/test_formulas.py -v`. Expected: fails with an ImportError.

- [ ] **Step 3: Implement `app/formulas.py`.** Before parsing, replace `\bif\s*\(` with `if_(` (`if` is a Python keyword). Parse with `ast.parse(text, mode="eval")` and turn a `SyntaxError` into a `FormulaError`. Brackets that don't balance get the message "Check the brackets". Walk the tree with an explicit allow-list: `Expression, BinOp(Add|Sub|Mult|Div), UnaryOp(USub|UAdd|Not), Compare(Lt|LtE|Gt|GtE|Eq|NotEq), BoolOp(And|Or), Call(func=Name in FUNCTIONS (if → if_), no keywords, no starargs), Name, Constant(int|float)`. Anything else raises `FormulaError("… isn't allowed in a formula")`. Constants become `Decimal(str(value))`, and booleans become `Decimal(1)`/`Decimal(0)`. `round` takes 1 or 2 arguments and uses ROUND_HALF_UP; `floor` and `ceil` use `to_integral_value` with ROUND_FLOOR and ROUND_CEILING. `if_` evaluates all three arguments, then picks one. Catch `decimal.DivisionByZero`/`InvalidOperation` and raise `FormulaError("This formula tried to divide by zero.")`.

- [ ] **Step 4: Run** `python -m pytest tests/test_formulas.py -v`. Expected: all pass.

- [ ] **Step 5: Commit** with the message `Formula engine: allow-listed ast evaluator in Decimal`.

### Task 2: Presets that write formulas

**Files:**
- Create: `app/ratecards.py`
- Test: `tests/test_ratecards.py`

**Interfaces:**
- Consumes: `formulas.evaluate`, `formulas.FormulaError`.
- Produces:
  - `KINDS = ("per_order", "per_km", "tiers", "fixed", "formula")`
  - `parse_tiers(text: str) -> list[tuple[Decimal | None, Decimal]]`: one tier per line as `UP_TO RATE` (e.g. `300 5`). The last line is just `RATE`, meaning "everything above". Limits must strictly increase. Raises `FormulaError` with the line number on bad input.
  - `preset_formula(kind: str, params: dict[str, str]) -> str`. The params per kind:
    - `per_order`: `{"rate"}` gives `orders * {rate}`.
    - `per_km`: `{"rate", "after"}` gives `km * {rate}`, or `max(0, km - {after}) * {rate}` when `after` > 0.
    - `tiers`: `{"figure": "orders"|"km", "tiers": text, "mode": "slab"|"whole"}`.
    - `fixed`: `{"amount"}` gives `{amount}`.
    - `formula`: `{"formula"}` returns it unchanged.
  - The algorithm for `tiers`, which the signature doesn't decide:
    - **slab:** for limits L0 < L1 < … with rates R0…Rn, sum `(min(x, L_i) - L_{i-1}) * R_i` over the bounded tiers, plus `max(0, x - L_last) * R_n` for the open tier. Clip each bounded term with `max(0, …)`.
    - **whole:** nest `if(x <= L0, x * R0, if(x <= L1, x * R1, … x * Rn))`.

- [ ] **Step 1: Write the failing tests**:

```python
def pay(kind, params, **figures):
    return evaluate(preset_formula(kind, params), {k: Decimal(v) for k, v in figures.items()})
def test_per_order_and_per_km():
    assert pay("per_order", {"rate": "5"}, orders=412) == Decimal(2060)
    assert pay("per_km", {"rate": "0.5", "after": "100"}, km=980) == Decimal(440)
    assert pay("per_km", {"rate": "0.5", "after": "100"}, km=50) == 0
def test_tiers_slab_vs_whole():
    p = {"figure": "orders", "tiers": "300 5\n6"}
    assert pay("tiers", p | {"mode": "slab"}, orders=400) == Decimal(2100)   # 300*5 + 100*6
    assert pay("tiers", p | {"mode": "whole"}, orders=400) == Decimal(2400)  # 400*6
    assert pay("tiers", p | {"mode": "slab"}, orders=200) == Decimal(1000)
    three = {"figure": "km", "tiers": "100 1\n200 2\n3", "mode": "slab"}
    assert pay("tiers", three, km=250) == Decimal(450)  # 100 + 200 + 150
def test_fixed_and_formula():
    assert pay("fixed", {"amount": "3000"}) == Decimal(3000)
    assert preset_formula("formula", {"formula": "hours * 12"}) == "hours * 12"
@pytest.mark.parametrize("text", ["300 5\n200 6\n7", "abc", "", "300 5"])  # decreasing, junk, empty, no open tier
def test_bad_tiers(text):
    with pytest.raises(FormulaError): parse_tiers(text)
```

- [ ] **Step 2: Run** `python -m pytest tests/test_ratecards.py -v`. Expected: fails with an ImportError.
- [ ] **Step 3: Implement `app/ratecards.py`** as specified above. Every number is written into the formula with `str(Decimal(value))`, and a non-numeric param raises `FormulaError`.
- [ ] **Step 4: Run** the test again. Expected: all pass.
- [ ] **Step 5: Commit** with the message `Rate card presets generate formulas`.

### Task 3: Tables and migration

**Files:**
- Modify: `app/models.py` (add the classes after `PayoutDeduction`)
- Create: `migrations/versions/<rev>_rate_cards.py` (down_revision `f2a8d5c1e7b6`)
- Test: `tests/test_models.py`

**Interfaces:**
- Produces (SQLAlchemy models, `uuid_pk()` ids unless noted):
  - `Company(market: str(8), name: str(80))`, unique `(market, name)`.
  - `RiderGroup(market, name: str(80))`, unique `(market, name)`. `riders: list[Rider]` through the table `rider_group_member(group_id, rider_id)`, both FKs, composite PK. `Rider.groups` is the back-populated side.
  - `RateCard(market, name: str(80), company_id: FK company nullable, minimum: Money nullable)`. `rules: list[RateCardRule]` ordered by `position`, cascade delete-orphan. `groups: list[RiderGroup]` through `rate_card_group(card_id, group_id)`, composite PK. `RiderGroup.cards` is the back-populated side. Unique `(market, name)`. Check `minimum >= 0`.
  - `RateCardRule(id int PK, card_id FK, position: int, kind: choice("rule_kind", *KINDS), label: str(80), params: sa.JSON, formula: str(500))`.
  - `Activity(period_id FK, rider_id FK, company_id FK, figures: sa.JSON  # name -> decimal string, source: choice("activity_source", "import", "manual"), updated_at: datetime default utcnow onupdate utcnow)`, unique `(period_id, rider_id, company_id)`.
  - `PayoutLine(id int PK, payout_id FK index, card: str(80), rule: str(80), amount: Money)`. `Payout.lines` uses cascade delete-orphan and is ordered by id.
- Deleting a `Rider` (the existing `delete_rider` route) must also delete that rider's memberships and `Activity` rows. Check what `delete_rider` already deletes and add these two.

- [ ] **Step 1: Write the failing tests** in `tests/test_models.py`:
  - `test_rider_in_two_groups_and_card_on_two_groups`: create 2 groups, put one rider in both, apply one card to both. Assert `rider.groups` has 2 entries and `card.groups` has 2.
  - `test_activity_unique_per_period_rider_company`: a second `Activity` with the same three keys raises `IntegrityError`.
  - `test_deleting_rider_removes_memberships_and_activity`: through `POST /operator/riders/<id>/delete` as an operator, the `rider_group_member` and `activity` row counts drop to 0.
- [ ] **Step 2: Run** `python -m pytest tests/test_models.py -v`. Expected: the new tests fail.
- [ ] **Step 3: Add the models.** Write the migration by hand in the style of `f2a8d5c1e7b6` (named check constraints with `op.f`, `native_enum=False` enums). `downgrade()` drops the tables in reverse order.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: the whole suite passes. Then run `flask --app app db upgrade` against a scratch SQLite database (`SQLALCHEMY_DATABASE_URI=sqlite:///scratch.db`), then `downgrade`. Expected: no errors.
- [ ] **Step 5: Commit** with the message `Tables for companies, groups, rate cards, monthly figures and payout lines`.

### Task 4: Calculating pay from cards

**Files:**
- Modify: `app/payouts.py` (`calculate`, the module docstring)
- Test: `tests/test_payouts.py`

**Interfaces:**
- Consumes: the Task 3 models, `formulas.evaluate`, `formulas.FormulaError`.
- Produces:
  - `cards_for(rider: Rider) -> list[RateCard]`: distinct, ordered by name.
  - `figures_for(rider: Rider, period: PayoutPeriod, company_id: uuid.UUID | None) -> dict[str, Decimal] | None`: None when no row exists. With `company_id=None`, it sums every company's figures by name, or returns None when the rider has no rows at all.
  - `calculate(period) -> str | None`: same signature and closed-period message. The new rules, in order:
    - The riders are active riders in the market who have a salary **or** at least one card.
    - Salary gives a line `("Salary", "Monthly salary", monthly_salary)`.
    - For each card, the total is the sum of `money(evaluate(rule.formula, figs or {}))` over its rules, giving one line `(card.name, rule.label, amount)` per rule.
    - If `card.minimum` is set and (the card has no company, or `figs` is not None) and the total is below the minimum, add a line `(card.name, "Minimum top-up", minimum - total)`.
    - If the total is below 0, add a line `(card.name, "Floor at zero", -total)`.
    - Gross is the sum of the lines. Skip a rider whose gross is 0 and who has no salary and no figures.
    - Recovery and net are unchanged.
    - On a `FormulaError`, call `db.session.rollback()` and return `f"{rider.full_name}: {card.name}, {rule.label}: {error}"`. Nothing is written.

- [ ] **Step 1: Write the failing tests** (reuse `world()` and `calc()`, plus a small `card(name, company, *formulas, minimum=None, groups=())` helper and `figures(rider, period, company, **values)`):
  - `test_salary_only_unchanged`: the three existing tests still pass, and the payout has exactly one line, `("Salary", "Monthly salary", 4500.00)`.
  - `test_two_companies_add_together`: Talabat card `orders * 5` with 400 orders; Noon card `orders * 4` with 100 orders; salary None. Gross is 2400.00 with 2 lines.
  - `test_card_through_two_groups_counts_once`: one card on two groups the rider is in. Gross is the card amount once.
  - `test_card_without_company_sums_figures`: card `orders * 1`, no company, figures 10 for Talabat and 5 for Noon. Gross is 15.00.
  - `test_minimum_top_up_and_floor`: `orders * 5` with 100 orders and minimum 3000 gives lines 500.00 and "Minimum top-up" 2500.00. Card `0 - 50` gives lines -50.00 and "Floor at zero" 50.00, so the card adds 0.
  - `test_minimum_not_paid_without_figures_for_company`: company card with minimum 3000 and no activity row. No payout for a rider who has no salary.
  - `test_formula_error_names_rider_card_rule_and_writes_nothing`: card `orders / km` with km 0. `calculate` returns a message containing the rider name, card name and rule label. No `Payout` rows exist for the period.
  - `test_closed_month_lines_survive_group_and_status_changes` (Review Focus 5): calculate, close, remove the rider from the group, set them inactive, then edit the card formula. The payout's lines and gross are unchanged, and `calculate` on the closed period still returns the closed message.
- [ ] **Step 2: Run** `python -m pytest tests/test_payouts.py -v`. Expected: the new tests fail.
- [ ] **Step 3: Implement** the changes listed in Interfaces in `app/payouts.py`.
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `Pay is salary plus every rate card that reaches the rider`.

### Task 5: Monthly figures in: CSV import and manual entry

**Files:**
- Modify: `app/payouts.py`
- Test: `tests/test_activity.py`

**Interfaces:**
- Consumes: `formulas.figure_name`, `Activity`, `Company`.
- Produces:
  - `MAX_CSV_BYTES = 2 * 1024 * 1024`
  - `import_activity(data: bytes, company: Company, period: PayoutPeriod) -> tuple[int, list[str]]`: returns (rows saved, problems).
    - A file-level problem saves nothing: too big, not UTF-8, no `rider_email`, a header that `figure_name` rejects, two headers giving the same name, or a closed period.
    - A line-level problem skips only that line: unknown email, a rider outside `company.market`, a non-numeric or negative value, or the same email twice.
    - Saved lines upsert that rider's row for (period, company) with `source="import"`. Riders not in the file are left untouched.
    - Values are stored as `str(Decimal)`, and an empty cell is skipped.
  - `set_activity(rider: Rider, company: Company, period: PayoutPeriod, figures: dict[str, Decimal]) -> str | None`: upserts with `source="manual"`, and an empty dict deletes the row. Returns the closed message on a closed period.

- [ ] **Step 1: Write the failing tests** (riders with logins via `make_user`):
  - `test_import_saves_figures_and_names`: header `rider_email,Orders,Distance (km)` gives `{"orders": "412", "distance_km": "980.5"}` and returns `(1, [])`.
  - `test_reimport_replaces_only_listed_riders`: manual row for A, imported row for B. Importing a file with only B leaves A's manual row intact and replaces B's.
  - `test_colliding_headers_refused` (Review Focus 1): `rider_email,KM,km` saves 0 rows, and the problem mentions both `KM` and `km`.
  - `test_reserved_header_refused` (Review Focus 2): `rider_email,min` saves 0 rows with a problem naming `min`.
  - `test_line_problems_skip_only_that_line`: an unknown email, `-3` and `abc` each give one problem with the line number, and the good lines still save.
  - `test_rider_in_other_market_refused`, `test_too_big_and_not_utf8_refused`, `test_closed_period_refused` (import and `set_activity`).
  - `test_set_activity_manual_and_clear`: set, then update, then `{}` deletes the row.
- [ ] **Step 2: Run** `python -m pytest tests/test_activity.py -v`. Expected: fails.
- [ ] **Step 3: Implement** using `csv.DictReader` over `data.decode("utf-8-sig")`. Look up riders by joining `User.email` (lower-cased) to `Rider`, as the old `import_orders` in commit `db43638` did (`git show db43638:app/payouts.py`).
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit** with the message `Monthly figures per company: CSV import and manual entry`.

### Task 6: Operator pages for groups, companies and rate cards

**Files:**
- Modify: `app/operator.py` (a new `# --- Rate cards and groups ---` section), `app/forms.py`, `app/templates/base.html` (nav link "Rate cards" next to "Pay", `aria-current` on the new endpoints, and those endpoints added to the Riders link's exclusion list so "Riders" isn't highlighted on them), `app/templates/operator/rider.html` (a "Groups" fact listing links)
- Create: `app/templates/operator/rate_cards.html` (the cards list plus the groups list on one page), `rate_card.html` (editor), `group.html`, `confirm_delete.html` (one shared page that takes `what`, `name`, `action`)
- Test: `tests/test_rate_card_pages.py`

**Interfaces:**
- Consumes: `ratecards.preset_formula`, `ratecards.KINDS`, `formulas.check`, `formulas.names`, the Task 3 models.
- Produces these routes. Every one is market-scoped through `_card_or_404`, `_group_or_404` and `_company_or_404`.
  - `GET /operator/rate-cards`: the cards (name, company, groups, rule count) and groups (name, members, cards). Includes "New card" and "New group" forms (name + market select when the operator has more than one market).
  - `GET|POST /operator/rate-cards/<id>`:
    - Edits name, company (select plus "New company" text box, which creates it inline), minimum and the groups (checkbox list, `SelectMultipleField` with `ListWidget`/`CheckboxInput` as already imported in forms.py).
    - Lists the rules with label, plain-English description, the formula behind each preset (in a `<details>` "Show formula"), and up/down/delete buttons.
    - Has an "Add rule" form: `RuleForm(kind, label, rate, after, figure, tiers (TextArea), mode (radio "Each slab at its own rate" / "Whole amount at the tier reached"), amount, formula)`. Validation runs `preset_formula`, then `check`; a `FormulaError` becomes a field error.
    - Has a "Try it" form: figure name/value pairs as `orders=400, km=900`. It shows each rule's amount and the card total for those figures. Server-side, no JS.
  - `POST /operator/rate-cards/<id>/rules/<rule_id>/move` (`direction=up|down`) and `.../delete`.
  - `GET|POST /operator/rate-cards/<id>/delete`: confirm page. Deleting removes the card, its rules and its group links. Stored `PayoutLine`s are untouched.
  - `GET|POST /operator/groups/<id>`: rename; add a rider (select of the market's riders not yet in the group); remove a rider (POST button per row); the cards applied to it.
  - `GET|POST /operator/groups/<id>/delete`: confirm page, which removes the memberships and card links.
  - `POST /operator/companies/<id>/delete`: refused with a flash message when any card or `Activity` uses the company.
- Warning on saving a rule (Review Focus 3): the figure names come from `names(formula)` minus the names present in any `Activity.figures` for the card's company in its market. The page flashes "These aren't figures in any file for <company> yet: oders. The rule is saved; check the spelling." This is skipped when the company has no activity at all.

- [ ] **Step 1: Write the failing tests**, logged in as an operator for UAE through the `client` fixture:
  - `test_create_card_add_each_preset_and_try_it`: create a card, add the per_order 5 and tiers slab `300 5\n6` rules, then post Try it with `orders=400`. The response contains `2,000.00` and `2,100.00` and the total `4,100.00`, formatted with the app's `aed` filter. Assert on the number without a fixed currency prefix.
  - `test_bad_formula_shows_error_and_saves_nothing`: posting the formula `2 ** 9` re-renders with an error, and the rule count stays 0.
  - `test_unknown_figure_warns_but_saves` (Review Focus 3): with an Activity row `{"orders": "1"}` for the company, posting the formula `oders * 5` saves the rule and the response contains `oders`.
  - `test_apply_card_to_groups_and_manage_members`: create two groups, check both on the card, add a rider to one group, then remove them. The membership and links match each time.
  - `test_other_market_is_404`: a card, group and company in market `KSA` all return 404 for a UAE operator, on GET and POST.
  - `test_delete_company_in_use_refused_and_delete_card_keeps_closed_lines` (Review Focus 4).
  - `test_rider_page_lists_groups`.
  - `test_changes_are_audited`: creating a card, a rule and a membership writes `AuditEvent` rows (`rate_card_created`, `rate_card_rule_added`, `group_member_added`).
- [ ] **Step 2: Run** `python -m pytest tests/test_rate_card_pages.py -v`. Expected: fails.
- [ ] **Step 3: Implement** the forms, routes and templates listed above. Rule descriptions are plain English. Examples: "AED 5 per order"; "AED 0.50 per km after the first 100 km"; "Orders: up to 300 at AED 5, then AED 6 (each slab at its own rate)"; "AED 3,000 a month"; "Formula: hours * 12".
- [ ] **Step 4: Run** `python -m pytest -q`. Expected: all pass. Then start the app with `preview_start` and check `/operator/rate-cards` and a card editor at 375 px and desktop widths. Expected: no horizontal page scroll, and tables sit inside `.scroll`.
- [ ] **Step 5: Commit** with the message `Operator pages: rate cards with preset and formula rules, rider groups, companies`.

### Task 7: The pay pages and the rider's view

**Files:**
- Modify: `app/operator.py` (`pay`, `period`, plus the new import and figures routes), `app/templates/operator/pay.html`, `app/templates/operator/period.html`, `app/rider.py` (eager-load `lines`), `app/templates/rider/home.html`, `app/seed.py`, `docs/data-model.md`, `docs/open-questions.md` (#14), `PRODUCT.md` (remove "real rate card" from Undecided)
- Test: `tests/test_payouts.py`, `tests/test_activity.py`

**Interfaces:**
- Consumes: `payouts.import_activity`, `payouts.set_activity`, `payouts.calculate`.
- Produces:
  - `POST /operator/pay/<period_id>/import`: form with `company` (select plus "New company" text box) and `file` (`FileField`, `.csv,text/csv`). It flashes "Saved N riders' figures for <company>." plus the problems, as a list on the page.
  - `POST /operator/pay/<period_id>/figures`: form with rider, company and a `figures` text box in the format `orders=412, km=980.5`. An empty value clears the row.
  - The period page gains:
    - a "Figures" section: a table of rider × company → figures, each with source and an edit link that pre-fills the manual form.
    - an Import form.
    - Gross cells that show each `PayoutLine` (card · rule: amount) above the total.
    - Text changes: the `facts` copy becomes "Gross: salary plus every rate card that reaches the rider", and the empty state becomes "No active rider has a salary or a rate card yet."
  - The flash messages in `pay` and `recalculate` say "…from salaries and rate cards."
  - Rider home: each closed month lists its lines (card, rule, amount), then the deductions, then net. Open months stay hidden, as now.
  - Seed: one company "Sample Co (placeholder)", one group "Sample group", and one card "Placeholder rate card" (per order 5), all labelled as placeholders. Sample figures for the seeded month.

- [ ] **Step 1: Write the failing tests:**
  - `test_period_page_import_then_recalculate_shows_lines` (client): upload a CSV, recalculate, then GET the period. It shows the card name, rule label and amount.
  - `test_manual_figures_form_round_trip`.
  - `test_rider_sees_lines_only_for_closed_months` (client as rider): an open month is hidden; a closed month shows `Talabat` and the rule label.
  - `test_import_on_closed_period_refused` (route level).
- [ ] **Step 2: Run** the new tests. Expected: fail.
- [ ] **Step 3: Implement** the routes, templates, seed and docs listed above.
- [ ] **Step 4: Run** `python -m pytest -q` and `flask --app app seed` against a scratch database. Expected: all pass and the seed runs. In the preview, open the period page and the rider home at 375 px; the breakdown is readable with no horizontal page scroll. Take a screenshot.
- [ ] **Step 5: Commit** with the message `Pay pages import figures per company and show each rate card line; riders see the breakdown`.
