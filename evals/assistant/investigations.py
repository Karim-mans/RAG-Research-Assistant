"""Score "investigate this change" on the benchmark's investigation cases, with a leakage check on every case.

Each case (evals/benchmarks/investigations.json) is one forecast change. It runs as the API runs an investigation:
the prepared question and the two checked figures from the forecast values table, searches limited to documents
published on or before the cutoff, and the cutoff as the day the run takes as today. Unlike the API it then goes
through the whole assistant, research, review and one investigation and retry when review flags the answer, so the
check covers those paths too.

A case passes when its final answer is correct against the reference explanation (the correctness rubric, at the
answer evaluation's threshold), nothing a model saw was published after the cutoff and all of it was recorded
(leakage.py). For a case the archive cannot explain, the answer must also say so with an evidence gap, or be a refusal,
which counts as correct without the judge since it invents no cause. Alongside:

- evidence_cited: the share of the reference's evidence passages the final answer cites (None for a gap case)
- evidence_seen: the share shown to the research agent in any attempt
- misleading_cited: passages the case marks as relevant-looking but not the explanation, that the answer cites
"""

import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
from statistics import mean
import sys

from dotenv import load_dotenv
from langsmith import tracing_context

from evals.answer_quality.files import CORRECTNESS_RUBRIC, THRESHOLD
from evals.assistant.eval_all import grade
from evals.assistant.facts_seen import base_ref
from evals.benchmarks.investigations import check_all, edition_releases, load_investigation_cases, read_only
from evals.pacing import TRIAL_PACE, Pacer
from scripts.forecasts.investigation import Change, NotInvestigable, prepare
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.models import set_as_of, set_escalation_model, set_scope_check
from scripts.rag_assistant.research_agent.utils.saved_run import read_saved_runs, write_rows
from scripts.retrieval.index import INDEXES, named_index
from scripts.retrieval.refs import passage_ref

from .leakage import Catalog, Recorder, leaks, unrecorded


class CaseMismatch(ValueError):
    """The archive does not give the case's change as the case states it (its cutoff)."""


def case_runs(result):
    """The case's run IDs from the graph's result: the first, the final, every run a model was given evidence in
    (a retry whose answer was discarded included) and the investigated ones, one whose investigation failed included."""
    first, kept = result.get("first_attempt"), result.get("kept_first")
    review = result.get("review") or {}
    first_id = first["run_id"] if first else result["run_id"]
    # A retry that raised may not name its run.
    every = list(dict.fromkeys([first_id, result["run_id"], *([kept["retry_run_id"] or "failed retry"] if kept else [])]))
    investigated = [first_id] if first or "investigation" in review or "investigation_error" in review else []
    return first_id, result["run_id"], every, investigated


def cited_refs(saved):
    cited = saved.cited_answer()
    return {base_ref(c["ref"]) for claim in (cited.claims if cited else []) for c in claim["citations"]}


def share(wanted, found):
    return round(len(wanted & found) / len(wanted), 3) if wanted else None


