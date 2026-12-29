"""Why the briefing missed a required entry, or one fact it did not cover (missing or stated wrongly). Worked out by
code from the saved records; no model is asked. A wrong fact's cause follows the reference's own wording, so for a
source error (the briefing repeated a source that was wrong) it names the step where the true fact never reached the
run, usually because no passage shown held it.

The causes are tried in this order, and the first one proved wins; a provider failure is tried at each stage before
that stage's own cause (before selection for a night stopped in picking or a question whose research the provider
failed, before generation and unchecked for a night stopped before writing or a check the provider failed):

    coverage gap        no source of the run publishes the evidence, or every list leaves that kind of document out
    collection failure  a run source published it by the cutoff, but it is missing from the archive, from the
                        searchable passages or from the day's list (the first place it is missing is named)
    selection failure   it was on the list, and no pick that went on to research names it: held back before the
                        picking call, not picked, a pick code rejected, or the money ran out before its question or
                        during it. Or picks name its document, but none asked about its topic (not asked for): one
                        document can hold several stories, and nothing shown to the research told this one
    retrieval failure   a pick names it, but the fact was not shown to the research: none of the passages holds its
                        quote, and none tells it in other words (below)
    generation failure  it was shown, but the finished briefing leaves the fact out or states it wrongly;
                        the last step that still had it is named: shown to research (no claim was drafted from
                        it), research claim, quote check, writing, sentence check or repair. A sentence that a check
                        left out was last in what the check read: writing for the first check, repair for the one
                        after it. One the finished item kept got past its check: sentence check, or repair if it was
                        repaired
    unchecked           it was written into an item, and the night dropped that item without checking it, so it is
                        not the writer's doing: money ran out (checking's share of the cap), answer unreadable (the
                        checking model's answer could not be read), call failed (a check or repair call failed, for a
                        reason other than the provider's: see provider failure), or
                        cause not known (the record says unchecked but not why in a way the scorer reads); the
                        detail names the pick and the record's own words. Never published, so never judged wrong
    provider failure    the provider lost it, not the briefing: a timeout, outage or failed call (PROVIDER_ERRORS)
                        stopped the night in the stage that had it (picking; research or writing, for a story whose
                        claims or handed-in value were waiting for the writer), failed its question's research, or
                        failed its item's check or repair. The step names the stage. Left out of recall and the
                        facts (scoring.py), and reported apart
    unknown             a record the decision needs is missing (it is named), or the briefing told the story from
                        another document the reference does not list as equal evidence

No cause is a default: each is given only with the record that proves it. Quotes are matched as the quote check matches
them (citations.compared_quote, comparable and contains), and a claim's quote also by what it shares with the
reference's (`gives`). A test on past days collects nothing again, so a publisher's page a collector failed to read
cannot show here; a document archived but missing from the passages or the list can.

A fact is told in other words by a passage of the entry's own document that is on the entry's topic and gives every
figure, unit and date of the fact, as research's own check reads them (`tells`), and by a claim that gives those of all
the entry's facts, since one figure alone may be another story's. That check sees neither direction nor subject, so the
detail says when a fact was found by its figures alone, for a reader to look. A fact without a figure can be known only
by its quote, and its detail says so. When research's check left out the statement that told a fact, the detail says
what its sources did not give.

An entry may name EIA values as its evidence (`figures`), instead of or beside a document. Each named value has a path
of its own, tried in the same order:

    coverage gap        the EIA data API is not a source of the run (publisher), or the list never offers that value:
                        a move, an outlook change or a series no nightly feed collects (kind)
    collection failure  no version of the value was available by the cutoff (archive), or one was and the day's list
                        does not offer it (list, with the rule that left it out if any)
    selection failure   as for a document, by the figure's list id
    retrieval failure   a pick names it, but it was not handed in to that pick's research (figure handed in)
    generation failure  the last step that still had it: handed in (no draft claim cites it), research claim, quote
                        check, writing (no sentence rests on the figure or on a claim citing it), sentence check or
                        repair
    unchecked           as for a document: a sentence rested on it, and its item was dropped unchecked

A figure's path follows the value, not the fact's quotes: what was handed in is a checked figure, not a passage. A fact
of an entry naming a document and figures gets the cause of the path that got furthest (the order above, then the
order of the steps within a cause, a document's "shown to research" counting as a value's "handed in"; the
document's on a tie), and unknown when any path is unknown, since that path might have got further. An unchecked item
ranks between a generation failure at writing and one at the sentence check (see `progress`).

The checking record marks an item dropped unchecked with `unchecked: {"cause", "detail"}` on the item, or in its own
`unchecked` list of {"pick", "cause", "detail"}. Older records are read too: a `failed_call` on the item or in the
record's `failed_calls` is a failed call, and a reason starting "unchecked:" is a failed call or money when it says
so. A night capped or failed in checking that left no record of a written item lost it unchecked. An item a check ran
on and failed is not unchecked: its sentences were flagged, so its loss stays a generation failure.
"""

