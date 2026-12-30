from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
from types import MappingProxyType, SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import Mock, patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage
from openai import APIConnectionError, OpenAI

from scripts import monitoring
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.citations import INSUFFICIENT, render
from scripts.rag_assistant.research_agent.utils.nodes import MAX_RETRIEVALS, UNCORRECTED
from scripts.rag_assistant.research_agent.utils.objects import Search
from scripts.rag_assistant.research_agent.utils.prompts import BRIEFING_INSTRUCTIONS, CORRECTION, INSTRUCTIONS, PHRASE
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.rag_assistant.research_agent.utils.tools import TOOLS
from scripts.rag_assistant.research_agent.utils import tools
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path
from scripts.retrieval.reader import Reader
from scripts.retrieval.index import SearchIndex, archive_index
from scripts.retrieval.rerank import RerankError, rerank_passages
from scripts.retrieval.search import SearchRequest, Shown
from tests.offline_search import passage, tiny_index

# No archive or keyword index on disk, so searches use the test's collection alone.
NO_ARCHIVE = archive_index(Path("missing.sqlite3"))


def response(name, **args):
    return AIMessage(content=[], tool_calls=[{"name": name, "args": args, "id": str(uuid4())}],
                     response_metadata={"status": "completed"})


def keyword_fixture(root, name):
    """An index with a one-passage archive and keyword index, named like the full or the public index."""
    from scripts.retrieval.corpus import Passage, save_corpus
    from scripts.retrieval.keyword import build_keyword_index

    index = SearchIndex(name, root / f"{name}.sqlite3", root / f"{name}.bm25s" / "CURRENT", f"{name}-passages",
                        root / "chroma")
    sqlite3.connect(index.archive).close()
    meta = {"snapshot_id": 2, "source_id": "eia_news", "published_on": "2026-11-18", "title": "Gas storage",
            "canonical_url": "https://example.com/gas"}
    save_corpus(root / f"{name}.passages.sqlite3", [Passage("doc:2:abc:1", "Working gas stocks increased.", meta)])
    build_keyword_index(index.keywords, root / f"{name}.passages.sqlite3")
    return index


def first_search(**search):
    """The first step's search: a list of parts."""
    return response("search_articles", parts=[search])


