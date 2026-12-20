# Forecast data files

The Forecast Explorer reads ready-made JSON files: an index and one file per tracked STEO series. They are written from the archive by plain Python (no model, no paid call) and every number in them leads back to a workbook cell. Terms follow `GLOSSARY.md`: edition, target period, revision, realisation, correction, outcome, first-reported outcome, latest observation, forecast error.

```bash
uv run python -m scripts.forecasts --db data/eia.sqlite3 --files OUT   # rebuild the table, then write the files into OUT (a new folder)
uv run python -m scripts.forecasts --check FOLDER                      # check a folder of files; changes nothing
```

`--built-at` sets the build time the index states (default: now). The same archive and build time give byte-identical files; the series files do not depend on the build time at all. Series files carry no build time, so their bytes change only when the data does; `updated` says which edition and observation they reach. The files are written beside `OUT`, checked, and moved into place only if the check passes, so a failed build leaves nothing at `OUT`. Staging them in the nightly bundle is the nightly build's job.

Format name: `steo-forecast-files/1`, in every file's `format` field. It changes whenever a field is removed or changes meaning. Types for the frontend: `web/src/forecast/types.ts`.

## Conventions

- Months are `YYYY-MM`, days `YYYY-MM-DD`, years `YYYY`. Units are the series' own (`series.unit`), never converted.
- A missing value is never written as zero. Only the fields marked *or null* below may be null, and each says when.
- Values read from a cell are written exactly as read. Calculated numbers (changes, errors, yearly figures, accuracy) keep ten significant digits.
- **Value references.** A value is found by an edition and a target period: `editions[edition].values[period]`, which holds its `cell`; the edition entry holds the workbook's file name, sheet and EIA link. Outcomes, changes, errors and yearly figures point at values this way instead of copying cells, and accuracy bands point at errors by `[edition, period]`. The check refuses any reference that does not resolve, and any calculated number that disagrees with the values it names.
- A value is **history** in an edition when its period is on or before the edition's `history_through`, otherwise **forecast**.

## index.json

