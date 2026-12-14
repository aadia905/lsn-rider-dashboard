---
name: Rider Compliance
description: Rider document expiry, ranked like a departures board. Prototype on fake data.
colors:
  ground: "#e6e8eb"
  surface: "#ffffff"
  surface-2: "#f3f4f6"
  ink: "#0b0d10"
  steel: "#5c6269"
  rule: "#d3d6d9"
  rule-strong: "#0b0d10"
  bar: "#0b0d10"
  bar-text: "#c9cdd2"
  alert: "#ffd400"
  alert-ink: "#0b0d10"
  alert-tint: "#fff6c2"
  expired: "#c8102e"
  expired-text: "#b00d27"
  on-expired: "#ffffff"
  focus: "#0b0d10"
typography:
  display:
    fontFamily: "Atkinson Hyperlegible Next, system-ui, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 700
    lineHeight: 1.2
  headline:
    fontFamily: "Atkinson Hyperlegible Next, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.2
  body:
    fontFamily: "Atkinson Hyperlegible Next, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
  figure-count:
    fontFamily: "Atkinson Hyperlegible Mono, ui-monospace, monospace"
    fontSize: "2rem"
    fontWeight: 700
    lineHeight: 1
    fontFeature: "tnum"
  figure-days:
    fontFamily: "Atkinson Hyperlegible Mono, ui-monospace, monospace"
    fontSize: "1.375rem"
    fontWeight: 700
    lineHeight: 1
    fontFeature: "tnum"
  figure-value:
    fontFamily: "Atkinson Hyperlegible Mono, ui-monospace, monospace"
    fontSize: "1.25rem"
    fontWeight: 700
    lineHeight: 1.25
    fontFeature: "tnum"
  label:
    fontFamily: "Atkinson Hyperlegible Mono, ui-monospace, monospace"
    fontSize: "0.75rem"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.06em"
rounded:
  radius: "4px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "24px"
  space-6: "32px"
  space-7: "48px"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.ground}"
    typography: "{typography.label}"
    rounded: "{rounded.radius}"
    padding: "0 16px"
    height: "44px"
  button-primary-hover:
    backgroundColor: "{colors.steel}"
    textColor: "{colors.ground}"
  button-secondary:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    rounded: "{rounded.radius}"
    padding: "0 16px"
    height: "44px"
  button-secondary-hover:
    backgroundColor: "{colors.surface-2}"
    textColor: "{colors.ink}"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.steel}"
    padding: "0"
    height: "36px"
  button-quiet-hover:
    textColor: "{colors.ink}"
  status-expired:
    backgroundColor: "{colors.expired}"
    textColor: "{colors.on-expired}"
    typography: "{typography.label}"
    rounded: "{rounded.radius}"
    padding: "5px 8px"
  status-renew-now:
    backgroundColor: "{colors.alert}"
    textColor: "{colors.alert-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.radius}"
    padding: "5px 8px"
  status-due-soon:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.radius}"
    padding: "5px 8px"
  status-upcoming:
    backgroundColor: "transparent"
    textColor: "{colors.steel}"
    typography: "{typography.label}"
    rounded: "{rounded.radius}"
    padding: "5px 8px"
  status-valid:
    backgroundColor: "transparent"
    textColor: "{colors.steel}"
    typography: "{typography.label}"
    padding: "5px 0"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.radius}"
    padding: "0 12px"
    height: "48px"
  notice:
    backgroundColor: "{colors.alert-tint}"
    textColor: "{colors.ink}"
    rounded: "{rounded.radius}"
    padding: "12px 16px"
  header-bar:
    backgroundColor: "{colors.bar}"
    textColor: "{colors.bar-text}"
    padding: "12px 32px"
  panel-head:
    backgroundColor: "{colors.bar}"
    textColor: "{colors.bar-text}"
    typography: "{typography.label}"
    padding: "12px 24px"
---

# Design System: Rider Compliance

## Overview

**Creative North Star: "Departures Board"**

