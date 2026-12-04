---
name: "Mutual Fund Facts Assistant"
description: "Institutional, compliance-first light-mode design system for a facts-only Indian mutual fund FAQ assistant."
---

## Overview

Mutual Fund Facts Assistant is a compliance-first investor-education utility designed to feel like an official regulatory or AMC help desk rather than a consumer fintech or trading app. The interface prioritizes trust, clarity, and restraint: generous whitespace, calm editorial hierarchy, warm paper-like surfaces, and a single muted deep-teal accent for primary actions and verified source links.

- **Audience:** Retail mutual fund investors in India and AMC/distributor support teams verifying scheme facts.
- **Design Style:** Institutional Minimalism — daylight-office light mode, crisp low-contrast structural borders, subtle document-paper warmth, zero decorative gradients, zero charts, and zero conversational bot chrome.
- **Hard Restraints:** No neon, no purple gradients, no stock-market red/green dashboards, no glassmorphism/blur, no dark mode toggle, no rankings, and no "AI-powered" badges.

## Colors

The palette pairs deep charcoal-navy ink (`#131C26`) against warm archival paper surfaces (`#F8F7F4` and `#FFFFFF`) with a single muted institutional teal (`#00433E` / `#0F5C56`) reserved strictly for primary actions and official source citations. Warm amber-earth (`#5E2E19` / `#F7EFEA`) is used calmly for polite refusals and protective PII notices without alarming error-red chrome.

- **Primary:** Muted institutional teal for the "Get facts" action, active focus rings, and official AMC/AMFI/SEBI source links.
- **Secondary:** Soft sage-slate for the persistent "Facts-only. No investment advice." trust strip and quiet scheme badges.
- **Tertiary / Caution:** Warm umber-ochre for neutral refusal and protective PII boundary notices.
- **Surface:** Warm off-white archival paper (`#F8F7F4`) with crisp white (`#FFFFFF`) answer sheets and subtle stone-gray (`#D8D5CE`) hairline rules.

```yaml
colors:
  trust-bg: "#E9F1EF"
  trust-border: "#B7CFC9"
  on-trust: "#0F3D38"
  caution-bg: "#F8F2EC"
  caution-border: "#DEC8B8"
  on-caution: "#5E2E19"
  protective-bg: "#F6ECEA"
  protective-border: "#D8B6AF"
  on-protective: "#6B1D1A"
  light:
    primary: "#00433E"
    on-primary: "#FFFFFF"
    primary-container: "#0F5C56"
    on-primary-container: "#FFFFFF"
    secondary: "#4B6360"
    on-secondary: "#FFFFFF"
    secondary-container: "#DCE8E5"
    on-secondary-container: "#1D3532"
    tertiary: "#5E2E19"
    on-tertiary: "#FFFFFF"
    tertiary-container: "#F8F2EC"
    on-tertiary-container: "#5E2E19"
    error: "#8C1D18"
    on-error: "#FFFFFF"
    error-container: "#F6ECEA"
    on-error-container: "#6B1D1A"
    background: "#F8F7F4"
    on-background: "#131C26"
    surface: "#F8F7F4"
    surface-dim: "#E6E3DC"
    surface-bright: "#FFFFFF"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#F3F1EC"
    surface-container: "#ECEAE3"
    surface-container-high: "#E4E1D9"
    surface-container-highest: "#DDD9D0"
    on-surface: "#131C26"
    surface-variant: "#E3E5E1"
    on-surface-variant: "#3F4947"
    outline: "#666E6C"
    outline-variant: "#D5D2CA"
    inverse-surface: "#28313B"
    inverse-on-surface: "#F3F1EC"
    inverse-primary: "#90D3CB"
  dark:
    primary: "#90D3CB"
    on-primary: "#003733"
    primary-container: "#0F5C56"
    on-primary-container: "#FFFFFF"
    secondary: "#B2CCC8"
    on-secondary: "#1D3532"
    secondary-container: "#334B48"
    on-secondary-container: "#E0ECEA"
    tertiary: "#FFB598"
    on-tertiary: "#51230F"
    tertiary-container: "#7A442D"
    on-tertiary-container: "#FFEDE7"
    error: "#FFB4AB"
    on-error: "#690005"
    error-container: "#93000A"
    on-error-container: "#FFDAD6"
    background: "#0B141D"
    on-background: "#DAE3F0"
    surface: "#0B141D"
    surface-dim: "#0B141D"
    surface-bright: "#313A44"
    surface-container-lowest: "#060F18"
    surface-container-low: "#131C26"
    surface-container: "#18202A"
    surface-container-high: "#222B35"
    surface-container-highest: "#2D3640"
    on-surface: "#DAE3F0"
    surface-variant: "#3F4947"
    on-surface-variant: "#BEC9C6"
    outline: "#899391"
    outline-variant: "#3F4947"
    inverse-surface: "#DAE3F0"
    inverse-on-surface: "#28313B"
    inverse-primary: "#226962"
```

