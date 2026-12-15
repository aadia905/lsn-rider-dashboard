# Modular Rate Cards Implementation Plan (v3)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the merged AMNET rate card's fixed fields with an ordered list of rules. Rules are made from presets, or are a formula, and are run by one safe formula engine. The minimum guarantee becomes a hard floor. The order import gains km and any other per-day figure.

**Architecture:**
- `app/formulas.py` evaluates allow-listed `ast` expressions in `Decimal`.
- `app/ratecards.py` turns preset forms into formulas and plain-English descriptions.
- `app/payouts.compute` runs a card's rules over a cycle's figures and applies the MG floor.
- Pages follow the existing blueprint, WTForms and Jinja patterns. They are server-rendered and need no JS.

**Tech Stack:** Flask, SQLAlchemy 2, Alembic (Flask-Migrate), WTForms, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-15-modular-rate-cards-design.md` (v3)

## Global Constraints

- Run tests with `.venv/Scripts/python -m pytest -q`. The baseline is 147 passed.
- **Commits go on `main`.** Stage explicit paths only; never `git add -A`, `-a` or `.`. Commit only the files your task touches.
- Everything is market-scoped to `g.user.markets`. Any other market returns 404.
- Money is `Decimal` and rounded with `payouts.money` (ROUND_HALF_UP to 0.01). Amounts are shown with the existing `money(m)` filter.
- **Formulas:**
  - at most 500 characters
  - allowed: numbers, figure names, `+ - * /`, brackets, `< <= > >= == !=`, `and or not`, `min max round(x, n) floor ceil if(cond, then, else)`
  - nothing else
  - a missing figure counts as 0
- **Figures:** `orders`, `days`, `hours`, `share`, `km`, plus any extra import column.
- **The line rule:**
  - `earned` = the sum of rules with `after_mg` false
  - `mg` = the card's MG if `days >= mg_min_days` and (`mg_min_orders` is None or `orders >= mg_min_orders`), else 0
  - `line = max(max(earned, mg) + sum(after_mg rules), mg, 0)`
  - `mg_applied` = `mg > earned`
- A fuel stipend on a non-`biker` card is refused with exactly "Only motorcyclists get a fuel stipend."
- Every create, edit and delete is audited with `audit(event, g.user.id, detail)`, using ids only.
- Closed cycles and locked settlements never change. A card used by one (`_card_used_by_closed_month`) is read-only.
- Pages work on phone and desktop. Reuse the existing classes and templates' patterns.

## Review Focus

1. **Import headers that collide after normalising** (`KM` and `km`), or that use a reserved name (`min`, `if`, `share`, `days`): the whole file is refused, naming the column. Pinned in Task 3.
2. **A formula that divides by zero at calculation time:** the cycle reports the rider, client, card and rule, and writes nothing. Existing payouts in that period survive. Pinned in Task 2.
3. **A penalty or negative after-MG rule for a qualifying rider:** the line equals the MG, never less. Pinned in Task 2.
4. **A new card taking over from one that paid a closed cycle:** the rules are copied, then the copy is edited. The closed cycle's `rule_detail` and amount are unchanged. Pinned in Task 4.
5. **A cyclist card given a fuel stipend, through a crafted POST:** refused server-side, not just hidden in the form. Pinned in Task 4.

---

### Task 1: Formula engine and presets

**Files:**
- Create: `app/formulas.py`, `app/ratecards.py`
- Test: `tests/test_formulas.py`, `tests/test_ratecards.py`

**Interfaces:**
- Produces, in `app/formulas.py`:
  - `class FormulaError(ValueError)`, with a plain-English message.
  - `MAX_LENGTH = 500`
  - `FUNCTIONS = frozenset({"min", "max", "round", "floor", "ceil", "if"})`
  - `RESERVED = FUNCTIONS | {"and", "or", "not"} | set(keyword.kwlist)`
  - `evaluate(formula: str, figures: Mapping[str, Decimal]) -> Decimal`
  - `check(formula: str) -> str | None`: parse, allow-list and argument counts only. It does **not** evaluate (ledger Ruling 1).
  - `names(formula: str) -> set[str]`
  - `figure_name(header: str) -> str | None`: strip and lowercase; runs of non-alphanumerics become `_`; trim `_` from the edges. Returns None if the result is empty, starts with a digit, or is in `RESERVED`.
- Produces, in `app/ratecards.py`:
  - `KINDS = ("per_order", "tiers", "per_km", "fixed", "fuel_per_order", "fuel_stipend", "incentive", "formula")`
  - `parse_tiers(text: str) -> list[tuple[Decimal | None, Decimal]]`: one `UP_TO RATE` per line. The last line is a bare `RATE`. Limits strictly increase. Raises `FormulaError` naming the line.
  - `build(kind: str, params: dict[str, str]) -> tuple[str, bool]`: returns (formula, after_mg). The params per kind:
    - `per_order {rate}` gives `orders * R`
    - `tiers {figure, tiers, mode: slab|whole}`
    - `per_km {rate, after}` gives `km * R`, or `max(0, km - A) * R` when `after` > 0
    - `fixed {amount}` gives `A * share`
    - `fuel_per_order {amount}` gives `orders * A`
    - `fuel_stipend {amount, per: cycle|day}` gives `A * share` or `days * A`
    - `incentive {amount, min_orders, min_days}` gives `if(orders >= O and days >= D, A, 0)`, with an omitted condition dropped, and after_mg True
    - `formula {formula, after_mg: "y"|""}`
  - `describe(kind: str, params: dict[str, str], currency: str) -> str`: plain English, e.g. "AED 5.00 per order", "Orders: up to 300 at AED 5.00, then AED 6.00 (each band at its own rate)", "Fuel stipend: AED 400.00 a cycle, less unpaid leave", "Incentive: AED 200.00 at 500 orders and 24 days, on top of the guarantee", "Formula: hours * 12".
  - The tiers algorithm:
    - **slab:** limits L0<…<Lk and rates R0…Rk+1 give `min(x, L0) * R0 + max(0, min(x, L1) - L0) * R1 + … + max(0, x - Lk) * Rk+1`
    - **whole:** `if(x <= L0, x * R0, if(x <= L1, x * R1, … x * Rk+1))`
  - Every number is written with `str(Decimal(value))`. A non-numeric or negative param raises `FormulaError`. The tiers `figure` must pass `figure_name` unchanged or be `orders`.

- [ ] **Step 1: Write the failing tests.** `tests/test_formulas.py` covers:
  - arithmetic and every function
  - booleans as 1/0
  - a missing figure counting as 0
  - `0.1 + 0.2 == Decimal("0.3")`
  - the rejected inputs `2 ** 99999`, `__import__('os')`, `orders.real`, `x[0]`, `(lambda: 1)()`, `open('f')`, `min(a=1)`, `'text'`, `orders if 1 else 2`, `1; 2`, `a = 1`, `round(1,2,3)` and `"x" * 501`, each failing both `check` and `evaluate`
  - `orders / (km - 1)` passing `check`
  - `evaluate("orders / km", {"orders": 1})` raising "divide by zero"
  - `check("min(orders, 5")` mentioning "brackets"
  - `names`
  - the `figure_name` table: `" Orders "→orders`, `"Distance (km)"→distance_km`, `"2nd"→None`, `"min"→None`, `"if"→None`, `""→None`

  `tests/test_ratecards.py` (evaluating `build(...)[0]`) covers:
  - per_order 5 × 412 = 2060
  - per_km 0.5 after 100 with km 980 = 440, and with km 50 = 0
  - tiers `300 5\n6`: slab 400 = 2100, whole 400 = 2400, slab 200 = 1000
  - three-band slab on km `100 1\n200 2\n3` with 250 = 450
  - fixed 3000 with share 0.5 = 1500
  - fuel_per_order 0.45 × 420 = 189
  - fuel_stipend cycle 400 with share 1 = 400, and day 15 with days 26 = 390
  - incentive 200 at (500, 24): 500/24 = 200, 499/24 = 0, and after_mg True
  - formula after_mg "y" gives True
  - bad tiers `300 5\n200 6\n7`, `abc`, `""`, `300 5` all raise
  - `describe` strings for per_order and fuel_stipend
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_formulas.py tests/test_ratecards.py -q`. Expected: ImportError.
- [ ] **Step 3: Implement both modules.**
  - Before parsing, replace `\bif\s*\(` with `if_(`. Use `ast.parse(..., mode="eval")`.
  - Allow-list: `Expression, BinOp(Add|Sub|Mult|Div), UnaryOp(USub|UAdd|Not), Compare(Lt|LtE|Gt|GtE|Eq|NotEq), BoolOp(And|Or), Call(Name in FUNCTIONS (if→if_), no keywords/starargs, fixed arity: min/max ≥2, round 1–2, floor/ceil 1, if_ 3), Name, Constant(int|float, not bool)`.
  - Catch `decimal.DivisionByZero` and `InvalidOperation`, and raise `FormulaError("This formula tried to divide by zero.")`.
