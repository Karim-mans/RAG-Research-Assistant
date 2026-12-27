# Design system

The site's look, written down once so every page and chart follows it: a plain public-record look ("Ledger"), with every edition of a forecast always visible behind the one being read. The web page itself is in [web/](../web/); how to run it is in the [usage guide](usage.md#run-the-web-page-and-its-api).

## Principles

- **Facts and forecasts never look alike.** History, forecast, outcome and latest observation each have their own colour and their own line style, so they stay apart in greyscale and for colour-blind readers.
- **Every edition is on the record.** A forecast chart draws the earlier editions faintly behind the one in focus, so a revision is visible before anyone reads a number.
- **One bold thing per page.** The headline band is the one large field of strong colour, and on Home and the topic pages it holds the page's picture: its forecast, drawn large. Below it, colour only marks things to press and the few panels worth finding; the rest is white ground, hairline rules and dark text.
- **A colour for each topic.** Oil, Gas, Electricity and Renewables each have their own colour, the two Economy pages share one, and every other page has the site's blue. A topic's colour tells where the visitor is and never what a line in a chart means: the chart marks look the same on every page.
- **Plain words.** Sentence case everywhere, labels say what a thing is ("Show earlier editions", "What happened"), and terms follow `GLOSSARY.md` (revision, realisation, correction, outcome, latest observation).
- **Phone first.** Most visitors arrive from a LinkedIn link on a phone; every page is designed at 375 px wide first.

## Colour

Each token has a light value (the default) and a dark value (used under `prefers-color-scheme: dark`; the same idea at night). Ratios are against `--bg` in the same theme.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#ffffff` | `#11161c` | Page ground |
| `--panel` | `#ffffff` | `#1a2129` | Panels, the point details box, tooltips |
| `--ink` | `#1b1f24` (16.6:1) | `#e8edf2` (15.4:1) | Text and history lines |
| `--soft` | `#4f5761` (7.3:1) | `#a7b1bc` (8.4:1) | Secondary text, axis labels |
| `--rule` | `#cfd6df` | `#2e3843` | Hairlines, grid lines, panel borders |
| `--action` | `#0f4c9c` | `#2a6abb` | Filled buttons, the pressed step of a story and the cited words in a passage, always under white text; the same blue on every page |
| `--focus` | `#1f66b8` | `#6fa3dc` | Keyboard focus ring (white in the footer) |
| `--forecast` | `#1f66b8` (5.8:1) | `#6fa3dc` (6.9:1) | Forecast lines and links |
| `--earlier` | `#7590ab` (3.3:1) | `#5f7b98` (4.1:1) | Earlier editions' lines |
| `--outcome` | `#b42318` (6.6:1) | `#ff7b6b` (7.2:1) | Outcome lines and quote rules |
| `--observed` | `#b07a00` (3.7:1) | `#f0c04a` (10.7:1) | Latest observation marks, daily and weekly lines, significant events; never text |
| `--footer`, `--on-footer` | `#16283f`, `#dbe4ef` | `#0b1420`, `#dbe4ef` | The footer and its text; its links are white |

The page's own colour is four tokens, set by `data-topic` round the page (`web/src/Site.tsx`) and round each of Home's links to the topic pages. They are in `web/src/ledger.css`:

| Page | `--band`, light and dark | `--tint`, light and dark | `--accent`, light and dark |
|---|---|---|---|
| The site: Home and every page not named below | `#0f4c9c`, `#123f7d` | `#e8f0fb`, `#16263a` | `#0f4c9c`, `#6fa3dc` |
| Oil | `#8a3f12`, `#79380f` | `#fbeee4`, `#2c2018` | `#8a3f12`, `#e79a66` |
| Gas | `#0b6464`, `#0b5555` | `#e1f2f0`, `#12292a` | `#0b6464`, `#5cc0b8` |
| Electricity | `#f4b912`, `#d3a017` | `#fff5d6`, `#2b2614` | `#8a6500`, `#f0bf3a` |
| Renewables | `#23713d`, `#1d5f34` | `#e5f3e8`, `#16291c` | `#23713d`, `#6cc488` |
| Economy (Inflation, Interest rates) | `#7c2d5e`, `#6b2751` | `#f8eaf2`, `#2c1a26` | `#7c2d5e`, `#e08ab8` |

