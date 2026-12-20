# News attention: the GDELT trial

[The GDELT Project](https://www.gdeltproject.org/) monitors online news worldwide. News attention is the share of its monitored articles that mention a topic. Before anything is built on it, a seven-night trial checks whether its free search answers reliably (`python -m scripts.news_attention`; on the server, [docs/aws.md](aws.md#news-attention-trial)).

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

GDELT also publishes its data as files. Measured on 2026-12-20 from the files' headers, GDELT's list of sizes and one day (16 December) read in full on the Mac and then deleted.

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
| Processing on the Mac | about 25 s | about 40 minutes (3.5 s for a 31 MB file, 103 MB unpacked) |
| Memory | 23 MB | 23 MB, because days are read one at a time |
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

## Recommendation

1. **Run the seven nights.** They are free, the server's address may be treated differently, and the overlapping windows show whether past figures repeat.
2. **Do not plan a backfill through the search.** It refused almost everything, and its reach could not be confirmed.
3. **If the trial fails, use the daily files for both history and new weeks**, with `ECON_OILPRICE` for oil and `ENV_NATURALGAS` for gas as the starting choice. Even if it passes, the files may be the better source: they hold about ten times the articles, are fixed files rather than answers that may be refused, and give two years at once instead of a history that starts now.
4. **Before choosing**, check about two weeks of files (about 350 MB) for how steady the shares are from day to day and between weekdays and weekends, and whether stories repeated across sites distort gas.

Nothing collects news attention permanently yet.