| Field | Meaning |
|---|---|
| `built_at` | When the files were built (UTC). |
| `newest_edition` | The newest edition by publication chronology (release date, then reference month); its history gives the latest outcomes. Null only for an empty archive. |
| `editions` | Every edition in edition chronology (by reference month): `edition`, `released_on`, `file_name`, `url` (EIA's tables workbook). Changes between consecutive editions follow this order. |
| `series` | The six energy series in registry order: `id` (STEO code), `label`, `unit`, `file`, and `updated` as in the series file. |

## One file per series (`NGHHUUS.json`, ...)

| Field | Meaning |
|---|---|
| `series` | `id`, `label`, `unit`, `sheet`, `yearly_rule` (`mean` for prices, `sum` for generation and consumption, `december` for storage, the end-of-year value) and `yearly_label`, the label to show beside a calculated yearly figure ("Calculated: mean of the twelve months"). |
| `updated` | `edition`: the newest edition holding the series; `observed_through`: the last latest observation's day, *or null* when there is none. |
| `editions` | Each edition holding the series, in edition chronology: the index entry plus `sheet`, `history_through` (*or null* when the edition records no month as history) and `values`: `{period, value, cell}` for every month it gives, in order. A blank cell leaves a gap (that month is absent), never a zero. An edition lacking the series is left out, so no change is made across it. `report_url`: EIA's link to the edition's report PDF, *or null* until the report has been found in the search index. `passages`: the passages of that edition's report that discuss the series, best first, `{ref, locator, url}` (passage ref, place in the report, EIA's link to the report); empty until the edition's report has been searched. See *Report passages* below. |
| `outcomes` | Per target period recorded as history somewhere: `latest` and `first_reported`, each `{edition, value}`, a value reference. The latest outcome is the default. |
| `latest_observations` | EIA data API values for months after the last month any edition records: `{date, frequency (daily or weekly), value, request}`. `request` is the API request without its key. Working gas is the weekly Lower 48 figure, about 1% below the outlook's US total, which includes Alaska. Never outcomes, never in errors or accuracy. |
| `changes` | Each change between consecutive editions: `{period, from_edition, to_edition, kind (revision, realisation or correction), size}`, size = newer minus older. A month that stays forecast or stays history unchanged is left out, and so is a difference smaller than one ten-millionth of the value: EIA's workbooks sometimes rewrite an unchanged value with other last digits (351.05317197, then 351.053172). A realisation is always listed, even of size 0. |
| `yearly` | Each edition's figure per year, calculated from the twelve months by the yearly rule (shown with `series.yearly_label`): `{edition, year, complete, value, missing, history_months, months, reported}`. `months` are the values it used (from the same edition); `value` is *null* exactly when the year is incomplete, with `missing` naming the months lacked. `reported` is EIA's own figure from the report's Table 2 `{value, unit, locator, url}`, *or null* where the archive has none (it has Henry Hub and Brent; Brent's differs from the calculated one by up to $0.39). |
| `yearly_changes` | Each change in a complete yearly figure between consecutive editions: `{year, from_edition, to_edition, from_value, to_value, total, parts}`, `parts` split into revision, realisation and correction, which add up to `total` before rounding. The months behind it are the two yearly figures' months. A year whose figure changed only by rounding (as above) is left out. |
| `errors` | Every forecast whose period has an outcome: `{edition, period, horizon, latest, first_reported}`; horizon = target month minus the edition's month; `latest` and `first_reported` are `{edition, error, percentage_error}`: error = forecast minus that outcome (positive: forecast too high); percentage of the outcome's size, *or null* when the outcome is zero. |
| `accuracy` | `latest` and `first_reported`, each one entry per horizon band (`0-3`, `4-6`, `7-12`, `13+` months ahead): `count`, `editions`, `target_periods`, `evaluation_period {from, through}` (*or null* with no forecasts), `mean_error` and `mean_absolute_percentage_error` (*or null* with no forecasts), `percentage_count`, `thin`, `min_target_periods`, `periods_differ_between_bands`, and `forecasts`: the `[edition, period]` errors it rests on. |

Every accuracy figure must be shown with its forecast count, distinct target months and evaluation period. A band covering fewer than 12 target months is `thin`: shown and flagged, never hidden. Twelve is a practical coverage threshold (a year of months), not a statistical confidence guarantee. When `periods_differ_between_bands`, the bands were scored on different months and are not like for like.

## The US price index

EIA's US consumer price index (`CICPIUS`, sheet `9atab`) is read from the same workbooks into the same table, with its outcomes and changes, but it is not an Explorer series: `scripts/forecasts/series.py` keeps it in `ECONOMY`, apart from `SERIES`. It has no file here, no index entry, no card and no investigation, and no accuracy figure is worked out from it. Only the Inflation page shows it ([below](#the-inflation-pages-file)).

Its registry entry states two rules of its own:

- **An EIA estimate is not an outcome.** The outlook comes out before the Bureau of Labor Statistics (BLS) publishes its last "historical" month, so EIA fills that month in itself, sometimes the last two. BLS publishes three decimals on 1982-84=100, so a published value has at most five on EIA's scale; the estimates have more. A month with more is recorded as a forecast, and so is an earlier edition's value for a month a later edition still estimates (an estimate can have few decimals by chance). The realisation is then the change to the first edition that holds the published figure.
- **October 2025 was never published.** Any value for it is an estimate, whatever its decimals, so it never has an outcome. From the February 2026 edition on the cell holds `-`, which is read as no figure for this series; any other text still fails the build.

## Report passages

