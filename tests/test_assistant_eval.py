from contextlib import redirect_stdout
import importlib
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from dotenv import load_dotenv

import evals
from evals.assistant import eval_all
from evals.assistant.facts_seen import facts_seen, failure_kind
from scripts.rag_assistant.research_agent.utils.models import escalation_model, set_escalation_model
from scripts.rag_assistant.research_agent.utils.saved_run import read_rows, write_rows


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

    def test_a_clarifying_question_scores_zero_without_the_judge_and_is_counted(self):
        self.save("asked", "Which country or region do you mean?", "needs_detail")
        result = {"run_id": "asked", "review": {"status": "declined"}}
        row = eval_all.paired_row(self.case, result, 3.0, self.live, self.metric({}))  # a judge call would fail
        self.assertEqual((row["first_outcome"], row["final_correctness"]), ("needs_detail", 0.0))
        self.assertEqual(eval_all.summarize([row])["needs_detail"], 1)

    def test_a_failed_answer_says_whether_its_facts_reached_the_model(self):
        anchor = "bls:cpi_04102026.htm:2171:abc:page-1.1"
        case = {**self.case, "facts": {"f1": "In March 2026 CPI-U rose 3.3%.", "f2": "Gasoline rose 21.2%."},
                "anchors": {anchor: ["f1"], "bls:cpi_04102026.htm:2171:abc:page-2.1": ["f2"]},
                "evidence": [{"fact": "In March 2026 CPI-U rose 3.3%.", "passage_id": anchor, "quote": "increased 3.3"},
                             {"fact": "Gasoline rose 21.2%.", "passage_id": "bls:cpi_04102026.htm:2171:abc:page-2.1",
                              "quote": "rose 21.2 percent"}]}
        write_rows(self.live / "only" / "answers.jsonl",
                   [{"id": "only", "run_id": "only", "question": "What changed?", "actual_answer": "CPI rose.",
                     "outcome": "cited_answer", "context": ['[P2171.page-1.1-context] {"text": "The index increased 3.3 percent."}']}])
        result = {"run_id": "only", "review": {"metrics": {}, "no_answer": False}}
        row = eval_all.paired_row(case, result, 9.0, self.live, self.metric({"CPI rose.": [0.2]}))
        # The expansion of the anchored passage counts as the passage; the second fact never arrived.
        self.assertEqual((row["facts_seen"], row["failure_kind"]), ({"f1": "seen", "f2": "missing"}, "retrieval"))
        self.assertEqual(eval_all.summarize([row])["failure_kinds"],
                         {"retrieval": 1, "check": 0, "answer": 0, "no_reference_facts": 0})

    def test_fact_statuses_and_failure_kinds(self):
        case = {"facts": {"f1": "Prices rose 2.4% in 2026."},
                "anchors": {"bls:x.htm:2173:abc:page-1.1": ["f1"]},
                "evidence": [{"fact": "Prices rose 2.4% in 2026.", "passage_id": "bls:x.htm:2173:abc:page-1.1",
                              "quote": "all items index increased 2.4 percent"}]}
        quoted = ['[P2173.page-9.2] {"text": "The all items index increased 2.4 percent."}']
        other_month = ['[P2172.page-1.1] {"text": "The all items index increased 2.4 percent in 2026."}']
        row_of_table = ['[P2172.page-20-table-1.9] {"text": "All items | 2026 | 2.4"}']
        self.assertEqual(facts_seen(case, quoted), {"f1": "seen"})  # the quote, elsewhere in the same document
        # The same quote in another bulletin is not the fact, but its figures are worth a manual read.
        self.assertEqual(facts_seen(case, other_month), {"f1": "figures"})
        self.assertEqual(facts_seen(case, row_of_table), {"f1": "figures"})
        self.assertEqual(facts_seen(case, ['[P2172.page-1.1] {"text": "Rose 2.45% in 2026."}']), {"f1": "missing"})
        self.assertEqual(failure_kind({"f1": "seen", "f2": "figures"}, False), "check")
        self.assertEqual(failure_kind({"f1": "seen"}, False), "answer")
        self.assertEqual(failure_kind({}, False), "no_reference_facts")
        self.assertIsNone(failure_kind({"f1": "missing"}, True))

    def test_repeats_are_summarized_per_question(self):
        def row(id, first, final, kind=None):
            return {"id": id, "first_correctness": first, "final_correctness": final, "investigated": False,
                    "retried": False, "result": "unchanged", "kept_first": False, "seconds": 1.0, "failure_kind": kind}
        repeats = [[row("a", 1.0, 1.0), row("b", 0.2, 0.2, "answer"), row("c", 1.0, 1.0)],
                   [row("a", 1.0, 1.0), row("b", 0.2, 0.2, "retrieval"), row("c", 0.5, 0.5, "answer")],
                   [row("a", 0.4, 1.0), {"id": "b", "error": "RerankError"}, row("c", 1.0, 1.0)]]
        combined = eval_all.combine(repeats)
        self.assertEqual((combined["always_pass"], combined["always_fail"], combined["flipped"]), (["a"], ["b"], ["c"]))
        self.assertEqual((combined["mean_final_pass"], combined["min_final_pass"], combined["max_final_pass"]), (1.67, 1, 2))
        self.assertEqual(combined["per_question"]["a"], {"graded": 3, "final_pass": 3, "first_pass": 2})
        self.assertEqual(combined["per_question"]["b"]["graded"], 2)  # an error is not counted as a failure
        self.assertEqual((combined["errors"], combined["failure_kinds"]["answer"]), (1, 2))

    def test_each_repeat_keeps_its_own_results_and_live_runs(self):
        folder, workflow = self.live / "run-2", Mock()

        def invoke(state):
            # The graph saves the live run wherever RAG_LIVE_RUN_DIR points when it answers.
            write_rows(Path(os.environ["RAG_LIVE_RUN_DIR"]) / "only" / "answers.jsonl",
                       [{"id": "only", "run_id": "only", "question": "What changed?", "actual_answer": "Costs rose.",
                         "context": [], "outcome": "cited_answer"}])
            return {"run_id": "only", "review": {"metrics": {}, "no_answer": False}}

        workflow.invoke.side_effect = invoke
        with patch.dict(os.environ), redirect_stdout(StringIO()):
            rows = eval_all.run_repeat([self.case], folder, workflow, Mock(), self.metric({"Costs rose.": [1.0]}), 2)
        self.assertEqual(read_rows(folder / "results.jsonl"), rows)
        self.assertTrue((folder / "live" / "only" / "answers.jsonl").exists())
        self.assertEqual((rows[0]["final_correctness"], rows[0]["failure_kind"]), (1.0, None))

    def test_a_retry_takes_a_second_pace_slot(self):
        pacer, workflow = Mock(), Mock()
        workflow.invoke.return_value = {"run_id": "final", "first_attempt": {"run_id": "first"}}
        eval_all.run_case(workflow, "What changed?", pacer)
        self.assertEqual(pacer.wait.call_count, 2)
        workflow.invoke.return_value = {"run_id": "only"}
        eval_all.run_case(workflow, "What changed?", pacer)
        self.assertEqual(pacer.wait.call_count, 3)


class EscalationOffInEvalsTest(unittest.TestCase):
    def test_the_live_assistant_keeps_an_escalation_model_while_importing_eval_code(self):
        # The investigator's triggers import evals.answer_quality, so importing evals must not change the setting.
        with patch.dict(os.environ, RAG_ESCALATION_MODEL="strong-model"):
            importlib.reload(evals)
            self.assertEqual(escalation_model(), "strong-model")

    def test_an_eval_stays_on_the_default_model_whatever_env_says(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / ".env").write_text("RAG_ESCALATION_MODEL=strong-model\n")
        with patch.dict(os.environ):
            set_escalation_model(None)
            load_dotenv(folder / ".env")
            self.assertIsNone(escalation_model())
            set_escalation_model("strong-model")  # the assistant eval's --escalation-model
            self.assertEqual(escalation_model(), "strong-model")