Papers are ranked like departures. The operator board orders every rider by the date their next document runs out, so the next "flight" to miss is always the top row. Everything else in the system borrows from the same airport vernacular: an ink gate-board header, figures set in a monospace face, column labels and status words in tracked capitals, and the rider's own page laid out like a boarding pass in segmented boxes (TYPE | NUMBER | NEXT SERVICE).

The world is quiet until something needs action. Matte slate ground, white surfaces, steel secondary text and hairline rules carry the page; one alert yellow and one expiry red are the only loud colours, and each has a single job. Nothing is decorative and nothing is playful. It rejects the grey admin panel of stat cards and sidebars, and alarm red spread across a whole page.

Light and dark follow the device (`prefers-color-scheme`); dark mode is the night gate board, with the same roles remapped. The app is server-rendered with no JavaScript and a strict CSP, so every state is plain HTML and CSS.

**Key Characteristics:**
- Ranked board, soonest expiry first, with DAYS as the largest figure in every row.
- Mono figures (tabular numerals) and mono tracked-capital labels; Atkinson Hyperlegible Next for all words.
- Boxed status words whose meaning never depends on colour.
- Flat: hairline rules and tonal layers, no shadows.
- Square-ish 4px corners everywhere.

## Colors

A near-monochrome gate-board palette (ink, slate, steel, white) with exactly two signal colours.

