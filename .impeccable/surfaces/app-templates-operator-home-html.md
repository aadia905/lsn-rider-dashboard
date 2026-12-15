---
version: 1
slug: "app-templates-operator-home-html"
primary_target: "app/templates/operator/home.html"
related_targets: ["app/templates/base.html","app/templates/rider/home.html","app/templates/auth/login.html"]
---

# Surface brief: Rider Compliance app shell (operator + rider)

Scope: every server-rendered page: login, change password, operator boards (expiring, riders, fleet, to check, Emirates ID, pay, team), rider "my details", vehicle, error.
Mode: Operate.
Audience: operators (desktop and phone equally), riders (phone, plain English).
Job: see what is expired or about to expire first; manage riders, vehicles, pay; riders check their own papers and pay.
Constraints: no JavaScript framework; CSP default-src 'self' (self-hosted fonts, no inline styles or scripts); light only (user decision 15 Dec 2026); colour never carries meaning alone; red/coral only for expired; LoadShare brand guideline (July 2026) is binding: palette, Clash Display + Satoshi, logo on white / Brilliant Blue / Deep Navy only, no logo effects.
Open: official logo file to replace the redrawn SVG mark.

## Direction contract

THESIS: The LoadShare brand put to work: the same blue, navy and two typefaces riders see on LoadShare posts, used here to rank papers by the day they run out. Refuses the grey generic admin panel and the old departures-board ink look.

OWN-WORLD: Soft Blue (#EAF2FF) ground, white panels with soft 12px corners and hairline borders, Deep Navy (#0B1D3A) header and text, Brilliant Blue (#3C7EFD) as the working colour (primary buttons in a deeper step for contrast, focus, current nav, selected chips). Accents by job: Golden Yellow (#FFC400) for "act now", Action Coral (#FF4F6D) only for EXPIRED, Trust Teal (#00A6A6) for money. Clash Display for page titles and every big figure (counts, days, amounts); Satoshi for everything else, labels in tracked capitals. Status words are pills.

STORY: The operator lands on Expiring, reads the count bar in big Clash figures (expired / 30 days / 31-90), scans the ranked board, acts in the row. A rider opens one card: their documents with days left and a status pill, then vehicle and pay.

FIRST VIEWPORT: Deep Navy header 60px: LoadShare mark + wordmark, product name, nav, account. Page title (Clash 600) left, count bar right on the same baseline. Ranked board below, full width on a white panel, DAYS the largest figure in the row.

FORM: brand-pinned restyle of the existing board structure; seed: none (pinned) "redesign the website using these loadshare brand guidelines".

FINISH: "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"
