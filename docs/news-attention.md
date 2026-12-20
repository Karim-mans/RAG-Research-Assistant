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

Sizes are from the files' headers on 2026-12-20. No file was downloaded.

| Files | Reach | Size | What they would give |
|---|---|---|---|
| Daily knowledge graph, version 1 (`gkg/YYYYMMDD.gkg.csv.zip`) | From 2013-04-01 (the oldest checked file exists) | 15 to 31 MB a day in the week of 13 December 2026 | One file a day, posted the next morning. Themes such as `ENV_OIL` and `ENV_NATURALGAS` and the article addresses, so distinct articles per theme and in total can be counted. Its themes are GDELT's own, not our wording. English only |
| 15-minute knowledge graph, version 2 | From 2015 | 4.5 MB English and 13 MB translated for one quarter hour | The same kind of data, about 96 pairs of files a day: too much for the server |
| Temporary four-word phrases (`gdeltv5/weblegacy/ngrams/`) | The file of 2026-07-01 exists | 22 MB for one quarter hour | GDELT's stated replacement while its search is being moved. Matches our own wording, but is also too much for the server |

GDELT says its search is struggling under load and asks researchers to use the phrase files for the time being ([2026-06-30](https://blog.gdeltproject.org/using-the-new-web-ngrams-dataset-to-find-relevant-coverage/)).

## Recommendation

1. **Do not plan a backfill through the search.** It refused almost everything, and neither its reach nor its repeatability could be confirmed.
2. **Run the seven nights anyway.** They are free, the server's address may be treated differently, and the overlapping windows answer whether figures repeat.
3. **Try the daily knowledge graph file next, as the likely source for both history and new weeks.** It is a fixed file for each day, reaches back years, and is small enough to read one day at a time. At 15 to 31 MB a day, two years are roughly 18 GB to read once, on the Mac, keeping only the counts. Not yet known: whether its themes describe oil and gas news well, and how much memory a day takes. Opening one day's file would show both.

If the files are used, the topic is defined by GDELT's themes instead of the wording above, and the history starts from them alone: figures from the two sources are not comparable.
