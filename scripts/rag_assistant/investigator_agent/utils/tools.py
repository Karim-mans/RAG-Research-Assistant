"""Tools for investigating a saved research-agent run."""

import json
import logging
import os
from pathlib import Path

import bm25s
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import tool

from scripts.indexing.summaries import split_summary
from scripts.rag_assistant.research_agent.utils.saved_run import RUN_DIR
from scripts.retrieval import refs
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import FULL
from scripts.retrieval.keyword import TOKEN_OPTIONS, keyword_hits, open_keyword_index
from scripts.security_patterns import has_instruction_override, redact_pii
from scripts.sources.permissions import withheld_note

from . import archive_chunk, data

logger = logging.getLogger(__name__)


def answers_file(run_dir=None) -> Path:
    return Path(run_dir or os.environ.get("RAG_EVAL_RUN_DIR") or RUN_DIR).expanduser() / "answers.jsonl"


def _run(run_id: str, tool_name: str) -> data.RunTrace | dict:
    logger.info("%s looking up run %r", tool_name, run_id)
    exports = ensure_config()["configurable"].get("investigator_exports")
    if exports is not None and run_id not in exports:
        return {"error": f"Run {run_id!r} was not supplied for this investigation."}
    path = Path(exports[run_id]) if exports is not None else answers_file()
    try:
        return data.load_trace(path, run_id)
    except FileNotFoundError:
        message = f"The saved research-agent run export is missing at {path}."
    except KeyError as error:
        message = str(error.args[0])
    except (OSError, ValueError) as error:
        message = str(error)
    logger.warning("Could not load run %r: %s", run_id, message)
    return {"error": message}


@tool
def get_run_trace(run_id: str) -> dict:
    """Read the question, the date the run assumed as today, answer, tool calls, reported call count, and available
    evidence IDs."""
    run = _run(run_id, "get_run_trace")
    if isinstance(run, dict):
        return run
    fields = {"run_id", "question", "as_of", "cutoff", "actual_answer", "cited", "tool_calls",
              "model_call_count", "rerank_model", "rerank_calls"}
    summary = run.model_dump(include=fields, exclude_none=True)
    # The agent can follow these IDs when it needs the evidence behind the answer.
    summary["evidence_refs"] = list(run.passages_by_ref)
    for records, name in ((run.searches, "search_ids"), (run.model_calls, "model_call_ids")):
        if records is not None:
            summary[name] = list(records)
    return summary


@tool
def inspect_chunk(run_id: str, source_location: str) -> dict:
    """Read a passage's archived source and its neighbours by ref (P2164.page-1.3). An expansion ref (-context,
    -table, -cellsN) opens the passage it expands; a -context or -table ref also rebuilds the reading the answer
    cited (cited_reading)."""
    run = _run(run_id, "inspect_chunk")
    if isinstance(run, dict):
        return run
    location = source_location.strip().strip("[]")
    index = _index()
    # Runs do not record their chunk layout, and the archive may have been rechunked since.
    return {"source_location": location, "run_chunk_layout": "not_recorded",
            **archive_chunk.lookup(location, index.archive, index.publishers, _cutoff())}


def _record(records, field, key):
    if records is None:
        return {"status": "unknown", "detail": f"This run has no recorded {field}."}
    if key not in records:
        return {"status": "not_found", "id": key, "available_ids": list(records)}
    return {"status": "recorded", "id": key, "observation": records[key]}


@tool
def get_search_trace(run_id: str, search_id: str) -> dict:
    """Read the query, filters, candidate ranks, and cutoffs for one saved search."""
    run = _run(run_id, "get_search_trace")
    if isinstance(run, dict):
        return run
    return _record(run.searches, "searches", search_id)


