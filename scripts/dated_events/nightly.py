"""The dated events' nightly work: the list of candidates, kept beside the archive for the dashboard and never in a
served bundle, and events.json, the approved events checked again against tonight's archive for the pages."""

from contextlib import closing
from datetime import UTC, datetime
import json
from pathlib import Path

from scripts.forecasts.file_format import dump
from scripts.ingestion.availability import changed_text_seen_on
from scripts.rag_assistant.research_agent.utils.citations import compared_quote, quoted_in
from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.refs import passage_ref
from scripts.retrieval.search import evidence_record

from .candidates import availability_on_date, edited_later, find_candidates, text_passages
from .events_file import FILE as EVENTS, events_file, problems_in_events
from .review import REVIEWED, read_reviewed, waiting

FILE_NAME = "dated-event-candidates.json"


def waiting_events(archive):
    """The events in the last list that Karim has not answered, and when it was made (None before the first one)."""
    path = Path(archive).with_name(FILE_NAME)
    if not path.is_file():
        return {"listed_at": None, "waiting": []}
    listed = json.loads(path.read_text(encoding="utf-8"))
    return {"listed_at": listed["listed_at"], "waiting": waiting(listed["candidates"], read_reviewed())}


def list_candidates(archive, corpus_file):
    """Find the events in tonight's corpus, replace the list in a single rename and return its counts."""
    with closing(open_corpus(archive)) as db, closing(open_corpus(corpus_file)) as corpus:
        found = find_candidates(db, corpus)
    path = Path(archive).with_name(FILE_NAME)
    partial = path.with_name(f".{FILE_NAME}.partial")
    try:
        partial.write_text(json.dumps({"listed_at": datetime.now(UTC).isoformat(timespec="seconds"), **found},
                                      ensure_ascii=False), encoding="utf-8")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
    return {"candidates": len(found["candidates"]), "waiting": len(waiting(found["candidates"], read_reviewed())),
            "unverified": found["unverified"]}


def write_events(archive, corpus_file, folder, reviewed=None):
    """Write events.json into `folder` from Karim's approved events, each checked again in tonight's archive, and
    return its counts with what was left out and why. `reviewed` is for tests: the nightly run always reads the
    committed reviewed.json, so no other event can reach a public file. Any file there before is removed first, so one
    that cannot be written leaves none."""
    path = Path(folder) / EVENTS
    path.unlink(missing_ok=True)
    approved = read_reviewed(reviewed or REVIEWED)["approved"]
    with closing(open_corpus(archive)) as db, closing(open_corpus(corpus_file)) as corpus:
        events, absent, dropped = checked_events(db, corpus, approved)
    data = events_file(events)
    if problems := problems_in_events(data):
        raise ValueError("The events file fails its check: " + "; ".join(problems[:5]))
    path.write_text(dump(data), encoding="utf-8")
    return {"published": len(events), "not_in_archive": len(absent), "left_out": len(dropped)}, dropped


def checked_events(archive, corpus, approved):
    """The approved events whose quote is still in a passage of their document, with that document's publication date
    and availability unchanged since Karim approved them, as the pages show them; the IDs of those whose document this
    archive does not hold (approved from another archive); and why each other one is left out.

    Each event keeps its label and level exactly as approved: nothing here writes either."""
    wanted = {}
    for event in approved:
        wanted.setdefault(_document_url(event["url"]), []).append(event)
    edited = edited_later(corpus)
    held, found = set(), {}
    for passage, published, _ in text_passages(corpus):
        source = {**evidence_record(passage), "id": passage.id}
        if (url := source["canonical_url"]) not in wanted:
            continue
        held.add(url)
        for event in wanted[url]:
            if event["id"] not in found and quoted_in(compared_quote(event["quote"]), source):
                found[event["id"]] = _as_found(archive, passage, published, edited)
    events, absent, dropped = [], [], []
    for event in approved:
        if _document_url(event["url"]) not in held:
            absent.append(event["id"])
        elif problem := _changed(event, found.get(event["id"])):
            dropped.append(f"{event['id']} ({event['label']}): {problem}")
        else:
            events.append(_shown(event, found[event["id"]]))
    return sorted(events, key=lambda event: (event["day"], event["id"])), absent, dropped


def _document_url(url):
    """An event's link without the page it points at in a report."""
    return url.partition("#")[0]


def _as_found(archive, passage, published, edited):
    day = published.isoformat()
    # A quote only in a changed copy counts from the day that copy was first seen, never from the document's date.
    seen = changed_text_seen_on(archive, passage.metadata["snapshot_id"])
    return {"passage_ref": passage_ref(passage.id), "published_on": day, "available_on": max(day, seen or day),
            "availability": availability_on_date(archive, passage, published, edited)}


def _changed(event, now):
    """Why an approved event may no longer be shown, or None."""
    if now is None:
        return "its quote is no longer in its document"
    for name, words in (("published_on", "publication date"), ("availability", "availability")):
        if now[name] != event[name]:
            return f"its document's {words} is now {now[name]}, approved as {event[name]}"
    return None


def _shown(event, now):
    keep = ("id", "day", "year_stated", "commodities", "label", "importance", "quote", "title", "publisher", "url")
    # No approved event names a reason yet: reviewed.json has no field for one, and none is ever read from a quote.
    return {**{name: event[name] for name in keep}, **now, "collected_on": event["collected_on"], "reasons": []}
