"""Karim's answers about the dated events: reviewed.json beside this file, read by whatever shows an event.

`approved` holds each accepted event whole, with the quote and the document it was accepted for, and the short label and
importance level Karim gave it; only these may be shown. Nothing here makes up a label or a level: null in either means
he has not given it yet, and the event is not ready to be shown. `declined` holds enough of each refused one to keep it from being listed again. Both are changed by the
command (`python -m scripts.dated_events --approve ID --decline ID`) and committed, so every answer has a history.
"""

from datetime import date
import json
from pathlib import Path

from scripts.forecasts.series import SERIES
from scripts.ingestion.availability import CONFIRMED, ESTIMATED, UNKNOWN

FORMAT = "dated-events/1"
REVIEWED = Path(__file__).with_name("reviewed.json")
# How much an event matters, by Karim's judgement alone: never from how prices moved after it or a forecast's error.
LEVELS = ("major", "significant", "context")
_TEXT = ("id", "quote", "passage_ref", "source_id", "publisher", "title", "url")
_DAYS = ("day", "published_on", "collected_on")
_FIELDS = {*_TEXT, *_DAYS, "year_stated", "commodities", "availability", "label", "importance"}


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
    _answer(path, event, "approved", {**event, "label": label, "importance": importance})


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
    if event["label"] is not None and not (isinstance(event["label"], str) and event["label"].strip()):
        return "its label is blank"
    if event["importance"] not in (None, *LEVELS):
        return f"its importance is not {', '.join(LEVELS)}"
    return None