## Typography

A restrained two-family hierarchy: **Crimson Pro** (an editorial old-style serif) is used exclusively for the hero-level product title to establish institutional authority, while **PT Sans** (a crisp humanist sans-serif) handles all UI controls, scheme rosters, disclaimers, and answer prose. **Source Code Pro** is reserved for document dates and reference metadata where tabular precision helps scanning.

```yaml
typography:
  display-lg:
    fontFamily: "Crimson Pro"
    fontSize: 40px
    fontWeight: 600
    lineHeight: 46px
    letterSpacing: -0.5px
  display-lg-mobile:
    fontFamily: "Crimson Pro"
    fontSize: 30px
    fontWeight: 600
    lineHeight: 36px
    letterSpacing: -0.25px
  headline-md:
    fontFamily: "PT Sans"
    fontSize: 20px
    fontWeight: 700
    lineHeight: 28px
    letterSpacing: -0.1px
  title-md:
    fontFamily: "PT Sans"
    fontSize: 16px
    fontWeight: 700
    lineHeight: 24px
    letterSpacing: 0px
  body-lg:
    fontFamily: "PT Sans"
    fontSize: 17px
    fontWeight: 400
    lineHeight: 27px
    letterSpacing: 0px
  body-md:
    fontFamily: "PT Sans"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 23px
    letterSpacing: 0px
  body-sm:
    fontFamily: "PT Sans"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 19px
    letterSpacing: 0px
  label-lg:
    fontFamily: "PT Sans"
    fontSize: 15px
    fontWeight: 700
    lineHeight: 20px
    letterSpacing: 0.1px
  label-md:
    fontFamily: "PT Sans"
    fontSize: 13px
    fontWeight: 700
    lineHeight: 18px
    letterSpacing: 0.2px
  label-sm:
    fontFamily: "PT Sans"
    fontSize: 12px
    fontWeight: 700
    lineHeight: 16px
    letterSpacing: 0.25px
  mono-sm:
    fontFamily: "Source Code Pro"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

A focused single-column document layout (`max-width: 760px` centered within a generous `1280px` desktop canvas, fluid `16px`–`20px` side margins on `390px` mobile). Everything above the answer region composes cleanly in the first viewport: brand header, persistent disclaimer strip, quiet AMC-grouped scheme roster, three example question pills, and the ask input with primary button. A strict `4px` / `8px` spacing grid keeps all stacked blocks aligned.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 16px
  gutter-lg: 24px
  gutter-xl: 32px
  section: 40px
  page-margin: 24px
```

## Elevation & Depth

Flat archival document layering with **low-contrast hairline outlines** (`1px solid outline-variant`) and subtle tonal shifts between the warm off-white page ground (`#F8F7F4`), the quiet secondary roster surface (`#F3F1EC`), and the crisp white answer sheet (`#FFFFFF`). Shadows are omitted on standard containers to preserve a printed-bulletin feel; only a subtle `1px` border and crisp focus ring (`2px solid primary`) communicate interactive state.

## Shapes

Disciplined, architectural corner radii — small enough (`4px`–`8px`) to feel institutional and document-like rather than playful, with full-pill radii reserved strictly for the three quiet example question chips.

```yaml
rounded:
  sm: 4px
  DEFAULT: 6px
  md: 8px
  lg: 12px
  full: 9999px
```

## Motion & Micro-interaction

Motion is minimal and strictly functional. The answer panel enters with a gentle opacity fade (`180ms ease-out`), and the primary "Get facts" button uses a subtle `100ms` background-color and `1px` press state. No bouncing, no pulsing dots, no typing indicators, and no decorative animations. Honours `prefers-reduced-motion`.

```yaml
motion:
  state-change:
    duration: 100ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 180ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-exit:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-in
```

## Voice & Content Strategy

- **Tone of voice:** Institutional, calm, objective, and transparent. Never conversational, witty, or apologetic in a chatty way ("Sure, I'd love to help!" is forbidden).
- **Capitalisation:** Sentence case across all headings, labels, chips, and buttons.
- **Terminology:** Always use "Direct Growth", "scheme" (not "stock" or "pick"), "official documents", and "AMC" (Asset Management Company).
- **Action labels:** Direct and factual ("Get facts").
- **State copy:** Honest and bounded — factual answers state 1–3 concise sentences followed by a clear `Source:` link and `Last updated from sources:` footer; refusals and abstentions state clearly what is outside scope or absent from the official corpus without guessing.
- **Numbers & dates:** Tabular numerals for percentages, rupee amounts, and source dates (`DD MMM YYYY`, e.g., `31 Oct 2025`).

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Banner** → `@components/banner.html` — `banner-info`, `banner-with-action`, `banner-dismissible`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Chip** → `@components/chip.html` — `chip-action`, `chip-input`, `chip-with-icon`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