`--band` fills the headline band and Home's link to the page. `--on-band` is the text on it: white (at least 6:1), and dark ink on Electricity's yellow (at least 6.9:1). `--tint` is a pale panel for the line above a chart, a note, the news meter, the question box and the replay's step; `--ink`, `--soft` and links all reach 4.5:1 on it. No chart stands on a tint, where `--earlier` would fall below 3:1. `--accent` underlines the current tab.

Every chart colour reaches at least 3:1 against both the page and a panel, the minimum for graphical marks. The forecast, outcome and observation colours were also checked against each other for red-green and blue-yellow colour blindness, light and dark; run that check again before changing one. The band's blue is the site's own, not the US Web Design System's `#005ea2`: the site quotes EIA and must never look like an EIA or government page.

## Type

- **Public Sans** (Google Fonts, SIL Open Font License) for everything; fallback `system-ui, sans-serif`. One family keeps the record-like plainness.
- Weights: 400 body, 600 labels and small headings, 800 page titles, Home's featured change and the headline chart's figures.
- Scale: page title `clamp(30px, 4.2vw, 46px)` with line-height 1.06, or `clamp(34px, 4.6vw, 58px)` beside a headline chart; section heading 20 px, except Home's featured change at `clamp(26px, 3.6vw, 40px)`; a change card's new value 30 px; body 16 px (17 px for long answers) with line-height 1.55; small text 14 px; nothing below 13 px.
- Line length under 70 characters for prose; figures in tables use `font-variant-numeric: tabular-nums`.
- No all-caps labels, no monospace labels, no coloured word inside a headline.

## Spacing and shape

- Spacing steps: 4, 8, 12, 16, 24, 32, 48 px. Page gutters `clamp(16px, 4vw, 40px)`; content up to 1240 px wide.
- Corners: 2 px on buttons and panels (square, record-like); 999 px only on pills.
- No shadows except open menus and dialogs.
- Touch targets at least 44 px; inputs 16 px so phones do not zoom.

## Components

