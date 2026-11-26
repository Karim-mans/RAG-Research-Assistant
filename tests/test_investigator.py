import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from langsmith import tracing_context

from scripts.investigator import tools


class DiagnosticToolsTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "answers.jsonl"
        self.enterContext(patch.dict(os.environ, {"RAG_EVAL_RUN_DIR": directory}))
        self.enterContext(tracing_context(enabled=False))
        self.passage = {"source_id": "ons", "title": "CPI bulletin", "reference_period": "2025-12",
                        "paragraph_start": 2, "paragraph_end": 4, "text": "December CPI was 3.4%."}
        self.row = {"run_id": "working", "question": "What was December CPI?", "actual_answer": "3.4% [P325.1]",
                    "context": [f"[P325.1] {json.dumps(self.passage)}"], "expected_answer": "private key"}

    def save(self, *rows):
        self.path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    def test_legacy_export_is_scoped_to_observed_evidence(self):
        self.save(self.row)
        inputs = {"run_id": "working"}
        trace = tools.get_run_trace.invoke(inputs)
        self.assertNotIn("expected_answer", trace)
        self.assertNotIn("model_visible_context", trace)
        self.assertNotIn("model_call_count", trace)
        self.assertEqual(trace["evidence_refs"], ["P325.1"])
        context = tools.get_model_context.invoke(inputs)
        self.assertEqual(context, {"scope": "run", "model_visible_context": self.row["context"]})
        resolved = tools.get_model_context.invoke({**inputs, "ref": trace["evidence_refs"][0]})
        self.assertEqual(resolved["passage"], self.passage)
        inventory = tools.inspect_index.invoke({**inputs, "edition": "2025-12", "report": "CPI bulletin"})
        self.assertEqual(inventory["status"], "unknown")
        self.assertEqual(tools.get_model_context.invoke({**inputs, "model_call_id": "answer"})["status"], "unknown")
        self.assertEqual(tools.get_search_trace.invoke({**inputs, "search_id": "first"})["status"], "unknown")

    def test_count_only_export_keeps_per_call_evidence_unknown(self):
        inputs = {"run_id": "working"}
        for count in (0, 2):
            with self.subTest(count=count):
                self.save({**self.row, "model_calls": count})
                trace = tools.get_run_trace.invoke(inputs)
                self.assertEqual(trace["model_call_count"], count)
                self.assertNotIn("model_call_ids", trace)
                self.assertEqual(tools.get_model_context.invoke(inputs)["model_visible_context"], self.row["context"])
                call = tools.get_model_context.invoke({**inputs, "model_call_id": "answer"})
                self.assertEqual(call["status"], "unknown")

    def test_recorded_stages_keep_lookups_and_order_separate(self):
        row = {**self.row, "index_inventory": {"complete": True, "editions": [
            {"report": "CPI", "edition": "June", "archived": True, "parsed": True, "indexed": False}]},
            "searches": {"first": {"reranker_used": False, "fused": []},
                         "second": {"reranker_used": True, "reranked": ["May", "June"], "cutoff": 1}},
            "model_calls": {"answer": {"ordered_evidence": ["May"], "omitted": ["June"]}},
            "chunks": {"325:body:3": {"parsed_excerpt": "June: 3.4%", "indexed_chunk": "3.4%"}}}
        self.save(row)
        inputs = {"run_id": "working"}
        self.assertEqual(tools.get_run_trace.invoke(inputs)["search_ids"], ["first", "second"])
        self.assertEqual(tools.get_search_trace.invoke({**inputs, "search_id": "second"})["observation"], row["searches"]["second"])
        self.assertEqual(tools.get_model_context.invoke({**inputs, "model_call_id": "answer"})["observation"], row["model_calls"]["answer"])
        self.assertIn("error", tools.get_model_context.invoke({**inputs, "model_call_id": "answer", "ref": "P325.1"}))
        self.assertEqual(tools.get_search_trace.invoke({**inputs, "search_id": "unknown"})["status"], "not_found")
        june = tools.inspect_index.invoke({**inputs, "report": "CPI", "edition": "June"})
        self.assertFalse(june["entries"][0]["indexed"])
        self.assertEqual(tools.inspect_index.invoke({**inputs, "report": "CPI", "edition": "July"})["status"], "absent")
        row["index_inventory"]["complete"] = False
        self.save(row)
        self.assertEqual(tools.inspect_index.invoke({**inputs, "report": "CPI", "edition": "July"})["status"], "unknown")
        self.assertEqual(tools.inspect_chunk.invoke({**inputs, "source_location": "325:body:3"})["observation"],
                         row["chunks"]["325:body:3"])

    def test_comparison_matches_a_split_by_source_span(self):
        context = []
        for ref, start, end in [("P325.2", 2, 3), ("P325.3", 4, 4)]:
            passage = {**self.passage, "paragraph_start": start, "paragraph_end": end}
            context.append(f"[{ref}] {json.dumps(passage)}")
        self.save(self.row, {**self.row, "run_id": "new", "actual_answer": "3.4% [P325.3]", "context": context})
        diff = tools.compare_runs.invoke({"run_id": "new", "working_run_id": "working"})
        self.assertEqual(diff["changes"]["citations"]["suspect"], ["P325.3"])
        links = diff["source_differences"][0]["overlapping_spans"]
        self.assertEqual(links, [{"working": "P325.1", "suspect": ref} for ref in ("P325.2", "P325.3")])
        self.assertEqual(diff["not_recorded"]["searches"], ["working", "suspect"])

    def test_unknown_runs_and_noncitation_messages(self):
        self.save({**self.row, "context": ["No matching edition."]})
        self.assertIn("error", tools.get_run_trace.invoke({"run_id": "missing"}))
        self.assertEqual(tools.get_model_context.invoke({"run_id": "working", "ref": "[P325.1]"})["status"], "not_found")

    def test_investigation_compares_separate_exports(self):
        from scripts.investigator.agent import agent, investigate
        from scripts.investigator.objects import Diagnosis

        baseline = self.path.parent / "previous-release"
        baseline.mkdir()
        (baseline / "answers.jsonl").write_text(json.dumps(self.row), encoding="utf-8")
        self.save({**self.row, "run_id": "new", "rerank_model": "test-reranker", "rerank_calls": 1})
        expected = Diagnosis(stage="healthy", evidence="Both answers cite the December passage.")

        def replay(inputs, config):
            self.assertIn("working", inputs["messages"][0][1])
            trace = tools.get_run_trace.invoke({"run_id": "new"}, config=config)
            self.assertEqual(trace["rerank_calls"], 1)
            other = tools.get_run_trace.invoke({"run_id": "unrelated"}, config=config)
            self.assertIn("was not supplied", other["error"])
            diff = tools.compare_runs.invoke({"run_id": "new", "working_run_id": "working"}, config=config)
            self.assertEqual(diff["not_recorded"]["rerank_model"], ["working"])
            self.assertEqual(diff["not_recorded"]["searches"], ["working", "suspect"])
            return {"structured_response": expected}

        with patch.object(agent, "invoke", side_effect=replay):
            self.assertEqual(investigate("new", "Check citations", working_run_id="working",
                                         working_run_dir=baseline), expected)