def score_case(case, result, runs, lookups, catalog, make_metric):
    """One case's row. result is the graph's result, runs the saved runs by ID (None for one that was not saved),
    lookups what the investigator's tools returned by investigated run (leakage.Recorder.lookups), catalog the
    publication dates to check against."""
    first_id, final_id, every, investigated = case_runs(result)
    runs, final = {run_id: runs[run_id] for run_id in every}, runs[final_id]
    # Checked before grading, so a judge that fails does not lose the check.
    leakage = {"leaks": leaks(case["cutoff"], runs, lookups, catalog), "unrecorded": unrecorded(runs, lookups)}
    refused = final.outcome == "insufficient_evidence"
    gap_case = case["expected"] == "evidence_gap"
    if gap_case and refused:
        # A refusal invents no cause. Its fixed text says nothing about the change, so the judge would fail it.
        correct, correctness, reason, scores = True, None, "Refused, as the archive holds no explanation.", []
    else:
        try:
            correctness, reason, scores = grade(final, case["explanation"], make_metric)
        except Exception as error:
            return {"id": case["id"], "error": type(error).__name__, "message": str(error)[:300], **leakage}
        correct = correctness >= THRESHOLD
    answer = final.cited_answer()
    says_unexplained = refused or bool(answer and answer.gap)
    reference = {passage_ref(item["passage_id"]) for item in case["evidence"]}
    misleading = {passage_ref(item["passage_id"]) for item in case.get("misleading", [])}
    # A table passage a citation was moved to is saved with the run but was not shown to the model.
    shown = {base_ref(ref) for run in runs.values() if run for ref, passage in run.passages().items()
             if passage.get("shown_to_model", True)}
    cited = cited_refs(final)
    passed = correct and not any(leakage.values()) and (says_unexplained or not gap_case)
    return {"id": case["id"], "kind": case["kind"], "expected": case["expected"], "cutoff": case["cutoff"],
            "first_run_id": first_id, "final_run_id": final_id, "investigated": bool(investigated),
            "retried": bool(result.get("first_attempt")), "kept_first": bool(result.get("kept_first")),
            "outcome": final.outcome, "passed": passed, "correct": correct, "correctness": correctness,
            "scores": scores, "reason": reason, "says_unexplained": says_unexplained,
            "evidence_cited": share(reference, cited), "evidence_seen": share(reference, shown),
            "misleading_cited": sorted(misleading & cited), **leakage, "judge_rubric": CORRECTNESS_RUBRIC}


def run_case(case, db, workflow, recorder, live_dir, catalog, make_metric):
    """Investigate one case through the workflow (the assistant graph, its investigator wrapped in recorder) and
    score it. The question, figures and cutoff are prepared from the archive's forecast values table as the API
    prepares them; a case the archive does not give as written is recorded as an error without a run. Runs one case
    at a time: the day the run takes as today is pinned for the process."""
    try:
        investigation = prepare(db, Change(case["series_id"], case["target_period"], case["kind"],
                                           case["from_edition"], case["to_edition"]))
        if investigation.cutoff != case["cutoff"]:
            raise CaseMismatch(f"The archive's cutoff is {investigation.cutoff}, the case's {case['cutoff']}.")
    except (NotInvestigable, CaseMismatch) as error:
        return {"id": case["id"], "error": type(error).__name__, "message": str(error), "leaks": [],
                "unrecorded": []}
    set_as_of(date.fromisoformat(investigation.cutoff))
    result = workflow.invoke({"question": investigation.question, "cutoff": investigation.cutoff,
                              "figures": list(investigation.figures)})
    _, _, every, investigated = case_runs(result)
    files = {run_id: Path(live_dir) / run_id / "answers.jsonl" for run_id in every}
    runs = {run_id: read_saved_runs(path)[0] if path.is_file() else None for run_id, path in files.items()}
    if runs[result["run_id"]] is None:  # the graph does not save a question it declined
        return {"id": case["id"], "error": "NotAnswered", "message": result.get("answer") or "",
                "leaks": [], "unrecorded": [f"run {result['run_id']}"]}
    return score_case(case, result, runs, recorder.lookups(investigated), catalog, make_metric)


def read_catalog(corpus, archive):
    """The publication dates the leakage check trusts: each snapshot's from the passage corpus, each STEO edition's
    release from the archive."""
    published = dict(corpus.execute("SELECT snapshot_id, published_on FROM releases"))
    return Catalog(published, edition_releases(archive))