@tool
def get_model_context(run_id: str, model_call_id: str | None = None, ref: str | None = None) -> dict:
    """Read all model-visible evidence for a run, one cited passage by ref, or one call's ordered context."""
    run = _run(run_id, "get_model_context")
    if isinstance(run, dict):
        return run
    if model_call_id is not None and ref is not None:
        return {"error": "Choose a model_call_id for one call or a ref for a run-wide passage."}
    if model_call_id is not None:
        return _record(run.model_calls, "per-call evidence", model_call_id)
    if ref is None:
        return {"scope": "run", "model_visible_context": run.model_visible_context}
    ref = ref.strip().strip("[]")
    passage = run.passages_by_ref.get(ref)
    if passage is None:
        return {"scope": "run", "status": "not_found", "ref": ref}
    return {"scope": "run", "status": "found", "ref": ref, "passage": passage.model_dump(exclude_unset=True)}


@tool
def compare_runs(run_id: str, working_run_id: str) -> dict:
    """Compare answers, citations, source spans, and recorded stages for the same question."""
    working = _run(working_run_id, "compare_runs")
    if isinstance(working, dict):
        return working
    suspect = _run(run_id, "compare_runs")
    if isinstance(suspect, dict):
        return suspect
    if working.question.split() != suspect.question.split():
        return {"error": "The runs answer different questions.", "working": working.question, "suspect": suspect.question}

    # A stage is comparable only when both runs recorded it.
    changes, missing = {}, {}
    for field in ("actual_answer", "citations", "model_visible_context", "tool_calls",
                  "model_call_count", "rerank_model", "rerank_calls", *data.STAGES):
        before, after = getattr(working, field), getattr(suspect, field)
        absent = [role for role, value in (("working", before), ("suspect", after)) if value is None]
        if absent:
            missing[field] = absent
        elif before != after:
            changes[field] = {"working": before, "suspect": after}
    return {"working_run_id": working_run_id, "run_id": run_id, "changes": changes,
            "source_differences": data.source_differences(working, suspect), "not_recorded": missing}


# Catalog and archive searches per investigation. They locate evidence the research agent missed; they do
# not answer the question, so a few are enough.
LOOKUPS = 3
SHOWN = 25
# The research agent never saw these documents unless its own trace shows them.
LOOKUP_NOTE = "Archive lookup, not part of the research agent's run."


def _lookup():
    """Spend one lookup. Returns an error to show the model once the budget is used up."""
    budget = ensure_config()["configurable"].get("investigator_lookups")
    if budget is not None:
        if budget["left"] <= 0:
            return {"error": "No archive lookups are left for this investigation. Decide from what you have."}
        budget["left"] -= 1
    return None


NOTHING_FOUND = "Nothing matched. Try fewer filters: drop the title words, widen the dates, or leave out the publisher."


def _unknown_publisher(db, publisher):
    """Name the valid publishers instead of silently matching nothing. Costs no lookup."""
    withheld = _index().withheld
    if publisher in withheld:
        return {"error": withheld_note({publisher})}
    known = sorted(row[0] for row in db.execute("SELECT DISTINCT source_id FROM releases")
                   if row[0] and row[0] not in withheld)
    if publisher and publisher not in known:
        return {"error": f"Unknown publisher {publisher!r}. Use one of: {', '.join(known)}."}
    return None


def _index():
    """The index the investigated run answered from."""
    return ensure_config()["configurable"].get("investigator_index") or FULL


CUTOFF_NOTE = "This run was limited to documents published on or before {cutoff}; lookups keep to that date."


def _cutoff():
    """The investigated run's publication-date cutoff (YYYY-MM-DD), or None: no lookup returns a later document."""
    return ensure_config()["configurable"].get("investigator_cutoff")


def _with_limits(result):
    """A lookup's result with what it could not reach: later documents, and publishers withheld at present."""
    cutoff, withheld = _cutoff(), _index().withheld
    return {**result, **({"cutoff_note": CUTOFF_NOTE.format(cutoff=cutoff)} if cutoff else {}),
            **({"withheld_note": withheld_note(withheld)} if withheld else {})}


