# Modular rate cards: design (v2, on the merged AMNET pay system)

v1 of this design was written for the older salary-only code. Main has since merged the AMNET pay system (`ab6de70`): clients, rider–client links, per-client rate cards with slabs, minimum guarantee (MG), fuel, fixed salary and incentives, daily order imports, and one payout line per client. v2 builds on that and replaces v1.

## Why

Operators supply riders to several clients, and each client pays in its own way. The merged card has a fixed shape: order slabs paid "whole cycle at the band reached", MG, fuel, fixed salary and incentives. Operators can't pay per km, use slabs where each band pays its own rate, or express anything unusual. They want cards that are **modular**: the common pieces ready-made, plus a formula for anything else.

## Decided in conversation

- **A group is a client.** Operators already create clients and link riders to them (`RiderClient`), and that link decides which card applies. There is no separate group entity.
- **A rider working for several clients is paid by each client's card, added together.** The merged system already works this way: one `PayoutLine` per client.
- **Presets write formulas, and one engine runs them** (approach A). Each preset is a form that writes a formula, so there's a single engine, and the operator can see the formula behind any preset.
- **Tiers: the operator chooses the mode.** Either each band pays its own rate, or the whole cycle is paid at the band reached.
- **Figures come in by CSV, or are typed in by the operator.** Riders don't enter their own.

## Goals

- Add rules to a rate card: **per km**, **tiers on any figure** (either mode), and **formula**.
- Let the existing order slabs use either mode. Today's behaviour, the whole cycle at the band reached, stays the default.
- The order import (CSV and `/api/v1`) accepts **km** and any other numeric column per day, so formulas can use them.
- The payout line, the operator's period page and the rider's payslip show what each rule paid.
- A "Try it" box on the card shows what the card would pay for figures the operator types in.

## Non-goals

- A separate rider-groups feature (a group is a client).
- Converting the existing fixed fields (MG, fuel, fixed salary, incentives) into rules. They stay as they are and act as the built-in presets.
- Editing a card once a closed month or a locked settlement has used it. The existing rule stands: start a new card from a date.

## Anti-goals

- A formula box that can run code or hang the server.
- Any change to what existing cards pay. Every card without rules, and in the default slab mode, must give exactly today's figures.
- A closed month's payslip changing after a card edit.

## Constraints

- Builds on `app/payouts.py` (`compute`, `_build`), `RateCard`/`RateSlab`/`RateIncentive`, `DailyOrders`, `app/imports.py` (`_orders`), and the card pages in `app/operator.py`.
- Money is `Decimal`, and amounts are rounded with `payouts.money`. Everything is scoped to the operator's markets. Changes are audited with `audit()`. Every page works on phone and desktop.
- Weekly and monthly cycles both work: "the cycle" below means either.

## Approaches considered

- **Rules added to the existing card (chosen).** Keep the merged fields and add an ordered list of rules run by the formula engine. Existing cards and paid months are untouched, and the diff is small.
- Convert the whole card into rules. This would be the most uniform, but it rewrites working pay maths and migrates every card for no gain to operators.
- A parallel rate-card system (v1). Rejected: it duplicates clients, cards and payout lines that now exist.

## The formula engine (`app/formulas.py`, unchanged from v1)

- Allowed: numbers, figure names, `+ - * /`, brackets, comparisons, `and or not`, and `min max round(x, n) floor ceil if(cond, then, else)`. Nothing else: no `**`, attributes, subscripts, keywords or other names. It is parsed with Python's `ast` against an allow-list. No `eval`, and no new dependency.
- It uses `Decimal` arithmetic. A missing figure counts as 0. Formulas are at most 500 characters.
- On save, a formula is checked for parse errors, the allow-list and function argument counts. It isn't evaluated, because sample values would falsely reject formulas such as `orders / (km - 1)`.
- If it divides by zero or fails at calculation time, the cycle's calculation stops with a message naming the rider, client, card and rule, and nothing is written.

## Figures

