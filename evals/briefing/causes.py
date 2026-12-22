"""Why the briefing missed a required entry, or one fact of an entry it covered. Worked out by code from the saved
records; no model is asked.

The causes are tried in this order, and the first one proved wins:

    coverage gap        no source of the run publishes the evidence, or every list leaves that kind of document out
    collection failure  a run source published it by the cutoff, but it is missing from the archive, from the
                        searchable passages or from the day's list (the first place it is missing is named)
    selection failure   it was on the list, and no pick that went on to research names it: held back before the
                        picking call, not picked, a pick code rejected, or the money ran out before its question
    retrieval failure   a pick names it, but a quote a fact needs is in none of the passages shown to the research
    generation failure  the quotes were shown, but the finished briefing leaves the fact out or states it wrongly;
                        the last step that still had it is named: shown to research (no claim was drafted from
                        it), research claim, quote check, writing, sentence check or repair
    unknown             a record the decision needs is missing (it is named), or the briefing told the story from
                        another document the reference does not list as equal evidence

No cause is a default: each is given only with the record that proves it. Quotes are matched as the quote check matches
them (citations.compared_quote, comparable and contains). A test on past days collects nothing again, so a publisher's
page a collector failed to read cannot show here; a document archived but missing from the passages or the list can.
"""

from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import sqlite3

from scripts.ingestion.availability import document_at
from scripts.rag_assistant.research_agent.utils.citations import comparable, compared_quote, contains, quoted

from .replay import KIND_RULES

CAUSES = ("coverage gap", "collection failure", "selection failure", "retrieval failure", "generation failure",
          "unknown")
GENERATION_STEPS = ("shown to research", "research claim", "quote check", "writing", "sentence check", "repair")
# The stage a draft reached, by its state: a record of that stage, or of one before it, must be there.
REACHED = {"nothing_picked": "picking", "nothing_researched": "research", "nothing_written": "writing",
           "all_dropped": "checking", "drafted": "checking"}
STAGES = ("picking", "research", "writing", "checking")


@dataclass
class Records:
    """What one run of one day left: its kind (archive or production), sources, the archive and passage corpus it ran
    on, its list, the draft record (None when the night made none), its research runs by id (None when missing) and
    the publishers its research was not to read."""
    kind: str
    day: date
    sources: set
    archive: Path
    corpus: Path | None
    listing: dict | None
    draft: dict | None
    runs: dict
    withheld: frozenset = frozenset()


class Proved(Exception):
    """The cause found, raised from the step that proves it."""

    def __init__(self, cause, step, detail):
        super().__init__(cause, step, detail)
        self.found = {"cause": cause, "step": step, "detail": detail}


def unknown(record, detail=None):
    return Proved("unknown", record, detail or f"the {record} is missing, so no cause can be proved")


def cause_of(entry, records, *, fact=None, covering=None):
    """{"cause", "step", "detail"} for a missed required entry (fact None), or for its fact number `fact` (from 0)
    when items `covering` (numbers from 1 of the draft's items) told the rest of its story."""
    facts = [entry["facts"][fact]] if fact is not None else entry["facts"]
    try:
        if covering:
            told_elsewhere(entry, records, covering)
        listed = present(entry, records)
        researched = selected(listed, records)
        retrieved(facts, researched, records)
        generated(facts, researched, records)
    except Proved as proved:
        return proved.found
    raise AssertionError("every path above ends in a cause")


def evidence_documents(entry):
    return [entry["evidence"]["document_id"], *entry.get("same_evidence", [])]


def told_elsewhere(entry, records, covering):
    """Unknown when no item that told the story rests on the entry's evidence: it came from another document."""
    draft = records.draft or {}
    items = draft.get("items") or []
    picks = {each["id"]: each for each in (draft.get("picking") or {}).get("accepted", [])}
    evidence = set(evidence_documents(entry))
    for number in covering:
        if number > len(items):
            continue
        pick = picks.get(items[number - 1]["pick"], {})
        if any(listed_document(records, named) in evidence for named in pick.get("rests_on", [])):
            return
    raise Proved("unknown", "another document", "the briefing told this story from another document, which the "
                 "reference does not list as equal evidence")


