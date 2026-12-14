# Open questions

Things the prototype could not settle. Each is built as a setting or left as `unknown` until LSN answers.

| # | Question | How the prototype handles it now |
|---|---|---|
| 1 | Is a payout period a calendar month, and when is a ledger final? | Setting `payout_period = calendar_month`; an operator closes a period (`payout_period.closed_at`); riders see closed periods only. |
| 2 | When does the 12-month recovery start? | **Answered:** the operator enters the amount to recover; it is split into 12 equal monthly deductions starting the month it is entered. |
| 3 | Is the instalment fixed, or does it vary with earnings? | **Answered:** fixed, amount ÷ 12 (the last month takes the rounding remainder). |
| 4 | What if deductions exceed gross pay? | `payout.net` may go negative; no carry-over rule yet. |
| 5 | Which documents are needed before onboarding vs first delivery? | `document_type.required_before = unknown`. |
| 6 | What is each document's renewal cycle? | `document_type.renewal_cycle_months` left empty. |
| 7 | Who notices expiries today, and what happens when a document lapses? | Expiry view + in-app alerts only; no automatic status change. |
| 8 | UAE vs KSA field differences | `market` on every table; KSA document types not seeded. |
| 9 | Who owns bikes and cycles, and who pays for maintenance? | `asset.owner = unknown`. |
| 10 | What triggers maintenance: distance, time, or fault? | Time-based interval only (`service_interval_days`). |
| 11 | Who uses the dashboard day to day? | Operator screens designed for desktop and phone equally. |
| 12 | Most common onboarding failure | Not modelled. |
| 13 | What does LSN deploy on, and which database does it standardise on? | Host-agnostic 12-factor app; Postgres. |
| 14 | Real rate card and term sheet | **Answered:** pay is a salary the operator types in (monthly or yearly), not orders × rate. |
| 15 | Should inactive riders still be able to log in? | They can; no rule yet. |
| 16 | Can a rider run more than one vehicle, and should rider-entered plates be checked by an operator? | One vehicle per rider; riders enter type and plate themselves; no operator check yet. |
| 17 | How does an Emirates ID card reach the rider (operator collects, courier, rider collects)? | Operator marks "card received", the rider sees "now available", operator marks "handed over". |
| 18 | Is a date-of-birth PDF password acceptable for contracts? It can be guessed in seconds once the file leaves the portal. | Built as asked (DDMMYYYY), behind a re-typed account password. A random per-download password shown on screen would be stronger. |
| 19 | How long should uploaded scans be kept, and who may delete them? | Kept forever; superseded uploads stay as history; no delete yet. |
| 20 | Who checks a rider's uploaded medical test or licence before it counts? | Any operator in the rider's market, from the "To check" queue. The upload counts as current while it waits; turning it down restores the previous record. Should it count only once checked? |
| 21 | Is the riders CSV export allowed, and where may it be kept? | Names, partner, next expiry, missing documents, login yes/no. No phone or document numbers. Every export is audit-logged. |
| 22 | Do HEIC photos reach the upload page from a real iPhone? | Refused with a clear message for now; Safari should convert to JPEG given the `accept` hint. Test on a real iPhone during the week. If HEIC still arrives, convert it to JPEG on the server (pillow-heif) and strip photo metadata such as GPS. |
| 23 | What happens to a recovery instalment in a month a rider isn't paid (inactive, or no salary yet)? | No payout row, so that month's instalment is skipped, not carried over: the 12 months run by calendar. |
