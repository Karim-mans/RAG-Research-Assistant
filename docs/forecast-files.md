# Forecast data files

The Forecast Explorer reads ready-made JSON files: an index and one file per tracked STEO series. They are written from the archive by plain Python (no model, no paid call) and every number in them leads back to a workbook cell. The topic pages also read a file of daily or weekly values for the series that have them (below), whose numbers lead back to a request to EIA's data API. Terms follow `GLOSSARY.md`: edition, target period, revision, realisation, correction, outcome, first-reported outcome, latest observation, forecast error.

```bash
uv run python -m scripts.forecasts --db data/eia.sqlite3 --files OUT   # rebuild the table, then write the files into OUT (a new folder)
uv run python -m scripts.forecasts --check FOLDER                      # check a folder of files; changes nothing
```

`--built-at` sets the build time the index states (default: now). The same archive and build time give byte-identical files; the series files do not depend on the build time at all. Series files carry no build time, so their bytes change only when the data does; `updated` says which edition and observation they reach. The files are written beside `OUT`, checked, and moved into place only if the check passes, so a failed build leaves nothing at `OUT`. Staging them in the nightly bundle is the nightly build's job.

Format name: `steo-forecast-files/1`, in the `format` field of the index and the series files. It changes whenever a field is removed or changes meaning. Types for the frontend: `web/src/forecast/types.ts`.

## Conventions

- Months are `YYYY-MM`, days `YYYY-MM-DD`, years `YYYY`. Units are the series' own (`series.unit`), never converted.
- A missing value is never written as zero. Only the fields marked *or null* below may be null, and each says when.
- Values read from a cell are written exactly as read. Calculated numbers (changes, errors, yearly figures, accuracy) keep ten significant digits.
- **Value references.** A value is found by an edition and a target period: `editions[edition].values[period]`, which holds its `cell`; the edition entry holds the workbook's file name, sheet and EIA link. Outcomes, changes, errors and yearly figures point at values this way instead of copying cells, and accuracy bands point at errors by `[edition, period]`. The check refuses any reference that does not resolve, and any calculated number that disagrees with the values it names.
- A value is **history** in an edition when its period is on or before the edition's `history_through`, otherwise **forecast**.
- A forecast of a month before the edition's own is EIA's **estimate** of it. The workbook's `Dates` sheet gives one last historical month for every series, but the electricity and storage figures come out later than prices, and EIA fills the gap itself. So for those four series the newest two months the sheet calls historical are recorded as forecasts (`estimated_months` in `scripts/forecasts/series.py`, which says what that rests on), and `history_through` is two months earlier than the sheet's. An estimate is never an outcome and is not scored as a forecast. Its changes are revisions until an edition records the real figure, which is a realisation. The pages mark it as an estimate (`kind` in `web/src/chart/model.ts`).

## index.json

| Field | Meaning |
|---|---|
| `built_at` | When the files were built (UTC). |
| `newest_edition` | The newest edition by publication chronology (release date, then reference month); its history gives the latest outcomes. Null only for an empty archive. |
| `editions` | Every edition in edition chronology (by reference month): `edition`, `released_on`, `file_name`, `url` (EIA's tables workbook). Changes between consecutive editions follow this order. |
| `series` | The seven tracked series in registry order (`scripts/forecasts/series.py`); files built before a series was tracked lack it and are still served: `id` (STEO code), `label`, `unit`, `file`, and `updated` as in the series file. |

## One file per series (`NGHHUUS.json`, ...)

| Field | Meaning |
|---|---|
| `series` | `id`, `label`, `unit`, `sheet`, `yearly_rule` (`mean` for prices, `sum` for generation and consumption, `december` for storage, the end-of-year value) and `yearly_label`, the label to show beside a calculated yearly figure ("Calculated: mean of the twelve months"). |
| `updated` | `edition`: the newest edition holding the series; `observed_through`: the last latest observation's day, *or null* when there is none. |
| `editions` | Each edition holding the series, in edition chronology: the index entry plus `sheet`, `history_through` (*or null* when the edition records no month as history) and `values`: `{period, value, cell}` for every month it gives, in order. A blank cell leaves a gap (that month is absent), never a zero. An edition lacking the series is left out, so no change is made across it. `report_url`: EIA's link to the edition's report PDF, *or null* until the report has been found in the search index. `passages`: the passages of that edition's report that discuss the series, best first, `{ref, locator, url}` (passage ref, place in the report, EIA's link to the report); empty until the edition's report has been searched. See *Report passages* below. `reissued`: true, and present only then, when the workbook is a re-issue: it was released in a month after the edition's own, or the archive registers more than one workbook for the edition. Files built before this field lack it. |
| `outcomes` | Per target period recorded as history somewhere: `latest` and `first_reported`, each `{edition, value}`, a value reference. The latest outcome is the default. |
| `latest_observations` | EIA data API values for months after the last month any edition records: `{date, frequency (daily or weekly), value, request}`. `request` is the API request without its key. Working gas is the weekly Lower 48 figure, about 1% below the outlook's US total, which includes Alaska. Never outcomes, never in errors or accuracy. |
| `changes` | Each change between consecutive editions: `{period, from_edition, to_edition, kind (revision, realisation or correction), size}`, size = newer minus older. A month that stays forecast or stays history unchanged is left out, and so is a difference smaller than one ten-millionth of the value: EIA's workbooks sometimes rewrite an unchanged value with other last digits (351.05317197, then 351.053172). A realisation is always listed, even of size 0. |
| `yearly` | Each edition's figure per year, calculated from the twelve months by the yearly rule (shown with `series.yearly_label`): `{edition, year, complete, value, missing, history_months, months, reported}`. `months` are the values it used (from the same edition); `value` is *null* exactly when the year is incomplete, with `missing` naming the months lacked. `reported` is EIA's own figure from the report's Table 2 `{value, unit, locator, url}`, *or null* where the archive has none (it has Henry Hub and Brent; Brent's differs from the calculated one by up to $0.39). |
| `yearly_changes` | Each change in a complete yearly figure between consecutive editions: `{year, from_edition, to_edition, from_value, to_value, total, parts}`, `parts` split into revision, realisation and correction, which add up to `total` before rounding. The months behind it are the two yearly figures' months. A year whose figure changed only by rounding (as above) is left out. |
| `errors` | Every forecast whose period has an outcome: `{edition, period, horizon, latest, first_reported}`; horizon = target month minus the edition's month; `latest` and `first_reported` are `{edition, error, percentage_error}`: error = forecast minus that outcome (positive: forecast too high); percentage of the outcome's size, *or null* when the outcome is zero. |
| `accuracy` | `latest` and `first_reported`, each one entry per horizon band (`0-3`, `4-6`, `7-12`, `13+` months ahead): `count`, `editions`, `target_periods`, `evaluation_period {from, through}` (*or null* with no forecasts), `mean_error` and `mean_absolute_percentage_error` (*or null* with no forecasts), `percentage_count`, `thin`, `min_target_periods`, `periods_differ_between_bands`, and `forecasts`: the `[edition, period]` errors it rests on. |

Every accuracy figure must be shown with its forecast count, distinct target months and evaluation period. A band covering fewer than 12 target months is `thin`: shown and flagged, never hidden. Twelve is a practical coverage threshold (a year of months), not a statistical confidence guarantee. When `periods_differ_between_bands`, the bands were scored on different months and are not like for like.

