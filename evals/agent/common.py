"""What both agents' evals share: the judge, how DeepEval runs, and where results go."""

from datetime import datetime, timezone
import os

from deepeval.evaluate import AsyncConfig, CacheConfig, DisplayConfig

from scripts.ingestion.storage import ROOT

eval_model = os.getenv("RAG_EVAL_MODEL") or "gpt-6-luna"
# Trace metrics send the judge a whole agent trace, and OpenAI counts each request's prompt plus its maximum
# output against the tokens-per-minute limit. Two at a time still reached it once the trace carried the
# final answer, so the judge scores one case at a time.
JUDGE_CONCURRENCY = 1


def deepeval_configs(print_results=True):
    return dict(async_config=AsyncConfig(max_concurrent=JUDGE_CONCURRENCY),
                cache_config=CacheConfig(use_cache=False, write_cache=False),
                display_config=DisplayConfig(inspect_after_run=False, print_results=print_results,
                                             show_indicator=print_results))


def keep_result(iterator, results):
    """Yield the goldens of DeepEval's iterator, then keep the evaluation result it returns."""
    results.append((yield from iterator))


def results_path(agent):
    """A new run folder: data/agent-eval/ for the research agent, data/agent-eval/<agent>/ for others."""
    folder = ROOT / "data/agent-eval" / (agent or "")
    return folder / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") / "results.jsonl"
