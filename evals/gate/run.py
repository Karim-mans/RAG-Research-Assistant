"""Run the visitor questions through the answering step and report outcome, wait, tokens and cost.

The gate measures what a visitor gets: run_question on the public index, so research only, with no review,
investigation or retry (those are the feedback path). Questions run one at a time. Nothing is graded against a
reference; the answers are read by hand. A run is paid (OpenAI and Cohere): ask before each one.

A run folder, data/gate-runs/<timestamp>/, holds answers.jsonl (every saved run), results.jsonl (one row per
question: outcome, seconds, each model call and search, tokens, estimated cost) and summary.json. A question that
raised (a timeout, a provider failure) is an error, listed apart and left out of wait and cost; rerun the errors
alone with --rerun-errors FOLDER. The run also writes review.md, the sheet to mark by hand; --verdict FOLDER
reads the filled sheet and saves verdict.json, pass or fail against the bar (see review.py).
"""

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
from statistics import median
import traceback

from evals.gate import review
from evals.pacing import TRIAL_PACE, Pacer
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.question_checks import REFUSED_OUTCOMES
from scripts.rag_assistant.research_agent.utils.run_figures import cost, steps, tokens
from scripts.rag_assistant.research_agent.utils.saved_run import read_rows, read_saved_runs, write_rows, write_saved_runs

# The visitor question set: a JSON list of questions, each with an id and a question, and optionally a `reply`:
# what the visitor answers if the assistant asks a clarifying question (needs_detail), sent once to continue.
QUESTIONS = ROOT / "evals/benchmarks/visitor.json"
RUNS = ROOT / "data/gate-runs"
# What a visitor sees, by the saved run's outcome; an evidence gap is a cited answer with a gap line.
# A clarifying question (needs_detail) is its own outcome: not a refusal, and not an answer.
OUTCOMES = ("cited_answer", "evidence_gap", "refusal", "citation_failure", "needs_detail", "error")
# A question declined before any model call (too long, or an override) reads as a refusal to the visitor. Any other
# outcome without an answer (an empty or missing index) is a setup failure, so it counts as an error and is rerun.
REFUSALS = {"insufficient_evidence", *REFUSED_OUTCOMES}
# The target for a plain answer: a median wait under 30 seconds.
TARGET_SECONDS = 30
# What a run was asked to do, kept in its summary. as_of is the date the agent was told was today.
SETTINGS = ("questions", "index", "pace", "as_of")


def outcome_of(saved):
    if saved.outcome == "cited_answer" and (saved.cited or {}).get("gap"):
        return "evidence_gap"
    if saved.outcome in REFUSALS:
        return "refusal"
    return saved.outcome if saved.outcome in OUTCOMES else "error"


def question_row(case, saved, asking=None):
    """One question's row; `asking` is the run that asked a clarifying question before `saved` answered the reply,
    whose wait, steps and model calls count toward the question's."""
    runs = [asking, saved] if asking else [saved]
    calls, outcome = [c for run in runs for c in run.model_call_log or []], outcome_of(saved)
    seconds = [run.elapsed_seconds for run in runs]
    row = {"id": case["id"], "question": case["question"], "run_id": saved.run_id, "outcome": outcome,
           "seconds": None if None in seconds else round(sum(seconds), 3),
           "steps": [step for run in runs for step in steps(run)], "tokens": tokens(calls), "cost_usd": cost(calls)}
    if asking:
        row.update(asked_for=asking.detail_kind, reply=case["reply"], clarifying_run_id=asking.run_id)
    return {**row, "error": saved.outcome} if outcome == "error" else row


def error_row(case, error):
    """A question that raised (a timeout, a provider failure): not an outcome of the assistant, so rerun it."""
    # The last frames say where it failed, as in the assistant evaluation.
    where = "".join(traceback.format_tb(error.__traceback__)[-3:])[-1200:]
    # The reply is kept, so a rerun continues the question with it again.
    reply = {"reply": case["reply"]} if case.get("reply") else {}
    return {"id": case["id"], "question": case["question"], **reply, "run_id": getattr(error, "run_id", None),
            "outcome": "error", "error": type(error).__name__, "message": str(error)[:300], "where": where}


def _median(values):
    values = [v for v in values if v is not None]
    return round(median(values), 3) if values else None


def waits(rows):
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
            # Questions that got a clarifying question and were continued with their reply.
            "clarified": [r["id"] for r in rows if r.get("asked_for")],
            "wait": waits(rows),
            "tokens": {key: sum(r["tokens"][key] for r in rows) for key in ("input", "cached", "output")},
            "cost": {"total_usd": round(sum(priced), 6), "median_usd": _median(priced),
                     "not_estimated": [r["id"] for r in rows if r["cost_usd"] is None]}}


def ask(case, answer):
    """One question: its row, and its saved runs (none if it raised).

    A question that gets a clarifying question is continued once with the case's `reply`, when it has one.
    """
    runs = []
    try:
        runs.append(answer(case["question"]))
        runs[0].id = case["id"]  # the question's ID, as in every evaluation's saved runs
        if runs[0].outcome == "needs_detail" and case.get("reply"):
            runs.append(answer(case["question"], detail=case["reply"]))
            runs[1].id = case["id"]
    except Exception as error:
        return error_row(case, error), runs
    asking = runs[0] if len(runs) == 2 else None
    return question_row(case, runs[-1], asking), runs


