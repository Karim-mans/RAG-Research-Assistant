from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from evals.answer_quality.files import write_rows
from evals.assistant import eval_all


class FakeMetric:
    """Scores an answer by its text, in order, so a test can script borderline repeats."""

    def __init__(self, scores):
        self.scores = scores

    def measure(self, case):
        self.score = self.scores[case.actual_output].pop(0)
        self.reason = f"{case.actual_output} scored {self.score}"


class PairedEvalTest(unittest.TestCase):
    def setUp(self):
        self.live = Path(self.enterContext(TemporaryDirectory()))
        self.case = {"id": "winter", "question": "What changed?", "answerability": "answerable",
                     "expected_answer": "Costs were revised up."}

    def save(self, run_id, answer, outcome):
        write_rows(self.live / run_id / "answers.jsonl",
                   [{"id": run_id, "run_id": run_id, "question": "What changed?", "actual_answer": answer,
                     "context": [], "outcome": outcome}])

    def metric(self, scores):
        shared = FakeMetric(scores)
        return lambda: shared

    def test_each_combination_gets_one_outcome(self):
        cases = {(False, True, True, True): "rescued", (True, False, True, True): "degraded",
                 (False, False, False, False): "missed", (True, True, True, False): "unneeded",
                 (False, False, True, True): "unchanged", (True, True, False, False): "unchanged"}
        self.assertEqual(eval_all.outcome(False, False, True, True, 0.5, 0.0), "worse")
        self.assertEqual(eval_all.outcome(False, False, True, True, 0.2, 0.6), "unchanged")
        for (first, final, investigated, retried), expected in cases.items():
            with self.subTest(expected=expected):
                self.assertEqual(eval_all.outcome(first, final, investigated, retried), expected)

    def test_borderline_scores_are_repeated_and_the_median_kept(self):
        self.save("a", "Close call.", "cited_answer")
        row = eval_all.saved_answer(self.live, "a")
        score, reason, scores = eval_all.grade(row, "Ref.", self.metric({"Close call.": [0.7, 0.5, 0.6]}))
        self.assertEqual((score, scores, reason), (0.6, [0.7, 0.5, 0.6], "Close call. scored 0.6"))
        self.save("b", "Clear.", "cited_answer")
        score, _, scores = eval_all.grade(eval_all.saved_answer(self.live, "b"), "Ref.", self.metric({"Clear.": [1.0]}))
        self.assertEqual((score, scores), (1.0, [1.0]))

    def test_a_lower_passing_score_is_still_an_unneeded_investigation(self):
        self.assertEqual(eval_all.outcome(True, True, True, True, 1.0, 0.9), "unneeded")

    def test_a_discarded_retry_reuses_the_grade_for_the_answer_that_was_kept(self):
        self.save("first", "Costs rose.", "cited_answer")
        result = {"run_id": "first", "first_attempt": {"run_id": "first"},
                  "kept_first": {"retry_run_id": "discarded"}}
        row = eval_all.paired_row(self.case, result, 45.0, self.live,
                                  self.metric({"Costs rose.": [0.7, 0.8, 0.6]}))
        self.assertEqual(row["first_correctness"], row["final_correctness"])
        self.assertEqual(row["first_scores"], row["final_scores"])
        self.assertEqual(row["first_reason"], row["final_reason"])
        self.assertTrue(row["retried"])
        self.assertTrue(row["kept_first"])
        self.assertEqual(row["discarded_retry_run_id"], "discarded")
        self.assertEqual(row["result"], "unneeded")

    def test_a_retried_refusal_is_paired_with_its_final_answer(self):
        self.save("first", "I couldn't verify an answer.", "insufficient_evidence")
        self.save("final", "Costs were revised up.", "cited_answer")
        result = {"run_id": "final", "review": {"metrics": {}, "no_answer": False},
                  "first_attempt": {"run_id": "first", "hint": "Search EIA news.",
                                    "review": {"metrics": {}, "no_answer": True},
                                    "investigation": {"diagnosis": {"stage": "retrieval"}}}}
        metric = self.metric({"I couldn't verify an answer.": [0.0], "Costs were revised up.": [1.0]})
        row = eval_all.paired_row(self.case, result, 41.0, self.live, metric)
        self.assertEqual((row["result"], row["trigger"], row["diagnosis_stage"]), ("rescued", "no_answer", "retrieval"))
        self.assertEqual((row["first_correctness"], row["final_correctness"]), (0.0, 1.0))
        self.assertEqual((row["first_run_id"], row["final_run_id"], row["retry_hint"]), ("first", "final", "Search EIA news."))

    def test_an_unflagged_wrong_answer_is_a_miss(self):
        self.save("only", "Costs fell.", "cited_answer")
        result = {"run_id": "only", "review": {"metrics": {"faithfulness": {"score": 1.0}}, "no_answer": False}}
        row = eval_all.paired_row(self.case, result, 12.0, self.live, self.metric({"Costs fell.": [0.1]}))
        self.assertEqual((row["result"], row["investigated"], row["retried"]), ("missed", False, False))
        summary = eval_all.summarize([row, {"id": "broken", "error": "RerankError"}])
        self.assertEqual((summary["questions"], summary["errors"], summary["missed"], summary["final_pass"]), (1, 1, 1, 0))

    def test_a_retry_takes_a_second_pace_slot(self):
        pacer, workflow = Mock(), Mock()
        workflow.invoke.return_value = {"run_id": "final", "first_attempt": {"run_id": "first"}}
        eval_all.run_case(workflow, "What changed?", pacer)
        self.assertEqual(pacer.wait.call_count, 2)
        workflow.invoke.return_value = {"run_id": "only"}
        eval_all.run_case(workflow, "What changed?", pacer)
        self.assertEqual(pacer.wait.call_count, 3)
