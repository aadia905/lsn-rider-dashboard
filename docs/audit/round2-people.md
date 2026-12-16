# Round 2 - people operations audit

Method: code read of ops_people.py, workflows.py, rider.py, operator.py (rider pages, dashboard counts), settings, policy, imports, templates; probes on an in-memory SQLite app through the test client. "Probe" = reproduced; "code" = read only.

## Important

### 1. Closing a task twice creates the cost loan twice
`app/ops_people.py:76-92` (`task_done`). There is no check that `task.status` is still `open`. Probe: rider task "Renew Visa", POST `/operator/tasks/<id>/done` with `cost=500, to_loan=y, instalment=100` twice (double-click, browser back + resubmit, two operators). Result: 2 loans of 500 on the rider, 2 `task_done` audit rows. Matters: the rider is deducted twice. Fix: if `task.status != "open"` flash and redirect before creating the loan (and 404/redirect on GET for a done task).

### 2. A riders CSV import can bring an exited or absconded rider back to "active"
`app/imports.py:244-245` (`_riders`). The import refuses `absconded`/`exited` as target values but never checks the rider's current status. Probe: rider `exited`, blocked, login inactive; import `staff_id,...,status` with `active`. Result: loaded 1 row; rider is now `active` while `blocked_at` is still set, `exited`'s exit_date/checks remain and the login stays disabled. The rider then re-enters payroll (`PAID_STATUSES`), the roster list and the absconding scan with half the exit applied (frozen loans stay frozen, vehicle returned). The edit form protects against this (`operator.py:293`); the import should too. Fix: in `_riders`, if `rider.status in ("absconded","exited")` and a status is given, raise RowError.

### 3. Absconding list flags riders who are on approved leave, and new riders with no deployment date
`app/workflows.py:575-581` (`suspected_absconding`) and `last_activity_many` (558-568). Activity = orders, attendance, rider login, operator contact, deployment date. Approved leave is not considered. Probe: active rider, deployed 60 days ago, approved paid leave from 20 days ago to +10 days, no logins: listed on `/operator/absconding` as suspect. Same for an `active` rider with no `deployment_date` and no activity yet ("Never", flagged at once; deployment date is optional on the form). Leave can be up to 90 days (`forms.py:434`), the threshold defaults to 7. Matters: operators are told to chase or mark absconded (which blocks login, freezes loans) people who have permission to be away. Fix: skip riders with approved leave covering today (or within the threshold), and count leave end date / the rider's creation date as activity.

### 4. Editing a rider overwrites every client's store with one value
`app/operator.py:226` and `:253` (`_save_rider`, `_rider_form`): the form has one `store` field, applied to every selected client (`{c.id: form.store.data for c in picked}`); on GET it is prefilled with the first non-empty store. Probe: rider linked to A (store Marina) and B (store JLT); open Edit, change nothing but the name, save: both links now have store "Marina" (before: B = JLT). Matters: the store picks which rate card applies (`payouts.card_for`), so the next recalculation can pay B's orders at the wrong card; nothing warns the operator. Fix: one store input per selected client (the data model already has it per link), or only touch the store when the operator typed one.

### 5. Changing a rider's market on the edit form leaves the rider half in the old market
`app/operator.py:223` (`_save_rider` sets `rider.market` from the form; the market select is offered to every multi-market operator). Probe: UAE rider edited to KSA: market is KSA, `staff_id` is still `UAE-00005`, existing documents are still of UAE document types, loans/payout lines are in AED, the vehicle (market UAE) stays assigned, clients of the old market are dropped (picked list is filtered to the new market), login/phone uniqueness is checked only in the new market. The import explicitly refuses this ("a rider can't move market here", `imports.py:241`). Fix: lock the market select on edit (as the import does), or add a proper transfer step.

### 6. Overlapping leave is added up; days can exceed the window and the MG day count
`app/ops_people.py:176-206` (`decide_leave`, `add_leave`), `app/rider.py:178-197`, `app/payouts.py:93-104` (`leave_days`). Nothing stops overlapping leave, from the rider (duplicate requests, no rate limit on `/me/leave`) or from the operator (`add_leave` approves at once). `leave_days` sums each record. Probe: two approved paid leaves overlapping by 11 days; `leave_days(rider, today-10, today+10)` returns 32 paid days in a 21-day window (capped later only at `cycle_days`). Also leave on a day the rider has orders is counted on top of present days (`days = present + paid_leave`). Matters: MG qualification (`mg_min_days`) is reached with fewer real days; unpaid overlap over-reduces fixed pay (`fixed_share`). Fix: refuse (or flag) a leave that overlaps an approved/requested one for the same rider, and count distinct days in `leave_days` (union of ranges, minus days with orders).

### 7. Settings accept values that break the rules they control
`app/ops_money.py:100-106`, `app/settings.py:11-20`: every number is only bounded 0..100000. Probe (saved without complaint): `advance_percent=500`, `absconding_days=0`, `location_days=0`. Effects (code): a rider can withdraw 5x what they have earned (`rider.py:_advance_limit`); `absconding_days=0` flags every rider not active today; `location_days=0` makes `prune_locations` delete every location on the next `run-daily`; `block_days=0` lifts rule blocks immediately. Fix: per-key bounds (percent 0-100, days 1-365, ...) in the SETTINGS table and the form.

## Minor

