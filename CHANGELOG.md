# Changelog

Everything that has happened to the Rider Compliance dashboard since the first commit, what works, what only works
in theory, and what is left to do. All data in the app is fake.

Status words used below:

- **Working**: built, covered by the test suite (160 tests, all passing on 15 Dec 2026), and usable in the app today.
- **Works in theory**: the code is built and tested, but it depends on an outside system, device or decision that
  has never been connected or tried for real. It will only work once that other side exists.
- **Stub**: the switch and the plumbing exist, but it deliberately does nothing real yet.
- **Planned**: designed or written down, no code yet.

---

## Timeline

### 13 Dec 2026: foundations

- Repo set up: `.gitignore`, gitleaks pre-commit hook, Dependabot, product brief (`PRODUCT.md`).
- App skeleton: Flask, the data model, AES-256-GCM encrypted columns, login and access policy, operator-issued
  temporary passwords, fake seed data, first tests.
- Expiry buckets (expired / 30 / 60 / 90 days) worked out in Dubai time; a realistic spread of fake expiry dates;
  local dev server on SQLite.
- First UI: the "departures board" ranked by soonest expiry, the rider's pass card, `DESIGN.md`.
- Fleet page; riders enter their own vehicle; Emirates ID "card ready to collect" notice.
- Docker Compose: Postgres 18 over TLS, least-privilege database role, hardened read-only app container.
- Per-rider page for operators; UAE number-plate format.
- Several operators, plus one "mega operator" set only from `.env`; encrypted document uploads; the employment
  contract downloads as a PDF locked with the rider's date of birth.
- Riders board search, filters and CSV export; "To check" queue for rider uploads; rider to-do list.
- Rider pages hardened against real-world input; open question on iPhone HEIC photos.
- Expiring page lists every expiring document, with a market filter.
- Operators add and edit riders, and can record a document without a scan.
- First payout calculator: orders CSV import, monthly pay, rider ledger.
- Vehicles: assign to a rider, record maintenance, add pool vehicles.
- Email alerts behind `ALERTS_EMAIL_ENABLED` (off by default; a stub).
- Docs, header fit on small screens, scrollable number tables, service-due reminder.

### 14 Dec 2026: deployment, pay rework, the AMNET sheet

- Pay simplified: a typed-in salary minus an onboarding cost recovered over 12 months.
- `flask seed --reset` keeps the mega operator.
- Containers restart on their own after a reboot.
- Portainer-ready compose file; Postgres config baked into its own image.
- Database network accepts any free address range (`pg_hba samenet`).
- Both images published to `ghcr.io` by GitHub Actions after the tests pass; Portainer pulls them.
- CI installs the app's pinned packages before the test tools.
- `PROXY_HOPS`: the login rate limit counts per visitor behind Cloudflare Tunnel.
- Nationality is a country dropdown.
- Delete a rider (with a confirm page); whole board rows are clickable.
- Document dropdown (employment contract, visa, Emirates ID, "Other" with a name box); medical test and driving
  licence added as default types.
- **Operator UI: combinable search filters and batch scan upload** (see "Operator UI" below).
- **AMNET sheet**: multi-client pay, a deductions engine, workflows (tasks, roster, leave, exits), imports, a
  client API, and a live map.
- AMNET migration fixed on Postgres; a `scheduler` container and an app health check added to Compose.
- Site decluttered: one-row header, no category tags, explanations behind a toggle.

### 15 Dec 2026: design work, brand, merging

- Modular rate cards: design spec, tier-mode decision and implementation plan written
  (`docs/superpowers/`). **Not built yet.**
- Login page remembers the last email.
- Whole dashboard restyled in the LoadShare brand (July 2026 guideline). The logo is redrawn from the guide, not
  the official file.
- Tracked document types are created on every start and on the rider's upload page.
- `main` merged into the filters/batch-upload branch; that work adapted to the new data model.
- `django` branch created: an exact copy of the Flask code, as a starting point for a possible Django version.
  Nothing on it has been changed yet.

---

## What works today

### Operators

| Area | Status | Notes |
|---|---|---|
| Logins, roles, markets | Working | Operators see only their markets; the mega operator manages operators from the Team page. |
| Riders board | Working | Ranked by soonest expiry; staff IDs; missing documents; add, edit, delete. |
| Search and filters | Working | Name, partner, plate or exact document number; status, document, partner, nationality, vehicle, missing, no login; sorting; removable filter tags; carried into paging and CSV. |
| CSV export of the board | Working | Never includes phone or document numbers; formula-safe; audit-logged. |
| Expiring page | Working | Buckets by market, with rider, document, status and partner filters. |
| Documents per market | Working | UAE: Emirates ID, driving licence, insurance card, visa, labour contract. KSA: Iqama, driving licence, insurance card. Each type's own fields and number checks. |
| Single document upload | Working | PDF/PNG/JPG checked by content, 5 MB, encrypted in Postgres. |
| Batch scan upload | Working | Up to 20 files; rows pre-filled from file names; attach to the document on file or record a new one. |
| "To check" queue | Working | Approve, or turn down with a reason the rider sees. |
| Emirates ID card handover | Working | |
| Tasks | Working | Renewals at 60/30 days, services, registration and insurance, return to work. Opened and closed by `flask run-daily`. |
| Roster | Working | Refuses riders who can't work (expired visa or licence, leave, block, vehicle in service). |
| Fleet | Working | Bikes and cycles, status, km, vehicle log, damage, plate-and-time lookup, filters. |
| Fines, accidents, insurance claims | Working | Entered or imported by hand. |
| Pay | Working | Multi-client, monthly and weekly cycles, rate cards with bands and minimum guarantee, deductions engine, loans, advances, payslips, manual override with a reason, closed cycles frozen. |
| Exits and final settlement | Working | Locked once made. |
| Write-offs | Working | Need a second operator (four-eyes, also enforced in the database). |
| Attendance, leave, performance, absconding, grievances, margin by client | Working | |
| Imports (orders, attendance, fines, roster) | Working | CSV, checked row by row. |
| Dashboard | Working | Activation funnel, compliance ageing, orders by client, idle time, attrition. |