def _document(passage_id, meta, **extra):
    """One archived document as the model sees it: screened, with a ref inspect_chunk can open."""
    fields = {"ref": refs.passage_ref(passage_id), "title": meta.get("title"),
              "publisher": meta.get("source_id"), "published_on": meta.get("published_on"), **extra}
    if any(has_instruction_override(v) for v in fields.values() if isinstance(v, str)):
        return None
    return {k: redact_pii(v) if isinstance(v, str) else v for k, v in fields.items() if v is not None}


@tool
def browse_catalog(publisher: str | None = None, published_from: str | None = None,
                   published_through: str | None = None, title_contains: str | None = None) -> dict:
    """List archived documents (title, publisher, publication date, edition) to check whether a release or
    article exists. Filter by publisher id (e.g. bls, ons, eia_news), ISO publication dates and title words.
    Uses one of a few lookups per investigation."""
    if not (publisher or published_from or published_through or title_contains):
        return {"error": "Give a publisher, a publication date range or title words."}
    cutoff = _cutoff()
    # A range that starts after the run's cutoff holds nothing the run could have read.
    after_cutoff = bool(cutoff and published_from and published_from > cutoff)
    if cutoff and not after_cutoff:
        published_through = min(published_through or cutoff, cutoff)
    try:
        filters = SearchFilters(source_id=publisher, published_from=published_from,
                                published_through=None if after_cutoff else published_through,
                                without=_index().withheld)
    except ValueError as error:
        return {"error": str(error)}
    with open_keyword_index(_index().keywords) as (_, db):
        if (wrong := _unknown_publisher(db, publisher)) or (wrong := _lookup()):
            return wrong
        snapshots = [] if after_cutoff else filters.snapshot_ids(db)
        rows = db.execute("""
            SELECT p.id, p.metadata, r.reference_period FROM releases r
            JOIN passages p ON p.position = (SELECT MIN(position) FROM passages WHERE snapshot_id = r.snapshot_id)
            WHERE (? IS NULL OR r.snapshot_id IN (SELECT value FROM json_each(?)))
              AND (? IS NULL OR json_extract(p.metadata, '$.title') LIKE '%' || ? || '%')
            ORDER BY r.published_on, r.snapshot_id""",
            (None if snapshots is None else 1, json.dumps(snapshots or []), title_contains, title_contains)).fetchall()
    documents = [d for key, meta, period in rows if (d := _document(key, json.loads(meta), edition=period))]
    if not documents:
        return _with_limits({"note": LOOKUP_NOTE, "documents": [], "hint": NOTHING_FOUND})
    return _with_limits({"note": LOOKUP_NOTE, "documents": documents[:SHOWN], "shown": min(len(documents), SHOWN),
                              "matching": len(documents)})


@tool
def search_archive(query: str, publisher: str | None = None) -> dict:
    """Keyword search across the whole archive, ignoring the research agent's edition and title filters (though not
    its publication-date cutoff), to find where evidence is. Leave publisher empty to search everything. Returns titles, dates and short snippets, not
    answers. Uses one of a few lookups."""
    if has_instruction_override(query):
        return {"error": "Search query declined."}
    tokens = bm25s.tokenize([query], return_ids=False, **TOKEN_OPTIONS)[0]
    with open_keyword_index(_index().keywords) as (model, db):
        if (wrong := _unknown_publisher(db, publisher)) or (wrong := _lookup()):
            return wrong
        snapshots = SearchFilters(source_id=publisher, published_through=_cutoff(), without=_index().withheld).snapshot_ids(db)
        hits = keyword_hits(model, db, tokens, 8, snapshots)
    found = [d for hit in hits if (d := _document(hit.id, hit.metadata, snippet=" ".join(split_summary(hit.text)[0].split())[:300]))]
    return _with_limits({"note": LOOKUP_NOTE, "hits": found} if found else
                             {"note": LOOKUP_NOTE, "hits": [], "hint": NOTHING_FOUND})


TOOLS = [get_run_trace, inspect_chunk, get_search_trace, get_model_context, compare_runs, browse_catalog, search_archive]