from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import sqlite3

import cohere.errors
import httpx
from langchain_core.exceptions import (ContextOverflowError, ModelAPIError, ModelConnectionError,
                                       ModelInvalidRequestError, ModelRateLimitError, ModelTimeoutError)
import langchain_openai  # noqa: F401  (defines the subclasses research's errors are saved under)
import openai

from scripts.briefing.screening import UnreadableAnswer
from scripts.ingestion.availability import document_at
from scripts.rag_assistant.research_agent.utils.citations import comparable, compared_quote, contains, quoted
from scripts.rag_assistant.research_agent.utils.wording import numbers_of, problems, support, written_out

from .replay import KIND_RULES, LIMITATIONS, UNBUILT_KINDS, feed_named, value_seen

CAUSES = ("coverage gap", "collection failure", "selection failure", "retrieval failure", "generation failure",
          "unchecked", "provider failure", "unknown")
GENERATION_STEPS = ("shown to research", "handed in", "research claim", "quote check", "writing", "sentence check",
                    "repair")
# Why an item was dropped without being checked, as the checking record names it, and the step the scorer reports.
UNCHECKED = {"money": "money ran out", "unreadable answer": "answer unreadable", "failed call": "call failed"}
# The last for a record that says the item went unchecked but not why in a way the scorer reads.
UNCHECKED_STEPS = (*UNCHECKED.values(), "cause not known")
# The steps of each cause, in the order a story gets through them: how far a path reached.
STEPS = {"coverage gap": ("publisher", "kind"),
         "collection failure": ("archive", "searchable passages", "list"),
         "selection failure": ("screened out before picking", "not picked", "code rejected the pick", "money ran out",
                               "not asked for"),
         "retrieval failure": ("passages shown", "figure handed in"),
         "generation failure": GENERATION_STEPS,
         "unchecked": UNCHECKED_STEPS,
         "provider failure": ("picking", "research", "writing", "checking")}
# The words that show a text is on an entry's topic. Wide on purpose: a pick counts as having asked about the story, and a
# text as telling it, unless it names nothing of the topic at all.
TOPICS = {topic: re.compile(rf"\b(?:{words})\b", re.I) for topic, words in {
    "oil": r"oil|crude|brent|wti|opec|petroleum|petrol|gasoline|diesel|fuels?|barrels?|b/d|refiner\w*|tankers?",
    "gas": r"gas|lng|henry hub|ttf|jkm|nbp|bcf|storage|heating",
    "electricity": r"electric\w*|power|grids?|nuclear|coal|energy|bills?|cap",
    "renewables": r"renewabl\w*|wind|offshore|solar|hydro\w*|batter\w*|energy|electric\w*|power",
    "inflation_and_rates": r"inflation|cpih?|prices?|index|rates?|monetary|interest|fed|reserve|bank|bonds?"}.items()}
