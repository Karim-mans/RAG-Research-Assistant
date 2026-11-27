"""Run the three development questions used to compare pre-answer coverage on and off."""

import argparse
import os
from pathlib import Path

from filelock import FileLock

from evals.answer_quality.collect import collect_cases
from evals.answer_quality.files import read_rows, write_rows
from evals.answer_quality.metrics import CORRECTNESS_RUBRIC, make_metrics, test_case
from evals.answer_quality.score import score_batch
from evals.benchmarks.cases import load_cases
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL


CASES = ("winter-outlook-update", "us-early-inflation", "sep-oct-cpi-gap")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("on", "off"), required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    folder = args.run_dir / args.mode
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["RAG_COVERAGE_CHECK"] = args.mode
    cases = {case["id"]: case for case in load_cases("development")}
    with FileLock(folder / "pilot.lock"):
        collect_cases([cases[key] for key in CASES], folder, checkpoint=True, custom=False,
                      concurrency=1, model=ANSWER_MODEL)
        answers = read_rows(folder / "answers.jsonl")
        path = folder / "scores.jsonl"
        if path.exists():
            scores = read_rows(path)
            if ([r["run_id"] for r in scores] == [r["run_id"] for r in answers]
                    and all(r.get("judge") == ANSWER_MODEL and r.get("judge_rubric") == CORRECTNESS_RUBRIC
                            and r.get("correctness") is not None
                            and r.get("faithfulness") is not None for r in scores)):
                print(f"Saved pilot scores: {path}")
                return
        metrics = make_metrics(ANSWER_MODEL)
        selected = {name: metrics[name] for name in ("correctness", "faithfulness")}
        grades = score_batch([test_case(row) for row in answers], selected, concurrency=3)
        for row in answers:
            values = grades[str(row["id"])]
            row.update(judge=ANSWER_MODEL, judge_rubric=CORRECTNESS_RUBRIC, reasons={key: reason for key, (_, reason) in values.items()})
            row.update({key: score for key, (score, _) in values.items()})
        write_rows(path, answers)
        print(f"Saved pilot scores: {path}")


if __name__ == "__main__":
    main()
