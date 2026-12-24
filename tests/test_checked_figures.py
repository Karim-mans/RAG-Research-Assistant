"""Checked figures handed in to a run: stated without a document quote, kept apart from retrieved text, and each
claim labelled by what it cites.

The assistant is replaced by fakes that record what they were given: a scripted answer model over a tiny offline
index, and a fake run_question behind the graph's retry.
"""

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from dataclasses import asdict
from unittest.mock import Mock, patch
from uuid import uuid4

from langchain_core.messages import AIMessage, SystemMessage

from scripts.rag_assistant import steps
from scripts.rag_assistant.graph import pipeline
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from scripts.rag_assistant.research_agent.utils.figures import CheckedFigure, FIGURES_ONLY, OTHER_SOURCES, THIS_OUTLOOK
from scripts.retrieval.corpus import SearchFilters
from scripts.retrieval.index import SearchIndex
from tests.offline_search import PretendReranker, passage, tiny_index

OUTLOOK = "Higher expected demand raised the Henry Hub price forecast."
NEWS = "Cold weather in January drew down natural gas storage."
FIGURES = [CheckedFigure(series_id="NGHHUUS", name="Henry Hub spot price", unit="dollars per million Btu",
                         edition="2026-01", released_on="2026-01-13", target_period="2026-06", value=3.46,
                         kind="forecast", snapshot_id=21, file_name="steo_jan.xlsx", sheet="2tab", cell="R12"),
           CheckedFigure(series_id="NGHHUUS", name="Henry Hub spot price", unit="dollars per million Btu",
                         edition="2026-02", released_on="2026-02-10", target_period="2026-06", value=4.31,
                         kind="forecast", snapshot_id=22, file_name="steo_feb.xlsx", sheet="2tab", cell="R12")]


def response(name, **args):
    return AIMessage(content=[], tool_calls=[{"name": name, "args": args, "id": str(uuid4())}],
                     response_metadata={"status": "completed"})


def records():
    """The February outlook, an older outlook, and a news article."""
    return [passage("eia_steo", 22, 1, OUTLOOK, month="2026-02", published_on="2026-02-10", title="STEO February"),
            passage("eia_steo", 11, 1, "Higher expected demand in an older outlook.", month="2025-11",
                    published_on="2025-11-12", title="STEO November"),
            passage("eia_news", 30, 1, NEWS, published_on="2026-02-01", title="Storage draw")]


def page_and_table():
    """Page 3 of the February outlook's PDF, its table, and enough news for a search to leave the table out."""
    page = dict(month="2026-02", published_on="2026-02-10", title="STEO February", locator="PDF p. 3")
    return [passage("eia_steo", 22, "page-3.1", "Henry Hub spot price .......... 3.46 4.31", section="page-3",
                    evidence_type="pdf_text", **page),
            passage("eia_steo", 22, "page-3-table-1.1", "Series | May | June\nHenry Hub spot price | 3.46 | 4.31",
                    section="page-3-table-1", evidence_type="pdf_table", **page),
            *(passage("eia_news", n, 1, "Henry Hub price forecast demand", published_on="2026-02-01")
              for n in range(100, 130))]


def offline_index(root, passages=None):
    keywords, collection = tiny_index(root, passages or records())
    sqlite3.connect(root / "archive.sqlite3").close()
    return SearchIndex("test", root / "archive.sqlite3", keywords, "passages", root / "chroma"), collection


class CheckedFigureRunTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline", RAG_SCOPE_CHECK="off"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index, self.collection = offline_index(root)
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.rerank_passages", PretendReranker()))
        llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.model = llm.bind_tools.return_value.invoke

    def ask(self, claims, figures=FIGURES, cutoff="2026-02-10"):
        self.model.side_effect = [response("search_articles", parts=[{"query": "Henry Hub price forecast demand"}]),
                                  response("finish_answer", claims=claims, limitation=None)]
        return run_question("Why did the Henry Hub forecast for June 2026 rise?", index=self.index,
                            collection=self.collection, filters=SearchFilters(published_through=cutoff) if cutoff else None,
                            as_of="2026-02-10", figures=figures)

    def system_prompt(self, call=0):
        messages = self.model.call_args_list[call].args[0]
        return "\n".join(m.content for m in messages if isinstance(m, SystemMessage))

    def test_the_figures_reach_the_model_as_checked_facts_apart_from_retrieved_text(self):
        self.ask([{"statement": "Demand rose.", "ref": "P22.1", "quote": "Higher expected demand"}])
        prompt = self.system_prompt()
        self.assertIn("[figure-1]", prompt)
        self.assertIn("3.46", prompt)
        self.assertIn("4.31", prompt)
        self.assertIn("cell R12", prompt)
        self.assertNotIn(OUTLOOK, prompt)  # retrieved text stays in tool results

    def test_a_claim_may_state_a_figure_and_the_answer_lists_its_cell(self):
        saved = self.ask([{"statement": "The February edition forecast $4.31 for June 2026.", "ref": "figure-2",
                           "quote": "4.31", "table_value": True}])
        self.assertEqual(saved.outcome, "cited_answer")
        source = saved.cited["sources"]["figure-2"]
        self.assertIn("sheet 2tab, cell R12", source["locator"])
        self.assertEqual(source["date"], "2026-02-10")
        self.assertIn("steo_feb.xlsx, sheet 2tab, cell R12", saved.actual_answer)

    def test_each_claim_is_labelled_by_what_it_cites(self):
        saved = self.ask([
            {"statement": "The February edition forecast $4.31.", "ref": "figure-2", "quote": "4.31", "table_value": True},
            {"statement": "The outlook cites higher expected demand.", "ref": "P22.1", "quote": "Higher expected demand"},
            {"statement": "Storage was drawn down in January.", "ref": "P30.1", "quote": "drew down natural gas storage"},
            {"statement": "An older outlook also expected demand.", "ref": "P11.1", "quote": "Higher expected demand"},
            {"statement": "Demand rose and storage fell.", "ref": "P30.1", "quote": "Cold weather in January",
             "additional_sources": [{"ref": "P22.1", "quote": "Higher expected demand"}]}])
        self.assertEqual([c["label"] for c in saved.cited["claims"]],
                         [FIGURES_ONLY, THIS_OUTLOOK, OTHER_SOURCES, OTHER_SOURCES, THIS_OUTLOOK])
        lines = saved.actual_answer.splitlines()
        self.assertTrue(lines[2].startswith(OTHER_SOURCES + ": Storage was drawn down"))
        self.assertNotIn("EIA stated", saved.actual_answer)

    def test_a_reason_given_beside_a_figure_alone_is_not_called_the_outlooks_evidence(self):
        saved = self.ask([{"statement": "The forecast rose to $4.31 because export terminals reopened.", "ref": "figure-2",
                           "quote": "4.31", "table_value": True}])
        self.assertEqual([c["label"] for c in saved.cited["claims"]], ["Cites the checked figures only"])
        # No label calls a statement evidence: a label says what is cited, not that it gives the reason.
        self.assertNotIn("evidence", f"{FIGURES_ONLY} {THIS_OUTLOOK} {OTHER_SOURCES}".lower())

    def test_a_table_row_of_the_outlooks_own_pages_is_labelled_as_from_the_outlook(self):
        # The row is quoted as its page prints it, so the citation moves to the page's table, which no search returned.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index, self.collection = offline_index(root, page_and_table())
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.rerank_passages",
                                PretendReranker(["P22.page-3.1"])))
        saved = self.ask([{"statement": "The February outlook puts Henry Hub at $4.31 in June.", "ref": "P22.page-3.1",
                           "quote": "Henry Hub spot price .......... 3.46 4.31", "table_value": True}])
        claim, = saved.cited["claims"]
        self.assertEqual((claim["citations"][0]["ref"], claim["label"]), ("P22.page-3-table-1.1", THIS_OUTLOOK))
        self.assertEqual(saved.passages()["P22.page-3-table-1.1"].get("reference_period"), "2026-02")

    def test_a_run_without_figures_is_unchanged(self):
        saved = self.ask([{"statement": "Demand rose.", "ref": "P22.1", "quote": "Higher expected demand"}], figures=None)
        self.assertNotIn("label", saved.cited["claims"][0])
        self.assertTrue(saved.actual_answer.startswith("Demand rose. [P22.1]"))
        self.assertNotIn("figures", saved.to_row())
        self.assertNotIn("Checked figures", self.system_prompt())

    def test_figures_from_an_edition_released_after_the_cutoff_are_refused_before_any_model_call(self):
        with self.assertRaisesRegex(ValueError, "2026-02"):
            self.ask([], cutoff="2026-02-09")
        self.model.assert_not_called()

    def test_figures_need_a_cutoff(self):
        with self.assertRaisesRegex(ValueError, "cutoff"):
            self.ask([], cutoff=None)
        self.model.assert_not_called()

    def test_both_figures_are_listed_with_their_cells_even_when_no_claim_cites_them(self):
        saved = self.ask([{"statement": "Demand rose.", "ref": "P22.1", "quote": "Higher expected demand"}])
        self.assertEqual(list(saved.cited["sources"]), ["P22.1", "figure-1", "figure-2"])
        self.assertIn("steo_jan.xlsx, sheet 2tab, cell R12", saved.actual_answer)
        self.assertIn("steo_feb.xlsx, sheet 2tab, cell R12", saved.actual_answer)

    def test_the_saved_run_keeps_the_figures_and_shows_them_as_passages(self):
        saved = self.ask([{"statement": "Demand rose.", "ref": "P22.1", "quote": "Higher expected demand"}])
        self.assertEqual(saved.to_row()["figures"], [asdict(f) for f in FIGURES])
        self.assertIn("figure-1", saved.passages())
        self.assertIn("3.46", saved.passages()["figure-1"]["text"])

    def test_a_figure_cannot_be_read_like_a_passage(self):
        self.model.side_effect = [response("search_articles", parts=[{"query": "Henry Hub price forecast"}]),
                                  response("read_context", ref="figure-1"),
                                  response("finish_answer", claims=[], limitation=None)]
        saved = run_question("Why did the forecast rise?", index=self.index, collection=self.collection,
                             filters=SearchFilters(published_through="2026-02-10"), as_of="2026-02-10",
                             figures=FIGURES)
        self.assertIn("checked figure", self.model.call_args_list[2].args[0][-1].content)
        self.assertEqual(saved.outcome, "insufficient_evidence")


