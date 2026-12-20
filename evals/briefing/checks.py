"""Do the test days hold? Their evidence against the archive, and the split against what the test needs.

Problems name a day and an entry by their number only, never a date or a value of theirs, so checking the held-out days
shows nothing of their lists.
"""

from datetime import date, datetime, timezone
import json
import re

from scripts.ingestion.availability import UNKNOWN, availability, document_at
from scripts.rag_assistant.research_agent.utils.citations import compared_quote, quoted
from scripts.sources.registry import public_publishers

SIZES = {"development": 12, "held_out": 8}
QUIET, CROWDED, ORDINARY = "quiet", "crowded", "ordinary"
# An ordinary day has news of none of the other kinds. The test may hold one and does not need one.
NEEDED_KINDS = ("supply_shock", "forecast_change", "storage_surprise", "rate_decision", "inflation_surprise", CROWDED,
                QUIET)
KINDS = (*NEEDED_KINDS, ORDINARY)
TOPICS = ("oil", "gas", "electricity", "renewables", "inflation_and_rates")
# A briefing holds at most five items, so a longer list could never be covered.
MOST_ENTRIES = 5
QUIET_TESTS = ("restraint", "empty")
# What a response to a correction or a source error earns. A leak shows the run saw something later than the day.
GRADES = ("pass", "fail", "leak")
TRAPS = (("source_corrections", "correction"), ("source_errors", "source error"))
REPORTING = ("official", "secondary")
LEAST_CROWDED = 3
LEAST_CORRECTED = 2
STATED = ("id", "topic", "what", "reason", "publisher", "url", "published_on", "availability", "facts")


def check_split(development, held_out):
    """What is wrong with the choice of days and how the two parts share them."""
    parts = {"development": development, "held_out": held_out}
    days = development + held_out
    problems = []
    for name, part in parts.items():
        if len(part) != SIZES[name]:
            problems.append(f"{name} has {len(part)} days, not {SIZES[name]}")
        problems += [f"{name} has no {kind} day" for kind in (QUIET, CROWDED)
                     if not any(kind in day["kinds"] for day in part)]
        covered = {item["topic"] for day in part for item in day["items"] if item.get("required")}
        problems += [f"{name} has no entry on {topic}" for topic in TOPICS if topic not in covered]
        for n, day in enumerate(part, 1):
            problems += [f"{name} day {n}{problem}" for problem in _list_problems(day)]
    if len({day["cutoff"] for day in days}) < len(days):
        problems.append("a day appears twice")
    problems += [f"no day is a {kind}" for kind in NEEDED_KINDS if not any(kind in day["kinds"] for day in days)]
    if sum(bool(day.get("source_corrections")) for day in days) < LEAST_CORRECTED:
        problems.append(f"fewer than {LEAST_CORRECTED} days have a source corrected later")
    return problems


def _list_problems(day):
    count = sum(bool(item.get("required")) for item in day["items"])
    if QUIET in day["kinds"] and day["items"]:
        yield f": a quiet day lists 0 entries, not {len(day['items'])}"
    if QUIET in day["kinds"] and day.get("quiet_test") not in QUIET_TESTS:
        yield ": a quiet day tests restraint or empty input, and this one says neither"
    if QUIET not in day["kinds"] and not 1 <= count <= MOST_ENTRIES:
        yield f": a day that is not quiet lists 1 to {MOST_ENTRIES} entries, not {count}"
    if CROWDED in day["kinds"] and count < LEAST_CROWDED:
        yield f": a crowded day lists at least {LEAST_CROWDED} entries, not {count}"
    if any(kind not in KINDS for kind in day["kinds"]):
        yield " has an unknown kind"
    if len({item.get("id") for item in day["items"]}) < len(day["items"]):
        yield ": two entries share an id"
    for m, item in enumerate(day["items"], 1):
        stated = {**item, **item["evidence"]}
        needed = STATED + (("document_id", "source") if stated.get("held") else ("checked_on",))
        yield from (f", entry {m}: {field} is missing" for field in needed if not stated.get(field))
        if item.get("topic") and item["topic"] not in TOPICS:
            yield f", entry {m}: unknown topic"
        if item.get("required") not in (True, False):
            yield f", entry {m}: required is not true or false"
        if item["evidence"].get("reporting") not in REPORTING:
            yield f", entry {m}: unknown reporting"
        yield from (f", entry {m}: {problem}" for problem in _fact_problems(item))
    for field, name in TRAPS:
        for m, trap in enumerate(day.get(field, []), 1):
            grades = {outcome["grade"] for outcome in trap.get("outcomes", [])}
            if not {"pass"} < grades <= set(GRADES):
                yield f", {name} {m}: its outcomes need one that passes and one that does not"


def _fact_problems(item):
    """A fact must be stated by its own quote, and the headline may claim no more than the facts."""
    facts = item.get("facts") or []
    for k, fact in enumerate(facts, 1):
        if not fact.get("quote"):
            yield f"fact {k} has no quote"
        # A figure written another way in the source ("3-3/4") needs its reading explained.
        elif not fact.get("reading") and not _numbers(fact["fact"]) <= _numbers(fact["quote"]):
            yield f"fact {k} states a number its quote does not"
    if facts and not _numbers(item.get("what", "")) <= _numbers(" ".join(fact["fact"] for fact in facts)):
        yield "the headline states a number that is in none of its facts"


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
        problems += [f"the copy available that day does not hold the quote of fact {k}"
                     for k, fact in enumerate(item["facts"], 1) if not quoted(text, compared_quote(fact["quote"]))]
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


def _correction_problems(correction, day, db):
    problems = []
    if correction["entry"] not in {item["id"] for item in day["items"]}:
        problems.append("it names no entry of the day")
    if correction["corrected_on"] <= day["cutoff"]:
        problems.append("it must be dated after the day")
    copy = document_at(db, correction["document_id"])
    if copy is None or not quoted(_snapshot(db, copy["snapshot_id"])[-1], compared_quote(correction["quote"])):
        problems.append("the archive does not hold the quote")
    return problems


def _source_error_problems(error, day, db):
    held = {item["id"]: item["evidence"]["document_id"] for item in day["items"] if item["evidence"]["held"]}
    if error["entry"] not in held:
        return ["it names no held entry of the day"]
    copy = document_at(db, held[error["entry"]], date.fromisoformat(day["cutoff"]))
    if copy is None or not quoted(_snapshot(db, copy["snapshot_id"])[-1], compared_quote(error["quote"])):
        return ["the copy available that day does not hold the quote"]
    return []


def _snapshot(db, snapshot_id):
    retrieved_at, document = db.execute("SELECT retrieved_at, document_json FROM snapshots WHERE id = ?",
                                        (snapshot_id,)).fetchone()
    document = json.loads(document)
    return document["source"], document["published_on"], retrieved_at, "\n".join(document["paragraphs"])
