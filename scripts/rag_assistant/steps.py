"""The steps of a reviewed live query: answer, grade the configured metrics, investigate a failure,
and answer once more when the investigator says where to look.

The rag_assistant graph in graph.py runs these as its research, review and investigate nodes.
"""

from dataclasses import asdict
import logging
import os
import re

from evals.answer_quality.files import read_rows, write_rows
from scripts.monitoring import RetrievedContext
from scripts.retrieval.rerank import RERANK_MODEL
from scripts.security_patterns import has_instruction_override, redact_pii

from .research_agent.runner import ask_local
from .investigator_agent.utils.triggers import (NO_ANSWER_OUTCOMES, automatic, live_folder, metric_findings,
                                                 no_answer, stated_gap)

logger = logging.getLogger(__name__)

# Diagnoses a second attempt can act on. The others blame the judge, the archive or nothing.
RETRY_STAGES = ("retrieval", "answer_citation")
RETRY_NOTE = "A review of an earlier attempt at this question suggests: "


def answer(graph, question, run, reference_answer=None, *, hint=None, retry_of=None):
    """Answer with the research graph and save the run for review. A declined question is not saved.

    A retry adds the investigator's hint to the agent's prompt. The saved question stays the user's own,
    so the judge grades the retry against the same question.
    """
    seen = RetrievedContext()
    prompt = f"{question}\n\n{RETRY_NOTE}{hint}" if hint else question
    response = ask_local(graph.with_config(callbacks=[seen]), prompt, run)
    if run.outcome == "security_decline":
        return asdict(response)
    row = {"id": response.run_id, "run_id": response.run_id, "question": redact_pii(question),
           "actual_answer": response.answer, "cited": asdict(response.cited) if response.cited else None,
           "expected_answer": redact_pii(reference_answer.strip()) if reference_answer else None,
           "answer_model": response.model, "outcome": run.outcome, "tool_calls": response.tool_calls,
           "context": list(seen.passages.values()),
           "coverage": run.coverage, "searches": run.searches, "model_contexts": seen.model_contexts, "model_calls": run.usage.model_calls,
           "rerank_calls": run.rerank_calls, "rerank_model": RERANK_MODEL}
    if retry_of:
        row.update(retry_of=retry_of, retry_hint=hint)
    write_rows(live_folder(response.run_id) / "answers.jsonl", [row])
    return asdict(response)


def grade(row, limits):
    from evals.answer_quality.metrics import CORRECTNESS_RUBRIC, make_metrics, test_case

    judge = os.getenv("RAG_EVAL_MODEL") or "gpt-6-luna"
    scored = {**row, "judge": judge, "judge_rubric": CORRECTNESS_RUBRIC, "reasons": {}}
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
    return {"metrics": metric_findings(scored, limits), "unavailable": scored["unavailable"],
            "no_answer": no_answer(scored), "stated_gap": stated_gap(scored)}


def investigate_failures(run_id, review, limits, agent=None):
    """Diagnose the failed metrics once. Scores stay saved if the investigation fails, so it can be retried."""
    folder = live_folder(run_id)
    try:
        record = automatic(folder, read_rows(folder / "scores.jsonl")[0], limits, agent=agent)
    except Exception as error:
        logger.warning("Investigation failed for %s (%s)", run_id, type(error).__name__)
        return {**review, "investigation_error": type(error).__name__}
    return {**review, "investigation": record} if record else review


NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"


def numbers(text):
    return {value.replace(",", "") for value in re.findall(NUMBER, text)}


def figures(text):
    """Numbers distinctive enough to be a copied value: decimals, percentages, and three or more digits
    other than a year. Months, edition numbers and years ("the 2025-12 edition") are not."""
    found = set()
    for match in re.finditer(NUMBER + r"(\s*%)?", text):
        value = match.group().rstrip(" %").replace(",", "")
        year = value.isdigit() and len(value) == 4 and 1900 <= int(value) <= 2099
        if match.group(1) or "." in value or (len(value) >= 3 and not year):
            found.add(value)
    return found


def repeats_reference(hint, row):
    """True when the hint quotes a figure from the grading reference that the question does not contain.

    The prompt forbids repeating the reference; this catches the plainest leak, a copied figure.
    """
    reference = row.get("expected_answer") or ""
    return bool(figures(hint) & (numbers(reference) - numbers(row["question"])))


def retry_request(run_id, investigation):
    """Return a screened hint for one more research attempt, or None when a retry would not help."""
    diagnosis = (investigation or {}).get("diagnosis") or {}
    hint = (diagnosis.get("retry_hint") or "").strip()
    path = live_folder(run_id) / "answers.jsonl"
    if diagnosis.get("stage") not in RETRY_STAGES or not hint or not path.is_file():
        return None
    row = read_rows(path)[0]
    if row.get("retry_of"):
        return None  # One retry per question.
    # The hint can echo the user's feedback, so it gets the same screening as a question.
    if has_instruction_override(hint) or repeats_reference(hint, row):
        logger.warning("Retry hint withheld for %s", run_id)
        return None
    return {"retry_of": run_id, "stage": diagnosis["stage"], "hint": redact_pii(hint),
            "first_answer": row["actual_answer"], "first_cited": row.get("cited")}


def saved_answer(run_id):
    """A saved run's answer as the graph returns it."""
    row = read_rows(live_folder(run_id) / "answers.jsonl")[0]
    return {"answer": row["actual_answer"], "cited": row.get("cited"), "run_id": row["run_id"], "model": row["answer_model"],
            "tool_calls": row.get("tool_calls") or []}


def retry_lost_the_answer(outcome, first_attempt):
    """True when the retry returned no answer although the first attempt had cited claims."""
    if outcome not in NO_ANSWER_OUTCOMES or not first_attempt:
        return False
    return read_rows(live_folder(first_attempt["run_id"]) / "answers.jsonl")[0]["outcome"] == "cited_answer"


def answer_again(graph, retry, run):
    """Ask the earlier question once more with the hint. The reference is kept for grading only."""
    earlier = read_rows(live_folder(retry["retry_of"]) / "answers.jsonl")[0]
    return answer(graph, earlier["question"], run, earlier.get("expected_answer"),
                  hint=retry["hint"], retry_of=retry["retry_of"])
