# News attention: the GDELT trial

[The GDELT Project](https://www.gdeltproject.org/) monitors online news worldwide. News attention is the share of its monitored articles that mention a topic. A trial of its free search (`python -m scripts.news_attention`, [docs/aws.md](aws.md#news-attention-trial)) was refused almost every time, so the meter uses GDELT's daily files instead (decided by Karim on 2026-12-21). The search trial was switched off after its first night.

Use is free with a citation and a link to the project ([terms](https://www.gdeltproject.org/about.html)). Only counts are requested, never article titles.

## What a night asks

One request for oil, covering the 14 days before the night, with matching and monitored articles per day. If the answer is not usable, it is asked again after 20 minutes, at most twice. Every request is recorded with its time, duration, status, outcome and full reply.

| Outcome | Meaning |
|---|---|
| usable | Figures for all seven days of the last complete week, Monday to Sunday in UTC, which is what the meter would need |
| partial | An answer, but a day of that week is absent. The day is named, and never read as a day without news |
| empty | An answer without figures |
| refused | Too many requests (HTTP 429) |
| failed | No connection, another HTTP status, or an unreadable answer |

The trial passes if at least six of seven nights end usable. Because consecutive windows overlap by 13 days, the report also says whether a past day's figures change when asked again.

Topic wording:

- Oil: `("crude oil" OR "oil price" OR "oil prices")`
- Gas: `("natural gas" OR "gas price" OR "gas prices")`, tried by hand only

## Tried by hand, 2026-12-20

Fifteen requests from the Mac between 12:41 and 13:24 UTC, all but the first two at least three minutes apart. GDELT asks for at most one every five seconds. Fourteen were refused and one was answered.

| Question | Requests | Result |
|---|---|---|
| Oil, 5 to 19 December | 2 | One refusal, then an answer with 13 of 15 days: the 11th and the 18th are absent |
| Gas, the same days | 4 | All refused, so its wording is not yet checked |
| How far back: oil from 1 August | 4 | All refused |
| Whether figures repeat: oil, 5 to 19 December again | 4 | All refused |
| How far back: gas from 1 August | 1 | Refused |

The oil answer reads sensibly: between 0.3% and 0.8% of the monitored articles each day. Two things weaken it. By the trial's rule it would count as partial, because neither week in it is complete. And it counts only 1,545 to 8,983 monitored articles a day, few for a project that monitors the world's news, so the search may be answering from a part of it.

How far back the search reaches is therefore not measured. GDELT's own page contradicts itself: the last three months, and back to 1 January 2017 ([announcement](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/)). Someone else's test got shares, but not counts, from 2017 and was also refused most of the time ([report](https://github.com/cyanheads/gdelt-mcp-server/issues/16)).

## The downloadable files

GDELT also publishes its data as files. Measured on 2026-12-20 from the files' headers, GDELT's list of sizes, and files read on the Mac and then deleted.

| Files | Size | Fit |
|---|---|---|
| Daily knowledge graph, version 1 (`gkg/YYYYMMDD.gkg.csv.zip`) | One file a day, 15 to 31 MB in the week of 13 December 2026 | The only one small enough for the server |
| 15-minute knowledge graph, version 2, English and translated | 17.5 MB for one quarter hour, so about 1.7 GB a day | Too much |
| Temporary four-word phrases (`gdeltv5/weblegacy/ngrams/`) | 22 MB for one quarter hour, so about 2 GB a day | Matches our own wording, but too much. GDELT's stated replacement while its search is being moved ([2026-06-30](https://blog.gdeltproject.org/using-the-new-web-ngrams-dataset-to-find-relevant-coverage/)) |

The daily file appears the next morning at about 07:00 UTC and covers English only. Each row groups articles by the people, places and themes in them, with every article's address, so distinct articles can be counted for a theme and in total.

**What it would take.** Each file is read as a stream, keeping only a few counts per day.

| | New weeks | Two years of history (20 December 2024 to 19 December 2026) |
|---|---|---|
| Download | 7 files, about 180 MB a week | 712 files, 21.6 GB, the largest 44 MB |
| Download time on the Mac's connection | under a minute | about an hour (5.4 s for a 31 MB file) |
| Processing on the Mac, with stories grouped | under a minute | about an hour and a half (3 to 13 s a file on a busy Mac) |
| Memory | 53 MB | 53 MB, because days are read one at a time |
| Disk kept | the counts, a few kilobytes | the counts, well under 1 MB. At most one file on disk at a time |

The server was not measured. Its processor is slower, but a week should still take minutes, not hours.

**Gaps.** 18 days in a row, 14 June to 1 July 2025, have no file, so the weeks that touch them would be missing. Files go back to April 2013 (4,989 of them, 171 GB).

**Do the figures make sense?** On 16 December the file held 89,107 distinct articles. The search counted 8,983 monitored articles for the same day in all languages, so it appears to answer from a small part of the news.

| Theme | Articles on 16 December | Share | A dozen addresses looked at |
|---|---|---|---|
| `ECON_OILPRICE` | 1,027 | 1.15% | Mostly market news that mentions the oil price |
| `ENV_OIL` | 2,521 | 2.83% | Too loose: includes skin care and a cold case |
| `ENV_NATURALGAS` | 633 | 0.71% | Mostly energy and trade, with the same story on many sites |
| `ECON_NATGASPRICE` | 57 | 0.06% | On topic, but few articles a day |
| `ECON_GASOLINEPRICE` | 550 | 0.62% | Petrol, not natural gas |

Only addresses were read, not articles, and only for one day. The search's oil share that day was 0.68%. The two sources count different things, so their figures must never be mixed in one history.

### Two weeks compared, 6 to 19 December 2026

Fourteen files (362 MB) were counted on the Mac one at a time and each was deleted before the next. Only counts per day were kept. Articles are distinct addresses. A story is a group of articles whose addresses carry the same headline words, or which GDELT itself put in one row. In the large groups checked for one day, 95% or more of the articles were alike.

| Category | Weekday share of articles | Weekday share of stories | Weekend against weekday | Repeats |
|---|---|---|---|---|
| Oil price (`ECON_OILPRICE`) | 1.21% (0.89 to 1.54) | 1.14% (0.93 to 1.41) | 0.59 of articles, 0.67 of stories | 40% |
| Oil, broad (`ENV_OIL`) | 3.07% (2.49 to 3.83) | 3.17% (2.78 to 3.78) | 0.86, 0.88 | 35% |
| Natural gas (`ENV_NATURALGAS`) | 0.72% (0.47 to 1.22) | 0.74% (0.59 to 0.85) | 0.66, 0.74 | 35% |
| Liquefied gas (`WB_1751_LIQUEFIED_NATURAL_GAS`) | 0.17% (0.11 to 0.24) | 0.18% (0.12 to 0.24) | 0.79, 0.79 | 34% |
| Natural gas price (`ECON_NATGASPRICE`) | 0.06% (0.04 to 0.15) | 0.07% (0.04 to 0.10) | 0.35, 0.52 | 34% |

Repeats are the articles beyond the first of each story. Across all news they are 38%.

- **Syndication can invent a gas spike.** On 10 December gas jumped to 1.22% of articles. Nearly half of those (504 of 1,060) were one story about a household gas explosion, carried by 504 outlets. Counted as stories, the same day was an ordinary 0.67%. Across weekdays, counting stories cuts the day-to-day variation of gas from 29% to 11%. Oil hardly changes, from 15% to 13%.
- **Weekends are lower for both, beyond the smaller volume** (about 44,000 articles a day against 83,000). Whole weeks from Monday to Sunday always hold the same mix, so they can be compared. Single days cannot.
- **Week to week:** stories about the oil price were 0.99% of the week of 7 December and 1.19% of the six days from 14 December. Gas went from 0.67% to 0.77%. Two weeks cannot say how large a normal change is.
- **The categories are loose.** Only 31% of oil price addresses and 48% of natural gas addresses contain a word about oil, gas or energy. That is a lower bound, since a headline need not name the topic, but many are stock market reports that mention the oil price in passing. The explosion story shows that the gas category is not only about the energy market.
- **The two categories are distinct enough:** 12% of oil price articles are also in a gas category.
- **The search tells a different story.** On the 12 days both cover, its oil share and the files' oil price share do not move together (correlation 0.03). The search counted only 1,545 to 8,983 articles a day, so its daily share is probably mostly noise.

### Checks of 21 December 2026

Run on the Mac on files already allowed (6 to 19 December), keeping only counts. Nothing ran on the server.

**Why the files count ten times more than the search.** The search's own total of monitored articles was 3.2% to 10.1% of the files' English articles on the same day. It also covers every language, so it should be the larger of the two. Its totals do not even follow the weekly rhythm of the files (correlation 0.56). It most likely answers from a small part of GDELT's collection that changes from day to day, consistent with GDELT's note that its search is struggling. This cannot be confirmed without more requests, and the search's daily share is not a usable measure.

**Shares, not counts.** On all 14 days, the number of oil price stories varied by 39% from day to day (coefficient of variation). As a share of all stories it varied by 22%, because the share removes the swing between weekdays (about 53,000 stories a day) and weekends (about 28,000). For gas the figures are 36% and 17%. A busy news week therefore does not look like more interest in energy. Between Monday-to-Sunday weeks the swing is smaller, but a week with more news in general would still inflate a raw count.

**Do the labels pick relevant articles?** One address per story was drawn at random, and its headline words were judged by hand. These are relevant (about the energy market, supply or prices), passing (a wider market or economy report that touches it) or unrelated. Addresses without headline words were set aside.

| Label | Judged | Relevant | Passing | Unrelated | Set aside |
|---|---|---|---|---|---|
| Oil price (`ECON_OILPRICE`), 9 and 16 December | 42 | 16 (38%) | 17 (40%) | 9 (21%) | 8 |
| Natural gas (`ENV_NATURALGAS`), 9 and 16 December | 43 | 10 (23%) | 15 (35%) | 18 (42%) | 7 |
| Natural gas with an oil and gas market theme, 9 December | 23 | 14 (61%) | 3 (13%) | 6 (26%) | 7 |
| Oil price with `ENV_OIL`, 9 December | 26 | 3 (12%) | 18 (69%) | 5 (19%) | 4 |

The plain gas label is too loose: it caught a water outage at a "gas and water department", a war update and a scandal. Requiring one of GDELT's oil and gas market themes as well (`WB_539`, `WB_548`, `WB_549`, `WB_1751`, `WB_1768`, `WB_544`, `WB_2273`, `WB_551`, `ECON_NATGASPRICE` or `FUELPRICES`) keeps 56% of the gas stories and lifts the relevant share to about 60%. For oil, the price label mostly measures market reports that mention oil. Narrowing it with `ENV_OIL` did not help. One person judged headline words only, on small samples, so the shares are rough.

**Repeated stories.** 35% to 40% of the articles in each label repeat a story already counted (see the explosion above). Stories, grouped by headline words and GDELT's rows, are the steadier unit.

**Missing and suspect days.** In the 104 weeks to 13 December 2026, the only missing files are 14 June to 1 July 2025, so 4 weeks cannot be measured. No file was below 40% of the usual size for its weekday. Since 2013 there are two other short gaps, in January and March 2014. Proposed rule: a week counts only with all seven files, each read to its end and with at least 40% of the articles usual for its weekday. Otherwise the week is saved as missing with its reason, never as zero. Each week's share and percentile use only complete weeks, and the history notes how many were missing.

**The server.** On the Mac a file took 3 to 13 seconds to count and peaked at 53 MB of memory, with at most one file (up to 44 MB) on disk. A week is 7 files and about 180 MB of download. The server is a t4g.small with 2 GB of memory, most of it taken by the site. On 21 December at 20:15 UTC, three files (9, 13 and 16 December) were downloaded and counted on the server one after another, in a container of their own limited to 192 MB. All three succeeded. Each took 1.6 to 3.4 s to download and 0.7 to 1.4 s to count. The peak was 33 MB, and the counts matched the Mac's exactly. That count did not group stories, which took about twice the memory on the Mac. Before the test the server had only 163 MB of memory available beside the site, so the weekly step should run in a small container of its own, as this one did, and away from the nightly run.

## Decision (Karim, 2026-12-21)

The daily files are the source. The search trial is off. Version 1 counts each story once, gives the week's attention as a percentage of all unique stories, shows missing weeks as unavailable, and checks historical spikes against known energy events. It says plainly that it measures news that mentions oil prices or natural gas, and that the gas measure is only about 60% relevant. Machine-learning classification is a separate investigation after launch. Nothing collects news attention permanently until Karim says yes.

## The weekly history

GDELT's daily knowledge graph files, version 1, are the source (`scripts/news_attention`). Only two kinds of address are ever requested: a day's file (`https://data.gdeltproject.org/gkg/YYYYMMDD.gkg.csv.zip`) and GDELT's list of files (`.../gkg/filesizes`), with a generic user agent. One file at a time is downloaded to a temporary file on the data disk, read as a stream without unzipping it into memory, checked to its end (the compressed data must end where it should, and match its checksum when the zip gives one before the data, as GDELT's do) and deleted at once. Only counts are kept, never an address or a title. Counting the largest file of the checks, 31 MB for 9 December 2026, peaked at 49 MB of memory on the Mac, and a backfill of the 14 files of 6 to 19 December at 60 MB for the whole process.

**Method `stories-v1`**, saved with every value. Changing the tags or the story rule needs a new version name, which starts a new history beside the old one, so values made two ways are never mixed.

- A **story** is a group of articles that GDELT put in one row, rows that share an article, and articles whose addresses carry the same headline words (the last part of the address with at least five alphabetic words, leaving out long numbers and IDs). Syndicated copies therefore count once. A story is about a topic if any of its rows carries the topic's tags. Stories are grouped within one day's file, so a story carried on two days counts on each. (The checks of 21 December did not join rows that share an article. On the files of 6 to 19 December, joining them removed 0 to 2 stories a day and changed no oil or gas count.)
- **Oil** stories carry `ECON_OILPRICE`.
- **Gas** stories carry `ENV_NATURALGAS` together with at least one oil and gas market theme: `WB_539_OIL_AND_GAS_POLICY_STRATEGY_AND_INSTITUTIONS`, `WB_548_PPP_IN_OIL_AND_GAS`, `WB_549_OIL_AND_GAS_SYSTEMS`, `WB_1751_LIQUEFIED_NATURAL_GAS`, `WB_1768_OIL_AND_GAS_PIPELINE`, `WB_544_MID_AND_DOWNSTREAM_OIL_AND_GAS`, `WB_2273_UPSTREAM_OIL_AND_GAS`, `WB_551_GAS_TRANSPORTATION_STORAGE_AND_DISTRIBUTION`, `ECON_NATGASPRICE` or `FUELPRICES`.
- Each day keeps all unique stories, oil stories and gas stories, with articles and rows as diagnostics, and whether its file was read to its end.

**Weeks** run Monday to Sunday in UTC. Attention is the week's topic stories over all its unique stories, each added up over the seven days before dividing, x 100. A week needs all seven files read to their end, each holding at least 40% of the stories usual for its weekday (the median of the same weekday on the last 8 days saved before it, however far back; the first weeks, with none, are accepted, and are judged again once earlier weeks are backfilled). Otherwise it is missing, with its reason, and never zero. 14 June to 1 July 2025 has no files, so the weeks that touch it are missing.

**Price movement** is |last price of the week / last price of the week before - 1| x 100, from EIA's daily Brent (oil) and Henry Hub (gas) prices in the archive, which is opened read-only. The direction is kept in words. Both weeks need at least three daily prices and a news figure: a movement is never measured across a missing week, so the week after one is missing too. A zero or negative last price leaves it missing. A week counts only with both figures. A week that counted keeps the figures it was made with: if EIA revises a price it used, the week is worked out again and saved as a new version marked revised, after the earlier one. EIA's daily prices arrive about weekly, so a price that comes in late, or a day read since, only updates the week's latest version.

**Storage.** One private file beside the bundles, `news-attention.json` (format `news-attention/1`), written in one step. Nothing is added to the archive.

**Collection.** The nightly run's `news_attention` step, off unless switched on ([docs/aws.md](aws.md#weekly-news-history)), reads at most 10 files a night: the last complete week whose files are out (a day's file appears the next morning, after the 03:30 run), then days of the three weeks before that are still unread. Nothing it meets stops the run. Past weeks come from the backfill on the Mac, which marks the weeks it fills as backfilled:

```bash
python -m scripts.news_attention backfill --from 2024-12-16 --to 2026-12-13            # free dry run: files, size, gaps, time
python -m scripts.news_attention backfill --from 2024-12-16 --to 2026-12-13 --download --max-gb 22 --file PATH
```

Downloading needs `--max-gb`, and stops before the file that would pass it. Without `--db` (the archive, read-only) the weeks have no price movement; the Mac's archive has no daily prices, so the nightly step works the movements out once the file is on the server (copied to `/data/index/news-attention.json`, owned by the container's user, with Karim's yes). It resumes, skipping days already read. Two years are 710 files and 21.6 GB, read once; the dry run estimates about 7.5 hours (14 files took 5 and 7.5 minutes on 21 December). It downloads only with Karim's yes.

**Spike check.** `python -m scripts.news_attention spikes --file PATH` lists the largest weeks per topic, by attention and by number of topic stories, each with the known energy events near it (Karim's approved dated events, from EIA's outlooks and articles, in the week or the three days before), and the known events not near any top week. It covers only the weeks in the file. The spike check is done by hand before the meter is shown.

**Limits.** It measures news that mentions oil prices or natural gas, not news about them. The oil label mostly catches market reports that mention the oil price; the gas measure was about 60% relevant on a small hand sample of headline words. English news only. Grouping by headline words misses copies whose addresses carry other words, and joins unrelated articles only when their addresses share five or more words. Better classification (machine learning) is a separate investigation after launch.

Nothing collects news attention permanently yet: the nightly step is off until Karim says yes.

## The meter on the Oil and Gas pages

`scripts/news_attention/meter.py` turns the history into the meter, and `web/src/topic/NewsMeter.tsx` shows it after the charts of the Oil and Gas pages.

- **Which week.** Each topic's latest complete week (one with both figures). Weeks still waiting for EIA's prices are skipped, so it is usually the week before last, and the page names its dates.
- **Marks.** Attention and movement are each placed among the earlier complete weeks of the same topic: at least 12, at most the latest 104, never the week itself, the same weeks for both. Percentile = (weeks lower + half the weeks equal) / weeks x 100, compared after rounding to four decimals and rounded half up to a whole number. That whole number is low below 33.3, high above 66.7, normal between (so 33 is low, 34 normal, 66 normal, 67 high). A fall and a rise of the same size score the same; the direction is shown in words.
- **Waiting.** A topic with fewer than 13 complete weeks says how many it has. Oil and gas are independent.
- **Sentence.** Fixed words for each pair of levels, ending with "news did not necessarily cause the move".
- **What the page also says.** The real price change with its dates, how many weeks were compared, how many of the last 12 are unavailable (never shown as no news; counted back from the week before last, whose files and prices should be in, or from the week shown if that is newer, so weeks lost to an outage after the week shown are counted too), the method, that it counts news that mentions oil prices or natural gas, that the gas measure is only about 60% relevant, and GDELT's credit with a link.

**The public file.** `news-attention.json` in the public folder, beside the publications, served at `/api/news-attention.json` (format `news-meter/1`). It holds per topic only what the page shows: the week's dates, both marks and levels, the price change, the weeks compared, the missing weeks, the sentence, the method note and the prices' credit, plus when the nightly step last looked for files (`checked_at`; the page says Late after 36 hours). No story count, address or title. It is written by the nightly `news_attention` step after reading the files, and by every publish (`scripts/deploy/publish.py`), so switching a series rewrites it. A topic whose daily prices may not be shown (BREPUUS or NGHHUUS, or RBRTE or RNGWHHD, switched off or not permitted) is left out, and the page then shows no meter for it. The file is always there, so a page that asks for it is never refused: with no history, or one that cannot be read, it holds no topic, and a topic that cannot be scored is left out while the other stays. Either problem is a notice of the night, never a failed step. Taking the publications down leaves it with no topic. Only the Oil and Gas pages ask for it. **The setting.** The file holds no topic while news attention is off (`site.sh news-on`/`news-off`, the same setting as the nightly reading). That setting is a parameter only the nightly container is given, so it is also kept beside the bundles in `news-meter-on.json`, as `headlines-on.json` and `series-off.json` are: `news-on`/`news-off` write it at once through `python -m scripts.deploy news-meter on|off`, each nightly run writes it from the parameter, and every publish (nightly, a series switch, a rollback, a start of the site) reads it. No file, or one that cannot be read, means off.

The meter appears on the site only once the history is on the server, so the spike check comes first.