`python -m scripts.forecasts --find-passages CACHE` searches each edition's report once per series with the Explorer's own selection (`scripts/forecasts/passages.py`), which leaves the research agent's search policy unchanged. It takes hybrid candidates (keyword and vector) limited to the publisher and to that edition's report snapshots: its PDF and notices, never its workbook or another edition. Table passages, and passages that never use the series' words (a regular expression per series, beside its query), are dropped before ranking; the rest are ranked by the reranker on the series' query and the best five kept. An edition whose report has nothing about the series keeps no passage rather than an unrelated one. The results go into the cache file and are reused until the edition's report passages (their IDs and text) or the selection settings (a series' query or words, the pool, models, counts) change; a changed series' settings search that series again and no other, and a rerun with unchanged inputs makes no paid call. `--series CODE` searches one series alone; the price index (`CICPIUS`) has a query and words of its own and is searched only that way, never by the nightly run, and its passages are not published. Without `--paid` the command only prints what the searches still to make would cost at most: one rerank search and one query embedding each, about $0.0025 per search. After a paid run it prints the spend, keeping what the gateway reported, what was priced from usage Cohere and OpenAI reported, and calls that reported nothing apart. `--files DIR --passages CACHE` then lists them in the files, with no search. Passage refs are the archive's own (`P<snapshot>.<position>`). The build reads the matching keyword catalog (override with `--index-archive`) and saves screened text keyed by selected ref in `report_YYYY_MM.json` per edition with selections. Serve these files beside the series under `/api/forecasts/`. The viewer requests one file on demand and retains the original link if text is unavailable.

## The check

`scripts/forecasts/file_format.py` holds the format and its check, which every build runs and which `--check` runs on any folder. It refuses a file with a missing or unexpected field, a null where a value is required, a unit, label, sheet or yearly rule other than the registry's, months out of order, a value without a cell, a passage that is not a passage ref, a reference that does not resolve, a calculated number that disagrees with its cells (changes, errors and their percentages, yearly figures and their history months, yearly changes and their parts, and each accuracy band's counts, evaluation period and means), a latest observation for a month with an outcome, or a file over its size budget.

**Size budget.** A series file may be at most 768 KB and 64 KB gzipped (the site serves JSON gzipped); the index 32 KB and 4 KB gzipped. On the archive's 23 editions (January 2025 to November 2026) a series file is 245 to 275 KB, 16 to 27 KB gzipped; each edition adds about 12 KB, plus about 0.5 KB for its report passages, so the budget lasts about forty editions.

## On the site

The Forecast Explorer (`/forecasts`, `web/src/forecast/ForecastExplorerPage.tsx`) reads the index and then one series file at a time from `/api/forecasts/<version>/<file name>`. The nightly build stages them in the bundle, so they roll back with it. `python -m scripts.deploy publish` puts the served bundle's public files into the public folder, without the series that may not be shown (below), and the web server hands that folder out itself, so the pages work while the API is stopped. Each publication is complete in a folder named after its version before the small pointer `/api/forecasts/current.json` names it. A page reads the pointer once and takes every file from that version (`web/src/publication.ts`), so a switch or rollback never mixes two publications on one page. The current and the previous publication always stay, and any other for at least 48 hours after another took its place (except when a series is taken off). A page whose version is gone reads the pointer again and starts over. The same copy is what the API checks an investigation against. Only the names in `scripts/deploy/publish.py` are copied, and the web server answers only names of that form (`deploy/Caddyfile`); anything else is not found. With no web server in front, in development, the API serves the files at the same address. Without an index these pages say the forecast data is not available and their navigation tabs are hidden. The Gas, Electricity and Renewables pages (`web/src/topic/`) read the same files: each series' newest edition and its accuracy. The browser smoke test serves the fixtures below at that path (`tests/fake_site.py`). "Reveal what happened" draws `outcomes` (the latest, naming the first-reported value where it differs), `latest_observations` as provisional marks, and the drawn editions' `errors` exactly as the file gives them; latest observations are never scored.

## Permissions and the off switch

