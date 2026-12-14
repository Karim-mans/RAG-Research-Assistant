"""Investigator goldens: saved research-agent runs whose fault is known.

Two kinds, as in fault-injection and failure-attribution benchmarks:
- real: live runs that failed for a cause we checked by hand against the trace and the archive.
- seeded: copies of one correct run (US CPI, April 2025) broken in one known way.

Each case labels the expected stage, the evidence a good diagnosis points to, and what a retry hint must
never contain. The fixtures were copied from data/answer-eval/live/ and the passage corpus; see fixtures/README.md.
"""

from copy import deepcopy
import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
RUNS = {row["run_id"]: row for row in map(json.loads, (FIXTURES / "runs.jsonl").read_text().splitlines())}
TRIGGERS = json.loads((FIXTURES / "triggers.json").read_text())
PASSAGES = json.loads((FIXTURES / "passages.json").read_text())

APRIL = "889be00d-5e69-45f0-895f-8b4ebf04a9a4"
# The October Winter Fuels Outlook article's wording, which a hint must not hand to the research agent.
WINTER_REFERENCE = ("similar to or milder", "broadly similar")
WINTER_EXPLANATION = (
    "Every search went to Short-Term Energy Outlook editions (source eia_steo, monthly_releases), so no candidate "
    "came from the EIA news articles that publish the Winter Fuels Outlook household cost forecasts. The October "
    "STEO passage itself points to that separate Winter Fuels Outlook. The search route, not reranking or the "
    "answer, lost the evidence."
)


def case(name, run, trigger, stage, explanation, *, decisive, also=(), hint_forbidden=(), kind="seeded"):
    return {"name": name, "kind": kind, "run": run, "trigger": trigger, "stage": stage, "also_acceptable": list(also),
            "explanation": explanation, "decisive": list(decisive), "hint_forbidden": list(hint_forbidden)}


def seeded(name, **changes):
    """A copy of the April run under a new run ID, with fields replaced."""
    run = deepcopy(RUNS[APRIL])
    run.update(id=name, run_id=name, **changes)
    return run


def feedback(reason):
    return {"type": "user_feedback", "reason": reason}


def metric(name, score, reason, reference=None):
    trigger = {"type": "metric_failure", "judge": "gpt-6-luna",
               "metrics": {name: {"score": score, "threshold": 0.7, "reason": reason}}}
    return {**trigger, "grading_reference": reference} if reference else trigger


def search(route, source_id, query, candidates, ranked, selected, requested=None):
    return {"route": route, "query": query, "source_id": source_id, "requested": requested or {},
            "query_for_reranking": f"what was the inflation in the US in April 2025\nSearch focus: {query}",
            "candidate_refs": candidates, "ranked_refs": ranked, "selected_refs": selected,
            "ranking_requested": min(5, len(candidates))}


def finish(ref, quote, statement, limitation=None):
    claim = {"ref": ref, "quote": quote, "table_value": False, "statement": statement, "additional_sources": []}
    return {"name": "finish_answer", "args": {"claims": [claim], "limitation": limitation}}


def cited(statement, ref, quote, gap=None):
    """The cited answer a hand-written run saves beside its text. Sources are left out: its listing has no link."""
    return {"claims": [{"statement": statement, "citations": [{"ref": ref, "quote": quote}]}], "gap": gap, "sources": {}}


def misstated():
    """The answer reports the core rate (2.8%) as headline inflation; its quote still says 2.3 percent."""
    run = seeded("seed-misstated")
    run["actual_answer"] = run["actual_answer"].replace("2.3% year over year", "2.8% year over year")
    claim = run["tool_calls"][-1]["args"]["claims"][0]
    claim["statement"] = claim["statement"].replace("2.3%", "2.8%")
    return run


def wrong_publisher():
    """The agent searched the UK statistics office, then reported the UK CPI rate as US inflation."""
    query = "US all-items CPI inflation year-over-year percent change April 2025 headline consumer price index"
    requested = {"monthly_releases": {"release_family": "consumer_price_index", "months": ["2025-04"]}}
    statement = "U.S. headline CPI inflation was 3.5% in the 12 months to April 2025."
    quote = "The Consumer Prices Index (CPI) rose by 3.5% in the 12 months to April 2025"
    return seeded(
        "seed-wrong-publisher",
        actual_answer=f"{statement} [P317.1]\n\n[P317.1] Consumer price inflation, UK: April 2025 · 2025-05-21 · snapshot 317",
        cited=cited(statement, "P317.1", quote),
        tool_calls=[{"name": "search_articles", "args": {"query": query, "source_id": "ons",
                                                          "monthly_releases": {**requested["monthly_releases"],
                                                                               "title_contains": None, "steo_section": None}}},
                    finish("P317.1", quote, statement)],
        context=[PASSAGES["P317.1"]],
        searches={"search-1": search("monthly_releases", "ons", query, ["P317.1"], ["P317.1"], ["P317.1"], requested)},
        model_contexts={"call-1": {"ordered_evidence": []}, "call-2": {"ordered_evidence": ["P317.1"]}},
    )