- [ ] **Step 4: Run** the same command. Expected: all pass. Then run the full suite: 147 + new tests pass.
- [ ] **Step 5: Commit** `app/formulas.py app/ratecards.py tests/test_formulas.py tests/test_ratecards.py` with the message `Formula engine and rate card presets`.

### Task 2: Rules replace the fixed card fields (migration, models, calculation, existing tests)

**Files:**
- Modify: `app/models.py` (RateCard, delete RateSlab/RateIncentive, add RateRule, PayoutLine, `DailyOrders.figures`), `app/payouts.py` (`Result`, `compute`, `_build`, `calculate`), `tests/conftest.py` (`sample_card`), `tests/test_payouts.py`, `tests/test_amnet.py`
- Create: `migrations/versions/c7e4a2b9d150_rate_rules.py` (down_revision `b6d2e8f4a1c9`)
- Test: `tests/test_payouts.py`

Do NOT touch the operator pages, forms, templates or seed here. They are Task 4 and Task 5. They will be broken between tasks (they still reference removed fields), and that's expected. Change only what `pytest` imports at module level, so the suite runs. Any test that exercises a card form or page and breaks only because of Task 4/5 code: mark it `@pytest.mark.skip(reason="rate card pages rebuilt in Task 4")` and list it in your report. Task 4 removes every such skip.

