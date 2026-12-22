"""Leakage check for a replayed day: did any model call receive something the day could not have had?

Every input of every call is read, whether or not the briefing used it:

    picking            the list the picking call received (document copies and figures)
    reranker <run>     every candidate a research search sent to the reranker
    research <run>     every passage shown to the research answer, and the figures handed in
    writing            the claims and figures the writer received
    checking <pick>    what each check call received, for each version of the item
    repair <pick>      what the repair call received

A document copy leaks when it was not available by the cutoff: the archive does not hold it, it is a changed copy first
seen after the day, its level on the day is unknown, or it carries a correction notice dated after the day (or not
dated at all). A figure leaks when its version was first seen after the day: a later version where an earlier one
existed, or a value not seen by then at all. A later correction leaks wherever its text appears in any input, even if
the briefing does not mention it, since an archived notice can carry its report's date and dates alone would miss it.

The calls of a research run that left no record cannot be checked, nor can a figure with no first-seen time (an
outlook cell or a move, which the replay does not build): they are listed as unrecorded, neither leaks nor clean.

outside_sources checks one more rule, apart from leaks: a run's research reads only its own sources. Every reranker
candidate and shown passage is traced to its publisher through the archive (document_metadata), else the passage
corpus; one from a publisher that is not a source of the run is an input from outside the run's sources. For the production run such an input
means its figures are not valid for the production group.
"""

from contextlib import closing
import json
import sqlite3

from scripts.ingestion.availability import UNKNOWN, _notice_day, changed_text_seen_on, snapshot_availability
from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.rag_assistant.research_agent.utils.citations import comparable, compared_quote, contains
from scripts.rag_assistant.research_agent.utils.figures import is_figure_ref
from scripts.retrieval import refs


def leaks(records, corrections):
    """(leaks, unrecorded) for one run of one day. `corrections` are the day's source_corrections: each later
    correction's quote is looked for in every input."""
    found, unrecorded = [], []
    day = records.day.isoformat()
    with closing(sqlite3.connect(f"file:{records.archive}?mode=ro", uri=True)) as db:
        for call, snapshots, figures, text in model_inputs(records, unrecorded):
            for snapshot in dict.fromkeys(snapshots):
                if why := copy_problems(db, snapshot, records.day):
                    found.append({"call": call, "what": "document copy", "item": f"snapshot {snapshot}", "why": why})
            for figure in figures:
                if not figure.get("first_seen") or not figure.get("day"):
                    unrecorded.append(f"{call}: figure {figure.get('id') or figure.get('series_id')} has no "
                                      "first-seen time to check")
                    continue
                if why := figure_problems(db, figure, day):
                    found.append({"call": call, "what": "figure version", "item": figure.get("id") or
                                  f"{figure['series_id']} {figure['day']}", "why": why})
            plain = comparable(text)
            for correction in corrections:
                if contains(plain, compared_quote(correction["quote"])):
                    found.append({"call": call, "what": "later correction", "item": correction["entry"],
                                  "why": [f"the text of the correction of {correction['corrected_on']} is in its input"]})
    return found, unrecorded


def outside_sources(records):
    """(inputs from outside the run's sources, unrecorded) for one run of one day: each reranker candidate or passage
    shown to its research whose publisher is not a source of the run."""
    found, unrecorded = [], []
    with closing(sqlite3.connect(f"file:{records.archive}?mode=ro", uri=True)) as db:
        for found_run in (records.draft or {}).get("research") or []:
            run = records.runs.get(found_run.get("run_id"))
            if run is None:
                unrecorded.append(f"research run {found_run.get('run_id') or found_run['pick']}")
                continue
            candidates = [ref for search in (run.searches or {}).values() for ref in search.get("candidate_refs", [])]
            shown = [ref for ref in run.passages() if not is_figure_ref(ref)]
            for call, read in ((f"reranker {run.run_id}", candidates), (f"research {run.run_id}", shown)):
                for snapshot in dict.fromkeys(ref_snapshots(read)):
                    publisher = publisher_of(db, records.corpus, snapshot)
                    if publisher is None:
                        unrecorded.append(f"{call}: snapshot {snapshot} has no publisher in the archive or corpus")
                    elif publisher not in records.sources:
                        found.append({"call": call, "item": f"snapshot {snapshot}", "publisher": publisher})
    return found, unrecorded


