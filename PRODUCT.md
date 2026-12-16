# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Python + Flask with server-rendered Jinja templates, SQLAlchemy + Alembic, Flask-WTF, PostgreSQL, gunicorn, Docker Compose. Plain HTML/CSS (light vendored CSS framework allowed, no CDN because of the CSP), minimal JS. Decided in the build brief (`claude-code-prompt.md`).

## Users

- **Operator (primary):** tracks every UAE and KSA delivery rider's ID (Emirates ID or Iqama), driving licence (motorcyclists) and insurance card, their renewals, and which bike or cycle each rider has and when it is next due for service. Today this lives in spreadsheets and people's heads. Uses the dashboard **on desktop and phone equally**: every operator screen must work well at both sizes.
- **Rider (employee):** a delivery rider checking their own documents and expiry dates, their assigned asset and next service date, and their own payout ledger. Mostly read-only: a rider can also request leave, take an advance, dispute a fine, raise an issue and upload a document or vehicle detail, but cannot change pay, fleet records or anyone else's data. Uses a **phone**, in **English only**; copy must be short and plain.
- Who actually uses the dashboard day to day at Loadshare is not yet known (asked of LSN on 14 Dec 2026).

## Product Purpose

Make document expiry dates impossible to miss. Replace spreadsheet tracking of rider compliance documents, asset assignment and servicing, and payouts with one dashboard. Success for the prototype: on Friday 18 Dec 2026 the expiry view works on fake data: everything expired or expiring within 30 / 60 / 90 days, sorted by urgency, colour-coded, filterable by market.

## Positioning

Built around the rider lifecycle after landing in the UAE (documents → renewals → asset → payouts), with expiry urgency as the organising idea rather than a generic HR record. Riders see their own pay broken down: gross, each deduction named, net.

## Operating Context

- Five-day internship prototype at Loadshare (LSN), Dubai, 14–18 Dec 2026. Runs locally via Docker Compose; demoed once over Tailscale.
- Operators work across markets: UAE and KSA (`market` is a field everywhere; each market tracks its own document set, per the build pack of 14 Dec 2026).
- Onboarding costs (visa, licence, etc.) are recovered from rider pay as a named monthly instalment over 12 months. Riders earn roughly AED 4,000–5,000/month.
- Order volumes come in through CSV imports (`rider, date, orders`, plus any extra columns a rule uses), the client API, and an operator typing a day by hand.

## Capabilities and Constraints

- Build order: data model → rider record + document store → **expiry view (must-have)** → asset tagging → payout calculator + ledger → open questions. Then the AMNET customisation sheet: several clients per rider, weekly and monthly cycles, rate cards made of ordered rules (per order, bands, per km, fixed, fuel, incentive, formula), a deductions engine with loans, tasks, roster gating, fines and accidents, absconding, exits, a bank file, imports and an API.
- Two roles: operator (manages everything in their market) and rider (sees only their own data). Operators create rider logins by email; the app generates a temporary password shown once; riders set their own password on first login.
- Alerts: in-app banner + counts of expired / due in 30 days. Email alerts behind a switch, stubbed.
- **Fake data only.** No real names, IDs, salaries or document scans. File uploads (document scans, contract PDFs, accident evidence) exist but must only ever hold fake files, stored encrypted. No live system access.
- Undecided (designed as config or open questions): payout period and when a ledger is final; documents needed before onboarding vs first delivery; renewal cycles; what happens when a document lapses; asset ownership and maintenance triggers; real rate cards (loaded by operators, never in code).
- Live outside systems (GPS, Amazon/LSN stack, WPS, an AI agent) are not connected; imports and the API stand in for them.
- Terminology: rider, staff ID, operator, market, document type, asset (bike/cycle), vehicle log, service interval, next service due, cycle (payout period), client, store, mode (motorcyclist / cyclist), rate card (its name, often a client company, is the group riders and orders attach to; there is no separate client setup), rule (per order, bands, per km, fixed, fuel, incentive, formula), minimum guarantee (MG), payable by LSN, deduction head, loan, moratorium, carry-forward, net-pay floor, final settlement, net.

## Brand Commitments

Neutral working title (e.g. "Rider Compliance"), clearly marked as a prototype. No Loadshare logo or brand colours until LSN provides assets.

## Evidence on Hand

None. All riders, documents, assets and payouts are synthetic seed data with obviously fake ID formats. The seeded rate cards are the build pack's invented sample, labelled as such; clients are "Client A (fake)" and so on. No religion field is stored, ever. Do not fabricate real metrics, testimonials or LSN facts.

## Product Principles

1. Urgency first: what is expired or about to expire is always the first thing an operator sees.
2. A rider must never see or guess another rider's data.
3. Unknown business rules become visible settings or open questions, never silent assumptions.
4. Pay is explained, not just totalled: every deduction is named.
5. Prototype honesty: placeholder values are labelled as placeholders in the UI.

## Accessibility & Inclusion

Riders read on phones in English that may be their second language: short plain words, large tap targets, no meaning carried by colour alone (expiry colours always paired with text such as "Expired" or "12 days left").