## The US price index

EIA's US consumer price index (`CICPIUS`, sheet `9atab`) is read from the same workbooks into the same table, with its outcomes and changes, but it is not an Explorer series: `scripts/forecasts/series.py` keeps it in `ECONOMY`, apart from `SERIES`. It has no file here, no index entry, no card and no investigation, and no accuracy figure here: the Inflation page scores its yearly rate instead ([how past forecasts did](#how-past-forecasts-did)). Only the Inflation page shows it ([below](#the-inflation-pages-file)).

Its registry entry states two rules of its own:

- **An EIA estimate is not an outcome.** The outlook comes out before the Bureau of Labor Statistics (BLS) publishes its last "historical" month, so EIA fills that month in itself, sometimes the last two. BLS publishes three decimals on 1982-84=100, so a published value has at most five on EIA's scale; the estimates have more. A month with more is recorded as a forecast, and so is an earlier edition's value for a month a later edition still estimates (an estimate can have few decimals by chance). The realisation is then the change to the first edition that holds the published figure.
- **October 2025 was never published.** Any value for it is an estimate, whatever its decimals, so it never has an outcome. From the February 2026 edition on the cell holds `-`, which is read as no figure for this series; any other text still fails the build.

## Daily and weekly values (`RNGWHHD.json`, `RBRTE.json`, `RWTC.json`, `NW2_EPG0_SWO_R48_BCF.json`)

