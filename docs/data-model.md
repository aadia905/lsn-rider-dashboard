# Data model

Source of truth: `app/models.py` (SQLAlchemy) and `migrations/` (Alembic). All data is synthetic.

## Conventions

- **`market`** is on every market-scoped table (`UAE` now, `KSA` later). Document types are rows per market, not code.
- **Ids** are UUIDs, so URLs can't be counted through.
- **Timestamps** are stored as UTC without a zone. "Today" for a market is computed in its zone (`Asia/Dubai` for UAE).
- **Money** is `NUMERIC(10,2)` in the market's currency (AED for UAE, SAR for KSA); Python `Decimal`, never float.
- **Choices** are `VARCHAR` with a CHECK constraint (portable, easy to extend in a migration).
- **Encrypted columns** (`rider.phone`, `rider.iban`, `rider.emergency_contact_phone`, `document.document_number`, `document.details`) hold AES-256-GCM ciphertext. The key is the `DATA_ENCRYPTION_KEY` environment variable and never reaches the database. `document.document_number_index` holds a keyed hash (HMAC-SHA256) of the normalised number for exact-match search.

## Entities

| Table | Purpose | Key rules |
|---|---|---|
| `rider` | One delivery rider | `staff_id` (`UAE-00001`, per market, set on insert). `status`: onboarding / active / on_hold / inactive / absconded / exited. `phone` encrypted, with `phone_index` (keyed hash) for phone login. `mode`: biker (motorcyclist) / cyclist. Profile: visa sponsor, accommodation, bank, `iban` (encrypted), emergency contact (phone encrypted). Block fields (`blocked_at`, reason, `blocked_by_rule`), `last_contact_on`, `exit_date` and exit checks. |
| `rider_client` | The rate card names a rider is on | Key `(rider_id, client_id)`; optional `store`, which picks a store's card. |
| `rider_deduction` | A recurring per-rider deduction (accommodation, SIM, …) | Under a `deduction_head`; CHECK `amount > 0`; optional `ends_on`. |
| `client` | The group a rate card's name stands for; created from the card form | Unique per `(market, name)`. `frequency`: monthly / weekly. `billing_rate` per order, for the margin report. |
| `rate_card` | How a market + client + mode (+ store) is paid from a date | `effective_from` / `effective_to`. `minimum_guarantee`, `mg_min_days`, optional `mg_min_orders`. Everything else it pays is a rule. |
| `rate_rule` | One part of a card's pay | `position`, `kind` (per_order, tiers, per_km, fixed, fuel_per_order, fuel_stipend, incentive, formula), `label`, `params`, the built `formula` on the cycle's figures, `after_mg`. |
| `daily_orders` | Orders a rider did on a day for a client | Unique `(rider_id, order_date, client_id)`. Optional `hours`. A row = a day present. |
| `attendance` | Logins and idle time | Unique `(rider_id, work_date)`: `login_at`, `logout_at`, `idle_minutes`. |
| `roster_shift` | A planned shift | `start_time`, and `end_set` only when the operator sets an end (empty = 10 hours after the start; an end before the start is the next morning). Unique `(rider_id, shift_date)`. Refused when the rider isn't rosterable (expired visa, licence, leave, block, vehicle in service). |
| `leave` | Leave requested or recorded | requested / approved / rejected; `paid`. Unpaid days cut the fixed salary pro rata. |
| `document_type` | A document a market tracks (UAE: Emirates ID, driving licence, insurance card; KSA: Iqama, driving licence, insurance card) | Unique per `(market, name)`. `for_mode`: only riders of this mode need it (the licence: bikers). `renewal_cycle_months` nullable = not known yet. `required_before`: onboarding / first_delivery / unknown. |
| `document` | One copy of a document held by a rider | `issue_date` optional; CHECK `expiry_date > issue_date` when set. `details`: the type's own fields (names, licence class, …), encrypted JSON; no religion field anywhere. `verified_at` / `verified_by`: who checked it. `state`: current / superseded / revoked. At most one **current** document per rider and type (partial unique index). A renewal is a new row; the old row becomes superseded, so history stays. |
| `staged_file` | A scan from an operator's batch upload, not yet matched to a rider's document | Encrypted like `document.file_data`. Seen only by `uploaded_by` (the operator). `rider_id` is the picked or guessed rider (SET NULL if the rider is deleted). Deleted when filed or discarded, or after 7 days. |
| `asset` | A bike or cycle (no cars) | `status`: active / in_repair / retired. `rider_id` null = in the pool. Odometer, service intervals by days and km, `service_booked_on`, registration and insurance expiry. |
| `vehicle_assignment` | Who had a vehicle when | `start_at`, `end_at` (null = has it now). Fines and damage are matched through it. |
| `rider_location` | A position pushed by the riders' app | Unique `(rider_id, recorded_at)`, so a resent point is refused. `recorded_at` in UTC; latitude and longitude range-checked. Pruned after `location_days`. |
| `maintenance_event` | Service, repair, inspection | CHECK `cost >= 0`. A `service` updates the asset's last service date and km. |
| `traffic_fine` | A fine on a plate | Unique `fine_number`. charged / disputed / waived / unmatched; rider from the vehicle log. |
| `damage_charge` | Damage to recover from a rider | pending / approved / waived. |
| `incident` / `insurance_claim` | An accident and its claim | An incident puts the rider on hold and the vehicle in repair, with a return-to-work checklist. A claim records excess and any recovery from the rider. |
| `deduction_head` | A kind of deduction per market | `priority` (lower first) and optional per-cycle `cap`. Defaults: carried forward, advance, loan, fine, damage, insurance recovery, penalty, accommodation, SIM, visa recovery, other. |
| `loan` | Money a rider owes back | `principal`, `instalment`, `moratorium_days`; active / frozen / repaid. |
| `advance` / `penalty` | Instant withdrawal; a charge | Taken in full from the next payout. |
| `liability_adjustment` | A write-off or correction | pending / approved / rejected. CHECK: the approver is not the requester. |
| `payout_period` | A pay cycle for a market | `frequency`: monthly / weekly. Unique `(market, frequency, start_date)`. `closed_at` set = frozen. |
| `payout` | One rider's pay for one cycle | Unique `(period_id, rider_id)`. `calculated`, `gross` (payable, or the operator's override with a reason), `net`, `final` + `locked_at` for an exit settlement, `transfer_status`: pending / sent / paid / rejected. |
| `payout_line` | Earnings from one client | Orders, days, `rule_detail` (each rule's label and amount at calculation time), `mg_applied`, `amount`, and the card used. Lines closed before the rule model have an empty `rule_detail` and no card. |
| `payout_deduction` | What was taken | `owed` and `amount` taken, `source` (e.g. `loan:<id>`), `reference`. |
| `task` | Work for an operator | `kind` (renewal, service, return to work, …), `source_key` so sync opens each once and closes it when resolved. |
| `intervention` / `grievance` | A conversation with a rider; a rider's complaint | Grievances come from the rider app (Help) and get operator replies. |
| `api_key` | A client system's key for `/api/v1` | Only a SHA-256 hash and a prefix are stored; per market; revocable. |
| `setting` | Per-market rules an operator can change | Key `(key, market)`: net-pay floor, advance %, absconding days, visa gate, blocking rules (`app/settings.py`). |
| `user` | A login | `email` unique, lower-case. Argon2id `password_hash`. CHECK: `role = 'rider'` exactly when `rider_id` is set. `must_change_password` + `temp_password_expires_at` (72 h) for operator-issued temporary passwords. |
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

- **AMNET rows needing live systems** (GPS, Amazon/LSN stack, WPS SIF, Arabic payslips): see open questions 40–42.

- **KSA rate cards** (none seeded) and real KSA document examples to check the fields against.
- **Edit or delete a single document**: a correction is a new row that supersedes the old one.
