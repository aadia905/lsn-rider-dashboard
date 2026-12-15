---
name: Rider Compliance
description: LoadShare's brand put to work ranking rider papers by the day they run out. Light only. Prototype on fake data.
colors:
  brilliant-blue: "#3c7efd"
  deep-navy: "#0b1d3a"
  soft-blue: "#eaf2ff"
  trust-teal: "#00a6a6"
  golden-yellow: "#ffc400"
  action-coral: "#ff4f6d"
  primary: "#2f6be6"
  expired-text: "#c8213f"
  money: "#00797a"
  surface: "#ffffff"
  surface-2: "#f4f8ff"
  steel: "#52627d"
  rule: "#d5e0f2"
  input-border: "#9fb0cc"
  bar-text: "#b9c6dd"
  bar-rule: "#33476a"
  alert-tint: "#fff4cc"
typography:
  display:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "2rem"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "0.005em"
  headline:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "0.005em"
  figure-count:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "2.5rem"
    fontWeight: 600
    lineHeight: 1
    fontFeature: "tnum"
  figure-days:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "1.625rem"
    fontWeight: 600
    lineHeight: 1
    fontFeature: "tnum"
  figure-value:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 600
    lineHeight: 1.25
    fontFeature: "tnum"
  body:
    fontFamily: "Satoshi, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  label:
    fontFamily: "Satoshi, system-ui, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.06em"
rounded:
  radius: "8px"
  radius-lg: "12px"
  pill: "999px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "24px"
  space-6: "32px"
  space-7: "48px"
components:
  header-bar:
    backgroundColor: "{colors.deep-navy}"
    textColor: "{colors.surface}"
    height: "60px"
  nav-link:
    textColor: "{colors.bar-text}"
    rounded: "{rounded.pill}"
    padding: "8px 10px"
  nav-link-current:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    rounded: "{rounded.pill}"
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    rounded: "{rounded.radius}"
    padding: "0 16px"
    height: "44px"
  button-primary-hover:
    backgroundColor: "{colors.deep-navy}"
    textColor: "{colors.surface}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.primary}"
    rounded: "{rounded.radius}"
    height: "44px"
  button-secondary-hover:
    backgroundColor: "{colors.soft-blue}"
    textColor: "{colors.primary}"
  status-expired:
    backgroundColor: "{colors.action-coral}"
    textColor: "{colors.deep-navy}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "5px 10px"
  status-30:
    backgroundColor: "{colors.golden-yellow}"
    textColor: "{colors.deep-navy}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "5px 10px"
  status-60:
    textColor: "{colors.primary}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "5px 10px"
  status-90:
    textColor: "{colors.steel}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: "5px 10px"
  chip:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.deep-navy}"
    rounded: "{rounded.pill}"
    padding: "0 12px"
    height: "36px"
  chip-current:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.deep-navy}"
    rounded: "{rounded.radius}"
    padding: "0 12px"
    height: "48px"
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.radius-lg}"
  panel-head:
    backgroundColor: "{colors.surface-2}"
    textColor: "{colors.deep-navy}"
    typography: "{typography.label}"
    padding: "12px 24px"
  notice:
    backgroundColor: "{colors.alert-tint}"
    textColor: "{colors.deep-navy}"
    rounded: "{rounded.radius}"
    padding: "12px 16px"
---

# Design System: Rider Compliance

## Overview

**Creative North Star: "The Brand at Work"**

The LoadShare brand guideline (July 2026) put to work: the same Brilliant Blue, Deep Navy and two typefaces riders see on LoadShare posts, used here to rank papers by the day they run out. Soft Blue ground, white panels with soft 12px corners and hairline borders, a Deep Navy header carrying the logo. Clash Display sets page titles and every big figure; Satoshi sets everything else.

Colour is assigned by job, never by taste. Brilliant Blue is the working colour (actions, focus, current place). Golden Yellow means act now. Action Coral means EXPIRED and nothing else. Trust Teal means money. Everything else is navy, steel and white. The world refuses the grey generic admin panel and the discarded departures-board look (ink and signal yellow, monospace labels, 4px corners, dark mode).