# The provider's errors: timeouts, lost connections, overload and server errors. Never an answer the briefing could
# not use, a request it got wrong (too long, a bad key) or the cap's refusal.
PROVIDER_BASES = (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError, httpx.TimeoutException,
                  httpx.NetworkError, httpx.RemoteProtocolError, ModelTimeoutError, ModelConnectionError,
                  ModelRateLimitError, ModelAPIError, cohere.errors.GatewayTimeoutError,
                  cohere.errors.InternalServerError, cohere.errors.ServiceUnavailableError,
                  cohere.errors.TooManyRequestsError)
REQUEST_ERRORS = (openai.BadRequestError, ModelInvalidRequestError, ContextOverflowError)


def class_names(bases):
    """The names of these classes and of every subclass the installed clients define."""
    found, todo = set(), list(bases)
    while todo:
        each = todo.pop()
        found.add(each.__name__)
        todo += each.__subclasses__()
    return found


# A record keeps an error only as "TypeName: message", so the provider's are known by the names of the real classes
# and every subclass the clients define (langchain_openai's OpenAITimeoutError is openai's APITimeoutError, say). The
# search wraps a Cohere error as "Cohere reranking failed (HTTP 503)" (scripts/retrieval/search.py), so overload and
# server statuses are read from that too. A client upgrade can add names; it cannot drop these bases.
PROVIDER_ERRORS = re.compile(r"\b(" + "|".join(sorted(class_names(PROVIDER_BASES) - class_names(REQUEST_ERRORS)))
                             + r")\b|Cohere reranking failed \(HTTP (429|5\d\d)\)")
# The stage a draft reached, by its state: a record of that stage, or of one before it, must be there.
REACHED = {"nothing_picked": "picking", "nothing_researched": "research", "nothing_written": "writing",
           "all_dropped": "checking", "drafted": "checking"}
STAGES = ("picking", "research", "writing", "checking")


@dataclass
class Records:
    """What one run of one day left: its kind (archive or production), sources, the archive and passage corpus it ran
    on, its list, the draft record (None when the night made none) and its research runs by id (None when missing)."""
    kind: str
    day: date
    sources: set
    archive: Path
    corpus: Path | None
    listing: dict | None
    draft: dict | None
    runs: dict


class Proved(Exception):
    """The cause found, raised from the step that proves it."""

    def __init__(self, cause, step, detail):
        super().__init__(cause, step, detail)
        self.found = {"cause": cause, "step": step, "detail": detail}


def provider_error(text):
    """Whether a record's error text names one of the provider's errors."""
    return bool(PROVIDER_ERRORS.search(text or ""))


def provider_stop(draft):
    """The stage a provider error stopped the night in, or None."""
    draft = draft or {}
    return draft.get("failed_in") if provider_error(draft.get("error")) else None


def provider_failed(question):
    """Whether the provider failed a pick's research (its record's outcome and error)."""
    return question.get("outcome") == "failed" and provider_error(question.get("error"))


def unreadable_night(draft):
    """"<stage>: <error>" when the night failed because its model's own answers could not be read (cut off, not JSON),
    else None. In checking, when any item it lost was lost that way."""
    draft = draft or {}
    if draft.get("state") != "failed":
        return None
    unread = (any(each["step"] == UNCHECKED["unreadable answer"] for each in unchecked_items(draft))
              if draft["failed_in"] == "checking" else draft["error"].startswith(f"{UnreadableAnswer.__name__}: "))
    return f"{draft['failed_in']}: {draft['error']}" if unread else None


def provider_losses(draft):
    """What the provider lost in one night: the stage it stopped the night in (with the error), the questions whose
    research it failed and the items whose check or repair it failed, each with its error."""
    draft = draft or {}
    checks = [f"{each['pick']}: {each['detail']}" for each in unchecked_items(draft)
              if each["step"] == UNCHECKED["failed call"] and provider_error(each["detail"])]
    return {"night": f"{draft['failed_in']}: {draft['error']}" if provider_stop(draft) else None,
            "questions": [f"{each['pick']}: {each['error']}" for each in draft.get("research") or []
                          if provider_failed(each)],
            "checks": checks}


