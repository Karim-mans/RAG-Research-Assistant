from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from deepeval.dataset import EvaluationDataset, Golden
from deepeval.test_case import ToolCall
import httpx
from openai import OpenAI

from evals import pacing
from evals.answer_quality.files import read_rows
from evals.agent.research import eval_all
from evals.agent.research.agent import structured
from evals.agent.research.dataset import CASES, cpi, dataset, search
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils import nodes

ARCHIVE = ROOT / "data/eia.sqlite3"
CATALOG_POINTER = ROOT / "data/eia.bm25s/CURRENT"
# Goldens that test how the agent handles an edition the archive does not hold.
ABSENT = {("bls", "2025-10")}


class StructuredCallTests(unittest.TestCase):
    def test_only_the_exactly_compared_fields_remain(self):
        call = ToolCall(name="search_articles", input_parameters={
            "query": "UK CPI", "source_id": "ons", "filing": None,
            "monthly_releases": {"release_family": "consumer_price_index", "title_contains": None,
                                 "months": ["2025-12", "2025-02"], "steo_section": None}})
        self.assertEqual(structured(call).input_parameters, cpi("ons", "2025-02", "2025-12").input_parameters)
        filing = ToolCall(name="search_articles", input_parameters={
            "query": "capex", "source_id": "company_filings",
            "filing": {"company": "3M", "period": "2018", "statement": None, "line_items": ["capital expenditure"]}})
        self.assertEqual(structured(filing).input_parameters,
                         {"source_id": "company_filings", "filing": {"company": "3M", "period": "2018"}})
        self.assertEqual(structured(ToolCall(name="read_context", input_parameters={"ref": "P2.1"})).input_parameters, {})
        self.assertEqual(structured(ToolCall(name="search_articles", input_parameters={"query": "gas"})).input_parameters, {})


@unittest.skipUnless(ARCHIVE.is_file() and CATALOG_POINTER.is_file(), "needs the local archive and keyword index")
class GoldenTests(unittest.TestCase):
    def test_goldens_ask_for_editions_and_publishers_the_archive_holds(self):
        catalog = CATALOG_POINTER.parent / CATALOG_POINTER.read_text().strip() / "passages.sqlite3"
        with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as db, \
                closing(sqlite3.connect(ARCHIVE.resolve().as_uri() + "?mode=ro", uri=True)) as archive:
            publishers = {row[0] for row in db.execute("SELECT DISTINCT source_id FROM releases")}
            cpi_months = set(db.execute("SELECT source_id, reference_period FROM releases "
                                        "WHERE release_family = 'consumer_price_index'"))
            steo_editions = {row[0] for row in archive.execute(
                "SELECT metadata_json->>'$.edition' FROM source_assets WHERE source_id = 'eia_steo' AND kind = 'report'")}
        for golden in dataset.goldens:
            self.assertIn(golden.name, CASES)
            self.assertEqual(golden.input, CASES[golden.name]["question"])
            for tool in golden.expected_tools:
                fields = tool.input_parameters
                self.assertIn(fields["source_id"], publishers, golden.name)
                releases = fields.get("monthly_releases", {})
                for month in releases.get("months", []):
                    if releases.get("release_family") == "consumer_price_index":
                        held = (fields["source_id"], month) in cpi_months
                        self.assertEqual(held, (fields["source_id"], month) not in ABSENT, (golden.name, month))
                    else:
                        self.assertIn(month, steo_editions, golden.name)


class ArgumentAndRepeatTests(unittest.TestCase):
    def test_reworded_searches_over_the_same_editions_are_flagged(self):
        cpi = {"release_family": "consumer_price_index", "months": ["2025-12", "2025-02"]}
        calls = [{"name": "search_articles", "args": {"query": "UK CPI annual rate February December", "source_id": "ons",
                                                       "monthly_releases": cpi}},
                 {"name": "read_context", "args": {"ref": "P1.1"}},
                 {"name": "search_articles", "args": {"query": "UK annual CPI rate December February", "source_id": "ons",
                                                       "monthly_releases": {**cpi, "months": ["2025-02", "2025-12"]}}},
                 {"name": "search_articles", "args": {"query": "UK CPI annual rate February December", "source_id": "ons",
                                                       "monthly_releases": {**cpi, "months": ["2026-02"]}}}]
        # The same editions in another order and reworded is a repeat; other months are a new lookup.
        self.assertEqual(eval_all.reworded_repeats(calls), [("call 1", "call 3")])
        self.assertEqual(eval_all.reworded_repeats(calls[:2]), [])

    def test_recorded_calls_carry_what_each_parameter_does(self):
        from evals.agent.research.agent import DESCRIPTIONS
        from scripts.rag_assistant.research_agent.utils.tools import BY_NAME

        self.assertLessEqual(set(DESCRIPTIONS), set(BY_NAME))
        self.assertIn("monthly_releases.months", DESCRIPTIONS["search_articles"])

    def test_task_completion_has_no_fixed_task(self):
        with patch.dict(os.environ, OPENAI_API_KEY="offline"):
            task_completion = eval_all.build_metrics()[0]["task_completion"]
        self.assertIsNone(task_completion.task)


