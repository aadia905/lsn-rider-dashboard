# Relay Tower (prototype)

Rider compliance and payout for UAE delivery operators: riders and their documents, the roster with compliance gates, attendance and client orders, fleet handovers and traffic fines, rate cards, the deduction rules, a liability book, and two-person payroll runs with payslips and a bank file. For operators only: riders don't log in. Built in a five-day internship at Loadshare (14–18 Dec 2026). **All data is fake.**

## Run it

Needs Docker (with Compose) and `bash` with `openssl` (Git Bash on Windows).

```bash
bash scripts/init-env.sh                     # once: writes .env with random secrets
docker compose up -d --build                 # app on http://localhost:8000 (set APP_PORT in .env if 8000 is taken)
docker compose exec app flask seed           # fake data; prints dummy logins once
```

Start over: `docker compose exec app flask seed --reset`. Wipe everything: `docker compose down -v`.

### Portainer

`compose.portainer.yaml` is the same stack for **Stacks → Add stack → Web editor** on any Docker host, such as a home server. It pulls both images from GitHub's container registry (`ghcr.io/gamershamer905/lsn-rider-dashboard-app` and `-db`), which `.github/workflows/images.yml` publishes after the tests pass on every push to `main`. The images are private: add `ghcr.io` under Portainer's **Registries** with a GitHub token that has only `read:packages`. Set the secrets under **Environment variables**; the file's header lists them. It serves on `127.0.0.1:8001` (the host itself) unless `APP_PORT` is set.

### Operators and the mega operator