def unknown(record, detail=None):
    return Proved("unknown", record, detail or f"the {record} is missing, so no cause can be proved")


def cause_of(entry, records, *, fact=None, covering=None):
    """{"cause", "step", "detail"} for a missed required entry (fact None), or for its fact number `fact` (from 0),
    missing or wrong, with items `covering` (numbers from 1 of the draft's items) that told the rest of its story, if
    any."""
    story = " ".join(each["fact"] for each in entry["facts"] if has_figure(each["fact"]))
    facts = [{**each, "topic": entry["topic"], "story": story} for each in
             ([entry["facts"][fact]] if fact is not None else entry["facts"])]
    if covering:
        try:
            told_elsewhere(entry, records, covering)
        except Proved as proved:
            return proved.found
    paths = [document_path(entry, facts, records)] if has_document(entry) else []
    paths += [figure_path(figure, records) for figure in entry.get("figures") or []]
    return furthest(paths)


def furthest(paths):
    """The cause of the path that got furthest; the first such on a tie; unknown when any path is unknown."""
    if undecided := [path for path in paths if path["cause"] == "unknown"]:
        return undecided[0]
    return max(paths, key=progress)


def progress(path):
    """How far a path got: its cause, then how far into it. An item dropped unchecked was written, so it ranks with
    the generation failures, just past writing: further than a story lost at writing or before (a sentence check
    failed, or it never reached a sentence), not as far as one that passed the sentence check or was repaired."""
    if path["cause"] in ("generation failure", "unchecked"):
        return CAUSES.index("generation failure"), late_step(path["step"])
    return CAUSES.index(path["cause"]), STEPS[path["cause"]].index(path["step"])


def late_step(step):
    """How far a generation step, or an unchecked item's, got. A document's first step matches a value's."""
    if step in UNCHECKED_STEPS:
        return GENERATION_STEPS.index("writing") + 0.5
    return GENERATION_STEPS.index("handed in" if step == "shown to research" else step)


def has_document(entry):
    """Whether the entry's evidence is (or would be) a document: not held at all, or held with a document id."""
    evidence = entry["evidence"]
    return not evidence["held"] or bool(evidence.get("document_id"))


def document_path(entry, facts, records):
    try:
        listed = present(entry, records)
        researched = selected(listed, records)
        by_quote = retrieved(entry, facts, listed, researched, records)
        generated(facts, researched, records, "its quotes were shown" if by_quote else
                  "a passage shown gives its figures, though not its quote")
    except Proved as proved:
        return proved.found
    raise AssertionError("every path above ends in a cause")


def evidence_documents(entry):
    documents = list(entry.get("same_evidence", []))
    if entry["evidence"].get("document_id"):
        documents.insert(0, entry["evidence"]["document_id"])
    return documents


def is_value(item, figure):
    """Whether a figure of the list (offered or left out) is a version of the named value."""
    feed = feed_named(figure["series_id"])
    return (item.get("series_id"), item.get("day")) == (feed.api_series if feed else figure["series_id"],
                                                        figure["observed_on"])


def names_figure(records, list_id, entry):
    """Whether a list id is a version of one of the entry's named values, as the day's list offers it."""
    offered = {each["id"]: each for each in (records.listing or {}).get("figures", [])}
    return list_id in offered and any(is_value(offered[list_id], figure) for figure in entry.get("figures") or [])


def told_elsewhere(entry, records, covering):
    """Unknown when no item that told the story rests on the entry's evidence: it came from another document."""
    draft = records.draft or {}
    items = draft.get("items") or []
    picks = {each["id"]: each for each in (draft.get("picking") or {}).get("accepted", [])}
    evidence = set(evidence_documents(entry))
    for number in covering:
        if number > len(items):
            continue
        item = items[number - 1]
        named = [*picks.get(item["pick"], {}).get("rests_on", []), *(item.get("figures") or {})]
        if any(listed_document(records, each) in evidence or names_figure(records, each, entry) for each in named):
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


