"""Shared settings for the answer evaluation and the JSONL files its runs read and write."""

from argparse import ArgumentTypeError
import json
from pathlib import Path
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[2]
RUN_DIR = ROOT / "data" / "answer-eval"
METRICS = ("answer_relevancy", "faithfulness", "context_relevancy", "correctness")
THRESHOLD = 0.7
# Saved scores record this tag, so a resumed run never mixes verdicts from two correctness rubrics.
CORRECTNESS_RUBRIC = "correctness-v3"
DEFAULT_CONCURRENCY = 4


def positive_int(value):
    number = int(value)
    if number < 1:
        raise ArgumentTypeError("Choose a positive integer.")
    return number


def read_rows(path):
    with path.open(encoding="utf-8") as file:
        rows = [json.loads(line) for line in file if line.strip()]
    if not rows:
        raise ValueError(f"No evaluation cases in {path}.")
    return rows


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with staged.open("w", encoding="utf-8") as file:
            for row in rows:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        staged.replace(path)
