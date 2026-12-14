"""Collect answers, run all four DeepEval metrics, and build a local report."""

import argparse
from datetime import date
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import mkdtemp

from evals.benchmarks.cases import SPLITS
from evals.pacing import TRIAL_PACE
from scripts.rag_assistant.research_agent.utils.saved_run import RUN_DIR

from .files import DEFAULT_CONCURRENCY, positive_int


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("pilot", *SPLITS, "all"), default=None,
                        help="Default: development. 'all' includes the reserved release split.")
    parser.add_argument("--model", help="DeepEval judge override; RAG_ANSWER_MODEL selects the agent")
    parser.add_argument("--concurrency", type=positive_int, default=DEFAULT_CONCURRENCY,
                        help="Concurrent questions in collection and DeepEval scoring (default: 4)")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between question starts during collection (default: {TRIAL_PACE:g}, "
                             "for a Cohere trial key; use 0 with a production key)")
    parser.add_argument("--as-of", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="The date the agent is told is today during collection, such as the one the references "
                             "assume (default: the day collection starts)")
    parser.add_argument("--resume", type=Path, metavar="RUN_DIR", help="Continue a saved experiment")
    args = parser.parse_args()
    if args.resume:
        folder = args.resume.resolve()
        if not folder.is_dir() or not any((folder / f).exists() for f in ("answers.partial.jsonl", "answers.jsonl")):
            parser.error("--resume needs an experiment directory with saved answers")
        previous = folder.name.partition("-")[0]
        named_splits = ("pilot", *SPLITS, "all")
        if previous in named_splits and args.split and args.split != previous:
            parser.error(f"This experiment was started with --split {previous}")
        split = args.split or previous
        if split not in named_splits:
            parser.error("Specify --split for this custom directory name")
    else:
        split = args.split or "development"
        runs = RUN_DIR / "runs"
        runs.mkdir(parents=True, exist_ok=True)
        folder = Path(mkdtemp(prefix=split + "-", dir=runs))
    print(f"Saving this experiment in {folder}", flush=True)
    common = ["--checkpoint", "--concurrency", str(args.concurrency)]
    judge_override = ["--model", args.model] if args.model else []
    as_of = ["--as-of", args.as_of.isoformat()] if args.as_of else []
    for step, flags in [
        ("collect", ["--split", split, "--pace", str(args.pace), *as_of, *common]),
        ("score", [*common, *judge_override]),
        ("summary", []),
        ("report", []),
    ]:
        command = [sys.executable, "-m", "evals.answer_quality." + step, "--run-dir", str(folder), *flags]
        try:
            result = subprocess.run(command, check=False)
        except KeyboardInterrupt:
            if (folder / "answers.partial.jsonl").exists() or (folder / "answers.jsonl").exists():
                resume = ["uv", "run", "--group", "eval", "python", "-m", "evals.answer_quality",
                          "--resume", str(folder), "--split", split, "--concurrency", str(args.concurrency),
                          "--pace", str(args.pace), *as_of, *judge_override]
                print("\nResume with", shlex.join(resume), file=sys.stderr)
            raise SystemExit(130) from None
        if result.returncode:
            print("To retry this stage, run", shlex.join(command), file=sys.stderr)
            raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