def named_ids(answer):
    """The ids a rejected pick names, from the model's raw answer, which may hold anything where they belong."""
    named = answer.get("rests_on") if isinstance(answer, dict) else None
    return {each for each in named if isinstance(each, str)} if isinstance(named, list) else set()


def selected(listed, records):
    """The research records of the picks that name the entry, or the selection failure that kept it from research."""
    draft = records.draft
    if draft is None:
        raise unknown("draft")
    picking = draft.get("picking")
    if picking is None:
        if provider_stop(draft) == "picking":
            raise Proved("provider failure", "picking", f"the provider stopped the night in picking: {draft['error']}")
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
    # A question the provider failed lost its story to the provider; any other research of it still counts.
    failed = [each for each in went_on if provider_failed(each)]
    if failed and len(failed) == len(went_on):
        raise Proved("provider failure", "research", f"the provider failed its question: {failed[0]['error']}")
    capped = [each for each in went_on if each.get("outcome") == "capped"]
    went_on = [each for each in went_on if each not in failed and each not in capped]
    if went_on:
        return went_on
    if capped:
        raise Proved("selection failure", "money ran out", f"the money ran out during its question: {capped[0]['error']}")
    skipped = {each["pick"] for each in picking.get("skipped_for_money", [])}
    if any(each["id"] in skipped for each in naming):
        raise Proved("selection failure", "money ran out", "its pick was skipped: the money ran out before its question")
    if naming and provider_stop(draft) == "research":
        raise Proved("provider failure", "research", f"the provider stopped the night in research: {draft['error']}")
    if naming:
        raise unknown("research record")
    rejected = [each for each in picking.get("rejected", []) if listed & named_ids(each.get("answer"))]
    if rejected:
        raise Proved("selection failure", "code rejected the pick", f"its pick was rejected: {rejected[0]['reason']}")
    raise Proved("selection failure", "not picked", "the picking call did not pick it")


def on_topic(text, topic):
    return TOPICS[topic].search(text) is not None


def has_figure(text):
    return any(each.unit or each.scale for each in numbers_of(written_out(text)))


def tells(source, topic, wanted):
    """Whether a text (a passage as saved, or {"text"}) tells what is wanted in its own words: it is on the topic and
    gives every figure, unit and date of it, as research's own check reads them. Never when that has no figure, since
    nothing here could tell it from another."""
    return has_figure(wanted) and on_topic(source["text"], topic) and not problems(wanted, [], support([source]))


def shown_passages(researched, records):
    """[(list id of its document, the passage)] of what the picks' research was shown."""
    passages = []
    for found in researched:
        run = records.runs.get(found.get("run_id"))
        if run is None:
            raise unknown("research run")
        passages += [(f"snapshot-{ref[1:].partition('.')[0]}", passage) for ref, passage in run.passages().items()]
    return passages


def is_shown(quote, texts):
    return any(quoted(text, compared_quote(quote)) for text in texts)


def retrieved(entry, facts, listed, researched, records):
    """Whether every fact was shown by its quote, and not only by its figures; or the retrieval failure that one was shown
    to no research, or the selection failure that none asked for the story."""
    passages = shown_passages(researched, records)
    texts, own = [each["text"] for _, each in passages], [each for document, each in passages if document in listed]
    unquoted = [each for each in facts if not all(is_shown(quote, texts) for quote in each["quotes"])]
    unshown = [each for each in unquoted if not any(tells(passage, each["topic"], each["fact"]) for passage in own)]
    if not unshown:
        return not unquoted
    names = {each["id"]: each.get("development") or "" for each in records.draft["picking"]["accepted"]}
    asked = [f"{names.get(found['pick'], '')} {found.get('question') or ''}".strip() for found in researched]
    # Every fact of the story must be unshown: one told in part was found without being asked for.
    if len(unshown) == len(entry["facts"]) and any(asked) and not any(on_topic(each, entry["topic"]) for each in asked):
        raise Proved("selection failure", "not asked for", "picks name its document, but none asked about this story: "
                     + "; ".join(asked))
    wordless = [each["fact"] for each in unshown if not has_figure(each["fact"])]
    raise Proved("retrieval failure", "passages shown",
                 f"a quote of {'; '.join(each['fact'] for each in unshown)} is in none of the {len(texts)} passages shown "
                 "to the research, and none tells it in other words" + (
                     f" (with no figure to look for, {'; '.join(wordless)} was looked for by its quote alone)"
                     if wordless else ""))