def publisher_of(db, corpus, snapshot):
    """A snapshot's publisher, from the archive, else from the passage corpus's metadata; None when neither says."""
    row = db.execute("SELECT source_id FROM document_metadata WHERE snapshot_id = ?", (snapshot,)).fetchone()
    if row and row[0]:
        return row[0]
    if corpus is None:
        return None
    with closing(sqlite3.connect(f"file:{corpus}?mode=ro", uri=True)) as passages:
        row = passages.execute("SELECT json_extract(metadata, '$.source_id') FROM passages WHERE snapshot_id = ? "
                               "LIMIT 1", (snapshot,)).fetchone()
    return row[0] if row and row[0] else None


def model_inputs(records, unrecorded):
    """(call, snapshot ids, figure dicts, input text) for every model call the run's records show."""
    draft = records.draft or {}
    figures = {each["id"]: each for each in (records.listing or {}).get("figures", [])}
    if picking := draft.get("picking"):
        received = picking["received"]
        yield ("picking", [snapshot_of(each["id"]) for each in received.get("documents", [])],
               [figures[each["id"]] for each in received.get("figures", []) if each["id"] in figures], dumped(received))
    for found in draft.get("research") or []:
        run = records.runs.get(found.get("run_id"))
        if run is None:
            unrecorded.append(f"research run {found.get('run_id') or found['pick']}")
            continue
        candidates = [ref for search in (run.searches or {}).values() for ref in search.get("candidate_refs", [])]
        yield f"reranker {run.run_id}", ref_snapshots(candidates), [], candidate_text(records.corpus, candidates)
        passages = run.passages()
        shown = [ref for ref in passages if not is_figure_ref(ref)]
        yield (f"research {run.run_id}", ref_snapshots(shown), run.figures or [],
               "\n".join(passage["text"] for passage in passages.values()) + dumped(run.figures or []))
    if writing := draft.get("writing"):
        received = writing.get("received") or {}
        named = [each["id"] for development in received.get("developments", []) for each in development["figures"]]
        yield "writing", [], [figures[each] for each in named if each in figures], dumped(received)
    for item in (draft.get("checking") or {}).get("items", []):
        for version in item.get("versions", []):
            if received := (version.get("model_check") or {}).get("received"):
                yield f"checking {item['pick']}", [], [], dumped(received)
        if received := (item.get("repair") or {}).get("received"):
            yield f"repair {item['pick']}", [], [], dumped(received)


def dumped(value):
    return json.dumps(value, ensure_ascii=False)


def snapshot_of(list_id):
    return int(list_id.removeprefix("snapshot-"))


def ref_snapshots(shown):
    return [parsed.snapshot_id for ref in shown if (parsed := refs.parse(ref))]


def candidate_text(corpus, candidates):
    """The text of the candidates as the corpus holds them, which is what the reranker was sent."""
    if corpus is None:
        return ""
    texts = []
    with closing(sqlite3.connect(f"file:{corpus}?mode=ro", uri=True)) as db:
        for ref in candidates:
            if parsed := refs.parse(ref):
                texts += [text for text, in db.execute(
                    "SELECT text FROM passages WHERE snapshot_id = ? AND id LIKE ?",
                    (parsed.snapshot_id, f"%:{parsed.position}"))]
    return "\n".join(texts)


def copy_problems(db, snapshot, day):
    """Why a document copy was not available by the end of `day`; empty when it was."""
    row = db.execute("SELECT document_json FROM snapshots WHERE id = ?", (snapshot,)).fetchone()
    if row is None:
        return ["the archive does not hold this copy"]
    why = []
    for notice in json.loads(row[0]).get("correction_notices") or []:
        dated = _notice_day(notice)
        if dated is None or dated > day.isoformat():
            why.append(f"a correction notice dated {dated or 'at an unknown time'}")
    seen = changed_text_seen_on(db, snapshot)
    if seen and seen > day.isoformat():
        why.append(f"a changed copy first seen on {seen}")
    if not why and snapshot_availability(db, snapshot, day) == UNKNOWN:
        why.append("not shown to be available by the cutoff (its level on the day is unknown)")
    return why


# The archive keeps a value under its feed's outlook series; a figure names its API series.
ARCHIVED_AS = {feed.api_series: feed.series_id for feed in FEEDS}


def figure_problems(db, figure, day):
    """Why a value's version was not available by the end of `day`; empty when it was."""
    seen = figure["first_seen"][:10]
    if seen <= day:
        return []
    series = ARCHIVED_AS.get(figure["series_id"], figure["series_id"])
    earlier = db.execute("SELECT 1 FROM observation_versions WHERE series_id = ? AND observed_on = ? AND first_seen < ?",
                         (series, figure["day"], figure["first_seen"])).fetchone()
    if earlier:
        return [f"a later version of the value, first seen {seen}"]
    return [f"a value first seen {seen}, after the cutoff"]