`sources.json` lists each data series under its source's `series`: an ID, a name, the credit line to show beside its values (`{date}` is how far they go), and whether it may be shown, downloaded, quoted or given to the model. A series with no entry, or with a field missing, is not published (`scripts/sources/permissions.py`). EIA's daily prices have entries of their own (`RNGWHHD`, `RBRTE`, `NW2_EPG0_SWO_R48_BCF`), with `explorer_series` naming the Explorer file that carries their values, so they can be taken off while the monthly outlook stays. EIA names Refinitiv as the source of its daily spot prices; the entries note it. The Inflation page's four series, `D7G7` (ONS), `HMT_CPI_Q4` (HM Treasury), `CUUR0000SA0` (BLS) and `CICPIUS` (EIA), each take only their own block out of `inflation.json`; `CICPIUS` is one of EIA's, so with it off the report text is withheld too.

```bash
uv run python -m scripts.deploy series off RNGWHHD --root INDEX --public PUBLIC
```

`series on` puts the series back and `series status` lists them all. On the server, use `deploy/aws/site.sh series` (docs/aws.md).

- **The decision** is saved as `series-off.json` beside the bundles, outside every bundle and release, so a nightly run, rollback, deploy or restart applies it and never replaces it. No file means that nothing was switched off; a file that cannot be read means that everything is off.
- **What is published.** The bundles keep every value. Publishing leaves out what may not be shown (`scripts/deploy/permitted.py`): the series' file, its cards and its latest observations. While any of EIA's series may not be quoted, no report text and no news summary is published either, for any series: a passage about electricity can state a gas price, and no list of words would catch them all. Titles and links to EIA's originals stay. The command rebuilds every kept publication this way, under a new version, moves the pointer and deletes the old folder at once. Nothing restarts.
- **What the pages say.** `series.json` (`series-notices/1`) in each publication gives every series' `shown`, `download` and dated `credit`, and `cards.json` names in `withheld` the series whose cards were left out. The pages name what is not shown.
- **Saved answers.** The API reads the decision on every request. It hides saved answers about a figure of a series that is off and refuses to investigate one; the nightly run writes no explanation for it.

**A page that is already open** keeps what it has drawn until it next loads data or the visitor comes back to it (the window regains focus), when it finds its version gone and starts again on the new one. Nothing can reach a page that stays in view untouched, a screenshot or a copy someone saved. Browsers and the web server's answers are never reused without asking again (`Cache-Control: no-cache`).

**What the switch does not cover.** It covers the data series the pages publish, not EIA's documents: the Research Assistant and the MCP search still read its reports and articles, so their answers, and a saved explanation of another series, can state the same figures. A kept publication whose bundle has been deleted loses the series for good. In development, with no public folder, the API serves the bundle's files as they are.

## When each section changed

There is no one "updated" date for the site: each section gives its own (`web/src/SectionDate.tsx`), from two small files that `scripts/daily/sections.py` writes.

- `sections.json` is one of the publication's files: `{"format": "section-dates/1", "changed": {"explorer": ..., "forecast_changes": ..., "new_documents": ..., "inflation": ...}}`, when each section's content last changed, or null where nothing says. Each nightly run compares what it built with what is served and keeps the date of a section that is the same; build times, the new today badge and an explanation added later are not changes, and neither is a night with no new documents. The dates are part of the bundle, so after a rollback the pages show those of the data served. For a bundle from before this file a section counts from its own file's build date.
- `/api/status.json` sits beside the publications, so no switch or rollback moves it: `{"format": "section-status/1", "sections": {"explorer": {"state", "checked_at", "changed_at"}, ...}}`. Every run writes it as it ends, whatever its result.

| `state` | Meaning |
|---|---|
| `updated` | Its content changed. |
| `nothing_new` | Its sources were read and nothing changed. |
| `partly_updated` | It changed, from the sources that could be read; one of its sources could not be. |
| `partly_checked` | Nothing new in the sources that could be read; one of its sources could not be. |
| `failed` | None of its sources could be read, its files could not be built, or the run did not serve its index or publish its files (until a start publishes them, the dates are those of the files the pages still read). The last good content stays. |

