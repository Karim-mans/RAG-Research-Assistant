"""Collect actual answers and model-visible evidence for the original JSONL evaluation workflow."""

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import asdict
from itertools import islice
import os
from pathlib import Path
from threading import Lock
from time import perf_counter

from filelock import FileLock

from evals.benchmarks.cases import SPLITS, load_cases
from evals.pacing import TRIAL_PACE, Pacer
from scripts.rag_assistant.research_agent.utils.coverage import enabled as coverage_enabled
from scripts.monitoring import RetrievedContext, agent_run
from scripts.retrieval.rerank import RERANK_MODEL
from scripts.rag_assistant.research_agent.agent import graph
from scripts.rag_assistant.research_agent.runner import ask_local, local_collection
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL

from .files import DEFAULT_CONCURRENCY, RUN_DIR, positive_int, read_rows, write_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--split", choices=("pilot", *SPLITS, "all"), help="Named benchmark (default: pilot)")
    source.add_argument("--dataset", type=Path, help="JSONL with question and expected_answer (optional id)")
    parser.add_argument("--run-dir", type=Path, help="Output directory (named splits default to data/answer-eval/<split>)")
    parser.add_argument("--checkpoint", action="store_true",
                        help="Save and resume completed answers in this experiment directory")
    parser.add_argument("--concurrency", type=positive_int, default=DEFAULT_CONCURRENCY,
                        help="Maximum number of questions to collect at once")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between question starts, for Cohere rate limits (default: {TRIAL_PACE:g}, "
                             "for a trial key; use 0 with a production key)")
    args = parser.parse_args()
    split = args.split or "pilot"
    run_dir = args.run_dir or (RUN_DIR if split == "pilot" else RUN_DIR / split)
    if args.dataset:
        cases = read_rows(args.dataset)
    else:
        splits = SPLITS if split == "all" else (split,)
        cases = [{**case, "split": name} for name in splits for case in load_cases(name)]

    run_dir.mkdir(parents=True, exist_ok=True)
    lock = FileLock(run_dir / "collection.lock") if args.checkpoint else nullcontext()
    with lock:
        collect_cases(cases, run_dir, checkpoint=args.checkpoint, custom=bool(args.dataset),
                      concurrency=args.concurrency, pace=args.pace)


def collect_answer(case_id, case, model, collection, custom, *, archive=None):
    seen = RetrievedContext()
    started = perf_counter()
    with agent_run(model) as run:
        response = ask_local(graph.with_config(callbacks=[seen]), case["question"], run, collection=collection,
                             archive=archive)
    row = {
        "id": case_id,
        "question": case["question"],
        "expected_answer": case["expected_answer"],
        "actual_answer": response.answer,
        "cited": asdict(response.cited) if response.cited else None,
        "context": list(seen.passages.values()),
        "run_id": response.run_id,
        "tool_calls": response.tool_calls,
        "searches": run.searches,
        "retrievals": run.retrievals,
        "coverage": run.coverage,
        "coverage_enabled": coverage_enabled(),
        "model_contexts": seen.model_contexts,
        "archive": str(archive.resolve()) if archive else None,
        "answer_model": model,
        "elapsed_seconds": round(perf_counter() - started, 3),
        "rerank_model": RERANK_MODEL,
        "rerank_calls": run.rerank_calls,
        "rerank_search_units": run.rerank_search_units,
        "rerank_ms": round(run.rerank_ms, 2),
        "model_calls": run.usage.model_calls,
        "calls_with_usage": run.usage.calls_with_usage,
        "input_tokens": run.usage.input_tokens,
        "output_tokens": run.usage.output_tokens,
        "outcome": run.outcome,
    }
    if "split" in case and not custom:
        row["split"] = case["split"]
        row.update({k: case[k] for k in ("kind", "origin", "family", "answerability")})
    return row


def collect_cases(cases, run_dir, *, checkpoint, custom, concurrency=1, archive=None, model=None, pace=0):
    """Collect every unanswered case. pace is the minimum number of seconds between two question starts."""
    model = model or os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL
    # DeepEval uses string case names, including for numeric IDs in custom datasets.
    by_id = {str(case.get("id", i)): case for i, case in enumerate(cases, 1)}
    if len(by_id) != len(cases):
        raise ValueError("Each evaluated question needs a unique ID.")
    partial = run_dir / "answers.partial.jsonl"
    path = run_dir / "answers.jsonl"
    saved = {}
    if checkpoint and (partial.exists() or path.exists()):
        source = partial if partial.exists() else path
        for row in read_rows(source):
            key = str(row["id"])
            case = by_id.get(key)
            if (case is None or key in saved or row["answer_model"] != model
                    or row["question"] != case["question"] or row["expected_answer"] != case["expected_answer"]
                    or (not custom and row.get("split") != case.get("split"))):
                raise ValueError("Saved answers do not match these questions or answer model. Use a fresh run directory.")
            saved[key] = row
        if source == path and len(saved) != len(cases):
            raise ValueError("The completed answer file belongs to a different case set.")
        print(f"Reusing {len(saved)}/{len(cases)} saved answers.", flush=True)

    remaining = [key for key in by_id if key not in saved]
    if any(row.get("coverage_enabled", row.get("coverage") is not None) != coverage_enabled() for row in saved.values()):
        raise ValueError("Coverage mode differs from the checkpoint. Start a fresh evaluation directory.")
    if remaining and any(row.get("rerank_model") != RERANK_MODEL for row in saved.values()):
        raise ValueError("This checkpoint uses a different retrieval pipeline. Start a fresh evaluation directory.")
    if remaining:
        collection = local_collection(archive.parent / "chroma") if archive else local_collection()
        archive_arg = {"archive": archive} if archive else {}
        save_lock = Lock()
        pacer = Pacer(pace)

        def collect_and_save(key):
            case = by_id[key]
            pacer.wait()
            row = collect_answer(case.get("id", key), case, model, collection, custom, **archive_arg)
            with save_lock:
                saved[key] = row
                if checkpoint:
                    write_rows(partial, [saved[k] for k in by_id if k in saved])
                print(f"Collected {len(saved)}/{len(cases)} · {key} · {row['elapsed_seconds']:.1f}s", flush=True)

        print(f"Collecting {len(remaining)} questions with up to {concurrency} in flight.", flush=True)
        todo = iter(remaining)
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            pending = {pool.submit(collect_and_save, key) for key in islice(todo, concurrency)}
            while pending:
                finished, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    future.result()
                pending.update(pool.submit(collect_and_save, key) for key in islice(todo, len(finished)))

    if checkpoint and partial.exists():
        # All checkpoint writes are atomic and in original dataset order.
        partial.replace(path)
    elif not checkpoint or not path.exists():
        write_rows(path, [saved[key] for key in by_id])
    print(f"Saved {len(saved)} answers to {path}.")


if __name__ == "__main__":
    main()
