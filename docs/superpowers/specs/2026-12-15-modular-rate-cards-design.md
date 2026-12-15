# Modular rate cards: design (v3)

**History.**
- v1 was written for the older salary-only code.
- v2 added rules beside the merged AMNET card's fixed fields.
- **v3 (this one)** replaces the fixed card layout entirely. A card is a client, mode, store, in-force dates, a minimum guarantee, and an ordered list of rules. No real cards exist, so there's nothing to keep compatible.

## Why

Operators supply riders to several clients, and each client pays in its own way. The merged AMNET card had a fixed shape: order slabs, MG, fuel, fixed salary and incentives. Operators want cards that are **modular**. They build a card from ready-made pieces, add a formula for anything unusual, and see the formula behind every piece.

## Decided in conversation

- **A group is a client.** Operators create clients and link riders to them (`RiderClient`), and that link decides which card applies. There is no separate group entity.
- **A rider working for several clients is paid by each client's card, added together.** This means one `PayoutLine` per client, as now.
- **Presets write formulas, and one engine runs them.**
- **Tiers: the operator chooses the mode.** Either each band pays its own rate, or the whole cycle is paid at the band reached.
- **Figures come in by CSV or the API, or are typed in by the operator.** Riders don't enter their own.
- **A client's pay never goes below the rider's minimum guarantee.** Rules and penalties can't take it under.
- **All existing rate cards are removed,** and the fixed card fields go with them (none are in real use).

## Goals

- A card is: client, mode, store (optional), in force from/to, the **minimum guarantee** (amount, days to qualify, orders to qualify), and an ordered list of **rules**.
- Rule presets: **per order**, **tiers** (on any figure, either mode), **per km**, **fixed amount** (cut for unpaid leave), **fuel per order**, **fuel stipend** (motorcyclist cards only: a set amount a cycle, cut for unpaid leave, or an amount per day present), **incentive**, and **formula**. Adding a fuel stipend to a cyclist card is refused with "Only motorcyclists get a fuel stipend."
- The order import (CSV and `/api/v1`) accepts **km** and any other numeric column per day.
- The card page has a "Try it" box. The period page and the rider payslip show what each rule paid.

## Non-goals

- A separate rider-groups feature.
- The fuel price review band (`fuel_review_floor`/`ceiling`). It was a reminder only, with no effect on pay; dropped.
- "Fuel as a percentage of the order rate" as its own preset. A formula covers it.
- Editing a card once a closed cycle or a locked settlement has used it. The existing rule stands: start a new card from a date.

## Anti-goals

- A formula box that can run code or hang the server.
- A client's pay below the minimum guarantee for a rider who qualifies for it.
- A closed cycle's payslip changing after any card edit.

## Approaches considered

- **The whole card becomes rules (chosen).** Every pay piece is a rule run by one engine, with the MG as the card's floor. v2 rejected this to avoid migrating live cards; there are none, so the uniform design wins.
- Rules beside the fixed fields (v2). That keeps two ways to pay, such as a fixed-field slab and a tiers rule, for no benefit now.
- A parallel rate-card system (v1). It duplicates clients, cards and lines.

## The formula engine (`app/formulas.py`)

- Allowed: numbers, figure names, `+ - * /`, brackets, comparisons, `and or not`, and `min max round(x, n) floor ceil if(cond, then, else)`. Nothing else: no `**`, attributes, subscripts, keywords or other names. It is parsed with Python's `ast` against an allow-list. No `eval`, and no new dependency.
- It uses `Decimal`. A missing figure counts as 0. Formulas are at most 500 characters.
- On save, a formula is checked for parse errors, the allow-list and function argument counts. It isn't evaluated, because sample values would falsely reject formulas such as `orders / (km - 1)`.
- A failure at calculation time (such as dividing by zero) stops the cycle's calculation with a message naming the rider, client, card and rule. Nothing is written.

## Figures

The figures for one rider, one client and one cycle are what rules read:

| Name | Meaning |
|---|---|
| `orders` | sum of `DailyOrders.orders` |
| `days` | days present plus paid leave, capped at the cycle length (as the MG uses today) |
| `hours` | sum of `DailyOrders.hours` |
| `share` | the part of the cycle earned for fixed pay: today's `fixed_share`, the worked share minus unpaid leave (0 to 1) |
| `km` and any extra column | sum of `DailyOrders.figures` |

- **Storage:** `DailyOrders` gains `figures` (JSON of name to decimal string, nullable).
- **Import:** the orders import accepts optional extra numeric columns beyond `rider, date, orders, client, hours`. Each header is made into a figure name (lowercase, non-alphanumerics become `_`). A header that is empty, starts with a digit, is a function name or keyword, or collides with another header or with `orders`, `days`, `hours` or `share` makes the import refuse the whole file, naming the column. Values must be numbers of 0 or more; an empty cell is skipped.
- **Typing figures in:** this uses the existing per-day orders entry if there is one. If there isn't, add an "Add or fix a day" form (rider, client, date, orders, hours, figures as `km=42.5, tips=10`) on the period page.