`checked_at` moves only when one of the section's sources was read, so a publisher that refuses the collector does not count as checked. A run that is killed writes nothing. The page works out two more states itself: a section last checked more than 36 hours ago is late, whatever its state, and one whose data is older than `changed_at` shows an earlier version, as after a rollback. Without a status file it shows the date alone. The Explorer rests on the outlook and EIA's data API, the forecast changes on the outlook, the new documents on every other daily source, and the Inflation page on the ONS, the outlook and, once they are collected nightly, the Treasury and BLS. A new section is one more entry in `SECTIONS`; the formats stay as they are and pages ignore names they do not know.

## The Inflation page's file

The nightly run writes `inflation.json` beside the Explorer's files (`scripts/economy/inflation.py`), whatever becomes of those. A country whose part cannot be built keeps the part being served, the other is rebuilt, and the run is partial. A served file that cannot be read counts as none. A country without figures has no part and does not hold up the other; with neither there is no file, and the page stays out of the navigation. It is a file of its own because `index.json` refuses fields it does not know.

`{"format": "inflation/1", "parts": [...]}` has one part per country. `uk` has `figures` and `forecasts`, `us` has `figures` and `outlook`. Any block is null when the archive lacks it or it may not be shown; `series.json` tells which. Publishing passes on only these fields.

