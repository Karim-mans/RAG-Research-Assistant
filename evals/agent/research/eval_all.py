"""Run the research agent once per golden and score its actions with DeepEval.

The trace metrics read the run DeepEval records while the agent works. The others score the tool calls and
the answer from that same run. Every metric except agent loop detection, reworded repeats and tool correctness
calls the judge.
Results are saved under data/agent-eval/.
"""

import argparse
from datetime import date
import json
import re

from deepeval import evaluate
from deepeval.metrics import (AgentLoopDetectionMetric, ArgumentCorrectnessMetric, StepEfficiencyMetric,
                              TaskCompletionMetric, ToolCorrectnessMetric)
from deepeval.test_case import LLMTestCase, ToolCallParams
from deepeval.tracing import update_current_trace
from dotenv import load_dotenv

from evals.answer_quality.metrics import make_metrics
from evals.pacing import TRIAL_PACE, Pacer
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.runner import local_collection
from scripts.rag_assistant.research_agent.utils.models import set_as_of, set_escalation_model, set_scope_check
from scripts.rag_assistant.research_agent.utils.saved_run import write_rows

from .agent import run, structured
from .dataset import dataset
from ..common import deepeval_configs, eval_model, keep_result, results_path

# Two searches with the same publisher and editions whose query words mostly overlap are a reworded repeat:
# the same lookup again. DeepEval's loop detection counts only identical calls.
REWORDED = 0.6
METRICS = ("task_completion", "step_efficiency", "agent_loop_detection", "reworded_repeats",
           "argument_correctness", "answer_correctness", "tool_correctness")


def build_metrics():
    """Return the trace metrics, the metrics on full tool calls, and the metric on structured search fields."""
    trace_metrics = {
        # No fixed task: the judge reads the user's question and the final answer recorded on the trace. A fixed
        # policy text made it grade every golden against the same rules instead of against what was asked.
        "task_completion": TaskCompletionMetric(threshold=0.8, model=eval_model, include_reason=True),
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


def reworded_repeats(tool_calls):
    """Pairs of searches (1-based) with the same publisher and editions whose query words mostly overlap."""
    def scope(args):
        return json.dumps([args.get("source_id"), sorted(args.get("reference_months") or [])])

    searches = [(n, c["args"]) for n, c in enumerate(tool_calls, 1) if c["name"] == "search_articles"]
    pairs = []
    for i, (first, a) in enumerate(searches):
        for second, b in searches[i + 1:]:
            words_a, words_b = (set(re.findall(r"\w+", x.get("query", "").lower())) for x in (a, b))
            overlap = len(words_a & words_b) / max(1, len(words_a | words_b))
            if scope(a) == scope(b) and overlap >= REWORDED:
                pairs.append((f"call {first}", f"call {second}"))
    return pairs


def score(goldens, names, collection, *, index=None, print_results=True, pace=0, checkpoint=None):
    """Run the agent once per golden on an index (the full one by default; collection is its collection, open),
    score the named metrics, and return one result row per golden.

    pace is the minimum number of seconds between the starts of two agent runs. checkpoint, a file path, receives
    each golden's answer and tool calls as soon as they are collected, so a judge failure does not lose the runs.
    """
    groups = [{name: metric for name, metric in group.items() if name in names} for group in build_metrics()]
    trace_metrics, call_metrics, structure_metrics = groups
    configs = deepeval_configs(print_results)
    rows, call_cases, structure_cases, results = {}, [], [], []

    # DeepEval records each run inside its iterator, which the trace metrics need.
    iterator = goldens.goldens
    if trace_metrics:
        iterator = keep_result(goldens.evals_iterator(metrics=list(trace_metrics.values()), **configs), results)
    pacer = Pacer(pace)
    for golden in iterator:
        pacer.wait()
        answer, tools_called = run(golden.input, collection, index)
        if trace_metrics:
            # The trace metrics judge this question and the answer the user saw, not only the tool calls.
            update_current_trace(input=golden.input, output=answer)
        rows[golden.name] = {"id": golden.name, "question": golden.input, "answer": answer,
                             "tool_calls": [{"name": c.name, "args": c.input_parameters} for c in tools_called],
                             "scores": {}, "passed": {}, "reasons": {}}
        if "reworded_repeats" in names:
            repeats = reworded_repeats(rows[golden.name]["tool_calls"])
            rows[golden.name]["scores"]["reworded_repeats"] = 0.0 if repeats else 1.0
            rows[golden.name]["passed"]["reworded_repeats"] = not repeats
            rows[golden.name]["reasons"]["reworded_repeats"] = (
                "Repeated searches: " + "; ".join(f"{a} and {b}" for a, b in repeats) if repeats else "No reworded repeats.")
        if checkpoint:
            write_rows(checkpoint, list(rows.values()))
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
    parser.add_argument("--as-of", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="The date the agent is told is today, such as the one the references assume "
                             "(default: today)")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")
    set_escalation_model(None)
    set_scope_check(False)  # no extra paid call per golden
    set_as_of(args.as_of)

    names = [args.metric] if args.metric else list(METRICS)
    path = results_path(None)
    rows = score(dataset, names, local_collection(), pace=args.pace, checkpoint=path.with_name("answers.jsonl"))
    write_rows(path, rows)
    print(f"\n{len(rows)} goldens scored. Passed per metric:")
    for name in names:
        passed = [row["passed"][name] for row in rows if name in row["passed"]]
        print(f"  {name:22} {sum(passed)}/{len(passed)}")
    print(f"Results: {path}")
