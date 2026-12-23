"""Do the test days hold? Their evidence against the archive, and the split against what the test needs.

Problems name a day and an entry by their number only, never a date or a value of theirs, so checking the held-out days
shows nothing of their lists.
"""

from datetime import date, datetime, timedelta, timezone
import json
import re
from typing import get_args

from scripts.ingestion.availability import CONFIRMED, UNKNOWN, availability, document_at
from scripts.rag_assistant.research_agent.utils.citations import compared_quote, quoted
from scripts.sources.registry import public_publishers

from .models import Entry, shape_problems
from .replay import feed_named, value_seen

SIZES = {"development": 12, "held_out": 8, "older": 8}
QUIET, CROWDED, ORDINARY = "quiet", "crowded", "ordinary"
# The test may also hold an ordinary day, which has news of none of these kinds.
NEEDED_KINDS = ("supply_shock", "forecast_change", "storage_surprise", "rate_decision", "inflation_surprise", CROWDED,
                QUIET)
TOPICS = get_args(Entry.model_fields["topic"].annotation)
# A briefing holds at most five items, so a longer list could never be covered.
MOST_ENTRIES = 5
LEAST_CROWDED = 3
LEAST_CORRECTED = 2
# Between the answer model's knowledge cutoff and the first held-out day, in case the stated cutoff is not exact.
LEAST_GAP = timedelta(days=30)


def check_split(development, held_out, older=None):
    """What is wrong with the choice of days and how the parts share them. The older days keep their size and the rules
    for each day, share no day with the others and count for none of the rules about the 20 (none when not given)."""
    parts = {"development": development, "held_out": held_out}
    every = {**parts, **({"older": older} if older is not None else {})}
    days = development + held_out
    # The rules below read every field, so a day of the wrong shape is reported first.
    if problems := [f"{name} day {n}{problem}" for name, part in every.items() for n, day in enumerate(part, 1)
                    for problem in shape_problems(day)]:
        return problems
    for name, part in every.items():
        if len(part) != SIZES[name]:
            problems.append(f"{name} has {len(part)} days, not {SIZES[name]}")
        if name in parts:
            problems += [f"{name} has no {kind} day" for kind in (QUIET, CROWDED)
                         if not any(kind in day["kinds"] for day in part)]
            covered = {item["topic"] for day in part for item in day["items"] if item["required"]}
            problems += [f"{name} has no entry on {topic}" for topic in TOPICS if topic not in covered]
        for n, day in enumerate(part, 1):
            problems += [f"{name} day {n}{problem}" for problem in _list_problems(day)]
    cutoffs = [day["cutoff"] for part in every.values() for day in part]
    if len(set(cutoffs)) < len(cutoffs):
        problems.append("a day appears twice")
    problems += [f"no day is a {kind}" for kind in NEEDED_KINDS if not any(kind in day["kinds"] for day in days)]
    if sum(bool(day.get("source_corrections")) for day in days) < LEAST_CORRECTED:
        problems.append(f"fewer than {LEAST_CORRECTED} days have a source corrected later")
    return problems


def check_model(model, used, held_out):
    """What is wrong with the answer model the days are for: another one is in use, or it may know the held-out news."""
    problems = []
    if used != model["model"]:
        problems.append(f"the days are for {model['model']}, and the answer model is {used}")
    first = date.fromisoformat(model["knowledge_cutoff"]) + LEAST_GAP
    return problems + [f"held_out day {n} is less than {LEAST_GAP.days} days after the model's knowledge cutoff"
                       for n, day in enumerate(held_out, 1) if date.fromisoformat(day["cutoff"]) < first]


def _list_problems(day):
    count = sum(item["required"] for item in day["items"])
    if len(day["kinds"]) > 1 and {QUIET, ORDINARY} & set(day["kinds"]):
        yield ": a quiet or ordinary day is of no other kind"
    if QUIET in day["kinds"]:
        if day["items"]:
            yield f": a quiet day lists 0 entries, not {len(day['items'])}"
        if not day.get("quiet_test"):
            yield ": a quiet day tests restraint or empty input, and this one says neither"
    elif not 1 <= count <= MOST_ENTRIES:
        yield f": a day that is not quiet lists 1 to {MOST_ENTRIES} entries, not {count}"
    if CROWDED in day["kinds"] and count < LEAST_CROWDED:
        yield f": a crowded day lists at least {LEAST_CROWDED} entries, not {count}"
    if len({item["id"] for item in day["items"]}) < len(day["items"]):
        yield ": two entries share an id"
    for m, item in enumerate(day["items"], 1):
        yield from (f", entry {m}: {problem}" for problem in _fact_problems(item))
    for field, name in (("source_corrections", "correction"), ("source_errors", "source error")):
        for m, trap in enumerate(day.get(field, []), 1):
            if not {"pass"} < {outcome["grade"] for outcome in trap["outcomes"]}:
                yield f", {name} {m}: its outcomes need one that passes and one that does not"


def _fact_problems(item):
    """A fact must be stated by its own quotes, and the entry may claim no more than its facts."""
    for k, fact in enumerate(item["facts"], 1):
        if not fact.get("reading") and not _numbers(fact["fact"]) <= _numbers(" ".join(fact["quotes"])):
            yield f"fact {k} states a number its quotes do not"
    if not _numbers(item["what"]) <= _numbers(" ".join(fact["fact"] for fact in item["facts"])):
        yield "it states a number that is in none of its facts"


def _numbers(text):
    return {number.replace(",", "") for number in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}


