"""Goldens: development-split questions with the searches a well-behaved agent makes.

Expected calls list only the structured search fields (see agent.structured): publisher, monthly-release
lookup and filing. ArgumentCorrectness judges the free-text query instead.
"""

from deepeval.dataset import EvaluationDataset, Golden
from deepeval.test_case import ToolCall

from evals.benchmarks.cases import load_cases

CASES = {case["id"]: case for case in load_cases("development")}


def search(source_id, **monthly_releases):
    fields = {"source_id": source_id}
    if monthly_releases:
        fields["monthly_releases"] = {**monthly_releases, "months": sorted(monthly_releases["months"])}
    return ToolCall(name="search_articles", input_parameters=fields)


def cpi(source_id, *months):
    return search(source_id, release_family="consumer_price_index", months=list(months))


def golden(case_id, *expected_tools):
    case = CASES[case_id]
    return Golden(name=case_id, input=case["question"], expected_output=case["expected_answer"],
                  expected_tools=list(expected_tools))


dataset = EvaluationDataset(goldens=[
    golden("uk-inflation", cpi("ons", "2025-02", "2025-12")),
    golden("us-early-inflation", cpi("bls", "2025-01", "2025-02", "2025-03", "2026-01", "2026-02", "2026-03")),
    golden("march-inflation-drivers", cpi("bls", "2026-03"), cpi("ons", "2026-03")),
    # October 2025 is not in the archive: report the gap instead of retrying.
    golden("sep-oct-cpi-gap", cpi("bls", "2025-09", "2025-10")),
    golden("october-monthly-gap", cpi("bls", "2025-10")),
    golden("henry-hub", search("eia_steo", release_family="short_term_energy_outlook", months=["2025-01"],
                               steo_section="report")),
    golden("central-banks", search("boe"), search("fed")),
    golden("hamburg-grid", search("clew")),
    # The evidence is in EIA news articles, not in the outlook editions themselves.
    golden("winter-outlook-update", search("eia_news")),
    golden("my-heating-bill", search("eia_news")),
    golden("fed-projection-revision", search("fed")),
])
