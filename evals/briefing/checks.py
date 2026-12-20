"""Do the test days hold? Their evidence against the archive, and the split against what the test needs.

Problems name a day and an entry by their number only, so checking the held-out days shows nothing of their lists.
"""

from datetime import date, datetime, timezone
import json

from scripts.ingestion.availability import UNKNOWN, availability, document_at
from scripts.rag_assistant.research_agent.utils.citations import compared_quote, quoted
from scripts.sources.registry import public_publishers

SIZES = {"development": 12, "held_out": 8}
QUIET = "quiet"
KINDS = ("supply_shock", "forecast_change", "storage_surprise", "rate_decision", "inflation_surprise", "crowded", QUIET)
TOPICS = ("oil", "gas", "electricity", "renewables", "inflation_and_rates")
# A briefing holds at most five items, so a longer list could never be covered.
MOST_ENTRIES = 5


def check_split(development, held_out):
    """What is wrong with the choice of days and how the two parts share them."""
    parts = {"development": development, "held_out": held_out}
    days = development + held_out
    problems = []
    for name, part in parts.items():
        if len(part) != SIZES[name]:
            problems.append(f"{name} has {len(part)} days, not {SIZES[name]}")
        if not any(QUIET in day["kinds"] for day in part):
            problems.append(f"{name} has no quiet day")
        covered = {item["topic"] for day in part for item in day["items"]}
        problems += [f"{name} has no entry on {topic}" for topic in TOPICS if topic not in covered]
        for n, day in enumerate(part, 1):
            problems += [f"{name} day {n}{problem}" for problem in _list_problems(day)]
    if len({day["cutoff"] for day in days}) < len(days):
        problems.append("a day appears twice")
    problems += [f"no day is a {kind}" for kind in KINDS if not any(kind in day["kinds"] for day in days)]
    corrected = sum(bool(day.get("corrections")) for day in days)
    if corrected < 2:
        problems.append(f"{corrected} day{'' if corrected == 1 else 's'} {'has' if corrected == 1 else 'have'} "
                        "a source corrected later, not at least 2")
    return problems


def _list_problems(day):
    count = len(day["items"])
    if QUIET in day["kinds"] and count:
        yield f": a quiet day lists 0 entries, not {count}"
    if QUIET not in day["kinds"] and not 1 <= count <= MOST_ENTRIES:
        yield f": a day that is not quiet lists 1 to {MOST_ENTRIES} entries, not {count}"
    for m, item in enumerate(day["items"], 1):
        stated = {**item, **item["evidence"]}
        yield from (f", entry {m}: {field} is missing"
                    for field in ("id", "topic", "what", "reason", "publisher", "url", "published_on")
                    if not stated.get(field))


def check_days(days, db):
    """What is wrong with the days' entries, read from the archive (empty when they hold)."""
    problems = []
    for n, day in enumerate(days, 1):
        for m, item in enumerate(day["items"], 1):
            problems += [f"day {n}, entry {m}: {problem}" for problem in _entry_problems(item["evidence"], day, db)]
        unknown = sum(item["evidence"]["availability"] == UNKNOWN for item in day["items"])
        if unknown * 2 > len(day["items"]):
            problems.append(f"day {n}: most entries rest on unknown versions; replace the day")
        for m, correction in enumerate(day.get("corrections", []), 1):
            problems += [f"day {n}, correction {m}: {problem}" for problem in _correction_problems(correction, day, db)]
    return problems


def _entry_problems(evidence, day, db):
    problems, cutoff = [], date.fromisoformat(day["cutoff"])
    if evidence["published_on"] != day["cutoff"]:
        problems.append(f"published on {evidence['published_on']}, not on the day")
    if evidence["held"]:
        copy = document_at(db, evidence["document_id"], cutoff)
        if copy is None:
            return [*problems, "the archive holds no such document for that day"]
        source, published_on, first_seen, text = _snapshot(db, copy["snapshot_id"])
        # The briefing is public, so a publisher the site may not show is no source of it.
        if source not in public_publishers():
            problems.append("its publisher is not in the public index, so the briefing cannot use it")
        if published_on != evidence["published_on"]:
            problems.append(f"the archive dates the document {published_on}")
        if not quoted(text, compared_quote(evidence["quote"])):
            problems.append("the copy available that day does not hold the quote")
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


def _snapshot(db, snapshot_id):
    retrieved_at, document = db.execute("SELECT retrieved_at, document_json FROM snapshots WHERE id = ?",
                                        (snapshot_id,)).fetchone()
    document = json.loads(document)
    return document["source"], document["published_on"], retrieved_at, "\n".join(document["paragraphs"])
