# Site audit — shared rules for every auditor

App: LSN rider dashboard (Flask, SQLAlchemy 2, Alembic, WTForms, Jinja). Operators manage UAE/KSA delivery riders: documents, fleet, attendance, roster, leave, pay (rate cards made of formula rules, deductions ledger, payslips, bank file), imports, API (/api/v1), live map. Riders log in to see their own data. Read PRODUCT.md, DESIGN.md and README.md first for intent. All data is fake.

Rules:
- READ-ONLY on the repo: never edit, stage, commit, or switch branches in C:\dev\lsn-rider-dashboard. Do not touch dev.db or the shared dev server on port 5050.
- You MAY run tests (`.venv/Scripts/python -m pytest -q ...`) and short Python probes (`.venv/Scripts/python -c ...`, using `create_app` with an in-memory SQLite config like tests/conftest.py).
- If you want to see pages in a browser, run your own server on a scratch SQLite DB in a scratch folder outside the repo on a free port (not 5050), seed it with `flask seed`, and stop it when done. Read app/__init__.py for the required env vars.
- Do not dispatch subagents.
- Every finding must be concrete and verified: file:line, what happens, how to reproduce (input/steps), why it matters to an operator or rider, suggested fix. No speculation, no style nits unless they hurt users. Severity: Critical (security hole, data loss, wrong pay, crash on a normal path) / Important (broken feature, bad error handling, real UX failure, missing validation at a trust boundary) / Minor.
- Write your findings to your assigned file in this folder, ranked most severe first, then a short "Areas covered" list and a "Not covered / worth a further pass" list. Reply with only: counts by severity, the top 3 one-liners, and the file path.