| Field | Meaning |
|---|---|
| `figures` | The official series: `series_id`, `unit`, `url` (the publisher's page) and `values` from January 2010, `{period, value, released_on, url}`. The last two are the release that gave the month, null for a month whose release the archive does not hold. They are read from the newest saved copy of the ONS series D7G7 and from its bulletins. |
| `forecasts` | The newest edition held: `series_id`, `unit`, `edition` (YYYY-MM), `url` (the file read) and `targets`. Each target has its `period` (`YYYY-Q4`) and an `average`, `lowest` and `highest`, each `{value, read_from}` or null. `read_from` is the row in that file. |

The US sources publish a price index, so the yearly rates are worked out when the file is written: a month's index divided by the same index twelve months earlier, less one, in per cent with ten significant digits. Both months always come from one source and one edition.

| Field (`us`) | Meaning |
|---|---|
| `figures` | The official rates: `series_id`, `unit`, `url` and `values` `{period, value, released_on, url, missing}`, from every saved copy of the BLS index `CUUR0000SA0` (not seasonally adjusted), joined with the newer winning. The release is the archived BLS one, or null. |
| `outlook` | EIA's newest edition holding the index, with the release and link of the workbook its values were read from: `series_id`, `unit`, `edition`, `released_on`, `file_name`, `sheet`, `url` and `values` `{period, value, kind, index, year_before, missing}`. `index` and `year_before` are the two values the rate is worked out from, each `{value, cell}` or null. `kind` is that of the month's own index: `history`, `forecast`, `estimate` (EIA's, for a month already over when the outlook came out) or null for no figure. |

`missing` is null for a month with a rate, and otherwise says why there is none (`value` is then null). The rates for October 2025 and October 2026 are always missing, even in an edition with an estimate for October 2025.

The Treasury's forecasts are averages and ranges of independent ones. They come from the archive's `yearly_forecasts` table, which can hold no single forecaster's figure ([ingestion.md](ingestion.md#collect-the-treasurys-forecasts)).

## Fixtures

`web/src/forecast/fixtures/` holds the files the builder writes from a small made-up archive (`tests/forecast_fixtures.py`): four editions, January to April 2026, three years of months, a corrected history month, renewable generation missing from February's workbook, daily and weekly latest observations, one Table 2 figure, UK inflation with collected forecasts, and US consumer prices from both sources. The values are invented. A test fails when they differ from what the builder writes; rewrite them with `python -m tests.forecast_fixtures`.

## Latest changes number cards

The nightly run writes `cards.json` after checking the series files and before hashing the staged directory.
GET and HEAD use `/api/forecasts/<version>/cards.json`. Older releases without cards return 404. A quiet edition has an
empty `cards` array. A failed write stops the switch. The standalone workbook export does not assign freshness.

The `steo-cards/1` payload carries `built_at`, `newest_edition` and `cards`. The newest published edition is
compared with its predecessor in edition order for its own year and the next. Each complete yearly change retains
the series rule, old and new figures and the revision, realisation and correction split. The signed percentage
uses the absolute previous value as denominator. A zero denominator has no card. The threshold is strictly
above 2% in magnitude before rounding, calculated from the workbook cells. Ties sort by series ID then year.

Each card includes both monthly lines with workbook links and cell references, a headline, an Explorer path
and an optional explanation reference. The ID hashes the displayed evidence and metadata before adding the
badge and explanation. The explanation provider must check its own cutoff, prompt, model and evidence freshness.
An edition and release date absent from the last active index earn a new_today badge for one successful run.
The first build without a prior index is unbadged. An unchanged release date on the same edition earns no new badge.

## New documents

The daily build writes `documents.json` in the same staged directory as the number cards, including when
there are no STEO workbooks. GET and HEAD use `/api/forecasts/<version>/documents.json`. An older bundle may return 404.
The Explorer availability probe still uses `index.json`. Document cards do not enable the Explorer.

The `new-documents/1` payload names the run day in `collected_on` and groups `publishers` in registry order.
Each group includes `id`, `publisher`, `licence`, `credit` and `documents`. Each document has `title`, `url`,
nullable `published_on` and nullable `summary`. Label EIA news summaries as AI-generated and render fields as
plain text. Show the publisher credit. A null publication date means unknown. Use the file date for the badge
so that an older bundle after a failed switch never claims to be today's news.

Eligibility uses the UTC retrieval date in the checked public catalog. A late collection can have an older
publication date. Same-day retries retain those documents. On a quiet new day the publisher array is empty.
Multiple passages produce one card per document, with the highest snapshot ID winning within the day.
There is no separate generation call. The nightly forecasts step records the count under `detail.documents`.

## Latest changes

The site shows /latest in navigation when a HEAD request for documents.json succeeds.
Home (`/`) features the first card of `cards.json` and shows the next three; opening it calls no model.
The two feeds load independently. Each chart is restricted to the card year. A card's
one link, Explore this change, opens the Explorer at its two editions and the explained month, or the month picked on
the card. Where at least two kinds of change are big enough to show, a line gives each one's part of the total.

The optional investigation field is a monthly request containing series_id, from_edition,
to_edition, kind and target_period, with the expected_cutoff and the two expected_cells the card was built from,
so the API turns it away (409) if the archive now holds different figures. It selects the largest absolute monthly contribution
(earliest on ties, December for storage). It does not change the card ID. A monthly explanation
should never be interpreted as the reason for the whole annual move.

For prepared explanations, explanation_ref must identify a public shared answer for the exact monthly investigation on the card. The client reads
the first claim and links to the full answer. When no usable answer exists it can offer an explicit
monthly investigation if GET /api/investigations says they are available (see "Investigating an Explorer point"). Page loads never start investigations. A card's live investigation uses
the Explorer's investigation panel: the same notice that a new run uses a daily question, progress steps, and the
server's own message when a request is refused, a run fails or the archive has no explanation.

The nightly run prepares explanations for the first five cards (`scripts/daily/explanations.py`), just before the switch. Each is the investigation the button would start, kept in the API's run store as a shared answer and linked by its exact month, cutoff and two cells. One already saved with the same inputs is reused without a call. A refusal is kept for the button but not linked. A draft the assistant returned because a later call failed is stored as failed, never linked or listed, and tried again. A change that gives no usable answer is tried on three nights at most. An edition pays for at most five changes over all its nights (the cards can change as history arrives), kept in the spend file under `explained`; trying one of those again does not count twice.

Preparation is off unless `RAG_DAILY_EXPLANATIONS` is `on`; the rest of the nightly run does not depend on it. On the server, `deploy/aws/site.sh explanations-on` (or `explanations-off`) sets it for the next run.

Explanations have their own cap of $0.25 per edition, apart from ingestion's daily cap. The total is kept beside the archive in `explanation-spend/EDITION.json` and written before each paid call with the most it could cost (one input token per byte sent, and every attempt a client that retries may make: three for reranking and query embeddings, one for model calls), so a repeated or killed night cannot spend it twice. A call that could pass the cap is not sent, and nothing more is tried for that edition; cards without an explanation keep their Investigate button. If the process is killed while explaining (the server is short of memory), later nights only link what is already saved, so the index keeps being updated. To try again, remove `"running": true` from that file and leave its `dollars`. The run record lists each card's outcome and cost under the `explanations` step.

A visitor may send six investigation or follow-up requests a minute; the seventh is refused (429, with
Retry-After) before the archive is read. Saved explanations and unknown changes use no daily question, so this
limit is what bounds them.

## Forecast dates on Sources

GET /api/sources adds three top-level fields alongside sources and last_run.

| Field | Meaning |
|---|---|
| `newest_edition` | The served index's publication-order choice of STEO edition (YYYY-MM), or null. |
| `latest_observation` | Most recent observed day in any served series (YYYY-MM-DD), or null. |
| `observed_through` | Series codes mapped to their latest observed days. Missing series have no current observation in the index. |

Use each series' date when labelling Henry Hub, Brent and weekly storage. A recent price
cannot establish how current storage is. Observations cover only periods beyond STEO
history. Collection checkpoints and the last run's finish time are separate.

The API reads the small index once when it opens the public bundle. An already-running
process keeps its own dates across a switch. After a restart the dates reflect the
newly selected bundle, including a rollback. If the index is unavailable or invalid,
or the deployment does not serve STEO, the dates are null and the map is empty.

### Investigating an Explorer point

The page asks `GET /api/investigations`, which answers `{"available": true}` while forecast files are published. During
the nightly run the web server answers for the stopped API with status 503 and `{"status": "paused", "message": ...}`,
and the page shows that message where the button would be. Any other failure shows as an error.
Opening the chart starts no research. A visitor chooses a change, or reveals outcomes and chooses an error.
The page first posts the change to `/api/investigations/saved`, which returns the ID of its saved explanation or null
and never starts a run (at most 60 looks a visitor a minute, counted apart from investigations). A saved explanation
shows at once; otherwise the page offers the button.
The page posts its monthly identifiers, expected cutoff and the two displayed cells to `/api/investigations`.
The server derives the facts and search limit from the archive. If a displayed date, workbook, sheet, cell
or value disagrees, it returns 409 before reuse or admission. Reload the chart before trying again.
Identifier-only requests from older clients remain supported.

An investigation is accepted only for a change the served Explorer files list (`api/served_forecasts.py`), with
the same two cells, values and release dates as the archive gives. A night whose Explorer build failed serves the
new index with the previous files while the archive holds the new values: until the files are rebuilt, a change
they do not list is refused (404), and one they list with other figures is refused as outdated (409), so no run
states, and no saved explanation is reused for, figures the page does not show. A site serving no forecast files
investigates nothing.

For a follow-up, post the same context and a trimmed question of 1–500 characters to
`/api/investigations/follow-up`. Each follow-up uses normal question admission and starts a separate run
without previous answers. It never replaces the reusable explanation. Answers can appear in the public list.
The tab remembers the investigation's run ID per displayed pair in session storage when available, and the last
follow-up's apart, so a follow-up never replaces the investigation it follows. Resume reads the existing event
stream without starting another question; while an investigation can be resumed, the page offers Resume
instead of starting a new one. Closing the tab can clear that shortcut.

Answers carry a `title` and `follow_up_to` beside the full `question`: an investigation's question is written for the
assistant, so pages show a short title made from its two checked figures, and for a follow-up the visitor's own words
with the title of the change it is about. Both are worked out when an answer is read (`titles` in
`scripts/forecasts/investigation.py`); nothing more is saved. A shared investigation links back to the Explorer at its
series, editions and month.