**Interfaces:**
- Consumes: `formulas.evaluate`, `formulas.FormulaError`, `ratecards.KINDS`.
- Produces:
  - `RateRule(id int PK, card_id FK rate_card index, position int, kind choice("rule_kind", *KINDS), label str(80), params sa.JSON, formula str(500), after_mg bool default False)`. `RateCard.rules` is ordered by position, with cascade delete-orphan.
  - `RateCard` keeps `id, market, client_id, mode, effective_from, effective_to, currency, minimum_guarantee, mg_min_days, mg_min_orders, store` and its check constraints minus the fuel ones. It loses `fixed_salary` and `fuel_*`.
  - `PayoutLine` keeps `id, payout_id, client_id, rate_card_id, orders, days, mg_applied, amount`, and adds `rule_detail: sa.JSON` (a list of `{"label": str, "amount": "decimal string"}`). It loses `rate, base, fuel, fixed, incentives`.
  - `DailyOrders.figures: sa.JSON | None` (name → decimal string).
  - `@dataclass Result(parts: list[tuple[str, Decimal]], earned: Decimal, mg: Decimal, mg_applied: bool, payable: Decimal)`
  - `compute(card: RateCard, figures: Mapping[str, Decimal]) -> Result`: applies the Global Constraints line rule. Each rule's amount is `money(evaluate(...))`. A `FormulaError` propagates.
  - `figures(rider, client_id, start: date, end: date, days: int, share: Decimal) -> dict[str, Decimal]`, built from DailyOrders: `orders`, `hours` and the summed `figures`, plus the passed `days` and `share`.
  - `_build` passes `fixed_share` as `share`, then stores `rule_detail` from `Result.parts`.
  - `calculate`: on a `FormulaError`, call `db.session.rollback()` and return `f"{rider.full_name}: {client.name}, {rule label}: {error}"`. Wrap the per-rule evaluation so the rule label is known; a small `RuleError(label, error)` raised by `compute` is fine.
  - Migration `upgrade()`, in this order:
    1. `UPDATE payout_line SET rate_card_id = NULL`
    2. `DELETE FROM rate_incentive`, `rate_slab`, `rate_card`
    3. drop the `rate_slab` and `rate_incentive` tables
    4. drop the 5 card columns (batch mode), and the fuel check constraint by its real name (read `25b87e6e97c8_amnet_sheet.py`)
    5. drop the 5 line columns
    6. add `payout_line.rule_detail` and `daily_orders.figures`
    7. create `rate_rule`

    `downgrade()` reverses the schema, not the data.
  - `sample_card` in conftest builds the same invented card as rules. For biker: tiers on orders `300 8\n450 9\n10`, mode whole, then fuel_per_order 0.45. For cyclist: tiers `350 6.50\n500 7.25\n8`, mode whole. MG 3200/2400 with 24 days, as before. Use `ratecards.build` for the formulas.

