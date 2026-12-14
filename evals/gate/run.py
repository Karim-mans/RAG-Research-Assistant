"""Run the visitor questions through the answering step and report outcome, wait, tokens and cost.

The gate measures what a visitor gets: run_question on the public index, so research only, with no review,
investigation or retry (those are the feedback path). Questions run one at a time. Nothing is graded against a
reference; Karim reads the answers. A run is paid (OpenAI and Cohere): ask before each one.

A run folder, data/gate-runs/<timestamp>/, holds answers.jsonl (every saved run), results.jsonl (one row per
question: outcome, seconds, each model call and search, tokens, estimated cost) and summary.json. A question that
raised (a timeout, a provider failure) is an error, listed apart and left out of wait and cost; rerun the errors
alone with --rerun-errors FOLDER.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import median

from evals.pacing import TRIAL_PACE, Pacer
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.saved_run import read_rows, read_saved_runs, write_rows, write_saved_runs

# The visitor question set (ticket 04): a JSON list of questions, each with an id and a question.
QUESTIONS = ROOT / "evals/benchmarks/visitor.json"
RUNS = ROOT / "data/gate-runs"
# What a visitor sees, by the saved run's outcome; an evidence gap is a cited answer with a gap line.
OUTCOMES = ("cited_answer", "evidence_gap", "refusal", "citation_failure", "error")
REFUSALS = {"insufficient_evidence"}
# Karim's target for a plain answer: a median wait under 30 seconds.
TARGET_SECONDS = 30
# Dollars per million tokens (input, cached input, output), from third-party trackers on 2026-12-14; check them
# against the bills. Cohere reranks and query embeddings are not priced here.
PRICES = {"gpt-6-luna": (0.10, 0.01, 0.50)}


def outcome_of(saved):
    if saved.outcome == "cited_answer" and (saved.cited or {}).get("gap"):
        return "evidence_gap"
    if saved.outcome in REFUSALS:
        return "refusal"
    return saved.outcome


def steps(saved):
    """Each model call, then each search, with its seconds. The saved run keeps the two kinds apart, not their order."""
    calls = [{"step": "model", "seconds": c["seconds"], "model": c["model"]} for c in saved.model_call_log or []]
    searches = [{"step": "search", **log["seconds"]} for log in (saved.searches or {}).values() if log.get("seconds")]
    return calls + [{"step": s["step"], "seconds": s["total"], "keyword": s["keyword"], "vector": s["vector"],
                     "rerank": s["rerank"]} for s in searches]


def tokens(calls):
    return {"input": sum(c["input_tokens"] or 0 for c in calls), "cached": sum(c["cached_tokens"] or 0 for c in calls),
            "output": sum(c["output_tokens"] or 0 for c in calls)}


def cost(calls):
    """Dollars for the model calls, or None when a call's model has no price or its tokens were not reported."""
    total = 0.0
    for c in calls:
        if c["model"] not in PRICES or c["input_tokens"] is None or c["output_tokens"] is None:
            return None
        inputs, cached, outputs = PRICES[c["model"]]
        hit = c["cached_tokens"] or 0
        total += ((c["input_tokens"] - hit) * inputs + hit * cached + c["output_tokens"] * outputs) / 1_000_000
    return round(total, 6)


def question_row(case, saved):
    calls = saved.model_call_log or []
    return {"id": case["id"], "question": case["question"], "run_id": saved.run_id, "outcome": outcome_of(saved),
            "seconds": saved.elapsed_seconds, "steps": steps(saved), "tokens": tokens(calls), "cost_usd": cost(calls)}


def error_row(case, error):
    """A question that raised (a timeout, a provider failure): not an outcome of the assistant, so rerun it."""
    return {"id": case["id"], "question": case["question"], "run_id": getattr(error, "run_id", None),
            "outcome": "error", "error": type(error).__name__, "message": str(error)[:300]}


def _median(values):
    values = [v for v in values if v is not None]
    return round(median(values), 3) if values else None


def wait(rows):
    middle = _median(r["seconds"] for r in rows)
    step_seconds = lambda kind: [s["seconds"] for r in rows for s in r["steps"] if s["step"] == kind]  # noqa: E731
    return {"median_seconds": middle, "target_seconds": TARGET_SECONDS,
            "median_under_target": middle is not None and middle < TARGET_SECONDS,
            "over_target": [r["id"] for r in rows if (r["seconds"] or 0) >= TARGET_SECONDS],
            "median_model_call_seconds": _median(step_seconds("model")),
            "median_search_seconds": _median(step_seconds("search"))}


