import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts import research_agent as agent


def response(name, **args):
    call = SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args), call_id="test")
    return SimpleNamespace(status="completed", output=[call])


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.collection = Mock()
        self.collection.count.return_value = 1
        self.meta = dict(snapshot_id=2, content_hash="abc", canonical_url="https://example.com/gas",
                         title="Gas storage", published_on="2026-11-18", retrieved_at="2026-11-18",
                         paragraph_start=2, paragraph_end=2)
        self.collection.query.return_value = {
            "ids": [["doc:2:abc:1"]], "documents": [["Working gas stocks increased."]],
            "metadatas": [[self.meta]], "distances": [[0.25]],
        }
        self.client = Mock()

    def test_model_can_expand_evidence_and_cite_the_exact_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "articles.sqlite3"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE snapshots(id INTEGER, content_hash TEXT, url TEXT, document_json TEXT)")
            paragraphs = ["At season end stocks were 3,810 Bcf.", "Working gas stocks increased.", "Demand rose."]
            db.execute("INSERT INTO snapshots VALUES (2, 'abc', ?, ?)",
                       (self.meta["canonical_url"], json.dumps({"paragraphs": paragraphs})))
            db.commit()
            db.close()
            self.client.responses.create.side_effect = [
                response("search_articles", query="working gas stocks"),
                response("read_context", ref="P2.1"),
                response("finish_answer", claims=[dict(statement=paragraphs[0], ref="P2.1-context",
                                                       quote="stocks were 3,810 Bcf.")], limitation=""),
            ]
            result = agent.ask("How much gas?", self.collection, path, self.client)
        self.assertIn("3,810 Bcf.", result.answer)
        self.assertIn("paragraphs 1–3", result.answer)
        self.assertIn("P2.1 0.7500", result.trace[0])
        self.assertIn(self.meta["canonical_url"], result.answer)

    def test_citation_correction_rejects_unknown_refs_and_fabricated_quotes(self):
        bad_ref = dict(statement="Storage rose.", ref="P99.1", quote="stocks increased.")
        bad_quote = dict(statement="Storage rose.", ref="P2.1", quote="stocks doubled.")
        self.client.responses.create.side_effect = [
            response("search_articles", query="gas"), response("finish_answer", claims=[bad_ref], limitation=""),
            response("finish_answer", claims=[bad_quote], limitation=""),
        ]
        result = agent.ask("What happened?", self.collection, Path("."), self.client)
        self.assertIn("could not produce verifiable citations", result.answer)
        self.assertNotIn("Storage rose", result.answer)
        self.assertIn("citation correction", result.trace[-2])

    def test_agent_can_search_again_and_must_finish_at_the_limit(self):
        self.client.responses.create.side_effect = [
            *(response("search_articles", query=f"follow-up {i}") for i in range(agent.MAX_RETRIEVALS)),
            response("finish_answer", claims=[], limitation=""),
        ]
        result = agent.ask("An uncovered question", self.collection, Path("."), self.client)
        self.assertEqual(self.collection.query.call_count, agent.MAX_RETRIEVALS)
        self.assertEqual(self.client.responses.create.call_args.kwargs["tool_choice"]["name"], "finish_answer")
        self.assertEqual(result.answer, agent.INSUFFICIENT)

    def test_agent_returns_cold_page_link_and_can_answer_a_warm_table(self):
        meta = {**self.meta, "pdf_page": 8, "evidence_type": "pdf_text"}
        self.collection.query.return_value["metadatas"] = [[meta]]
        key = "P2.1"
        source = {**meta, "locator": "PDF p. 8", "source_link": "https://example.org/report.pdf#page=8"}
        for ready in (False, True):
            if ready:
                ref = key + "-t2r3"
                result = {ref: dict(source, evidence_type="pdf_table", text="Rainfall (mm) / March / 17.25")}
                claims = [dict(statement="March rainfall was 17.25 mm.", ref=ref, quote="March / 17.25", table_value=True)]
            else:
                result = {key + "-page": dict(source, evidence_type="unverified", text="Table extraction is running locally.")}
                claims = []
            self.client.responses.create.side_effect = [
                response("search_articles", query="March rainfall"),
                response("inspect_pdf_table", ref=key, focus="rainfall March"),
                response("finish_answer", claims=claims, limitation=None)]
            with self.subTest(ready=ready), patch.object(agent, "inspect_pdf_table", return_value=result) as lookup:
                answer = agent.ask("What was March rainfall?", self.collection, Path("."), self.client).answer
                lookup.assert_called_once()
                self.assertIn("#page=8", answer)
                self.assertIn("17.25 mm" if ready else "unverified", answer)

    def test_empty_collection_skips_paid_calls(self):
        self.collection.count.return_value = 0
        result = agent.ask("Gas storage?", self.collection, Path("."), self.client)
        self.client.responses.create.assert_not_called()
        self.assertEqual(result.answer, agent.INSUFFICIENT)
