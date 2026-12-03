"""Goldens: development-split questions with the searches a well-behaved agent makes (evals/benchmarks/searches.py).

Expected calls list only the structured search fields (see agent.structured): publisher and reference months.
ArgumentCorrectness judges the free-text query instead.
"""

from deepeval.dataset import EvaluationDataset, Golden
from deepeval.test_case import ToolCall

from evals.benchmarks.cases import load_cases
from evals.benchmarks.searches import SEARCHES, search as planned

CASES = {case["id"]: case for case in load_cases("development")}


def search(source_id, *months):
    return ToolCall(name="search_articles", input_parameters=planned(source_id, *months))


def golden(case_id):
    """Tool correctness compares only the publisher and months, so parts of one publisher count as one search."""
    case = CASES[case_id]
    calls = []
    for fields in SEARCHES[case_id]:
        call = {key: value for key, value in fields.items() if key != "query"}
        if call not in calls:
            calls.append(call)
    return Golden(name=case_id, input=case["question"], expected_output=case["expected_answer"],
                  expected_tools=[ToolCall(name="search_articles", input_parameters=call) for call in calls])


dataset = EvaluationDataset(goldens=[golden(case_id) for case_id in (
    "uk-inflation", "us-early-inflation", "march-inflation-drivers", "sep-oct-cpi-gap", "october-monthly-gap",
    "henry-hub", "central-banks", "hamburg-grid", "winter-outlook-update", "my-heating-bill", "fed-projection-revision",
)])
