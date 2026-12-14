"""Run the investigator once per golden and score its diagnosis.

Four checks need no judge (see checks.py): the stage, the decisive evidence, invented IDs and the retry hint.
The judge scores whether the explanation matches the labelled cause, and how efficiently the investigator
worked through the trace. Loop detection is deterministic. Results are saved under
data/agent-eval/investigator/.

The goldens are fixed files, so no search, Cohere call or index is involved; only the investigator's model
calls and the judge cost money.
"""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from deepeval import evaluate
from deepeval.dataset import EvaluationDataset, Golden
from deepeval.integrations.langchain import CallbackHandler
from deepeval.metrics import AgentLoopDetectionMetric, GEval, StepEfficiencyMetric
from deepeval.test_case import LLMTestCase, SingleTurnParams
from dotenv import load_dotenv

from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.investigator_agent.agent import agent, run_investigation
from scripts.rag_assistant.research_agent.utils.saved_run import write_rows

from ..common import deepeval_configs, eval_model, keep_result, results_path
from .cases import CASES
from .checks import run_checks

CHECKS = ("stage", "decisive_evidence", "grounded", "retry_hint")
METRICS = (*CHECKS, "diagnosis_correctness", "step_efficiency", "agent_loop_detection")
DIAGNOSIS_CRITERIA = """The input is a question, the research agent's answer and the trigger that started the review.
The actual output is an investigator's diagnosis of that answer, and the expected output is the labelled cause.
Judge whether the diagnosis identifies the same cause and the same failure mechanism as the expected output,
such as which search route, ranking cut-off, misread figure or grading error explains the problem.
The stage label is checked separately; judge the explanation. Penalise claims that contradict the expected
output and causes it presents as confirmed that the expected output rules out. Do not reward length."""


def build_metrics():
    """Return the metrics on the recorded trace and the judge metric on the diagnosis."""
    trace_metrics = {
        "step_efficiency": StepEfficiencyMetric(threshold=0.8, model=eval_model, include_reason=True),
        "agent_loop_detection": AgentLoopDetectionMetric(threshold=0.5, include_reason=True),
    }
    diagnosis_metrics = {
        "diagnosis_correctness": GEval(
            name="Diagnosis correctness", criteria=DIAGNOSIS_CRITERIA, model=eval_model, threshold=0.7,
            evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT,
                               SingleTurnParams.EXPECTED_OUTPUT],
        ),
    }
    return trace_metrics, diagnosis_metrics


def save_run(folder, run):
    """Each golden gets its own answers.jsonl, which is where the investigator's tools read a run."""
    folder.mkdir()
    (folder / "answers.jsonl").write_text(json.dumps(run, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder


def investigate(case, folder):
    """Return the diagnosis and the agent's messages, while DeepEval records the trace."""
    graph = agent.with_config(callbacks=[CallbackHandler()])
    result = run_investigation(case["run"]["run_id"], json.dumps(case["trigger"], ensure_ascii=False),
                               run_dir=folder, graph=graph)
    return result["structured_response"], result["messages"]


def judge_input(case):
    run = case["run"]
    return (f"Question: {run['question']}\n\nAnswer: {run['actual_answer']}\n\n"
            f"Trigger: {json.dumps(case['trigger'], ensure_ascii=False)}")


def score(cases, names, *, print_results=True):
    """Run the investigator once per golden, score the named metrics, and return one row per golden."""
    trace_metrics, diagnosis_metrics = [{n: m for n, m in group.items() if n in names} for group in build_metrics()]
    configs = deepeval_configs(print_results)
    by_name = {case["name"]: case for case in cases}
    goldens = EvaluationDataset(goldens=[Golden(name=c["name"], input=c["run"]["question"]) for c in cases])
    rows, judged, results = {}, [], []

    iterator = goldens.goldens
    if trace_metrics:
        iterator = keep_result(goldens.evals_iterator(metrics=list(trace_metrics.values()), **configs), results)
    with TemporaryDirectory(prefix="investigator-eval-") as scratch:
        for golden in iterator:
            case = by_name[golden.name]
            diagnosis, messages = investigate(case, save_run(Path(scratch) / case["name"], case["run"]))
            checks = {name: result for name, result in run_checks(case, diagnosis, messages).items() if name in names}
            rows[case["name"]] = {
                "id": case["name"], "kind": case["kind"], "expected_stage": case["stage"],
                "diagnosis": diagnosis.model_dump(),
                "scores": {name: value for name, (value, _) in checks.items()},
                "passed": {name: value == 1.0 for name, (value, _) in checks.items()},
                "reasons": {name: reason for name, (_, reason) in checks.items()},
            }
            judged.append(LLMTestCase(name=case["name"], input=judge_input(case),
                                      actual_output=json.dumps(diagnosis.model_dump(), ensure_ascii=False),
                                      expected_output=f"Stage: {case['stage']}. {case['explanation']}"))
    if diagnosis_metrics:
        results.append(evaluate(test_cases=judged, metrics=list(diagnosis_metrics.values()), **configs))

    keys = {metric.__name__: name for group in (trace_metrics, diagnosis_metrics) for name, metric in group.items()}
    for result in results:
        for test in result.test_results:
            row = rows[test.name]
            for data in test.metrics_data or []:
                key = keys[data.name]
                row["scores"][key], row["passed"][key], row["reasons"][key] = data.score, data.success, data.reason
    return list(rows.values())


def main():
    parser = argparse.ArgumentParser(prog="uv run --group eval python -m evals.agent.investigator", description=__doc__)
    parser.add_argument("--metric", choices=METRICS, help="Run one metric (default: all)")
    parser.add_argument("--case", choices=[c["name"] for c in CASES], help="Run one golden (default: all)")
    args = parser.parse_args()
    load_dotenv(ROOT / ".env")

    names = [args.metric] if args.metric else list(METRICS)
    cases = [c for c in CASES if args.case in (None, c["name"])]
    rows = score(cases, names)
    path = results_path("investigator")
    write_rows(path, rows)
    print(f"\n{len(rows)} goldens scored. Passed per metric:")
    for name in names:
        passed = [row["passed"][name] for row in rows if name in row["passed"]]
        print(f"  {name:22} {sum(passed)}/{len(passed)}")
    print(f"Results: {path}")
