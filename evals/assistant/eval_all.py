"""Run the whole assistant on benchmark questions as a user would, then grade its first and final answers.

Each question goes through the same graph as Studio and the CLI: research, review, then investigation and one
retry when review flags the answer. Like an ordinary user question it carries no reference answer, so live review
can only check faithfulness and whether the agent answered at all. Afterwards the benchmark reference grades the
first answer and the final one with the correctness rubric, which shows what the review loop changed:

- rescued: the first answer failed, the retried answer passes
- degraded: the first answer passed, the retried answer fails
- worse: both fail, but the retried answer scores lower
- unneeded: the answer was investigated although it already passed
- missed: the answer failed but review let it through, so nothing was investigated

Live runs and results are saved under data/assistant-eval/<timestamp>/.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter

from dotenv import load_dotenv
from langsmith import tracing_context

from evals.answer_quality.files import CORRECTNESS_RUBRIC, ROOT, THRESHOLD, read_rows, write_rows
from evals.benchmarks.cases import SPLITS, load_cases
from evals.pacing import TRIAL_PACE, Pacer

# A score this close to the pass mark flips between runs, so it is scored three times and the median kept.
BORDERLINE = (0.6, 0.8)


def run_case(workflow, question, pacer):
    """One question through the graph. A retry is a second research run, so it takes a second pace slot."""
    pacer.wait()
    started = perf_counter()
    result = workflow.invoke({"question": question})
    if result.get("first_attempt"):
        pacer.wait()
    return result, perf_counter() - started


def evaluate(case, workflow, pacer, live_dir, make_metric):
    """Run and grade one question. A failure (a provider outage, a rate limit) is recorded and the run goes on."""
    try:
        # The same tracing boundary as Studio and the CLI.
        with tracing_context(enabled=False, parent=False):
            result, seconds = run_case(workflow, case["question"], pacer)
        return paired_row(case, result, seconds, live_dir, make_metric)
    except Exception as error:
        return {"id": case["id"], "error": type(error).__name__, "message": str(error)[:300]}


def saved_answer(live_dir, run_id):
    return read_rows(Path(live_dir) / run_id / "answers.jsonl")[0]


def grade(row, reference, make_metric):
    """Correctness against the benchmark reference: the median of three scores when the first is borderline."""
    from evals.answer_quality.metrics import test_case

    case = test_case({**row, "expected_answer": reference})
    scores, reasons = [], []
    for _ in range(3):
        metric = make_metric()
        metric.measure(case)
        scores.append(metric.score)
        reasons.append(metric.reason)
        if not BORDERLINE[0] <= scores[0] <= BORDERLINE[1]:
            break
    middle = median(scores)  # one of the scores: there are one or three of them
    return middle, reasons[scores.index(middle)], scores


def outcome(first_pass, final_pass, investigated, retried, first_score=None, final_score=None):
    if retried and not first_pass and final_pass:
        return "rescued"
    if retried and first_pass and not final_pass:
        return "degraded"
    if retried and not first_pass and not final_pass:
        if first_score is not None and final_score is not None and final_score < first_score:
            return "worse"
    if not first_pass and not investigated:
        return "missed"
    if investigated and first_pass:
        return "unneeded"
    return "unchanged"


def paired_row(case, result, seconds, live_dir, make_metric):
    """Grade the first and final answers of one question and say what the review loop did."""
    first = result.get("first_attempt")
    review = (first or {}).get("review") or result.get("review") or {}
    investigated = bool(first or review.get("investigation"))
    first_row = saved_answer(live_dir, first["run_id"] if first else result["run_id"])
    first_score, first_reason, first_scores = grade(first_row, case["expected_answer"], make_metric)
    if result["run_id"] != first_row["run_id"]:
        final_score, final_reason, final_scores = grade(saved_answer(live_dir, result["run_id"]), case["expected_answer"],
                                                        make_metric)
    else:
        final_score, final_reason, final_scores = first_score, first_reason, first_scores
    first_pass, final_pass = first_score >= THRESHOLD, final_score >= THRESHOLD
    diagnosis = ((first or {}).get("investigation") or review.get("investigation") or {}).get("diagnosis") or {}
    return {
        "id": case["id"], "question": case["question"], "answerability": case["answerability"],
        "first_run_id": first_row["run_id"], "final_run_id": result["run_id"],
        "first_outcome": first_row["outcome"], "investigated": investigated, "retried": bool(first),
        "trigger": ("no_answer" if review.get("no_answer") else "stated_gap" if review.get("stated_gap")
                    else "metric" if investigated else None),
        "diagnosis_stage": diagnosis.get("stage"), "retry_hint": (first or {}).get("hint"),
        "first_correctness": first_score, "final_correctness": final_score,
        "first_scores": first_scores, "final_scores": final_scores,
        "first_reason": first_reason, "final_reason": final_reason,
        "result": outcome(first_pass, final_pass, investigated, bool(first), first_score, final_score),
        "kept_first": bool(result.get("kept_first")), "seconds": round(seconds, 1),
        # When the first answer was kept, the final run is the first one; the discarded retry is recorded here.
        "discarded_retry_run_id": (result.get("kept_first") or {}).get("retry_run_id"),
        "retry_error": (result.get("kept_first") or {}).get("retry_error"),
        "judge_rubric": CORRECTNESS_RUBRIC,
    }


def summarize(rows):
    errors = [r for r in rows if r.get("error")]
    rows = [r for r in rows if not r.get("error")]
    count = lambda key, value=True: sum(r[key] == value for r in rows)  # noqa: E731
    return {
        "questions": len(rows), "errors": len(errors),
        "first_pass": sum(r["first_correctness"] >= THRESHOLD for r in rows),
        "final_pass": sum(r["final_correctness"] >= THRESHOLD for r in rows),
        "investigated": count("investigated"), "retried": count("retried"),
        **{name: count("result", name) for name in ("rescued", "degraded", "worse", "unneeded", "missed", "unchanged")},
        "kept_first": count("kept_first"),
        "seconds_without_retry": round(sum(r["seconds"] for r in rows if not r["retried"]), 1),
        "seconds_with_retry": round(sum(r["seconds"] for r in rows if r["retried"]), 1),
    }


def main():
    parser = argparse.ArgumentParser(prog="uv run --group eval python -m evals.assistant", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=("pilot", *SPLITS), default="development")
    parser.add_argument("--case", help="Run benchmark cases by ID, comma-separated")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between research runs (default: {TRIAL_PACE:g}, for a Cohere trial key)")
    parser.add_argument("--workers", type=int, default=1,
                        help="Questions run at once, as threads sharing one index (default: 1; use more with a "
                             "production Cohere key and --pace 0)")
    parser.add_argument("--coverage-check", action="store_true",
                        help="Turn on the experimental coverage check (off by default, so the default agent is scored)")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    folder = ROOT / "data/assistant-eval" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    live_dir = folder / "live"
    # Keep this experiment's live runs out of the real live folder, and score the default agent unless asked.
    os.environ.update(RAG_LIVE_RUN_DIR=str(live_dir), RAG_COVERAGE_CHECK="on" if args.coverage_check else "off")

    from evals.answer_quality.metrics import make_metrics
    from evals.agent.common import eval_model
    from scripts.rag_assistant.graph import pipeline
    from scripts.rag_assistant.investigator_agent.agent import agent as investigator
    from scripts.rag_assistant.investigator_agent.utils.triggers import thresholds
    from scripts.rag_assistant.research_agent.agent import graph

    wanted = set(args.case.split(",")) if args.case else None
    cases = [c for c in load_cases(args.split) if wanted is None or c["id"] in wanted]
    if wanted and len(cases) != len(wanted):
        parser.error(f"Unknown case IDs in the {args.split} split: {sorted(wanted - {c['id'] for c in cases})}")
    make_metric = lambda: make_metrics(eval_model)["correctness"]  # noqa: E731
    workflow, pacer, rows = pipeline(graph, investigator), Pacer(args.pace), []
    print(f"Saving this experiment in {folder}", flush=True)
    # Threads share one copy of the vector index; separate processes would each load it into memory. Chroma's
    # first connection to a folder is not thread-safe, so open it here; later opens reuse this connection.
    from scripts.rag_assistant.research_agent.runner import local_collection
    index = local_collection()  # noqa: F841 (kept open for the threads)
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        running = [pool.submit(evaluate, case, workflow, pacer, live_dir, make_metric) for case in cases]
        for n, done in enumerate(as_completed(running), 1):
            rows.append(r := done.result())
            write_rows(folder / "results.jsonl", rows)  # saved after every question, so an interruption keeps the rest
            print(f"{n}/{len(cases)} {r['id']}: " + (f"error ({r['error']})" if r.get("error") else
                  f"{r['result']} ({r['first_correctness']:.2f} -> {r['final_correctness']:.2f}, {r['seconds']}s)"), flush=True)
    order = {case["id"]: n for n, case in enumerate(cases)}
    rows.sort(key=lambda row: order[row["id"]])
    write_rows(folder / "results.jsonl", rows)
    summary = {**summarize(rows), "split": args.split, "coverage_check": args.coverage_check, "thresholds": thresholds(), "judge": eval_model,
               "judge_rubric": CORRECTNESS_RUBRIC}
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))