The figures for one rider, one client and one cycle are what formulas and tiers read:

| Name | Meaning |
|---|---|
| `orders` | sum of `DailyOrders.orders` (as today) |
| `days` | days present plus paid leave, capped at the cycle length (the same `days` the MG uses) |
| `hours` | sum of `DailyOrders.hours` |
| `km` and any extra column | sum of the extra figures on `DailyOrders` |
| `rate` | the order-slab rate reached (0 with no slabs) |

- **Storage:** `DailyOrders` gains `figures` (JSON of name to decimal string, nullable).
- **Import:** the orders import accepts optional extra numeric columns beyond `rider, date, orders, client, hours`. Each header is made into a figure name (lowercase, non-alphanumerics become `_`). A header that is empty, starts with a digit, is a function name or a keyword, or collides with another header or with `orders`, `days`, `hours` or `rate` makes the import refuse the whole file, naming the column. Values must be numbers of 0 or more; an empty cell is skipped.
- **Typing figures in:** this uses the existing per-day orders entry if there is one. If there isn't, the builder adds a small "Add or fix a day" form (rider, client, date, orders, hours, figures as `km=42.5, tips=10`) on the period page.

## Rules on a card

`RateRule`: `card_id`, `position`, `kind` (`per_km` | `tiers` | `formula`), `label`, `params` (JSON: the form's inputs), `formula` (the text the engine runs).

| Preset | Form | Formula |
|---|---|---|
| Per km | rate, optional "after the first N km" | `km * 0.5` or `max(0, km - 100) * 0.5` |
| Tiers | figure (any figure name), bands (up to, rate), mode | slab: `min(x, 300) * 5 + max(0, x - 300) * 6`; whole: `if(x <= 300, x * 5, x * 6)` (nested for more bands) |
| Formula | free text | as typed |

- `RateCard.slab_mode`: `whole` (default, today's behaviour) or `slab`. In `slab` mode, `base` is the sum of each band's orders times that band's rate, and `rate` (for fuel percent and the formula figure) is the top band reached.
- **Where rules count:** the rules total is added to earnings **before** the MG check, together with `fixed + base + fuel`. So rule earnings count towards the guarantee, and if the MG applies it replaces them, with no fuel on top, as today. Incentives are still added after.
- **Negative results:** a rule may come out negative (a penalty), but the line's amount is never below 0.
- **Snapshot:** `PayoutLine` gains `rules` (Money, the total) and `rule_detail` (JSON list of `{label, amount}`), so closed payslips never change.

## Screens

- **Card page** (new, `GET /operator/rate-cards/<id>`): the card's existing figures, the slab mode, and the rules, each with a plain-English line and a "Show formula" disclosure.
  - While no closed month or locked settlement has used the card (`_card_used_by_closed_month`), the operator can add, reorder and delete rules and change the slab mode. After that the page is read-only, with the existing hint to start a new card.
  - It has a "Try it" form (`orders=400, days=26, km=900`) that shows each part (base, fuel, fixed, each rule, MG, incentives) and the line total.
- **New card form:** gains the slab mode. When the new card takes over from a previous card (same client, mode and store), it **copies that card's rules**, so operators don't retype them.
- **Rate cards list:** each card links to its page and shows a rule count.
- **Period page and rider payslip:** each client line lists its rule amounts under the orders and days.
- **Orders import page/template:** mentions the optional extra columns (`km`, and so on).

## Left to the builder

Template wording and layout following DESIGN.md; migration details; how the rule add-form shows only the fields for the chosen kind (server-rendered, no JS required); seed data (one seeded card gets a per-km rule and the sample orders get `km`, all fake); updating `docs/data-model.md`, `docs/open-questions.md` and the README imports section; and tests. The tests cover:
- the engine's allow-list and edge cases
- both slab modes, on order slabs and on tier rules
- rules before the MG
- the negative floor
- every existing payout test still passing unchanged
- import header rules
- a closed month's lines staying fixed after editing a new card
