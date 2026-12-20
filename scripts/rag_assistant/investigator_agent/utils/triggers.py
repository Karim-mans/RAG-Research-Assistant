"""Decide when a run is investigated (a failed metric, no verified answer, a stated gap or user feedback) and save it."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re

from filelock import FileLock

from evals.answer_quality.files import METRICS, THRESHOLD
from scripts.ingestion.pdf import write_json
from scripts.rag_assistant.research_agent.utils.question_checks import feedback_refusal
from scripts.rag_assistant.research_agent.utils.saved_run import RUN_DIR, load_saved_run, read_rows
from scripts.retrieval.index import FULL, saved_index
from scripts.security_patterns import redact_pii


def thresholds():
    raw = os.getenv("RAG_INVESTIGATE_THRESHOLDS")
    values = json.loads(raw) if raw is not None else {"faithfulness": THRESHOLD, "correctness": THRESHOLD}
    if not isinstance(values, dict) or any(
        name not in METRICS or type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1
        for name, value in values.items()
    ):
        raise ValueError(f"RAG_INVESTIGATE_THRESHOLDS must map metric names {METRICS} to numbers from 0 to 1.")
    return values


def live_folder(run_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", run_id):
        raise ValueError("Invalid live run ID.")
    return Path(os.getenv("RAG_LIVE_RUN_DIR") or RUN_DIR / "live").expanduser() / run_id


def resolve_folder(run_id, run_dir=None):
    if run_dir is not None:
        return Path(run_dir)
    live = live_folder(run_id)
    return live if (live / "answers.jsonl").is_file() else Path(os.getenv("RAG_EVAL_RUN_DIR") or RUN_DIR)


def metric_findings(row, limits):
    return {key: {"score": row[key], "threshold": limit, "reason": (row.get("reasons") or {}).get(key)}
            for key, limit in limits.items() if row.get(key) is not None}


def failed(findings):
    return {key: value for key, value in findings.items() if value["score"] < value["threshold"]}


def dispatch(folder, run_id, trigger, *, index=None, agent=None, **comparison):
    """Investigate once per distinct trigger. Studio passes the investigator agent so it can draw it."""
    from ..agent import investigate

    comparison = {k: v for k, v in comparison.items() if v is not None}
    # Keyed by archive as before, so diagnoses saved on the full index are still found; another index
    # (which may share the archive) adds its name.
    key = [run_id, trigger, str(index.archive) if index else "", comparison]
    if index and index.name != FULL.name:
        key.append(index.name)
    if index and index.withheld:  # never a diagnosis from when that text could be read
        key.append(sorted(index.withheld))
    encoded = json.dumps(key, sort_keys=True, default=str)
    target = folder / "investigations" / (sha256(encoded.encode()).hexdigest() + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(target) + ".lock"):
        if target.is_file():
            return json.loads(target.read_text(encoding="utf-8"))
        result = investigate(run_id, json.dumps(trigger, ensure_ascii=False), run_dir=folder,
                             index=index, graph=agent, **comparison)
        record = {"run_id": run_id, "trigger": trigger, "diagnosis": result.model_dump()}
        write_json(target, record)
        return record


# Outcomes where the user got no verified answer: no claims at all, or claims whose citations failed.
NO_ANSWER_OUTCOMES = ("insufficient_evidence", "citation_failure")


def no_answer(row):
    """The research agent returned no verified answer. Faithfulness cannot catch this: an answer that
    says nothing contradicts nothing, so it scores 1.0, and without a reference correctness is not graded."""
    return row.get("outcome") in NO_ANSWER_OUTCOMES


def stated_gap(row):
    """The agent answered part of the question and said what it could not support, in its own gap line."""
    from scripts.rag_assistant.research_agent.utils.citations import cited_parts

    cited = cited_parts(row)
    return row.get("outcome") == "cited_answer" and bool(cited and cited.gap)


def metric_trigger(row, limits):
    """Trigger an investigation for failed metrics, no answer, or a stated gap. Empty limits turn triggers off."""
    failures = failed(metric_findings(row, limits))
    if not limits or not (failures or no_answer(row) or stated_gap(row)):
        return None
    kind = "metric_failure" if failures else "no_answer" if no_answer(row) else "stated_gap"
    trigger = {"type": kind, "judge": row.get("judge"), "metrics": failures}
    if no_answer(row):
        trigger["no_answer"] = "The research agent returned no verified answer."
    if stated_gap(row):
        trigger["stated_gap"] = "The research agent answered part of the question and said what it could not support."
    if "correctness" in failures and row.get("expected_answer"):
        trigger["grading_reference"] = redact_pii(row["expected_answer"])
    return trigger


def automatic(folder, row, limits, *, agent=None, index=None):
    """Investigate a scored row on the given index, or else the one its run answered from."""
    trigger = metric_trigger(row, limits)
    if trigger is None:
        return None
    return dispatch(folder, row["run_id"], trigger, index=index or saved_index(row), agent=agent)


def feedback(run_id, reason, *, run_dir=None, index=None, agent=None, **comparison):
    """Investigate a saved run for a user's reason. A reason that fails the question checks (length, then the
    instruction-override screen) is declined before any model call: no investigation, so no retry either."""
    reason = reason.strip()
    if not reason:
        raise ValueError("Describe what was unsatisfactory about this answer.")
    if declined := feedback_refusal(reason):
        return {"run_id": run_id, "trigger": {"type": "user_feedback"}, "declined": declined}
    reason = redact_pii(reason)
    folder = resolve_folder(run_id, run_dir)
    saved = load_saved_run(folder / "answers.jsonl", run_id)
    trigger = {"type": "user_feedback", "reason": reason}
    for name in ("scores.jsonl", "scores.partial.jsonl"):
        if (folder / name).is_file():
            row = next((r for r in read_rows(folder / name) if r.get("run_id") == run_id), None)
            if row:
                trigger["judge"] = row.get("judge")
                trigger["scores"] = {key: {"score": row[key], "reason": row.get("reasons", {}).get(key)}
                                     for key in METRICS if row.get(key) is not None}
                if "correctness" in trigger["scores"] and row.get("expected_answer"):
                    trigger["grading_reference"] = redact_pii(row["expected_answer"])
                break
    return dispatch(folder, run_id, trigger, index=index or saved_index(saved.to_row()), agent=agent, **comparison)