The whole daily or weekly history of a series, for the topic pages' charts, in a file named after EIA's data API series. The Explorer's files never name them, so one can be taken off the site alone. A value reaches an Explorer file only as one of its `latest_observations`, for a month after the series' last outcome (for storage that includes the months EIA has only estimated), and publishing leaves those out too when the daily or weekly series is off. The values are never outcomes and never enter an error or accuracy figure. A series with no values in the archive has no file, and neither has one that no page draws (`DRAWN` in `scripts/forecasts/file_format.py`). `RWTC`, daily WTI, has no file until it is collected ([what is missing](ingestion.md#collect-latest-observations)); every step works without it.

| Field | Meaning |
|---|---|
| `format` | `observation-files/1`. |
| `series` | `id` (EIA's data API series), `explorer_series` (the outlook series it is drawn beside), `unit`, `frequency` (`daily` or `weekly`). |
| `observed_through` | The day the newest value is for. It dates the credit in `series.json`. |
| `published_by` | The UTC day the archive first held the newest value as it stands. EIA's replies do not say when it published a value, so the page says "on or before". *Null* where the archive does not say. |
| `request` | One copy: the API request, without its key, that the newest value came from. Earlier values came from the same request over earlier dates. |
| `values` | `{date, value}` in order of day. |

A file may be at most 96 KB and 16 KB gzipped; a year of daily prices adds about 8 KB.

## The Compare forecasters file (`forecasters.json`)

What each forecaster expected Brent and US natural gas to cost on average in a calendar year, edition by edition (`scripts/forecasters`). Types for the frontend: `web/src/forecasters/types.ts`. The prices and forecasters, their names and notes are in `scripts/forecasters/registry.py`. `scripts/forecasters/file_format.py` holds the format and its check. The page is built against an invented sample (`python -m tests.forecaster_sample` writes it).

| Field | Meaning |
|---|---|
| `format` | `forecaster-figures/1`. |
| `prices` | `brent`, then `us_gas`: `id`, `label`, `unit`, `real`, `forecasters`. |
| `real` | The real yearly price: `series_id` and `years`, each `{year, value, edition, published_on, url}`, the average of the twelve months EIA's newest edition records. A year is absent until all twelve are recorded. *Null* while that EIA series may not be shown. |
| `forecasters` | In the registry's order: `series_id`, `name`, `publication`, `counted`, `note` (*or null*), `read_on` (the last day its publisher was read without a failure, *or null*) and `editions`. One without figures, or that may not be shown, is absent. |
| `counted` | Whether it enters the lowest, the highest, the gap and the scores. The IMF's does not: it averages several crude oils. |
| `editions` | By edition month: `edition`, `name` (as the publisher names it), `published_on`, `url` and `figures`. `reissued`: true, and present only then, on an EIA edition whose kept copy is a re-issue, so its first figures are not held. An edition with no figure for a year is the forecaster no longer, or not yet, covering that year. |
| `figures` | `{year, value, locator, available_from}` by year, then by copy. `available_from` is the day the figure could first be known: the edition's publication or, for a further copy (`corrected`: true), the day it was collected. A comparison at an earlier date must not use it. `recorded_months` (EIA only, 0 to 11): how many of the year's months had already happened. `contributors` (the ECB survey only): how many forecasters gave a figure. |

The nightly run writes the file (`scripts/forecasters/files.py`, `build_forecasters` in `scripts/daily/forecasts.py`). If it cannot be built, or EIA's newest workbook could not be read, the served one is kept, the run ends as partial and the email says why. No figure published after its year was over is in the file, and none of EIA's with twelve recorded months: that is what happened, not a forecast. The file holds no summary and no error. The page works both out, so a forecaster that is switched off is in neither. Each price is a series of its own ([below](#permissions-and-the-off-switch)): `WB_BRENT`, `WB_US_GAS`, `ECB_SPF_BRENT`, and for EIA `BREPUUS` and `NGHHUUS`, which take the real price with them.

The scores (`web/src/forecasters/score.ts`) take each counted forecaster's figure with the latest `available_from` before 1 January of the year, so a corrected copy collected after that day is not used but its first copy is. They need the year in `real`: with `real` null (EIA's series off) or the year absent (not all twelve months recorded) the page scores no one and says why. Forecasters are listed in the file's order, never by how far off they were.

## Report passages

`python -m scripts.forecasts --find-passages CACHE` searches each edition's report once per series with the Explorer's own selection (`scripts/forecasts/passages.py`), which leaves the research agent's search policy unchanged. It takes hybrid candidates (keyword and vector) limited to the publisher and to that edition's report snapshots: its PDF and notices, never its workbook or another edition. Table passages, and passages that never use the series' words (a regular expression per series, beside its query), are dropped before ranking; the rest are ranked by the reranker on the series' query and the best five kept. An edition whose report has nothing about the series keeps no passage rather than an unrelated one. The results go into the cache file and are reused until the edition's report passages (their IDs and text) or the selection settings (a series' query or words, the pool, models, counts) change; a changed series' settings search that series again and no other, and a rerun with unchanged inputs makes no paid call. `--series CODE` searches one series alone; the price index (`CICPIUS`) has a query and words of its own and is searched only that way, never by the nightly run, and its passages are not published. Without `--paid` the command only prints what the searches still to make would cost at most: one rerank search and one query embedding each, about $0.0025 per search. After a paid run it prints the spend, keeping what the gateway reported, what was priced from usage Cohere and OpenAI reported, and calls that reported nothing apart. `--files DIR --passages CACHE` then lists them in the files, with no search. Passage refs are the archive's own (`P<snapshot>.<position>`). The build reads the matching keyword catalog (override with `--index-archive`) and saves screened text keyed by selected ref in `report_YYYY_MM.json` per edition with selections. Serve these files beside the series under `/api/forecasts/`. The viewer requests one file on demand and retains the original link if text is unavailable.

**WTI is on hold.** Its past searches, one for each of the 23 editions, are not approved: at most 23 x $0.0025 = $0.0575, plus a fraction of a cent for the query embeddings. While `searches_on_hold=True` stands on its line in `scripts/forecasts/series.py`, the nightly build makes none of them. WTI's file then lists no passages, as for any report not searched yet, and everything else is built. The rest is done with the command above, which covers every series whatever is on hold:

1. Without `--paid` it prints the estimate and pays nothing. It counts every search still to make, so with a cache that is out of date for other series the total is more than WTI's.
2. With `--paid` it makes every search it counted, for all series, and no cap applies to it. So once WTI's searches are approved, use it only when the estimate counts WTI's alone (`1 series`, 23 searches or fewer); otherwise go to step 3. It saves them in the cache it is given, and the nightly run reads the one beside its own archive.
3. To release the hold, delete `searches_on_hold=True` from WTI's line. The nightly run then makes WTI's missing searches, and those of each new edition, with any other series' that are out of date, each counted under its daily cap before it is sent. If the cap stops them, the previous Explorer files stay and the next night carries on. In the same change, correct this section and *Passage cache* in [aws.md](aws.md), and the test of the hold in `tests/test_daily_run.py`.

The report's "crude oil prices" are Brent's, so a WTI passage must name WTI or West Texas Intermediate and a price. Table notes and captions that do so (data sources, futures prices) are left out. Reports that mention WTI only there keep no passage.

## The check

`scripts/forecasts/file_format.py` holds the format and its check, which every build runs and which `--check` runs on any folder. It refuses a file with a missing or unexpected field, a null where a value is required, a unit, label, sheet or yearly rule other than the registry's, months out of order, a value without a cell, a passage that is not a passage ref, a reference that does not resolve, a calculated number that disagrees with its cells (changes, errors and their percentages, yearly figures and their history months, yearly changes and their parts, and each accuracy band's counts, evaluation period and means), a latest observation for a month with an outcome, or a file over its size budget. A file of daily or weekly values is refused when it is empty, out of order, about another series, unit or frequency, or when `observed_through` is not its last day; publishing makes the same check and leaves such a file out.

**Size budget.** A series file may be at most 768 KB and 64 KB gzipped (the site serves JSON gzipped); the index 32 KB and 4 KB gzipped. On the archive's 23 editions (January 2025 to November 2026) a series file is 245 to 275 KB, 16 to 27 KB gzipped; each edition adds about 12 KB, plus about 0.5 KB for its report passages, so the budget lasts about forty editions.

## On the site

The Forecast Explorer (`/forecasts`, `web/src/forecast/ForecastExplorerPage.tsx`) reads the index and then one series file at a time from `/api/forecasts/<version>/<file name>`. The nightly build stages them in the bundle, so they roll back with it. `python -m scripts.deploy publish` puts the served bundle's public files into the public folder, without the series that may not be shown (below), and the web server hands that folder out itself, so the pages work while the API is stopped. Each publication is complete in a folder named after its version before the small pointer `/api/forecasts/current.json` names it. A page reads the pointer once and takes every file from that version (`web/src/publication.ts`), so a switch or rollback never mixes two publications on one page. The current and the previous publication always stay, and any other for at least 48 hours after another took its place, also when a deploy publishes the same bundle's files differently. The exception is one that holds something the permissions of now would take out, such as a series taken off or an item of a publisher that is no longer public: it is deleted at once. A page whose version is gone reads the pointer again and starts over. The same copy is what the API checks an investigation against. Only the names in `scripts/deploy/publish.py` are copied, and the web server answers only names of that form (`deploy/Caddyfile`); anything else is not found. With no web server in front, in development, the API serves the files at the same address. Without an index these pages say the forecast data is not available and their navigation tabs are hidden. The Oil, Gas, Electricity and Renewables pages (`web/src/topic/`) read the same files: each series' newest edition and its accuracy, with the daily or weekly values below where the series has them, and the news list below. The forecast replay (`/replay`, `web/src/replay/`) reads the Brent and Henry Hub series files, so it goes with a series taken off the site, and `events.json`, the dated events Karim approved (`dated-events-file/1`, [dated-events.md](dated-events.md#the-published-file)); without it the replay still works and says that no events are published. The browser smoke test serves the fixtures below at that path (`tests/fake_site.py`). "Reveal what happened" draws `outcomes` (the latest, naming the first-reported value where it differs), `latest_observations` as provisional marks, and the drawn editions' `errors` exactly as the file gives them; latest observations are never scored.

## Permissions and the off switch

`sources.json` lists each data series under its source's `series`: an ID, a name, the credit line to show beside its values (`{date}` is how far they go), and whether it may be shown, downloaded, quoted or given to the model. A series with no entry, or with a field missing, is not published (`scripts/sources/permissions.py`). EIA's daily prices have entries of their own (`RNGWHHD`, `RBRTE`, `RWTC`, `NW2_EPG0_SWO_R48_BCF`), with `explorer_series` naming the Explorer file that carries their values, so they can be taken off while the monthly outlook stays. EIA names Refinitiv as the source of its daily spot prices; the entries note it. The Inflation page's seven series, `D7G7` (ONS), `HMT_CPI_Q4` (HM Treasury), `CUUR0000SA0` (BLS), `CICPIUS` (EIA), `DPCERG` and `DPCCRG` (BEA, whose credits carry the notice BEA's terms require) and `FED_PCE_Q4` (the Federal Reserve), each take only their own block out of `inflation.json`; `CICPIUS` is one of EIA's, so with it off the report text is withheld too. The Interest rates page's US series, `FED_TARGET_RANGE` and `FED_RATE_YEAR_END`, do the same in `rates.json`; Fed publications are US government works, credited to the Board.

```bash
uv run python -m scripts.deploy series off RNGWHHD --root INDEX --public PUBLIC
```

`series on` puts the series back and `series status` lists them all. On the server, use `deploy/aws/site.sh series` (docs/aws.md).

- **The decision** is saved as `series-off.json` beside the bundles, outside every bundle and release, so a nightly run, rollback, deploy or restart applies it and never replaces it. No file means that nothing was switched off; a file that cannot be read means that everything is off.
- **What is published.** The bundles keep every value. Publishing leaves out what may not be shown (`scripts/deploy/permitted.py`): the series' file, its cards, its latest observations and its file of daily or weekly values (which also goes when the outlook series it is drawn beside is off). While any of EIA's series may not be quoted, no report text is published, and no item by EIA in the new documents or the news list, titles included, for any series: a passage about electricity or the title of an article can state a gas price, and no list of words would catch them all. Other publishers' items stay. In these lists a source counts as EIA's if an address in its `sources.json` entry is at eia.gov, so one added later is covered without a change here; so does a source with no address or no entry (`publishers_besides_eia` in `scripts/sources/registry.py`). The command rebuilds every kept publication this way, under a new version, moves the pointer and deletes the old folder at once. Nothing restarts.
- **What the pages say.** `series.json` (`series-notices/1`) in each publication gives every series' `shown`, `download` and dated `credit`, and `cards.json` names in `withheld` the series whose cards were left out. `documents.json` and `news.json` get `"withheld": ["EIA"]` when an item was left out; the nightly files never have the field. `events.json` loses the events of a series that is off, and while EIA's text may not be quoted every event keeps its label, level and day but not its sentence, title or reasons, with `"withheld": ["EIA"]`. The pages name what is not shown. Where no other publisher's new items are left, they do not say that nothing was new, and the section's date line gives only the last check, since the last change may be of something left out.
- **EIA's reports and articles.** While any of EIA's series may not be quoted or given to the model, all text of EIA's publishers (now `eia_steo`, `eia_news`, `eia_gas_storage` and `eia_petroleum`) is withheld, whichever of its series is off, for the same reason as above (`Permissions.withheld_publishers`). A publisher counts as EIA's by its ID or name in `scripts/sources/publishers.py`, so one added later is withheld too, and a series as EIA's by the source it is listed under in `sources.json`. Another publisher's series withholds nothing here. The API and the MCP server read the decision on every request and during a run, so nothing restarts.
- **The Research Assistant and the MCP search** search the other publishers. The withheld passages are left out before candidates are picked, so they never reach the reranker, the answer model or the investigator, and others take their place. A search of one of EIA's publishers, or a reading of its text by ref, is empty and says why. The Assistant's page says that EIA's reports are not available (`GET /api/notice`).
- **Work already under way.** A run that has read EIA's text stops before its next model call. The visitor is told why and gets the question back. A run that has read none carries on without it. Feedback's investigation stops in the same way and says so; a stopped retry leaves the first answer.
- **Saved answers.** An answer is hidden if its run was shown EIA's text, cited or not, or if its record does not say what it was shown, as with old runs. Its link says it is not shown at present. A retry after feedback is hidden too unless it was made while the text was withheld, because the investigator's hint may repeat what it read. Other answers stay, and an answer being streamed is checked again before each claim.
- **Investigations.** Meanwhile none starts and the nightly run prepares no explanation, for any series. The Explorer and the cards say why and keep their charts.
- **Switching on again** brings all of it back. A run made meanwhile records in `withheld` what it could not read, and is never reused as an explanation. Other runs do not have that field.

**A page that is already open** keeps what it has drawn until it next loads data or the visitor comes back to it (the window regains focus), when it finds its version gone and starts again on the new one. Nothing can reach a page that stays in view untouched, a screenshot or a copy someone saved. Browsers and the web server's answers are never reused without asking again (`Cache-Control: no-cache`).

**What the switch does not cover.**

- Answers on a page that is already open, and copies that visitors or callers of the MCP server kept.
- A figure a visitor types into a question, or one the model states without a source.
- Another publisher's own words: a CLEW or Ofgem text may mention a gas price.
- Server images older than this rule. After a rollback to one, the Assistant and the MCP search read EIA's reports again, although the pages still leave the series out.
- The owner's feedback export, behind the dashboard's password, which holds whole runs.
- Text already sent to a model or the reranker when the series was taken off.
- The nightly run's own preparation: it still summarises and embeds new EIA articles and ranks a new outlook's passages for the Explorer, so that everything is complete when the series is back. Publishing leaves that text out meanwhile, and no visitor, answer model or investigator receives it.

A kept publication whose bundle has been deleted loses the series for good. In development, with no public folder, the API serves the bundle's files as they are.

## Headlines from other outlets

The topic pages end with a strip of other outlets' headlines (`web/src/topic/Headlines.tsx`): title, outlet, time and a link, never article text or a picture. They are not evidence. They stay in files of their own, outside the archive, the search index, every bundle and everything given to a model (`tests/test_headlines.py` checks each).

- **Outlets.** A source's `headlines` entry in `sources.json` names the outlet, its feed, a pattern every link must match whole, what the feed's times mean and the credit. Carbon Brief, EIA and GOV.UK have one. GOV.UK's pattern takes the energy department's pages under `/government/news/`, `speeches/`, `publications/` and `consultations/`, whatever their kind: guidance and letters filed under `publications/` appear (as "Guidance: …"), while pages under `/guidance/` or `/government/statistics/` do not. GOV.UK's feed gives only the time of an item's last change, so the page says "Updated".
- **The switch.** No outlet is read or shown until it is switched on with `python -m scripts.deploy headlines on ID` (on the server `deploy/aws/site.sh headlines on ID`, see [aws.md](aws.md#headlines-from-other-outlets)). `headlines off` takes one down at once and the run stops asking it. The decision is `headlines-on.json` beside the bundles; no file, or one that cannot be read, means that every outlet is off.
- **The nightly run** asks each outlet once for its feed (`scripts/headlines/feeds.py`) and keeps the newest three headlines of each. It refuses a reply over 3 MB, gives up after a minute, refuses a redirect to another host and an XML document type, and leaves out an entry without a full date, or whose link is not the outlet's own. A feed that fails sends a notice by email, keeps its last headlines and changes nothing else in the run.
- **The public file** is `/api/headlines.json`: `{"format": "headlines/1", "outlets": [{"id", "outlet", "time", "credit", "refreshed_at", "headlines": [{"title", "url", "at"}]}]}`, beside the publications, so no rollback moves it. The page hides an outlet last read more than three days ago, and the whole strip when none is left.
- **With a data series switched off** the strip is empty until no series is off, since a headline can state a price in words. A page that is already open reads the file again when its tab comes back into view, unless it read it less than a minute before, so an outlet switched off goes then; a page that stays in view keeps it until it is loaded again.

## When each section changed

There is no one "updated" date for the site: each section gives its own (`web/src/SectionDate.tsx`), from two small files that `scripts/daily/sections.py` writes.

- `sections.json` is one of the publication's files: `{"format": "section-dates/1", "changed": {"explorer": ..., "forecast_changes": ..., "new_documents": ..., "news": ..., "inflation": ..., "rates": ..., "forecasters": ...}}`, when each section's content last changed, or null where nothing says. Each nightly run compares what it built with what is served and keeps the date of a section that is the same; build times, the day a forecaster was last read, the new today badge and an explanation added later are not changes, and neither is a night with no new documents or no news. The dates are part of the bundle, so after a rollback the pages show those of the data served. For a bundle from before this file a section counts from its own file's build date.
- `/api/status.json` sits beside the publications, so no switch or rollback moves it: `{"format": "section-status/1", "sections": {"explorer": {"state", "checked_at", "changed_at"}, ...}}`. Every run writes it as it ends, whatever its result. It also names `briefing`, the published briefings kept beside the bundles (`scripts/briefing/published.py`), whose `changed_at` is always null since a briefing shows its own day (its files are `/api/briefings/index.json`, `DAY.json` and, once corrected, each earlier version as `DAY.vN.json`; a correction, withdrawal or restore writes them at once, and an item resting on a switched-off series is a notice in every version until the series is on again): `updated` when the night published one, `nothing_new` when nothing was picked or none was left after checking, `failed` when the night failed or was capped, and `held` (with the run's `checked_at`) when no models are switched on or publishing briefings is off, so a page says only that no new briefing was written that night and never tells a trial's outcome.

| `state` | Meaning |
|---|---|
| `updated` | Its content changed. |
| `nothing_new` | Its sources were read and nothing changed. |
| `partly_updated` | It changed, from the sources that could be read; one of its sources could not be. |
| `partly_checked` | Nothing new in the sources that could be read; one of its sources could not be. |
| `failed` | None of its sources could be read, its files could not be built, or the run did not serve its index or publish its files (until a start publishes them, the dates are those of the files the pages still read). The last good content stays. |

`checked_at` moves only when one of the section's sources was read, so a publisher that refuses the collector does not count as checked. A run that is killed writes nothing. The page works out two more states itself: a section last checked more than 36 hours ago is late, whatever its state, and one whose data is older than `changed_at` shows an earlier version, as after a rollback. Without a status file it shows the date alone. The Explorer rests on the outlook and EIA's data API, the forecast changes on the outlook, the new documents on every other daily source, the news on those whose publishers date their documents (not the Bank of England Database), the Inflation page on the ONS, the outlook, the Federal Reserve and, once they are collected nightly, the Treasury, BLS and BEA, and the Interest rates page (`rates`) on the Bank of England Database, the Federal Reserve and, once it is collected nightly, the Treasury. A new section is one more entry in `SECTIONS`; the formats stay as they are and pages ignore names they do not know.

## The Inflation page's file

The nightly run writes `inflation.json` beside the Explorer's files (`scripts/economy/inflation.py`), whatever becomes of those. A country whose part cannot be built keeps the part being served, the other is rebuilt, and the run is partial. A served file that cannot be read counts as none. A country without figures has no part and does not hold up the other; with neither there is no file, and the page stays out of the navigation. It is a file of its own because `index.json` refuses fields it does not know.

`{"format": "inflation/1", "parts": [...]}` has one part per country. `uk` has `figures` and `forecasts`, `us` has `figures`, `outlook`, `pce`, `pce_core` and `projections`. Any block is null when the archive lacks it or it may not be shown; `series.json` tells which. Publishing passes on only these fields.

| Field | Meaning |
|---|---|
| `figures` | The official series: `series_id`, `unit`, `url` (the publisher's page) and `values` from January 2010, `{period, value, released_on, url}`. The last two are the release that gave the month, null for a month whose release the archive does not hold. They are read from the newest saved copy of the ONS series D7G7 and from its bulletins. |
| `forecasts` | The newest edition held: `series_id`, `unit`, `edition` (YYYY-MM), `url` (the file read), `accuracy` ([below](#how-past-forecasts-did)) and `targets`. Each target has its `period` (`YYYY-Q4`) and an `average`, `lowest` and `highest`, each `{value, read_from}` or null. `read_from` is the row in that file. |

The US sources publish a price index, so the yearly rates are worked out when the file is written: a month's index divided by the same index twelve months earlier, less one, in per cent with ten significant digits. Both months always come from one source and one edition.

| Field (`us`) | Meaning |
|---|---|
| `figures` | The official rates: `series_id`, `unit`, `url` and `values` `{period, value, released_on, url, missing}`, from every saved copy of the BLS index `CUUR0000SA0` (not seasonally adjusted), joined with the newer winning. The release is the archived BLS one, or null. |
| `outlook` | EIA's newest edition holding the index, with the release and link of the workbook its values were read from: `series_id`, `unit`, `edition`, `released_on`, `file_name`, `sheet`, `url` and `values` `{period, value, kind, index, year_before, missing}`. `index` and `year_before` are the two values the rate is worked out from, each `{value, cell}` or null. `kind` is that of the month's own index: `history`, `forecast`, `estimate` (EIA's, for a month already over when the outlook came out) or null for no figure. |

| `pce` | PCE prices from BEA (`DPCERG`, seasonally adjusted), the measure of the Fed's inflation projections, from every saved copy of BEA's Table 2.8.4: `series_id`, `unit`, `url`, `values` `{period, value, missing, index, first}` and `years` `{year, value, seen_on, missing, first}`. `index` is the latest index held and `first` the first, each `{value, seen_on}` with the day the site first saw it; `first` is null when the two are the same. A year's `value` is its fourth quarter on the fourth quarter before: the average index of October to December against the same average a year earlier. Rates use the latest figures; a year's `first` is the rate the earliest copy able to work it out gave. |
| `pce_core` | PCE prices excluding food and energy (`DPCCRG`), from the same copies and in the same shape as `pce`. The page draws it in a chart of its own under the all-items one: the chart draws one line per edition with no legend for two measures, and each series is switched off alone. |
| `projections` | The Federal Reserve's projections of PCE inflation (`FED_PCE_Q4`), fourth quarter on fourth quarter: `series_id`, `unit`, `url` (the newest meeting's page), `rule` ([below](#forecast-rules)) and `meetings`, oldest first, each `{edition, meeting, url, targets}`. `meeting` is the meeting's last day and `url` its projection page. Each target has its `period` (`YYYY-Q4`) and a `median`, `lowest` and `highest` (the range), each `{value, read_from}` or null. Absent from files built before the projections were read, and null until they are read into the archive by hand ([ingestion.md](ingestion.md#the-federal-reserves-projections)). |

`missing` is null for a month with a rate, and otherwise says why there is none (`value` is then null). The consumer price rates for October 2025 and October 2026 are always missing, even in an edition with an estimate for October 2025. BEA published October 2025, so the PCE rates have it.

PCE inflation is another measure than the consumer price index, so its projections are a table of their own and never drawn on the consumer price chart. BEA's PCE figures (`pce`) are the outcomes they are measured against.

The Treasury's forecasts are averages and ranges of independent ones. They come from the archive's `yearly_forecasts` table, which can hold no single forecaster's figure ([ingestion.md](ingestion.md#collect-the-treasurys-forecasts)).

## The Interest rates page's file

`rates.json` is written the same way as `inflation.json`, by the same nightly step (`scripts/economy/rates.py`, `build_economy` in `scripts/daily/forecasts.py`): a part that cannot be built keeps the one served, with neither Bank Rate nor its forecasts there is no file, and the page stays out of the navigation. `{"format": "rates/1", "parts": [...]}` has a `uk` and a `us` part, which share no chart. Publishing passes on only these fields, and refuses a file with any other part.

| Field (`uk`) | Meaning |
|---|---|
| `rate` | Bank Rate from the Bank of England Database (`IUDBEDR`, Open Government Licence): `series_id`, `unit`, `url` (the Database's download of the newest year held), `read_on` and `values` `{day, value, url, changed}`, oldest first. `read_on` is the last day the Database was read: the newest day any of its series was saved, since every run reads Bank Rate first and stops at a failure, while Bank Rate's own year is saved again only when the rate changes. The first is the first day held, with `changed` false, since nobody can say when that rate was set; each later one is a day the rate changed, with `changed` true. `url` is the Database's download of that year. The collector saves each year as its first business day and its changes, so a year's first day is a change only when it differs from the year before and that year is held. The newest copy of each year is read. |
| `forecasts` | The Treasury's newest edition of its Bank Rate figures (`HMT_BANK_RATE_Q4`), with the same fields as on the Inflation page, and `rule`: what the figure is by the publisher's own words ([below](#forecast-rules)). |

| Field (`us`) | Meaning |
|---|---|
| `rate` | The Federal Reserve's target range for the federal funds rate (`FED_TARGET_RANGE`), from the newest saved copy of every policy statement held: `series_id`, `unit`, `url` (the newest statement), `values` `{day, decision, low, high, middle, url}`, oldest first, and `year_ends`. `decision` is the statement's own word (`maintain`, `lower`, `raise`), `low` and `high` the range it sets ("3-1/2 to 3-3/4 percent" is 3.5 and 3.75), `middle` their middle (3.625), and `url` the statement. A statement without exactly one such decision stops the part, and so does one that keeps or moves another range than the statement held before it set, since a decision between them is then missing; the page keeps the part it shows. Only a release on the Committee's longer-run goals, known by its headline and saying nothing of the target range, is left out (22 August 2025). `year_ends` `{year, middle, day, url}` is the middle at the end of each year with a statement held, once a statement of a later year is held, with the statement that set it. |
| `projections` | The Federal Reserve's projections of the federal funds rate at the end of each year (`FED_RATE_YEAR_END`), with the fields of the Inflation page's `projections`; each target's `period` is a year (`YYYY`). |

The US part is headed "Fed projections and the rate that followed" and says that the projections are what Fed officials thought appropriate policy, not a promise or a prediction. It shows the range and its middle with the day it last changed and the statements, a chart of the middle in force at the end of each month that had ended by the newest statement, every decision in a table, and each meeting's medians in a table with the middle at each year end known, followed by how past projections did ([below](#how-past-forecasts-did)).

The UK part shows the rate with the day it last changed and the day it was read, a table of every change with its source, and a chart of the rate in force at the end of each month that had ended by `read_on`, running into each fourth-quarter forecast with its range: a collection that stops draws no month it did not see. The credit names `read_on`.

**No Bank of England minutes or forecasts.** The Bank's minutes, summaries and Monetary Policy Reports are the source `boe`, whose reuse needs the Bank's permission. It is outside the public index, so it is in no news list, and `rates.py` reads only `boe_database` snapshots of `IUDBEDR`; a test puts minutes and a report in the archive and finds nothing of them in the file. Both Economy pages link to the Bank's own report instead.

## Forecast rules

`scripts/economy/forecast_rules.py` writes down, for each economy forecast, what it measures, the publisher's own words for it and where they were read, what it is compared with and in what unit an error is given. It is written before any comparison: while `outcome` is null nobody may work out an error, and `why_not_scored` says why. The pages' files carry the rule with the forecasts.

| Series | The publisher's words | Outcome |
|---|---|---|
| `HMT_CPI_Q4` | "CPI (Q4 on Q4 year ago, %)", Table 2; Annex 2 names "CPI (Q4) Consumer Price Indices release, Table 2, Code D7G7" | The ONS's official fourth-quarter figure (`TREASURY_CPI_READING = "quarter_index"`, chosen by Karim on 2026-12-22): UK consumer price inflation for the quarter as the saved copy of D7G7 gives it, the quarter against the same quarter a year earlier, in percentage points. The other reading, `monthly_average` (the average of the October, November and December rates), stays available; with the setting at None nothing is compared and the page gives `TREASURY_CPI_UNSETTLED` as the reason. |
| `FED_RATE_YEAR_END` | "The projections for the federal funds rate are the value of the midpoint of the projected appropriate target range for the federal funds rate or the projected appropriate target level for the federal funds rate at the end of the specified calendar year", the note to Table 1 | The middle of the target range at the end of the year, as set by the last policy statement of that year; the error in hundredths of a percentage point. |
| `FED_PCE_Q4` | "PCE inflation"; "projections for both measures of inflation are percent changes from the fourth quarter of the previous year to the fourth quarter of the year indicated", the note to Table 1 | Published PCE inflation on the same basis, in percentage points: BEA's fourth quarter on the fourth quarter before (`pce`). |
| `HMT_BANK_RATE_Q4` | "Official Bank rate (level in Q4, %)", Table 2; Annex 2: "Official Bank Rate (Q4) (Previously Bank of England repo rate (Q4)), Code BEDR" | Not settled: neither says whether the level is the rate at the end of the fourth quarter or its average over the quarter, and the forecasters collected may differ (Annex 3 has a mark, "g: end period", for a forecaster's figure given at the end of a period). `TREASURY_BANK_RATE_READING` is None until decided: `quarter_end`, the rate in force on 31 December, or `quarter_average`, its average over every day of October to December. No error is worked out and the page says so. |
| `CICPIUS` | "Consumer Price Index (all urban consumers) (index, 1982-1984=1.00)", STEO Table 9a | The yearly rate in the newest outlook that records the month as history, worked out within that outlook, as for the energy series; the error in percentage points of the yearly rate. |

The Treasury's two were read in HM Treasury, Forecasts for the UK economy, December 2026 (No. 473): Table 2, its accompanying data tables and Annex 2 (Data definitions), as GOV.UK served them on 2026-12-18. The publication's collection page and the database page give no other definition. The Fed's were read in the note to Table 1 on each meeting's projection page, March 2025 to September 2026. Errors, when a rule allows them, are forecast minus outcome, in percentage points for inflation and hundredths of a percentage point for policy rates.

Each Treasury setting is one constant in `forecast_rules.py`. Setting it to one of its two readings fills the rule's `outcome`, clears `why_not_scored` and scores the series on the next build; anything else is refused. The inflation setting is `quarter_index`; the Bank Rate setting is still None, so the Treasury's Bank Rate forecasts are not scored and the Interest rates page says why.

## How past forecasts did

Every block of forecasts the Economy pages show carries `accuracy` (`scripts/economy/accuracy.py`): the Treasury's `forecasts` on both pages, EIA's `outlook` and the Fed's `projections`. It is absent from files built before it was worked out, and null when the series it is compared with may not be shown, since it would reveal what that series turned out to be.

| Field | Meaning |
|---|---|
| `outcome_series` | The series the forecasts are compared with: `D7G7`, `IUDBEDR`, `CICPIUS` (EIA's own later outlooks), `FED_TARGET_RANGE` or `DPCERG`. |
| `outcome`, `error_in` | From the rule. |
| `lead_time` | How lead time is counted: months from the edition to the target month for EIA's months, from publication to December of the target year for year ends and fourth quarters. A forecast published after its target period ended is left out. |
| `outcomes` | The outcomes scored, each with its label: `latest` always; `first` beside it where the source gives both (EIA's first outlook to record a month, the first PCE figures this site held). |
| `few_below`, `few_in`, `no_average_below` | A band resting on fewer than 5 years (12 target months for EIA's months) is `few`; below 3 years no average is given (null for months, which keep the energy pages' limit). |
| `scored`, `why_not_scored` | Whether any error may be worked out; if not, why: the rule's own reason, or that the outcomes are not collected (no PCE figures, no statements, no Bank Rate). `bands` is then empty. |
| `bands` | `{band, forecasts, target_periods, years, few, missing, missing_why, latest, first}` for `0-3`, `4-6`, `7-12`, `13+` (months) or `0-5`, `6-11`, `12-23`, `24+` (year ends). `latest` and `first` are `{bias, size}` or null. `missing` counts target periods left out because the publisher never gave a figure for them, as BLS for October 2025, with `missing_why`. |
| `years_differ` | Whether the bands with forecasts rest on different years. |

An error is forecast minus outcome. The `bias` is the average error with its sign, the `size` the average of its absolute value; within a band each target period's errors are averaged first, then the periods, so ten editions for one year weigh as one. Nothing is pooled across countries, measures or sources. Only counts and averages are published, never the outcomes themselves.

## Fixtures

## Fixtures

`web/src/forecast/fixtures/` holds the files the builder writes from a small made-up archive (`tests/forecast_fixtures.py`): four editions, January to April 2026, three years of months, a corrected history month, WTI moving as Brent does but by less, no passages yet for April's oil prices, renewable generation missing from February's workbook, daily and weekly values from January 2025 into April 2026, one Table 2 figure, UK inflation with collected forecasts, US consumer prices from both sources, US PCE prices, all items and excluding food and energy, from two copies of BEA's real table, the second revising January 2026 of each, UK Bank Rate with its forecasts, the Federal Reserve's real statements and projection pages to March 2026 (`tests/fixtures/collectors/fed/held/`), the World Bank's real price forecasts of 2025, and the ECB survey's real rounds published by April 2026. The other values are invented. A test fails when they differ from what the builder writes; rewrite them with `python -m tests.forecast_fixtures`.

## Latest changes number cards

The nightly run writes `cards.json` after checking the series files and before hashing the staged directory.
GET and HEAD use `/api/forecasts/<version>/cards.json`. Older releases without cards return 404. A quiet edition has an
empty `cards` array. A failed write stops the switch. The standalone workbook export does not assign freshness.

The `steo-cards/1` payload carries `built_at`, `newest_edition` and `cards`. The newest published edition is
compared with its predecessor in edition order for its own year and the next. Each complete yearly change retains
the series rule, old and new figures and the revision, realisation and correction split. The signed percentage
uses the absolute previous value as denominator. A zero denominator has no card. The threshold is strictly
above 2% in magnitude before rounding, calculated from the workbook cells. Ties sort by series ID then year.

**One place for oil.** Brent and WTI usually move together, so they take one place a year (`place` on their lines in
`scripts/forecasts/series.py`): the page shows the card of the larger move in percent, Brent's if they are equal. The
bundle's `cards.json` keeps the card of each that passed the threshold. Where the other series has a yearly change too,
however small, a card names it in `pair`: `{series_id, percent, headline}`, such as "WTI 2027 average down 0.9%".
Publishing picks one card for each place after it has left out what is switched off (`scripts/deploy/permitted.py`). So
if the shown price is off, the other takes the place if it passed the threshold; if the named one is off, `pair` goes.
A publication kept for pages still open on it, whose bundle has been deleted, holds only the card it showed: if that
one is switched off, its place there stays empty.
Cards written before there were pairs have no `pair` and are published as they are. `pair` is not part of the card's
ID. In development, with no public folder, the bundle's file is served as it is, with both cards.

Each card includes both monthly lines with workbook links and cell references, a headline, an Explorer path
and an optional explanation reference. The ID hashes the displayed evidence and metadata before adding the
badge and explanation. The explanation provider must check its own cutoff, prompt, model and evidence freshness.
An edition and release date absent from the last active index earn a new_today badge for one successful run.
The first build without a prior index is unbadged. An unchanged release date on the same edition earns no new badge.

## New documents

The daily build writes `documents.json` in the same staged directory as the number cards, including when
there are no STEO workbooks. GET and HEAD use `/api/forecasts/<version>/documents.json`. An older bundle may return 404.
The Explorer availability probe still uses `index.json`. Document cards do not enable the Explorer.

While a data series is off the site, EIA's group is left out of the published file, which then has `withheld`
(see [the off switch](#permissions-and-the-off-switch)).

The `new-documents/1` payload names the run day in `collected_on` and groups `publishers` in registry order.
Each group includes `id`, `publisher`, `licence`, `credit` and `documents`. Each document has `title`, `url`,
nullable `published_on` and nullable `summary`. Label EIA news summaries as AI-generated and render fields as
plain text. Show the publisher credit. A null publication date means unknown. Use the file date for the badge
so that an older bundle after a failed switch never claims to be today's news.

Eligibility uses the UTC retrieval date in the checked public catalog. A late collection can have an older
publication date. Same-day retries retain those documents. On a quiet new day the publisher array is empty.
Multiple passages produce one card per document, with the highest snapshot ID winning within the day.
There is no separate generation call. The nightly forecasts step records the count under `detail.documents`.

## News

`news.json` lists what official publishers put out (`scripts/daily/news.py`), by plain rules and no model. The nightly run writes it
beside `documents.json`, from the archive and limited to what the public index holds of official publishers: those with
`"official": true` in `sources.json`. An independent outlet such as Clean Energy Wire stays in the index, in search and in
`documents.json`, and is not listed here; neither is a publisher without the field. An older bundle has no such file
(404), and then the pages show no news section. Home lists items on every subject and a topic
page only its own (see [topics and region](#topics-and-region)).

**Economy topics.** `scripts/sources/economy_news.py` decides whether an item is about inflation or interest rates, by the
same principle as the energy topics: from the title, and only when the title names no subject at all
from the opening words, and then only for publishers whose opening is the news (EIA's articles and weekly reports, and
GOV.UK announcements). Statistics offices, central banks and Ofgem are read by title alone. So an ONS inflation bulletin
or a Fed statement counts, and an EIA article on oil companies whose first sentence mentions interest rates, or an Ofgem
price cap announcement that explains itself with inflation, does not. Its switch `SHOW_ECONOMY_TOPICS` is off until the
rules have been checked by hand on real items. With it on, the file says `"economy_topics": true`, each item has
`economy_topics` (a list of `inflation` and `interest_rates`), and `recent` also holds the ten newest of each topic, among
all publishers and among those besides EIA. The Inflation and Interest rates pages then list their own items; until then
they show the shared list, as Home does.

`{"format": "news/1", "built_at", "labels": true, "new": [...], "recent": [...]}`. Each item has `source_id`, `publisher`, `title`, `url`,
`published_on` (the publisher's own date, never null), `class`, `collected_on` (UTC day the archive first held it, or the
revised text), `topics` and `region`. `new` is this night's news; `recent` the most recent other items, which a page shows when
`new` has none for it.

| `class` | Meaning |
|---|---|
| `new` | Its publication day is that of the previous good night for its source, or later. |
| `revised` | Its title, text or tables differ from a copy that an earlier good night served. Changed links or pictures do not count. |
| `collected_late` | Anything else. Never in `new`. |

- **Good night.** A run that served its index and a news list. A failed night moves nothing, so what it collected is news on
  the next good one. A source that could not be read keeps its own older point until it is read again, so after a long outage
  `new` can hold items that are weeks old, each with its date. A night that left a source out on purpose (paused) does move its point.
  A text changed before any good night served the document is not `revised`: it is classed by its date.
- **Files prepared late.** A file downloaded on a night that could not read it is news on the night that can.
- **Days.** Publishers give a day, not a moment, so a document dated the (UTC) day of the previous night counts as new: that
  night did not find it.
- **No date.** A document whose publisher gives no date is left out: BLS and ONS series downloads, an Ofgem file with no date on its page or in its text (a replacement takes the date of the copy before it),
  and the Bank of England Database, where the date is the day the collector found the values. So is one dated after the run.
  They stay in `documents.json`.
- **Backfill.** Old documents collected at once are `collected_late`. On the first night ever there is nothing to be new since,
  so `new` is empty.
- **Superseded editions.** The copy the ONS keeps of a bulletin it corrected is left out; the corrected bulletin is `revised`.

Short-Term Energy Outlook files, which the archive names after the file (`nov26.pdf`), get a readable title
(`scripts/sources/steo.py`). If the list cannot be built, the run is partial, the served list stays, and the next night takes
over what this one would have listed (`news_failed` in the run's record).

While a data series is off the site, EIA's items are left out of both lists of the published file, which then has `withheld`
(see [the off switch](#permissions-and-the-off-switch)). The bundle keeps the whole list, and the nightly run compares with
that one, so the filter never counts as a change.

### Topics and region

Word rules give each item its topics (oil, gas, electricity, renewables; several or none) and a region (`us`, `uk`,
`global`), with no model (`scripts/sources/news_labels.py`). They read the title, and for EIA's articles and weekly reports and the UK energy department also the
publisher's own opening words, up to 500 characters. EIA's articles also have summaries written by a model in the archive;
the rules do not use them.

- **Topics** come from the title, and from the opening words only when the title names none. Every edition of the
  Short-Term Energy Outlook has all four, and the price cap has gas and electricity. An item about wind, sun, water or another renewable source is renewables, and also electricity only when it names electricity in its own right: nuclear power, coal-, gas- or oil-fired power, the grid or transmission lines:
  "Solar generation passed coal" is renewables only, "Nuclear and hydropower output rose" both. Nuclear and coal- or
  gas-fired power are electricity, Great British Energy is renewables (its nuclear arm electricity), and nuclear fusion and electric or hybrid cars are no topic.
- **Region** is that of the place named first, in the title or else in the opening words; another country, several or the world
  is `global`. Between the US and the UK the publisher's own country wins. With no place named it is the publisher's own country.

The rules are frozen at v1 since 2026-12-22, when Karim accepted them although both checks by hand had failed as measured
([results](evaluation.md#results-of-the-label-checks)). From the
first nightly run with the labels on:

- the file has `"labels": true`, and every item has `topics` and `region`;
- each item shows US, UK or Global. Home and each topic page say which items they list;
- `recent` holds the ten newest other items and the ten newest of each topic, newest first, and the same again among the
  publishers besides EIA. Home and each topic page show their first ten;
- a file without `labels`, such as one in a bundle rolled back to, is still `news/1`: every page then shows the same plain list, which
  says that it covers every subject. `SHOW_LABELS = False` in the module makes the next nightly run write such a file.

The off switch for a data series leaves EIA's items out of a labelled file in the same way, and what is left is still the newest of
the other publishers.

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

The nightly run prepares explanations for the first five cards the page shows, so the two oil prices count as one a year (`scripts/daily/explanations.py`), before the switch. Each is the investigation the button would start, kept in the API's run store as a shared answer and linked by its exact month, cutoff and two cells. One already saved with the same inputs is reused without a call. A refusal is kept for the button but not linked. A draft the assistant returned because a later call failed is stored as failed, never linked or listed, and tried again. A change that gives no usable answer is tried on three nights at most. An edition pays for at most five changes over all its nights (the cards can change as history arrives), kept in the spend file under `explained`; trying one of those again does not count twice.

Preparation is off unless `RAG_DAILY_EXPLANATIONS` is `on`; the rest of the nightly run does not depend on it. On the server, `deploy/aws/site.sh explanations-on` (or `explanations-off`) sets it for the next run.

Explanations have their own cap of $0.25 per edition, apart from ingestion's daily cap. The total is kept beside the archive in `explanation-spend/EDITION.json` and written before each paid call with the most it could cost (one input token per byte sent, and every attempt a client that retries may make: three for reranking and query embeddings, one for model calls), so a repeated or killed night cannot spend it twice. A call that could pass the cap is not sent, and nothing more is tried for that edition; cards without an explanation keep their Investigate button. If the process is killed while explaining (the server is short of memory), later nights only link what is already saved, so the index keeps being updated. To try again, remove `"running": true` from that file and leave its `dollars`. The run record lists each card's outcome and cost under the `explanations` step.

A visitor may send six investigation or follow-up requests a minute; the seventh is refused (429, with
Retry-After) before the archive is read. Saved explanations and unknown changes use no daily question, so this
limit is what bounds them.

## The list on Sources

`GET /api/sources` lists every publisher whose documents, figures or headlines the site shows, with the licence, credit and terms in `sources.json` (`api/sources.py`). One that has nothing yet is left out. Each entry says:

| Field | Meaning |
|---|---|
| `search` | `yes` if the Research Assistant can search its documents, `paused` while they are withheld because one of EIA's series is off, `no` if the index holds none. |
| `shown` | `figures` where a page shows one of its data series (or, for GDELT, the news meter, also while it waits for more weeks), `headlines` where the headline strip shows it. |
| `figures` | The data series of it that the pages show, by name. Empty for a publisher of headlines or documents alone. |
| `not_shown` | What the site has of it but does not show at the moment, by name: a series switched off, headlines withheld with it or last read more than three days ago, the news meter without its price. The publisher stays listed. |

An outlet or the news meter that is switched off is the same as one never switched on, so it is not listed for that. Which series have values is read once, from the served bundle's files, as the dates below are; what is switched off is read on every request. Without published pages (the full index, used locally) only the index's publishers are listed.

## Forecast dates on Sources

GET /api/sources adds three top-level fields alongside sources and last_run.

| Field | Meaning |
|---|---|
| `newest_edition` | The served index's publication-order choice of STEO edition (YYYY-MM), or null. |
| `latest_observation` | Most recent observed day in any served series (YYYY-MM-DD), or null. |
| `observed_through` | Series codes mapped to their latest observed days. Missing series have no current observation in the index. |

Use each series' date when labelling Henry Hub, Brent, WTI and weekly storage. A recent price
cannot establish how current storage is. Observations cover only periods beyond STEO
history. Collection checkpoints and the last run's finish time are separate.

The API reads the small index once when it opens the public bundle. An already-running
process keeps its own dates across a switch. After a restart the dates reflect the
newly selected bundle, including a rollback. If the index is unavailable or invalid,
or the deployment does not serve STEO, the dates are null and the map is empty.

### Investigating an Explorer point

The page asks `GET /api/investigations`, which answers `{"available": true}` while forecast files are published, or false with a message while EIA's text is withheld. During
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

## Forecasts entered by hand (`scripts/forecasters/entered.json`)

Australia's Resources and Energy Quarterly (`AU_REQ_BRENT`, source `australia_req`) and the IMF's World Economic Outlook (`IMF_WEO_OIL`, source `imf_weo`) are entered by hand, since Australia's site drops scripted downloads and the IMF bans automated bulk ones. No code in this repository visits either. Each series states `years: calendar` and `prices: nominal`; each edition its `edition` (the month it is named for, so September 2025 is `2025-09` though it came out on 7 October), `name`, `published_on`, `url` (the report's PDF), `read_on` and `figures` (`{year, value, locator}`, the locator naming the table, page and, for Australia, the spreadsheet cell). `figures()` in `scripts/forecasters/entered.py` refuses the whole file for any fault, including every check `forecasters.json` makes of an edition, and otherwise gives each figure as a row of the archive's `forecaster_figures` table: copy 1, available from its publication day, retrieved on the day it was read. Its `sha256` is a fingerprint of the row itself, since no publisher file is kept. A figure is added only after Karim approves it. Both series are in `sources.json` with their credit, so `series off AU_REQ_BRENT` (or `IMF_WEO_OIL`) takes them off like any other. The nightly run puts them in `forecasters.json` beside the archive's forecasters (`entered_figures` in `scripts/daily/forecasts.py`). When the file has a fault, none of its figures is published and the other forecasters still are: the run ends as partial and the email says why. The served file is kept when the archive gives no forecaster of its own, as before.
