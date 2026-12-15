# Modular rate cards: design

## Why

Operators supply riders to several delivery companies, and each company pays in its own way: per order, per km, in tiers, a guaranteed minimum, or something unusual. Today pay is a single typed-in salary (`app/payouts.py`), so operators can't express any of that. They want to **create rate cards**, **apply them to groups of riders**, and use preset rules for the common cases plus a formula for anything else.

## Goals

- An operator creates any number of rate cards in their market. A card is a list of rules.
- Preset rules: AED per order, AED per km, tiers, fixed monthly amount. Plus a **formula** rule for anything else.
- An operator creates groups of riders. A rider can be in any number of groups. Cards are applied to groups.
- A rider in several groups is paid by **every** card that reaches them, **added together**.
- Each month's orders, kilometres and any other figures come in by **CSV per company** or are **typed in or corrected by the operator**.
- Riders see, for closed months, which card and rule each part of their pay came from.

## Non-goals

- Riders entering their own figures.
- Daily figures. Figures are per rider, per company, per month.
- Keeping old versions of a card. Closed months keep the amounts they were paid; editing a card only changes open months.
- Approval workflows and currencies other than AED.

## Anti-goals (failure even if it works)

- A formula box that can run code or hang the server.
- The same orders paid twice because a rider is in two groups.
- A closed month's pay changing after a card edit.
- Presets and formulas giving different answers for the same rule.

## Approaches considered

- **A. Presets generate formulas, and one engine runs them (chosen).** Each preset is a form that writes a formula, so there's one engine and one set of tests, and the operator can see the formula behind any preset.
- B. Presets as separate code, with formulas on the side. Rejected: two engines that can disagree, and every new preset needs code.
- C. Formulas only, with an examples page. Rejected: too hard for operators who don't think in formulas.

## Data

New tables, all scoped to a market like the rest of the app:

- `company`: (market, name), unique per market. Examples: Talabat, Noon.
- `rider_group`: (market, name), unique per market.
- `rider_group_member`: (group_id, rider_id), primary key on both.
- `rate_card`: market, name, `company_id` (nullable: a card with no company, such as a night bonus or a group salary), `minimum` (nullable money: the card pays at least this if the rider had any figures for its company, or always if the card has no company).
- `rate_card_rule`: card_id, position, kind (`per_order` | `per_km` | `tiers` | `fixed` | `formula`), label, `params` (JSON: the preset form's inputs), `formula` (text: what the engine runs; generated for presets, typed for `formula`).
- `rate_card_group`: (card_id, group_id). A card can be applied to many groups, and a group can have many cards.
- `activity`: period_id, rider_id, company_id, `figures` (JSON of name → number, e.g. `{"orders": 412, "km": 980.5, "hours": 160}`), source (`import` | `manual`), updated_at. Unique on (period, rider, company).
- `payout_line`: payout_id, card name, rule label, amount. A snapshot, so later card edits never change a closed payout.

`Rider.salary`, the salary period and the onboarding-cost recovery stay as they are. See "Salary" below.

## The formula engine

- Allowed: numbers; figure names (`orders`, `km`, or any CSV column name made into a lowercase identifier); `+ - * /`; brackets; comparisons; `and`/`or`/`not`; and the functions `min`, `max`, `round(x, n)`, `floor`, `ceil`, `if(condition, then, else)`.
- Not allowed: everything else, including `**`, attribute access, subscripts, lambdas and other names. Parsed with Python's `ast` module and walked against this allow-list. No `eval`, no new dependency.
- Arithmetic uses `Decimal`. A figure missing from that month counts as 0. A formula is at most 500 characters.
- Checked on save: it must parse, and it must evaluate without error on sample figures. The operator sees the error inline.
- Division by zero or another failure during a run stops that month's calculation with a message naming the rider, card and rule. Nothing is half-written.

### What the presets generate

| Preset | Form | Formula |
|---|---|---|
| Per order | rate | `orders * 5` |
| Per km | rate, optional "after the first N km" | `max(0, km - 100) * 0.5` |
| Tiers | figure (orders or km), rows of (up to, rate), and a mode choice | see below |
| Fixed | amount | `3000` |
| Formula | free text | as typed |

The operator chooses the tier mode on each tiers rule (decided by the operator, not fixed by the app):

- **Each slab at its own rate** (like tax brackets): `min(orders, 300) * 5 + max(0, orders - 300) * 6`
- **Whole amount at the tier reached**: `if(orders > 300, orders * 6, orders * 5)`, with nested `if`s when there are more tiers.

The form describes each mode in plain words with a worked example ("400 orders pays …").

## How a month is calculated

This rebuilds an open period, replacing `payouts.calculate`. For each active rider in the market:

1. Find their cards: every card applied to any group they're in. **A card reached through two groups counts once.**
2. For each card, take the figures from the rider's `activity` row for the card's company. A card with no company sees the sum of the rider's figures across all companies.
3. The card total is the sum of its rules, raised to `minimum` where that applies and **floored at 0**. Write one `payout_line` per rule.
4. Gross = the monthly salary (if any) + the sum of the card totals. The recovery deduction and net work as today.

A rider with no salary, no cards and no figures gets no payout, as now. Closed periods refuse recalculation, as now.

## Salary

In the conversation I proposed turning each rider's salary into a card. Writing it up showed that would need one group per rider just to carry one number. Instead, **the salary field stays** and appears as a "Salary" line in the breakdown, while the Fixed preset covers salaries shared by a whole group. **This changes what was discussed; please check it.**

## Getting figures in

- **CSV per company.** The operator picks a company and a month, then uploads a file. The header must contain `rider_email`. Every other column must be numeric and becomes a figure (`orders`, `km` and so on). Reuse the old import's safety rules (commit `db43638`): UTF-8 only, 2 MB cap, riders matched by login email within the operator's markets, problems listed per line, closed months refused. A file replaces that company's rows **for the riders it lists**, and leaves other riders' rows, including manual ones, alone.
- **Manual.** On the period page, the operator can add or edit a rider's figures for a company. The row is marked `manual`.

## Screens (operator, must work on desktop and phone)

- **Rate cards:** a list, plus an editor with name, company, minimum and rules. Add a rule from the preset list; a "Show formula" link on each preset; a formula rule with a text box and a live "with orders = 400, km = 900 this pays …" preview using sample figures.
- **Groups:** a list, a group page with members (add or remove riders) and the cards applied to it. The rider page lists the rider's groups.
- **Companies:** managed inline from the card editor and the import form (just a name).
- **Pay / period:** the import form gains a company picker. Each payout shows its per-card lines.
- **Rider view:** closed months show each line (card, rule, amount), then deductions, then net.

All card, group and figure changes go through the existing `audit()`.

## Left to the builder

Template layout and wording, following the existing operator pages and DESIGN.md; migration ordering; the sample figures used for checking and previewing; updating the seed with a placeholder card labelled as such, `docs/data-model.md`, and open question #14; and tests (the engine allow-list and edge cases, tiers, dedupe across groups, minimum and floor, import replacement scope, closed-period refusal).
