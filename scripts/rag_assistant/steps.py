"""The steps of a reviewed live query: answer, grade the configured metrics, investigate a failure.

The rag_assistant graph in graph.py runs these as its research, review and investigate nodes.
"""

from dataclasses import asdict
import logging
import os

from evals.answer_quality.files import read_rows, write_rows
from scripts.monitoring import RetrievedContext
from scripts.retrieval.rerank import RERANK_MODEL
from scripts.security_patterns import redact_pii

from .research_agent.runner import ask_local
from .investigator_agent.utils.triggers import automatic, live_folder, metric_findings

logger = logging.getLogger(__name__)


def answer(graph, question, run, reference_answer=None):
    """Answer with the research graph and save the run for review. A declined question is not saved."""
    seen = RetrievedContext()
    response = ask_local(graph.with_config(callbacks=[seen]), question, run)
    if run.outcome == "security_decline":
        return asdict(response)
    row = {"id": response.run_id, "run_id": response.run_id, "question": redact_pii(question),
           "actual_answer": response.answer, "expected_answer": redact_pii(reference_answer.strip()) if reference_answer else None,
           "answer_model": response.model, "outcome": run.outcome, "tool_calls": response.tool_calls,
           "context": list(seen.passages.values()),
           "coverage": run.coverage, "searches": run.searches, "model_contexts": seen.model_contexts, "model_calls": run.usage.model_calls,
           "rerank_calls": run.rerank_calls, "rerank_model": RERANK_MODEL}
    write_rows(live_folder(response.run_id) / "answers.jsonl", [row])
    return asdict(response)


def grade(row, limits):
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
    return scored


def review(run_id, limits):
    """Grade a saved answer against the thresholds. A failure here still leaves the answer usable."""
    folder = live_folder(run_id)
    try:
        scored = grade(read_rows(folder / "answers.jsonl")[0], limits)
        write_rows(folder / "scores.jsonl", [scored])
    except Exception as error:
        logger.warning("Post-answer review failed for %s (%s)", run_id, type(error).__name__)
        return {"status": "review_error", "error": type(error).__name__,
                "detail": "The answer was saved. You can submit feedback using the run ID."}
    return {"metrics": metric_findings(scored, limits), "unavailable": scored["unavailable"]}


def investigate_failures(run_id, review, limits, agent=None):
    """Diagnose the failed metrics once. Scores stay saved if the investigation fails, so it can be retried."""
    folder = live_folder(run_id)
    try:
        record = automatic(folder, read_rows(folder / "scores.jsonl")[0], limits, agent=agent)
    except Exception as error:
        logger.warning("Investigation failed for %s (%s)", run_id, type(error).__name__)
        return {**review, "investigation_error": type(error).__name__}
    return {**review, "investigation": record} if record else review
