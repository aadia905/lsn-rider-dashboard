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
| `rider` | One delivery rider | `status`: onboarding / active / inactive. `phone` encrypted. |
| `document_type` | A document a market requires (visa, medical test, Emirates ID, driving licence, employment contract) | Unique per `(market, name)`. `renewal_cycle_months` nullable = not known yet. `required_before`: onboarding / first_delivery / unknown. |
| `document` | One copy of a document held by a rider | CHECK `expiry_date > issue_date`. `state`: current / superseded / revoked. At most one **current** document per rider and type (partial unique index). A renewal is a new row; the old row becomes superseded, so history stays. |
| `asset` | A bike or cycle | `owner`: lsn / partner / rider / unknown. `rider_id` null = in the pool. CHECK `service_interval_days > 0`. |
| `maintenance_event` | Service, repair, inspection | CHECK `cost >= 0`. Logging a `service` will update `asset.last_service_date` (build step 4). |
| `rate_card` | Per-order rate for a market from a date | Unique `(market, effective_from)`. `is_placeholder` until LSN gives real rates. |
| `onboarding_cost` | Costs LSN funded for a rider (visa, licence…) | CHECK `amount > 0`. Recovered by the monthly instalment. |
| `payout_period` | A pay period for a market | `closed_at` null = open (figures may change); set = frozen. |
| `payout` | One rider's pay for one period | Unique `(period_id, rider_id)`. `gross` ≥ 0. `net` may go negative (open question). |
| `payout_deduction` | A named line taken off gross | CHECK `amount >= 0`. |
| `setting` | Unconfirmed business rules as data | Key `(key, market)`. Seeded: `payout_period`, `instalment_clock`, `instalment_common_date`, `instalment_mode`, `instalment_months`. |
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

- **Order volumes**: `daily_orders (rider_id, date, orders)`, imported from the fake CSV `rider_email,date,orders`; re-import replaces the month while its period is open (build step 5).
- **Email alerts**: behind `ALERTS_EMAIL_ENABLED=false` with a logging stub (build step 3).
- **KSA document types** and any field differences between markets (open question).
- **Document scans**: out of scope; metadata only.