def summarize(rows):
    errors = [r["id"] for r in rows if r["outcome"] == "error"]
    counts = {name: sum(r["outcome"] == name for r in rows) for name in OUTCOMES}
    rows = [r for r in rows if r["outcome"] != "error"]
    priced = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    return {"questions": len(rows) + len(errors), "answered": len(rows), "outcomes": counts, "errors": errors,
            "wait": wait(rows),
            "tokens": {key: sum(r["tokens"][key] for r in rows) for key in ("input", "cached", "output")},
            "cost": {"total_usd": round(sum(priced), 6), "median_usd": _median(priced),
                     "not_estimated": [r["id"] for r in rows if r["cost_usd"] is None]}}


def ask(case, answer):
    """One question: its row, and its saved run unless it raised."""
    try:
        saved = answer(case["question"])
    except Exception as error:
        return error_row(case, error), None
    saved.id = case["id"]  # the question's ID, as in every evaluation's saved runs
    return question_row(case, saved), saved


def save(folder, runs, rows):
    """Write the saved runs, the rows and the summary; called after every question, so an interruption keeps the rest."""
    if runs:  # a saved-runs file is never empty: its reader refuses one
        write_saved_runs(folder / "answers.jsonl", runs)
    write_rows(folder / "results.jsonl", rows)
    summary = summarize(rows)
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def read_summary(folder):
    return json.loads((folder / "summary.json").read_text())


def run_gate(cases, folder, answer):
    """Ask each question in turn, keeping every saved run, a row per question and the summary in folder."""
    runs, rows = [], []
    for n, case in enumerate(cases, 1):
        row, saved = ask(case, answer)
        rows.append(row)
        runs += [saved] if saved else []
        summary = save(folder, runs, rows)
        print(f"{n}/{len(cases)} {row['id']}: {row['outcome']}" + (f" ({row['seconds']}s)" if saved else ""), flush=True)
    return summary


def rerun_errors(folder, answer):
    """Ask again only the questions that errored, replacing their rows; every other row and saved run is kept."""
    rows = read_rows(folder / "results.jsonl")
    runs = read_saved_runs(folder / "answers.jsonl") if (folder / "answers.jsonl").is_file() else []
    summary = read_summary(folder)
    for n, old in enumerate(rows):
        if old["outcome"] == "error":
            rows[n], saved = ask(old, answer)
            runs += [saved] if saved else []
            summary = save(folder, runs, rows)
            print(f"{old['id']}: {rows[n]['outcome']}", flush=True)
    return summary


def answerer(index_name, pace):
    """run_question on the named index, the way the public site will call it, with its collection opened once."""
    from dotenv import load_dotenv
    from langsmith import tracing_context

    from scripts.rag_assistant.research_agent.runner import local_collection, run_question
    from scripts.retrieval.index import named_index

    load_dotenv(ROOT / ".env")
    index = named_index(index_name)
    collection, pacer = local_collection(index), Pacer(pace)

    def answer(question):
        pacer.wait()
        with tracing_context(enabled=False, parent=False):
            return run_question(question, index=index, collection=collection)
    return answer


def main():
    parser = argparse.ArgumentParser(prog="uv run python -m evals.gate", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=Path, default=QUESTIONS, help="The question file (default: the visitor set)")
    parser.add_argument("--case", help="Run only these question IDs, comma-separated")
    parser.add_argument("--index", default="public", help="The named index to answer from (default: public)")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between questions (default: {TRIAL_PACE:g}, for a Cohere trial key)")
    parser.add_argument("--rerun-errors", type=Path, metavar="FOLDER",
                        help="Ask again only the questions that errored in this run folder")
    args = parser.parse_args()
    try:
        answer = answerer(args.index, args.pace)
    except KeyError as error:
        parser.error(error.args[0])
    if args.rerun_errors:
        summary = rerun_errors(args.rerun_errors, answer)
    else:
        cases = json.loads(args.questions.read_text())
        if args.case:
            wanted = set(args.case.split(","))
            cases = [c for c in cases if c["id"] in wanted]
            if len(cases) != len(wanted):
                parser.error(f"Unknown question IDs: {sorted(wanted - {c['id'] for c in cases})}")
        folder = RUNS / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        print(f"Saving this gate run in {folder}", flush=True)
        folder.mkdir(parents=True)
        (folder / "settings.json").write_text(json.dumps(
            {"questions": str(args.questions), "index": args.index, "pace": args.pace}, indent=2) + "\n")
        summary = run_gate(cases, folder, answer)
    print(json.dumps(summary, indent=2))
