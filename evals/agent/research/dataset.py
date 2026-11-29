"""Goldens: development-split questions with the searches a well-behaved agent makes.

Expected calls list only the structured search fields (see agent.structured): publisher and reference months.
ArgumentCorrectness judges the free-text query instead.
"""

from deepeval.dataset import EvaluationDataset, Golden
from deepeval.test_case import ToolCall

from evals.benchmarks.cases import load_cases

CASES = {case["id"]: case for case in load_cases("development")}


def search(source_id, *months):
    fields = {"source_id": source_id}
    if months:
        fields["reference_months"] = sorted(months)
    return ToolCall(name="search_articles", input_parameters=fields)


def golden(case_id, *expected_tools):
    case = CASES[case_id]
    return Golden(name=case_id, input=case["question"], expected_output=case["expected_answer"],
                  expected_tools=list(expected_tools))


dataset = EvaluationDataset(goldens=[
    golden("uk-inflation", search("ons", "2025-02", "2025-12")),
    golden("us-early-inflation", search("bls", "2025-01", "2025-02", "2025-03", "2026-01", "2026-02", "2026-03")),
    golden("march-inflation-drivers", search("bls", "2026-03"), search("ons", "2026-03")),
    # October 2025 is not in the archive: report the gap instead of retrying.
    golden("sep-oct-cpi-gap", search("bls", "2025-09", "2025-10")),
    golden("october-monthly-gap", search("bls", "2025-10")),
    golden("henry-hub", search("eia_steo", "2025-01")),
    golden("central-banks", search("boe"), search("fed")),
    golden("hamburg-grid", search("clew")),
    # The evidence is in EIA news articles, not in the outlook editions themselves.
    golden("winter-outlook-update", search("eia_news")),
    golden("my-heating-bill", search("eia_news")),
    golden("fed-projection-revision", search("fed")),
])
