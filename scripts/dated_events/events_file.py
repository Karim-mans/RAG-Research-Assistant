"""The format of events.json, the approved dated events the pages show, and its check (docs/dated-events.md).

Kept apart from the nightly check that writes the file (nightly.py), which loads the quote check: publishing reads only
this. Importance, availability and evidence of a cause are three separate fields, and none is read from another.
"""

from scripts.forecasts.file_format import DATE, PERIOD, URL, Nullable, flag, one_of, own_passage_ref, \
    shape_problems, size_problems, text
from scripts.forecasts.series import SERIES
from scripts.ingestion.availability import CONFIRMED, ESTIMATED, UNKNOWN

from .review import IMPORTANCE_LEVELS

FILE = "events.json"
FORMAT = "dated-events-file/1"
# About a kilobyte an event: room for a few hundred.
BUDGET = {"bytes": 256_000, "gzipped": 64_000}

SERIES_CODE = one_of(*(series.code for series in SERIES))
# A sentence of an edition's report that names the event as a reason for that edition's change in a series.
REASON = {"series": SERIES_CODE, "edition": PERIOD, "quote": text, "url": URL, "published_on": DATE}
EVENT = {
    "id": text, "day": DATE, "year_stated": flag, "commodities": [SERIES_CODE], "label": text,
    "importance": one_of(*IMPORTANCE_LEVELS),
    # Null when EIA's text may not be quoted at present (scripts/deploy/permitted.py): a title can state a figure too.
    "quote": Nullable(text), "title": Nullable(text),
    "publisher": text, "url": URL, "passage_ref": own_passage_ref,
    "published_on": DATE, "available_on": DATE, "collected_on": DATE,
    "availability": one_of(CONFIRMED, ESTIMATED, UNKNOWN),
    "reasons": [REASON],
}
SHAPE = {"format": text, "events": [EVENT], "withheld": Nullable([text])}


def events_file(events, withheld=None):
    return {"format": FORMAT, "events": events, "withheld": withheld}


def problems_in_events(data):
    """Everything wrong with an events file; none if good."""
    found = shape_problems(data, SHAPE)
    if found:
        return found
    if data["format"] != FORMAT:
        found.append(f"format: {data['format']!r}, expected {FORMAT!r}")
    ids = [event["id"] for event in data["events"]]
    if len(ids) != len(set(ids)):
        found.append("events: an ID is given twice")
    for n, event in enumerate(data["events"]):
        where = f"events[{n}]"
        if not event["commodities"]:
            found.append(f"{where}: names no series")
        # Nothing is shown before the day its copy counts from, which is never before its document's date.
        if not event["day"] <= event["published_on"] <= event["available_on"]:
            found.append(f"{where}: its day, publication date and first available day are out of order")
        if event["quote"] is None and event["reasons"]:
            found.append(f"{where}: a reason without the event's own sentence")
        for reason in event["reasons"]:
            if reason["series"] not in event["commodities"]:
                found.append(f"{where}: a reason for a series it does not name")
    return found + size_problems(FILE, data, BUDGET)

