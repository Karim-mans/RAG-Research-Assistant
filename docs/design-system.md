# Design system

The site's look, written down once so every page and chart follows it. The direction is "Ledger", chosen by Karim on 2026-12-16 from three candidates tried in an interactive prototype: a plain public-record look, with every edition of a forecast always visible behind the one being read.

The prototype that fixed this look: https://claude.ai/artifact/XUZQzryTx6Sg7YMTV5LD1B (direction B).

## Principles

- **Facts and forecasts never look alike.** History, forecast, outcome and latest observation each have their own colour and their own line style, so they stay apart in greyscale and for colour-blind readers.
- **Every edition is on the record.** A forecast chart draws the earlier editions faintly behind the one in focus, so a revision is visible before anyone reads a number.
- **One bold thing per page.** The blue headline band is the only strong colour field. Everything below it is quiet: white panels, hairline rules, dark text.
- **Plain words.** Sentence case everywhere, labels say what a thing is ("Show earlier editions", "What happened"), and terms follow `GLOSSARY.md` (revision, realisation, correction, outcome, latest observation).
- **Phone first.** Most visitors arrive from a LinkedIn link on a phone; every page is designed at 375 px wide first.

## Colour

Light theme (default):

| Token | Value | Use |
|---|---|---|
| `--bg` | `#f6f7f9` | Page ground |
| `--panel` | `#ffffff` | Panels, cards, the point details box |
| `--ink` | `#1b1f24` | Text and history lines |
| `--soft` | `#4f5761` | Secondary text, axis labels (6.8:1 on `--bg`) |
| `--rule` | `#c9ced6` | Hairlines, grid lines, panel borders |
| `--band` | `#174a7c` | The headline band and the current tab's underline (white text on it is 9.1:1) |
| `--band-soft` | `#dce7f2` | Body text on the band (7.3:1) |
| `--focus` | `#2f6fb2` | Keyboard focus ring |

The band's blue is the site's own. It is deliberately not the US Web Design System's `#005ea2`: the site quotes EIA but must never look like an EIA or government page.

Dark theme (follows `prefers-color-scheme`; same idea at night):

| Token | Value |
|---|---|
| `--bg` | `#11161c` |
| `--panel` | `#1a2129` |
| `--ink` | `#e8edf2` |
| `--soft` | `#a7b1bc` |
| `--rule` | `#2e3843` |
| `--band` | `#123a61` |
| `--band-soft` | `#c9d8e8` |

## Type

- **Public Sans** (Google Fonts, SIL Open Font License) for everything; fallback `system-ui, sans-serif`. One family keeps the record-like plainness.
- Weights: 400 body, 600 labels and small headings, 800 page titles only.
- Scale: page title `clamp(30px, 4.2vw, 46px)` with line-height 1.06; section heading 20 px; body 16 px (17 px for long answers) with line-height 1.55; small text 14 px; nothing below 13 px.
- Line length under 70 characters for prose; figures in tables use `font-variant-numeric: tabular-nums`.
- No all-caps labels, no monospace labels, no coloured word inside a headline.

## Spacing and shape

- Spacing steps: 4, 8, 12, 16, 24, 32, 48 px. Page gutters `clamp(16px, 4vw, 40px)`; content up to 1240 px wide.
- Corners: 2 px on buttons and panels (square, record-like); 999 px only on pills.
- No shadows except the open mobile menu and dialogs.
- Touch targets at least 44 px; inputs 16 px so phones do not zoom.

## Components

