from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import Mock, patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from openai import OpenAI

from scripts import monitoring
from scripts.rag_assistant.research_agent.runner import ask
from scripts.rag_assistant.research_agent.utils.citations import INSUFFICIENT, render
from scripts.rag_assistant.research_agent.utils.nodes import MAX_RETRIEVALS
from scripts.rag_assistant.research_agent.utils.objects import Finish, Search
from scripts.rag_assistant.research_agent.utils.tools import TOOLS
from scripts.rag_assistant.research_agent.utils import evidence, tools
from scripts.retrieval.rerank import RerankError, rerank_passages
from scripts.retrieval.search import SearchRequest, Shown


def response(name, **args):
    return AIMessage(content=[], tool_calls=[{"name": name, "args": args, "id": str(uuid4())}],
                     response_metadata={"status": "completed"})


def first_search(needs=None, **search):
    """The first step's search: a list of parts, with the coverage check's needs when it is on."""
    return response("search_articles", parts=[search], **({} if needs is None else {"needs": needs}))


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.reranker = self.enterContext(patch("scripts.retrieval.rerank.cohere_client")).return_value
        self.reranker.rerank.side_effect = lambda **kw: SimpleNamespace(
            results=[SimpleNamespace(index=i, relevance_score=1.0) for i in range(kw["top_n"])])
        self.collection = Mock()
        self.collection.count.return_value = 1
        self.meta = dict(snapshot_id=2, content_hash="abc", canonical_url="https://example.com/gas",
                         title="Gas storage", published_on="2026-11-18", retrieved_at="2026-11-18",
                         paragraph_start=2, paragraph_end=2)
        self.collection.query.return_value = {
            "ids": [["doc:2:abc:1"]], "documents": [["Working gas stocks increased."]],
            "metadatas": [[self.meta]], "distances": [[0.25]],
        }

    def mock_model(self):
        self.llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.invoke = self.llm.bind_tools.return_value.invoke

    def test_graph_executes_registered_langchain_tools(self):
        from langchain_core.callbacks import BaseCallbackHandler
        from langchain_core.messages import HumanMessage
        from langchain_core.tools import BaseTool
        from scripts.rag_assistant.research_agent.agent import graph
        from scripts.rag_assistant.research_agent.utils import coverage
        from scripts.rag_assistant.research_agent.utils.states import AgentContext

        for selected in [*TOOLS, coverage.planned_search, coverage.revised_finish, coverage.assess_coverage]:
            self.assertIsInstance(selected, BaseTool)
            self.assertNotIn("config", selected.tool_call_schema.model_fields)

        calls = []

        class ToolCalls(BaseCallbackHandler):
            def on_tool_start(self, serialized, input_str, *, inputs, **kwargs):
                calls.append((serialized["name"], inputs))

        self.enterContext(patch.dict(os.environ, RAG_COVERAGE_CHECK="off"))
        self.mock_model()
        claim = {"ref": "P2.1", "quote": "stocks increased", "statement": "Stocks increased."}
        self.invoke.side_effect = [first_search(query="stocks"),
                                   response("finish_answer", claims=[claim], limitation=None)]
        ctx = AgentContext(collection=self.collection, db_path=Path("."), client=None, run=monitoring.AgentRun("test"),
                           keywords=None, filters=None, reranker=rerank_passages)
        result = graph.invoke({"messages": [HumanMessage(content="What happened to gas stocks?")]},
                              context=ctx, config={"callbacks": [ToolCalls()]})
        self.assertEqual(calls, [("search_articles", {"parts": [{"query": "stocks"}]}),
                                 ("finish_answer", {"claims": [claim], "limitation": None})])
        self.assertIn("Stocks increased. [P2.1]", result["answer"])

    def test_studio_thread_runs_each_question_with_fresh_evidence(self):
        from langgraph.checkpoint.memory import InMemorySaver
        from langsmith.utils import tracing_is_enabled
        from scripts.rag_assistant import graph as studio

        self.mock_model()
        review_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline", RAG_INVESTIGATE_THRESHOLDS="{}",
                                    RAG_LIVE_RUN_DIR=review_dir))
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.article_embedder"))
        chroma = self.enterContext(patch("scripts.rag_assistant.research_agent.runner.chromadb.PersistentClient"))
        chroma.return_value.get_collection.return_value = self.collection
        archive_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.ROOT", archive_dir))
        runtime = SimpleNamespace(access_context="threads.create_run")
        memory = InMemorySaver()
        config = {"configurable": {"thread_id": "studio-test"}}
        results = []
        for question in ("Gas stocks rose.", "Oil stocks fell."):
            self.collection.query.return_value["documents"] = [[question]]
            replies = iter([first_search(query=question),
                            response("finish_answer", claims=[dict(statement=question, ref="P2.1", quote=question)],
                                     limitation=None)])

            def respond(messages, **kwargs):
                self.assertFalse(tracing_is_enabled())
                return next(replies)

            self.invoke.side_effect = respond
            with self.assertLogs(monitoring.logger) as logs, studio.make_graph(runtime) as workflow:
                graph = workflow.builder.compile(checkpointer=memory)
                results.append(graph.invoke({"question": question}, config))
            self.assertEqual(json.loads(logs.records[0].getMessage())["outcome"], "cited_answer")
            self.assertIn(question, results[-1]["answer"])
            self.assertEqual(len(results[-1]["trace"]), 2)
        self.assertNotIn("Gas stocks rose.", results[1]["answer"])
        self.assertNotEqual(results[0]["run_id"], results[1]["run_id"])

    def test_model_can_expand_evidence_and_cite_the_exact_snapshot(self):
        self.mock_model()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "articles.sqlite3"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE snapshots(id INTEGER, content_hash TEXT, url TEXT, document_json TEXT)")
            paragraphs = ["At season end stocks were 3,810 Bcf.", "Working gas stocks increased.", "Demand rose."]
            db.execute("INSERT INTO snapshots VALUES (2, 'abc', ?, ?)",
                       (self.meta["canonical_url"], json.dumps({"paragraphs": paragraphs})))
            db.commit()
            db.close()
            self.invoke.side_effect = [
                first_search(query="working gas stocks"),
                response("read_context", ref="P2.1"),
                response("finish_answer", claims=[dict(statement=paragraphs[0], ref="P2.1-context",
                                                       quote="stocks were 3,810 Bcf.")], limitation=""),
            ]
            result = ask("How much gas?", self.collection, path)
        self.reranker.rerank.assert_called_once()
        self.assertIn("Cohere", result.trace[0])
        self.assertIn("3,810 Bcf.", result.answer)
        self.assertIn("paragraphs 1–3", result.answer)
        self.assertIn("P2.1 0.7500", result.trace[0])
        self.assertIn(self.meta["canonical_url"], result.answer)
        # The executed tool calls come back in order, for the agent evals.
        self.assertEqual([c["name"] for c in result.tool_calls], ["search_articles", "read_context", "finish_answer"])
        self.assertEqual(result.tool_calls[0]["args"]["query"], "working gas stocks")
        self.assertEqual(result.tool_calls[1]["args"], {"ref": "P2.1"})

    def test_the_first_search_runs_each_part_separately(self):
        from scripts.rag_assistant.research_agent.utils.tools import MAX_PARTS

        self.mock_model()
        parts = [{"query": f"part {n}"} for n in range(MAX_PARTS + 1)]
        seen = []

        def decide(messages, **kwargs):
            seen.append(messages)
            return next(steps)

        steps = iter([response("search_articles", parts=parts), response("finish_answer", claims=[], limitation=None)])
        self.invoke.side_effect = decide
        with patch.object(tools, "shown_passages", wraps=tools.shown_passages) as searched, \
                self.assertLogs(monitoring.logger) as log:
            result = ask("Compare three things.", self.collection, Path("."))
        # Each part is its own search with its own query, and counts toward the search budget.
        self.assertEqual([call.args[1].query for call in searched.call_args_list], ["part 0", "part 1", "part 2"])
        self.assertEqual(json.loads(log.records[0].getMessage())["retrievals"], MAX_PARTS)
        self.assertEqual([c["args"] for c in result.tool_calls[:-1]], parts[:MAX_PARTS])
        self.assertIn(f"Only the first {MAX_PARTS} parts were searched.", str(seen[1][-1].content))
        # With one step left, the agent may still read or search once more before it must finish.
        self.assertEqual(self.llm.bind_tools.call_args_list[1].kwargs["tool_choice"], "required")

    def test_citation_correction_rejects_unknown_refs_and_fabricated_quotes(self):
        self.mock_model()
        bad_ref = dict(statement="Storage rose.", ref="P99.1", quote="stocks increased.")
        bad_quote = dict(statement="Storage rose.", ref="P2.1", quote="stocks doubled.")
        self.invoke.side_effect = [
            first_search(query="gas"), response("finish_answer", claims=[bad_ref], limitation=""),
            response("finish_answer", claims=[bad_quote], limitation=""),
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = ask("What happened?", self.collection, Path("."))
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["outcome"], summary["citation_repairs"]), ("citation_failure", 1))
        self.assertIn("could not produce verifiable citations", result.answer)
        self.assertNotIn("Storage rose", result.answer)
        self.assertIsNone(result.cited)
        self.assertIn("citation correction", result.trace[-2])

    def test_citation_repair_identifies_the_source_and_accepts_a_corrected_quote(self):
        self.mock_model()
        claim = dict(statement="Gas stocks increased.", ref="P2.1", quote="invented quote")
        self.invoke.side_effect = [
            first_search(query="gas stocks"),
            response("finish_answer", claims=[claim], limitation=None),
            response("finish_answer", claims=[dict(claim, quote="gas stocks increased.")], limitation=None),
        ]
        result = ask("How did gas stocks change?", self.collection, Path("."))
        repair = json.loads(self.invoke.call_args.args[0][-1].content)
        self.assertIn("P2.1 needs an exact supporting quote", repair["error"])
        self.assertEqual(repair["available_refs"], ["P2.1"])
        self.assertIn("Gas stocks increased. [P2.1]", result.answer)

    def test_agent_can_search_again_and_must_finish_at_the_limit(self):
        self.mock_model()
        self.invoke.side_effect = [
            first_search(query="follow-up 0"),
            *(response("search_articles", query=f"follow-up {i}") for i in range(1, MAX_RETRIEVALS)),
            response("finish_answer", claims=[], limitation=""),
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = ask("An uncovered question", self.collection, Path("."))
        self.assertEqual(json.loads(log.records[0].getMessage())["outcome"], "insufficient_evidence")
        self.assertEqual(self.collection.query.call_count, MAX_RETRIEVALS)
        self.assertEqual(self.llm.bind_tools.call_args.kwargs["tool_choice"], "finish_answer")
        self.assertEqual(result.answer, INSUFFICIENT)
        self.assertIsNone(result.cited)

    def test_filtered_searches_get_one_open_search_before_giving_up(self):
        from scripts.rag_assistant.research_agent.utils.nodes import OPEN_SEARCH

        self.mock_model()
        seen = []

        def decide(messages, **kwargs):
            seen.append(messages)
            return next(steps)

        steps = iter([
            first_search(query="winter outlook", source_id="eia_steo"),
            response("finish_answer", claims=[], limitation="The outlook editions do not give household costs."),
            response("search_articles", query="winter household heating costs"),
            response("finish_answer", claims=[], limitation="Still not found."),
        ])
        self.invoke.side_effect = decide
        with patch.object(tools, "shown_passages", wraps=tools.shown_passages) as searched, \
                self.assertLogs(monitoring.logger) as log:
            result = ask("What changed in the winter outlook?", self.collection, Path("."))
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (1, "insufficient_evidence"))
        self.assertEqual(searched.call_count, 2)
        # The nudge names the filter that was used, and the next step had to be a search.
        self.assertIn(OPEN_SEARCH.format(scope="eia_steo"), str(seen[2][-1].content))
        self.assertEqual(self.llm.bind_tools.call_args_list[2].kwargs["tool_choice"], "search_articles")
        self.assertEqual(result.answer, INSUFFICIENT)

    def test_a_cited_answer_with_a_gap_is_left_to_review(self):
        self.mock_model()
        self.invoke.side_effect = [
            first_search(query="gas storage", source_id="eia_news"),
            response("finish_answer", claims=[{"statement": "Working gas stocks increased.", "ref": "P2.1",
                                               "quote": "Working gas stocks increased."}],
                     limitation="The regional split was not found."),
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = ask("How did storage change?", self.collection, Path("."))
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (0, "cited_answer"))
        self.assertIn("Evidence gap: The regional split was not found.", result.answer)
        cited = result.cited
        self.assertEqual(cited.claims, [{"statement": "Working gas stocks increased.",
                                         "citations": [{"ref": "P2.1", "quote": "Working gas stocks increased."}]}])
        self.assertEqual(cited.gap, "The regional split was not found.")
        self.assertEqual(cited.sources["P2.1"], {"title": "Gas storage", "date": "2026-11-18", "snapshot_id": 2,
                                                 "locator": "paragraphs 2–2", "url": "https://example.com/gas"})
        self.assertEqual(result.answer, render(cited))

    def test_a_failed_reply_after_the_open_search_returns_the_earlier_draft(self):
        self.mock_model()
        cut_off = AIMessage(content=[], tool_calls=[], response_metadata={"status": "incomplete",
                                                                          "incomplete_details": {"reason": "max_output_tokens"}})
        self.invoke.side_effect = [
            first_search(query="winter outlook", source_id="eia_steo"),
            response("finish_answer", claims=[], limitation="The editions do not give household costs."),
            response("search_articles", query="winter household heating costs"),
            cut_off,
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = ask("What changed in the winter outlook?", self.collection, Path("."))
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (1, "insufficient_evidence"))
        self.assertEqual(result.answer, INSUFFICIENT)

    def test_a_failed_open_search_returns_the_earlier_draft(self):
        self.mock_model()
        ranked = self.reranker.rerank.side_effect
        self.reranker.rerank.side_effect = [ranked(top_n=1), TimeoutError("read timeout")]
        self.invoke.side_effect = [
            first_search(query="winter outlook", source_id="eia_steo"),
            response("finish_answer", claims=[], limitation="The editions do not give household costs."),
            response("search_articles", query="winter household heating costs"),
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = ask("What changed in the winter outlook?", self.collection, Path("."))
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (1, "insufficient_evidence"))
        self.assertEqual(result.answer, INSUFFICIENT)
        self.assertIsNone(result.cited)
        self.assertIn("the earlier draft is returned", result.trace[-1])

    def test_the_schema_offers_only_real_publishers(self):
        from langchain_core.utils.function_calling import convert_to_openai_tool
        from pydantic import ValidationError
        from scripts.rag_assistant.research_agent.utils import coverage, tools
        from scripts.rag_assistant.research_agent.utils.objects import Search
        from scripts.sources.publishers import PUBLISHERS

        with self.assertRaises(ValidationError):
            Search(query="gas", source_id="eia")
        self.assertIsNone(Search(query="gas").source_id)
        for tool in (tools.search_articles, tools.plan_searches, coverage.planned_search):
            schema = json.dumps(convert_to_openai_tool(tool, strict=True))
            self.assertIn(json.dumps({"enum": list(PUBLISHERS), "type": "string"}), schema)
        description = Search.model_fields["source_id"].description
        for source_id in PUBLISHERS:
            self.assertIn(source_id, description)

    def test_a_cut_off_reply_says_why(self):
        from scripts.rag_assistant.research_agent.utils.nodes import checked_tool_message

        cut_off = AIMessage(content=[], tool_calls=[], response_metadata={"status": "incomplete",
                                                                          "incomplete_details": {"reason": "max_output_tokens"}})
        with self.assertRaisesRegex(RuntimeError, "status incomplete, reason max_output_tokens"):
            checked_tool_message(cut_off, None)

    def test_an_open_search_or_a_full_answer_needs_no_nudge(self):
        self.mock_model()
        self.invoke.side_effect = [first_search(query="gas storage"),
                                   response("finish_answer", claims=[], limitation="Not found.")]
        with self.assertLogs(monitoring.logger) as log:
            ask("An uncovered question", self.collection, Path("."))
        self.assertEqual(json.loads(log.records[0].getMessage())["search_nudges"], 0)

    def test_agent_cites_a_row_from_the_whole_table_of_a_table_passage(self):
        self.mock_model()
        meta = {**self.meta, "pdf_page": 8, "table": 2, "evidence_type": "pdf_table", "section": "page-8-table-2",
                "locator": "PDF p. 8, detected table 2, rows 2\u20133", "source_link": "https://example.org/report.pdf#page=8"}
        self.collection.query.return_value.update(ids=[["doc:2:abc:page-8-table-2.1"]], metadatas=[[meta]],
                                                  documents=[["Report · PDF p. 8, table 2\n\nRainfall (mm) / January / 4.5"]])
        # The search returns the January part of the table; March is in the rest of it.
        ref = "P2.page-8-table-2.1"
        whole = dict(meta, text="Rainfall (mm) / January / 4.5\nRainfall (mm) / March / 17.25",
                     locator="PDF p. 8, detected table 2, rows 2\u20134")
        claims = [dict(statement="March rainfall was 17.25 mm.", ref=ref + "-table", quote="March / 17.25", table_value=True)]
        self.invoke.side_effect = [first_search(query="March rainfall"),
                                   response("read_context", ref=ref),
                                   response("finish_answer", claims=claims, limitation=None)]
        with patch.object(evidence, "load_whole_table", return_value=whole) as table:
            answer = ask("What was March rainfall?", self.collection, Path(".")).answer
        table.assert_called_once()
        self.assertIn("March rainfall was 17.25 mm. [P2.page-8-table-2.1-table]", answer)
        self.assertIn("#page=8", answer)
        self.assertNotIn("inspect_pdf_table", [t.name for t in TOOLS])

    def test_concurrent_questions_keep_their_evidence_and_budgets_separate(self):
        overlap = Barrier(2)

        def ask_one(question):
            collection = Mock()
            collection.count.return_value = 1
            collection.query.return_value = {
                "ids": [["doc:2:abc:1"]], "documents": [[question]], "metadatas": [[self.meta]], "distances": [[0.1]],
            }

            # Use the real SDK and LangChain serializer with an in-memory HTTP transport.
            def respond(request):
                payload = json.loads(request.content)
                history = payload["input"]
                self.assertEqual(request.url.path, "/v1/responses")
                self.assertEqual(history[1]["content"], question)
                self.assertEqual(payload["model"], "offline-model")
                self.assertIs(payload["store"], False)
                self.assertIs(payload["parallel_tool_calls"], False)
                self.assertTrue(all(tool["strict"] for tool in payload["tools"]))
                self.assertEqual(payload["include"], ["reasoning.encrypted_content"])
                self.assertEqual(payload["max_output_tokens"], 4000)
                if len(history) == 2:
                    self.assertEqual(payload["tool_choice"]["name"], "search_articles")
                    overlap.wait(timeout=10)
                    name, args = "search_articles", {"parts": [{"query": question + " user@example.test"}]}
                else:
                    self.assertEqual(payload["tool_choice"], "required")
                    self.assertNotIn("user@example.test", request.content.decode())
                    self.assertEqual(history[-3]["encrypted_content"], "offline-reasoning")
                    self.assertEqual(json.loads(history[-2]["arguments"]), {"parts": [{"query": question + " [EMAIL]"}]})
                    self.assertEqual(history[-2]["call_id"], history[-1]["call_id"])
                    self.assertEqual(json.loads(history[-1]["output"])["P2.1"]["text"], question)
                    name = "finish_answer"
                    args = {"claims": [dict(statement=question, ref="P2.1", quote=question)], "limitation": None}
                items = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "offline-reasoning"},
                         {"type": "function_call", "id": "fc_1", "call_id": "call_" + name,
                          "name": name, "arguments": json.dumps(args), "status": "completed"}]
                return httpx.Response(200, json={"id": "resp_" + name, "object": "response", "created_at": 1,
                                                 "status": "completed", "model": payload["model"], "output": items})

            with httpx.Client(transport=httpx.MockTransport(respond)) as transport:
                with OpenAI(api_key="offline", http_client=transport, max_retries=0) as client:
                    return ask(question, collection, Path("."), client, model="offline-model")

        with ThreadPoolExecutor(max_workers=2) as pool:
            gas, oil = pool.map(ask_one, ("Gas rose.", "Oil fell."))
        self.assertNotEqual(gas.run_id, oil.run_id)
        self.assertIn("Gas rose. [P2.1]", gas.answer)
        self.assertIn("Oil fell. [P2.1]", oil.answer)

    def test_invalid_model_decisions_stop_before_retrieval(self):
        self.mock_model()
        search = response("search_articles", query="gas")
        incomplete = search.model_copy(update={"response_metadata": {"status": "incomplete"}})
        multiple = search.model_copy(update={"tool_calls": search.tool_calls * 2})
        wrong_first_tool = response("finish_answer", claims=[], limitation=None)
        for reply in (incomplete, multiple, wrong_first_tool, response("unavailable")):
            with self.subTest(reply=reply), self.assertRaises(RuntimeError):
                self.invoke.return_value = reply
                ask("Gas storage?", self.collection, Path("."))
        self.collection.query.assert_not_called()

    def test_coverage_retries_once_and_requires_explicit_unresolved_parts(self):
        self.enterContext(patch.dict(os.environ, RAG_COVERAGE_CHECK="on"))
        self.mock_model()
        needs = [{"detail": month + " stocks", "cpi_publisher": None, "month": None}
                 for month in ("October", "December")]
        claim = {"ref": "P2.1", "quote": "Working gas stocks increased.", "statement": "October stocks increased."}
        draft = {"claims": [claim], "limitation": None}
        self.invoke.side_effect = [
            first_search(query="winter stocks", needs=needs),
            response("finish_answer", **draft),
            response("assess_coverage", findings=[
                {"part": 0, "status": "answered", "support": [{"ref": "P2.1", "quote": claim["quote"]}]},
                {"part": 1, "status": "answered", "support": [{"ref": "P2.1", "quote": "fabricated"}]},
            ], followup={"query": "December stocks"}),
            response("finish_answer", **draft, resolutions=[{"part": 1, "status": "unresolved", "support": []}]),
        ]
        result = ask("Compare October and December stocks.", self.collection, Path("."))
        choices = [call.kwargs["tool_choice"] for call in self.llm.bind_tools.call_args_list]
        self.assertEqual(choices, ["search_articles", "required", "assess_coverage", "finish_answer"])
        self.assertEqual(self.reranker.rerank.call_count, 2)
        revision = self.invoke.call_args.args[0]
        searched = [m.tool_calls[0]["args"] for m in revision if isinstance(m, AIMessage)]
        self.assertEqual([args.get("query") or args["parts"][0]["query"] for args in searched],
                         ["December stocks", "winter stocks"])
        self.assertNotIn("fabricated", str(revision))
        self.assertIn("Coverage check → search.", result.trace)
        self.assertIn("Evidence gap:", result.answer)
        self.assertIn("December stocks", result.answer)

    def test_coverage_revises_from_existing_sources_without_search(self):
        self.enterContext(patch.dict(os.environ, RAG_COVERAGE_CHECK="on"))
        self.mock_model()
        needs = [{"detail": "Level and trend in gas stocks", "cpi_publisher": None, "month": None}]
        quote = "Working gas stocks increased."
        support = {"ref": "P2.1", "quote": quote}
        self.invoke.side_effect = [
            first_search(query="gas stocks", needs=needs),
            response("finish_answer", claims=[], limitation=None),
            response("assess_coverage", findings=[{"part": 0, "status": "omitted", "support": [support]}], followup=None),
            response("finish_answer", claims=[{**support, "statement": quote}], limitation=None,
                     resolutions=[{"part": 0, "status": "answered", "support": [support]}]),
        ]
        result = ask("Compare stocks.", self.collection, Path("."))
        self.assertEqual(self.reranker.rerank.call_count, 1)
        self.assertIn("Coverage check → revise.", result.trace)
        self.assertNotIn("Evidence gap:", result.answer)

    def test_a_coverage_gap_on_a_refusal_is_a_cited_answer_without_claims(self):
        self.enterContext(patch.dict(os.environ, RAG_COVERAGE_CHECK="on"))
        self.mock_model()
        needs = [{"detail": "Level of gas stocks", "cpi_publisher": None, "month": None}]
        self.invoke.side_effect = [
            first_search(query="gas stocks", needs=needs),
            response("finish_answer", claims=[], limitation=None),
            response("assess_coverage", findings=[{"part": 0, "status": "missing", "support": []}], followup=None),
            response("finish_answer", claims=[], limitation=None,
                     resolutions=[{"part": 0, "status": "unresolved", "support": []}]),
        ]
        result = ask("How high are gas stocks?", self.collection, Path("."))
        gap = "Could not verify from the retrieved evidence: Level of gas stocks."
        self.assertEqual(result.answer, INSUFFICIENT + "\nEvidence gap: " + gap)
        self.assertEqual((result.cited.claims, result.cited.gap, result.cited.sources), ([], gap, {}))

    def test_coverage_uses_metadata_for_a_reported_missing_edition(self):
        from scripts.rag_assistant.research_agent.utils.coverage import check

        needs = [{"detail": f"US annual CPI in {m}", "cpi_publisher": "bls", "month": m}
                 for m in ("2025-09", "2025-10")]
        run = monitoring.AgentRun("offline", coverage={"needs": needs, "unavailable_editions": [["bls", "2025-10"]]})
        evidence = {"P1": {"source_id": "bls", "reference_period": "2025-09", "release_family": "consumer_price_index",
                           "text": "The CPI rose 3 percent."}}
        draft = Finish.model_validate({"claims": [{"ref": "P1", "quote": "3 percent", "statement": "September was 3%."}],
                                       "limitation": "The October rate was unavailable."})
        self.assertIsNone(check(Mock(), run, "Compare the two months.", draft, evidence, 4))
        self.assertEqual(run.coverage["method"], "edition_metadata")
        self.assertEqual([f["status"] for f in run.coverage["findings"]], ["answered", "reported_gap"])
        self.assertEqual(run.usage.model_calls, 0)

    def test_coverage_skips_single_lookup_and_keeps_valid_draft_on_review_outage(self):
        self.enterContext(patch.dict(os.environ, RAG_COVERAGE_CHECK="on"))
        self.mock_model()
        draft = response("finish_answer", claims=[{"ref": "P2.1", "quote": "increased", "statement": "Gas increased."}],
                         limitation=None)
        for needs in ([], [{"detail": "A comparison", "cpi_publisher": None, "month": None}]):
            self.invoke.side_effect = [first_search(query="stocks", needs=needs), draft, RuntimeError()]
            result = ask("Gas stocks?", self.collection, Path("."))
            self.assertIn("Gas increased. [P2.1]", result.answer)
            self.assertEqual(self.invoke.call_count, 3 if needs else 2)
            self.invoke.reset_mock()

    def test_coverage_requires_fresh_evidence_for_a_previous_miss(self):
        from scripts.rag_assistant.research_agent.utils.coverage import Resolution, unresolved_parts

        run_review = {"needs": [{"detail": "October household bills"}], "outstanding": [0],
                      "prior_refs": ["P1"], "findings": [{"part": 0, "status": "missing"}]}
        for ref, expected in (("P1", ["October household bills"]), ("P2", [])):
            with self.subTest(ref=ref):
                evidence = {ref: {"text": "Household bills rose."}}
                proof = {"ref": ref, "quote": "bills rose"}
                draft = Finish.model_validate({"claims": [{"statement": "Bills rose.", **proof}], "limitation": None})
                resolution = Resolution(part=0, status="answered", support=[proof])
                self.assertEqual(unresolved_parts(run_review, draft, evidence, [resolution]), expected)

    def test_coverage_budget_exhausted_permits_only_revision(self):
        from scripts.rag_assistant.research_agent.utils.coverage import check

        run = monitoring.AgentRun("offline", retrievals=4, coverage={"needs": [
            {"detail": "household costs", "cpi_publisher": None, "month": None}]})
        review = Mock()
        review.bind_tools.return_value.invoke.return_value = response("assess_coverage",
            findings=[{"part": 0, "status": "missing", "support": []}], followup={"query": "costs"})
        result = check(review, run, "How did costs change?", Finish(claims=[], limitation=None), {}, 4)
        self.assertEqual(run.coverage["action"], "revise")
        self.assertNotIn("followup", run.coverage)
        self.assertEqual(result["parts"], {0: "household costs"})

    def test_coverage_changes_repeated_monthly_scope_but_keeps_new_months(self):
        from scripts.rag_assistant.research_agent.utils.coverage import recovery_search
        from scripts.rag_assistant.research_agent.utils.objects import Search

        prior = {"s1": {"route": "hybrid", "source_id": "bls",
                        "requested": {"reference_months": ["2025-10", "2025-12"]}}}
        retry = Search(query="household bills", source_id="bls", reference_months=["2025-10", "2025-12"])
        broader = recovery_search(retry, prior)
        self.assertEqual(broader.reference_months, [])
        self.assertIsNone(broader.source_id)
        self.assertEqual(broader.query, "2025-10 2025-12 household bills")
        unscoped = retry.model_copy(update={"source_id": None})
        self.assertEqual(recovery_search(unscoped, {}).reference_months, [])
        retry.reference_months = ["2026-01"]
        self.assertEqual(recovery_search(retry, prior), retry)

    def test_empty_collection_skips_paid_calls(self):
        self.mock_model()
        self.collection.count.return_value = 0
        result = ask("Gas storage?", self.collection, Path("."))
        self.invoke.assert_not_called()
        self.assertEqual(result.answer, INSUFFICIENT)
        self.assertIsNone(result.cited)