- **Navigation bar.** Site name on the left, tabs on the right; the current tab is marked with `aria-current="page"` and a 3 px `--accent` underline. Related pages share a menu (Energy, About): a button with `aria-expanded` and `aria-controls` that opens its list on a press, never on hover. Its button carries the underline when the current page is inside. One menu is open at a time; Escape closes it and returns focus to its button, and so do a press elsewhere, tabbing past its last page and choosing a page, without moving the focus. A menu is shown only once it has a page that works. A page that needs a published file is left out only when the server says there is no such file; when the look for it fails, as in a brief network fault, its link is shown and the file is looked for again (`useHas` in `web/src/publication.ts`). Below 1180 px the tabs collapse behind a "Menu" button that opens a full-width list; nothing in the bar wraps, so its height holds while fonts load and late tabs appear; the button carries `aria-expanded` and `aria-controls`, Escape closes the list and returns focus to the button, and choosing a tab closes it; menus inside that list open in place, and the first Escape closes the menu, the second the list. Tabs for unfinished pages are not shown. The dashboard stays out of the navigation.
- **Headline band.** Full-width `--band` field holding the page title and one-paragraph lede. One per page, at the top.
- **Headline chart** (`web/src/headline/`). On Home (Brent) and the topic pages (the first series shown), beside the title and under it below 760 px: what happened as a thick line in `--on-band`, the forecasts of earlier editions as thin faint lines behind, the newest forecast dashed in yellow `#ffd84a` (in ink on Electricity's yellow) with its last value written at its end, from the January of the year before the newest edition. A key names the unit and the three lines. On a topic page the latest daily or weekly value and this year's and next year's figures stand under it with their credit, so the first chart below does not repeat them; on Home a sentence names the outlooks drawn. It is one picture with its words in its `aria-label`, and has no tooltip or keyboard points: the charts below have those. Its place is held while the file loads. Without the file, or with the series taken off the site, the title stands alone. The replay has none, since it would give away how the replay ends.
- **Links to the topic pages.** On Home, a filled link for each topic in its own `--band` with a small picture (`web/src/topic/TopicIcon.tsx`) that only repeats the word, and one for the replay in the site's blue; five in a row, two beside each other on phones.
- **Panel.** `--panel` ground, 1 px `--rule` border, 2 px corners, 16 px padding.
- **Step list.** For a story told in order (the featured change): numbered buttons on `--tint` in a row on desktop, stacked on phones; the active step is filled with `--action`.
- **Edition timeline.** A range slider over the editions in order, named ticks under it (every other tick below 480 px), and the edition's name in its label. Arrow keys move one edition.
- **Toggles.** Checkbox with its label, 44 px tall row: "Show earlier editions", "Reveal what happened".
- **Forecast errors.** Once revealed, a table of each drawn forecast that has an outcome: edition, target month, months ahead, forecast, outcome with its edition, and error (forecast minus outcome, with its percentage; also against the first-reported outcome where that differs). On a phone each row becomes a block of labelled lines. The tooltip of such a point gives its error too.
- **Point details.** A panel that answers a click on a point: value and unit, kind (history or forecast in this edition), edition with its modelling date, workbook file and cell, outcome and forecast error when there is one, and a link to EIA's file.
- **Quote.** EIA's own words in a block with a 3 px left rule in `--outcome`, followed by the report, page and a link.
- **A series that is not shown**: one plain line naming it ("… is not shown on this site at present."), where its chart or change would be. EIA's items left out of the news list or the new documents get the same kind of line ("News from EIA is not shown on this site at present."). It is not an error, so no alert.
- **Section date.** One 14 px `--soft` line at the top of every section with data of its own: the state in `--ink` (Updated, Nothing new, Partly updated, Partly checked, Update failed, Late, Earlier version), a short reason where it needs one, then "Last change" and "Last checked". It keeps its place while it loads. No page carries one date for the whole site.
- **News meter.** On the Oil and Gas pages, a `--tint` panel after the charts: the section date line with the week, the sentence in 600 weight, the two marks as words and numbers ("81 of 100, high"), each over a hairline track split in thirds with an `--ink` dot that only repeats the words, then the price change, the weeks compared and a 14 px `--soft` line with the limits and credits. The marks sit side by side, stacked below 480 px.
- **Outside headlines.** The last part of a topic page: ruled rows on the page's own ground under a double rule, 14 px in `--soft` with outlet, title and time. No panel and no summary, and a line that says they are not checked by this site, so they never pass for news or briefing items.
- **Notices** (privacy, "not financial advice", evidence gaps): a panel with a `--rule` border; never a coloured alarm box. The privacy notice and the "not financial advice" line stay where they are today.
- **A part that cannot be drawn.** Each part of a page stands in a `Part` (`web/src/Part.tsx`). When a value in its file is missing or of another kind, its place says that it cannot be shown at the moment, and the menu, the question box and the other parts stay. A new section, chart or list entry that reads a data file goes in one too. Numbers, dates and words from a file are written through the shared formats or `web/src/known.ts`, which stop the part on a bad one: it never prints “NaN” or “Invalid Date”, or an empty value as 0.
- **Under a question box.** One small `--soft` line between the box and its button, the same on every page that takes a question: it may appear in Shared Research, so leave out personal details. The box for a reply to a clarifying question has its own above it, about the reply. What is stored and for how long stays on the Privacy page.

## Charts

One chart style for the whole site.

| Mark | Look (light theme) | Meaning |
|---|---|---|
| Mark | Look | Meaning |
|---|---|---|
| History | `--ink` solid line, 2 px, small filled dots | Values an edition records as history |
| Forecast | `--forecast` dashed line (7/5), 2.5 px, open dots | Values the edition in focus forecasts |
| Earlier editions | `--earlier` solid line, 1.4 px | Other editions' forecasts, always drawn behind as context; named in the tooltip on hover |
| Outcome | `--outcome` solid line, 3 px, filled dots | What happened, as the newest edition to record the month gives it; each dot names its edition and any different first-reported value, and a line under the toggle names the editions |
| Latest observation | `--observed` open diamonds, no line | Provisional daily or weekly values from the publisher's data service; never joined to the outcome line |
| Period forecast | `--forecast` open dot on a vertical range, its value beside it | An average forecast for a whole quarter, with the lowest and highest; drawn at the quarter's middle month, and no line joins two of them. It has no tooltip and no arrow-key stop: its average is printed, and the page's table gives the range |
| Daily or weekly values | `--observed` thin solid line, 1 px, no dots | On the topic pages: every daily price or weekly storage figure, joined to no monthly line |
| Estimate | `--ink` short-dashed line, 2 px, open dots in `--ink` | A month already over that the edition has only EIA's own estimate for; a line under the chart names the months |
| Edition marker | `--ink` dotted vertical line with the edition's name at its foot | The last month the edition in focus records as history; on the topic pages, the day the forecast was published ("Published 7 April 2026"); in the replay, the start of the month being forecast |

Forecast and outcome are close in lightness, so they always differ in line style too (dashed and thin against solid and thick).

- Axes: horizontal grid lines only, in `--rule`; units on the value axis ("$2", "$4"); month labels in short form ("Jan 2026"), fewer on phones and over long ranges, so that no two touch.
- Callouts: one per chart at most, a 1 px leader line and a 15 px semibold label, placed in clear space.
- A legend sits under the chart as short line samples with words; where space allows, label lines in place instead.
- Tooltip: a small `--panel` box with a `--rule` border and 2 px corners, beside the nearest point and never under the finger: month, value with unit, and the mark's name ("Forecast, Feb 2026 edition").
- Interaction: hover or tap shows the nearest point's tooltip; click or Enter opens point details (on Home and the topic pages it keeps the tooltip and the link to the Explorer opens at that month); arrow keys move between points of the line in focus; the chart has an `aria-label` naming the series and unit, and each point a label with month, value and kind.
- Motion: only in answer to an action (revealing the outcome fades in), but for the headline chart, whose earlier forecasts draw themselves once in about a second as the page opens; none under `prefers-reduced-motion`.

## Chart library: visx

The site's charts are built with [visx](https://airbnb.io/visx/) (`@visx/scale`, `@visx/shape`, `@visx/group`, `@visx/event`; the component is `web/src/chart/ForecastChart.tsx`). Reasons:

- It renders plain SVG from React components, so the four kinds of mark above, the edition marker and the callout are styled exactly as written here, with no theme to fight.
- Overlaid editions are just more `LinePath`s; the edition marker is a `Line`.
- A tap or hover anywhere over the plot picks the nearest month (`@visx/event` gives the pointer's position), so single points are easy to tap on a phone without 44 px dots. Where several editions' points share a month and each must be picked, `@visx/voronoi` does the same per point.
- Keyboard focus and screen-reader labels are ordinary React elements, so arrow-key moves between points and the timeline are ours to write and test.
- It is modular: only the packages used are installed, which keeps the bundle small.
- The site is React, and visx keeps the charts in React too, rather than a second rendering model.

## Pages and navigation

Tab order: Home, Energy (Oil, Gas, Electricity, Renewables), Economy (Inflation, Interest rates), Forecast Explorer, Latest changes, Research Assistant, Shared Research, About (Sources, How It Works, MCP). The browser's tab shows the page's name before the site's (`titleFor` in `web/src/Site.tsx`). An address with no page shows "Page not found" with links to Home and the Research Assistant. Shared Research lists each answer with its day in words ("14 December 2026"); with none shared it says so and links to the Research Assistant.

The **topic pages** (`/oil`, `/gas`, `/electricity`, `/renewables`) share one layout (`web/src/topic/TopicLayout.tsx`): a sentence saying what the page answers, the charts, the briefing's items, news, forecast accuracy, related pages, then other outlets' headlines. A part with nothing to show takes no room. The **briefing** (once publishing is on) leads Home with every item of the last briefing; a topic page shows the items about it from the newest briefing that has any. Each item gives its topics, region and day in `--soft`, its checked sentences, its sources and quotes under a disclosure (open on the briefing's own page, `/briefings/DAY`), and a follow-up that opens in the Research Assistant. A quote from a news outlet has a line under it in `--soft`: a news report, one passed on from another outlet it names, or a roundup of others' reports, its authors, and its licence with a link. A corrected briefing's own page lists each correction ("Corrected on DAY: note") above the items and links to its earlier versions, whose pages say they have since been corrected and link back; a withdrawn briefing's page shows only "This briefing was withdrawn on DAY: reason", the list marks the day "withdrawn", and Home and the topic pages skip it. With nothing published, the list says so and the address of a day without one says that no briefing was published there; both lead on to Latest changes, so neither is a dead end. An item resting on a switched-off series shows its labels and a notice in its place, with no sources or follow-up. A line says it is written by AI from checked sources and is not financial advice; on a quiet, late, failed or held night (no briefing written, for instance while publishing is off) a bold line says so and names the last briefing's day. The **news list** on a topic page holds the topic's own items and says so; the one under Home's ask box is on every subject ([docs/forecast-files.md](forecast-files.md#topics-and-region)). Each item says US, UK or Global and gives its publisher, date and linked title, a revised one a "Revised" label and the day its new text was found. With nothing new it says so and shows the most recent items. From a file without labels, such as an older one, every page shows the same plain list. The page opens with the forecast section's date and state, so a late or failed update shows. Above each chart but the first, whose figures the headline gives, one line gives the latest daily or weekly value and the outlook's figure for next year beside this year's, worded as worked out from its months (`web/src/topic/summary.ts`); it never quotes the last completed month, which can be an estimate. Where daily or weekly values are missing, a line says why. Each chart shows the newest outlook from the January of the year before it, with a marker on the day it was published, credits EIA with the edition's date and opens the same view in the Forecast Explorer. On Oil and Gas, daily prices, and on Gas weekly storage, run beside the monthly figures as a thin line, with a "Monthly values only" checkbox, the newest value's date, the day EIA had published it by and EIA's dated credit. Weekly storage is named "Lower 48 states" and the monthly lines "US total". A month's average stands at the middle of its month and an end-of-month figure at its end. These values have no download. Accuracy is the Explorer's own panel, one per series.

**Inflation** (`/inflation`) uses the same layout with one part per country, the UK and the US: the latest rate with its month and release, what it measures, a chart of one country's one measure, then who made the forecasts and a table giving each one's place in the publisher's file. It links to the Bank of England's report and shows none of its forecasts. The US chart draws one source: EIA's newest edition, history and forecast, or the official rates alone without it. Its line breaks at a month without a rate, and a sentence under it says why.

**Interest rates** (`/interest-rates`) has a UK and a US part, which never share a chart. The UK part: Bank Rate with the day it last changed and the day the Database was read, a sentence on what it is, a chart of the rate at the end of each month that had ended by then running into each fourth-quarter forecast with its range, every change in a table with its source, then who made the forecasts, their table, and the publication's own words for the figure with why it is not yet compared with any outcome, which the accuracy part under it repeats. Rates take two decimals, as Bank Rate moves in quarter points. The US part, headed "Fed projections and the rate that followed": the target range and its middle (three decimals where it falls on an eighth, as 3.625%) with the day it last changed and the statements, a chart of the middle at the end of each month, every decision in a table, then a sentence that the projections are what Fed officials thought appropriate policy, not a promise or a prediction, and each meeting's year-end medians in a table under the middle at each year end known, to one decimal as the Fed prints them. On **Inflation** the Fed's PCE projections are a table of their own in the US part, never on the consumer price chart, with a sentence that PCE is a different measure; BEA's PCE figures have a chart of their own above them.

Every block of forecasts on both Economy pages (the Treasury's, EIA's, the Fed's) is followed by **how past forecasts did** (`web/src/economy/Accuracy.tsx`): what they are compared with and how the error and lead time are counted, a sentence naming the bias (with its sign) and the average size of error (without) apart and saying that a bias near zero is not accuracy on its own, then one table by lead time with the forecasts, target periods and years each band rests on (", few" after the years when they are few) and the two figures against each outcome given, the latest first. A band without an average says why ("no average: fewer than 3 years"); bands resting on different years and target periods left out as missing each get a sentence. Bias takes a sign (+, −), size none; points take two decimals, hundredths of a point one. A series not yet compared says so in one sentence in place of the table. Both Economy pages show the news list, their own items once the items carry Economy topics (forecast-files.md#news), and link to the Oil and Gas pages under "Related energy forecasts". Neither shows the Bank of England's forecasts or minutes; both link to its report.

The **forecast replay** (`/replay`, `web/src/replay/`) follows EIA's expectation for one month of Brent or Henry Hub, one edition at a time. It is in no tab: the Oil and Gas pages and the Explorer link to it. A step is an edition that forecast the month, in the order the editions came out; a re-issue is marked and stands at its own date. Until the visitor asks at the last step, nothing on the page tells of a later step or of what happened: not the chart's axes, a label, the list, the address or a count of steps. The chart runs from the first step's release to the end of the month itself, with the forecast in its usual mark and, once revealed, the outcome as a level line without dots. The chart stands right under the buttons and nothing above it changes size, so it holds still as the steps go by; pressing a button brings both on screen. It has no tooltip or keyboard points: the line under it and the list of steps, closed at first, give every step in words. There is no section date, which could hint at a later edition. Dated events sit in rows above the plot, two on a wide chart and three on a phone, so that events close in time stand apart; the rows are there before any event is, and a dotted line drops from each to the axis. A press in the rows chooses the nearest event, and the markers are one keyboard stop with the arrow keys moving between them; the chosen one gets a ring and its sentence under the chart. The key names the levels drawn. The list below holds every event, each opening on its sentence: a major one is an `--ink` diamond, a significant one an `--observed` square and a context one a small `--soft` circle, hollow and dashed when looking back shows one not known at the step, so a level never rests on colour alone (docs/dated-events.md#in-the-replay). Previous, Play and Next stay focusable when they can do no more (`aria-disabled`). A revision's link offers to investigate it only while the site can start an investigation; while they are paused or cannot be reached, the same link offers the comparison it opens.

The main page, at `/`, is a **Home page**: the headline with Brent's forecasts, a row of links to the topic pages and the replay, the last energy briefing once publishing is on, a featured change (chart and short story), the next three changes, an ask box that hands the question to the Research Assistant at `/ask`, and the news list. The changes wait at most a second for the briefing; one that comes later goes last on the page, so it moves nothing above it. A briefing list that cannot be read is treated as no briefing, here and on the topic pages. The featured change is the first card of the Latest changes feed, the biggest move in the newest outlook, so it follows each edition by itself; where revised forecasts and newly recorded months both moved it, a line gives each part; a card of one oil price names the other's move in the same outlook; where the feed names a saved explanation it shows at once, and a change without one offers a live investigation. With a data series taken off the site, the stamp reads "Biggest change shown here", since a hidden one may be larger.

How It Works, in this order: where the numbers come from; the three kinds of change (revision, realisation, correction) with outcome and latest observation; how an investigation finds its evidence (date cutoff, citations, review); how answers are checked (evaluations); what else the site shows (the energy and Economy pages, the replay, the briefings, the news list, other outlets' headlines and the news meter, each linked where it has a page); the limits (23 editions, thin accuracy bands that rest on few forecasts, not financial advice); data access through MCP.