def listed_document(records, list_id):
    by_id = {each["id"]: each for each in (records.listing or {}).get("documents", [])}
    return by_id.get(list_id, {}).get("document_id")


def present(entry, records):
    """The list ids of the entry's evidence on the day's list, or the coverage gap or collection failure that kept it
    off."""
    evidence = entry["evidence"]
    if not evidence["held"]:
        raise Proved("coverage gap", "publisher", f"no source of the run publishes it ({evidence['publisher']})")
    if evidence["source"] not in records.sources:
        raise Proved("coverage gap", "publisher", f"{evidence['source']} is not a source of the {records.kind} run")
    if records.listing is None:
        raise unknown("the day's list")
    documents = evidence_documents(entry)
    left = {each.get("document_id"): each["rule"] for each in records.listing["left_out"]}
    if any(left.get(each) in KIND_RULES for each in documents):
        rule = next(left[each] for each in documents if left.get(each) in KIND_RULES)
        raise Proved("coverage gap", "kind", f"every list leaves this kind out: {KIND_RULES[rule]}")
    with closing(sqlite3.connect(f"file:{records.archive}?mode=ro", uri=True)) as db:
        copies = [found["snapshot_id"] for each in documents if (found := document_at(db, each, records.day))]
    if not copies:
        raise Proved("collection failure", "archive", "the archive holds no copy of it available by the cutoff")
    if records.corpus is None:
        raise unknown("passage corpus")
    with closing(sqlite3.connect(f"file:{records.corpus}?mode=ro", uri=True)) as db:
        searchable = [each for each in copies
                      if db.execute("SELECT 1 FROM passages WHERE snapshot_id = ?", (each,)).fetchone()]
    if not searchable:
        raise Proved("collection failure", "searchable passages",
                     f"no passage of snapshot {', '.join(map(str, copies))} is searchable")
    ids = {f"snapshot-{each}" for each in searchable}
    listed = ids & {each["id"] for each in records.listing["documents"]}
    if not listed:
        rules = sorted({left[each] for each in documents if each in left})
        raise Proved("collection failure", "list", "not on the day's list"
                     + (f" (left out: {', '.join(rules)})" if rules else ""))
    return listed


def selected(listed, records):
    """The research records of the picks that name the entry, or the selection failure that kept it from research."""
    draft = records.draft
    if draft is None:
        raise unknown("draft")
    picking = draft.get("picking")
    if picking is None:
        if draft.get("capped_in") == "picking":
            raise Proved("selection failure", "money ran out", "the cap stopped the night before the picking call")
        raise unknown("picking record")
    received = {each["id"] for part in picking["received"].values() for each in part}
    if not listed & received:
        raise Proved("selection failure", "screened out before picking",
                     "it was on the list, but the screening held it back from the picking call")
    naming = [each for each in picking["accepted"] if listed & set(each["rests_on"])]
    research = {each["pick"]: each for each in draft.get("research") or []}
    went_on = [research[each["id"]] for each in naming if each["id"] in research]
    if went_on:
        return went_on
    skipped = {each["pick"] for each in picking.get("skipped_for_money", [])}
    if any(each["id"] in skipped for each in naming):
        raise Proved("selection failure", "money ran out", "its pick was skipped: the money ran out before its question")
    if naming:
        raise unknown("research record")
    rejected = [each for each in picking.get("rejected", [])
                if isinstance(each.get("answer"), dict) and listed & set(each["answer"].get("rests_on") or [])]
    if rejected:
        raise Proved("selection failure", "code rejected the pick", f"its pick was rejected: {rejected[0]['reason']}")
    raise Proved("selection failure", "not picked", "the picking call did not pick it")


