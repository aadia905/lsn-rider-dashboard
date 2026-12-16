# Round 2: fleet audit (vehicles, assignments, fines, damage, incidents, claims, exit return)

Probed with a throwaway pytest (in-memory SQLite) against `app/ops_fleet.py`, `app/models.py::assign_vehicle`, `app/imports.py`, `app/rider.py`, `app/ledger.py`. No salik/toll feature exists in the code (nothing to audit).

## Important

### 1. Fine attribution mixes UTC and local time (up to 4 h wrong at every handover)
- `app/models.py:838-848` `assign_vehicle` stamps `start_at`/`end_at` with `utcnow()` (UTC). Fines (`app/imports.py:413-417`, `app/ops_fleet.py:71-75` lookup form) take a bare wall-clock `offence_at` ("2026-12-01 14:20") and compare it with those UTC stamps, no zone. The assignments CSV (`imports.py:299`) is also bare local time. The locations import (`imports.py:451`) explicitly refuses zone-less times for exactly this reason; fines/assignments don't.
- Repro: rider A hands the bike to B through the vehicle page at 14:00 Dubai (stored 10:00). A fine at 12:00 Dubai (08:00 UTC... i.e. A's time) is compared as "12:00" > B's start "10:00", so it is charged to B. Window: 4 h UAE, 3 h KSA, around every handover done in the UI. Rows imported through the CSV are local time, so the same vehicle has history in two clocks.
- Impact: wrong rider charged, silently ("charged" status, deducted from pay).
- Fix: store/compare assignments in market local time (convert `utcnow()` with `MARKET_TZ[asset.market]` in `assign_vehicle`), or require offsets on fines and assignments CSV like locations and convert to UTC.

### 2. Reassigning a fine after it was deducted double-charges; waiving it never gives the money back
- `app/ops_fleet.py:46-65` `fine()` accepts a fine in any status (the page is reachable from the fines list and the rider page for charged/waived rows). It sets `row.rider_id` to the picked rider and flips status with no regard to what was already taken.
- `ledger._balances_chunk` keys "taken" by (rider, `fine:<id>`), so the new rider owes the full fine while the first rider's deduction in a closed payout stays.
- Repro (probed): fine F1 300 charged to A, A's closed payout has a 300 deduction `fine:<id>`. Operator POSTs `/operator/fines/<id>` with `rider=B, charge=1` -> A balance 0, B owes 300. Then POST `waive=1` -> fine "waived", B owes nothing, A's 300 is still gone with no credit, no liability row, no flag anywhere.
- Same hole when a rider's dispute is upheld ("Not me" is offered on fines already fully deducted, `rider/home.html:91`) and the operator waives: the rider is never repaid and nothing tells the operator the fine had been taken.
- Fix: on `fine()`, refuse to change rider/status when `ledger` shows amounts taken against `fine:<id>` unless the operator records a refund (negative deduction / "credit" source), and show "already taken: X" on `fine.html`. At least guard charge->charge reassignment.

### 3. A rider dispute doesn't stop the deduction until someone recalculates
- `app/rider.py:209-212` sets status "disputed" and promises "The fine isn't deducted while your operator looks at it" (also `rider/home.html:91`). It does not touch payouts. The open payout keeps its `PayoutDeduction` for the fine until the daily job or an operator runs recalculation (`operator.py:589, 688`); `payouts.close` (`payouts.py:246`) just stamps `closed_at` without recomputing. Likewise the operator's charge/waive on `fine()` only flashes "Recalculate open cycles to update deductions."
- Repro: charged fine deducted in an open payout -> rider disputes -> operator closes the period before the next recalc -> the "disputed" fine is deducted for good, and per finding 2 never returned.
- Fix: call `payouts.calculate` for the rider's open periods (as the other ledger-changing paths should) on dispute, on fine decision, or have `close()` recalculate first.

### 4. Service recorded without an odometer reading leaves the bike "overdue by distance"
- `app/operator.py:1088-1089` (`record_service`): `asset.last_service_km = form.km.data if form.km.data is not None else asset.last_service_km`. `km` is optional on `ServiceForm`.
- Repro (probed): odometer 15000, last_service_km 10000, interval 3000. Record a service today with no km -> `km_to_service` = -2000, `service_overdue()` True. The just-serviced bike stays flagged overdue (alerts/tasks/roster block via service logic) until someone fixes odometer fields, and `last_service_km` can't be edited on the asset form (`AssetForm` has no field for it).
- Fix: when a service is recorded without km, use `asset.odometer_km` as `last_service_km` (or make km required for services); add `last_service_km` to the asset form.

## Minor

### 5. Handover instant matches two assignment rows
- `assign_vehicle` closes A's row and opens B's with the same `now` (probed: A end == B start to the microsecond). Lookup (`ops_fleet.py:75`) and import (`imports.py:415`) use inclusive `<= at <= end` with `limit(1)` and no `ORDER BY`, so a fine at exactly that moment is attributed arbitrarily. Use `end_at > at` (half-open) and order by `start_at desc`. The assignments importer flags touching periods as overlap (`imports.py:310-312`, `>=`), so clean back-to-back history (A to 10:00, B from 10:00) can't be loaded either.

### 6. There is no way to correct assignment history
- No page edits or deletes a `VehicleAssignment`; only the CSV adds rows, and it refuses overlaps with the open row. A wrong assignment click, or a vehicle returned physically on the 3rd but ticked on the 10th, leaves every fine in between on the wrong rider. Exit return (`ops_people.py:317-321`) also closes with `utcnow()`, not the exit/return date, so fines after the rider left but before the operator ticks "Vehicle returned" go to the leaver. Unmatched fines are not re-matched when history is added later (`imports.py:408-420`), each must be charged by hand. Suggest an operator "edit handover time" action, and a "re-match unmatched fines" button.

### 7. Closing one accident reactivates a rider with another open accident
- `ops_fleet.py:191-193`: closing any incident sets `on_hold` -> `active` and the asset `in_repair` -> `active` without checking other open incidents (probed: two open incidents, closing the first closes only that one; code then flips rider/vehicle). Check `Incident.status == "open"` for the same rider/asset before releasing.

### 8. Rider-added or imported-without-owner vehicles can be renamed by the rider
- `rider.py:221-243`: only owner `lsn`/`partner` is locked. Owner `unknown` (default of the vehicles CSV when `owner` is omitted, `imports.py:283-285`) lets the rider change the plate, so the fines CSV then fails "no vehicle in your markets has that plate" for the real plate and the fine can't be loaded or matched. Round 1 I3 covered only lsn/partner.

### 9. Disputed fines still count toward the rule block (and its penalty)
- `workflows.py:152`: `status != "waived"` includes "disputed". A rider contesting "not me" fines is still blocked and fined (`Penalty` row, deducted) by `apply_block_rules`. Exclude disputed (and unmatched, already excluded) until decided.

### 10. Claims and damage have no consistency checks
- `forms.py:392-398` `ClaimForm`: `settled_amount` and `rider_recovery` can exceed `claim_amount`; status can go approved -> filed after money was taken; claim number not unique; several claims per incident. Nothing links a claim's `rider_recovery` to a `DamageCharge` for the same incident, so one repair can be recovered twice (damage chargeable + claim share). `rider_recovery` is taken from the rider as soon as status is approved/settled, with no second approval (damage has one).
- `DamageForm` default rider is the current holder, but nothing checks the rider held the vehicle on `event_date` (the history table exists).

### 11. Smaller fleet items
- A retired / off-road vehicle can stay assigned: setting status "retired" (`operator.py:1043`) doesn't release it, the open assignment keeps attributing fines, and `_assign` (`operator.py:988-989`) then blocks that rider from getting another bike ("already rides X").
- Fines list is capped at 200 rows with no paging or search (`ops_fleet.py:34-35`); older fines are only reachable from the rider or asset pages.
- Fine `offence_at` can be up to 2 years ahead (`_near` default) and a tz-offset value ("...+04:00") parses as aware and is stored/compared as if local; reject future dates and offsets.
- Incident can be logged against a vehicle another rider currently has (`ops_fleet.py:136-137` lists all non-retired assets in the market), putting that rider's bike "in repair".

## Areas covered
Fines (import, lookup, decide, rider dispute, ledger, rule block, delete-rider handling), vehicle assignment (UI, CSV, rider-added vehicles, exit return), damage, incidents/return-to-work tasks, claims, maintenance/service, market scoping on every fleet route (all queries filter by `g.user.markets`/asset market; no cross-market leak found), CSRF on the damage decision form.

## Not covered / worth a further pass
- Postgres behaviour of aware datetimes in fines import; final-settlement netting of fines/damage for exiting riders; fines page rendering in a browser (templates read only); API push path for fines (`API_KINDS`) beyond sharing the same `_fines` handler; incident evidence upload limits; the live map.
