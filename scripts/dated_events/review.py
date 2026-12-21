"""Karim's answers about the dated events: reviewed.json beside this file, read by whatever shows an event.

`approved` holds each accepted event whole: the quote and the document it was accepted for, with the short label and
the importance level Karim gave it. Only these may be shown, and no code makes up a label or a level. `declined` holds
enough of each refused one to keep it from being listed again. Both are changed by the command
(`python -m scripts.dated_events`) and committed, so every answer has a history.
"""

from datetime import date
import json
from pathlib import Path

from scripts.forecasts.series import SERIES
from scripts.ingestion.availability import CONFIRMED, ESTIMATED, UNKNOWN

FORMAT = "dated-events/1"
REVIEWED = Path(__file__).with_name("reviewed.json")
# How much an event matters, by Karim's judgement alone: never from how prices moved after it or a forecast's error.
IMPORTANCE_LEVELS = ("major", "significant", "context")
_TEXT = ("id", "label", "quote", "passage_ref", "source_id", "publisher", "title", "url")
_DAYS = ("day", "published_on", "collected_on")
_FIELDS = {*_TEXT, *_DAYS, "year_stated", "commodities", "availability", "importance"}


def read_reviewed(path=REVIEWED):
    """The answers so far. Raises ValueError on an approved event that is not whole, since it would be shown."""
    reviewed = json.loads(Path(path).read_text(encoding="utf-8"))
    if reviewed.get("format") != FORMAT:
        raise ValueError(f"{path} is not in the format {FORMAT}")
    for event in reviewed["approved"]:
        if problem := _problem(event):
            raise ValueError(f"Approved event {event.get('id')}: {problem}")
    return reviewed


def waiting(candidates, reviewed):
    """The candidates Karim has not answered."""
    answered = {event["id"] for event in (*reviewed["approved"], *reviewed["declined"])}
    return [event for event in candidates if event["id"] not in answered]


def approve(path, event, *, label, importance):
    """Keep a yes with the label and level Karim gave. One that is not whole is refused before the file is touched."""
    event = {**event, "label": label, "importance": importance}
    if problem := _problem(event):
        raise ValueError(f"Event {event['id']} not approved: {problem}")
    _answer(path, event, "approved", event)


def decline(path, event):
    _answer(path, event, "declined", {key: event[key] for key in ("id", "day", "quote")})


def _answer(path, event, answer, kept):
    """Record one answer, replacing an earlier one about the same event."""
    reviewed = read_reviewed(path)
    for name in ("approved", "declined"):
        reviewed[name] = [other for other in reviewed[name] if other["id"] != event["id"]]
    reviewed[answer] = sorted([*reviewed[answer], kept], key=lambda other: (other["day"], other["id"]))
    Path(path).write_text(json.dumps(reviewed, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def _problem(event):
    if set(event) != _FIELDS:
        return f"its fields are not {', '.join(sorted(_FIELDS))}"
    if empty := [name for name in _TEXT if not isinstance(event[name], str) or not event[name].strip()]:
        return f"no {empty[0]}"
    for name in _DAYS:
        try:
            date.fromisoformat(event[name])
        except (TypeError, ValueError):
            return f"{name} is not a day (YYYY-MM-DD)"
    if not event["commodities"] or not set(event["commodities"]) <= {series.code for series in SERIES}:
        return "commodities are not tracked series"
    if event["availability"] not in (CONFIRMED, ESTIMATED, UNKNOWN):
        return "its availability is not a known level"
    if event["importance"] not in IMPORTANCE_LEVELS:
        return f"its importance is not {', '.join(IMPORTANCE_LEVELS)}"
    return None