- [ ] **Step 1: Rewrite the tests to the rule model.**
  - `test_calculator_on_the_sample_biker_card` keeps **its parametrized cases and expected `payable` and `mg_applied` values unchanged**. The fuel column becomes the "Fuel per order" part's amount (0 when the MG applies: assert the payable only, plus mg_applied).
  - Replace `card(...)` and `test_cards_with_one_band_or_none_and_other_shapes_load` with rule-based equivalents.
  - In `test_amnet.py`, `make_card`-style helpers build rules (fixed → `fixed`, incentives → `incentive`, slab → `per_order`). Keep each test's expected figures.
  - Add:
    - `test_mg_is_a_floor_against_penalties`: rules `orders * 10` and the formula `0 - 5000` (not after_mg); MG 3000, qualifies, orders 100. Payable is 3000.00.
    - `test_after_mg_penalty_cannot_go_below_mg`: earned 2000, MG 3000, after_mg formula `-500`. Payable is 3000.00 and mg_applied is True.
    - `test_incentive_on_top_of_mg`: earned 2000, MG 3000, incentive 200 qualifying. Payable is 3200.00.
    - `test_not_qualified_floor_is_zero`: days below `mg_min_days` with a penalty `-50` only. Payable is 0.00.
    - `test_share_cuts_fixed_for_unpaid_leave`: reuse the existing unpaid-leave test's expected figure.
    - `test_extra_figures_reach_formulas`: DailyOrders rows with `figures={"km": "40.5"}` and `{"km": "10"}` and a per_km 1.00 rule. The line is 50.50.
    - `test_formula_error_reports_and_writes_nothing` (Review Focus 2): a prior successful run leaves payouts. Then add a rule `orders / hours` with hours 0 and recalculate. The message names the rider, client and rule, and the earlier payouts still exist.
    - `test_rule_detail_snapshot`: the line's `rule_detail` labels and amounts match the rules.
- [ ] **Step 2: Run** `.venv/Scripts/python -m pytest tests/test_payouts.py tests/test_amnet.py -q`. Expected: failures on the new model.
- [ ] **Step 3: Implement** the models, the migration and the payouts changes.
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest -q`. Expected: everything passes, except tests skipped as described (listed in the report). Run the migration up and down against a scratch SQLite database: `SQLALCHEMY_DATABASE_URI=sqlite:///C:/Users/aadia/AppData/Local/Temp/claude/s/077169193200/scratchpad/m.db`, with `SECRET_KEY` (32+ chars) and `DATA_ENCRYPTION_KEY` set as the app requires; read `app/__init__.py`. Use `flask --app app db upgrade`, then `db downgrade b6d2e8f4a1c9`, then `db upgrade`. Expected: no errors.
- [ ] **Step 5: Commit** the listed files with the message `Rate cards are rules: migration, calculation and the MG floor`.

### Task 3: Extra figures in the orders import

**Files:**
- Modify: `app/imports.py` (the `orders` kind and `_orders`, plus header handling in `_read` or `run`)
- Test: `tests/test_amnet.py`, or a new `tests/test_imports_figures.py`

**Interfaces:**
- Consumes: `formulas.figure_name`, `DailyOrders.figures`.
- Produces:
  - The orders import accepts any extra columns beyond `rider, date, orders, client, hours`. Each becomes `figure_name(header)`.
  - **File-level refusal** (no rows saved, one problem naming the column or columns):
    - the name is None (reserved, a digit start, or empty)
    - two headers give the same name
    - a name equals `orders`, `days`, `hours` or `share`
  - **Per-row checks:** a value must be a number from 0 to 100000. An empty cell is skipped. A bad value fails that row only, with the existing per-row message style.
  - The row's figures are stored as `{name: str(Decimal)}`, or None when empty. Re-importing a day replaces its figures.
  - The `orders` template example row gains `"km": "42.5"`. The import page's help text for orders mentions "any other number column (km, tips…) can be used in rate card formulas". Find where that text lives.
  - The API path (`/api/v1`, kind orders) shares this code. Add one API test with a `km` column.

