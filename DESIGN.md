---
name: Relay Tower
description: Rider compliance and payout in the LoadShare brand (Brand Guideline, July 2026). Prototype on fake data.
colors:
  brilliant-blue: "#3c7efd"
  deep-navy: "#0b1d3a"
  soft-blue: "#eaf2ff"
  trust-teal: "#00a6a6"
  golden-yellow: "#ffc400"
  action-coral: "#ff4f6d"
  ground: "#eaf2ff"
  surface: "#ffffff"
  surface-2: "#f4f8ff"
  ink: "#0b1d3a"
  steel: "#52617a"
  rule: "#d6e2f5"
  field-rule: "#8193b3"
  bar: "#0b1d3a"
  bar-text: "#b8c6de"
  action: "#2f6feb"
  action-hover: "#2459c7"
  alert: "#ffc400"
  alert-ink: "#0b1d3a"
  alert-tint: "#fff4cc"
  expired: "#d6304f"
  expired-text: "#c2183a"
  good-text: "#00706f"
  good-tint: "#dcf4f4"
  focus: "#3c7efd"
typography:
  display:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "2rem"
    fontWeight: 600
    lineHeight: 1.1
  headline:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 600
    lineHeight: 1.2
  figure:
    fontFamily: "Clash Display, Satoshi, system-ui, sans-serif"
    fontSize: "2.25rem"
    fontWeight: 600
    lineHeight: 1
  body:
    fontFamily: "Satoshi, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  label:
    fontFamily: "Satoshi, system-ui, sans-serif"
    fontSize: "0.6875rem"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.08em"
rounded:
  radius: "8px"
  radius-lg: "14px"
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
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "#ffffff"
    rounded: "{rounded.radius}"
    padding: "0 24px"
    height: "44px"
  button-primary-hover:
    backgroundColor: "{colors.action-hover}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.radius}"
    height: "44px"
  status-expired:
    backgroundColor: "{colors.expired}"
    textColor: "#ffffff"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
  status-act-now:
    backgroundColor: "{colors.alert}"
    textColor: "{colors.alert-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
  status-soon:
    backgroundColor: "transparent"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
  status-clear:
    backgroundColor: "{colors.good-tint}"
    textColor: "{colors.good-text}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
  header-bar:
    backgroundColor: "{colors.bar}"
    textColor: "{colors.bar-text}"
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.radius-lg}"
---

# Design System: Relay Tower

## Overview

Relay Tower is a LoadShare tool, so it follows the LoadShare brand guideline (July 2026). That means a Soft Blue background, white cards, Deep Navy text and Brilliant Blue for actions. Each message gets one accent colour. Headlines and amounts are in Clash Display; everything else is in Satoshi.

The guideline was written for social media posts. This file is how it carries over to a working screen. Operators read it all day on desktop and phone. Riders don't use it.

Relay Tower is a working tool, so what blocks a rider, a payout or a document comes first, most urgent at the top. Colour backs up words and never replaces them. Light mode only; there is no dark theme.

## Colors

The six brand colours keep the guideline's 60 / 30 / 10 balance: blue for actions, navy and Soft Blue for structure, and the accents only on status.

- **Brilliant Blue `#3c7efd`**: primary buttons, the active nav underline, focus rings, selection and checkboxes. Button fills use `#2f6feb`, one step darker, so white labels pass 4.5:1.
- **Deep Navy `#0b1d3a`**: text, the header bar and the active filter chip.
- **Soft Blue `#eaf2ff`**: the page background; cards sit on it in white.
- **Golden Yellow `#ffc400`**: act now. Used for blocking items, RENEW NOW, items to approve, the to-check count, notices and the prototype tag.
- **Action Coral `#ff4f6d`**: expired and urgent. It colours the count dot. Status fills and error text use darker corals (`#d6304f`, `#c2183a`) so the words stay readable.
- **Trust Teal `#00a6a6`**: clear, paid, eligible, valid and ready. Shown as teal-tinted pills with dark teal text (`#00706f`).

### Named Rules
**One Accent Per Message.** Each status gets one accent: yellow means act now, coral means expired, teal means clear. Never mix two on one element, and never use an accent as decoration.

**Brand Hex Marks, Deep Shade Speaks.** The exact brand hex is used for shapes: dots, rings, underlines, and fills behind navy text. Where white or coloured text sits on an accent, the darker shade above takes over, so every word passes WCAG AA.

**The Word First Rule.** Every status is a word in a pill; colour only backs it up.

## Typography

There are two typefaces, as the guideline sets. Both are from Fontshare, under the ITF Free Font License (`app/static/fonts/FONTSHARE-LICENSE.txt`). They are hosted in `app/static/fonts/` as variable woff2 files, because the content security policy allows no font CDN.