### Primary
- **Gate-board Ink** (#0b0d10): text, primary buttons, the 2px rule under each page head, and the header bar and panel heads (`bar`). In dark mode ink and ground swap roles (ink #e9ebed on ground #0b0d10, bar #000000).
- **Alert Yellow** (#ffd400): "act now". Fills the RENEW NOW status box, the within-30-days marker in the count bar, and the border of notices (on Alert Tint #fff6c2; dark #2e2804). Text on yellow is always Alert Ink (#0b0d10).
- **Expired Red** (#c8102e): the EXPIRED status box (white text) and the expired marker in the count bar. Red text uses Expired Text (#b00d27; dark #ff6b70) for contrast.

### Neutral
- **Slate Ground** (#e6e8eb): page background behind panels and the board.
- **Surface White** (#ffffff) and **Surface Raised** (#f3f4f6): panels, board, list backgrounds; `surface-2` is the row hover and secondary-button hover.
- **Steel** (#5c6269; dark #9ba2a9): secondary text, column labels, UPCOMING and VALID status words, input borders at rest.
- **Hairline** (#d3d6d9; dark #2b3138): 1px rules between rows, panels and segments.
- **Bar Text** (#c9cdd2): secondary text on the ink bar and panel heads.

### Named Rules
**The One Yellow Rule.** A yellow fill means "act now" and nothing else: RENEW NOW, the 30-day count marker, notices. Yellow is never a hover state. On the ink bar only, yellow line and text mark wayfinding the way a gate board does (current-page nav underline, the PROTOTYPE · FAKE DATA tag), and in dark mode it is the focus ring.

**The Red Means Expired Rule.** Red is reserved for documents that have expired. It is never decoration, never a brand colour, never a hover.

**The Word First Rule.** Colour only reinforces. Every status is a word (EXPIRED, RENEW NOW, DUE SOON, UPCOMING, VALID) and every count-bar marker sits beside a text label; the page reads correctly in greyscale.

## Typography

**Word Font:** Atkinson Hyperlegible Next (fallback system-ui, sans-serif), self-hosted variable woff2 (weights 200 to 800). Chosen for legibility on phones by riders reading plain English.
**Figure and Label Font:** Atkinson Hyperlegible Mono (fallback ui-monospace, monospace), self-hosted. Carries every date, day count, count-bar figure, password and code, always with tabular numerals, plus the board's label voice.

### Hierarchy
- **Display** (700, 1.75rem, line-height 1.2, balanced wrap): page titles (`h1`), such as "Riders · UAE" or a rider's name.
- **Headline** (700, 1.25rem, line-height 1.2): section headings (`h2`), 48px above, 12px below; 24px above when directly after a page head.
- **Body** (400, 1rem, line-height 1.5, max 68ch): all running text; secondary text drops to 0.875rem in steel.
- **Figure Count** (Mono 700, 2rem, line-height 1; 1.625rem on phones): count-bar numbers, placed before their label.
- **Figure Days** (Mono 700, 1.375rem, line-height 1): the DAYS cell, the largest figure in a board row, with a small 0.75rem "days left / days ago" suffix in the word font.
- **Figure Value** (Mono 700, 1.25rem): boarding-pass segment values and the rider's days-left figure; the one-time password goes to 1.625rem with 0.04em tracking.
- **Label** (Mono 700, 0.75rem, uppercase, 0.06em tracking): column headers, status words, count-bar labels, segment labels (0.6875rem), panel heads. Buttons use the same voice at 0.8125rem.

### Named Rules
**The Board Voice Rule.** Anything the board "announces" (column headers, status words, button labels, count labels, the prototype tag) is set in Mono, uppercase, tracked 0.06em. Sentences are never set this way.

## Layout

- One centred column, max 1240px, padded 32px (24px vertical, 16px horizontal under 720px). The header bar's horizontal padding is computed to line up with that column.
- Spacing comes only from the 4/8/12/16/24/32/48px scale (`space-1` to `space-7`).
- Page head: title and subtitle left, count bar right on the same baseline, wrapping when narrow, closed by a 2px ink rule.
- The board is a full-width table. Columns drop by priority: at 960px and below, PARTNER (`p3`) hides; at 720px and below, EXPIRES and DOCUMENT (`p2`) hide and every row becomes a stacked card (a 4.5rem DAYS column on the left, rider and status on the right, the row action aligned right on the status line). The document name moves under the rider's name on phones. Column headers stay in the accessibility tree, visually hidden. List boards (`.board.list`: fleet, Emirates ID cards) have no DAYS column: on phones their cells stack on the left and the row action sits on the right.
- Form, confirm and result pages use a narrow 440px panel centred 32px below the header.
- Boarding-pass segments auto-fit at a 140px minimum and stack to one column under 720px.
- Tap targets: buttons 44px tall (small 36px), inputs 48px.

## Elevation & Depth

Flat. There are no shadows anywhere. Depth comes from tonal layering (slate ground, white surface, ink heads) and 1px hairline rules; the only heavier line is the 2px ink rule under a page head.

**Shadow Vocabulary:** none.

### Named Rules
**The Hairline Rule.** Separate with a 1px rule or a tonal step, never a shadow.

## Shapes

- One corner radius, 4px, on buttons, inputs, status boxes, panels, notices, the prototype tag and boxed segments. Board rows and the board itself are square.
- Borders do the shaping: 2px for interactive and status elements (buttons, inputs, status boxes, notices, error box), 1px for structure (panels, rows, segments, the tag).
- Count-bar markers are 10px squares: filled for expired (red) and within 30 days (yellow), outlined in steel for 31–90 days.

## Components

### Header Bar
The gate board's top edge. Ink background, white bold wordmark (1.0625rem) with the FAKE DATA tag (yellow mono capitals in a 1px yellow outline), nav links in bar text (600 weight) that turn white on hover; the current page is yellow with a 2px yellow underline. Password and a small outlined LOG OUT button sit right. It fits one row at 1280px; under 720px the nav becomes one swipeable row below the wordmark.

### Count Bar
A definition list in the page head: big mono figure, then a marker square and mono label. Three groups only: EXPIRED, WITHIN 30 DAYS, 31–90 DAYS. Three equal columns on phones.

### Ranked Board (Signature)
White table on slate. Mono capital column headers in steel over a hairline; rows separated by hairlines, 12px by 16px cells, hovering to `surface-2`. Columns: EXPIRES (mono date), DAYS (largest figure), RIDER (600 weight, with a steel sub-line for status such as "Onboarding"), DOCUMENT, STATUS, PARTNER (muted), and a right-aligned row action. Ordering is always soonest expiry first. Stacks into cards under 720px (see Layout).

### Status Word
A boxed mono capital word (0.75rem, 700, 2px border, 4px radius, 5px by 8px padding). The bucket comes from `app/expiry.py`: expired (before today) is EXPIRED, a red fill with white text; 0 to 30 days is RENEW NOW, a yellow fill with ink text; 31 to 60 is DUE SOON, an ink outline; 61 to 90 is UPCOMING, a steel outline; later is VALID, steel text with no box; a rider with no document shows NONE the same way.

### Buttons
- **Primary:** ink fill, ground-coloured text, 2px ink border, 44px tall, 16px side padding, mono capitals. Hover and active go to steel. Disabled is 50% opacity.
- **Secondary:** transparent with ink text and border; hover fills `surface-2`. Used for pager and "go to the start page".
- **Quiet:** steel underlined mono text, no box, no padding; hover turns ink. This is the row action for an existing login (RESET PASSWORD).
- **Small:** 36px tall, 12px padding, 0.75rem.
- Colour transitions run 150ms ease-out and switch off under `prefers-reduced-motion`.
- Focus everywhere is a 3px outline in `focus` (ink in light, yellow in dark), offset 2px.

### Row Actions and Confirmation
Row actions live in the board's last column. A rider with no login gets a small primary CREATE LOGIN; a rider with a login gets a quiet underlined RESET PASSWORD. Every action carries an aria-label naming the rider. A destructive action never fires from the board: it opens a narrow confirm panel that states the consequence in plain words, with a primary button repeating the action name and a plain "Cancel" link beside it.

### Panel
A white box with a 1px hairline border and 4px radius, opened by an ink panel head (the panel's name left; right only when it carries information: a count, a state such as "Estimate" or "Shown once", or a link. Never a category tag that repeats the name). Body padding 24px; intro text in steel.

### Inputs
Label above (600 weight), then a 48px input with a 2px steel border and 4px radius, body type. Hover darkens the border to ink; focus adds the 3px focus outline at 0 offset. Invalid inputs get `aria-invalid` (border thickens to 3px ink) and a bold ink error line below, marked with "!". Form problems use the yellow alert box, never red: red means expired.

### Notice
Flash messages and the rider's "expired document" warning: a yellow-tint fill with a full 2px yellow border and 600 weight text, `role="status"`. Always a full border, never a side stripe.

### Boarding-pass Segments
A definition list of side-by-side boxes split by hairlines: mono capital label (0.6875rem, steel) over a 600-weight body-type value (words are not set in mono). Boxes are at least 11rem wide; two columns on phones. Used for the rider's profile, the temporary password and vehicles.

### How This Works
A page head or panel says what it is for in one line. Longer how-it-works detail sits in a closed `<details class="about">` under it (summary "How this works", or what it covers, such as "File format"), never as a paragraph above the work.

### Document List
The rider's documents: one row per document, name (700, 1.0625rem) and status word on the first line, mono days-left figure, then "Expires dd Mon yyyy" in steel.

## Do's and Don'ts

### Do:
- **Do** rank every expiry view soonest first and make DAYS the largest figure in the row.
- **Do** put every status in a boxed mono capital word from the five `app/expiry.py` buckets (EXPIRED, RENEW NOW, DUE SOON, UPCOMING, VALID).
- **Do** set every date, count and day figure in Atkinson Hyperlegible Mono with tabular numerals.
- **Do** keep row actions quiet (underlined steel text) and send anything destructive through a confirm page with a plain Cancel link.
- **Do** style only through classes in `app/static/app.css` using the `:root` tokens, so the strict CSP holds.
- **Do** drop board columns by priority and stack rows into cards under 720px; keep tap targets at 44px (36px small) and inputs at 48px.
- **Do** define both light and dark values for any new colour token.

### Don't:
- **Don't** use Alert Yellow (#ffd400) as a hover, a decoration or a fill for anything that is not "act now".
- **Don't** use Expired Red (#c8102e) for anything except EXPIRED.
- **Don't** let colour carry meaning alone: no bare coloured dots, no colour-only rows.
- **Don't** add inline `style` attributes, inline scripts or any JavaScript. The one exception is `app/static/map.js`, the live map (asked for by the user): a self-hosted file, no library, loaded with `defer`. Its pins use fixed ink, never Alert Yellow.
- **Don't** add shadows, gradients, rounded corners above 4px, or side-stripe accent borders.
- **Don't** build stat cards or a sidebar; the count bar and the board are the dashboard.
- **Don't** set sentences in mono capitals; that voice is for labels the board announces.
