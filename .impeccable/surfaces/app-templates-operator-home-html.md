---
version: 1
slug: "app-templates-operator-home-html"
primary_target: "app/templates/operator/home.html"
related_targets: ["app/templates/base.html","app/templates/rider/home.html","app/templates/auth/login.html"]
---

# Surface brief: Rider Compliance app shell (operator + rider)

Scope: every server-rendered page: login, change password, operator rider board, create login, temporary password, rider "my details", error. Future screens (expiry view, assets, payouts) inherit this world.
Mode: Operate.
Audience: operators (desktop and phone equally), riders (phone, plain English).
Job: see what is expired or about to expire first; manage rider logins; riders check their own papers.
Constraints: no JavaScript framework; CSP default-src 'self' (self-hosted fonts, no inline styles or scripts); light and dark follow the device; colour never carries meaning alone; nothing playful; red only for expired.
Answers: operator pages open on urgent counts; feels wrong if playful/decorative, alarm-red everywhere, hard to read on a phone; theme follows device.

## Direction contract

THESIS: Papers ranked like departures: the board orders every rider by the date their next document runs out, so the next "flight" to miss is always the top row. Refuses the grey admin panel of stat cards and sidebars.

OWN-WORLD: Gate-board ink (#0B0D10) header and matte slate, panel grey ground, white surfaces, steel secondary text, one alert yellow (#FFD400) reserved for "act now", red only for EXPIRED. Atkinson Hyperlegible Next for words, Atkinson Hyperlegible Mono for figures, column labels and status words in tracked capitals. Hairline rules, square-ish 4px corners, no shadows beyond a 1px rule.

STORY: The operator lands on the board, reads the count bar (expired / within 30 days / 31–90), scans ranked rows (EXPIRES, DAYS, RIDER, DOCUMENT, STATUS), and acts in the row (create login, reset password). A rider opens one boarding-pass-style card: their documents as segmented rows with days left and a status word, then their bike.

FIRST VIEWPORT: Ink header bar 56px (wordmark, PROTOTYPE · FAKE DATA tag, nav, account). Page title left with the count bar on the same baseline at right, big mono figures with small caps labels. Below, the ranked board table full width, DAYS as the largest figure in each row, status as a boxed word. Primary actions sit in the row's last column.

FORM: Departures board challenger (vernacular-ephemera-boarding-pass-and-gate-board), chosen by the user over the assigned Metro line; seed:6a64c9035a6f5bf8.

FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