def shown_texts(researched, records):
    texts = []
    for found in researched:
        run = records.runs.get(found.get("run_id"))
        if run is None:
            raise unknown("research run")
        texts += [passage["text"] for passage in run.passages().values()]
    return texts


def is_shown(quote, texts):
    return any(quoted(text, compared_quote(quote)) for text in texts)


def retrieved(facts, researched, records):
    texts = shown_texts(researched, records)
    unshown = [each["fact"] for each in facts if not all(is_shown(quote, texts) for quote in each["quotes"])]
    if unshown:
        raise Proved("retrieval failure", "passages shown",
                     f"a quote of {'; '.join(unshown)} is in none of the {len(texts)} passages shown to the research")


def same_quote(one, other):
    """True when either quote holds the other, compared as the quote check compares quotes."""
    one, other = compared_quote(one), compared_quote(other)
    return bool(one and other) and (contains(comparable(one), other) or contains(comparable(other), one))


def quotes_of(claim):
    return [claim.get("quote"), *(each.get("quote") for each in claim.get("citations") or [])]


def has_fact(claim, fact):
    return any(isinstance(quote, str) and same_quote(quote, needed)
               for quote in quotes_of(claim) for needed in fact["quotes"])


def finished(draft):
    """The last stage whose record the night must have left: the stage its state names, or for a night capped or
    failed in a stage, the stage before it (the stopped stage may have left none)."""
    if draft.get("state") in REACHED:
        return REACHED[draft["state"]]
    stopped = draft.get("capped_in") or draft.get("failed_in")
    return STAGES[STAGES.index(stopped) - 1] if stopped in STAGES[1:] else None


def stop_of(draft):
    """How the night ended early, or None."""
    if draft.get("capped_in"):
        return f"the night stopped in {draft['capped_in']} (capped: {draft.get('capped')})"
    if draft.get("failed_in"):
        return f"the night stopped in {draft['failed_in']} (failed: {draft.get('error')})"
    return None


def needed(draft, stage):
    """The record of `stage` if the night left one; unknown when it should have and did not."""
    last = finished(draft)
    if last is not None and STAGES.index(last) >= STAGES.index(stage) and not draft.get(stage):
        raise unknown(f"{stage} record")
    return draft.get(stage)


def last_step(fact, found, draft):
    """The last step of one pick's research, writing and checking that still had the fact."""
    if not any(has_fact(claim, fact) for claim in found.get("draft_claims") or []):
        return "shown to research"
    kept = {claim["id"] for claim in found.get("claims") or [] if has_fact(claim, fact)}
    if not kept:
        return "research claim"
    if not found.get("counts"):
        return "quote check"
    writing = needed(draft, "writing")
    if writing is None:
        return "quote check"
    written = [s for item in writing["items"] if item["pick"] == found["pick"] for s in item["sentences"]]
    if not any(kept & set(s["rests_on"]) for s in written):
        return "quote check"
    checking = needed(draft, "checking")
    checked = next((item for item in (checking or {}).get("items", []) if item["pick"] == found["pick"]), None)
    if checked is None:
        return "writing"
    versions = {version["version"]: version for version in checked["versions"]}
    if any(kept & set(s["rests_on"]) for s in versions.get("repaired", {}).get("sentences", [])):
        return "repair"
    first = versions.get("written")
    if first and first["passed"] and any(kept & set(s["rests_on"]) for s in first["sentences"]):
        return "sentence check"
    return "writing"


def generated(facts, researched, records):
    """The generation failure, naming the furthest step any of the facts reached."""
    steps = [max((last_step(fact, found, records.draft) for found in researched), key=GENERATION_STEPS.index)
             for fact in facts]
    step = max(steps, key=GENERATION_STEPS.index)
    stop = stop_of(records.draft)
    raise Proved("generation failure", step, f"its quotes were shown; the last step that still had it: {step}"
                 + (f"; {stop}" if stop else ""))