- [ ] **Step 1: Write the failing tests:**
  - `test_orders_import_keeps_extra_figures`
  - `test_orders_import_refuses_colliding_headers` (`KM,km`, Review Focus 1)
  - `test_orders_import_refuses_reserved_header` (`min`, `share`)
  - `test_orders_import_bad_figure_fails_that_row_only`
  - `test_api_orders_push_with_km`
- [ ] **Step 2: Run** the tests. Expected: fail.
- [ ] **Step 3: Implement.** Then check whether a manual "add or fix a day of orders" form exists for operators (grep `DailyOrders(` in `app/`). If one exists, add a `figures` text box (`km=42.5, tips=10`, parsed with the same rules). If none exists, write that in the report and do not build one; Task 5 handles it.
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest -q`. Expected: all pass, with the skips from Task 2 still present.
- [ ] **Step 5: Commit** with the message `Orders import keeps km and any other number column for rate card formulas`.

### Task 4: Rate card pages (new card, card page with rules, Try it)

**Files:**
- Modify: `app/forms.py` (RateCardForm, remove SlabForm/IncentiveForm and their row constants, add RuleForm, MgForm, TryForm), `app/operator.py` (the rate-card routes), `app/templates/operator/rate_card_new.html`, `app/templates/operator/rate_cards.html`, `app/templates/base.html` (only if the nav highlighting needs the new endpoint)
- Create: `app/templates/operator/rate_card.html`
- Test: `tests/test_payouts.py` (replace `test_rate_card_form_rules`, remove the Task 2 skips), new `tests/test_rate_card_pages.py`

**Interfaces:**
- Consumes: `ratecards.build`, `ratecards.describe`, `ratecards.KINDS`, `formulas.check`, `payouts.compute`, `_card_used_by_closed_month`.
- Produces:
  - **`RateCardForm`:** client, mode, store, effective_from, minimum_guarantee, mg_min_days, mg_min_orders.
    - On save, the existing succession logic (ending the previous card) stays.
    - The new card copies the previous card's rules (kind, label, params, formula, after_mg, position) when the previous card exists.
    - The form then redirects to the card page.
  - **`GET /operator/rate-cards/<uuid:card_id>`** (`operator.rate_card`) shows:
    - the card's facts
    - the rules: describe line, `<details>` with the formula, and up/down/delete forms
    - the "Add a rule" form
    - an MG edit form
    - the "Try it" form
    - a read-only notice when the card is used by a closed cycle (then no edit forms render)
  - **`POST /operator/rate-cards/<id>/rules`:**
    - `RuleForm(kind, label, rate, after, figure, tiers TextArea, mode radio, amount, per radio, min_orders, min_days, formula, after_mg checkbox)`
    - It validates via `build`, then `check`.
    - It refuses `fuel_stipend` unless `card.mode == "biker"`, with exactly "Only motorcyclists get a fuel stipend." (Review Focus 5)
    - An empty label defaults to the describe line, cut to 80 characters.
    - It re-renders the card page with errors (status 200) when invalid.
  - **`POST /operator/rate-cards/<id>/rules/<int:rule_id>/move`** (`direction=up|down`) and **`/delete`**.
  - **`POST /operator/rate-cards/<id>/mg`:** edits the MG amount and qualifying days and orders.
  - **`POST /operator/rate-cards/<id>/try`:** parses `orders=400, days=26, km=900, share=1` (a name must pass `figure_name` or be one of the four built-ins; the value must be a number). It renders the page with a table of each part, the guarantee step and the total from `payouts.compute`. A `FormulaError` shows as a message.
  - All the edit routes return 404 for other markets. When the card is used by a closed cycle, they redirect with a flash.
  - The rule add form shows every field grouped under the kind headings with plain labels. A small optional script that hides the groups not chosen is allowed, but the form must work without it.
  - `rate_cards.html` links each card to its page and shows its rule count. The old slab, fuel and incentive columns are removed.
  - Audit events: `rate_rule_added`, `rate_rule_moved`, `rate_rule_deleted`, `rate_card_mg_changed`, with detail `card=<id>`.

- [ ] **Step 1: Write the failing tests** (`client` fixture, operator logged in):
  - `test_new_card_then_add_every_preset_and_try_it`: a biker card; add per_order, tiers slab, per_km, fixed, fuel_per_order, fuel_stipend, incentive and formula. Then Try it with `orders=400, days=26, km=900, share=1`. Assert each rule's amount, and the total from the hand-worked figures, as text in the page.
  - `test_cyclist_card_refuses_fuel_stipend` (Review Focus 5): a crafted POST gets the exact message, and no rule is saved.
  - `test_bad_formula_shows_error_and_saves_nothing`: `2 ** 9`.
  - `test_rules_move_and_delete`.
  - `test_successor_copies_rules_and_closed_cycle_is_unchanged` (Review Focus 4): calculate and close a cycle on card A. Create card B for the same client and mode from a later date; it has A's rules. Edit B's rules. The closed payout's `rule_detail` and amount are unchanged, and A's page is read-only.
  - `test_card_pages_are_market_scoped`: a KSA card gives 404 on GET and on every POST.
  - `test_changes_are_audited`.
  - The replacement for `test_rate_card_form_rules`: the MG validation messages as the form now has them.
- [ ] **Step 2: Run** the tests. Expected: fail.
- [ ] **Step 3: Implement** the forms, routes and templates. Remove every `@pytest.mark.skip` added in Task 2, and make those tests pass against the new pages.
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest -q`. Expected: all pass, with no skips. Then `preview_start` the app (see `.claude/launch.json`, or create it from the README run command) and check `/operator/rate-cards` and a card page at 375 px and desktop widths: no horizontal page scroll.
- [ ] **Step 5: Commit** with the message `Rate card pages: rules from presets or formulas, MG, Try it, successor copies rules`.

