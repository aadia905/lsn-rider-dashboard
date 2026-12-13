# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Python + Flask with server-rendered Jinja templates, SQLAlchemy + Alembic, Flask-WTF, PostgreSQL, gunicorn, Docker Compose. Plain HTML/CSS (light vendored CSS framework allowed, no CDN because of the CSP), minimal JS. Decided in the build brief (`claude-code-prompt.md`).

## Users

- **Operator (primary):** tracks every UAE delivery rider's visa, medical test, Emirates ID, driving licence and employment contract, their yearly renewals, and which bike or cycle each rider has and when it is next due for service. Today this lives in spreadsheets and people's heads. Uses the dashboard **on desktop and phone equally**: every operator screen must work well at both sizes.
- **Rider (employee):** a delivery rider checking their own documents and expiry dates, their assigned asset and next service date, and their own payout ledger. Read-only. Uses a **phone**, in **English only**; copy must be short and plain.
- Who actually uses the dashboard day to day at Loadshare is not yet known (asked of LSN on 14 Dec 2026).

## Product Purpose

Make document expiry dates impossible to miss. Replace spreadsheet tracking of rider compliance documents, asset assignment and servicing, and payouts with one dashboard. Success for the prototype: on Friday 18 Dec 2026 the expiry view works on fake data: everything expired or expiring within 30 / 60 / 90 days, sorted by urgency, colour-coded, filterable by market.

## Positioning

Built around the rider lifecycle after landing in the UAE (documents → renewals → asset → payouts), with expiry urgency as the organising idea rather than a generic HR record. Riders see their own pay broken down: gross, each deduction named, net.

## Operating Context

- Five-day internship prototype at Loadshare (LSN), Dubai, 14–18 Dec 2026. Runs locally via Docker Compose; demoed once over Tailscale.
- Operators work across markets; UAE only for now, KSA later (`market` is a field everywhere; document types are data per market).
- Onboarding costs (visa, licence, etc.) are recovered from rider pay as a named monthly instalment over 12 months. Riders earn roughly AED 4,000–5,000/month.
- Order volumes come from a static fake CSV (`rider_email, date, orders`).

## Capabilities and Constraints

- Build order: data model → rider record + document store → **expiry view (must-have)** → asset tagging → payout calculator + ledger → open questions.
- Two roles: operator (manages everything in their market) and rider (sees only their own data). Operators create rider logins by email; the app generates a temporary password shown once; riders set their own password on first login.
- Alerts: in-app banner + counts of expired / due in 30 days. Email alerts behind a switch, stubbed.
- **Fake data only.** No real names, IDs, salaries or document scans. No file uploads. No live system access.
- Undecided (designed as config or open questions): payout period and when a ledger is final; 12-month instalment clock (per-rider vs common date); fixed vs earnings-linked instalment; documents needed before onboarding vs first delivery; renewal cycles; what happens when a document lapses; asset ownership and maintenance triggers; real rate card.
- Terminology: rider, operator, market, document type, asset (bike/cycle), service interval, next service due, payout period, gross, deduction, net, rate card, onboarding cost.

## Brand Commitments

Neutral working title (e.g. "Rider Compliance"), clearly marked as a prototype. No Loadshare logo or brand colours until LSN provides assets.

## Evidence on Hand

None. All riders, documents, assets and payouts are synthetic seed data with obviously fake ID formats. The rate card is a labelled placeholder. Do not fabricate real metrics, testimonials or LSN facts.

## Product Principles

1. Urgency first: what is expired or about to expire is always the first thing an operator sees.
2. A rider must never see or guess another rider's data.
3. Unknown business rules become visible settings or open questions, never silent assumptions.
4. Pay is explained, not just totalled: every deduction is named.
5. Prototype honesty: placeholder values are labelled as placeholders in the UI.

## Accessibility & Inclusion

Riders read on phones in English that may be their second language: short plain words, large tap targets, no meaning carried by colour alone (expiry colours always paired with text such as "Expired" or "12 days left").