class AgentTests(unittest.TestCase):
    def setUp(self):
        # The runner asks for a key before any model call; the model itself is patched.
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline"))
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

    def index_passage(self, path):
        """A keyword index beside the archive holding the shown passage, so the reader can resolve its ref."""
        save_corpus(corpus_path(path), [Passage("doc:2:abc:1", "Working gas stocks increased.", {"source_id": "eia_news", **self.meta})])
        build_keyword_index(keyword_index_path(path), corpus_path(path))

    def mock_model(self):
        self.llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.invoke = self.llm.bind_tools.return_value.invoke

    def test_graph_executes_registered_langchain_tools(self):
        from langchain_core.callbacks import BaseCallbackHandler
        from langchain_core.messages import HumanMessage
        from langchain_core.tools import BaseTool
        from scripts.rag_assistant.research_agent.agent import graph
        from scripts.rag_assistant.research_agent.utils.states import AgentContext

        for selected in TOOLS:
            self.assertIsInstance(selected, BaseTool)
            self.assertNotIn("config", selected.tool_call_schema.model_fields)

        calls = []

        class ToolCalls(BaseCallbackHandler):
            def on_tool_start(self, serialized, input_str, *, inputs, **kwargs):
                calls.append((serialized["name"], inputs))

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
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.FULL", NO_ARCHIVE))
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
                return next(replies)  # noqa: B023 - called only within this iteration

            self.invoke.side_effect = respond
            with self.assertLogs(monitoring.logger) as logs, studio.make_graph(runtime) as workflow:
                graph = workflow.builder.compile(checkpointer=memory)
                results.append(graph.invoke({"question": question}, config))
            self.assertEqual(json.loads(logs.records[0].getMessage())["outcome"], "cited_answer")
            self.assertIn(question, results[-1]["answer"])
            self.assertEqual(len(results[-1]["trace"]), 2)
        self.assertNotIn("Gas stocks rose.", results[1]["answer"])
        self.assertNotEqual(results[0]["run_id"], results[1]["run_id"])

    def run_on(self, index):
        """Answer one question on an index whose Chroma folder holds this test's collection."""
        self.mock_model()
        self.invoke.side_effect = [first_search(query="gas"), response("finish_answer", claims=[], limitation=None)]
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.article_embedder"))
        chroma = self.enterContext(patch("scripts.rag_assistant.research_agent.runner.chromadb.PersistentClient"))
        chroma.return_value.get_collection.return_value = self.collection
        searched = self.enterContext(patch.object(tools, "shown_passages", wraps=tools.shown_passages))
        return run_question("How much gas?", index=index), chroma, searched

    def test_a_named_index_answers_the_question_and_is_recorded(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        index = keyword_fixture(root, "public")
        saved, chroma, searched = self.run_on(index)
        chroma.assert_called_once_with(path=str(index.chroma))
        self.assertEqual(chroma.return_value.get_collection.call_args.args, ("public-passages",))
        # Keyword search reads the index's own keyword index.
        self.assertEqual(searched.call_args.args[2], index.keywords)
        row = saved.to_row()
        self.assertEqual((row["index"], row["archive"]), ("public", str(index.archive.resolve())))
        self.assertNotIn("publishers", row)  # this index serves them all

    def test_a_run_records_the_publishers_its_index_serves(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        saved, _, _ = self.run_on(replace(keyword_fixture(root, "public"), publishers=frozenset({"ons", "eia_news"})))
        self.assertEqual(saved.to_row()["publishers"], ["eia_news", "ons"])

    def test_without_an_index_the_full_index_answers_and_the_row_is_unchanged(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        full = keyword_fixture(root, "full")
        with patch("scripts.rag_assistant.research_agent.runner.FULL", full):
            saved, chroma, searched = self.run_on(None)
        chroma.assert_called_once_with(path=str(full.chroma))
        self.assertEqual(searched.call_args.args[2], full.keywords)
        row = saved.to_row()
        self.assertNotIn("index", row)
        self.assertIsNone(row["archive"])

    def test_a_citation_moved_to_a_table_row_is_saved_in_the_context(self):
        from scripts.rag_assistant.investigator_agent.utils import tools as investigator
        from scripts.retrieval.corpus import Passage, save_corpus
        from scripts.retrieval.keyword import build_keyword_index

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        index = SearchIndex("full", root / "a.sqlite3", root / "a.bm25s" / "CURRENT", "passages", root / "chroma")
        sqlite3.connect(index.archive).close()
        meta = {**self.meta, "source_id": "bls", "pdf_page": 36}
        page = {**meta, "section": "page-36", "evidence_type": "pdf_text", "locator": "PDF p. 36"}
        table = {**meta, "section": "page-36-table-1", "table": 1, "evidence_type": "pdf_table",
                 "locator": "PDF p. 36, detected table 1, row 26"}
        page_text = "CPI · PDF p. 36\n\nPremiums: Motor vehicle insurance.......... 3.015 11.3"
        save_corpus(root / "a.passages.sqlite3", [
            Passage("bls:cpi:2:abc:page-36.5", page_text, page),
            Passage("bls:cpi:2:abc:page-36-table-1.26", "CPI · PDF p. 36, table 1\n\nCategory / Motor vehicle insurance "
                    "| Weight / 3.015 | Change / 11.3", table)])
        build_keyword_index(index.keywords, root / "a.passages.sqlite3")
        self.collection.query.return_value = {"ids": [["bls:cpi:2:abc:page-36.5"]], "documents": [[page_text]],
                                              "metadatas": [[page]], "distances": [[0.25]]}
        self.mock_model()
        claim = dict(statement="Insurance rose 11.3%.", ref="P2.page-36.5", table_value=True,
                     quote="Motor vehicle insurance.......... 3.015 11.3")
        self.invoke.side_effect = [first_search(query="premiums"),
                                   response("finish_answer", claims=[claim], limitation=None)]
        saved = run_question("How fast did car insurance rise?", collection=self.collection, index=index)
        self.assertEqual(saved.outcome, "cited_answer")
        self.assertIn("[P2.page-36-table-1.26]", saved.actual_answer)
        # The model saw only the page (the patched model reports no context); the table passage it was cited on is
        # saved too, once, marked as never shown.
        self.assertEqual([entry.partition("]")[0] for entry in saved.context], ["[P2.page-36-table-1.26"])
        self.assertIs(saved.passages()["P2.page-36-table-1.26"]["shown_to_model"], False)
        runs = root / "runs"
        runs.mkdir()
        (runs / "answers.jsonl").write_text(json.dumps(saved.to_row()), encoding="utf-8")
        with patch.dict(os.environ, RAG_EVAL_RUN_DIR=str(runs)):
            found = investigator.get_model_context.invoke({"run_id": saved.run_id, "ref": "P2.page-36-table-1.26"})
        self.assertEqual((found["status"], found["passage"]["shown_to_model"]), ("found", False))
        self.assertIn("11.3", found["passage"]["text"])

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
            self.index_passage(path)
            self.invoke.side_effect = [
                first_search(query="working gas stocks"),
                response("read_context", ref="P2.1"),
                response("finish_answer", claims=[dict(statement=paragraphs[0], ref="P2.1-context",
                                                       quote="stocks were 3,810 Bcf.")], limitation=""),
            ]
            result = run_question("How much gas?", collection=self.collection, index=archive_index(path))
        self.reranker.rerank.assert_called_once()
        self.assertIn("Cohere", result.trace[0])
        self.assertIn("3,810 Bcf.", result.actual_answer)
        self.assertIn("paragraphs 1–3", result.actual_answer)
        self.assertIn("P2.1 RRF", result.trace[0])  # the reader needs a keyword index, so the search is hybrid
        self.assertIn(self.meta["canonical_url"], result.actual_answer)
        # The executed tool calls come back in order, for the agent evals.
        self.assertEqual([c["name"] for c in result.tool_calls], ["search_articles", "read_context", "finish_answer"])
        self.assertEqual(result.tool_calls[0]["args"]["query"], "working gas stocks")
        self.assertEqual(result.tool_calls[1]["args"], {"ref": "P2.1"})

    def test_an_index_reads_context_only_from_the_publishers_it_serves(self):
        # The public index reads the full archive, so it must refuse a document whose publisher it leaves out.
        from dataclasses import replace

        self.meta["source_id"] = "boe"
        paragraphs = ["Bank Rate was held.", "Working gas stocks increased.", "Demand rose."]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "articles.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE snapshots(id INTEGER, content_hash TEXT, url TEXT, document_json TEXT)")
                db.execute("INSERT INTO snapshots VALUES (2, 'abc', ?, ?)",
                           (self.meta["canonical_url"], json.dumps({"paragraphs": paragraphs})))
            self.index_passage(path)
            for publishers, served in ((None, True), (frozenset({"boe", "bls"}), True), (frozenset({"bls"}), False)):
                with self.subTest(publishers=publishers):
                    self.mock_model()
                    claim = dict(statement="Stocks increased.", ref="P2.1", quote="stocks increased.")
                    self.invoke.side_effect = [first_search(query="gas stocks"), response("read_context", ref="P2.1"),
                                               response("finish_answer", claims=[claim], limitation=None)]
                    index = replace(archive_index(path), publishers=publishers)
                    result = run_question("How did gas stocks change?", collection=self.collection, index=index)
                    read = next(step for step in result.trace if step.startswith("read_context"))
                    self.assertEqual("source read failed" not in read, served)
                    self.assertIn("Stocks increased. [P2.1]", result.actual_answer)

    def test_a_search_for_a_publisher_the_index_leaves_out_names_the_served_ones(self):
        # The public index serves boe_database but not boe; a boe search must say so instead of finding nothing.
        from dataclasses import replace

        self.mock_model()
        give_up = response("finish_answer", claims=[], limitation="No evidence.")
        self.invoke.side_effect = [first_search(query="Bank Rate", source_id="boe"), give_up,
                                   response("search_articles", query="Bank Rate"), give_up]
        index = replace(NO_ARCHIVE, publishers=frozenset({"boe_database", "fed"}))
        result = run_question("What is Bank Rate?", collection=self.collection, index=index)
        search = result.trace[0]
        self.assertIn("Search needs a different publisher.", search)
        # Only the open search asked for before giving up was run: the refused one cost nothing and is not filed.
        self.collection.query.assert_called_once()
        self.assertEqual(list(result.searches), ["search-2"])

    def test_the_saved_run_times_each_model_call_and_search(self):
        self.mock_model()
        search = first_search(query="gas stocks").model_copy(update={"usage_metadata": {
            "input_tokens": 1200, "output_tokens": 40, "total_tokens": 1240, "input_token_details": {"cache_read": 1024}}})
        claim = dict(statement="Gas stocks increased.", ref="P2.1", quote="stocks increased.")
        finish = response("finish_answer", claims=[claim], limitation=None)  # no usage reported
        self.invoke.side_effect = [search, finish]
        result = run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE,
                              model="offline-model")
        first, second = result.model_call_log
        self.assertEqual({k: first[k] for k in ("model", "input_tokens", "output_tokens", "cached_tokens")},
                         {"model": "offline-model", "input_tokens": 1200, "output_tokens": 40, "cached_tokens": 1024})
        self.assertEqual((second["model"], second["input_tokens"], second["cached_tokens"]), ("offline-model", None, None))
        self.assertTrue(all(isinstance(call["seconds"], float) and call["seconds"] >= 0 for call in (first, second)))
        # Without a keyword index the search has no keyword part; the vector and rerank parts are measured.
        seconds = result.searches["search-1"]["seconds"]
        self.assertIsNone(seconds["keyword"])
        self.assertTrue(all(seconds[part] >= 0 for part in ("total", "vector", "rerank")))
        self.assertGreaterEqual(seconds["total"], seconds["vector"])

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
            result = run_question("Compare three things.", collection=self.collection, index=NO_ARCHIVE)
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
            result = run_question("What happened?", collection=self.collection, index=NO_ARCHIVE)
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["outcome"], summary["citation_repairs"]), ("citation_failure", 1))
        self.assertIn("could not produce verifiable citations", result.actual_answer)
        self.assertNotIn("Storage rose", result.actual_answer)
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
        result = run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE)
        repair = json.loads(self.invoke.call_args.args[0][-1].content)
        self.assertIn("P2.1 needs an exact supporting quote", repair["error"])
        self.assertEqual(repair["available_refs"], ["P2.1"])
        self.assertIn("Gas stocks increased. [P2.1]", result.actual_answer)

    def test_a_statement_whose_figure_its_source_does_not_give_is_left_out_and_counted(self):
        self.mock_model()
        sound = dict(statement="Gas stocks increased.", ref="P2.1", quote="gas stocks increased.")
        wrong = dict(sound, statement="Gas stocks increased by 5%.")
        self.invoke.side_effect = [first_search(query="gas stocks"),
                                   response("finish_answer", claims=[sound, wrong], limitation=None)]
        with self.assertLogs(monitoring.logger) as log:
            result = run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE)
        # The rest of the answer is kept as it is, with no second model call.
        self.assertEqual(self.invoke.call_count, 2)
        self.assertEqual((result.outcome, [c["statement"] for c in result.cited["claims"]]),
                         ("cited_answer", ["Gas stocks increased."]))
        self.assertNotIn("5%", result.actual_answer)
        self.assertEqual(result.left_out, [{"statement": "Gas stocks increased by 5%.", "missing": ["5%"]}])
        self.assertEqual(result.trace[-1], "Finish answer. Statements left out for a figure or date their source does not give: 1.")
        self.assertEqual(json.loads(log.records[0].getMessage())["left_out"], 1)
        self.assertEqual(SavedRun.from_row(result.to_row()).left_out, result.left_out)

    SOUND = MappingProxyType(dict(statement="Gas stocks increased.", ref="P2.1", quote="gas stocks increased."))
    WRONG = MappingProxyType(dict(SOUND, statement="Working gas stocks increased by 5%."))

    def briefing_run(self, *replies, **options):
        """A briefing's question answered with these finish_answer replies (each a list of claims, or an error)."""
        self.mock_model()
        self.invoke.side_effect = [first_search(query="gas stocks")] + [
            reply if isinstance(reply, Exception) else response("finish_answer", claims=[dict(claim) for claim in reply], limitation="No July figure.")
            for reply in replies]
        return run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE,
                            **{"briefing": True, **options})

    def statements(self, result):
        return [claim["statement"] for claim in result.cited["claims"]]

    def test_a_briefings_failing_statement_goes_back_once_and_the_others_are_kept(self):
        fixed = dict(self.SOUND, statement="Working gas stocks increased.")
        result = self.briefing_run([self.SOUND, self.WRONG], [fixed])
        self.assertEqual(self.invoke.call_count, 3)
        self.assertEqual(self.llm.bind_tools.call_args.kwargs["tool_choice"], "finish_answer")
        asked = json.loads(self.invoke.call_args.args[0][-1].content)
        self.assertIn('"Working gas stocks increased by 5%." lacks support for: 5%.', asked["error"])
        self.assertNotIn('"Gas stocks increased."', asked["error"])
        self.assertEqual((asked["instruction"], asked["available_refs"]), (CORRECTION, ["P2.1"]))
        self.assertEqual((result.outcome, self.statements(result)),
                         ("cited_answer", ["Gas stocks increased.", "Working gas stocks increased."]))
        self.assertEqual(result.cited["gap"], "No July figure.")
        self.assertIsNone(result.left_out)
        self.assertEqual(result.sent_back, [{"statement": self.WRONG["statement"], "missing": ["5%"]}])
        self.assertEqual(SavedRun.from_row(result.to_row()).sent_back, result.sent_back)
        self.assertEqual(result.trace[-2:], ["Sent back for a figure or date their source does not give: 1.",
                                             "Finish answer. Statements corrected: 1 of 1."])

    def test_a_statement_that_fails_again_is_left_out_with_no_third_try(self):
        again = dict(self.WRONG, statement="Working gas stocks increased by 6%.")
        for reply in ([again], [dict(self.SOUND, statement="Working gas stocks increased.", quote="invented quote")], []):
            with self.subTest(reply=reply):
                result = self.briefing_run([self.SOUND, self.WRONG], reply)
                self.assertEqual(self.invoke.call_count, 3)
                self.assertEqual((result.outcome, self.statements(result)), ("cited_answer", ["Gas stocks increased."]))
                self.assertEqual(result.left_out, result.sent_back)
                self.assertNotRegex(result.actual_answer, r"\d%")

    def test_a_statement_lost_beside_a_corrected_one_is_still_counted_as_left_out(self):
        other = dict(self.WRONG, statement="Inventories rose by 7% over the week.")
        fixed = dict(self.SOUND, statement="Working gas stocks increased.")
        for lost in ([], [dict(other, statement="Inventories rose by 8% over the week.")],
                     [dict(other, statement="Inventories rose over the week.", quote="invented quote")]):
            with self.subTest(lost=lost):
                result = self.briefing_run([self.SOUND, self.WRONG, other], [*lost, fixed])
                self.assertEqual(self.statements(result), ["Gas stocks increased.", "Working gas stocks increased."])
                self.assertEqual(result.left_out, [{"statement": other["statement"], "missing": ["7%"]}])
                self.assertEqual(result.trace[-1], "Finish answer. Statements corrected: 1 of 2.")

    def test_a_correction_adds_no_statement_of_its_own(self):
        fixed = dict(self.SOUND, statement="Working gas stocks increased.")
        other = dict(self.WRONG, statement="Inventories rose by 7% over the week.")
        for more in (dict(self.SOUND, statement="Stocks increased."), fixed, self.SOUND,  # a second one, the same, one kept
                     dict(self.SOUND, statement="Exports reached Europe again.")):  # and one nothing was sent back about
            with self.subTest(more["statement"]):
                result = self.briefing_run([self.SOUND, self.WRONG, other], [fixed, more])
                self.assertEqual(self.statements(result), ["Gas stocks increased.", "Working gas stocks increased."])
                self.assertEqual([each["statement"] for each in result.left_out], [other["statement"]])

    def test_a_correction_the_provider_fails_keeps_the_statements_that_passed(self):
        failure = APIConnectionError(request=httpx.Request("POST", "https://example.com"))
        result = self.briefing_run([self.SOUND, self.WRONG], failure)
        self.assertEqual((result.outcome, self.statements(result)), ("cited_answer", ["Gas stocks increased."]))
        self.assertEqual((result.trace[-1], result.left_out[0]["missing"]), (UNCORRECTED, ["5%"]))

    def test_a_briefings_answer_with_no_statement_left_gets_one_chance_even_after_a_quote_repair(self):
        misquoted = dict(self.WRONG, quote="invented quote")
        result = self.briefing_run([misquoted], [self.WRONG], [self.SOUND])
        self.assertEqual((result.outcome, self.statements(result), len(result.sent_back)),
                         ("cited_answer", ["Gas stocks increased."], 1))
        # That was its chance: what fails after it is left out.
        result = self.briefing_run([self.WRONG], [self.SOUND, self.WRONG])
        self.assertEqual((self.invoke.call_count, self.statements(result)), (3, ["Gas stocks increased."]))
        self.assertEqual(len(result.left_out), 1)
        result = self.briefing_run([misquoted], [self.WRONG], [self.WRONG])
        self.assertEqual(result.outcome, "citation_failure")

    def test_only_a_briefings_question_is_told_to_quote_whole_sentences(self):
        self.assertIn(PHRASE, INSTRUCTIONS)
        self.assertNotIn(PHRASE, BRIEFING_INSTRUCTIONS)
        for briefing, told in ((True, BRIEFING_INSTRUCTIONS), (False, INSTRUCTIONS)):
            result = self.briefing_run([self.SOUND], briefing=briefing)
            self.assertTrue(self.invoke.call_args.args[0][0].content.startswith(told))
            self.assertNotIn("sent_back", result.to_row())

    def test_only_a_briefings_question_is_told_to_keep_a_forecasts_course_and_a_sources_conditions(self):
        told = """
When a source says how a forecast moves over its period, state that course with its dates as well as the yearly average
or change: the level it gives for the coming months, each turn, and where it ends. When the sentence you quote states a
condition or a doubt, or says that something is only proposed or planned, keep that in the statement too. Report only
what the source states, and add no caution of your own.
"""
        for briefing, times in ((True, 1), (False, 0)):
            with self.subTest(briefing=briefing):
                self.briefing_run([self.SOUND], briefing=briefing)
                self.assertEqual(self.invoke.call_args.args[0][0].content.count(told), times)

    def test_the_live_assistant_receives_the_same_instructions_to_the_letter(self):
        # The digest is of the text from before the briefing had wording added after it, with that day's note.
        self.briefing_run([self.SOUND], briefing=False, as_of="2026-12-01")
        received = sha256(self.invoke.call_args.args[0][0].content.encode()).hexdigest()
        self.assertEqual(received, "92a57292950caec863d28b620cc4c22c17f60dbc7c6e423332e4a77957ad23db",
                         "The instructions the live Assistant receives have changed. Wording meant for the briefing "
                         "alone belongs in BRIEFING_INSTRUCTIONS. Updating this digest is a deliberate change to the "
                         "live Assistant: do it only when that is what you mean to change.")

    def test_a_forecasts_course_and_a_condition_are_checked_as_any_other_statement(self):
        course = ("The Henry Hub price stays above $4.10 through February 2027, falls below $3.20 in April 2027 and "
                  "ends the year near $3.60.")
        condition = "The regulator proposed raising the storage target to 85% by November 2027, if member states agree."
        self.collection.query.return_value["documents"] = [[f"{course} {condition}"]]
        kept = dict(statement="The regulator proposed a storage target.", ref="P2.1", quote=condition)
        for passage_says, wrong, missing in (
                (course, course.replace("$3.20", "$2.90"), "$2.90"),  # a turn's figure
                (course, course.replace("April", "June"), "June 2027"),  # and its date
                (condition, condition.replace("85%", "90%"), "90%"),
                (condition, condition.replace("November", "October"), "October 2027")):
            sound = dict(statement=passage_says, ref="P2.1", quote=passage_says)
            with self.subTest(missing=missing):
                result = self.briefing_run([sound])
                self.assertEqual((self.invoke.call_count, self.statements(result)), (2, [passage_says]))
                self.assertIsNone(result.left_out)
                failing = dict(sound, statement=wrong)
                result = self.briefing_run([failing, kept], [sound])
                self.assertEqual(result.sent_back, [{"statement": wrong, "missing": [missing]}])
                self.assertEqual(self.statements(result), [kept["statement"], passage_says])
                result = self.briefing_run([failing, kept], [failing])
                self.assertEqual(self.statements(result), [kept["statement"]])
                self.assertEqual(result.left_out, [{"statement": wrong, "missing": [missing]}])
                # A quote its passage does not hold is refused too.
                result = self.briefing_run([dict(sound, quote=wrong)], [dict(sound, quote=wrong)])
                self.assertEqual(result.outcome, "citation_failure")

    def test_an_answer_with_no_statement_left_gets_the_one_repair(self):
        wrong = dict(statement="Gas stocks increased by 5%.", ref="P2.1", quote="gas stocks increased.")
        finish = [response("finish_answer", claims=[claim], limitation=None)
                  for claim in (wrong, dict(wrong, statement="Gas stocks increased."))]
        for replies, outcome in ((finish, "cited_answer"), ([finish[0], finish[0]], "citation_failure")):
            with self.subTest(outcome=outcome):
                self.mock_model()
                self.invoke.side_effect = [first_search(query="gas stocks"), *replies]
                result = run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE)
                repair = json.loads(self.invoke.call_args.args[0][-1].content)
                self.assertIn('"Gas stocks increased by 5%." lacks support for: 5%.', repair["error"])
                self.assertEqual(result.outcome, outcome)
                self.assertNotIn("5%", result.actual_answer)
                self.assertEqual(result.left_out is None, outcome == "cited_answer")
                self.assertEqual("left_out" in result.to_row(), outcome != "cited_answer")

    def repaired_run(self, **env):
        """A run whose first answer misquotes and whose citation repair succeeds."""
        self.mock_model()
        claim = dict(statement="Gas stocks increased.", ref="P2.1", quote="invented quote")
        self.invoke.side_effect = [
            first_search(query="gas stocks"),
            response("finish_answer", claims=[claim], limitation=None),
            response("finish_answer", claims=[dict(claim, quote="gas stocks increased.")], limitation=None),
        ]
        with patch.dict(os.environ, env):
            result = run_question("How did gas stocks change?", collection=self.collection, index=NO_ARCHIVE,
                                  model="cheap-model")
        return result, [call.kwargs["model"] for call in self.invoke.call_args_list]

    def test_the_citation_repair_uses_the_escalation_model(self):
        result, requested = self.repaired_run(RAG_ESCALATION_MODEL="strong-model")
        self.assertEqual(requested, ["cheap-model", "cheap-model", "strong-model"])
        self.assertEqual([call["model"] for call in result.model_call_log], requested)
        self.assertEqual((result.escalated, result.answer_model), ("citation_repair", "cheap-model"))
        self.assertEqual(result.outcome, "cited_answer")

    def test_without_an_escalation_model_the_repair_uses_the_default(self):
        result, requested = self.repaired_run(RAG_ESCALATION_MODEL="")
        self.assertEqual(requested, ["cheap-model"] * 3)
        self.assertIsNone(result.escalated)

    def test_only_the_repair_call_escalates_and_later_calls_return_to_the_default_model(self):
        self.mock_model()
        bad = dict(statement="Storage rose.", ref="P99.1", quote="stocks increased.")
        self.invoke.side_effect = [
            first_search(query="winter outlook", source_id="eia_steo"),
            response("finish_answer", claims=[bad], limitation=""),
            response("finish_answer", claims=[], limitation="The editions do not give household costs."),
            response("search_articles", query="winter household heating costs"),
            response("finish_answer", claims=[], limitation="Still not found."),
        ]
        with patch.dict(os.environ, RAG_ESCALATION_MODEL="strong-model"):
            result = run_question("What changed in the winter outlook?", collection=self.collection,
                                  index=NO_ARCHIVE, model="cheap-model")
        self.assertEqual([call.kwargs["model"] for call in self.invoke.call_args_list],
                         ["cheap-model", "cheap-model", "strong-model", "cheap-model", "cheap-model"])
        self.assertEqual(result.escalated, "citation_repair")

    def test_an_escalated_retry_runs_every_call_on_the_escalation_model(self):
        for setting, expected, marked in (("strong-model", "strong-model", "retry"), ("", "cheap-model", None)):
            with self.subTest(setting=setting):
                self.mock_model()
                claim = dict(statement="Gas stocks increased.", ref="P2.1", quote="gas stocks increased.")
                self.invoke.side_effect = [first_search(query="gas stocks"),
                                           response("finish_answer", claims=[claim], limitation=None)]
                with patch.dict(os.environ, RAG_ESCALATION_MODEL=setting):
                    result = run_question("How did gas stocks change?", collection=self.collection,
                                          index=NO_ARCHIVE, model="cheap-model", escalate=True)
                self.assertEqual([call.kwargs["model"] for call in self.invoke.call_args_list], [expected] * 2)
                self.assertEqual((result.answer_model, result.escalated), (expected, marked))

    def test_agent_can_search_again_and_must_finish_at_the_limit(self):
        self.mock_model()
        self.invoke.side_effect = [
            first_search(query="follow-up 0"),
            *(response("search_articles", query=f"follow-up {i}") for i in range(1, MAX_RETRIEVALS)),
            response("finish_answer", claims=[], limitation=""),
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = run_question("An uncovered question", collection=self.collection, index=NO_ARCHIVE)
        self.assertEqual(json.loads(log.records[0].getMessage())["outcome"], "insufficient_evidence")
        self.assertEqual(self.collection.query.call_count, MAX_RETRIEVALS)
        self.assertEqual(self.llm.bind_tools.call_args.kwargs["tool_choice"], "finish_answer")
        self.assertEqual(result.actual_answer, INSUFFICIENT)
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
            result = run_question("What changed in the winter outlook?", collection=self.collection, index=NO_ARCHIVE)
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (1, "insufficient_evidence"))
        self.assertEqual(searched.call_count, 2)
        # The nudge names the filter that was used, and the next step had to be a search.
        self.assertIn(OPEN_SEARCH.format(scope="eia_steo"), str(seen[2][-1].content))
        self.assertEqual(self.llm.bind_tools.call_args_list[2].kwargs["tool_choice"], "search_articles")
        self.assertEqual(result.actual_answer, INSUFFICIENT)

    def after_a_refused_search(self, refused, *steps):
        """Run a scripted model whose first search names a publisher the index turns away. The index serves Ofgem and
        the energy department but holds an Ofgem document only, which has the answer."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        keywords, collection = tiny_index(root, [passage("ofgem", 2, 1, "The price cap falls in January.")])
        index = SearchIndex("public", root / "archive.sqlite3", keywords, "passages", root / "chroma",
                            frozenset({"desnz", "ofgem"}))
        sqlite3.connect(index.archive).close()  # without its archive, an index is searched by vectors alone
        self.mock_model()
        seen, script = [], iter([first_search(query="price cap", source_id=refused), *steps])

        def decide(messages, **kwargs):
            seen.append(messages)
            return next(script)

        self.invoke.side_effect = decide
        with self.assertLogs(monitoring.logger) as log:
            result = run_question("What happens to the price cap?", collection=collection, index=index)
        self.assertEqual(list(script), [])
        return result, json.loads(log.records[0].getMessage()), seen

    def check_open_search_after(self, refused, reply):
        from scripts.rag_assistant.research_agent.utils.nodes import OPEN_SEARCH

        claim = {"statement": "The price cap falls in January.", "ref": "P2.1", "quote": "The price cap falls in January."}
        result, summary, seen = self.after_a_refused_search(
            refused, response("finish_answer", claims=[], limitation="Nothing was found."),
            response("search_articles", query="price cap"), response("finish_answer", claims=[claim], limitation=None))
        self.assertIn(reply, str(seen[1][-1].content))
        self.assertIn(OPEN_SEARCH.format(scope=refused), str(seen[2][-1].content))
        self.assertEqual(self.llm.bind_tools.call_args_list[2].kwargs["tool_choice"], "search_articles")
        self.assertEqual((summary["search_nudges"], summary["retrievals"], summary["outcome"]), (1, 2, "cited_answer"))
        self.assertIn("The price cap falls in January. [P2.1]", result.actual_answer)
        # A refused search was never run, so the saved run lists the open one alone.
        self.assertEqual([(key, log["source_id"]) for key, log in result.searches.items()], [("search-2", None)])

    def test_a_search_turned_away_for_an_empty_publisher_gets_an_open_search_before_giving_up(self):
        self.check_open_search_after("desnz", "holds no documents from desnz yet")

    def test_a_search_turned_away_for_a_publisher_not_served_gets_an_open_search_before_giving_up(self):
        self.check_open_search_after("boe", "does not serve boe")

    def test_a_refused_search_followed_by_one_that_ran_is_treated_as_before(self):
        from scripts.rag_assistant.research_agent.utils.nodes import OPEN_SEARCH

        give_up = response("finish_answer", claims=[], limitation="Nothing was found.")
        _, summary, _ = self.after_a_refused_search("boe", response("search_articles", query="price cap"), give_up)
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (0, "insufficient_evidence"))
        _, summary, seen = self.after_a_refused_search(
            "boe", response("search_articles", query="price cap", source_id="ofgem"), give_up,
            response("search_articles", query="cap"), give_up)
        self.assertEqual(summary["search_nudges"], 1)
        self.assertIn(OPEN_SEARCH.format(scope="ofgem"), str(seen[3][-1].content))

    def test_a_cited_answer_with_a_gap_is_left_to_review(self):
        self.mock_model()
        self.invoke.side_effect = [
            first_search(query="gas storage", source_id="eia_news"),
            response("finish_answer", claims=[{"statement": "Working gas stocks increased.", "ref": "P2.1",
                                               "quote": "Working gas stocks increased."}],
                     limitation="The regional split was not found."),
        ]
        with self.assertLogs(monitoring.logger) as log:
            result = run_question("How did storage change?", collection=self.collection, index=NO_ARCHIVE)
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (0, "cited_answer"))
        self.assertIn("Evidence gap: The regional split was not found.", result.actual_answer)
        cited = result.cited_answer()
        self.assertEqual(cited.claims, [{"statement": "Working gas stocks increased.",
                                         "citations": [{"ref": "P2.1", "quote": "Working gas stocks increased."}]}])
        self.assertEqual(cited.gap, "The regional split was not found.")
        self.assertEqual(cited.sources["P2.1"], {"title": "Gas storage", "date": "2026-11-18", "snapshot_id": 2,
                                                 "locator": "paragraphs 2–2", "url": "https://example.com/gas"})
        self.assertEqual(result.actual_answer, render(cited))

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
            result = run_question("What changed in the winter outlook?", collection=self.collection, index=NO_ARCHIVE)
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (1, "insufficient_evidence"))
        self.assertEqual(result.actual_answer, INSUFFICIENT)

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
            result = run_question("What changed in the winter outlook?", collection=self.collection, index=NO_ARCHIVE)
        summary = json.loads(log.records[0].getMessage())
        self.assertEqual((summary["search_nudges"], summary["outcome"]), (1, "insufficient_evidence"))
        self.assertEqual(result.actual_answer, INSUFFICIENT)
        self.assertIsNone(result.cited)
        self.assertIn("the earlier draft is returned", result.trace[-1])

    def test_the_schema_offers_only_real_publishers(self):
        from langchain_core.utils.function_calling import convert_to_openai_tool
        from pydantic import ValidationError
        from scripts.rag_assistant.research_agent.utils import tools
        from scripts.rag_assistant.research_agent.utils.objects import Search
        from scripts.sources.publishers import PUBLISHERS

        with self.assertRaises(ValidationError):
            Search(query="gas", source_id="eia")
        self.assertIsNone(Search(query="gas").source_id)
        for tool in (tools.search_articles, tools.plan_searches):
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
            run_question("An uncovered question", collection=self.collection, index=NO_ARCHIVE)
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
        with patch.object(Reader, "table", return_value=whole) as table:
            answer = run_question("What was March rainfall?", collection=self.collection, index=NO_ARCHIVE).actual_answer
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
                    return run_question(question, collection=collection, index=NO_ARCHIVE, client=client, model="offline-model")

        with ThreadPoolExecutor(max_workers=2) as pool:
            gas, oil = pool.map(ask_one, ("Gas rose.", "Oil fell."))
        self.assertNotEqual(gas.run_id, oil.run_id)
        self.assertIn("Gas rose. [P2.1]", gas.actual_answer)
        self.assertIn("Oil fell. [P2.1]", oil.actual_answer)

    def test_invalid_model_decisions_stop_before_retrieval(self):
        self.mock_model()
        search = response("search_articles", query="gas")
        incomplete = search.model_copy(update={"response_metadata": {"status": "incomplete"}})
        multiple = search.model_copy(update={"tool_calls": search.tool_calls * 2})
        wrong_first_tool = response("finish_answer", claims=[], limitation=None)
        for reply in (incomplete, multiple, wrong_first_tool, response("unavailable")):
            with self.subTest(reply=reply), self.assertRaises(RuntimeError):
                self.invoke.return_value = reply
                run_question("Gas storage?", collection=self.collection, index=NO_ARCHIVE)
        self.collection.query.assert_not_called()

    def test_empty_collection_skips_paid_calls(self):
        self.mock_model()
        self.collection.count.return_value = 0
        result = run_question("Gas storage?", collection=self.collection, index=NO_ARCHIVE)
        self.invoke.assert_not_called()
        self.assertEqual(result.actual_answer, INSUFFICIENT)
        self.assertIsNone(result.cited)


NO_KEYWORDS = Path("no-keyword-index")  # a path nothing was built at


class SearchToolTests(unittest.TestCase):
    """The search tool only translates: the search module checks the request, searches and writes the log entry."""

    def setUp(self):
        self.run, self.calls = monitoring.AgentRun("test"), []
        self.run.retrievals = 1  # the search node counts the first search before the tool runs
        ctx = SimpleNamespace(collection="collection", keywords=NO_KEYWORDS, filters=None, reranker="reranker", run=self.run,
                              publishers=None, withheld=frozenset)
        state = {"messages": [HumanMessage("Compare A with B?"), AIMessage("Searching.")]}
        self.config = {"configurable": {"research_context": ctx, "research_state": state}}
        self.enterContext(patch.object(tools, "shown_passages", side_effect=self.search_module))

    def search_module(self, collection, request, keywords, filters, *, question, multi_part, reranker, run, withheld):
        self.assertEqual((collection, keywords, filters, reranker, run), ("collection", NO_KEYWORDS, None, "reranker", self.run))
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

    def test_a_publisher_with_no_documents_is_not_offered_as_a_valid_search(self):
        # EIA's data API is credited in the public index but holds observations, not passages: it cannot be searched.
        self.config["configurable"]["research_context"].publishers = frozenset({"boe_database", "eia_api", "fed"})
        result = tools.search_archive(self.config, Search(query="Bank Rate", source_id="boe"))
        self.assertEqual(result.message, "This index does not serve boe. Valid source_id values: boe_database, fed.")
        self.assertEqual(self.calls, [])

    def test_a_search_for_a_served_publisher_with_no_documents_yet_says_so_and_searches_nothing(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        keywords, _ = tiny_index(root, [passage("fed", 1, 1, "Rates were held."), passage("ofgem", 2, 1, "The cap fell.")])
        ctx = self.config["configurable"]["research_context"]
        ctx.keywords = keywords
        for served in (frozenset({"desnz", "eia_api", "fed", "ofgem"}), None):  # the public index and the full one
            ctx.publishers = served
            result = tools.search_archive(self.config, Search(query="clean energy", source_id="desnz"))
            self.assertEqual(tuple(result), ("Search needs a different publisher.", None,
                             "This index holds no documents from desnz yet. Valid source_id values: fed, ofgem."))
        ctx.publishers = frozenset({"desnz", "fed"})
        result = tools.search_archive(self.config, Search(query="cap", source_id="ofgem"))
        self.assertEqual(result.message, "This index does not serve ofgem. Valid source_id values: fed.")
        self.assertEqual((self.calls, self.run.searches), ([], {}))

    def test_without_a_keyword_index_a_publisher_is_searched_as_asked(self):
        for keywords in (NO_KEYWORDS, None):
            self.config["configurable"]["research_context"].keywords = keywords
            with patch.object(tools, "shown_passages", side_effect=lambda *args, **options: Shown({}, {}, {}, [], [], {})) as search:
                tools.search_archive(self.config, Search(query="clean energy", source_id="desnz"))
            search.assert_called_once()

    def test_a_single_search_passes_the_request_and_the_runs_flag(self):
        result = tools.search_archive(self.config, Search(query="prices", source_id="bls", reference_months=["2025-03"]))
        self.assertEqual(self.calls, [(SearchRequest("prices", "bls", ("2025-03",)), "Compare A with B?", False)])
        self.assertEqual(result.message, "2025-03: no indexed edition from bls reports on this month")

    def test_a_declined_request_returns_its_reason_and_files_nothing(self):
        result = tools.search_archive(self.config, Search(query="bad months"))
        self.assertEqual(tuple(result), ("Search needs different parameters.", None, "Use reference months as YYYY-MM."))
        self.assertEqual(self.run.searches, {})

    def test_a_failed_search_is_still_filed(self):
        with self.assertRaises(RerankError):
            tools.search_archive(self.config, Search(query="fails"))
        self.assertEqual(self.run.searches, {"search-1": {"query": "fails"}})
