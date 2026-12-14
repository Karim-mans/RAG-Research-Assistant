"""Shared settings for the answer evaluation. Its runs are saved runs (research_agent/utils/saved_run.py)."""

from argparse import ArgumentTypeError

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
