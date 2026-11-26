import json
import unittest

from evals.financebench.prepare import select_pilot
from evals.financebench.retrieval import evaluate_case


class FinanceBenchTests(unittest.TestCase):
    def test_pilot_is_stable_under_reordering(self):
        rows = [{"question_type": label, "financebench_id": f"{label}-{i}"}
                for label in ("domain-relevant", "metrics-generated", "novel-generated") for i in range(15)]
        pilot = select_pilot(rows)
        self.assertEqual(pilot, select_pilot(rows[::-1]))
        self.assertEqual(len({r["financebench_id"] for r in pilot}), 25)
        self.assertEqual(sum(r["question_type"] == "domain-relevant" for r in pilot), 9)

    def test_page_rank_and_excerpt_require_the_annotated_document_and_page(self):
        gold = {"financebench_id": "q", "question_type": "domain-relevant", "evidence": [
            {"doc_name": "A", "evidence_page_num": 0, "evidence_text": "Cash flow"},
            {"doc_name": "A", "evidence_page_num": 5, "evidence_text": "Late evidence"}]}
        def entry(ref, text):
            return f"[{ref}] " + json.dumps({"text": text})
        context = [entry("P2.page-1.1", "Cash flow"), entry("P2.page-1.2", "again"),
                   entry("P1.page-1.1", "A different passage")]
        context.extend(entry(f"P1.page-{n}.1", "other material") for n in (2, 3, 4))
        context.append(entry("P1.page-6.2-context", "Late\nevidence"))
        result = evaluate_case(gold, {"id": "q", "context": context}, {1: "A", 2: "B"}, lambda *_: "Cash flow Late evidence")
        first, last = result["annotations"]
        self.assertEqual(first["top5_rank"], 2)
        self.assertFalse(first["in_passage"])
        self.assertEqual(first["best_excerpt_coverage"], 0)
        self.assertTrue(last["seen"] and last["in_passage"])
        self.assertEqual(last["best_excerpt_coverage"], 1)
        self.assertTrue(result["any_page_at_5"])
        self.assertFalse(result["all_pages_at_5"])
        self.assertIsNone(last["top5_rank"])