def summarize(rows):
    errors = [r for r in rows if r.get("error")]
    leakage = {"cases_with_leaks": sum(bool(r["leaks"]) for r in rows),
               "cases_not_fully_recorded": sum(bool(r["unrecorded"]) for r in rows)}
    rows = [r for r in rows if not r.get("error")]
    by = lambda key: {value: {"cases": sum(r[key] == value for r in rows),  # noqa: E731
                              "passed": sum(r["passed"] for r in rows if r[key] == value)}
                      for value in sorted({r[key] for r in rows})}
    cited = [r["evidence_cited"] for r in rows if r["evidence_cited"] is not None]
    return {"cases": len(rows), "errors": len(errors), "passed": sum(r["passed"] for r in rows),
            "correct": sum(r["correct"] for r in rows), **leakage,
            "by_expected": by("expected"), "by_kind": by("kind"),
            "mean_evidence_cited": round(mean(cited), 3) if cited else None,
            "misleading_cited": sum(bool(r["misleading_cited"]) for r in rows),
            "investigated": sum(r["investigated"] for r in rows), "retried": sum(r["retried"] for r in rows)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="uv run python -m evals.assistant.investigations", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive", type=Path, default=ROOT / "data/eia.sqlite3",
                        help="an archive with the forecast values table built")
    parser.add_argument("--corpus", type=Path, default=ROOT / "data/eia.passages.sqlite3",
                        help="the passage corpus whose publication dates the leakage check trusts")
    parser.add_argument("--case", help="Run these case IDs, comma-separated (default: all)")
    parser.add_argument("--index", choices=sorted(INDEXES), help="Answer on this named index (default: the full one)")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between research runs (default: {TRIAL_PACE:g}, for a Cohere trial key)")
    args = parser.parse_args(argv)
    cases = load_investigation_cases()
    wanted = set(args.case.split(",")) if args.case else None
    if wanted and wanted - {c["id"] for c in cases}:
        parser.error(f"Unknown case IDs: {sorted(wanted - {c['id'] for c in cases})}")
    cases = [c for c in cases if wanted is None or c["id"] in wanted]
    with read_only(args.corpus) as corpus, read_only(args.archive) as archive:
        # The cases are checked first, offline: a run on a broken case would be paid for nothing.
        if problems := check_all(cases, corpus, archive):
            sys.exit("The cases do not hold on this corpus and archive:\n" + "\n".join(problems))
        catalog = read_catalog(corpus, archive)
    load_dotenv(ROOT / ".env")
    set_escalation_model(None)  # runs stay comparable, whatever .env says
    set_scope_check(False)  # the prepared question is in scope by construction, so no extra paid call
    folder = ROOT / "data/investigation-eval" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    os.environ["RAG_LIVE_RUN_DIR"] = str(folder / "live")  # keep these runs out of the real live folder

    from evals.agent.common import eval_model
    from evals.answer_quality.metrics import make_metrics
    from scripts.rag_assistant.graph import pipeline
    from scripts.rag_assistant.investigator_agent.agent import agent as investigator
    from scripts.rag_assistant.research_agent.agent import graph

    make_metric = lambda: make_metrics(eval_model)["correctness"]  # noqa: E731
    recorder = Recorder(investigator)
    workflow = pipeline(graph, recorder, named_index(args.index) if args.index else None)
    print(f"Saving this run in {folder}", flush=True)
    rows, pacer = [], Pacer(args.pace)
    with read_only(args.archive) as archive, tracing_context(enabled=False, parent=False):
        for n, case in enumerate(cases, 1):
            pacer.wait()
            try:
                row = run_case(case, archive, workflow, recorder, folder / "live", catalog, make_metric)
            except Exception as error:  # a provider outage is recorded and the run goes on
                row = {"id": case["id"], "error": type(error).__name__, "message": str(error)[:300],
                       "leaks": [], "unrecorded": ["the case's run"]}
            if row.get("retried"):
                pacer.wait()  # a retry is a second research run
            rows.append(row)
            write_rows(folder / "results.jsonl", rows)  # after every case, so an interruption keeps the rest
            print(f"{n}/{len(cases)} {case['id']}: " + (f"error ({row['error']})" if row.get("error") else
                  f"{'pass' if row['passed'] else 'fail'} ({row['correctness']}, {len(row['leaks'])} leaks)"),
                  flush=True)
    summary = {**summarize(rows), "judge": eval_model, "judge_rubric": CORRECTNESS_RUBRIC,
               "index": args.index or "full"}
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
