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

`eventsAt` in `web/src/datedEvents.ts` is the rule for what a page shows as of a past day: only events whose copy was available by then (`available_on`, below), never one of unknown availability, unless the visitor looks back, where the rest are marked as not known then. That mark covers both a document published later and one of unknown availability, which `availability` tells apart. The selector (all by default, or major only) only narrows that.

## Answers

`scripts/dated_events/reviewed.json` (format `dated-events/1`) is committed, so each answer has a history. `approved` holds each accepted event whole, with the `label` and `importance` Karim gave it; `declined` holds the ID, day and quote of each refused one, so it is not listed again. Read it with `review.read_reviewed()`, which refuses an approved event that is not whole. A sentence EIA rewrites is a new event and waits again.

The nightly run lists the candidates in `dated-event-candidates.json` beside the archive, which is in no bundle and no public file. The dashboard shows those without an answer. An answer takes effect there once the changed `reviewed.json` is deployed, and the command can only take an event whose document is in the archive it reads, so one from a newer document waits until the Mac's archive has it.

## The published file

The nightly run's events step also writes `events.json` into the bundle's forecast files (`write_events` in `nightly.py`), and publishing hands it out with them. Format `dated-events-file/1`, checked by `events_file.py`:

`{"format", "events": [...], "withheld"}`. Each event holds `id`, `day`, `year_stated`, `commodities`, `label`, `importance`, `quote`, `title`, `publisher`, `url`, `passage_ref` (tonight's archive), `published_on`, `available_on`, `collected_on`, `availability` and `reasons`. `withheld` is null, or `["EIA"]` while EIA's text may not be quoted; `quote` and `title` are then null and `reasons` empty.

- **Only approved events.** The step reads the committed `reviewed.json` and nothing else, and publishing keeps only events that match an approved one exactly (day, series, label, level, quote, title, link, publication date and availability). An event made up for a test (`tests/fixtures/dated_events/`) cannot reach a public file; `tests/test_dated_events.py` checks it. The run writes no label and no level, and an answers file with an approved event that lacks either publishes nothing.
- **Checked each night.** Every approved event is looked for again in tonight's archive: its quote with the quote check answers use, in a passage of its document (found by its link), and its document's publication date and availability against what Karim approved. One that fails is left out and named in the step's error, so the run ends as partial and he is emailed; the others are published. An event whose document the archive does not hold at all, approved from another archive, is left out and counted (`not_in_archive`) without an alarm.
- **When a copy counts.** `available_on` is the document's date for its first text. A quote found only in a changed copy counts from the day that copy was first seen, whatever date it carries (`changed_text_seen_on` in `scripts/ingestion/availability.py`), so the file never gives an earlier day than the archive can support. Such a copy is unknown on the document's date anyway, so it appears only when looking back.
- **Reasons.** `reasons` lists sentences of an edition's report that name the event as a reason for that edition's change in a series: `{series, edition, quote, url, published_on}`. `reviewed.json` has no field for one and Karim has approved none, so the nightly file always has it empty; none is ever read from a quote. The page and the check are built and tested on made-up ones.
- **Size.** At most 256 KB, 64 KB gzipped: about a kilobyte an event.

## In the replay

The replay (`/replay`) narrows the events of its series with `eventsAt` at the step's release day before any part of the page is given them, so the chart, the list and the counts cannot tell of a later one. Its address holds the view (`view=normal` or `view=looking-back`) and the selector's choice (`events=major`; the default, every event, is left out), so a shared link shows the same events. The page names one level only, major: an event that disrupted or changed oil or gas supply on a large scale, or that started, widened or ended a conflict that threatened it. A major event says so in words and has a diamond for a marker; every other event, `significant` or `context` in the file, is shown without a level and with a circle (hollow when not known at the step). In the list, each event opens on what happened, EIA's sentence, its document and its availability in words. Looking back adds the later ones, each marked with the day it was published, and says when few events were approved for the series. An event is linked to a step's change only by one of its `reasons`, shown with that sentence; the page says that timing alone is not a cause. An event before the first step's release, or after the chart's end, has no place on the axis and is in the list only. A chosen event leaves with the rest when the visitor goes back to a step before it was known.

A marker opens a card on the chart (`EventCard.tsx`): the event's name and day, one or two plain sentences on what happened and, where one is free to use, a photograph with its credit. Pointing shows it; a press keeps it open with a link to each document, until it is closed or the replay is moved on. The sentences, their documents besides EIA's and the photographs are in `web/src/replay/eventNotes.ts`, by the event's ID, written by hand and approved by Karim like the label:

- They tell only what was public when EIA's document reported the event, so every other document is dated no later than EIA's (`EventCard.test.tsx` checks it), and they never say that an event moved a price. The card gives no forecast from before or after the event.
- An official document (OPEC, a government, the International Energy Agency) or the company's own comes before a news report.
- A photograph needs no licence, is stored with the site, and its caption says what it really shows where that is not the event. An event without a fitting one has none. The files are in `web/src/replay/photos/`, cropped to 720 by 405 and otherwise unchanged; all come from US government agencies (NASA, the White House, the Energy Department and the armed forces). The Department of Defense asks for the line on endorsement under the event list.
- While EIA's text may not be quoted, the sentences and the photograph are left out with the quote. An event approved without a note shows EIA's sentence on its card.