The guideline is binding: palette, Clash Display + Satoshi, and logo use (on white, Brilliant Blue or Deep Navy only; no effects; at least 120px wide when shown as the full lockup). The app is light only (user decision, 15 Dec 2026).

**Key Characteristics:**
- Soft Blue ground, white panels, Deep Navy header and text.
- One working blue; three accents, each with exactly one job.
- Clash Display for titles and figures; Satoshi for body, UI and tracked-capital labels.
- Status is always a word in a pill; colour only reinforces it.
- Flat: hairline borders and tonal steps, no shadows.

## Colors

A brand palette with strict job assignments: blue works, yellow warns, coral marks the expired, teal counts money.

### Primary
- **Brilliant Blue** (#3c7efd): brand blue. Focus ring, text selection, the logo mark. Not used behind white text (fails 4.5:1).
- **Working Blue** (#2f6be6): Brilliant Blue one step deeper so white labels pass 4.5:1. Primary buttons, current nav item, selected filter chip, secondary-button text, quiet links that act, the "Due soon" (60-day) pill outline, checkbox accent.

### Accents (one job each)
- **Golden Yellow** (#ffc400): act now. The "Renew now" (30-day) pill, the 30-day count dot, the To-check nav count, notice and alert borders. Always with Deep Navy text.
- **Yellow Tint** (#fff4cc): fill behind notices and alert boxes, bordered in Golden Yellow.
- **Action Coral** (#ff4f6d): EXPIRED only. The Expired pill fill (Deep Navy text) and the expired count dot.
- **Coral Text** (#c8213f): coral as text (5.6:1 on white): the expired count figure, form error messages, invalid input borders.
- **Trust Teal** (#00a6a6) / **Teal Text** (#00797a): money. Teal Text (5.3:1 on white) sets the net pay figure.

### Neutral
- **Deep Navy** (#0b1d3a): header bar, all body text, headings, primary-button hover, the strong rule above a ledger total.
- **Soft Blue** (#eaf2ff): page ground and board row hover.
- **Surface White** (#ffffff): panels, boards, lists, inputs.
- **Surface Tint** (#f4f8ff): table header row, panel heads, ledger total row.
- **Steel** (#52627d): secondary text, labels, column heads, later-bucket pills (5.2:1 on Soft Blue).
- **Hairline** (#d5e0f2): panel and table borders, row dividers, chip borders.
- **Input Border** (#9fb0cc): resting border of inputs, selects, textareas and the search field.
- **Bar Text** (#b9c6dd) / **Bar Rule** (#33476a): nav text and the product-name divider on the navy header; Bar Rule is also the nav hover fill.

### Named Rules
**The One Job Rule.** Each accent has one meaning: coral is EXPIRED, yellow is act now, teal is money. If an accent appears anywhere else, it is a defect.

**The Deeper Blue Rule.** White text never sits on #3c7efd; it sits on #2f6be6. Coral and teal as text use their text steps (#c8213f, #00797a), never the brand hex.

**The Word First Rule.** Colour never carries meaning alone. Every status is a word; every coloured dot sits beside a label.

## Typography

**Display Font:** Clash Display 600 (fallback Satoshi, system-ui), self-hosted. Geometric and wide; it carries page titles, section heads and every figure an operator reads at a glance.
**Body Font:** Satoshi 400/500/700 (fallback system-ui), self-hosted. Body, UI, buttons and labels. Tabular numerals are on page-wide.

### Hierarchy
- **Display** (Clash 600, 2rem, 1.15, 0.005em): page titles (h1), balanced wrapping.
- **Headline** (Clash 600, 1.375rem, 1.15): section heads (h2), 48px above, 12px below.
- **Figure Count** (Clash 600, 2.5rem, 1, tnum): the count bar (expired / 30 days / 31-90); 1.625rem on phones.
- **Figure Days** (Clash 600, 1.625rem, 1, tnum): DAYS on a board row, the largest figure in the row.
- **Figure Value** (Clash 600, 1.375rem, 1.25, tnum): values in a segmented fact strip and document days; ledger amounts at 1.0625rem, net pay at 1.5rem.
- **Body** (Satoshi 400, 1rem, 1.5): running text, measure capped at 68ch. Row names at 600, sub-lines at 0.875rem Steel.
- **Label** (Satoshi 700, 0.75rem, uppercase, 0.06em): column heads, status pills, count labels, fact and segment terms (0.6875rem), panel-head labels.

### Named Rules
**The Figures in Clash Rule.** Every number an operator compares (counts, days, amounts) is Clash Display with tabular numerals. Body numbers stay Satoshi.

**The Biggest Number Rule.** In a board row, DAYS is the largest figure. Nothing else in the row may match its size.

## Layout

One centred column, `max-width: 1240px`, 32px padding (24px/16px under 720px). The header's horizontal padding is computed to line up with that column. Spacing steps are 4, 8, 12, 16, 24, 32, 48px.

The page head puts the title left and the count bar right on one baseline, wrapping when narrow. Boards are full-width white tables. Forms sit in a 440px column; side-by-side forms use `repeat(auto-fit, minmax(300px, 1fr))`.

Breakpoints: 1500px (hide the account email), 960px (drop priority-3 board columns), 720px (board rows become stacked cards: days left, rider and status right, action at the end; the count bar becomes a 3-up grid; segment strips stack). Wide number tables scroll sideways inside `.scroll`, with a minimum width of 560px. Tap targets are at least 44px (36px for small buttons and chips).

## Elevation & Depth

Flat. No shadows anywhere. Depth comes from tone: Soft Blue ground, white panels, Surface Tint heads, with 1px Hairline borders. Hover is a tone change (Soft Blue row, Bar Rule nav fill), never a lift.

**The Flat Brand Rule.** No `box-shadow`, no gradients on UI surfaces, no effects on the logo.

## Shapes

Three radii: 8px for buttons, inputs and notices; 12px for panels, boards, document lists and segment strips (clipped with `overflow: hidden`); a full pill for status words, nav items, chips, the search field and counters. Borders are 1px Hairline on containers, 1.5px on inputs, 2px on buttons and pills. Notices take a full border, never a side bar.

## Components

### Header bar
Deep Navy, min-height 60px. Left: logo (28px mark plus "**Load**share" wordmark in Satoshi capitals), a Bar Rule divider, the product name in Bar Text. Nav links are Satoshi 500 pills in Bar Text; hover fills Bar Rule; the current page fills Working Blue in white 700. Account sits right: Password link and a small outline Log out button that inverts to white on hover. Operators do not get the product name (their nine links need the row); the header fits one row from 1280px; under 720px the nav becomes one swipeable row below the logo. The "Fake data" tag is a white outline pill (not yellow: yellow means act now).

### Count bar
Definition list in the page head. Each figure is Figure Count with its label beside it in tracked capitals and a 10px ringed dot. Expired: coral dot, Coral Text figure. 30 days: yellow dot. Each label links to its filter.

### Board (signature component)
White table, 12px corners, 1px Hairline. Header row in Surface Tint, Steel labels. Cells 12px by 16px, Hairline dividers, Soft Blue row hover. DAYS first in Figure Days with a small Steel unit; rider name 600 with a Steel sub-line; status pill; action right-aligned. `.board.linked` rows open the rider or vehicle as a whole while inner links and buttons stay clickable. Under 720px each row becomes a card.

### Status pill
Label type, 5px by 10px, full pill, 2px border, the word always present (from `app/expiry.py`: Expired, Renew now, Due soon, Upcoming, Valid; None when no document).
- Expired: Action Coral fill, Deep Navy text.
- Renew now: Golden Yellow fill, Deep Navy text.
- Due soon: Working Blue outline and text.
- Upcoming: Steel outline and text.
- Valid / None: Steel text, no border.

### Buttons
Satoshi 700 0.9375rem, min-height 44px, 16px side padding, 8px corners, 2px border, 150ms ease-out colour transitions.
- **Primary:** Working Blue fill, white text; hover and active go Deep Navy.
- **Secondary:** white fill, Working Blue border and text; hover fills Soft Blue.
- **Quiet:** underlined Working Blue text, no box; hover goes Deep Navy.
- **Small:** 36px high, 0.8125rem.
- **Disabled:** 50% opacity, not-allowed cursor.
- Focus on every control: 3px Brilliant Blue outline, 2px offset.

### Row Actions and Confirmation
Row actions live in the board's last column. A rider with no login gets a small primary Create login; a rider with a login gets a quiet underlined Reset password. Every action carries an aria-label naming the rider. A destructive action never fires from the board: it opens a narrow confirm panel that states the consequence in plain words, with a primary button repeating the action name and a plain "Cancel" link beside it.

### Inputs
48px high, white, 1.5px Input Border, 8px corners, Satoshi 1rem, labels above in 600. Hover darkens the border to Deep Navy; focus turns it Working Blue with a 3px Brilliant Blue outline. Invalid: 2px Coral Text border plus a Coral Text 700 message below. File inputs use a secondary-button-style selector. Search is the same field in a full pill.

### Filter chips
36px pills, white with a Hairline border, Label type in Deep Navy. Hover turns the border Working Blue; the current filter fills Working Blue with white text.

### Panels
White, 12px corners, 1px Hairline, clipped. The panel head is a Surface Tint strip with a Hairline under it: the title left, an optional Steel label right. Body padding 24px. The right side carries information only (a count, a state such as "Estimate" or "Shown once", or a link), never a category tag that repeats the name.

### Segments
A definition list of side-by-side boxes split by Hairlines: a tracked Satoshi capital label (0.6875rem, Steel) over a Satoshi 600 1rem value. Boxes are at least 11rem wide; two columns on phones. Used for the rider's profile, the temporary password and vehicles.

### How This Works
A page head or panel says what it is for in one line. Longer detail sits in a closed `<details class="about">` under it (summary "How this works", or what it covers, such as "File format"), never as a paragraph above the work.

### Segmented fact strip
A row of auto-fit cells (min 140px) split by Hairline rules: Steel label term over a Figure Value. Stacks to one column under 720px.

### Document list and ledger
Document list: white list in a 12px box, each item a name (700, 1.0625rem), its days in Figure Value and a status pill, and the date in Steel. Ledger: label left, Clash amount right; the net row has a 2px Deep Navy rule above it, a Surface Tint fill and a 1.5rem Teal Text figure.

### Notices
Yellow Tint fill, 2px Golden Yellow border all round, 8px corners, Deep Navy 600 text. Used for flash messages and alert boxes.

## Do's and Don'ts

### Do:
- **Do** put white text only on Working Blue (#2f6be6) or Deep Navy (#0b1d3a).
- **Do** give every status a word from `app/expiry.py` in a pill; colour only reinforces it.
- **Do** set counts, days and amounts in Clash Display 600 with tabular numerals, and keep DAYS the largest figure in a board row.
- **Do** use Coral Text (#c8213f) and Teal Text (#00797a) when coral or teal is text.
- **Do** show the logo only on white, Brilliant Blue or Deep Navy, with no effects.
- **Do** send destructive actions (such as deleting a rider) through a confirm page.
- **Do** keep every style in `app/static/app.css` and every font self-hosted (CSP `default-src 'self'`).

### Don't:
- **Don't** use Action Coral (#ff4f6d) for anything but EXPIRED, Golden Yellow (#ffc400) for anything but act now, or Trust Teal for anything but money.
- **Don't** put white text on Brilliant Blue (#3c7efd); it fails 4.5:1.
- **Don't** add a dark mode; the app is light only.
- **Don't** use inline styles or inline scripts.
- **Don't** add shadows, gradients on UI surfaces, or side-bar borders on notices.
- **Don't** bring back the departures-board world: Atkinson Hyperlegible, monospace labels, ink and signal yellow, 4px corners.
- **Don't** add JavaScript beyond `app/static/map.js`, the live map (asked for by the user): self-hosted, no library, loaded with `defer`. Its pins are Deep Navy, never an accent.