class EvalLoopTests(unittest.TestCase):
    def test_runs_are_paced_for_the_cohere_rate_limit(self):
        goldens = EvaluationDataset(goldens=[Golden(name=n, input="Q?", expected_tools=[search("ons")]) for n in "abc"])
        # Run 1 starts at 0 and takes 3 s, so run 2 waits 22 s and starts at 25; it takes 35 s, so run 3 needs no wait.
        clock = iter([0.0, 3.0, 25.0, 60.0, 60.0])
        with patch.dict(os.environ, OPENAI_API_KEY="offline"), patch.object(eval_all, "run", return_value=("A.", [])), \
                patch.object(pacing, "monotonic", side_effect=lambda: next(clock)), \
                patch.object(pacing, "sleep") as wait:
            with TemporaryDirectory() as tmp:
                checkpoint = Path(tmp) / "answers.jsonl"
                # A judge failure after collection must not lose the agent runs.
                with patch.object(eval_all, "evaluate", side_effect=RuntimeError("judge rate limit")), \
                        self.assertRaises(RuntimeError):
                    eval_all.score(goldens, ["tool_correctness"], None, print_results=False, checkpoint=checkpoint)
                self.assertEqual([r["id"] for r in read_rows(checkpoint)], ["a", "b", "c"])
            clock = iter([0.0, 3.0, 25.0, 60.0, 60.0])
            wait.reset_mock()
            rows = eval_all.score(goldens, ["tool_correctness"], None, print_results=False, pace=25)
        self.assertEqual(len(rows), 3)
        self.assertEqual([c.args[0] for c in wait.call_args_list], [22.0, 0.0])
        self.assertEqual(eval_all.TRIAL_PACE, 31)

    """Run the real graph against an in-memory OpenAI server and score it with the deterministic metrics."""

    def test_trace_and_tool_metrics_are_saved_per_golden(self):
        steps = [("search_articles", {"query": "UK CPI", "source_id": "ons"}),
                 ("search_articles", {"query": "UK CPI", "source_id": "ons"}),
                 ("finish_answer", {"claims": [dict(statement="CPI rose 3.0%.", ref="P2.1", quote="CPI rose 3.0%.")],
                                    "limitation": None})]

        def respond(request):
            history = json.loads(request.content)["input"]
            name, args = steps[sum(item.get("type") == "function_call_output" for item in history)]
            output = [{"type": "function_call", "id": "fc", "call_id": f"call_{len(history)}", "name": name,
                       "arguments": json.dumps(args), "status": "completed"}]
            return httpx.Response(200, json={"id": "resp", "object": "response", "created_at": 1,
                                             "status": "completed", "model": "offline", "output": output})

        meta = dict(snapshot_id=2, content_hash="abc", canonical_url="https://example.org/cpi", title="CPI",
                    published_on="2026-01-01", retrieved_at="2026-01-01", paragraph_start=1, paragraph_end=1)
        collection = Mock()
        collection.count.return_value = 1
        collection.query.return_value = {"ids": [["doc:2:abc:1"]], "documents": [["CPI rose 3.0%."]],
                                         "metadatas": [[meta]], "distances": [[0.1]]}
        goldens = EvaluationDataset(goldens=[
            Golden(name="right-publisher", input="What was UK CPI?", expected_tools=[search("ons")]),
            Golden(name="wrong-publisher", input="What was US CPI?", expected_tools=[search("bls")]),
        ])
        with patch.dict(os.environ, OPENAI_API_KEY="offline"), \
                patch("scripts.retrieval.rerank.cohere_client") as cohere, \
                httpx.Client(transport=httpx.MockTransport(respond)) as http, \
                OpenAI(api_key="offline", http_client=http, max_retries=0) as client, \
                patch.object(nodes, "llm", nodes.llm.model_copy(update={"root_client": client})):
            cohere.return_value.rerank.side_effect = lambda **kw: SimpleNamespace(
                results=[SimpleNamespace(index=0, relevance_score=1.0)])
            rows = eval_all.score(goldens, ["agent_loop_detection", "tool_correctness"], collection,
                                  archive=Path("/nonexistent/archive.sqlite3"), print_results=False)

        right, wrong = rows
        self.assertEqual([c["name"] for c in right["tool_calls"]], ["search_articles", "search_articles"])
        self.assertEqual(right["answer"], "CPI rose 3.0%. [P2.1]")
        self.assertEqual(set(right["scores"]), {"agent_loop_detection", "tool_correctness"})
        self.assertEqual(right["scores"]["tool_correctness"], 1.0)
        self.assertLess(wrong["scores"]["tool_correctness"], 1.0)
        self.assertTrue(all(isinstance(row["reasons"]["agent_loop_detection"], str) for row in rows))