## Rules

`RateRule`: `card_id`, `position`, `kind`, `label`, `params` (JSON: the form's inputs), `formula` (what the engine runs), `after_mg` (bool).

| Preset | Form | Formula | after_mg |
|---|---|---|---|
| Per order | rate | `orders * 5` | no |
| Tiers | figure (any name, default `orders`), bands (up to, rate), mode | slab: `min(x, 300) * 5 + max(0, x - 300) * 6`; whole: `if(x <= 300, x * 5, x * 6)` (nested for more bands) | no |
| Per km | rate, optional "after the first N km" | `km * 0.5` or `max(0, km - 100) * 0.5` | no |
| Fixed amount | amount a cycle | `3000 * share` | no |
| Fuel per order | amount | `orders * 0.25` | no |
| Fuel stipend (motorcyclist cards only) | amount, and "a cycle" or "a day present" | `400 * share` or `days * 15` | no |
| Incentive | amount, minimum orders, minimum days | `if(orders >= 500 and days >= 24, 200, 0)` | **yes** |
| Formula | free text, plus a "Pay on top of the minimum guarantee" checkbox | as typed | operator's choice |

## How one client's line is worked out

1. `earned` is the sum of the rules where `after_mg` is false.
2. `mg` is the card's minimum guarantee if the rider qualifies (`days >= mg_min_days` and, if set, `orders >= mg_min_orders`). Otherwise it's 0.
3. `line = max(earned, mg) + sum(rules where after_mg is true)`.
4. `line = max(line, mg, 0)`. **No rule, penalty or incentive takes the line below the guarantee** for a qualifying rider, nor below 0 for anyone.
5. `mg_applied` is true when the guarantee raised the line.

`PayoutLine` keeps `client_id`, `rate_card_id`, `orders`, `days`, `mg_applied` and `amount`. It drops `rate`, `base`, `fuel`, `fixed` and `incentives`, and gains `rule_detail` (JSON list of `{label, amount}`), so closed payslips never change.

## Data changes (one migration)

- Delete every `rate_card` row (with its slabs and incentives), and null `payout_line.rate_card_id`.
- Drop the `rate_slab` and `rate_incentive` tables.
- Drop the `rate_card` columns `fixed_salary`, `fuel_type`, `fuel_value`, `fuel_review_floor` and `fuel_review_ceiling`. Keep `minimum_guarantee`, `mg_min_days` and `mg_min_orders`.
- Drop the five `payout_line` columns listed above, and add `rule_detail`.
- Add `rate_rule` and `daily_orders.figures`.
- Existing payout lines keep their amounts. Their old breakdown is lost, which is accepted because there are no real payouts.

## Screens

- **New card form:** client, mode, store, in force from, MG amount and qualifying rules. On save it goes to the card page. When the card takes over from a previous card (same client, mode and store), it **copies that card's rules**.
- **Card page** (`GET /operator/rate-cards/<id>`):
  - Shows the MG and the rules, each with a plain-English line ("AED 5 per order", "Orders: up to 300 at AED 5, then AED 6 (each band at its own rate)", "Incentive: AED 200 at 500 orders and 24 days, on top of the guarantee") and a "Show formula" disclosure.
  - While unused by a closed cycle or locked settlement, the operator can add, reorder and delete rules and edit the MG. After that it is read-only, with the existing "start a new card" hint.
  - "Try it" (`orders=400, days=26, km=900, share=1`) shows each rule's amount, the guarantee step and the line total.
- **Rate cards list:** each card links to its page and shows its rule count.
- **Period page and rider payslip** (`rider/home.html`, `payslip.html`): each client line lists its rule amounts and whether the guarantee applied.
- **Orders import page and template:** mention the optional extra columns.

## Left to the builder

Template wording and layout following DESIGN.md; how the rule add-form shows only the chosen kind's fields (server-rendered, no JS required); migration details; the seed (rewrite the fake cards as rule-based cards using each preset at least once, and give the sample orders `km`); updating `tests/test_payouts.py`, `tests/test_amnet.py` and `tests/conftest.py` to the rule model; and `docs/data-model.md`, `docs/open-questions.md` (#46 and the fuel band) and the README imports section.

The tests cover:
- the engine's allow-list and edge cases
- every preset
- both tier modes
- the guarantee floor against penalties and after-guarantee rules
- `share` with unpaid leave
- import header rules
- a closed cycle's lines staying fixed after a new card copies and edits the rules
