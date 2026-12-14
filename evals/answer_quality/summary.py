"""Print per-metric pass rates and save the experiment averages."""

import argparse
from pathlib import Path
from statistics import mean

from scripts.rag_assistant.research_agent.utils.saved_run import RUN_DIR, read_rows, write_rows

from .files import METRICS, THRESHOLD


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=RUN_DIR)
    args = parser.parse_args()
    results = read_rows(args.run_dir / "scores.jsonl")
    experiment = {
        "experiment": args.run_dir.name,
        "judge": results[0]["judge"],
        "judge_rubric": results[0].get("judge_rubric", "correctness-v1"),
        "number_of_test_cases": len(results),
        "threshold": THRESHOLD,
        "metrics": {},
    }
    print("Metric                 Average  Passed  Failed  Pass rate")
    for metric in METRICS:
        scores = [result[metric] for result in results]
        average_score = mean(scores)
        passed = sum(score >= THRESHOLD for score in scores)
        failed = len(scores) - passed
        pass_rate = passed / len(scores)
        experiment["metrics"][metric] = average_score
        print(f"{metric:22} {average_score:6.3f}  {passed}/{len(scores):<5} {failed:<6} {pass_rate:.1%}")
    path = args.run_dir / "experiment.jsonl"
    write_rows(path, [experiment])
    print(f"Saved experiment to {path}.")


if __name__ == "__main__":
    main()
