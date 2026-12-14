"""The research agent knows the date its run assumes (today unless pinned), and the saved run records it."""

from datetime import date
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from langchain_core.messages import SystemMessage

from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.models import set_as_of
from tests.test_research_agent import NO_ARCHIVE, first_search, response


class AsOfDateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline"))
        self.enterContext(patch.dict(os.environ, {"RAG_AS_OF": ""}))
        reranker = self.enterContext(patch("scripts.retrieval.rerank.cohere_client")).return_value
        reranker.rerank.side_effect = lambda **kw: SimpleNamespace(
            results=[SimpleNamespace(index=i, relevance_score=1.0) for i in range(kw["top_n"])])
        self.collection = Mock()
        self.collection.count.return_value = 1
        self.collection.query.return_value = {
            "ids": [["doc:2:abc:1"]], "documents": [["Working gas stocks increased."]],
            "metadatas": [[dict(snapshot_id=2, content_hash="abc", canonical_url="https://example.com/gas",
                                title="Gas storage", published_on="2026-11-18", paragraph_start=2,
                                paragraph_end=2)]], "distances": [[0.25]]}
        llm = self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm"))
        self.invoke = llm.bind_tools.return_value.invoke
        claim = {"ref": "P2.1", "quote": "stocks increased", "statement": "Stocks increased."}
        self.invoke.side_effect = lambda *a, **kw: next(self.script)
        self.script = iter([first_search(query="latest gas stocks"),
                            response("finish_answer", claims=[claim], limitation=None)])

    def system_prompts(self):
        return [m.content for call in self.invoke.call_args_list for m in call.args[0] if isinstance(m, SystemMessage)]

    def ask(self, **options):
        return run_question("What are the latest gas stocks?", collection=self.collection, index=NO_ARCHIVE, **options)

    def test_a_pinned_date_is_stated_in_every_system_prompt_and_saved(self):
        saved = self.ask(as_of=date(2026, 3, 9))
        prompts = self.system_prompts()
        self.assertEqual(len(prompts), 2)
        for prompt in prompts:
            self.assertIn("Today's date is 9 March 2026 (2026-03-09).", prompt)
            self.assertIn("latest edition", prompt)
        self.assertEqual(saved.as_of, "2026-03-09")
        self.assertEqual(saved.to_row()["as_of"], "2026-03-09")

    def test_without_a_date_the_run_assumes_today(self):
        saved = self.ask()
        self.assertEqual(saved.as_of, date.today().isoformat())
        self.assertIn(f"({date.today().isoformat()})", self.system_prompts()[0])

    def test_an_evaluation_can_pin_the_date_for_the_whole_process(self):
        set_as_of(date(2025, 11, 30))
        saved = self.ask()
        self.assertEqual(saved.as_of, "2025-11-30")
        self.assertIn("Today's date is 30 November 2025 (2025-11-30).", self.system_prompts()[0])
        # A date given to the run itself wins over the process setting.
        self.script = iter([first_search(query="gas"), response("finish_answer", claims=[], limitation="None found.")])
        self.assertEqual(self.ask(as_of="2026-01-05").as_of, "2026-01-05")


if __name__ == "__main__":
    unittest.main()