class SearchToolTests(unittest.TestCase):
    """The search tool only translates: the search module checks the request, searches and writes the log entry."""

    def setUp(self):
        self.run, self.calls = monitoring.AgentRun("test"), []
        self.run.retrievals = 1  # the search node counts the first search before the tool runs
        ctx = SimpleNamespace(collection="collection", keywords="keywords", filters=None, reranker="reranker", run=self.run)
        state = {"messages": [HumanMessage("Compare A with B?"), AIMessage("Searching.")]}
        self.config = {"configurable": {"research_context": ctx, "research_state": state}}
        self.enterContext(patch.object(tools, "shown_passages", side_effect=self.search_module))

    def search_module(self, collection, request, keywords, filters, *, question, multi_part, reranker, run):
        self.assertEqual((collection, keywords, filters, reranker, run), ("collection", "keywords", None, "reranker", self.run))
        self.calls.append((request, question, multi_part))
        if request.query == "bad months":
            return Shown({}, {}, {}, [], ["Use reference months as YYYY-MM."], {}, declined="Search needs different parameters.")
        if request.query == "fails":
            error = RerankError("Cohere reranking failed (TimeoutError).")
            error.search_log = {"query": "fails"}
            raise error
        ref = f"P{len(self.calls)}.1"
        return Shown({ref: {"text": request.query}}, {ref: "id"}, {ref: f"{ref} RRF 0.01000"}, ["2025-03"],
                     ["2025-03: no indexed edition from bls reports on this month"], {"source_id": "bls", "query": request.query})

    def test_each_part_is_one_search_filed_under_its_step_and_counted(self):
        result = tools.search_parts(self.config, [{"query": f"part {n}"} for n in range(4)])
        self.assertEqual([(request.query, question, multi_part) for request, question, multi_part in self.calls],
                         [(f"part {n}", "Compare A with B?", True) for n in range(3)])
        # Parts after the first count against the search budget; only the first three are searched.
        self.assertEqual(self.run.retrievals, 3)
        self.assertEqual(list(self.run.searches), ["search-1", "search-2", "search-3"])
        self.assertEqual(self.run.searches["search-2"], {"source_id": "bls", "query": "part 1"})
        self.assertEqual(list(result.found), ["P1.1", "P2.1", "P3.1"])
        self.assertEqual(result.event, "Search → Cohere: P1.1 RRF 0.01000 | Search → Cohere: P2.1 RRF 0.01000 | "
                                       "Search → Cohere: P3.1 RRF 0.01000")
        self.assertIn("Only the first 3 parts were searched.", result.message)
        # A later search in the same run is still part of a multi-part question.
        tools.search_archive(self.config, Search(query="follow-up"))
        self.assertEqual(self.calls[-1][1:], ("Compare A with B?", True))

    def test_a_single_search_passes_the_request_and_the_runs_flag(self):
        self.run.coverage = {}
        result = tools.search_archive(self.config, Search(query="prices", source_id="bls", reference_months=["2025-03"]))
        self.assertEqual(self.calls, [(SearchRequest("prices", "bls", ("2025-03",)), "Compare A with B?", False)])
        self.assertEqual(result.message, "2025-03: no indexed edition from bls reports on this month")
        self.assertEqual(self.run.coverage, {"unavailable_editions": [["bls", "2025-03"]]})

    def test_a_declined_request_returns_its_reason_and_files_nothing(self):
        result = tools.search_archive(self.config, Search(query="bad months"))
        self.assertEqual(tuple(result), ("Search needs different parameters.", None, "Use reference months as YYYY-MM."))
        self.assertEqual(self.run.searches, {})

    def test_a_failed_search_is_still_filed(self):
        with self.assertRaises(RerankError):
            tools.search_archive(self.config, Search(query="fails"))
        self.assertEqual(self.run.searches, {"search-1": {"query": "fails"}})
