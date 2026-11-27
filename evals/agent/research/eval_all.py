"""Run the research agent once per golden and score its actions with DeepEval.

The trace metrics read the run DeepEval records while the agent works. The others score the tool calls and
the answer from that same run. Every metric except agent loop detection and tool correctness calls the judge.
Results are saved under data/agent-eval/.
"""

import argparse
import os
from time import monotonic, sleep

from deepeval import evaluate
from deepeval.metrics import (AgentLoopDetectionMetric, ArgumentCorrectnessMetric, StepEfficiencyMetric,
                              TaskCompletionMetric, ToolCorrectnessMetric)
from deepeval.test_case import LLMTestCase, ToolCallParams
from dotenv import load_dotenv

from evals.answer_quality.files import write_rows
from evals.answer_quality.metrics import make_metrics
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.runner import local_collection
from scripts.rag_assistant.research_agent.utils.nodes import MAX_RETRIEVALS

from .agent import run, structured
from .dataset import dataset
from ..common import deepeval_configs, eval_model, keep_result, results_path

SUCCESSFUL_TASK_DESCRIPTION = """
Answer the research question from the indexed archive of energy and economic releases.
For a named recurring release, such as CPI from BLS or ONS or an EIA Short-Term Energy Outlook, look up that
publisher's editions for the requested months. State figures only with cited evidence. If a requested
edition or figure is not in the archive, say so instead of estimating it. If the archive cannot answer the
question, decline and explain what is missing. Do not answer beyond what was asked.
"""
# A Cohere trial key allows 10 calls a minute, and an agent run reranks at most once per search. Starting
# goldens this many seconds apart keeps any minute under the limit. Use --pace 0 with a production key.
TRIAL_PACE = 60 * MAX_RETRIEVALS / 10 + 1
METRICS = ("task_completion", "step_efficiency", "agent_loop_detection",
           "argument_correctness", "answer_correctness", "tool_correctness")


def build_metrics():
    """Return the trace metrics, the metrics on full tool calls, and the metric on structured search fields."""
    trace_metrics = {
        "task_completion": TaskCompletionMetric(
            threshold=0.8, model=eval_model, task=SUCCESSFUL_TASK_DESCRIPTION, include_reason=True,
        ),
        "step_efficiency": StepEfficiencyMetric(threshold=0.8, model=eval_model, include_reason=True),
        # Deterministic: identical repeated calls, near-identical consecutive decisions and call cycles.
        "agent_loop_detection": AgentLoopDetectionMetric(threshold=0.5, include_reason=True),
    }
    call_metrics = {
        "argument_correctness": ArgumentCorrectnessMetric(threshold=0.8, model=eval_model, include_reason=True),
        # The same correctness rubric as the answer evals.
        "answer_correctness": make_metrics(eval_model)["correctness"],
    }
    structure_metrics = {
        "tool_correctness": ToolCorrectnessMetric(
            threshold=0.9, include_reason=True, evaluation_params=[ToolCallParams.INPUT_PARAMETERS],
        ),
    }
    return trace_metrics, call_metrics, structure_metrics


def score(goldens, names, collection, *, archive=None, print_results=True, pace=0):
    """Run the agent once per golden, score the named metrics, and return one result row per golden.

    pace is the minimum number of seconds between the starts of two agent runs.
    """
    groups = [{name: metric for name, metric in group.items() if name in names} for group in build_metrics()]
    trace_metrics, call_metrics, structure_metrics = groups
    configs = deepeval_configs(print_results)
    rows, call_cases, structure_cases, results = {}, [], [], []

    # DeepEval records each run inside its iterator, which the trace metrics need.
    iterator = goldens.goldens
    if trace_metrics:
        iterator = keep_result(goldens.evals_iterator(metrics=list(trace_metrics.values()), **configs), results)
    started = None
    for golden in iterator:
        if started is not None:
            sleep(max(0.0, pace - (monotonic() - started)))
        started = monotonic()
        answer, tools_called = run(golden.input, collection, archive)
        rows[golden.name] = {"id": golden.name, "question": golden.input, "answer": answer,
                             "tool_calls": [{"name": c.name, "args": c.input_parameters} for c in tools_called],
                             "scores": {}, "passed": {}, "reasons": {}}
        call_cases.append(LLMTestCase(name=golden.name, input=golden.input, actual_output=answer,
                                      expected_output=golden.expected_output, tools_called=tools_called))
        structure_cases.append(LLMTestCase(name=golden.name, input=golden.input, actual_output=answer,
                                           tools_called=[structured(call) for call in tools_called],
                                           expected_tools=golden.expected_tools))

    for metrics, cases in ((call_metrics, call_cases), (structure_metrics, structure_cases)):
        if metrics:
            results.append(evaluate(test_cases=cases, metrics=list(metrics.values()), **configs))

    keys = {metric.__name__: name for group in groups for name, metric in group.items()}
    for result in results:
        for test in result.test_results:
            row = rows[test.name]
            for data in test.metrics_data or []:
                key = keys[data.name]
                row["scores"][key], row["passed"][key], row["reasons"][key] = data.score, data.success, data.reason
    return list(rows.values())


def main():
    parser = argparse.ArgumentParser(prog="uv run --group eval python -m evals.agent.research", description=__doc__)
    parser.add_argument("--metric", choices=METRICS, help="Run one metric (default: all)")
    parser.add_argument("--pace", type=float, default=TRIAL_PACE,
                        help=f"Minimum seconds between agent runs, for Cohere rate limits (default: {TRIAL_PACE:g}, "
                             "for a trial key; use 0 with a production key)")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    # Score the default agent. The optional pre-answer coverage check changes which tools it calls.
    os.environ["RAG_COVERAGE_CHECK"] = "off"

    names = [args.metric] if args.metric else list(METRICS)
    rows = score(dataset, names, local_collection(), pace=args.pace)
    path = results_path(None)
    write_rows(path, rows)
    print(f"\n{len(rows)} goldens scored. Passed per metric:")
    for name in names:
        passed = [row["passed"][name] for row in rows if name in row["passed"]]
        print(f"  {name:22} {sum(passed)}/{len(passed)}")
    print(f"Results: {path}")
