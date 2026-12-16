"""A run's publication-date cutoff: saved with the run and honoured by every path that hands text to a model.

The assistant is replaced by fakes that record what they were given: a scripted answer model over a tiny offline
index, a fake run_question in the graph, and the investigator's tools on that same index.
"""

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from langchain_core.messages import AIMessage

from scripts.rag_assistant import steps
from scripts.rag_assistant.graph import pipeline
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from scripts.rag_assistant.investigator_agent.utils.triggers import live_folder
from scripts.rag_assistant.investigator_agent.agent import run_investigation
from scripts.rag_assistant.investigator_agent.utils import tools
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun, read_rows, write_saved_runs
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import SearchIndex
from tests.offline_search import PretendReranker, passage, tiny_index

CUTOFF = "2025-06-30"
BEFORE = "Natural gas storage rose ahead of the June outlook."
AFTER = "Natural gas storage fell sharply after the September cold snap."
CLAIM = {"statement": "Storage rose before June.", "ref": "P1.1", "quote": "Natural gas storage rose"}


def response(name, **args):
    return AIMessage(content=[], tool_calls=[{"name": name, "args": args, "id": str(uuid4())}],
                     response_metadata={"status": "completed"})


def records():
    """Two EIA articles about gas storage, one published before the cutoff and one after."""
    return [passage("eia_news", 1, 1, BEFORE, published_on="2025-06-10", title="June storage"),
            passage("eia_news", 2, 1, AFTER, published_on="2025-09-20", title="September storage"),
            passage("eia_steo", 3, 1, "Outlook text.", month="2025-06", published_on="2025-06-10"),
            passage("eia_steo", 4, 1, "Outlook text.", month="2025-09", published_on="2025-09-09")]


def offline_index(root):
    keywords, collection = tiny_index(root, records())
    sqlite3.connect(root / "archive.sqlite3").close()
    return SearchIndex("test", root / "archive.sqlite3", keywords, "passages", root / "chroma"), collection


class ResearchRunTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline", RAG_SCOPE_CHECK="off"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index, self.collection = offline_index(root)
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.rerank_passages", PretendReranker()))
        llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.model = llm.bind_tools.return_value.invoke
        self.model.side_effect = [response("search_articles", parts=[{"query": "natural gas storage"}]),
                                  response("finish_answer", claims=[CLAIM], limitation=None)]

    def ask(self, cutoff=None):
        filters = SearchFilters(published_through=cutoff) if cutoff else None
        return run_question("How did gas storage change?", index=self.index, collection=self.collection,
                            filters=filters, as_of="2025-12-01")

    def seen_by_model(self):
        return "\n".join(str(call.args) for call in self.model.call_args_list)

    def test_no_passage_published_after_the_cutoff_reaches_the_answer_model(self):
        saved = self.ask(CUTOFF)
        self.assertIn(BEFORE, self.seen_by_model())
        self.assertNotIn(AFTER, self.seen_by_model())
        self.assertNotIn(AFTER, str(saved.context))

    def test_the_saved_run_records_its_cutoff(self):
        self.assertEqual(self.ask(CUTOFF).to_row()["cutoff"], CUTOFF)

    def test_the_prompt_names_no_edition_released_after_the_cutoff(self):
        self.ask(CUTOFF)
        self.assertIn("eia_steo 2025-06", self.seen_by_model())
        self.assertNotIn("2025-09", self.seen_by_model())

    def test_a_run_without_a_cutoff_searches_everything_and_saves_no_cutoff(self):
        saved = self.ask()
        self.assertIn(AFTER, self.seen_by_model())
        self.assertIn("eia_steo 2025-09", self.seen_by_model())
        self.assertNotIn("cutoff", saved.to_row())

    def test_the_review_grades_only_what_the_run_saw(self):
        metric = Mock(score=1.0, reason="Fine.")
        with patch("evals.answer_quality.metrics.make_metrics", return_value={"faithfulness": metric}):
            steps.grade(self.ask(CUTOFF).to_row(), {"faithfulness": 0.5})
        judged = metric.measure.call_args.args[0]
        self.assertIn(BEFORE, str(judged.retrieval_context))
        self.assertNotIn(AFTER, str(judged.retrieval_context))