Any number of operators, each limited to their markets. One **mega operator** manages them (Team page: add, disable, reset password) and sees every market. Its login is set only in `.env` as `SUPER_OPERATOR_EMAIL` and `SUPER_OPERATOR_PASSWORD` (`init-env.sh` generates the password; change the email to the real person's). The container applies it on every start, so edit `.env` and `docker compose up -d` to change it; it can't be edited or disabled from the UI.

### Demo over Tailscale (demo only)

The app listens on `127.0.0.1:8000` (or `APP_PORT`) only. To open it from another device on your tailnet:

```bash
tailscale serve --bg 8000                    # https://<machine>.<tailnet>.ts.net
tailscale serve reset                        # turn it off again after the demo
```

Tailscale terminates HTTPS with a real certificate, so secure cookies and HSTS work. Only devices on your tailnet can reach it. Never use `tailscale funnel` (that makes it public).

### What's in it

- **Home**: the work queue (only what blocks riders, pay or payout, most urgent first, with owner, due date and next step), today's counts, this cycle's payroll steps, and documents by expiry.
- **Riders**: the board (roster gate, what each rider owes, the onboarding funnel), a rider's page (gates with overrides, open cases, document vault, loans, earnings by client, vehicle, history), add and edit with the UAE profile, bulk onboarding from the sheets with a dry run.
- **Roster**: a week per store; blocked riders can't take a slot; copy last week (blocked riders' slots become open shifts), publish. **Attendance**: client orders files (only completed and RTO-delivered orders count; duplicates and cancelled or unassigned orders are left out) and timesheets; days where the client's hours and the logins disagree wait for a person. **Leave**: log a rider's request, then approve it as paid or unpaid.
- **Compliance**: eight workflows (visa, licence, insurance, accident, leave, absconding, exit, servicing) with step-by-step cases that open and close by themselves (`flask run-daily`), the gate policy (Block, Warn or Off per condition, and who may override), performance flags, and questions riders raise by phone or at the office (logged from the rider's page, answered on the Grievances page).
- **Fleet**: who held which vehicle, minute by minute; traffic fines matched by plate and time; damage charged after approval; insurance claims.
- **WPS salary file**: an approved run downloads as a MOHRE SIF file (an EDR line per rider with fixed and variable pay and leave days, then the SCR control line). The company's establishment ID and bank routing code are set under Deduction rules; riders missing a person code, routing code or IBAN are listed on the run and left out.
- **Rate cards**: per client, mode and store, following the vendor billing convention.
  - Each order is paid on the card for the mode and store that delivered it. A rider at two stores gets each store's rate; fixed pay, the guarantee and incentives come from the store they worked at most.
  - Per-order pay is flat, or set by buckets of orders a day; each mode is bucketed on its own average over the cycle.
  - A card can also carry a fuel surcharge, fixed pay, a minimum guarantee, and attendance and milestone incentives.
  - Each card's page shows its components, its buckets with both ends and the bucket each store is in now, the fuel surcharge worked out, and every version with what changed.
  - **Test on last week** shows what last cycle's riders would have earned on the card.
  - Drafts can be edited freely. A second Finance user approves each version, and approving marks unpaid runs from its date out of date.
- **Client billing and margin**: billing cards work like pay cards (per order, buckets, fuel, a fixed fee per rider) and price the same work at the client's rates. The Margin page (Finance) shows billed against rider pay by client and store, a cycle at a time.
- **Reports**: attrition (who left each month, how many absconded, median days served) and the age of open cases and of money riders owe.
- **Audit log** (mega operator only): every recorded event, filtered by event and operator, with links to the rider, card, run or payslip it names.
- **Pay**: the deduction rules (each head within its legal limit, at most half the wage, never below the net-pay floor), the liability book (loans need written consent; write-offs need two people), and payroll runs: calculate, review flags, a second Finance user approves, WPS or bank file, mark paid (the figures are final, the book updates).
- **Email alerts** to operators about expiring documents: `docker compose exec app flask send-alerts`. Off unless `ALERTS_EMAIL_ENABLED=true`, and even then a stub logs user ids instead of sending.

The seed (`flask seed`) makes 25 fake riders on two fake clients, five weeks of activity, two paid weekly runs and one waiting for approval, and logins for an admin, two Finance users (to try the two-person approval) and Fleet.

Local preview without Docker: `DEV_DB=dev-relay bash scripts/dev-server.sh` (SQLite, port 5050; `DEV_DB` keeps a database per branch).

## Develop and test

```bash
py -3.13 -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # Windows
.venv/Scripts/pre-commit install             # gitleaks on every commit
.venv/Scripts/python -m pytest               # tests use SQLite in memory; CI also runs every migration and the seed on Postgres
.venv/Scripts/pip-audit -r requirements.txt --require-hashes
.venv/Scripts/bandit -q -r app
```

Dependencies are pinned with hashes: edit `requirements.in`, then `pip-compile --generate-hashes --strip-extras -o requirements.txt requirements.in`.

## Architecture

- **Flask** app (`app/`), server-rendered Jinja templates, no JavaScript framework. Served by gunicorn.
- **PostgreSQL** in its own container. Schema via **Alembic** (`migrations/`), applied on app start.
- `app/policy.py`: every access rule in one place. `app/models.py`: the data model (see `docs/data-model.md`). `app/crypto.py`: column encryption.
- **Who logs in:** operators only, each limited to their markets; a team (admin, ops, ops lead, HR, Finance, fleet) decides who may approve what. Riders have no login.
- Unknown business rules are rows in the `setting` table, not code (see `docs/open-questions.md`).

## Security notes

- **Logins** everywhere except `/login` and `/health`, denied by default. Argon2id passwords, login rate limit (5 per minute), one generic error message.
- **Temporary passwords**: the mega operator adds an operator by email; the app generates a password, shows it once, and it expires after 72 hours. The operator must choose their own password at first login. Changing or resetting a password ends all older sessions.
- **Sessions**: new session on login, 30-minute idle timeout, `Secure` / `HttpOnly` / `SameSite=Lax` cookies.
- **CSRF** tokens on every form. **Headers**: CSP, `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, HSTS over HTTPS. Logged-in pages are `no-store`.
- **Database network**: Postgres has **no published port**. Only the app reaches it, over an internal Compose network with no route out. `pg_hba.conf` accepts only the app, only from networks the database container is on (`samenet`), only over TLS (`hostssl`). An optional `compose.lan.yaml` binds Postgres to one LAN IP for a database tool. **Docker-published ports bypass ufw/iptables**, so the IP binding is the protection there, never `0.0.0.0`.
- **In transit**: Postgres generates a self-signed certificate on first start; the app connects with `sslmode=require`.
- **Uploads** (operators add a rider's documents; the scan is optional): PDF, PNG or JPG only, decided from the file's own first bytes, never its name; 5 MB cap; file names cleaned; stored **encrypted inside Postgres** (no files on disk); always downloaded as attachments with `no-store`; every upload and download is audit-logged. An operator reaches only their own markets' files.
- **CSV export** of the riders board (as filtered): names, partner, next expiry, missing documents; never phone or document numbers; cells that start like a formula are escaped; each export is audit-logged.
- **At rest**: Postgres has no built-in file encryption. Sensitive columns (document number, phone, date of birth, uploaded files) are encrypted in the app with AES-256-GCM; the key is `DATA_ENCRYPTION_KEY`, never in the repo or the database. A keyed hash allows exact-match search by document number. **The other half is disk encryption on the host** (BitLocker on Windows, LUKS on Linux, FileVault on macOS).
- **Least privilege**: the app connects as `app`, which owns only its database (no superuser, no create-role, no create-db). The container runs as a non-root user, read-only, with all Linux capabilities dropped.
- **Logs**: logins, failed logins, permission denials, password events, uploads, downloads and rider-page views go to the `audit_event` table and stdout, with ids only, no personal data.
- **Supply chain**: hashed lock file, `pip-audit`, `bandit`, Dependabot, gitleaks pre-commit hook, slim base image.
- **Secrets**: only in `.env` (git-ignored, generated by `scripts/init-env.sh`). Losing `DATA_ENCRYPTION_KEY` makes encrypted columns unreadable.

Known shortcuts (each marked `shortcut:` in the code): the rate limiter counts in memory per process; encryption has no key versioning yet; migrations run on app start.

## Moving to managed infrastructure

Everything is configured by environment variables, so moving is a config change:

| Variable | Here | Managed (e.g. ECS/Kubernetes + RDS) |
|---|---|---|
| `DATABASE_URL` | Compose Postgres | RDS endpoint, `sslmode=verify-full` with the RDS CA bundle |
| `SECRET_KEY`, `DATA_ENCRYPTION_KEY` | `.env` | Secrets Manager / Kubernetes Secret, injected as env vars |
| `SESSION_IDLE_MINUTES` | 30 | as needed |

Then: run `flask db upgrade` as a one-off job before each rollout (not on every container start), put the app behind the platform's HTTPS load balancer, move the rate limiter to Redis, and turn on storage encryption for the managed database.
