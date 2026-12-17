# Data model

Source of truth: `app/models.py` (SQLAlchemy) and `migrations/` (Alembic). All data is synthetic.

## Conventions

- **`market`** is on every market-scoped table (`UAE` now, `KSA` later). Document types are rows per market, not code.
- **Ids** are UUIDs, so URLs can't be counted through.
- **Timestamps** are stored as UTC without a zone. "Today" for a market is computed in its zone (`Asia/Dubai` for UAE).
- **Money** is `NUMERIC(10,2)` in AED; Python `Decimal`, never float.
- **Choices** are `VARCHAR` with a CHECK constraint (portable, easy to extend in a migration).
- **Encrypted columns** (`rider.phone`, `document.document_number`) hold AES-256-GCM ciphertext. The key is the `DATA_ENCRYPTION_KEY` environment variable and never reaches the database. `document.document_number_index` holds a keyed hash (HMAC-SHA256) of the normalised number for exact-match search.

## Entities

| Table | Purpose | Key rules |
|---|---|---|
| `rider` | One delivery rider | `staff_id` (FH-1042) and `platform_id` (the client's rider id in orders files) unique. `status`: onboarding / active / on_hold / inactive / absconded / exited. `mode`: biker / cyclist / walker. `phone`, `date_of_birth`, `emergency_contact_phone`, `iban` and `wps_person_id` (MOHRE person code) encrypted; `bank_routing_code` is the rider bank's 9-digit WPS code; `phone_index` is a keyed hash for the duplicate check. No pay fields: pay comes from rate cards. |
| `client`, `rider_client` | Who riders deliver for, and which store a rider works from for each | A client is paid weekly or monthly; one rider, many clients. |
| `document_type` | A document a market requires (visa, medical test, Emirates ID, driving licence, employment contract) | Unique per `(market, name)`. `renewal_cycle_months` nullable = not known yet. `required_before`: onboarding / first_delivery / unknown. |
| `document` | One copy of a document held by a rider | CHECK `expiry_date > issue_date`. `state`: current / superseded / revoked. At most one **current** document per rider and type (partial unique index). A renewal is a new row; the old row becomes superseded, so history stays. |
| `asset` | A bike, e-bike, cycle or car | `owner`: lsn / operator / leased / partner / rider / unknown. `rider_id` = the custodian now (null = pool). Odometer, km-based service, insurance and registration expiry, `status` ok / in_repair / retired. |
| `vehicle_assignment` | The handover log | One row per custody spell (`assigned_at`, `returned_at`); never rewritten. Fines match against it. |
| `traffic_fine`, `damage_record`, `insurance_claim` | Fleet money | A fine is matched to whoever held the plate at that minute (the file's local time). Damage becomes a liability only after approval. |
| `roster_shift` | A shift at a store | `rider_id` null = an open shift needing cover. |
| `daily_activity`, `client_order` | Work done | One activity row per rider, client and day (orders, minutes rostered, logged in, idle, the client's minutes, reconciliation state). Orders are kept one row per billable order, unique per client. |
| `leave_request`, `grievance`, `performance_flag` | People | Operators log leave and riders' questions. Approved leave takes the rider off the roster for those dates. |
| `gate_policy`, `gate_override`, `compliance_case` | Compliance | Policy per market and condition: roster / vehicle / platform ID block-warn-off, payout paid / protected / held, and who may override. Cases follow the eight workflows; `source_key` makes automatic cases open once per cause. |
| `rate_card`, `rate_bucket`, `fuel_price` | What riders earn, and what clients are billed | `side`: pay (riders) or bill (the client, for the margin page); payroll only ever reads pay cards. A store card beats the client card; the latest `effective_from`, then the highest version, wins; only `active` cards pay. Versions count per client, mode, store and side; `change_note` says why each exists. Orders are paid on the card for the mode and store that delivered them (`client_order.mode`, `store`); fixed pay, the guarantee and incentives come from the main store. CHECK: the approver is not the submitter. |
| `deduction_head`, `liability_item` | What may come out of pay, and what is owed | Heads in priority order with a legal basis and cap. Liabilities: loans (consent, moratorium), damage, penalties, fines; CHECK: a write-off approver is not the requester. |
| `maintenance_event` | Service, repair, inspection | CHECK `cost >= 0`. Logging a `service` updates `asset.last_service_date` when it is later. |
| `payout_period` | One payroll run: a week (Monday to Sunday) or a month | `state` draft / calculated / approved / paid; `stale` when an import touches its dates after calculating; prepared and approved by two different Finance users. |
| `payout` | One rider's payslip in a run | Unique `(period_id, rider_id)`. `held` (absconding), `flag` (why a person should look), `bank_status`. Net never goes below the floor. |
| `payout_line`, `payout_deduction` | Earnings by client and kind; deductions naming their liability | A deduction records what was asked, taken and carried; a held one is shown but not taken. |
| `setting` | Rules each operator sets | Key `(key, market)`: net-pay floor, deduction total %, absconding days, reconciliation gap, staff ID prefix. |
| `user` | An operator's login (riders have none) | `team`: admin / ops / ops_lead / hr / finance / fleet (admin can do everything). `email` unique, lower-case. Argon2id `password_hash`. `must_change_password` + `temp_password_expires_at` (72 h) for temporary passwords the mega operator issues. |
| `operator_market` | Which markets an operator manages | Key `(user_id, market)`. |
| `audit_event` | Logins, failed logins, permission denials, password events, exports | Ids and route names only, never personal data. No FK to `user`, so the trail outlives deletions. |

## Derived, not stored

- **Expiry status** of a document: from `expiry_date` and today. Buckets: expired (< today), 0–30, 31–60, 61–90 days, later.
- **Next service due**: `last_service_date + service_interval_days` (none when the asset has never been serviced).
- **Session validity**: a hash of the password hash is kept in the session, so changing or resetting a password ends every older session.

## Changes from the draft

1. Document status is derived; only a manual `state` is stored.
2. Renewals are new rows; history is kept.
3. Payout is split into `payout` (header) and `payout_deduction` (named lines).
4. Operator markets live in `operator_market`, not an array column.
5. A `service` maintenance event updates `last_service_date`.
6. `unknown` is a real value for asset owner and `required_before`.
7. New `setting` table for unconfirmed rules.
8. New `audit_event` table.
9. `maintenance_event.date` is named `event_date` (avoids shadowing Python's `date` type).

## Not built yet

- **KSA document types** and any field differences between markets (open question).
- **Edit or delete a single document**: a correction is a new row that supersedes the old one.