class GraphTests(unittest.TestCase):
    """The assistant graph with run_question replaced by a fake that records what each research step was given."""

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": directory,
                                                  "RAG_INVESTIGATE_THRESHOLDS": '{"correctness":0.7}'}))
        self.asked = []

        def ask(question, **options):
            self.asked.append(options)
            filters = options.get("filters")
            return SavedRun(run_id=str(uuid4()), question=question, actual_answer="It rose.", answer_model="test",
                            outcome="cited_answer", as_of=options.get("as_of"),
                            cutoff=filters.published_through if filters else None)

        self.enterContext(patch.object(steps, "run_question", side_effect=ask))
        metric = Mock(reason="Judged.")
        grades = iter([0.3, 0.9])
        metric.measure.side_effect = lambda case: setattr(metric, "score", next(grades))
        self.enterContext(patch("evals.answer_quality.metrics.make_metrics", return_value={"correctness": metric}))
        diagnose = self.enterContext(patch("scripts.rag_assistant.investigator_agent.agent.investigate"))
        diagnose.return_value = Diagnosis(stage="retrieval", evidence="Wrong publisher.", retry_hint="Search EIA news.")

    def cutoffs(self):
        return [options["filters"].published_through if options.get("filters") else None for options in self.asked]

    def test_a_question_with_a_cutoff_searches_within_it(self):
        # A follow-up is such a question: a new question carrying the chart's cutoff.
        result = pipeline(Mock(), Mock()).invoke({"question": "Why did the forecast move?", "cutoff": CUTOFF})
        self.assertEqual(self.cutoffs()[0], CUTOFF)
        saved = read_rows(live_folder(result["run_id"]) / "answers.jsonl")[0]
        self.assertEqual(saved["cutoff"], CUTOFF)

    def test_the_retry_after_an_investigation_keeps_the_cutoff(self):
        pipeline(Mock(), Mock()).invoke({"question": "Why did the forecast move?", "reference_answer": "Prices.",
                                         "cutoff": CUTOFF})
        self.assertEqual(self.cutoffs(), [CUTOFF, CUTOFF])

    def test_the_retry_after_feedback_keeps_the_saved_runs_cutoff(self):
        self.enterContext(patch.dict(os.environ, {"RAG_INVESTIGATE_THRESHOLDS": "{}"}))
        first = pipeline(Mock(), Mock()).invoke({"question": "Why did the forecast move?", "cutoff": CUTOFF})
        pipeline(Mock(), Mock()).invoke({"run_id": first["run_id"], "reason": "It missed the price driver."})
        self.assertEqual(self.cutoffs(), [CUTOFF, CUTOFF])

    def test_a_question_without_a_cutoff_is_asked_as_before(self):
        pipeline(Mock(), Mock()).invoke({"question": "Why did the forecast move?", "reference_answer": "Prices."})
        self.assertEqual(self.cutoffs(), [None, None])
        self.assertNotIn("filters", self.asked[0])


class InvestigatorTests(unittest.TestCase):
    """The investigator's own lookups on the same tiny index, with the cutoff its run saved."""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index, _ = offline_index(root)
        self.folder = root / "runs"
        write_saved_runs(self.folder / "answers.jsonl", [
            SavedRun(run_id="limited", question="Why?", actual_answer="It rose.", answer_model="test",
                     outcome="cited_answer", cutoff=CUTOFF),
            SavedRun(run_id="open", question="Why?", actual_answer="It rose.", answer_model="test",
                     outcome="cited_answer")])

    def config(self, cutoff=CUTOFF):
        return {"configurable": {"investigator_index": self.index, "investigator_lookups": {"left": 9},
                                 "investigator_exports": {"limited": self.folder / "answers.jsonl"},
                                 "investigator_cutoff": cutoff}}

    def titles(self, found, key="documents"):
        return [d["title"] for d in found[key]]

    def test_the_investigation_is_given_the_cutoff_its_run_saved(self):
        for run_id, expected in (("limited", CUTOFF), ("open", None)):
            with self.subTest(run_id=run_id):
                graph = Mock()
                run_investigation(run_id, "It missed the cause.", run_dir=self.folder, index=self.index, graph=graph)
                self.assertEqual(graph.invoke.call_args.kwargs["config"]["configurable"]["investigator_cutoff"],
                                 expected)

    def test_a_working_run_without_the_cutoff_cannot_be_compared(self):
        with self.assertRaisesRegex(ValueError, "cutoff"):
            run_investigation("limited", "Compare.", run_dir=self.folder, working_run_id="open", graph=Mock())

    def test_the_run_trace_shows_the_cutoff(self):
        trace = tools.get_run_trace.invoke({"run_id": "limited"}, config=self.config())
        self.assertEqual(trace["cutoff"], CUTOFF)

    def test_the_archive_search_finds_nothing_published_after_the_cutoff(self):
        found = tools.search_archive.invoke({"query": "natural gas storage"}, config=self.config())
        self.assertEqual(self.titles(found, "hits"), ["June storage"])
        self.assertIn(CUTOFF, found["cutoff_note"])
        unlimited = tools.search_archive.invoke({"query": "natural gas storage"}, config=self.config(None))
        self.assertIn("September storage", self.titles(unlimited, "hits"))
        self.assertNotIn("cutoff_note", unlimited)

    def test_the_catalog_lists_nothing_published_after_the_cutoff(self):
        found = tools.browse_catalog.invoke({"publisher": "eia_news", "published_through": "2025-12-31"},
                                            config=self.config())
        self.assertEqual(self.titles(found), ["June storage"])
        later = tools.browse_catalog.invoke({"published_from": "2025-09-01"}, config=self.config())
        self.assertEqual(later["documents"], [])
        self.assertIn("hint", later)
        self.assertIn(CUTOFF, later["cutoff_note"])

    def test_a_passage_published_after_the_cutoff_cannot_be_opened(self):
        refused = tools.inspect_chunk.invoke({"run_id": "limited", "source_location": "P2.1"}, config=self.config())
        self.assertEqual(refused["status"], "after_cutoff")
        self.assertNotIn(AFTER, str(refused))
        allowed = tools.inspect_chunk.invoke({"run_id": "limited", "source_location": "P1.1"}, config=self.config())
        self.assertNotEqual(allowed["status"], "after_cutoff")


if __name__ == "__main__":
    unittest.main()
