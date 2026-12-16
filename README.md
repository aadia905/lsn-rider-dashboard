# Rider Compliance (prototype)

Tracks UAE and KSA delivery riders' documents (Emirates ID or Iqama, driving licence, insurance card), their expiry dates, assigned bikes and cycles, and payouts from each client's rate card. Built in a five-day internship at Loadshare (14–18 Dec 2026). **All data is fake.**

## Run it

Needs Docker (with Compose) and `bash` with `openssl` (Git Bash on Windows).

```bash
bash scripts/init-env.sh                     # once: writes .env with random secrets
docker compose up -d --build                 # app on http://localhost:8000 (set APP_PORT in .env if 8000 is taken)
docker compose exec app flask seed           # fake data; prints dummy logins once
```

Start over: `docker compose exec app flask seed --reset`. Wipe everything: `docker compose down -v`.

Three containers run: `db`, `app` (the site and `/api/v1`, migrating the database on start) and `scheduler`, which runs `flask run-daily` and `flask send-alerts` on start and every 24 hours after. A failing job is logged with its traceback, the other job and the next day's run still happen, and `docker compose logs scheduler` shows `... FAILED (exit 1)` (the commands exit 1 on failure, so a cron or job runner sees it too).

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

- **Operators**: Dashboard (activation funnel, compliance ageing, orders by client, idle time, attrition, open work), Riders (search, filters, staff IDs, several rate cards each, full UAE profile, add, edit, delete), Expiring, To check (rider uploads), Tasks (renewals at T-60/T-30, services, vehicle registration and insurance, return to work; a renewal cost can become a loan), Roster (refuses riders who can't work), Fleet (status, km, vehicle log, damage, plate-and-time lookup), Pay (one-click payroll, monthly and weekly cycles, payslips, bank file, transfer states), and under More: attendance, leave, performance, absconding, exits and final settlement, grievances, fines, accidents and claims, deduction heads, settings, liabilities and write-offs (four-eyes), margin by rate card, imports and API keys.
- **Search filters**: Riders search matches name, partner, plate or an exact document number; filters for status, document, partner, nationality, vehicle, missing documents and login, plus sorting, all combine, show as removable tags and carry into paging and the CSV export. Expiring filters by rider, document, status and partner; Fleet by plate or rider, service due, type, assigned, owner and vehicle status.
- **Upload many scans** (Riders → Upload many scans, or from a rider's page): drop up to 20 scans at once. Each is checked like a single upload and kept encrypted, visible only to the operator who uploaded it. The app pre-fills each row from the file name (a document number finds the exact document; a rider's full name and words like `visa`, `eid`, `contract`, `licence`, `medical` find the rider and type). The operator confirms or corrects the rider and document, then either leaves the number and dates empty (the scan is added to the rider's current document of that type, if it has none yet) or types them (a new current document; the old one becomes history). Rows with a problem stay with what was typed and say why; unmatched scans wait 7 days.
- **Riders** (phone-first, log in by email or phone): things to do, documents with upload and the locked contract download, their vehicle, a live pay estimate with MG progress, payslips for closed cycles, an instant advance, what they owe, traffic fines with "Not me", leave requests, and Help (grievances).
- **Pay** (build pack + AMNET sheet): a rider can be on several rate cards, each paid monthly or weekly, and gets one payslip line per rate card name. There is no separate client setup: an operator names a card (usually after the client company) on Rate cards, and the name is the group riders are added to and orders are imported against (CSV and API keep the `client` field, which holds that name; the name's Paid and billed-per-order rate are set on the card form and the card page). The card in force for the market, name, mode and store (if any) on the cycle's first day sets the pay: the sum of the card's rules (per order, tiers, per km, fixed salary less unpaid leave, fuel, formulas), topped up to the minimum guarantee when the rider worked the card's days, plus after-MG rules such as incentives; each payslip line lists every rule. Then the deductions engine: heads by priority, per-cycle caps, a net-pay floor, carry-forward, loans with a moratorium; an exit settlement takes everything. Orders arrive by import (any extra column, such as `km`, becomes a figure the rules can use) or by API (`POST /api/v1/orders` with a market's key). An operator can set a payout by hand with a reason. Closed cycles keep their figures. All seeded figures are invented.
- **Daily jobs**: `flask run-daily` opens and closes tasks, applies block rules and deletes old locations; run it from cron. (Absconding suspects are worked out when the Absconding page opens.)
- **Email alerts**: `docker compose exec app flask send-alerts` (run it daily from cron if wanted). Off unless `ALERTS_EMAIL_ENABLED=true`, and even then a stub logs user ids instead of sending; no email provider is configured.

## Develop and test

```bash
py -3.13 -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt   # Windows
.venv/Scripts/pre-commit install             # gitleaks on every commit
.venv/Scripts/python -m pytest               # tests use SQLite in memory
.venv/Scripts/pip-audit -r requirements.txt --require-hashes
.venv/Scripts/bandit -q -r app
```

Dependencies are pinned with hashes: edit `requirements.in`, then `pip-compile --generate-hashes --strip-extras -o requirements.txt requirements.in`.

## Architecture

- **Flask** app (`app/`), server-rendered Jinja templates, no JavaScript framework. The one script is `app/static/map.js` (the live map, no library). Served by gunicorn.
- **PostgreSQL** in its own container. Schema via **Alembic** (`migrations/`), applied on app start.
- `app/policy.py`: every access rule in one place. `app/models.py`: the data model (see `docs/data-model.md`). `app/crypto.py`: column encryption.
- **Roles:** operators manage riders in their markets. Riders see only their own record, read-only. Rider pages never take an id from the URL or a form.
- Unknown business rules are rows in the `setting` table, not code (see `docs/open-questions.md`).

## Security notes

- **Logins** everywhere except `/login` and `/health`, denied by default. Argon2id passwords, login rate limit (5 per minute), one generic error message.
- **Temporary passwords**: an operator creates a rider's login by email; the app generates a password, shows it once, and it expires after 72 hours. The rider must choose their own password at first login. Changing or resetting a password ends all older sessions.
- **Sessions**: new session on login, 30-minute idle timeout, `Secure` / `HttpOnly` / `SameSite=Lax` cookies.
- **CSRF** tokens on every form. **Headers**: CSP (scripts from the app only; images also from `tile.openstreetmap.org` for the map), `frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, HSTS over HTTPS. Logged-in pages are `no-store`.
- **Database network**: Postgres has **no published port**. Only the app reaches it, over an internal Compose network with no route out. `pg_hba.conf` accepts only the app, only from networks the database container is on (`samenet`), only over TLS (`hostssl`). An optional `compose.lan.yaml` binds Postgres to one LAN IP for a database tool. **Docker-published ports bypass ufw/iptables**, so the IP binding is the protection there, never `0.0.0.0`.
- **In transit**: Postgres generates a self-signed certificate on first start; the app connects with `sslmode=require`.
- **Uploads** (medical tests, licences from riders; any document from operators): PDF, PNG or JPG only, decided from the file's own first bytes, never its name; 5 MB cap per file (a batch upload takes up to 20, and only signed-in sessions get the larger request limit); file names cleaned; stored **encrypted inside Postgres** (no files on disk); always downloaded as attachments with `no-store`; every upload and download is audit-logged. A rider reaches only their own files.
- **Upload checks**: a rider's upload waits in the operators' "To check" queue. Turning it down needs a reason the rider sees, and restores their previous record.
- **CSV export** of the riders board (as filtered): names, partner, next expiry, missing documents, login yes/no; never phone or document numbers; cells that start like a formula are escaped; each export is audit-logged.
- **Employment contract**: the rider re-types their account password (rate-limited), then gets the PDF locked with AES-256 using their date of birth as `DDMMYYYY`. That PDF password is weak on its own (about 36,000 possible birthdays), so the account password is the real gate; see open question 18.
- **At rest**: Postgres has no built-in file encryption. Sensitive columns (document number, phone, date of birth, uploaded files) are encrypted in the app with AES-256-GCM; the key is `DATA_ENCRYPTION_KEY`, never in the repo or the database. A keyed hash allows exact-match search by document number. **The other half is disk encryption on the host** (BitLocker on Windows, LUKS on Linux, FileVault on macOS).
- **Least privilege**: the app connects as `app`, which owns only its database (no superuser, no create-role, no create-db). The container runs as a non-root user, read-only, with all Linux capabilities dropped.
- **Logs**: logins, failed logins, permission denials, password events, uploads, downloads and rider-page views go to the `audit_event` table and stdout, with ids only, no personal data.
- **API** (`/api/v1/<kind>`, for client systems): a Bearer key per market, shown once and stored only as a SHA-256 hash, compared in constant time; revocable; rate-limited (30 per minute); every call and failure is audit-logged. It takes only orders, attendance, fines, roster and locations rows, each checked like an import. Locations come from the riders' existing app (its GPS is on only during a shift); Fleet → Live map shows everyone seen in the last 15 minutes and updates every 30 seconds, and the rider page shows the last position, and they're deleted after 90 days (a per-market setting).
- **Bank details**: IBAN and the emergency contact's phone are encrypted columns; screens show the IBAN's last four only; the bank file is a POST download, audit-logged, with formula cells escaped.
- **Money controls**: a write-off needs a second operator (checked in the route and by a database constraint); exit settlements are locked once made; closed cycles never change.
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

## Behind a proxy: PROXY_HOPS and HSTS

With `PROXY_HOPS=0` (the default) every visitor looks like one address, so the per-address login ceiling (30 failed attempts a minute) is shared by everyone; set `PROXY_HOPS=1` behind one proxy (tailscale serve, Cloudflare Tunnel) when the proxy is the only way in, so limits are per visitor. Never set it while the app is reachable directly: the forwarded header could then be forged. Failed logins are limited per account and address (5 a minute); successful logins never count. Set `HSTS=true` once the site is only reached over https, to send the Strict-Transport-Security header.