### Riders (phone-first)

| Area | Status | Notes |
|---|---|---|
| Log in by email or phone | Working | |
| To-do list, documents, uploads | Working | |
| Locked contract download | Working | Weak on its own (date-of-birth password); see open question 18. |
| Vehicle, payslips, pay estimate, minimum-guarantee progress | Working | The estimate is only as fresh as the last payroll run. |
| Instant advance, what they owe, fines with "Not me", leave, Help | Working | |

### Security and running it

| Area | Status | Notes |
|---|---|---|
| Encryption at rest (sensitive columns and files) | Working | No key rotation yet. |
| CSRF, CSP, secure sessions, login rate limit, audit log | Working | The rate limit counts in memory per process. |
| Docker Compose, Portainer, ghcr.io images, CI | Working | |
| Daily jobs (`scheduler` container) | Working | |

---

## Works in theory only

| Feature | What exists | What's missing before it's real |
|---|---|---|
| **Live GPS map** | `POST /api/v1/locations` takes positions with a market API key; Fleet → Live map shows riders seen in the last 15 minutes, refreshing every 30 s; points deleted after 90 days. | No riders' app is sending positions yet. Its real format, how often it sends, and rider consent/purpose (UAE data protection) are unconfirmed (open question 53). OpenStreetMap's free tiles allow light use only; a paid tile provider is needed before wider use (54). |
| **Client API** (`/api/v1`) | Orders, attendance, fines, roster and locations; keys per market, hashed, revocable, rate-limited. | No client system has ever called it. |
| **Bank transfer file** | A generic CSV per cycle; lines marked sent; rejected lines go back in the next file. | The real WPS / SIF layout needs the bank's spec (41). |
| **Email alerts** | Command, switch and recipients worked out. | Stub: it logs user ids. No email provider is configured. |
| **KSA** | Documents, number checks and a separate market exist. | No KSA rate cards seeded; KSA document fields never checked against real examples (32, 34). |
| **HEIC (iPhone) photos** | Detected and refused with a clear message. | Never tried from a real iPhone (22). |
| **Behind a proxy or Cloudflare Tunnel** | `PROXY_HOPS` setting. | Only demoed over Tailscale so far. |
| **Moving to managed hosting** (RDS, ECS/Kubernetes) | Everything is configured by environment variables; the README lists the steps. | Never tried. Migrations still run on app start; the rate limiter would need Redis. |

---

## Not built

- **Modular rate cards** (formulas, presets, rider groups): designed and planned in `docs/superpowers/`, no code.
- Direct connection to Amazon or the LSN stack, zero-upload payroll, an AI support agent (40).
- Arabic payslips (42).
- Reading document fields off a photo (38).
- Editing or deleting a single document: a correction is a new record that replaces the old one.

---

## To do

### Next up
- [x] Merge the `polish-rider-form` branch (shift = start time only, rider form layout) into `main` (15 Dec).
- [ ] Review the Dependabot update to the Python 3.15.3 base image.
- [x] Merge `claude/epic-allen-upiv2q` (filters, batch upload, changelog, midterm review) into `main` (15 Dec).
- [ ] Build modular rate cards from the existing plan.
- [ ] Split `app/operator.py` (about 1,100 lines, 36 routes) into smaller blueprints.

### Needs an answer from LSN or a partner
- [ ] The riders' app's location format, how often it sends, and written rider consent (53).
- [ ] The bank's WPS / SIF spec (41).
- [ ] A real rate card and term sheet, including KSA (14, 32).
- [ ] Whether a date-of-birth PDF password is acceptable for contracts (18).
- [ ] How long scans are kept and who may delete them (19).
- [ ] Who uses the dashboard day to day (11).
- [ ] The rest of `docs/open-questions.md` (54 questions in all).

### Before real data or real use
- [ ] Choose an email provider and turn alerts on for real.
- [ ] Choose a paid map tile provider.
- [ ] Encryption key versioning and a rotation procedure.
- [ ] Move the rate limiter to Redis if more than one app process runs.
- [ ] Run migrations as a separate step before each rollout, not on app start.
- [ ] Use the official LoadShare logo file.
- [ ] Turn on disk encryption on the host (BitLocker, LUKS or FileVault).
- [ ] Try HEIC uploads from a real iPhone.
- [ ] The batch upload's rider dropdown lists every rider; switch to a type-to-search box past a few hundred.
- [ ] Fix `flask db heads`, which crashes on an older migration file (`3f1a9c2d7b40_fleet_and_card_ready.py`).
  Upgrading the database is not affected.

### Django branch
- [ ] Explore a Django version on the `django` branch (exact copy of the Flask code as of 15 Dec 2026).
