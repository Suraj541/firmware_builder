---
name: "ESP Firmware Studio"
description: "A precision dark-mode embedded developer workstation design system for visual IoT firmware mixing, GPIO pinout validation, and browser USB flashing."
---

## Overview

ESP Firmware Studio is a dark-mode developer workstation built for embedded systems engineers, makers, and IoT prototypers working with Espressif ESP32 and ESP8266 microcontrollers. The aesthetic is crisp, high-contrast, and instrument-grade: abyssal obsidian and deep pine-teal surfaces paired with crisp ocean-teal interactive accents, pure white typography, and strict semantic color coding for hardware pin safety.

## Colors

The palette is anchored by the uploaded **Deep Teal & Obsidian** swatch (`#010001`, `#133336`, `#285F6B`, `#367D8A`, `#FFFFFF`). Deep obsidian-teal surfaces (`#050A0B` to `#204A4F`) prevent halation while keeping dense pinout tables and UART terminal logs crisp, paired with `#367D8A` / `#8DD1DF` teal accents and `#FFFFFF` high-contrast text.

- **Primary:** Ocean-teal (`#8DD1DF` / `#367D8A`) for active controls, selected chip targets, and primary build/flash actions.
- **Surface Hierarchy:** Stepped abyssal teal containers (`surface-container-lowest` `#050A0B` for terminal logs, `surface` `#091517` for workspace canvas, `surface-container` `#133336` for panels, `surface-container-high` `#183C40` for interactive cards).
- **Hardware Safety Semantics:** `safe` (Green) for general-purpose GPIOs, `caution` (Amber) for input-only GPIOs 34–39, and `blocked` (Red) for strapping pins 0/2/12/15.

```yaml
colors:
  safe: "#4ADE80"
  on-safe: "#052E16"
  safe-container: "#14532D"
  on-safe-container: "#BBF7D0"
  caution: "#FBBF24"
  on-caution: "#451A03"
  caution-container: "#78350F"
  on-caution-container: "#FEF3C7"
  blocked: "#F87171"
  on-blocked: "#450A0A"
  blocked-container: "#7F1D1D"
  on-blocked-container: "#FECACA"
  light:
    primary: "#146471"
    on-primary: "#FFFFFF"
    primary-container: "#367D8A"
    on-primary-container: "#FFFFFF"
    secondary: "#285F6B"
    on-secondary: "#FFFFFF"
    secondary-container: "#CAE4EA"
    on-secondary-container: "#133336"
    tertiary: "#804F22"
    on-tertiary: "#FFFFFF"
    tertiary-container: "#9D6738"
    on-tertiary-container: "#FFF9F7"
    error: "#BA1A1A"
    on-error: "#FFFFFF"
    error-container: "#FFDAD6"
    on-error-container: "#93000A"
    background: "#F4FDFF"
    on-background: "#091517"
    surface: "#F4FDFF"
    surface-dim: "#BFE0E4"
    surface-bright: "#FFFFFF"
    surface-container-lowest: "#FFFFFF"
    surface-container-low: "#E6F8FA"
    surface-container: "#DAF2F5"
    surface-container-high: "#CDEEF2"
    surface-container-highest: "#C7E9EC"
    on-surface: "#091517"
    surface-variant: "#DBE4E6"
    on-surface-variant: "#285F6B"
    outline: "#367D8A"
    outline-variant: "#BFC8CA"
  dark:
    primary: "#8DD1DF"
    on-primary: "#00363E"
    primary-container: "#367D8A"
    on-primary-container: "#FFFFFF"
    secondary: "#B1CBD1"
    on-secondary: "#133336"
    secondary-container: "#285F6B"
    on-secondary-container: "#FFFFFF"
    tertiary: "#FBB982"
    on-tertiary: "#4D2700"
    tertiary-container: "#9D6738"
    on-tertiary-container: "#FFF9F7"
    error: "#FFB4AB"
    on-error: "#690005"
    error-container: "#93000A"
    on-error-container: "#FFDAD6"
    background: "#091517"
    on-background: "#FFFFFF"
    surface: "#091517"
    surface-dim: "#050A0B"
    surface-bright: "#204A4F"
    surface-container-lowest: "#050A0B"
    surface-container-low: "#0D2022"
    surface-container: "#133336"
    surface-container-high: "#183C40"
    surface-container-highest: "#204A4F"
    on-surface: "#FFFFFF"
    surface-variant: "#285F6B"
    on-surface-variant: "#BBD2D7"
    outline: "#367D8A"
    outline-variant: "#285F6B"
```

