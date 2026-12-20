# Dated events

A dated event is something that happened on a stated day, taken from EIA's own sentence and kept with that quote and link (`GLOSSARY.md`). `scripts/dated_events` finds them; only those Karim accepts may be shown.

```bash
uv run python -m scripts.dated_events --out list.md                     # what waits for an answer, as a readable list
uv run python -m scripts.dated_events --approve ID --label "Short name" --importance major
uv run python -m scripts.dated_events --decline ID ID
```

The command reads the archive and its public corpus (`--archive`, default `data/eia.sqlite3`) without changing either, and calls no model.

## How an event is found

`finder.py` reads the text of Short-Term Energy Outlook reports and Today in Energy articles, never workbooks, PDF tables or notices. A sentence counts when it names a day, an oil or gas word and an event word (announced, sanctions, strike, closure, first cargo...). Each event word takes the day nearest it. Days that only mark a level, a week, a range, a price or a publication are left out, as are days after the document's date and events before 2025. A day without a year is read from the document's date as the latest such day up to 120 days after it (one still to come is then left out), or from a month the sentence named before it when that is long past; `year_stated` is then false. The lists lean towards finding too much, because every sentence waits for an answer. A sentence that names neither oil nor gas is missed, even when its neighbours do.

Oil words make an event one for Brent (`BREPUUS`) and gas words one for US gas (`NGHHUUS`); it can be both.

## What a candidate holds

`id`, `day`, `year_stated`, `commodities`, `quote`, `passage_ref`, `source_id`, `publisher`, `title`, `url`, `published_on`, `collected_on`, `availability`. The quote is checked against its passage with the check answers use, and left out if it is not there. The ID comes from the day, the quote and the document's address, so it is the same in any archive; the passage ref is that of the archive that was read.

`availability` is the level of that copy on the document's own date (`scripts/ingestion/availability.py`): confirmed, estimated or unknown. A document EIA says it reposted or updated later, in the article or in a notice beside the outlook, is unknown on that date, and so is one whose notice gives no day. It stays the level of that date: an event unknown then is kept out of the normal view at every later day too, which is stricter than working the level out again for each day.

## Label and importance

Each approved event has a short `label` and an `importance`: `major`, `significant` or `context`. Karim gives both by hand. A model may suggest a label, but only his approval puts it in the file, and the nightly run writes neither. The level is his judgement of the event, never read from later prices or forecast errors. EIA's sentence stays in `quote`, unchanged. An approved event without both is refused when the file is read. Importance, availability and evidence that the event caused a change are three separate things; none is read from another.

`eventsAt` in `web/src/datedEvents.ts` is the rule for what a page shows as of a past day: only events whose document was published by then, never one of unknown availability, unless the visitor looks back, where the rest are marked as not known then. That mark covers both a document published later and one of unknown availability, which `availability` tells apart. The selector (major, major and significant by default, or all) only narrows that.

## Answers

`scripts/dated_events/reviewed.json` (format `dated-events/1`) is committed, so each answer has a history. `approved` holds each accepted event whole, with the `label` and `importance` Karim gave it; `declined` holds the ID, day and quote of each refused one, so it is not listed again. Read it with `review.read_reviewed()`, which refuses an approved event that is not whole. A sentence EIA rewrites is a new event and waits again.

The nightly run lists the candidates in `dated-event-candidates.json` beside the archive, which is in no bundle and no public file. The dashboard shows those without an answer. An answer takes effect there once the changed `reviewed.json` is deployed, and the command can only take an event whose document is in the archive it reads, so one from a newer document waits until the Mac's archive has it.
