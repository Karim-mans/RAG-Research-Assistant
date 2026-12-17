"""The steps of a reviewed live query: answer, grade the configured metrics, investigate a failure,
and answer once more when the investigator says where to look.

The rag_assistant graph in graph.py runs these as its research, review and investigate nodes. Where they read
and save runs is a run location (`LiveRuns` by default); the public site's API passes its own run store.
"""

from dataclasses import replace
import logging
import os
import re

from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import saved_index
from scripts.security_patterns import has_instruction_override, redact_pii

from .research_agent.runner import run_question
from .research_agent.utils.question_checks import REFUSED_OUTCOMES
from .research_agent.utils.saved_run import read_rows, read_saved_runs, write_rows, write_saved_runs
from .investigator_agent.utils.triggers import (NO_ANSWER_OUTCOMES, automatic, live_folder, metric_findings,
                                                 no_answer, resolve_folder, stated_gap)

logger = logging.getLogger(__name__)

# Diagnoses a second attempt can act on. The others blame the judge, the archive or nothing.
RETRY_STAGES = ("retrieval", "answer_citation")


class LiveRuns:
    """Where the CLI and Studio keep runs: a folder per run under RAG_LIVE_RUN_DIR (data/answer-eval/live by default).

    A run location answers four things: does it hold a run, load it, save one, and the folder where the investigator
    reads a run and keeps its scores and diagnoses. The API's run store (api/store.py) is the other location.
    """

    def has(self, run_id):
        return (live_folder(run_id) / "answers.jsonl").is_file()

    def load(self, run_id):
        return read_saved_runs(live_folder(run_id) / "answers.jsonl")[0]

    def save(self, run):
        write_saved_runs(live_folder(run.run_id) / "answers.jsonl", [run])

    def folder(self, run_id):
        # A live run's folder; for an evaluation run's ID, the evaluation folder, where feedback has always looked.
        return resolve_folder(run_id)


LIVE = LiveRuns()


def answer(graph, question, reference_answer=None, *, hint=None, retry_of=None, index=None, runs=LIVE, ask=None,
           as_of=None, cutoff=None, figures=None):
    """Answer with the research graph on an index (the full one by default) and save the run for review.
    A declined question is not saved; one answered with a clarifying question is.

    A retry adds the investigator's hint to the agent's prompt and escalates to the stronger model when one is
    set. The saved question stays the user's own, so the judge grades the retry against the same question.
    `as_of` is the date the run assumes as today (None: the pinned date or today; see run_question). `cutoff`
    (YYYY-MM-DD) limits every search to documents published on or before it; the saved run records it. `figures`
    are checked figures handed in to an investigation of a forecast change (see run_question).
    `ask` answers in place of run_question (the API passes its open collection and progress callbacks).
    """
    # Without a cutoff the call is the one it always was.
    limit = {"filters": SearchFilters(published_through=cutoff)} if cutoff else {}
    if figures:
        limit["figures"] = figures
    saved = (ask or run_question)(question, hint=hint, graph=graph, index=index, escalate=retry_of is not None,
                                  as_of=as_of, **limit)
    # Not UNANSWERED_OUTCOMES: a clarifying question is saved, though the graph does not review it.
    if saved.outcome in REFUSED_OUTCOMES:
        return saved
    saved = replace(saved, question=redact_pii(question),
                    expected_answer=redact_pii(reference_answer.strip()) if reference_answer else None)
    if retry_of:
        saved = replace(saved, retry_of=retry_of, retry_hint=hint)
    runs.save(saved)
    return saved


def grade(row, limits):
    from evals.answer_quality.files import CORRECTNESS_RUBRIC

    judge = os.getenv("RAG_EVAL_MODEL") or "gpt-6-luna"
    scored = {**row, "judge": judge, "judge_rubric": CORRECTNESS_RUBRIC, "reasons": {}}
    unavailable = {}
    applicable = dict(limits)
    if not row.get("expected_answer") and "correctness" in applicable:
        del applicable["correctness"]
        unavailable["correctness"] = "A reference answer is required."
    if applicable:
        # DeepEval is imported only to grade: with no thresholds (the public site's retry) nothing loads it.
        from evals.answer_quality.metrics import make_metrics, test_case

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


def review(run_id, limits, runs=LIVE):
    """Grade a saved answer against the thresholds. A failure here still leaves the answer usable."""
    try:
        folder = runs.folder(run_id)
        scored = grade(runs.load(run_id).to_row(), limits)
        write_rows(folder / "scores.jsonl", [scored])
    except Exception as error:
        logger.warning("Post-answer review failed for %s (%s)", run_id, type(error).__name__)
        return {"status": "review_error", "error": type(error).__name__,
                "detail": "The answer was saved. You can submit feedback using the run ID."}
    return {"metrics": metric_findings(scored, limits), "unavailable": scored["unavailable"],
            "no_answer": no_answer(scored), "stated_gap": stated_gap(scored)}


def investigate_failures(run_id, review, limits, agent=None, index=None, runs=LIVE):
    """Diagnose the failed metrics once. Scores stay saved if the investigation fails, so it can be retried."""
    try:
        folder = runs.folder(run_id)
        record = automatic(folder, read_rows(folder / "scores.jsonl")[0], limits, agent=agent, index=index)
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


def retry_request(run_id, investigation, runs=LIVE):
    """Return a screened hint for one more research attempt, or None when a retry would not help."""
    diagnosis = (investigation or {}).get("diagnosis") or {}
    hint = (diagnosis.get("retry_hint") or "").strip()
    if diagnosis.get("stage") not in RETRY_STAGES or not hint or not runs.has(run_id):
        return None
    saved = runs.load(run_id)
    if saved.retry_of:
        return None  # One retry per question.
    # The hint can echo the user's feedback, so it gets the same screening as a question.
    if has_instruction_override(hint) or repeats_reference(hint, saved.to_row()):
        logger.warning("Retry hint withheld for %s", run_id)
        return None
    return {"retry_of": run_id, "stage": diagnosis["stage"], "hint": redact_pii(hint),
            "first_answer": saved.actual_answer, "first_cited": saved.cited}


def saved_answer(run_id, runs=LIVE):
    """A saved run's answer as the graph returns it."""
    return runs.load(run_id).graph_result()


def retry_lost_the_answer(outcome, first_attempt, runs=LIVE):
    """True when the retry returned no answer although the first attempt had cited claims."""
    if outcome not in NO_ANSWER_OUTCOMES or not first_attempt:
        return False
    return runs.load(first_attempt["run_id"]).outcome == "cited_answer"


def answer_again(graph, retry, index=None, runs=LIVE, ask=None):
    """Ask the earlier question once more with the hint, on the given index or else the earlier run's own, and on
    its date, within its cutoff and with its checked figures, so "latest" means the same edition in both and no later document is searched.
    The reference is kept for grading only."""
    earlier = runs.load(retry["retry_of"])
    return answer(graph, earlier.question, earlier.expected_answer, hint=retry["hint"], retry_of=retry["retry_of"],
                  index=index or saved_index(earlier.to_row()), runs=runs, ask=ask, as_of=earlier.as_of,
                  cutoff=earlier.cutoff, figures=earlier.figures)
