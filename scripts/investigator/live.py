"""Run a live query, evaluate the configured metrics and investigate a failed score."""

from dataclasses import asdict
import logging
import os

from evals.answer_quality.files import write_rows
from scripts.monitoring import RetrievedContext
from scripts.research_agent.runner import ask_local
from scripts.retrieval.rerank import RERANK_MODEL
from scripts.security_patterns import redact_pii

from .triggers import automatic, live_folder, metric_findings, thresholds


def assess(row, limits, folder):
    from evals.answer_quality.metrics import make_metrics, test_case

    judge = os.getenv("RAG_EVAL_MODEL") or "gpt-6-luna"
    scored = {**row, "judge": judge, "reasons": {}}
    unavailable = {}
    applicable = dict(limits)
    if not row.get("expected_answer") and "correctness" in applicable:
        del applicable["correctness"]
        unavailable["correctness"] = "A reference answer is required."
    if applicable:
        metrics = make_metrics(judge)
        case = test_case(row)
        for name in applicable:
            metric = metrics[name]
            try:
                metric.measure(case)
                if metric.score is None:
                    raise RuntimeError("The judge returned no score.")
                scored[name] = metric.score
                scored["reasons"][name] = metric.reason
            except Exception as error:
                unavailable[name] = f"Scoring failed ({type(error).__name__})."
    scored["unavailable"] = unavailable
    write_rows(folder / "scores.jsonl", [scored])
    result = {"metrics": metric_findings(scored, limits), "unavailable": unavailable}
    try:
        record = automatic(folder, scored, limits)
    except Exception as error:
        logging.getLogger(__name__).warning("Investigation failed for %s (%s)", row["run_id"], type(error).__name__)
        result["investigation_error"] = type(error).__name__
        return result
    if record:
        result["investigation"] = record
    return result


def ask_reviewed(graph, question, run, reference_answer=None):
    limits = thresholds()
    seen = RetrievedContext()
    response = ask_local(graph.with_config(callbacks=[seen]), question, run)
    result = asdict(response)
    if run.outcome == "security_decline":
        result["review"] = {"status": "declined"}
        return result
    folder = live_folder(response.run_id)
    row = {"id": response.run_id, "run_id": response.run_id, "question": redact_pii(question),
           "actual_answer": response.answer, "expected_answer": redact_pii(reference_answer.strip()) if reference_answer else None,
           "answer_model": response.model, "outcome": run.outcome, "tool_calls": response.tool_calls, "context": list(seen.passages.values()),
           "coverage": run.coverage, "searches": run.searches, "model_contexts": seen.model_contexts, "model_calls": run.usage.model_calls,
           "rerank_calls": run.rerank_calls, "rerank_model": RERANK_MODEL}
    write_rows(folder / "answers.jsonl", [row])
    try:
        result["review"] = assess(row, limits, folder)
    except Exception as error:
        logging.getLogger(__name__).warning("Post-answer review failed for %s (%s)", run.run_id, type(error).__name__)
        result["review"] = {"status": "review_error", "error": type(error).__name__,
                            "detail": "The answer was saved. You can submit feedback using the run ID."}
    return result