### Task 5: Payslips, period page, seed and docs

**Files:**
- Modify: `app/templates/operator/period.html`, `app/templates/rider/home.html`, `app/templates/payslip.html`, `app/seed.py`, `docs/data-model.md`, `docs/open-questions.md` (#46; note the fuel review band was dropped), `README.md` (imports section: extra order columns), and the operator order-entry form if Task 3 reported there is none (add "Add or fix a day" on the period page: rider, client, date, orders, hours, figures)
- Test: `tests/test_payouts.py`

**Interfaces:**
- Consumes: `PayoutLine.rule_detail`, `ratecards.build`.
- Produces:
  - Each payout line shows the client name, orders, days, then each `rule_detail` entry (label: amount), then "Minimum guarantee applied" when `mg_applied`, then the amount. This applies to the operator period page, the rider home and the payslip. The rider home keeps its existing MG-qualification hint (it uses `rate_card.minimum_guarantee`, `mg_min_days` and `mg_min_orders`, which still exist).
  - Seed: the invented UAE cards rebuilt as rules (the same figures as `conftest.sample_card`, weekly cards at a quarter as before). The store card is rebuilt as `fixed` + `per_order`. One biker card also gets a `fuel_stipend` (day, 5.00) and a `per_km` (0.10 after 50). The sample `DailyOrders` get an invented `km` figure. Everything stays labelled as fake.
- [ ] **Step 1: Write the failing tests:**
  - `test_period_page_and_payslip_show_rule_lines` (operator and rider clients, after closing)
  - `test_seed_runs_and_every_card_has_rules`: invoke the seed through `app.test_cli_runner()`; read `app/seed.py` for the command name.
- [ ] **Step 2: Run** the tests. Expected: fail.
- [ ] **Step 3: Implement** the templates, seed, docs and the manual entry form if it's needed.
- [ ] **Step 4: Run** `.venv/Scripts/python -m pytest -q`. Expected: all pass. Seed a scratch database and preview the period page, the rider home and a payslip at 375 px. Take one screenshot for the report.
- [ ] **Step 5: Commit** with the message `Payslips and period page show each rule; seed and docs on the rule model`.
