"""Run or resume the 25-question FinanceBench pilot using the research graph and all four judges."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from filelock import FileLock

from evals.answer_quality.collect import collect_cases
from evals.answer_quality.files import DEFAULT_CONCURRENCY, RUN_DIR, positive_int, read_rows, write_rows
from evals.answer_quality.report import render
from scripts.ingestion.pdf import write_json
from scripts.retrieval.rerank import RERANK_MODEL
from .prepare import ARCHIVE, REVISION, prepare
from .retrieval import diagnostics, report_sections


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=RUN_DIR / "runs/financebench-pilot-v4",
                        help="Reuse checkpoints here. Choose a fresh directory for a new experiment.")
    parser.add_argument("--concurrency", type=positive_int, default=DEFAULT_CONCURRENCY)
    args = parser.parse_args()
    rows = prepare()
    folder = args.run_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    model = "gpt-6-luna"
    cases = [{"id": r["financebench_id"], "question": r["question"], "expected_answer": r["answer"]} for r in rows]
    with FileLock(folder / "financebench.lock"):
        manifest = {"dataset": "FinanceBench", "revision": REVISION, "pilot_version": 1, "retrieval_version": 4,
                    "rerank_model": RERANK_MODEL,
                    "case_ids": [c["id"] for c in cases], "model": model}
        info = folder / "financebench.json"
        if info.exists():
            if json.loads(info.read_text()) != manifest:
                parser.error("This run directory belongs to a different experiment.")
        elif any(p.name != "financebench.lock" for p in folder.iterdir()):
            parser.error("Choose an empty directory for the FinanceBench run.")
        else:
            write_json(info, manifest)
        collect_cases(cases, folder, checkpoint=True, custom=True, concurrency=args.concurrency,
                      archive=ARCHIVE, model=model)
        retrieval = diagnostics(rows, read_rows(folder / "answers.jsonl"), ARCHIVE)
        write_rows(folder / "retrieval.jsonl", retrieval)
        for stage, flags in [("score", ["--model", model, "--checkpoint", "--concurrency", str(args.concurrency)]),
                             ("summary", [])]:
            subprocess.run([sys.executable, "-m", "evals.answer_quality." + stage, "--run-dir", str(folder),
                            *flags], check=True)
        overview, notes = report_sections(retrieval)
        report = folder / "report.html"
        report.write_text(render(read_rows(folder / "scores.jsonl"), overview=overview, case_notes=notes),
                          encoding="utf-8")
        print(report, flush=True)


if __name__ == "__main__":
    main()
