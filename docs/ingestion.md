# Collect and inspect source evidence

Run collector commands from the repository root. The [source inventory](../sources.json) lists publisher URLs, coverage, and publication history. Use `uv run python -m scripts.ingestion --help` for the available source IDs.

## Licence gate

Each entry in `sources.json` records `licence` (the licence name), `credit` (the credit line to display) and `public_index` (whether public display is allowed). `official` says whether the publisher is a public body; only those appear in the site's news list. `briefing` set to `"journalism"` lets the daily briefing also draw on an outlet that is in the public index (Clean Energy Wire is the only one); it makes nothing official, and the briefing follows the rules in [usage.md](usage.md#journalism-in-the-briefing). `"searched": false` marks a source whose files are figures for the pages only (BEA, `eia_api`, `hmt_forecasts`): the corpus export never makes passages of its snapshots, so it is in neither index. The server's unattended job runs collectors with `--server`, which refuses a source missing any of the three or marked `"public_index": false` (such as the Bank of England, whose minutes and summaries need permission to reuse publicly). A local run without `--server` collects any source, so the local archive keeps the Bank of England documents. The public index, its bundle and the site's Sources page read the same fields. Once a publisher stops being public, every publish (so every deploy) takes its items out of the news list, the new documents and the dated events of every kept publication, and replaces the briefing items that quote it with a notice; the API stops showing saved answers that were given its text. The API does not start on a bundle that still holds a publisher's passages, and a deploy that never becomes healthy goes back to the release before, with its lists. So a searched publisher takes more than the change: [the steps](aws.md#taking-a-publisher-off-the-site). The Sources API (`/api/sources`) also gives the date of each publisher's latest release in the index it serves, the date collection has reached as the last successful daily run recorded it (null for a publisher not collected on the server yet), and the last daily run's day, finish time and status (`last_run`, null before the first run; never its error). Both come from the daily runs table in the event store.

An entry's `series` records what may be done with each data series on the pages; see [forecast-files.md](forecast-files.md#permissions-and-the-off-switch). Its `headlines` names an outlet's feed for the topic pages' [headline strip](forecast-files.md#headlines-from-other-outlets), which no collector reads and no index holds.

## Find a collector

Each [collector module](../scripts/ingestion/collectors/) has the same name as its source ID. `eia_news.py` handles Today in Energy articles, `eia_steo.py` handles Short-Term Energy Outlook editions, and `ons.py` handles ONS inflation releases. The same command accepts every source listed by `--help`. This example collects Federal Reserve releases for January 2025.

```sh
uv run python -m scripts.ingestion fed --since 2025-01-01 --until 2025-01-31
```

Without `--since`, a source resumes from its last completed day. Each run ends by preparing citable snapshots from downloaded files: PDF page text (with OCR only for unreadable pages), workbook cells and data records. Preparation also picks up files left by an earlier failed run, and `uv run python -m scripts.ingestion --prepare-only` runs it on its own.

On the server, Clean Energy Wire resumes from its checkpoint, or without one from the newest article the archive holds, and goes back 60 days at most. Days further back are named in the run's record (`not_collected`) and can be collected by hand with `--since` and `--until`. One night makes at most 250 requests, each new try after a refusal included, and starts none after 15 minutes. A night that reaches a limit fails as a source and keeps its place. An article whose text is the same is not saved again when only its document type label differs, since older roundups were saved with another collector.

**Corrections.** Publishers correct a page or replace a file in place after its release, and sometimes list one late. So a resumed run also reads again what came out up to this long before its resume point, and saves what changed as a new copy; an unchanged page or file adds nothing. An explicit `--since` keeps to the window asked for.

| Source | Read again for | What |
| --- | --- | --- |
| EIA news | 14 days | articles |
| STEO | 14 days | an edition's workbook and report, not its notices |
| Ofgem | 60 days | announcements, their press releases and rate files |
| ONS | 62 days | bulletins, with the versions they replaced; the two series files are read on every run |
| Federal Reserve | 60 days | statements, minutes and projections |
| Clean Energy Wire | 3 days | articles |

The energy department and the Commons Library list a changed page again under its new date, and the data sources (the Bank of England Database, BLS, BEA, the Treasury's averages and EIA's API) read earlier values again on every run. A correction made later than this is seen only by a run with `--since`.

A page or file the archive holds that cannot be read again fails nothing: the copy held stays, and the run notes it (`Collection.renew` in [common.py](../scripts/ingestion/common.py)). A page that has lost more than half its words counts as unreadable, since it is most likely an error page. Once a held page cannot be reached, or the site refuses it, no other held page of that source is asked for again that night. One the archive does not hold must be read, or the source fails and asks again on its next run. The nightly run keeps the notes in its record (`added`, under the source) and emails each when it first appears and then on Mondays while it stands.

Automatic STEO runs also check older release rows back to the coverage start for newly linked workbooks and reports.

Ofgem checks price cap announcements and matches press releases by publication date. From each quarter's rate files it takes the price cap levels (tables and rates model), the final levelised rates model (Annex 9) and the summary of changes, chosen by the text of Ofgem's links. It leaves out the workbooks behind the calculation, such as the methodology annexes and the demand and losses workbook, which would make the index about nine times larger. Automatic runs also check the rate file links for quarters that have not ended before the resume date. Older announcements than those above only have new links downloaded. A press release is looked for in Ofgem's sitemap for a week after its announcement, and once held is read again at its own address. A file first seen after its announcement has already been collected or left the time window keeps the announcement date as `announced_on` in the asset metadata. It is dated by the day it was collected (unless it states its own date), so a date-limited search before that day excludes it. Explicit date windows skip these older announcements.

On the server, STEO and Ofgem file preparation reads workbook cells and native PDF text only. The server retains the PDF bytes in SQLite and flags pages needing OCR for the Mac’s table extractor. The Mac can process those tables from the checked-out archive even after the collection checkpoint has passed their release date. Such a report is marked as prepared without OCR, so the Mac’s next refresh prepares it again with OCR from the PDF in SQLite and its scanned pages join the prose search once that archive is checked in.

For local runs and other sources, each run then extracts the table rows in that source's PDFs that have none saved yet (usually just the new ones) with Docling, locally: about 1.5 seconds for an ordinary page and 10–20 seconds for a dense statistical table. The rows are saved in the archive's `pdf_table_pages` table, per extractor version, outside the snapshot so that a snapshot's content hash and passage IDs never change. `uv run python -m scripts.ingestion --extract-tables` extracts every PDF page without saved rows, for a first backfill of the whole archive (a few hours) or to retry failed pages; an interrupted run keeps the pages it finished. A Docling upgrade changes the extractor version, so the pages are extracted again. Pass `--db` to extract the tables of another archive. Every collector module exposes `collect(run)`, which receives a shared `Collection` with the database, the date window and the HTTP reader, and saves documents through `run.save` and files through `run.asset`. A collector for a source with a current feed also exposes `recent(run)`. A collector that sets `REQUEST_INTERVAL` gets that many seconds between requests.

Shared HTTP and source lookup live in [common.py](../scripts/ingestion/common.py). It names this project to every publisher, and to EIA's sites adds a link to this repository, since EIA refuses the plain name. A refused request's error keeps the status, the content type and the start of the page, without the address, and for a request that carries a key only its ordinary words ([refusals.py](../scripts/ingestion/refusals.py)). A busy site's `Retry-After` is waited out up to 2 minutes at a time and 10 minutes in all for one source's collection. A site that asks for longer is left alone until that time has passed, and a source whose waits are used up is not asked again in that run; either way the source fails with the reason and the others carry on, because the Research Assistant is stopped until the nightly run ends. The same limits hold for a collection run by hand. [storage.py](../scripts/ingestion/storage.py) saves snapshots and assets. [evidence.py](../scripts/ingestion/evidence.py) prepares saved files for indexing and uses the shared [PDF reader](../scripts/ingestion/pdf.py) and [PDF table extractor](../scripts/ingestion/pdf_tables.py).

Downloaded files are registered in the SQLite `source_assets` table. Each row identifies the publisher, URL, file revision (SHA-256) and local path. For STEO files, `metadata_json` records the edition and release date (`edition` and `released_on`). ONS series files store the series code in `series_id` and `title`. Run `uv run python -m scripts.ingestion --migrate-metadata` to import the legacy registries in an older archive.

A download that cannot be read, such as a web page sent in place of a workbook, a damaged workbook or a cut-off PDF, is refused before it is saved (`check_readable` in [evidence.py](../scripts/ingestion/evidence.py)). Its source fails by the file's address, keeps its place and asks for the file again on the next run. A saved file that preparation still cannot read fails only its own source; every other file is prepared and the other sources go on. STEO and Ofgem runs ask for such a file again, and once a readable copy has come from the same address the unreadable one no longer counts. A STEO notice without any words is left out.

**A publisher that changes its page.** A collector that no longer recognises anything on a page fails its source. One that still recognises the older entries would go on without the new ones, so these are noted in the run's record and emailed like the notes above, though the run succeeds:

- Ofgem links fewer cap files than usual, the sitemap has no press release for an announcement, or the page has no quarter that starts within 20 days.
- The outlook's list has a row newer than any it could read, or an edition has no tables workbook the day after its release.
- The Federal Reserve's calendar has no statement for a meeting that has ended.
- A daily series of EIA's data API has no value for 14 days, or a weekly one for 21.
- A publisher has released nothing for longer than its calendar allows: 21 days for EIA news, EIA's weekly reports, Clean Energy Wire and the energy department, 45 for STEO, the ONS and the Federal Reserve, 60 for the Bank of England Database, 75 for the Commons Library and 110 for Ofgem ([quiet.py](../scripts/daily/quiet.py)). This rests on the newest release in the index, so it also catches a reworded page that none of the other checks knows. The ONS's two data series do not count, since they change every month whatever happens to its bulletins.

## Collect latest observations

`eia_api.py` reads daily Henry Hub and Brent spot prices and weekly working gas in storage from [EIA's data API](https://www.eia.gov/opendata/). They go to the archive's `latest_observations` table rather than to snapshots, so they are not indexed or searched. The Forecast Explorer shows those after the last recorded month as provisional values, the Oil and Gas pages draw the whole history beside the monthly figures, and they never count as outcomes, errors or accuracy. Each run reads a series from 30 days before its last saved day, checks those values again and replaces any that EIA revised. A revision to an older value is seen only with an explicit `--since`, which checks everything from that day. The `observation_versions` table keeps every value a date has had, each with the UTC time it was first seen.

**Daily WTI is on hold.** Its feed (`RWTC`, route `petroleum/pri/spt`, $/BBL) is defined like Brent's, but no request has confirmed that name and unit, and collecting it is not approved. While `on_hold=True` stands on its line in `eia_api.py`, no run asks for it, and the Oil page shows WTI's monthly figures alone. To release it, once approved:

1. Check the name and unit in one reply of the API. A reply with another series or unit is refused, not saved.
2. Delete `on_hold=True`, and the comment above that line once the name and unit are confirmed.
3. In the same change, correct the texts that say WTI is not collected: in `sources.json`, the `coverage` of `eia_api` ("Daily WTI is set up but not collected yet") and the first sentence of `RWTC`'s `note` ("Not collected yet; the API's name for the series is not confirmed"); the first lines of `eia_api.py`; *Latest observations* in [aws.md](aws.md); *Daily and weekly values* in [forecast-files.md](forecast-files.md); and this section. The test in `tests/test_eia_api.py` that WTI is not requested changes with them.
4. Collect once.

The API needs a free key in `EIA_API_KEY`. Without one the command stops before any request. The saved request and every error leave the key out.

```sh
uv run --env-file .env python -m scripts.ingestion eia_api
```

EIA's weekly storage covers the Lower 48 states, while the outlook's end-of-month figure is the US total, which adds Alaska's working gas (27 billion cubic feet in January 2025, about 1%).

## Collect US consumer prices

`bls.py` reads three monthly US consumer price indexes (all items, energy, and all items less food and energy; not seasonally adjusted) from the Bureau of Labor Statistics' [public data API](https://www.bls.gov/developers/). It needs no key: each run makes three of the 25 requests a day allowed without one. Each series is one file holding every month from the year before coverage starts, so a yearly rate has its base. A file is saved again only when a figure or its footnote changes, and once each January, when the request gains a year.

BLS published no index for October 2025, because of the lapse in government funding, and the API returns `-` for it. `monthly_values` reads such a month as `None`. Nothing fills it in, so the yearly rates for October 2025 and October 2026 are missing too.

The text of the CPI release is not collected. Checked on 2026-12-19:

| Place | What it carries | Can a script read it? | Terms |
|---|---|---|---|
| [bls.gov](https://www.bls.gov/bls/news-release/cpi.htm) | The release | No: every page, the feed and `robots.txt` answer 403 to this project's client. The refusal says automated programs must follow BLS's usage policy | [Public domain](https://www.bls.gov/opub/copyright-information.htm) |
| [FRASER](https://fraser.stlouisfed.org/title/consumer-price-index-6838), St. Louis Fed | The release as PDF | The issue list does not answer; the PDFs do | Its [terms](https://fraser.stlouisfed.org/terms-of-use) forbid bots and scrapers and any use but personal, non-commercial use, so it is no longer read |
| dol.gov, BLS's parent department | Not established | No: 403 | Not checked |
| [Economic Indicators](https://www.govinfo.gov/app/collection/econi), Council of Economic Advisers, on govinfo.gov | Consumer price tables about a month later, without the release's commentary | Yes | US government work, no copyright |
| [Joint Economic Committee](https://www.jec.senate.gov/) monthly inflation update | Its own summary, not the release | No: 403 | Not checked |

Until one of these changes, a page about US inflation can show numbers only, and should say so. The CPI releases collected earlier stay in the archive and searchable.

BLS's [API terms](https://www.bls.gov/developers/termsOfService.htm) ask for a statement that it cannot vouch for the data once retrieved, which the credit line in `sources.json` carries, and for the date the data were retrieved, which `source_assets` records.

A dry run into an empty throwaway archive on 2026-12-19 fetched 3 files of 3.3 KB each, 35 months in each with October 2025 blank. They make 72 passages of about 15,000 tokens, $0.0003 to embed. A second run saved nothing. Each month's new figures would add about the same again, since a changed file is a new snapshot.

## Collect US PCE prices

`bea.py` reads the monthly PCE price indexes, the measure of the Federal Reserve's inflation projections, from the Bureau of Economic Analysis' [data API](https://apps.bea.gov/api/). One request asks for NIPA Table 2.8.4 (monthly, 2017=100, seasonally adjusted) from two years before the coverage start, so that the first fourth-quarter rate the Fed's projections are compared with (2025, against 2024) and 2024's own have their bases. Only two series are kept, by code, with their line checked: `DPCERG` (PCE) and `DPCCRG` (PCE excluding food and energy). A reply with another table base, a line under another name, a value that is not a number or a month twice is refused, saying what it held. BEA published October 2025, unlike BLS, so no PCE month is treated as never published.

**Terms.** The [API terms](https://apps.bea.gov/API/_pdf/bea_api_tos.pdf) (read 2026-12-21) allow the data to be searched, displayed, analysed and retrieved. Every service that uses it must show prominently: "This product uses the Bureau of Economic Analysis (BEA) Data API but is not endorsed or certified by BEA." The content may not be modified while still credited to BEA, no endorsement may be implied and the BEA logo may not be used. The notice is in the series' credit in `sources.json` and beside the PCE chart on the Inflation page, which shows it even without a credit. There is no key-free route: `robots.txt` disallows the NIPA flat files, and the iTable pages are an interactive application, not a download service.

**Key.** Every request needs a free 36-character key (https://apps.bea.gov/api/signup/, activated by an emailed link) in `BEA_API_KEY`. Without one the command stops before any request. A request without a valid key gets status 200 and an empty body, and other errors also come with status 200 inside the reply, so a reply without the expected figures is refused. BEA repeats the key in each reply's request parameters: it is replaced by `[key]` in the reply before anything is read or saved, a reply that repeats it in any other form is refused and nothing of it kept, and the saved address and every error leave it out. On the server it is stored like EIA's, as the `bea-api-key` parameter (`deploy/aws/site.sh secrets`). Limits: 100 requests, 100 MB and 30 errors a minute; the collector makes one request.

**Revisions.** BEA revises earlier months. A reply is saved as a copy only when one of the kept figures differs from the last copy of the table, whatever years it asked for (each reply states when it was made, so bytes always differ). A copy's retrieval day is the day its values were first seen, and the Inflation page reads, for each month, the first value held and the latest with the day each was first seen, from the copies in order ([format](forecast-files.md#the-inflation-pages-file)). No archive table changes. The first value is the first the site held, not necessarily BEA's first estimate.

**Not searched.** Each saved copy is still prepared as a snapshot, which the Inflation page reads, but `bea` is marked `"searched": false` in `sources.json`, so the corpus export leaves its snapshots out (`scripts/indexing/export.py`): they get no passages, no embeddings and no place in the full or the public index, and the Assistant never sees them. A copy would otherwise have been about 810 passages of raw JSON rows. EIA's daily prices (`eia_api`) and the Treasury's averages (`hmt_forecasts`) carry the same mark; they are kept in tables of their own, not snapshots. The mark is separate from `public_index`, which also decides whether a source may run on the server, so BEA stays collectable there and has no sanity search in `scripts/daily/sanity_searches.json`.

**Dry run.** `uv run --env-file .env python -m scripts.ingestion.collectors.bea` prints what one request brings and keeps, and saves nothing. On 2026-12-21, done by hand: 1 request, 357,566 bytes, 1,426 rows (31 lines, January 2023 to October 2026); kept 46 months of each of the two series. Notes: "LastRevised: November 25, 2026". The reply is in `tests/fixtures/collectors/bea/`, the key replaced.

```sh
uv run --env-file .env python -m scripts.ingestion bea
```

**At night.** Collected every night, as are the Treasury's forecasts and the Fed's projections: see [the Economy pages' sources at night](#the-economy-pages-sources-at-night). A reply over 1.5 MB, about four times the real one, is refused. So is one in which a series moves more than 3% from one month to the next: from January 1959 to October 2026 the most was 1.23%.

## Collect UK energy department announcements

`desnz.py` reads the news stories and press releases of the Department for Energy Security and Net Zero from GOV.UK. The search API lists what is tagged with the department and the Content API gives each item's text. It is left out of the nightly run until its first collection is approved (`PAUSED_SOURCES` in `scripts/daily/run.py`).

- **Taken:** the title, summary line, body text, tables and link addresses of items whose publishing body is the department itself.
- **Left out:** items another body published and only tagged with the department, anything but English news, withdrawn items, attachments, pictures with their captions, and linked pages. An entry that names no publishing body is left out too. The run prints how many listed items are not the department's own, and the address of any that names no body or is skipped for another reason.
- **Dates:** an item keeps the London day it was first published. GOV.UK updates an item in place and lists it again under the time of the update, so a nightly run saves the changed text as a new copy of the same document, which the news list shows as revised if its words changed. A new time with the same words, as when a translation is added, also saves a copy, but is no news: the copy records the new time, and it has happened to one of the 201 items in two years. An edit that GOV.UK does not give a new time is not seen. Each run looks back seven days before its window, because the department can give an item an earlier time than the moment it appeared. An explicit `--since` takes only items first published in the window.
- **Third-party material:** GOV.UK has no field that marks it. Its [terms](https://www.gov.uk/help/terms-conditions) say that it usually credits the copyright holder of content outside the Open Government Licence, so an item whose text carries such a notice is left out. None of the 261 items listed since January 2025 has one, so the rule has met no real case. Credits on pictures do occur, and no picture is taken. Quotes from companies inside a press release are kept.

Checked on 2026-12-20: `robots.txt` allows both APIs (it bars `/search/all` and print pages), and the [reuse page](https://www.gov.uk/help/reuse-govuk-content) allows scraping within it. The Content API allows ten requests a second and the collector makes one. The search API is unsupported and may change without notice, so a listing holding anything but news, or ending early, stops the collection.

A dry run into an empty throwaway archive on 2026-12-20 listed 261 items from 2025-01-01, left out 60 from other bodies and saved 201 (2 to 16 a month) from 4.6 MB of replies, in about three and a half minutes. They make 1,614 passages of about 387,000 tokens, $0.008 to embed, which is 0.7% of the public index and under the growth limits. About two new items come out in an ordinary week, which add about 16 passages; the fullest week had six.

Nearly all of them concern energy: about 189 of the 201, or 1.8 a week. 183 name an energy word in their title or summary; the other 18 were read by title and summary, and six are about energy too. The remaining 12 are climate diplomacy, appointments and the like. Of the 60 items left out, 53 also name an energy word, including the Treasury's and Number 10's on household bills.

## Collect the Treasury's forecasts

`hmt_forecasts.py` reads what independent forecasters expected UK inflation and Bank Rate to be in the fourth quarter, from HM Treasury's monthly [Forecasts for the UK economy](https://www.gov.uk/government/collections/data-forecasts). GOV.UK [lists two files](https://www.gov.uk/government/statistics/database-of-forecasts-for-the-uk-economy). One holds every forecaster's figures and is never downloaded. The other holds the averages of every edition since January 2010 and is the only file read.

Only rows for the average (`Independent`), the highest and the lowest figure are kept. Every other row, a named forecaster's included, is dropped while reading. The spreadsheet itself is not saved: each figure records the file's address, its digest and its row. The `yearly_forecasts` table refuses any statistic but an average, median, highest or lowest. The values are not snapshots, so they are neither indexed nor searched.

The publication says that its averages and ranges "may be reproduced free of charge", accurately and not in a misleading context (November 2026, page 2). One forecaster's figures need that forecaster's permission as well as the Treasury's. GOV.UK's `robots.txt` allows both addresses.

What the three figures cover is stated in the publication's November 2026 edition. Page 3 says that independent averages and ranges "are based on forecasts made in the last three months". Tables 2 and 5 (pages 5 and 8) say the same above their Independent, Highest and Lowest rows, and that the OBR, IMF and OECD are left out. Those are the rows read here: the file numbers its CPI (Q4) and Official Bank rate (Q4) rows with those tables, and its values match them. The average of the month's new forecasts is another column on page 3 and is not used.

In 53 forecasts the file's highest and lowest are one number: 14 of inflation, from editions of 2018 and 2019, and 39 of Bank Rate, mostly while it stood still at 0.5% and 12 of them reading 0 to 0 in 2018 and 2019 (three of those with no average). That is no range, and may be one forecaster's figure, so neither is kept; where the average is that number too, it goes as well. 18 of the 53 are for a fourth quarter that was over when the edition came out, as January's for the year before, when forecasters agree on what is known. A file over 12 MB is refused, by its listed size and again by its downloaded one. If more than a fifth of the ranges for quarters still ahead are one number (35 of 736 in the file of November 2026), or any other average lies outside its range, the file has changed and is refused. So is one that has lost editions.

What each figure measures, and so what it may one day be compared with, is written down in `scripts/economy/forecast_rules.py` before any comparison ([forecast-files.md](forecast-files.md#forecast-rules)). For Bank Rate the publication does not settle it.

```sh
uv run python -m scripts.ingestion.collectors.hmt_forecasts   # dry run: lists files, sizes and editions, saves nothing
uv run python -m scripts.ingestion hmt_forecasts
```

Each run reads the whole file, whatever `--since` says, because the Treasury also corrects earlier editions in it. A file that gives over 5,000 figures, against 2,225 in December 2026, is refused and the saved figures stay. So is one that lacks a figure saved before, whether a whole edition or some of its rows, and the record says which; only a range that became one number may go, and no more than three forecasts in one run. A newest edition with more than one range of one number is refused too. The nightly run has this source paused ([below](#the-economy-pages-sources-at-night)).

On 2026-12-20 the file was 4.2 MB with 201 editions, January 2010 to November 2026 (none for May 2017 and November 2019). Of these, 198 forecast the fourth quarter's inflation; 197 of them and 1,150 figures would be kept. A saved copy of the same file (2026-12-18) gives 1,075 figures of Bank Rate besides, so 2,225 in all. The December 2026 edition was already out, but not yet in the file.

### Take back the yearly forecasts table

To take an archive back from version 8 to 7, for a release that only knows version 7, run the following with the newer code and nothing else using the archive. It drops the table and changes nothing else. The collected forecasts are lost, and the command prints how many; `hmt_forecasts` can collect them again for free. Back the archive up first.

```sh
uv run python -c "import sqlite3; from scripts.ingestion.storage import revert_yearly_forecasts as revert; revert(sqlite3.connect('data/eia.sqlite3'))"
```

It refuses an archive at any version but 8; one at version 9 must have [`forecaster_figures` taken back](#take-back-the-forecaster-figures-table) first. Versions are taken back newest first: to go on to version 6, then [take back `observation_versions`](#what-was-available-on-a-past-day).

## Collect the World Bank's price forecasts

The World Bank's Commodity Markets Outlook comes out in April and October, with a spreadsheet of price forecasts. The `world_bank` collector reads two of its rows, Brent and US natural gas, for the [Compare forecasters file](forecast-files.md#the-compare-forecasters-file-forecastersjson). Only the columns the sheet itself marks as forecasts (`2027f`) are read, and only in its first group of years: the same years come again further right, for percent changes and, since October 2026, for the forecasts of the edition before.

The figures go to the archive's `forecaster_figures` table, each with its edition, release day, address, cell and the file's digest. The spreadsheet is not saved, and nothing is indexed or searched. A figure the World Bank changes is saved beside the first copy, never over it, and counts from the day it was collected (`scripts/forecasters/store.py`).

```sh
uv run python -m scripts.ingestion.collectors.world_bank   # dry run: lists files, sizes and figures, saves nothing
uv run python -m scripts.ingestion world_bank
```

Each run reads the World Bank's commodity markets page, which links the newest edition's PDF, and the spreadsheet beside it (same address, ending in `.xlsx`). The addresses of the four editions from April 2025 to October 2026 are in the collector, and each is read only while the archive lacks it. So a correction is found for the newest edition alone.

The source fails, and the saved figures stay, when the page links no such file, several for one edition or one older than an edition held, or when a spreadsheet is over 1 MB (10 MB unpacked), has a title over its first columns, lacks a row, its unit, its release day or a figure for a year it names, has other headings, gives a price outside the range in `scripts/forecasters/registry.py`, or lacks a year that edition gave before or adds one. An edition whose years moved on is accepted. When May or November is over without the April or October edition, the run notes it, and the nightly email says so once.

The nightly run collects this source. Its first collection was made by hand on 2026-12-29: 20 figures from four editions. A night without a new edition makes two requests, for the page and the newest spreadsheet, and saves nothing. To leave it out again, add `world_bank` to `PAUSED_SOURCES` in [run.py](../scripts/daily/run.py).

### Take back the forecaster figures table

Version 9 adds `forecaster_figures`, which holds what several forecasters expected Brent and US gas to cost ([the published file](forecast-files.md#the-compare-forecasters-file-forecastersjson)). To take an archive back from version 9 to 8, for a release that only knows version 8, run the following with the newer code and nothing else using the archive. It drops the table and changes nothing else, and prints how many figures were lost. They can be collected again for free, except a figure its publisher has since corrected: its first copy exists only here. Back the archive up first.

```sh
uv run python -c "import sqlite3; from scripts.ingestion.storage import revert_forecaster_figures as revert; revert(sqlite3.connect('data/eia.sqlite3'))"
```

It refuses an archive at any version but 9.

## Collect the ECB survey's expected oil price

Each quarter the ECB's Survey of Professional Forecasters asks what the oil price will average in coming calendar years. The `ecb_spf` collector reads, from the ECB's data service, the average (`AVG`) and the number of forecasters who gave a figure (`NUM`) for each year of each round from 2025 on, for the [Compare forecasters file](forecast-files.md#the-compare-forecasters-file-forecastersjson). Only averages and counts are asked for; a reply that holds any other row, such as one forecaster's answer, is refused. The data's labels say only "oil price"; the ECB's description of the dataset defines it as "the price of a barrel of Brent crude oil in US dollars", so it is shown as Brent. The survey gives no figure for a round's own year, and one it gave would be left out: part of that year would already be known.

The figures go to the archive's `forecaster_figures` table, each with its round, publication day, the round's page, its series key and the reply's digest, and with how many forecasters gave it. The reply is not saved, and nothing is indexed or searched. A changed figure is saved beside the first copy, never over it, and counts from the day it was collected (`scripts/forecasters/store.py`).

```sh
uv run python -m scripts.ingestion.collectors.ecb_spf   # dry run: lists both replies, sizes and figures, saves nothing
uv run python -m scripts.ingestion ecb_spf
```

The data service gives no publication day, so each run also reads the ECB's list of survey releases: a round's day is the one listed with the link to its own page. A round the data service has and the list does not yet waits, unsaved, and the run notes it. A round is due once its quarter's second month is over (the first quarter's at the end of February, the second's at the end of May, and so on; since 2018 every round has come out in its quarter's first two months, the latest on 6 February and 5 May), and a due round from 2025 on that is in neither reply, or in the list but not the data, is noted by name; the run still saves what it has. The request asks for every year a round covers from the start, so a round never gains a year later. A changed number of forecasters with the same average is not saved: the count stays the one first collected with that average, since a second copy would show on the page as a corrected price that did not change. For the same reason a new average that rounds to the same cent as the one saved for that round and year (the ECB gives many decimals, as 72.4705693918975) keeps the saved value and is not saved; a change of a cent or more is saved as a corrected copy.

The source fails, and the saved figures stay, when a reply is over 1 MB, a figure is not in US dollars or its `UNIT_MULT` (the power of ten it is in, 0 in every row so far) is anything but 0 or missing, an average is not a plain decimal such as `79.7041080074225` (Python would also read `1_00`, `1e2` or ` 100` as a number), a figure is given twice, has an average without a count or the other way round, a count that is not a whole number above 0, or a price outside the range in `scripts/forecasters/registry.py`; when a round gives a year more than five after its own or lacks one of the next two; when the list dates a round outside its quarter or on two days; or when a round saved before is no longer in either reply, lacks a year it gave before or adds one.

The nightly run collects this source. Its first collection was made by hand on 2026-12-29: 24 averages from eight rounds. A night without a new round makes the same two requests and saves nothing. To leave it out again, add `ecb_spf` to `PAUSED_SOURCES` in [run.py](../scripts/daily/run.py).

## The Federal Reserve's projections

The `fed` collector saves each meeting's statement, minutes and projection page from the Fed's meeting calendar. One the archive does not hold is collected however late the calendar lists it. A page is saved only if it is the release its address stands for: a statement shows its release date, or speaks of the target range if it shows none, the projections have their tables, and the minutes name themselves. Another page in its place, such as a maintenance notice, fails the source for that night, after the night's other releases are saved, and is asked for again on the next run. A meeting that has ended without a statement on the calendar is noted in the run's email.

`scripts/economy/fed_projections.py` reads Table 1 of every projection page the archive holds into `yearly_forecasts`, under the source `fed`: nothing more is fetched for it. The nightly run has it as `fed_projections` ([below](#the-economy-pages-sources-at-night)). By hand, without `--save` it opens the archive read-only, lists what it would keep and saves nothing. Two rows are read: "Federal funds rate" (`FED_RATE_YEAR_END`), the projected appropriate rate at the end of each year, with the year as its target, and "PCE inflation" (`FED_PCE_Q4`), fourth quarter on fourth quarter, with `YYYY-Q4`. The edition is the meeting's month. For each year the median is kept, and the range as its lowest and highest; the central tendency and the longer run have no place in the table. Each value records the page's address, the saved copy's content hash and its place, as "Table 1, PCE inflation, Range, 2027". The rows under each ("December projection" and so on) are the meeting before, read from its own page. Tables 2 to 5 are the charts' data and are never read in its place.

Table 1's title must name the meeting's month, its headings must be the median, central tendency and range by year from the meeting's, and each median must lie within its range. A page that fails is reported with its reason, and none of its values is kept or guessed; the other meetings are saved, and a meeting already read from an earlier copy of its page keeps those figures. Over 1,000 figures in all, against 168 in December 2026, are refused and nothing is changed. The rows are written again from the newest copy of every page, and only when they differ from what is saved.

```sh
uv run python -m scripts.economy.fed_projections data/eia.sqlite3          # dry run: what would be kept, saves nothing
uv run python -m scripts.economy.fed_projections data/eia.sqlite3 --save   # write the rows
```

On 2026-12-21 the archive held seven pages, March 2025 to September 2026. A dry run read all seven (144 values), and every value matched the page by hand. The policy statements give the target range ("decided to maintain the target range for the federal funds rate at 3-1/2 to 3-3/4 percent"); the Interest rates page reads it from them when its file is written ([forecast-files.md](forecast-files.md#the-interest-rates-pages-file)).

## The Economy pages' sources at night

The nightly run collects `hmt_forecasts`, `fed_projections` and `bea`. Their first collection was made by hand on 2026-12-25 and checked against the publications: 2,225 Treasury figures, 168 projections and 94 monthly values of BEA's two indexes (47 months). To leave one out again, add its name to `PAUSED_SOURCES` in `scripts/daily/run.py`; `python -m scripts.daily --sources ...` then collects it only if it is named.

They bring figures for the Inflation and Interest rates pages: no passages, no embeddings, nothing paid. `fed_projections` asks no publisher: it reads the pages the `fed` collector saved, so it comes after it. Each stands alone. One that fails, or BEA without its key, is named with its reason in the run's record and email, the run ends as partial, the other sources go on, and the pages keep the figures saved before.

## Collect EIA articles

The EIA connector reads the Today in Energy feed and archive URLs from
`sources.json`. It saves each article's publication date, title, passages,
links, HTML tables and visual references in `data/eia.sqlite3`.

Collect all articles in an inclusive date range, or refresh the items currently in the RSS feed.

```sh
uv run python -m scripts.ingestion eia_news --since 2026-11-13 --until 2026-11-19
uv run python -m scripts.ingestion eia_news --recent
```

In the first ten days of January the new year's archive may still list nothing. A run then finds no article, as long as
last year's archive reads as before and the feed has no article of the new year either, and the resume point stays at
31 December, so that later runs look at every day since again. An empty archive at any other time fails the run, since it
means the page changed.

Rerun the same command after an interruption. Each article is committed independently.
A feed refresh does not move the resume point for date-window collection.
A change in extracted content creates a new snapshot with the retrieved HTML and UTC
retrieval time. Compare that time with the article's publication date when establishing
which version was available for a historical answer.

## Collect EIA's weekly reports

EIA's two weekly reports are two sources, so that one can be switched on without the other. Both are left out of the nightly run (`PAUSED_SOURCES` in `scripts/daily/run.py`).

- **`eia_gas_storage`**, the Weekly Natural Gas Storage Report, reads the real page. It waits only for its first collection to be approved.
- **`eia_petroleum`**, the Weekly Petroleum Status Report, does not, and must stay paused until its collector is repaired ([why](#the-petroleum-report-why-it-is-paused)).

Both date a report by the release date its page states, and save each week as a document of its own, named by the Friday it ended on. Every run reads the current report again, so one corrected before the next report comes out is saved as a new copy of the same document, which the news list shows as revised. A later correction, or one to the tables alone, is not seen. A page in a form the collector does not know, or a current page that stays the same for more than 14 days, stops that source with an error that quotes what it saw, and nothing in an unknown form is saved. What the two share is in [weekly_reports.py](../scripts/ingestion/weekly_reports.py).

### The gas storage report

`eia_gas_storage.py` reads one address, `ir.eia.gov/ngs/ngs.html`, and keeps the summary paragraph. The tables, spreadsheets and chart are left out. Any other longer paragraph, such as a note on a reclassification, is printed as left out. The original reply, tables included, is kept in the archive as for every source, but is not indexed.

- **Past weeks:** no archive of the report's text is known, so one starts with the first collection. A week in which the page could not be read is lost, and the run that saves the next report says so once, as an error.
- **Links:** the address shows a new report each week, so the link of an older citation leads to the latest one.
- **What it relies on:** the page states "week ending" and "Released" once each, as "December 18, 2026", and has one `<p>` that opens with "Working gas in storage was" and says "as of Friday," with the same date. EIA's page of 2026-12-24 has this form, and the tests use that page (`tests/fixtures/collectors/eia_gas_storage/`).

### The petroleum report: why it is paused

`eia_petroleum.py` was written without seeing EIA's pages, which refused this project's requests then (2026-12-20), and its tests use made-up pages. It expects each report's page to state its dates and to link one `pdf/highlights.pdf`, whose text opens with "U.S. crude oil refinery inputs averaged". The real pages, read on 2026-12-24, differ:

| Page | Found |
|---|---|
| The current report, `www.eia.gov/petroleum/supply/weekly/` | A script fills in the dates, so the reply has the labels without a date. It no longer links `highlights.pdf` |
| `highlights.pdf` | An old copy, of the week that ended on 11 September 2026, with another opening |
| The archive's listing, `archive/` | As expected: it links all editions since January 2025, the newest from the day before |
| A past edition, `archive/YYYY/YYYY_MM_DD/wpsr_YYYY_MM_DD.php` | It states its dates, but links no `highlights.pdf` |

So it stops at the first page, before anything is saved. In a nightly run it would fail every night. For the repair: both the current report and the past editions link a "Summary Text" (`ir.eia.gov/wpsr/summary.txt`, and `download/summary.txt` beside an edition). Nobody has read one yet. If its text is what the name says, the listing, an edition's dates and its summary would be enough, without the current page.

### Dry run

This asks for the current storage report, saves it into a new folder and only reads the corpus of the archive it compares with, which `--beside` names:

```sh
uv run python -m scripts.daily.dry_run eia_gas_storage --folder /tmp/gas-storage --beside data/eia.sqlite3
```

It lists each file with its size, the documents by date, their passages, tokens and embedding cost, the nightly growth limits, and what each publisher already holds. It keeps every page and file it received in `replies/`, numbered as listed, also when the collection then fails, and names an address that was refused. The command works for any other source that stores documents. Once the petroleum collector is repaired, run it for `eia_petroleum`, first with `--since` and a date three weeks back, then for the whole period since January 2025.

## Document metadata

The SQLite view `document_metadata` returns one row per saved snapshot. Future
connectors can use the same fields. `document_id` combines the source ID from
`sources.json` with the publisher's stable record ID, for example `eia_news:68484`.
Revisions share that ID and have distinct `snapshot_id` values.

| Fields | Meaning |
| --- | --- |
| `source_id`, `canonical_url`, `title` | Publisher collection, original URL and title |
| `document_type`, `publisher_document_type`, `language` | Common type such as `article`, the publisher's own type label and its declared language |
| `byline`, `authors`, `publisher_tags` | Original credit line and JSON arrays of credited names and original topic labels |
| `published_on`, `published_at`, `published_at_source` | Publication day and, when supplied, exact UTC timestamp and its source (`article` or `rss`) |
| `updated_at`, `retrieved_at`, `content_hash` | Publisher's exact update time if supplied, local UTC snapshot capture time, and SHA-256 of the extracted evidence payload |

Unknown scalar values are SQL `NULL`. Missing lists are `[]`. An RSS refresh
can supply a previously unknown publication time on an otherwise identical
snapshot. The original capture time and evidence hash are preserved.

The archive's tables and views are defined in [storage.py](../scripts/ingestion/storage.py), and
`PRAGMA user_version` records which of its migrations have been applied. To upgrade an older
database from its saved HTML and file registries, run
`uv run python -m scripts.ingestion --migrate-metadata`. Ingestion and indexing also upgrade
the database automatically. For a schema change, append a migration rather than editing one.
The following SQLite queries inspect metadata and filter by tag.

```sql
SELECT document_id, published_on, title, authors, publisher_tags
FROM document_metadata ORDER BY published_on DESC;

SELECT m.document_id, m.title
FROM document_metadata AS m, json_each(m.publisher_tags) AS tag
WHERE tag.value = 'natural gas';
```

## What was available on a past day

[availability.py](../scripts/ingestion/availability.py) says how sure the archive is that a document copy or a daily or weekly value was available on a past day (days are UTC):

| Level | Meaning |
| --- | --- |
| `confirmed` | The archive held this copy or value on that day. |
| `estimated` | It was collected later, but its publisher's date is that day or earlier and nothing shows a later edit. |
| `unknown` | It has no reliable date, or there are signs that it changed after that day. Never treat it as available. |

- `snapshot_availability(db, snapshot_id, day)` gives the level of one saved copy. A changed copy counts only from the day it was collected, whatever date it carries. So does a copy with an update or a correction notice dated after the day. Files collected from the same address are copies of one document.
- `document_at(db, document_id, day)` gives the newest copy available by then, with its level, and `observations_at(db, series_id, day)` each value as it was then. For a day before an ONS correction, that is the superseded edition the ONS keeps. If nothing shows that any copy or value was available, they return the first one as `unknown`. Without a day they return what is current.
- Only dates in the snapshot itself count. The dates the index works out for undated Ofgem files ([indexing](indexing.md)) are not used here, so those files are `unknown` before they were collected.
- EIA's data service gives no release date for a value, so a value is never `estimated`. Values saved before schema version 7 count from the moment of the upgrade, since the archive had not recorded when it collected them.

To take an archive back from version 7 to 6, for a release that only knows version 6, run the following with the newer code and nothing else using the archive. It drops the kept versions and leaves every current value in place. Back the archive up first. It refuses an archive at version 8, which must have [`yearly_forecasts` taken back](#take-back-the-yearly-forecasts-table) first.

```sh
uv run python -c "import sqlite3; from scripts.ingestion.storage import revert_observation_versions as revert; revert(sqlite3.connect('data/eia.sqlite3'))"
```

## Chart evidence

Each visual reference records its position in the article, original asset or embed URL,
publisher description, adjacent caption or source credit, and links in that caption
when available. A missing credit or description stays empty. The collector stores
references to graphics. Pixel data and linked datasets are outside this first pass.

For an exact number, cite a passage that states it or a published table cell with
its series, units and period. A link to a dataset provides a lead for retrieving
the appropriate edition. An image-only chart can be linked for visual inspection.