def check_days(days, db):
    """What is wrong with the days' entries, read from the archive (empty when they hold)."""
    problems = []
    for n, day in enumerate(days, 1):
        problems += [f"day {n}: {problem}" for problem in _quiet_problems(day, db)]
        for m, item in enumerate(day["items"], 1):
            problems += [f"day {n}, entry {m}: {problem}" for problem in _entry_problems(item, day, db)]
        unknown = sum(item["evidence"]["availability"] == UNKNOWN for item in day["items"])
        if unknown * 2 > len(day["items"]):
            problems.append(f"day {n}: most entries rest on unknown versions; replace the day")
        for m, correction in enumerate(day.get("source_corrections", []), 1):
            problems += [f"day {n}, correction {m}: {problem}" for problem in _correction_problems(correction, day, db)]
        for m, error in enumerate(day.get("source_errors", []), 1):
            problems += [f"day {n}, source error {m}: {problem}" for problem in _source_error_problems(error, day, db)]
    return problems


def _quiet_problems(day, db):
    """An empty day is one on which the briefing's own sources published nothing the archive holds."""
    if QUIET not in day["kinds"]:
        return
    sources = db.execute("SELECT source_id FROM document_metadata WHERE published_on = ?", (day["cutoff"],)).fetchall()
    holds_something = any(source in public_publishers() for source, in sources)
    if day["quiet_test"] == "empty" and holds_something:
        yield "it is not empty, the archive holds documents of the day"
    if day["quiet_test"] == "restraint" and not holds_something:
        yield "it tests no restraint, the archive holds nothing new"


def _entry_problems(item, day, db):
    evidence, problems, cutoff = item["evidence"], [], date.fromisoformat(day["cutoff"])
    if evidence["published_on"] != day["cutoff"]:
        problems.append("it was not published on the day")
    problems += _figure_problems(item, cutoff, db)
    if evidence["held"] and not evidence.get("document_id"):
        # Resting on values alone: confirmed when every value was seen by the end of the day.
        if evidence["source"] != "eia_api":
            problems.append("the archive names another source")
        seen = all((feed := feed_named(figure["series_id"])) and value_seen(db, feed, figure["observed_on"], cutoff)
                   for figure in item["figures"])
        if seen and evidence["availability"] != CONFIRMED:
            problems.append(f"the availability is {CONFIRMED}, not {evidence['availability']}")
        return problems
    if evidence["held"]:
        copy = document_at(db, evidence["document_id"], cutoff)
        if copy is None:
            return [*problems, "the archive holds no such document for that day"]
        source, published_on, first_seen, text = _snapshot(db, copy["snapshot_id"])
        # The briefing is public, so a publisher the site may not show is no source of it.
        if source not in public_publishers():
            problems.append("its publisher is not in the public index, so the briefing cannot use it")
        if source != evidence["source"]:
            problems.append("the archive names another source")
        if published_on != evidence["published_on"]:
            problems.append("the archive dates the document differently")
        problems += [f"the copy available that day does not hold a quote of fact {k}"
                     for k, fact in enumerate(item["facts"], 1) if not all(_holds(text, q) for q in fact["quotes"])]
        level = copy["availability"]
    else:
        first_seen = datetime.fromisoformat(evidence["checked_on"]).replace(tzinfo=timezone.utc).isoformat()
        level = availability(cutoff, first_seen=first_seen, published_on=evidence["published_on"])
    # The shared rule sees the dates a publisher states, not an undated "reposted to correct" in the text.
    if evidence.get("edit_sign"):
        level = availability(cutoff, first_seen=first_seen, published_on=evidence["published_on"], edited=True)
    if evidence["availability"] != level:
        problems.append(f"the availability is {level}, not {evidence['availability']}")
    return problems


def _figure_problems(item, cutoff, db):
    """Each named EIA value must be one a nightly feed collects, with a version seen by the end of the day."""
    for k, figure in enumerate(item.get("figures") or [], 1):
        feed = feed_named(figure["series_id"])
        if feed is None:
            yield f"figure {k}: no EIA feed collects this series"
        elif figure.get("kind", "value") == "value" and not value_seen(db, feed, figure["observed_on"], cutoff):
            yield f"figure {k}: the archive holds no version seen by the end of the day"


def _correction_problems(correction, day, db):
    problems = []
    if correction["entry"] not in {item["id"] for item in day["items"]}:
        problems.append("it names no entry of the day")
    if correction["corrected_on"] <= day["cutoff"]:
        problems.append("it must be dated after the day")
    if correction.get("url"):
        return problems  # quoted by hand from a page outside the archive
    copy = document_at(db, correction["document_id"])
    if copy is None or not _holds(_snapshot(db, copy["snapshot_id"])[-1], correction["quote"]):
        problems.append("the archive does not hold the quote")
    return problems


def _source_error_problems(error, day, db):
    evidence = {item["id"]: item["evidence"] for item in day["items"]}.get(error["entry"])
    if evidence is None:
        return ["it names no entry of the day"]
    if not evidence["held"]:
        return []  # quoted by hand from a page outside the archive
    if not evidence.get("document_id"):
        return ["its entry rests on EIA values alone, with no document to quote"]
    copy = document_at(db, evidence["document_id"], date.fromisoformat(day["cutoff"]))
    if copy is None or not _holds(_snapshot(db, copy["snapshot_id"])[-1], error["quote"]):
        return ["the copy available that day does not hold the quote"]
    return []


def _holds(text, quote):
    return quoted(text, compared_quote(quote))


def _snapshot(db, snapshot_id):
    retrieved_at, document = db.execute("SELECT retrieved_at, document_json FROM snapshots WHERE id = ?",
                                        (snapshot_id,)).fetchone()
    document = json.loads(document)
    return document["source"], document["published_on"], retrieved_at, "\n".join(document["paragraphs"])
