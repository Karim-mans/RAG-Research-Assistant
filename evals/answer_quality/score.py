"""Score collected answers with DeepEval, in batch or one metric at a time."""

import argparse
from contextlib import nullcontext
from itertools import batched
import os
from pathlib import Path

from dotenv import load_dotenv
from filelock import FileLock

from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.saved_run import RUN_DIR, read_rows, write_rows

from .files import CORRECTNESS_RUBRIC, DEFAULT_CONCURRENCY, METRICS, positive_int


def score_batch(cases, metrics, concurrency=DEFAULT_CONCURRENCY):
    from deepeval import evaluate
    from deepeval.evaluate import AsyncConfig, CacheConfig, DisplayConfig

    results = evaluate(
        test_cases=cases, metrics=list(metrics.values()),
        async_config=AsyncConfig(max_concurrent=concurrency),
        cache_config=CacheConfig(use_cache=False, write_cache=False),
        display_config=DisplayConfig(show_indicator=False, print_results=False, inspect_after_run=False),
    )
    names = {metric.__name__: key for key, metric in metrics.items()}
    scores = {}
    for result in results.test_results:
        by_metric = {}
        for metric in result.metrics_data or []:
            if metric.error or metric.score is None:
                raise RuntimeError(f"{result.name} / {metric.name}: {metric.error or 'missing score'}")
            by_metric[names[metric.name]] = (metric.score, metric.reason)
        if by_metric.keys() != metrics.keys():
            raise RuntimeError(f"Incomplete metrics for {result.name}.")
        scores[result.name] = by_metric
    return scores


def score_sequential(cases, metrics):
    scores = {}
    for case in cases:
        scores[case.name] = {}
        for key, metric in metrics.items():
            metric.measure(case)
            if metric.score is None:
                raise RuntimeError(f"Missing score for {case.name} / {key}.")
            scores[case.name][key] = (metric.score, metric.reason)
    return scores


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=RUN_DIR)
    parser.add_argument("--case", help="Score one saved case by ID")
    parser.add_argument("--metric", choices=METRICS, help="Run one individual metric")
    parser.add_argument("--sequential", action="store_true", help="Measure each case and metric sequentially")
    parser.add_argument("--model", help="OpenAI judge model (default: RAG_EVAL_MODEL or gpt-6-luna)")
    parser.add_argument("--concurrency", type=positive_int, default=DEFAULT_CONCURRENCY,
                        help="Maximum concurrent test cases in DeepEval batch mode")
    parser.add_argument("--checkpoint", action="store_true", help="Reuse complete grading batches in this run")
    args = parser.parse_args()
    if args.checkpoint and (args.case is not None or args.metric):
        parser.error("--checkpoint is for full scorecards")
    rows = read_rows(args.run_dir / "answers.jsonl")
    if args.case is not None:
        rows = [row for row in rows if str(row["id"]) == args.case]
        if not rows:
            parser.error(f"No saved answer for {args.case}.")
    if len({str(row["id"]) for row in rows}) != len(rows):
        parser.error("Each evaluated case needs a unique ID.")

    load_dotenv(ROOT / ".env")
    from .metrics import make_metrics

    judge = args.model or os.getenv("RAG_EVAL_MODEL") or "gpt-6-luna"
    metrics = make_metrics(judge)
    if args.metric:
        metrics = {args.metric: metrics[args.metric]}
    from scripts.rag_assistant.investigator_agent.utils.triggers import automatic, thresholds

    limits = thresholds()
    lock = FileLock(args.run_dir / "scoring.lock") if args.checkpoint else nullcontext()
    with lock:
        scored = score_rows(rows, metrics, judge, args)
    errors = []
    for row in scored:
        try:
            record = automatic(args.run_dir, row, limits)
            if record:
                print(f"{row['id']} / investigation: {record['diagnosis']['stage']}", flush=True)
        except Exception as error:
            errors.append((row['id'], type(error).__name__))
    if errors:
        raise RuntimeError(f"Scoring finished. Investigations need retry: {errors}")


def score_rows(rows, metrics, judge, args):
    path = args.run_dir / "scores.jsonl"
    partial = args.run_dir / "scores.partial.jsonl"
    evaluated = []
    if args.checkpoint and (partial.exists() or path.exists()):
        source = partial if partial.exists() else path
        evaluated = read_rows(source)
        matches = all(
            scored.get("judge") == judge and scored.get("judge_rubric") == CORRECTNESS_RUBRIC
            and all(scored.get(k) == v for k, v in answer.items())
            and all(scored.get(k) is not None for k in metrics)
            for scored, answer in zip(evaluated, rows)
        )
        if not matches or len(evaluated) > len(rows) or (source == path and len(rows) != len(evaluated)):
            raise ValueError("Saved scores do not match these answers, this judge or this rubric. Use a fresh experiment.")
        print(f"Reusing {len(evaluated)}/{len(rows)} scored answers.", flush=True)
    size = 2 * args.concurrency if args.checkpoint else len(rows)
    for group in batched(rows[len(evaluated):], size):
        print(f"Scoring cases {len(evaluated)+1}–{len(evaluated)+len(group)} of {len(rows)} with {judge}.", flush=True)
        evaluated.extend(grade_group(group, metrics, judge, args))
        if args.checkpoint:
            write_rows(partial, evaluated)
    if args.metric is None and args.case is None:
        if args.checkpoint and partial.exists():
            partial.replace(path)
        elif not args.checkpoint or not path.exists():
            write_rows(path, evaluated)
        print(f"Saved {len(evaluated)} scored answers to {path}.")
    return evaluated


def grade_group(rows, metrics, judge, args):
    from .metrics import test_case

    cases = [test_case(row) for row in rows]
    if args.sequential or args.metric:
        scores = score_sequential(cases, metrics)
    else:
        scores = score_batch(cases, metrics, args.concurrency)
    evaluated = []
    for row, case in zip(rows, cases, strict=True):
        values = scores[case.name]
        item = {**row, "judge": judge, "judge_rubric": CORRECTNESS_RUBRIC, "reasons": {}}
        for key, (value, reason) in values.items():
            item[key] = value
            item["reasons"][key] = reason
            print(f"{case.name} / {key}: {value:.3f}")
            if args.metric:
                print(f"Reason: {reason}\nPassed: {value >= metrics[key].threshold}")
        evaluated.append(item)
    return evaluated


if __name__ == "__main__":
    main()