def words_of(quote):
    return [word.rstrip(".,;:!") for word in quote.split()]


def gives(quote, needed):
    """Whether a claim's quote gives the reference's: one holds the other, or one ends with the words the other starts
    with and these are at least half of the reference's (research often starts later than it does and runs on further).
    Compared as the quote check compares quotes."""
    quote, needed = compared_quote(quote), compared_quote(needed)
    if not quote or not needed:
        return False
    if contains(comparable(quote), needed) or contains(comparable(needed), quote):
        return True
    ours, theirs = words_of(quote), words_of(needed)
    return any(ours[-n:] == theirs[:n] or ours[:n] == theirs[-n:]
               for n in range((len(theirs) + 1) // 2, min(len(ours), len(theirs))))


def quotes_of(claim):
    """The quotes of a claim, drafted (its own and its additional_sources') or kept (its citations')."""
    more = [*(claim.get("citations") or []), *(claim.get("additional_sources") or [])]
    return [claim.get("quote"), *(each.get("quote") for each in more if isinstance(each, dict))]


def has_fact(claim, fact):
    """Whether a claim quotes a fact as the reference does, or tells the entry's facts in its own words."""
    if any(isinstance(quote, str) and gives(quote, needed) for quote in quotes_of(claim) for needed in fact["quotes"]):
        return True
    return has_figure(fact["fact"]) and tells({"text": str(claim.get("statement") or "")}, fact["topic"], fact["story"])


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
    return reached(found, draft, drafted=True, kept=kept, first="shown to research")


def reached(found, draft, *, drafted, kept, direct=frozenset(), first):
    """The last step that still had it, from the claims of one pick's research: `first` when no draft claim held it,
    research claim when the quote check kept none, quote check when no written sentence rests on a kept claim or on
    one of the `direct` ids (a figure the writer was handed), then writing, sentence check or repair. An item cut down
    to its sentences that passed ("shortened") may keep one as written that the repair had left out."""
    named = kept | set(direct)
    written = []
    if found.get("counts") and named and (writing := needed(draft, "writing")) is not None:
        written = [s for item in writing["items"] if item["pick"] == found["pick"] for s in item["sentences"]]
    if not any(named & set(s["rests_on"]) for s in written):
        if kept:
            return "quote check"
        return "research claim" if drafted else first
    checking = needed(draft, "checking")
    if dropped := unchecked(draft, found["pick"]):
        return dropped[0]
    checked = next((item for item in (checking or {}).get("items", []) if item["pick"] == found["pick"]), None)
    if checked is None:
        return "writing"
    versions = {version["version"]: version for version in checked["versions"]}
    if any(named & set(s["rests_on"]) for s in versions.get("repaired", {}).get("sentences", [])):
        return "repair"
    first_version = versions.get("written")
    passed = first_version["sentences"] if first_version and first_version["passed"] else checked.get("sentences", [])
    if any(named & set(s["rests_on"]) for s in passed):
        return "sentence check"
    return "writing"


def unchecked(draft, pick):
    """(step, detail) when the night dropped this pick's written item without checking it, else None.

    The checking record marks such an item (`unchecked` on the item, or in the record's own `unchecked` list). Older
    records mark a failed check or repair call (`failed_call`, `failed_calls`), or give only a reason starting
    "unchecked:", read as a failed call or as money when it says so. A night capped or failed in checking that left
    no record of the item lost it unchecked too. An item a check ran on and failed is not counted: its sentences were
    flagged before the check or repair that could not run, so its loss stays the writing's."""
    checking = draft.get("checking") or {}
    item = next((each for each in checking.get("items") or [] if each["pick"] == pick), {})
    # checking.py records a version before its check is paid for; only a check that ran gives the version reasons.
    if any(version.get("reasons") for version in item.get("versions") or []):
        return None
    marked = item.get("unchecked") or next((each for each in checking.get("unchecked") or []
                                            if each["pick"] == pick), None)
    if marked:
        step = UNCHECKED.get(marked.get("cause"), UNCHECKED_STEPS[-1])
        return step, f"{pick}: {marked.get('detail')}" + (
            "" if step != UNCHECKED_STEPS[-1] else f" (the scorer does not know the cause {marked.get('cause')!r})")
    failed = item.get("failed_call") or next((each["error"] for each in checking.get("failed_calls") or []
                                              if each["pick"] == pick), None)
    if failed:
        return UNCHECKED["failed call"], f"{pick}: {failed}"
    reason = item.get("reason") or ""
    if reason.startswith("unchecked:"):
        why = reason.removeprefix("unchecked:").strip()
        if why.startswith("a check or repair call failed"):  # checking.py's words before `failed_call` was kept
            return UNCHECKED["failed call"], f"{pick}: {why}"
        if re.search(r"\bcap\b|planned|not paid for", why):  # the words of CapReached in scripts/briefing/money.py
            return UNCHECKED["money"], f"{pick}: {why}"
        return UNCHECKED_STEPS[-1], f"{pick}: {why} (not one of the causes the scorer reads)"
    if not item and draft.get("capped_in") == "checking":
        return UNCHECKED["money"], f"{pick}: the night was capped in checking: {draft.get('capped')}"
    if not item and draft.get("failed_in") == "checking":
        return UNCHECKED["failed call"], f"{pick}: the night failed in checking: {draft.get('error')}"
    return None


def unchecked_items(draft):
    """{"pick", "step", "detail"} for each written item the night dropped without checking it."""
    picks = [item["pick"] for item in ((draft or {}).get("writing") or {}).get("items") or []]
    return [{"pick": pick, "step": found[0], "detail": found[1]} for pick in picks
            if (found := unchecked(draft, pick))]


def lost(step, pick, records, lead):
    """The generation failure at `step`, or the unchecked item of `pick` when `step` is an unchecked one."""
    stop = stop_of(records.draft)
    stop = f"; {stop}" if stop else ""
    if step == UNCHECKED["failed call"] and provider_error(why := unchecked(records.draft, pick)[1]):
        raise Proved("provider failure", "checking", f"{lead}; it was written, and the provider failed its check or "
                     f"repair: {why}")
    waiting = any(each["pick"] == pick and each.get("counts") for each in records.draft.get("research") or [])
    if waiting and step in ("quote check", "handed in") and (
            stage := provider_stop(records.draft)) in ("research", "writing"):
        # Its kept claims, or the value handed straight to the writer, were waiting for a writer that never ran. Only
        # research that counts goes to the writer, so another question's outage lost nothing of one that does not.
        raise Proved("provider failure", stage, f"{lead}; the provider stopped the night in {stage} before it was "
                     f"written: {records.draft['error']}")
    if step in UNCHECKED_STEPS:
        raise Proved("unchecked", step, f"{lead}; it was written, and the night dropped the item without checking "
                     f"it ({step}), so this is not the writer's doing: {unchecked(records.draft, pick)[1]}{stop}")
    raise Proved("generation failure", step, f"{lead}; the last step that still had it: {step}{stop}")


def generated(facts, researched, records, lead):
    """The generation failure (or unchecked item), naming the furthest step any of the facts reached. `lead` says how
    they were shown."""
    step, pick = max(((last_step(fact, found, records.draft), found["pick"]) for fact in facts for found in researched),
                     key=lambda each: late_step(each[0]))
    if step == "research claim" and (missing := figure_check(facts, researched, pick, records)):
        lead += f"; the figure check left out the statement that told it, whose sources do not give {', '.join(missing)}"
    lost(step, pick, records, lead)


def figure_check(facts, researched, pick, records):
    """What the sources of the pick's left-out statements that told any of the facts do not give (wording.held_claims)."""
    found = next(each for each in researched if each["pick"] == pick)
    told = {claim.get("statement") for claim in found.get("draft_claims") or [] if any(has_fact(claim, fact) for fact in facts)}
    run = records.runs.get(found.get("run_id"))
    left = [each for each in (run and run.left_out) or () if each["statement"] in told]
    return list(dict.fromkeys(missing for each in left for missing in each["missing"]))


def statements(runs):
    """How many statements of a run's research the figure check sent back to be corrected, and left out in the end."""
    runs = [run for run in runs.values() if run]
    return {"sent_back": sum(len(run.sent_back or ()) for run in runs),
            "left_out": sum(len(run.left_out or ()) for run in runs)}


# A named EIA value's own path


def figure_path(figure, records):
    """The cause on one named value's path; its detail names the value."""
    try:
        listed = figure_listed(figure, records)
        figure_generated(listed, handed_in(listed, selected(listed, records)), records)
    except Proved as proved:
        return {**proved.found, "detail": f"the value {figure['series_id']} on {figure['observed_on']}: "
                                          f"{proved.found['detail']}"}


def figure_listed(figure, records):
    """The list ids of the named value on the day's list, or the coverage gap or collection failure that kept it off."""
    if "eia_api" not in records.sources:
        raise Proved("coverage gap", "publisher", f"the EIA data API is not a source of the {records.kind} run")
    kind = figure.get("kind", "value")
    if kind in UNBUILT_KINDS:
        raise Proved("coverage gap", "kind", f"the list never offers a {kind.replace('_', ' ')}: "
                     f"{LIMITATIONS[UNBUILT_KINDS[kind]]}")
    feed = feed_named(figure["series_id"])
    if feed is None or feed.on_hold:
        raise Proved("coverage gap", "kind", f"the list never offers {figure['series_id']}: no nightly feed collects it")
    if records.listing is None:
        raise unknown("the day's list")
    with closing(sqlite3.connect(f"file:{records.archive}?mode=ro", uri=True)) as db:
        if not value_seen(db, feed, figure["observed_on"], records.day):
            raise Proved("collection failure", "archive", "no version of it was available by the cutoff")
    listed = {each["id"] for each in records.listing["figures"] if is_value(each, figure)}
    if not listed:
        rules = sorted({each["rule"] for each in records.listing["left_out"] if is_value(each, figure)})
        raise Proved("collection failure", "list", "not on the day's list"
                     + (f" (left out: {', '.join(rules)})" if rules else ""))
    return listed


def handed_in(listed, researched):
    """The research records the value was handed in to, or the retrieval failure that it was handed in to none."""
    if any("figures" not in found for found in researched):
        raise unknown("handed-in figures record")
    handed = [found for found in researched if listed & set(found["figures"].values())]
    if not handed:
        raise Proved("retrieval failure", "figure handed in",
                     "a pick names it, but it was not handed in to that pick's research")
    return handed


def cites(claim, refs, listed):
    """Whether a claim (drafted or kept) cites the value: by its figure ref, or by its list id."""
    citations = [claim, *(claim.get("citations") or [])]
    return any(each.get("ref") in refs or each.get("entry") in listed for each in citations)


def figure_generated(listed, handed, records):
    """The generation failure, naming the furthest step the value reached in any research it was handed in to."""
    steps = []
    for found in handed:
        refs = {ref for ref, list_id in found["figures"].items() if list_id in listed}
        drafted = any(cites(claim, refs, listed) for claim in found.get("draft_claims") or [])
        kept = {claim["id"] for claim in found.get("claims") or [] if cites(claim, refs, listed)}
        steps.append((reached(found, records.draft, drafted=drafted, kept=kept, direct=listed, first="handed in"),
                      found["pick"]))
    step, pick = max(steps, key=lambda each: late_step(each[0]))
    lost(step, pick, records, "it was handed in")
