import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from evals.agent.investigator import checks, eval_all
from evals.agent.investigator.cases import CASES
from scripts.rag_assistant.investigator_agent.utils import tools
from scripts.rag_assistant.investigator_agent.utils.data import load_trace
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis

BY_NAME = {case["name"]: case for case in CASES}


class GoldenTest(unittest.TestCase):
    """The goldens must read like real saved runs, and each seeded fault must be the one its label names."""

    def setUp(self):
        self.scratch = Path(self.enterContext(TemporaryDirectory()))

    def trace(self, case):
        folder = eval_all.save_run(self.scratch / case["name"], case["run"])
        return load_trace(folder / "answers.jsonl", case["run"]["run_id"])

    def test_every_golden_loads_and_its_traces_point_at_visible_passages(self):
        self.assertEqual(len({c["run"]["run_id"] for c in CASES}), len(CASES))
        for case in CASES:
            with self.subTest(case["name"]):
                trace = self.trace(case)
                self.assertIn(case["stage"], Diagnosis.model_fields["stage"].annotation.__args__)
                for search in trace.searches.values():
                    self.assertLessEqual(set(search.get("selected_refs", [])), set(search.get("candidate_refs", [])))
                for call in trace.model_calls.values():
                    self.assertLessEqual(set(call["ordered_evidence"]), set(trace.passages_by_ref))

    def test_seeded_faults_are_exactly_what_their_labels_say(self):
        misstated = self.trace(BY_NAME["seed-misstated"])
        self.assertIn("2.8% year over year", misstated.actual_answer)
        self.assertIn("2.3 percent", misstated.passages_by_ref["P2181.page-1.1"].text)

        publisher = self.trace(BY_NAME["seed-wrong-publisher"])
        self.assertEqual({s["source_id"] for s in publisher.searches.values()}, {"ons"})
        self.assertEqual(list(publisher.passages_by_ref), ["P317.1"])

        # The model saw no passage stating the April annual rate. Both that do were candidates, and, as in a real
        # ungrouped search, the trace ranks only the five passages the reranker returned.
        reranked = self.trace(BY_NAME["seed-reranked-out"])
        search = reranked.searches["search-1"]
        self.assertLessEqual({"P2181.page-1.1", "P2181.page-1.2"}, set(search["candidate_refs"]))
        self.assertEqual(search["ranked_refs"], search["selected_refs"])
        self.assertEqual(len(search["ranked_refs"]), search["ranking_requested"])
        self.assertFalse({"P2181.page-1.1", "P2181.page-1.2"} & set(search["ranked_refs"]))
        self.assertFalse(any("2.3 percent" in p.text for p in reranked.passages_by_ref.values()))

        # The healthy and judge-error goldens keep the correct answer; only their triggers differ.
        original = BY_NAME["seed-healthy"]["run"]
        self.assertIn("2.3% year over year", original["actual_answer"])
        self.assertEqual(BY_NAME["seed-judge-wrong"]["run"]["actual_answer"], original["actual_answer"])

    def test_the_investigator_tools_read_a_golden(self):
        case = BY_NAME["seed-reranked-out"]
        folder = eval_all.save_run(self.scratch / case["name"], case["run"])
        config = {"configurable": {"investigator_exports": {case["name"]: folder / "answers.jsonl"}}}
        trace = tools.get_run_trace.invoke({"run_id": case["name"]}, config=config)
        self.assertEqual(trace["search_ids"], ["search-1"])
        search = tools.get_search_trace.invoke({"run_id": case["name"], "search_id": "search-1"}, config=config)
        self.assertEqual(search["observation"]["ranking_requested"], 5)


