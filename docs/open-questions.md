# Open questions

Things the prototype could not settle. Each is built as a setting or left as `unknown` until LSN answers.

| # | Question | How the prototype handles it now |
|---|---|---|
| 1 | Is a payout period a calendar month, and when is a ledger final? | **Answered (AMNET v2):** each client is paid weekly (Monday to Sunday) or monthly. A run is final once a second Finance user approves it; riders see paid runs only. |
| 2 | When does the 12-month recovery start? | Superseded: onboarding costs are no longer recovered (visa and recruitment costs can't be deducted). Loans start after their moratorium. |
| 3 | Is the instalment fixed, or does it vary with earnings? | Fixed per liability; a weekly run takes the monthly amount × 7 ÷ days in the month, within the limits. |
| 4 | What if deductions exceed gross pay? | **Answered:** each head within its legal cap, all together at most 50% of the wage and never below the net-pay floor (500 a month); the rest is carried to the next pay. |
| 5 | Which documents are needed before onboarding vs first delivery? | `document_type.required_before = unknown`. |
| 6 | What is each document's renewal cycle? | `document_type.renewal_cycle_months` left empty. |
| 7 | Who notices expiries today, and what happens when a document lapses? | Expiry view + in-app alerts only; no automatic status change. |
| 8 | UAE vs KSA field differences | `market` on every table; KSA document types not seeded. |
| 9 | Who owns bikes and cycles, and who pays for maintenance? | `asset.owner = unknown`. |
| 10 | What triggers maintenance: distance, time, or fault? | Time-based interval only (`service_interval_days`). |
| 11 | Who uses the dashboard day to day? | Operator screens designed for desktop and phone equally. |
| 12 | Most common onboarding failure | Not modelled. |
| 13 | What does LSN deploy on, and which database does it standardise on? | Host-agnostic 12-factor app; Postgres. |
| 14 | Real rate card and term sheet | **Answered (AMNET v2):** rate cards per client and mode, following the vendor billing convention: biker flat per order plus fuel surcharge, cyclist and walker by store orders-a-day buckets. Rider rates are typed per card. |
| 15 | Should inactive riders still be able to log in? | They can; no rule yet. |
| 16 | Can a rider run more than one vehicle, and should rider-entered plates be checked by an operator? | One vehicle per rider; riders enter type and plate themselves; no operator check yet. |
| 17 | How does an Emirates ID card reach the rider (operator collects, courier, rider collects)? | Operator marks "card received", the rider sees "now available", operator marks "handed over". |
| 18 | Is a date-of-birth PDF password acceptable for contracts? It can be guessed in seconds once the file leaves the portal. | Built as asked (DDMMYYYY), behind a re-typed account password. A random per-download password shown on screen would be stronger. |
| 19 | How long should uploaded scans be kept, and who may delete them? | Kept forever; superseded uploads stay as history; no delete yet. |
| 20 | Who checks a rider's uploaded medical test or licence before it counts? | Any operator in the rider's market, from the "To check" queue. The upload counts as current while it waits; turning it down restores the previous record. Should it count only once checked? |
| 21 | Is the riders CSV export allowed, and where may it be kept? | Names, partner, next expiry, missing documents, login yes/no. No phone or document numbers. Every export is audit-logged. |
| 22 | Do HEIC photos reach the upload page from a real iPhone? | Refused with a clear message for now; Safari should convert to JPEG given the `accept` hint. Test on a real iPhone during the week. If HEIC still arrives, convert it to JPEG on the server (pillow-heif) and strip photo metadata such as GPS. |
| 23 | What happens to an instalment in a cycle a rider isn't paid? | Nothing is taken; the balance stays in the liability book for the next run. |
| 24 | Do fines, SIM and accommodation have a legal basis for deduction? | Held: shown on the payslip, never taken, until legal confirms (heads marked "not listed"). |
| 25 | Which bank file format (WPS SIF)? | Both: the MOHRE SIF layout (an EDR line per rider, then the SCR control line; named establishment ID + date and time) and a plain CSV. Riders without a person code, routing code or IBAN stay out of the SIF and are listed on the run. Check the first file with the company's bank: some want their own header or naming. |
| 26 | Does an attendance incentive need every working day, or a target set per card? | A target in days per card (default 6 a week). |
| 27 | Should the orders file be the client's (order level) or ours (rider-day)? | Both: order-level files for clients that send them, a rider-day timesheet template for the rest. |
| 28 | Instant withdrawal: what share, how often, and is an advance a listed deduction? | Riders may draw up to 50% of what they have earned so far in the cycle (setting `advance_share_pct`). The advance is a liability, taken first and in full from the next run. Finance sends the money by hand. Legal to confirm the basis. |
| 29 | When a rider switches vehicle, do their rates follow the mode that delivered each order? | Yes, as in the vendor sheet (`actual_mot`): each order is paid on its mode's card. An order with a blank mode is paid as the rider's own mode and counted in the import report. |
| 30 | Fuel surcharge: which wins when the client's quoted figure and the formula differ (sheet: 0.51 quoted, 0.50 by formula)? | The formula, rounded half up to the fils, shown worked out on each card. |