def save(folder, runs, rows, settings):
    """Write the saved runs, the rows, the review sheet and the summary; called after every question, so an interruption keeps the rest."""
    if runs:  # a saved-runs file is never empty: its reader refuses one
        write_saved_runs(folder / "answers.jsonl", runs)
    write_rows(folder / "results.jsonl", rows)
    review.write_sheet(folder / review.SHEET, rows, runs)
    summary = {**summarize(rows), **settings}
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def read_summary(folder):
    return json.loads((folder / "summary.json").read_text())


def run_gate(cases, folder, answer, settings=None):
    """Ask each question in turn, keeping every saved run, a row per question and the summary in folder.

    settings (the question file, index, pace and date) are saved in the summary, where a rerun of the errors reads them.
    """
    runs, rows = [], []
    for n, case in enumerate(cases, 1):
        row, saved = ask(case, answer)
        rows.append(row)
        runs += saved
        summary = save(folder, runs, rows, settings or {})
        print(f"{n}/{len(cases)} {row['id']}: {row['outcome']}" + (f" ({row['seconds']}s)" if "seconds" in row else ""), flush=True)
    return summary


def rerun_errors(folder, answer):
    """Ask again only the questions that errored, replacing their rows; every other row and saved run is kept."""
    rows = read_rows(folder / "results.jsonl")
    if (folder / review.SHEET).is_file():  # a mark the sheet does not know stops the rerun before anything is paid
        review.read_sheet(folder / review.SHEET)
    runs = read_saved_runs(folder / "answers.jsonl") if (folder / "answers.jsonl").is_file() else []
    summary = read_summary(folder)
    settings = {key: summary[key] for key in SETTINGS if key in summary}
    for n, old in enumerate(rows):
        if old["outcome"] == "error":
            rows[n], saved = ask(old, answer)
            runs += saved
            summary = save(folder, runs, rows, settings)
            print(f"{old['id']}: {rows[n]['outcome']}", flush=True)  # noqa: PLR1736 - rows[n] is the new row
    return summary


def answerer(parser, index_name, pace, as_of):
    """run_question on the named index, the way the public site will call it, with its collection opened once, on
    the given date (YYYY-MM-DD) as today."""
    from dotenv import load_dotenv
    from langsmith import tracing_context

    from scripts.rag_assistant.research_agent.runner import local_collection, run_question
    from scripts.retrieval.index import named_index

    load_dotenv(ROOT / ".env")
    try:
        index = named_index(index_name)
    except KeyError as error:  # the public index until it is built and registered
        parser.error(error.args[0])
    collection, pacer = local_collection(index), Pacer(pace)

    def answer(question, detail=None):
        pacer.wait()
        with tracing_context(enabled=False, parent=False):
            return run_question(question, index=index, collection=collection, as_of=as_of, detail=detail)
    return answer


def main():
    parser = argparse.ArgumentParser(prog="uv run python -m evals.gate", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=Path, default=QUESTIONS, help="The question file (default: the visitor set)")
    parser.add_argument("--case", help="Run only these question IDs, comma-separated")
    parser.add_argument("--index", default="public", help="The named index to answer from (default: public)")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between questions (default: {TRIAL_PACE:g}, for a Cohere trial key)")
    parser.add_argument("--as-of", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="The date the agent is told is today (default: today)")
    parser.add_argument("--rerun-errors", type=Path, metavar="FOLDER",
                        help="Ask again only the questions that errored in this run folder")
    parser.add_argument("--verdict", type=Path, metavar="FOLDER",
                        help="Read the filled review sheet in this run folder and save the verdict (no API calls)")
    args = parser.parse_args()
    if args.verdict:
        try:
            summary = review.save_verdict(args.verdict)
        except (OSError, ValueError) as error:  # no run or sheet there, or a mark or cause the sheet does not know
            parser.error(str(error))
    elif args.rerun_errors:
        # The errors are answered from the index the run used and on its date, whatever --index and --as-of say. A
        # run saved before the date was kept is rerun on today's.
        earlier = read_summary(args.rerun_errors)
        index, as_of = earlier.get("index", args.index), earlier.get("as_of", date.today().isoformat())
        try:
            summary = rerun_errors(args.rerun_errors, answerer(parser, index, args.pace, as_of))
        except ValueError as error:  # a mark or cause the sheet does not know: fix it, then rerun
            parser.error(str(error))
    else:
        cases = json.loads(args.questions.read_text())
        if args.case:
            wanted = set(args.case.split(","))
            cases = [c for c in cases if c["id"] in wanted]
            if len(cases) != len(wanted):
                parser.error(f"Unknown question IDs: {sorted(wanted - {c['id'] for c in cases})}")
        as_of = (args.as_of or date.today()).isoformat()
        answer = answerer(parser, args.index, args.pace, as_of)
        folder = RUNS / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        print(f"Saving this gate run in {folder}", flush=True)
        folder.mkdir(parents=True)
        settings = {"questions": str(args.questions), "index": args.index, "pace": args.pace, "as_of": as_of}
        summary = run_gate(cases, folder, answer, settings)
    print(json.dumps(summary, indent=2))
