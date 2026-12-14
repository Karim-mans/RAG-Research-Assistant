"""The agent is told each month-tagged publisher's latest edition on or before the date its run assumes.

Without it, a "latest" question searched without reference_months and missed the edition's opening passage, where
the headline figure sits, and a span such as "the last six months" was counted back from today into months not yet
published.
"""

from contextlib import closing
from datetime import date
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import SystemMessage

from scripts.rag_assistant.research_agent.runner import run_question
from scripts.retrieval.corpus import latest_reference_months, open_corpus, save_corpus
from scripts.retrieval.index import SearchIndex
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path
from tests.offline_search import passage
from tests.test_research_agent import first_search, response


def edition(source, snapshot, month, published_on):
    return passage(source, snapshot, 1, "Prices rose.", month=month, published_on=published_on)


class LatestEditionsTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.corpus = root / "archive.passages.sqlite3"
        save_corpus(self.corpus, [
            edition("bls", 1, "2026-09", "2026-10-15"),
            edition("bls", 2, "2026-10", "2026-11-13"),
            edition("bls", 3, "2026-11", "2026-12-17"),   # published after the run's date
            edition("ons", 4, "2026-10", "2026-11-19"),
            edition("ons", 5, "2026-09", "2026-10-22"),
            passage("eia_news", 6, 1, "Stocks rose.", published_on="2026-12-01"),   # untagged
        ])

    def latest(self, day, publishers=None):
        with closing(open_corpus(self.corpus)) as db:
            return latest_reference_months(db, day, publishers)

    def test_each_tagged_publisher_gets_its_latest_month_published_by_the_date(self):
        self.assertEqual(self.latest(date(2026, 12, 14)), {"bls": "2026-10", "ons": "2026-10"})

    def test_an_earlier_date_sees_earlier_editions(self):
        self.assertEqual(self.latest(date(2026, 11, 1)), {"bls": "2026-09", "ons": "2026-09"})

    def test_a_publisher_outside_the_index_is_left_out(self):
        self.assertEqual(self.latest(date(2026, 12, 14), frozenset({"ons", "eia_news"})), {"ons": "2026-10"})


class LatestEditionsInThePromptTest(unittest.TestCase):
    """The run reads the latest editions from its index's keyword catalog and states them in the system prompt."""

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "offline", "RAG_AS_OF": ""}))
        reranker = self.enterContext(patch("scripts.retrieval.rerank.cohere_client")).return_value
        reranker.rerank.side_effect = lambda **kw: SimpleNamespace(
            results=[SimpleNamespace(index=i, relevance_score=1.0) for i in range(kw["top_n"])])
        root = Path(self.enterContext(TemporaryDirectory()))
        archive = root / "archive.sqlite3"
        sqlite3.connect(archive).close()
        save_corpus(root / "archive.passages.sqlite3", [edition("bls", 1, "2026-09", "2026-10-15"),
                                                        edition("bls", 2, "2026-10", "2026-11-13"),
                                                        edition("ons", 4, "2026-10", "2026-11-19")])
        build_keyword_index(keyword_index_path(archive), root / "archive.passages.sqlite3")
        self.index = SearchIndex("full", archive, keyword_index_path(archive), "passages", root / "chroma")
        self.collection = Mock()
        self.collection.count.return_value = 3
        self.collection.query.return_value = {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}
        llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.invoke = llm.bind_tools.return_value.invoke
        script = iter([first_search(query="latest CPI"), response("finish_answer", claims=[], limitation="None.")])
        self.invoke.side_effect = lambda *a, **kw: next(script)

    def system_prompt(self, as_of):
        run_question("What is US inflation now?", collection=self.collection, index=self.index, as_of=as_of)
        return next(m.content for m in self.invoke.call_args_list[0].args[0] if isinstance(m, SystemMessage))

    def test_the_prompt_names_each_publishers_latest_edition_month(self):
        prompt = self.system_prompt(date(2026, 12, 14))
        self.assertIn("bls 2026-10", prompt)
        self.assertIn("ons 2026-10", prompt)
        self.assertIn("To compare publishers, use the latest month both have", " ".join(prompt.split()))

    def test_editions_published_after_the_run_date_are_not_named(self):
        prompt = self.system_prompt(date(2026, 11, 14))
        self.assertIn("bls 2026-10", prompt)
        self.assertNotIn("ons 2026", prompt)

    def test_without_tagged_editions_the_prompt_lists_none(self):
        self.assertNotIn("for each publisher whose editions are tagged", self.system_prompt(date(2026, 10, 1)))

    def test_a_span_counts_back_from_the_latest_edition_and_a_missing_month_is_never_the_reason_for_no_claims(self):
        prompt = " ".join(self.system_prompt(date(2026, 12, 14)).split())
        self.assertIn("count it back from the latest edition that exists, not from today", prompt)
        self.assertIn("a month with no edition is never a reason to return no claims", prompt)
        self.assertIn("If the evidence answers no part of the question, return an empty claims list", prompt)


if __name__ == "__main__":
    unittest.main()
