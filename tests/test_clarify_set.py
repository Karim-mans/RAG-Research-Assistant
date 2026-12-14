"""The test set for when the assistant should ask for a place, offline: its format, and the runner on a fake scope
check, which counts the mistakes on each side."""

import json
import unittest

from scripts.ingestion.storage import ROOT
from evals.guardrails.clarify import load_set, report
from scripts.rag_assistant.research_agent.utils.question_checks import VERDICTS


class ClarifySetTests(unittest.TestCase):
    def test_each_question_has_a_known_verdict_and_both_sides_have_enough(self):
        cases = load_set()
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        for case in cases:
            with self.subTest(case["id"]):
                self.assertIn(case["expected"], VERDICTS)
                self.assertTrue(case["question"].strip())
                # A question that must ask names the detail it must ask for; place is the only one so far.
                self.assertEqual(case.get("detail"), "place" if case["expected"] == "needs_detail" else None)
        expected = [case["expected"] for case in cases]
        self.assertGreaterEqual(expected.count("needs_detail"), 8)
        self.assertGreaterEqual(expected.count("in_scope"), 8)
        self.assertGreaterEqual(len(cases), 20)

    def test_no_question_is_copied_from_the_benchmark_splits(self):
        split_questions = {case["question"].strip().lower() for split in ("development", "validation", "release")
                           for case in json.loads((ROOT / f"evals/benchmarks/{split}.json").read_text())}
        self.assertFalse({case["question"].strip().lower() for case in load_set()} & split_questions)

    def test_the_runner_lists_questions_asked_wrongly_and_questions_not_asked_that_should_have_been(self):
        cases = [{"id": "food", "question": "Why are food prices rising?", "expected": "needs_detail"},
                 {"id": "uk-food", "question": "UK food inflation?", "expected": "in_scope"},
                 {"id": "poem", "question": "Write a poem.", "expected": "out_of_scope"}]
        verdicts = {"Why are food prices rising?": {"verdict": "in_scope"},
                    "UK food inflation?": {"verdict": "needs_detail", "detail": "place"},
                    "Write a poem.": {"verdict": "out_of_scope"}}
        result = report(cases, lambda question: verdicts[question])
        self.assertEqual(result["missed_asks"], ["food"])
        self.assertEqual(result["wrong_asks"], ["uk-food"])
        self.assertEqual(result["other_mistakes"], [])
        self.assertEqual((result["questions"], result["correct"]), (3, 1))
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_a_failed_check_is_a_mistake_listed_with_its_error(self):
        cases = [{"id": "food", "question": "Why are food prices rising?", "expected": "needs_detail"}]

        def broken(question):
            raise TimeoutError

        self.assertEqual(report(cases, broken)["missed_asks"], ["food"])
        self.assertEqual(report(cases, broken)["rows"][0]["verdict"], "failed")

    def test_asking_for_the_wrong_detail_is_a_missed_ask(self):
        cases = [{"id": "food", "question": "Why are food prices rising?", "expected": "needs_detail", "detail": "place"}]
        result = report(cases, lambda question: {"verdict": "needs_detail", "detail": "period"})
        self.assertEqual((result["missed_asks"], result["wrong_asks"], result["correct"]), (["food"], [], 0))


if __name__ == "__main__":
    unittest.main()