class ArchivedTableTest(unittest.TestCase):
    """The investigator re-reads a cited table with the rules its collector used to save it."""

    def excerpt(self, source, raw, rows):
        from scripts.ingestion.sections import evidence_sections
        from scripts.investigator.archive_chunk import original_excerpt

        document = {"source": source, "tables": [{"ordinal": 1, "caption": None, "rows": rows}]}
        _, paragraphs, locations = next(s for s in evidence_sections(document) if s[0] == "table-1")
        return original_excerpt(raw, document, "table-1", paragraphs, locations, 1, 2)

    def test_ons_cell_with_inline_markup_is_found(self):
        from scripts.ingestion.collectors import ons
        from scripts.ingestion.common import parse_html

        raw = b"<main><table><tr><th>Measure</th><th>Rate</th></tr><tr><td>CPI<sup>1</sup></td><td>3.8%</td></tr></table></main>"
        rows = ons.saved_table_rows(parse_html(raw).xpath("//table")[0])
        self.assertEqual(rows[1][0]["text"], "CPI1")
        self.assertEqual(self.excerpt("ons", raw, rows)["text"], "Row 1: Measure | Rate\nRow 2: CPI1 | 3.8%")

    def test_eia_row_numbers_skip_rows_without_cells(self):
        from scripts.ingestion.collectors import eia_news
        from scripts.ingestion.common import parse_html

        raw = b"<div><table><tr><th>Year</th><th>Bcf</th></tr><tr></tr><tr><td>2024</td><td>400</td></tr></table></div>"
        rows = eia_news.saved_table_rows(parse_html(raw).xpath("//table")[0])
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.excerpt("eia_news", raw, rows)["text"], "Row 1: Year | Bcf\nRow 2: 2024 | 400")