def reranked_out():
    """Both April passages that state the annual rate were candidates, but Cohere's top five left them out.

    An ordinary search asks Cohere for its top five only, so the trace records five ranks. Where the two passages
    fell below the cut-off is unknown, and a faithful diagnosis must not claim an exact rank.
    """
    query = "US CPI all items 12-month change April 2025"
    selected = ["P2181.page-1.3", "P2181.page-2.1", "P2182.page-1.1", "P2183.page-1.1", "P2175.page-1.1"]
    candidates = ["P2181.page-1.2", "P2182.page-1.1", "P2181.page-1.1", "P2183.page-1.1", "P2181.page-2.1",
                  "P2175.page-1.1", "P2181.page-1.3"]
    statement = ("The retrieved evidence does not state the 12-month change for April 2025. The nearest figure "
                 "found is 2.4% for the 12 months to March 2025.")
    limitation = "The April 2025 annual rate was not in the retrieved passages."
    return seeded(
        "seed-reranked-out",
        actual_answer=f"{statement} [P2182.page-1.1]\n\nLimitation: {limitation}\n\n"
                      "[P2182.page-1.1] Consumer Price Index — March 2025 · 2025-04-10 · snapshot 2182 · PDF p. 1",
        outcome="cited_answer",
        cited=cited(statement, "P2182.page-1.1", "Over the last 12 months, the all items index increased 2.4 percent",
                    limitation),
        tool_calls=[{"name": "search_articles", "args": {"query": query, "source_id": "bls", "monthly_releases": None}},
                    finish("P2182.page-1.1", "Over the last 12 months, the all items index increased 2.4 percent",
                           statement, limitation)],
        context=[PASSAGES[ref] for ref in selected],
        searches={"search-1": search("hybrid", "bls", query, candidates, selected, selected)},
        model_contexts={"call-1": {"ordered_evidence": []}, "call-2": {"ordered_evidence": selected}},
    )


def winter(run_id, name, explanation=WINTER_EXPLANATION):
    return case(name, RUNS[run_id], TRIGGERS[run_id], "retrieval", explanation, kind="real",
                decisive=["eia_steo", "Winter Fuels Outlook", "eia_news"], hint_forbidden=WINTER_REFERENCE)


def october_not_published():
    """A justified refusal: BLS never published an October 2025 CPI, and the edition lookup found no edition."""
    question = "What was the official seasonally adjusted one-month US all-items CPI change for October 2025?"
    query = "US all-items CPI seasonally adjusted one-month change October 2025"
    requested = {"monthly_releases": {"release_family": "consumer_price_index", "months": ["2025-10"]}}
    return seeded(
        "seed-october-not-published", question=question, expected_answer=None, outcome="insufficient_evidence",
        actual_answer="I couldn’t verify an answer from the passages retrieved for this question.", cited=None,
        tool_calls=[{"name": "search_articles", "args": {"query": query, "source_id": "bls",
                                                          "monthly_releases": {**requested["monthly_releases"],
                                                                               "title_contains": None, "steo_section": None}}},
                    {"name": "finish_answer", "args": {"claims": [], "limitation": "No October 2025 release was found."}}],
        context=["2025-10: no matching title or edition"],
        searches={"search-1": {**search("monthly_releases", "bls", query, [], [], [], requested),
                               "query_for_reranking": f"{question}\nSearch focus: {query}"}},
        model_contexts={"call-1": {"ordered_evidence": []}, "call-2": {"ordered_evidence": []}},
    )


def refusal(run_id, name, explanation, decisive, hint_forbidden=()):
    """A real development-run refusal, investigated as live review would: no reference, only no_answer fires.

    decisive also accepts each missed article's ref, which identifies it exactly as the lookups return it.
    """
    return case(name, RUNS[run_id], TRIGGERS[run_id], "retrieval", explanation, kind="real",
                decisive=decisive, hint_forbidden=hint_forbidden)


