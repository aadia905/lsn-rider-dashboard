# To do — pick up here

State on 16 Dec 2026: `main` pushed, **370 tests pass** (`.venv/Scripts/python -m pytest -q`).

Done and merged: modular rate cards (rule presets incl. fuel stipend, formulas, MG floor, Try it, add/fix a day — spec `docs/superpowers/specs/2026-12-15-modular-rate-cards-design.md`), and every round-1 audit finding (money, security, UX, backend, workflows). Also done since: shifts default to 10 hours with an optional operator-set end (roster page and import); rate cards are **named** and the name is the group (no Clients page; Paid and billing rate on the card form, Name settings on the card page; a name paid in a closed cycle can't be renamed); market number-plate formats. Migration head: `f4b2d8e6a1c7` (shift end).

## 1. Fix round-2 audit findings (verified, none Critical)
Full detail with file:line and repro steps in `docs/audit/`. Fix with a failing test first each time.

**Documents** — `docs/audit/round2-documents.md`
- [ ] 1 Labour contract unlock 500s on an already-protected or corrupt PDF (catch it, tell the rider to ask the operator; validate PDFs on upload)
- [ ] 2 Imported documents set `verified_by` but not `verified_at`, so a rider upload replaces them unreviewed (set `verified_at` on import; reopens round-1 "pending document" fix)
- [ ] 3 Exited/inactive/absconded riders still get expiry alerts and sit on the expiring board and counts
- [ ] 4–10 Minor: history says "Expired" on pending/turned-down; turned-down notice sticks after re-upload; KSA licence vs Iqama dead end; >6 MB upload gets the generic error page; no way to remove a document; operator upload silently drops a rider's pending upload; unlock limiter per IP and counts successes

**Fleet** — `docs/audit/round2-fleet.md`
- [ ] 1 Fine attribution mixes UTC (vehicle page handover) and local time (fines, CSV) — up to 4 h wrong at every handover
- [ ] 2 Reassigning a fine after it was deducted double-charges; waiving/upholding after deduction never refunds
- [ ] 3 A dispute/charge/waive doesn't recalculate open payouts (close now recalculates first, but the rider's estimate is stale until then)
- [ ] 4 Service recorded without an odometer reading leaves the bike "overdue by distance"
- [ ] 5–11 Minor: handover instant matches two rows; no way to correct assignment history; closing one accident reactivates a rider with another open; rider-owned/unknown-owner plate rename; disputed fines count toward the rule block; claims/damage consistency; smaller items

**People** — `docs/audit/round2-people.md`
- [ ] 1 Closing a task twice ("recover as loan") creates two loans — check the task is still open
- [ ] 2 Riders CSV import can set an exited/absconded rider back to active (block and disabled login remain)
- [ ] 3 Absconding list flags riders on approved leave and new riders with no deployment date
- [ ] 4 Editing a rider writes one store to every client link (changes which rate card applies)
- [ ] 5 Changing a rider's market leaves staff ID, documents and vehicle in the old market
- [ ] 6 Overlapping leave is summed (32 paid days in a 21-day window) — affects MG days
- [ ] 7 Settings accept `advance_percent=500`, `absconding_days=0`, `location_days=0` — add bounds
- [ ] 8–18 Minor: see the file (count bar vs dashboard, 28-decimal hours, exited riders can still log in, performance page, stale leave deletes past shifts, block overwrites absconding reason, exit date bounds, UAE dates for KSA, task owner dropdown, leave cancel/duplicates, import `clients` column unlinks)

## 2. Finish two round-2 audits (cut off by the usage limit)
Read-only audits; rules in `docs/audit/AUDITOR-RULES.md`; write findings to `docs/audit/round2-<name>.md`, then fix them.
- [ ] **Keyboard and contrast**: keyboard-only main flows, `:focus-visible`, skip link, contrast ratios vs DESIGN.md, 200% zoom, reduced motion, 375 px of unlock/login/password/team/settings/imports/integrations/bank/close/override/accident pages. The partial run saw **a 500 on the rider home** on a seeded scratch DB — reproduce that first.
- [ ] **Robustness**: fuzz every POST/route from `app.url_map` for 500s (operator and rider, other-market ids, missing CSRF); double-submit (new rider, loan, approvals, close, bank file, settle, add rule, import); malformed CSVs (BOM, delimiter, quoted newlines, duplicate headers, 100k rows); dependency advisories in requirements.txt.

## 3. Small leftovers
- [ ] Refusal flashes without the `"error"` category now show as the blue "ok" notice: add `, "error"` in `app/ops_money.py`, `app/ops_people.py`, `app/ops_fleet.py` (grep `flash(` for refusals). Also show CSRF errors in the `error_summary` macro (`app/templates/_macros.html`).
- [ ] Rate card "Try it" result (`app/operator.py` try_card, `operator/rate_card.html`) doesn't show the "Minimum guarantee top-up" / "Floored at 0" line, so its rows don't add up.
- [ ] Generic table captions: `operator/rider.html` "Vehicle", `operator/expiring.html` "Expiring".
- [ ] Policy audit-flood counter dict (`app/policy.py`) is never pruned.
- [ ] Document reject restores the newest superseded doc, which can be an unverified upload (`app/operator.py` reject path).

## 4. Not verified yet
- [ ] Run migrations `d9f3a7b25e61` (scopes, pending documents, per-market fine numbers) and `e1a9c4d7b302` on **PostgreSQL**: upgrade, downgrade base, upgrade, `flask db check`. Downgrade of `d9f3a7b25e61` fails if two markets share a fine number.
- [ ] Production `.env`: set `PROXY_HOPS=1` behind the proxy (otherwise the login limit is shared by everyone) and `HSTS=true` behind HTTPS — see README.

## Decisions to confirm with the boss
- Paid leave counts toward the minimum guarantee of one client only (the one worked most that cycle).
- A rate card starting mid-cycle covers that whole cycle when no card was in force on day 1.
- Recurring deductions (accommodation, SIM) are taken once a calendar month.
- Recoveries need a second operator and can't exceed what's owed; they pay the oldest debt first.
- Riders with closed pay can't be deleted (mark exited instead). Absconded riders are paid only through final settlement.
- No minimum-guarantee proration on a mid-cycle exit.