## Typography

The typography system pairs **Mulish** for crisp geometric headings and panel titles, **Instrument Sans** for dense UI controls and feature descriptions, and **Spline Sans Mono** for GPIO pin numbers, flash byte sizes, C++ identifiers, and live QEMU UART serial logs. Numeric metrics and pin assignments always use `tabular-nums` so columns align cleanly.

```yaml
typography:
  headline-lg:
    fontFamily: "Mulish"
    fontSize: 24px
    fontWeight: 700
    lineHeight: 30px
    letterSpacing: -0.3px
  headline-md:
    fontFamily: "Mulish"
    fontSize: 18px
    fontWeight: 700
    lineHeight: 24px
    letterSpacing: -0.2px
  headline-sm:
    fontFamily: "Mulish"
    fontSize: 15px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: -0.1px
  body-md:
    fontFamily: "Instrument Sans"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 20px
    letterSpacing: 0px
  body-sm:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 17px
    letterSpacing: 0.1px
  label-lg:
    fontFamily: "Instrument Sans"
    fontSize: 13px
    fontWeight: 600
    lineHeight: 18px
    letterSpacing: 0.1px
  label-sm:
    fontFamily: "Instrument Sans"
    fontSize: 12px
    fontWeight: 600
    lineHeight: 14px
    letterSpacing: 0.3px
  mono-md:
    fontFamily: "Spline Sans Mono"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "Spline Sans Mono"
    fontSize: 12px
    fontWeight: 500
    lineHeight: 16px
    letterSpacing: 0px
```

## Layout & Spacing

ESP Firmware Studio uses a full-viewport **3-Column Workstation Grid** (`1280px+` desktop) anchored beneath a compact 60px top navigation bar. Columns are separated by 1px `outline-variant` hairlines and internal padding follows a strict 4px/8px base unit (`4px`, `8px`, `12px`, `16px`, `20px`, `24px`). On smaller viewports (`< 1024px`), the three columns stack vertically into focused panels.

```yaml
spacing:
  gutter-xs: 4px
  gutter-sm: 8px
  gutter-md: 12px
  gutter-lg: 16px
  gutter-xl: 24px
  section: 32px
  page-margin: 16px
```

## Elevation & Depth

Hierarchy relies on **tonal surface stepping** and **1px low-contrast outlines** (`outline-variant` `#285F6B`) rather than heavy drop shadows. Terminal and code log wells drop down to `surface-container-lowest` (`#050A0B`), while interactive feature cards and hardware pinout boards sit on `surface-container-high` (`#183C40`). Slide-over drawers (such as AI Provider Settings) use a dark scrim (`rgba(5, 10, 11, 0.72)`) and crisp `outline-variant` border.

## Shapes

Technical precision calls for tight, purposeful corner radii: `6px` for inputs, badges, and terminal wells, `8px` for buttons and feature cards, `12px` for primary workstation panels, and `9999px` for status pills and toggle switches.

```yaml
rounded:
  sm: 4px
  DEFAULT: 6px
  md: 8px
  lg: 12px
  xl: 16px
  full: 9999px
```

## Motion & Micro-interaction

Interactions are immediate and mechanical. Toggle switches, filter pills, and tab transitions settle within `120ms` using `ease-out`. Slide-over drawers and pipeline step transitions use `220ms` with a decelerating curve. Only `transform`, `opacity`, and color properties are animated.

```yaml
motion:
  state-change:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 220ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-exit:
    duration: 150ms
    delay: 0ms
    timingFunction: cubic-bezier(0.3, 0, 1, 1)
```

## Voice & Content Strategy

Copy is concise, technical, and action-oriented. Use sentence case for labels and headings, exact Espressif chip identifiers (`ESP32-S3`, `GPIO 34–39`), and explicit byte/kilobyte units (`+45 KB`, `1.42 MB / 4.00 MB`). Primary actions name the exact hardware outcome (`Merge, Simulate & Build .BIN`, `Flash to ESP via USB`, `Download Merged .BIN`).

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
- **Tabs** → `@components/tabs.html` — `tabs-horizontal`, `tabs-with-icon`
- **Toggle** → `@components/toggle.html` — `toggle-standard`, `toggle-label`, `toggle-description`