def as_dicts(figures):
    """Figures as the saved run keeps them: a retry is given the saved dicts, the first run CheckedFigures."""
    return [f if isinstance(f, dict) else asdict(f) for f in figures] if figures else None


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
            figures = options.get("figures")
            return SavedRun(run_id=str(uuid4()), question=question, actual_answer="It rose.", answer_model="test",
                            outcome="cited_answer", as_of=options.get("as_of"),
                            cutoff=filters.published_through if filters else None,
                            figures=as_dicts(figures))

        self.enterContext(patch.object(steps, "run_question", side_effect=ask))
        metric = Mock(reason="Judged.")
        grades = iter([0.3, 0.9])
        metric.measure.side_effect = lambda case: setattr(metric, "score", next(grades))
        self.enterContext(patch("evals.answer_quality.metrics.make_metrics", return_value={"correctness": metric}))
        diagnose = self.enterContext(patch("scripts.rag_assistant.investigator_agent.agent.investigate"))
        diagnose.return_value = Diagnosis(stage="retrieval", evidence="Wrong publisher.", retry_hint="Search EIA news.")

    def given(self):
        return [as_dicts(options.get("figures")) for options in self.asked]

    def test_the_retry_after_an_investigation_is_given_the_same_figures_and_cutoff(self):
        pipeline(Mock(), Mock()).invoke({"question": "Why did the forecast move?", "reference_answer": "Demand.",
                                         "cutoff": "2026-02-10", "figures": FIGURES})
        self.assertEqual(self.given(), [[asdict(f) for f in FIGURES]] * 2)
        self.assertEqual([o["filters"].published_through for o in self.asked], ["2026-02-10"] * 2)

    def test_a_question_without_figures_is_asked_as_before(self):
        pipeline(Mock(), Mock()).invoke({"question": "Why did the forecast move?", "reference_answer": "Demand."})
        self.assertNotIn("figures", self.asked[0])
        self.assertNotIn("figures", self.asked[1])