### 8. Count bar shows exited riders' documents; the dashboard does not (counts disagree)
`app/operator.py:42-58` (`urgent_counts`, `_current_documents`) counts every rider's current documents; `app/ops_admin.py:51-52` and `workflows.sync_tasks` limit to onboarding/active/on_hold. Probe: one exited rider with a document expired 5 days ago: top bar "Expired 1", dashboard ageing "Expired 0". The Expired list (`/operator/expiring`) also keeps listing exited/absconded riders forever and no task ever clears it. Also the bar's "31-90 days" links to `/operator/expiring` with no window, which lists everything including expired and 0-30 (the page's own "90" window is 61-90). Fix: filter the bar and list to live riders; link the third tile to a 31-90 window.

### 9. Attendance hours show 28 decimal places
`app/models.py:480-484` (`Attendance.hours` returns an unrounded Decimal), `templates/operator/attendance.html` prints it. Probe: 08:00-17:10 renders `9.166666666666666666666666667`. Round to 2 places in the property.

### 10. Exited riders can still log in and file leave requests
`app/ops_people.py:344` (settle) sets `status = "exited"` only. Probe: exited rider logs in, `/me/` loads, POST `/me/leave` creates a leave that lands in the operator's Leave queue. Future roster shifts are not cleared either. Decide: disable the login at settlement (as `mark_absconded` does) or block leave/grievance requests for exited riders.

### 11. Performance page lists exited and absconded riders, and flags new or on-leave riders
`app/workflows.py:594-621` (`performance_flags`): late/idle/fines are not status-filtered. Probe: an exited rider with 2 fines appears on `/operator/performance`. "Worked N of the last 30 days" (<15) is also raised for a rider who joined 4 days ago and for one on approved leave (code). Limit to active/on_hold riders and count from the join date, minus leave days.

### 12. Approving a stale leave request deletes past shifts
`app/ops_people.py:183-185`. Approval deletes `RosterShift` rows between the dates with no floor at today. Probe: request for today-3..today approved today: today's shift deleted (shift count 1 -> 0). The late/no-show history for those days is lost. Delete only from today forward (the rider form already blocks starting leave in the past; a request can still age).

### 13. Blocking an absconded rider overwrites the absconding reason and date
`app/ops_people.py:242-255` (`block_rider`) has no status check. Probe: absconded rider, blocking on: block with reason "x" changes `blocked_reason` from "Absconded" to "x" and resets `blocked_at` (the "Since" column on `/operator/absconding`); the Unblock button stays hidden for absconded, so it cannot be undone. Refuse for absconded/exited.

### 14. Exit date has no bounds
`app/forms.py:462`. Probe: `9999-12-31` and `1900-01-01` were both accepted and settled (rider exited, a pay period created for that year). Bound to a sensible window around today (and not before `deployment_date`).

### 15. Dates are UAE dates for KSA operators (one hour a day)
`app/operator.py:45,81,102,164`, `ops_people.py:57,103,171,225`, `ops_admin.py:27`, `models.today()` default "UAE". Riyadh is UTC+3, Dubai UTC+4, so from 23:00 to 24:00 Riyadh time the default roster/attendance day, task "Overdue/Today" labels, document counts and the dashboard use tomorrow's date for KSA. Rider pages are correct (they pass the market). `imports._near` uses the server's `date.today()`. Code reading only; pass the viewed market (or the operator's single market) to `today()`.

### 16. Task owner dropdown: wrong list when adding a KSA task, owner hidden when deactivated
`app/ops_people.py:44` builds the add-task owner choices from the first market on GET; a multi-market operator picking KSA sees UAE's operators and a UAE-only owner is rejected on submit. In the table (`tasks.html`, `_owner_choices`) a task owned by a disabled operator (or the super operator seen by a normal one) shows "Nobody yet" because the owner is not among the choices (code).

### 17. Rider leave: no cancel, no cap on duplicates; stale roster blocks whole save
Riders cannot withdraw a pending request (`rider.py:178`). Roster save (`ops_people.py:125-147`): a rider who already has a shift and is later blocked/put on hold keeps an editable cell; saving the day returns "Can't be rostered" and rolls back everyone's edits until that cell is cleared (code; shifts are not removed when a rider is blocked, absconded or exited).

### 18. Import `clients` column silently unlinks clients
`app/imports.py:269-271`: `set_clients` replaces the set; a rider row naming only B drops A. `payouts._build` loops over current links only, so A's orders in the open cycle vanish from the next recalculation. Code only.

## Areas covered
Rider create/edit/status choices, delete; exit and settlement; absconding detection, contact log and marking; blocking/unblocking and rule blocks; tasks (create, owner, done, loan conversion); roster save and import; attendance page and import; leave (rider request, operator approve/add, pay effect); interventions; advances (`/me/advance` limit and form); team/operator accounts; per-market settings; dashboard and count bar; market scoping on all rider/leave/task/grievance routes (no cross-market access found: every route filters by `g.user.markets`).

## Not covered / worth a further pass
No leave balance or entitlement exists in the code (only paid/unpaid flag), so nothing to check; advance race (two simultaneous requests can both pass the limit check, `rider.py:149-160`, not reproduced); `last_activity` uses UTC dates for rider logins; live map and rider location pages; browser rendering of the people pages (templates read, not viewed); PostgreSQL-only behaviour of the `left` attrition query (datetime vs date compare, `ops_admin.py:45`); grievance flow beyond market scoping.