- **Clash Display 600** is for:
  - page titles (2rem) and section titles (1.375rem);
  - the big figures: counts (2.25rem), days left, net pay and boarding-pass values.
- **Satoshi**: body text 400 at 16px, row names 600, buttons 700. Numbers use tabular figures.
- **Labels**: Satoshi 700 at 0.6875rem, in capitals tracked 0.08em, in steel. This covers column headers, count labels, panel labels and status words. It's the same small spec-sheet style the guideline's own slides use.

Satoshi takes over every figure the old design set in a monospace font, so there is no third typeface.

## Layout

Content is at most 1240px wide, with 32px page padding (16px on phones). Each page opens with its title and the count bar, then its board. Forms are narrow (440px). Two-column panels stack under 600px.

## Elevation & Depth

Flat, like the guideline's cards: a 1px `rule` border and a change of tone (white on Soft Blue), no shadows.

## Shapes

Cards and boards have a 14px radius, buttons and fields 8px. Status words and filter chips are pills. Count dots are circles.

## Components

### Header Bar
Deep Navy. It opens with the LoadShare Networks logo (from loadshare.net, in `app/static/img/`) at 128px wide on a white rounded tile, as on the guideline's closing slide. Then Relay Tower in Clash Display and the yellow "Prototype · fake data" pill. Nav links are in `bar-text`; the current page is white with a 3px Brilliant Blue underline.

### Count Bar
A Clash Display figure, then a small tracked label with a dot. The dot is coral for expired, yellow for act now and teal for ready; otherwise it's an empty steel ring.

### Ranked Board (Signature)
A white rounded card with a Soft-Blue-tinted header row of tracked labels, hairline rows and a `surface-2` hover. The soonest or most urgent row comes first. On phones each row becomes a stacked card.

### Status Words
Pills in Satoshi 700 capitals at 0.6875rem:
- EXPIRED, LAPSED, BANK REJECTED: darker coral fill, white text.
- BLOCKING, RENEW NOW, TO APPROVE, HELD, BLOCKED: Golden Yellow fill, navy text.
- DUE SOON, WARN, TO PAY, DISPUTED: navy outline.
- UPCOMING, DRAFT, MATCHED: steel outline.
- VALID, CLEAR, ELIGIBLE, PAID, ACTIVE, DONE: teal tint, dark teal text.

### Buttons
- **Primary**: action blue with a white 700 label, 8px radius, 44px tall.
- **Secondary**: white with a `field-rule` border that turns blue on hover.
- **Quiet**: underlined steel text, for row actions.

Anything destructive goes through a confirm page with a plain Cancel link.

### Panel
A white card with a 14px radius. Its header is a bold Satoshi title, with a small tracked label on the right, above a hairline.

### Inputs
48px tall, with a 1.5px `field-rule` border (3:1 against white) and an 8px radius. On focus the border turns Brilliant Blue with a soft blue ring. Invalid fields get a coral border and coral error text that says how to fix it.

### Notice
A yellow tint with a full 1.5px yellow border, 14px radius and `role="status"`. Never a stripe down one side.

### Boarding-pass Segments
Side-by-side boxes split by hairlines, each a tracked label over a Clash Display value. Used for the one-time password and a vehicle's details.

### Work Queue
Home is a ranked board of exceptions. Each row has its severity as a status word (BLOCKING in yellow; DUE SOON, PAYROLL and PAYOUT outlined), then the owner, due date and one next step. Rows with nothing to do never appear.

### Steps
A payroll run's six steps and a workflow's stages, one row each: the step on the left, its state as a status word on the right. Only the step that needs a person now is yellow.

### Gate Words
A rider's roster gate is worked out, never typed:
- ELIGIBLE: teal.
- BLOCKED: yellow (act now).
- WARN: navy outline.
- Onboarding, leave or exited: quiet steel text.

## Do's and Don'ts

### Do:
- Do rank every list by urgency, and make the days or amount the largest figure in its row.
- Do style only through classes in `app/static/app.css` using the `:root` tokens, so the strict CSP holds.
- Do keep every text and colour pair at WCAG AA; use the darker shades for words on accents.
- Do keep tap targets at 44px or more.

### Don't:
- Don't redraw, recolour, stretch, rotate or shadow the logo, or show it under 120px wide (guideline, Logo Usage).
- Don't use gradients, shadows, or a coloured stripe down one side of a card.
- Don't put more than one accent on one element, or use an accent as decoration.
- Don't add a third typeface, scripts or outlined display type.
- Don't add inline `style` attributes, inline scripts or any JavaScript.
- Don't let colour carry meaning alone.