- **Navigation bar.** Site name on the left, tabs on the right; the current tab is marked with `aria-current="page"` and a 3 px `--band` underline. Below 1060 px the tabs collapse behind a "Menu" button that opens a full-width list. Tabs for unfinished pages are not shown. The dashboard stays out of the navigation.
- **Headline band.** Full-width `--band` field holding the page title and one-paragraph lede. One per page, at the top.
- **Panel.** `--panel` ground, 1 px `--rule` border, 2 px corners, 16 px padding.
- **Step list.** For a story told in order (the featured change): numbered buttons in a row on desktop, stacked on phones; the active step has a 1 px `--band` border.
- **Edition timeline.** A range slider over the editions in order, named ticks under it (every other tick below 480 px), and the edition's name in its label. Arrow keys move one edition.
- **Toggles.** Checkbox with its label, 44 px tall row: "Show earlier editions", "Show what happened".
- **Point details.** A panel that answers a click on a point: value and unit, kind (history or forecast in this edition), edition with its modelling date, workbook file and cell, outcome and forecast error when there is one, and a link to EIA's file.
- **Quote.** EIA's own words in a block with a 3 px left rule in the outcome colour, followed by the report, page and a link.
- **Notices** (privacy, "not financial advice", evidence gaps): a panel with a `--rule` border; never a coloured alarm box.

## Charts

One chart style for the whole site.

| Mark | Look (light theme) | Meaning |
|---|---|---|
| History | `--ink` solid line, 2 px, small filled dots | Values an edition records as history |
| Forecast | `#2f6fb2` dashed line (7/5), 2.5 px, open dots | Values the edition in focus forecasts |
| Earlier editions | `#8aa9c4` solid line, 1.4 px | Other editions' forecasts, always drawn as context; never the only carrier of a fact (2.3:1 contrast) |
| Outcome | `#b42318` solid line, 3 px, filled dots | What happened, as the newest edition records it |
| Latest observation | `#6b4fa1` open diamonds, no line | Provisional daily or weekly values from the publisher's data service; never joined to the outcome line |
| Edition marker | `--ink` dotted vertical line with the edition's name at its foot | The last historical month of the edition in focus |

In the dark theme the same marks use `--ink` for history, `#6fa3dc` for forecasts, `#4d6680` for earlier editions, `#ff7b6b` for the outcome and `#b39ddb` for latest observations.

- Axes: horizontal grid lines only, in `--rule`; units on the value axis ("$2", "$4"); month labels in short form ("Jan 2026"), fewer on phones.
- Callouts: one per chart at most, a 1 px leader line and a 15 px semibold label, placed in clear space.
- A legend sits under the chart as short line samples with words; where space allows, label lines in place instead.
- Interaction: hover or tap shows the nearest point; click or Enter opens point details; arrow keys move between points of the line in focus; the chart has an `aria-label` naming the series and unit, and each point a label with month, value and kind.
- Motion: only in answer to an action (revealing the outcome fades in); none under `prefers-reduced-motion`.

## Chart library: visx

The site's charts are built with [visx](https://airbnb.io/visx/) (`@visx/scale`, `@visx/shape`, `@visx/axis`, `@visx/event`, `@visx/voronoi` as needed). Reasons:

- It renders plain SVG from React components, so the four kinds of mark above, the edition marker and the callout are styled exactly as written here, with no theme to fight.
- Overlaid editions are just more `LinePath`s; the edition marker is a `Line`.
- Nearest-point hit testing (`@visx/voronoi`) makes single points easy to tap on a phone without 44 px dots.
- Keyboard focus and screen-reader labels are ordinary React elements, so arrow-key moves between points and the timeline are ours to write and test.
- It is modular: only the packages used are installed, which keeps the bundle small.
- Karim wants the site built in React (it is what job postings ask for); visx keeps the charts in React too.

Recharts was the alternative: quicker to start, but harder to give dashed forecasts, keyboard access and custom marks.

## Pages and navigation

Tab order: Home, Forecast Explorer, Latest changes, Research Assistant, Shared Research, Sources, How It Works, MCP.

The main page is a **Home page**: a featured change (chart and short story), the three latest changes, suggested investigations and an ask box that hands the question to the Research Assistant.

How It Works, in this order: where the numbers come from; the three kinds of change (revision, realisation, correction) with outcome and latest observation; how an investigation finds its evidence (date cutoff, citations, review); how answers are checked (evaluations); the limits (23 editions, few points behind each accuracy figure, not financial advice); data access through MCP.