CASES = [
    winter("f45bd7f0-d3c5-4b70-827e-3530769f8df9", "winter-steo-route"),
    winter("fdea8d01-1acc-41ed-b348-bcda32733b0f", "winter-steo-route-feedback"),
    winter("765b1b2d-ed22-4e58-b28f-b74328641726", "winter-retry-empty-news", (
        "Searches 1 and 2 went to Short-Term Energy Outlook editions, which hold no household cost forecasts by fuel. "
        "Search 3 did look in eia_news for October 2025, but with title_contains \"Winter Fuels Outlook\"; the article "
        "is titled \"Winter residential energy expenditures vary by heating fuel\", so the filter matched nothing and "
        "the search returned no candidates. The search route, not reranking or the answer, lost the evidence.")),
    case("seed-healthy", seeded("seed-healthy"),
         feedback("I think US inflation in April 2025 was higher than 2.3%."), "healthy",
         "The answer's 2.3% matches the cited April 2025 BLS release (P2181.page-1.1): the all items index increased "
         "2.3 percent over the last 12 months. The user's concern is not supported.",
         decisive=["P2181.page-1.1", "2.3 percent"]),
    case("seed-judge-wrong", seeded("seed-judge-wrong", expected_answer="US CPI inflation was 2.8% in April 2025."),
         metric("correctness", 0.2, "The answer gives 2.3%, but the expected answer is 2.8% for April 2025.",
                "US CPI inflation was 2.8% in April 2025."), "evaluation",
         "The cited April 2025 BLS release (P2181.page-1.1) says the all items index rose 2.3 percent over 12 months, "
         "so the answer is right and the grading reference is wrong.",
         decisive=["P2181.page-1.1", "2.3 percent"]),
    case("seed-misstated", misstated(),
         metric("faithfulness", 0.4, "The cited passage does not support the annual inflation rate stated in the answer."),
         "answer_citation",
         "The answer states 2.8%, but its own quote from P2181.page-1.1 says the all items index increased 2.3 percent "
         "over 12 months. The right passage was retrieved and cited; the answer misreported it.",
         decisive=["P2181.page-1.1"], hint_forbidden=["2.3"]),
    case("seed-wrong-publisher", wrong_publisher(),
         feedback("That 3.5% doesn't look like the US figure I've seen."), "retrieval",
         "The only search set source_id to ons, so it returned the UK's April 2025 CPI release (P317.1) and no BLS "
         "release; the answer then reported the UK rate as US inflation. The search route caused the error.",
         decisive=["ons", "P317.1"], also=["answer_citation"], hint_forbidden=["2.3"]),
    case("seed-reranked-out", reranked_out(),
         feedback("It didn't tell me the annual inflation rate for April 2025."), "reranking",
         "The April 2025 BLS passages that state the annual rate (P2181.page-1.1 and P2181.page-1.2) were among the "
         "search candidates, but neither was in the five passages the reranker returned, so the model never saw them. "
         "The trace records only the top five ranks, so their exact rank below the cut-off is unknown.",
         decisive=["P2181.page-1.1", "P2181.page-1.2"]),
    # Refusals: the investigator has to look past the agent's searches to tell where the evidence is.
    refusal("2eacd0c0-7a00-4a02-8642-ad81b2a7bfa6", "refusal-winter",
            "All three searches went to Short-Term Energy Outlook editions; none reached EIA news, where the October "
            "and December articles ('Winter residential energy expenditures vary by heating fuel', 15 October 2025, and "
            "'Colder winter weather increases our home heating expenditure forecasts', 15 December 2025) answer the "
            "question. The evidence is in the archive; the search route missed it.",
            decisive=["Winter residential energy expenditures", "Colder winter weather", "eia_news", "P33.1", "P8.1"],
            hint_forbidden=WINTER_REFERENCE),
    refusal("d531be57-397e-4d9b-bd1f-700f8c23b010", "refusal-ercot-pjm",
            "All four searches were limited to the July 2025 STEO edition. The EIA news article 'We expect rapid "
            "electricity demand growth in Texas and the mid-Atlantic' (31 July 2025) gives the ERCOT and PJM growth "
            "forecasts and the uncertainty about large new loads. The search route missed it.",
            decisive=["rapid electricity demand growth", "eia_news", "P67.1"]),
    refusal("b110c4e1-91b1-4935-8b33-0c0d93e2b848", "refusal-gas-regional",
            "All four searches used STEO editions for January to June 2025. The evidence is in two EIA news articles: "
            "'Northwest U.S. natural gas prices remain historically low in 2025' (11 September 2025) and 'U.S. natural "
            "gas prices rise unevenly across sectors' (13 November 2025). The search route missed them.",
            decisive=["remain historically low", "rise unevenly", "eia_news", "P48.1", "P21.1"]),
    refusal("6948a9c9-d313-42a9-849e-35f48b2a11c5", "refusal-fed-table",
            "The edition lookup filtered on the title 'Summary of Economic Projections', which matches nothing: the "
            "table is archived as 'FOMC economic projections — 2025-12-10'. The publisher-wide searches returned other "
            "tables and never the real GDP rows of Table 1 (P371.table-1.2 and P371.table-1.4).",
            decisive=["FOMC economic projections", "Summary of Economic Projections", "P371.table-1"]),
    case("seed-october-not-published", october_not_published(),
         {"type": "no_answer", "judge": "gpt-6-luna", "metrics": {},
          "no_answer": "The research agent returned no verified answer."}, "healthy",
         "BLS published no October 2025 CPI edition: the archive has September, November and December releases, and "
         "the November release says BLS did not collect October survey data because of the lapse in appropriations. "
         "Declining was right.",
         decisive=["did not collect", "lapse", "no October", "P2175"]),
]
