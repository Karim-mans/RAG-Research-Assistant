"""Tools for investigating a saved research-agent run."""

import logging
import os
from pathlib import Path

from langchain_core.runnables.config import ensure_config
from langchain_core.tools import tool

from evals.answer_quality.files import RUN_DIR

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
    """Read the question, answer, tool calls, reported call count, and available evidence IDs."""
    run = _run(run_id, "get_run_trace")
    if isinstance(run, dict):
        return run
    fields = {"run_id", "question", "actual_answer", "tool_calls",
              "model_call_count", "rerank_model", "rerank_calls", "coverage"}
    summary = run.model_dump(include=fields, exclude_none=True)
    # The agent can follow these IDs when it needs the evidence behind the answer.
    summary["evidence_refs"] = list(run.passages_by_ref)
    for records, name in ((run.searches, "search_ids"), (run.model_calls, "model_call_ids")):
        if records is not None:
            summary[name] = list(records)
    return summary


@tool
def inspect_chunk(run_id: str, source_location: str) -> dict:
    """Read a passage's archived source using a ref or snapshot:section:paragraph."""
    run = _run(run_id, "inspect_chunk")
    if isinstance(run, dict):
        return run
    location = source_location.strip().strip("[]")
    # Runs do not record their chunk layout, and the archive may have been rechunked since.
    archive = ensure_config()["configurable"].get("investigator_archive")
    return {"source_location": location, "run_chunk_layout": "not_recorded",
            **archive_chunk.lookup(location, archive)}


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


TOOLS = [get_run_trace, inspect_chunk, get_search_trace, get_model_context, compare_runs]