class CheckTest(unittest.TestCase):
    def diagnosis(self, stage, evidence="", hint=None):
        return Diagnosis(stage=stage, evidence=evidence, retry_hint=hint)

    def test_stage_accepts_the_label_and_listed_alternatives(self):
        case = BY_NAME["seed-wrong-publisher"]
        self.assertEqual(checks.stage(case, self.diagnosis("retrieval"))[0], 1.0)
        self.assertEqual(checks.stage(case, self.diagnosis("answer_citation"))[0], 1.0)
        self.assertEqual(checks.stage(case, self.diagnosis("healthy"))[0], 0.0)

    def test_decisive_evidence_must_be_named(self):
        case = BY_NAME["seed-reranked-out"]
        self.assertEqual(checks.decisive_evidence(case, self.diagnosis("reranking", "P2181.page-1.1 ranked sixth"))[0], 1.0)
        self.assertEqual(checks.decisive_evidence(case, self.diagnosis("reranking", "The ranking lost it."))[0], 0.0)
        # A precise retry hint counts too: that is where a found title belongs.
        winter = BY_NAME["refusal-winter"]
        hinted = self.diagnosis("retrieval", "Only STEO editions were searched.",
                                hint="Search eia_news for 'Winter residential energy expenditures vary by heating fuel'.")
        self.assertEqual(checks.decisive_evidence(winter, hinted)[0], 1.0)

    def test_ids_must_come_from_the_prompt_or_a_tool_result(self):
        messages = [HumanMessage("Investigate run x."), AIMessage("P9.9 looks relevant"),
                    ToolMessage('{"evidence_refs": ["P2181.page-1.1"], "search_ids": ["search-1"]}', tool_call_id="1")]
        seen = self.diagnosis("healthy", "search-1 returned P2181.page-1.1.")
        self.assertEqual(checks.grounded(seen, messages)[0], 1.0)
        # Mentioned only in the investigator's own message, never returned by a tool.
        invented = self.diagnosis("healthy", "P9.9 and call-3 support it.")
        self.assertEqual(checks.grounded(invented, messages), (0.0, "Mentions IDs it never saw: P9.9, call-3."))

    def test_retry_hint_is_required_safe_and_only_for_retry_stages(self):
        case = BY_NAME["seed-misstated"]
        self.assertEqual(checks.retry_hint(case, self.diagnosis("answer_citation", hint="Re-read P2181.page-1.1."))[0], 1.0)
        self.assertEqual(checks.retry_hint(case, self.diagnosis("answer_citation"))[0], 0.0)
        self.assertEqual(checks.retry_hint(case, self.diagnosis("answer_citation", hint="The rate is 2.3%."))[0], 0.0)
        self.assertEqual(checks.retry_hint(case, self.diagnosis("healthy", hint="Search BLS."))[0], 0.0)
        winter = BY_NAME["winter-steo-route"]
        leak = self.diagnosis("retrieval", hint="Find where EIA expected weather similar to or milder than last winter.")
        self.assertEqual(checks.retry_hint(winter, leak)[0], 0.0)


class ScoreTest(unittest.TestCase):
    def test_checks_score_each_golden_without_a_judge(self):
        def fake(run_id, reason, *, run_dir, graph):
            self.assertEqual(json.loads(reason), next(c for c in cases if c["run"]["run_id"] == run_id)["trigger"])
            self.assertTrue((run_dir / "answers.jsonl").is_file())
            diagnosis = Diagnosis(stage="retrieval", evidence="Only eia_steo was searched (search-1).",
                                  retry_hint="Search EIA news articles for the Winter Fuels Outlook.")
            return {"structured_response": diagnosis,
                    "messages": [HumanMessage(f"Investigate this answer, run {run_id}."),
                                 ToolMessage('{"search_ids": ["search-1"]}', tool_call_id="1")]}

        cases = [BY_NAME["winter-steo-route"], BY_NAME["seed-healthy"]]
        # DeepEval builds its judge on construction, so it needs a key even for metrics this test skips.
        with patch.dict(os.environ, OPENAI_API_KEY="offline"), \
             patch.object(eval_all, "run_investigation", side_effect=fake), \
             patch.object(eval_all, "CallbackHandler"):
            rows = eval_all.score(cases, eval_all.CHECKS, print_results=False)
        winter, healthy = rows
        self.assertEqual(winter["passed"], dict.fromkeys(eval_all.CHECKS, True))
        self.assertEqual(healthy["passed"]["stage"], False)
        self.assertEqual(healthy["passed"]["retry_hint"], True)
        self.assertEqual(healthy["expected_stage"], "healthy")
