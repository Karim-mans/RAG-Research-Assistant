import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from evals.gate import review, run
from tests.test_gate import CITED, FakeAnswer, cases, saved


def fill(sheet, question_id, mark="", cause="", note=""):
    """Fill one question's lines as a reviewer would in an editor; other questions are left alone."""
    text = sheet.read_text(encoding="utf-8")
    start = text.index(f"<!-- question {question_id} ")
    end = text.find("<!-- question ", start + 1)
    end = len(text) if end == -1 else end
    section = text[start:end]
    for name, value in (("Mark", mark), ("Cause", cause), ("Note", note)):
        section = re.sub(rf"^{name}:.*$", f"{name}: {value}".rstrip(), section, count=1, flags=re.M)
    sheet.write_text(text[:start] + section + text[end:], encoding="utf-8")


class ReviewSheetTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.sheet = self.folder / review.SHEET

    def test_the_sheet_lists_each_answer_with_its_quotes_and_round_trips_what_is_filled_in(self):
        run.run_gate(cases("a", "b", "c"), self.folder, FakeAnswer({
            "question a": saved("a", cited=CITED),
            "question b": saved("b", outcome="citation_failure"),
            "question c": TimeoutError("slow")}))
        text = self.sheet.read_text(encoding="utf-8")
        self.assertIn("question a", text)
        self.assertIn('[P1.1] "rose"', text)
        # Nothing is filled in yet; an errored question has no run to mark.
        self.assertEqual(review.read_sheet(self.sheet), {
            "a": {"run_id": "a", "mark": None, "cause": None, "note": None},
            "b": {"run_id": "b", "mark": None, "cause": None, "note": None}})
        fill(self.sheet, "a", mark="correct", note="Matches the bulletin: 3.2% in October.")
        fill(self.sheet, "b", mark="incomplete", cause="misquote")
        self.assertEqual(review.read_sheet(self.sheet), {
            "a": {"run_id": "a", "mark": "correct", "cause": None, "note": "Matches the bulletin: 3.2% in October."},
            "b": {"run_id": "b", "mark": "incomplete", "cause": "misquote", "note": None}})

    def test_rerunning_errors_keeps_the_marks_already_filled_in_and_adds_the_rerun_question(self):
        run.run_gate(cases("a", "b"), self.folder, FakeAnswer({"question a": saved("a", cited=CITED),
                                                                "question b": ConnectionError("provider down")}))
        fill(self.sheet, "a", mark="Wrong while looking right", cause="dropped-fact", note="Says 3.1%, not 3.2%.")
        run.rerun_errors(self.folder, FakeAnswer({"question b": saved("b2", cited=CITED)}))
        self.assertEqual(review.read_sheet(self.sheet), {
            "a": {"run_id": "a", "mark": "wrong", "cause": "dropped-fact", "note": "Says 3.1%, not 3.2%."},
            "b": {"run_id": "b2", "mark": None, "cause": None, "note": None}})

    def test_a_citation_failure_shows_the_draft_the_check_refused(self):
        draft = {"name": "finish_answer", "args": {"claims": [
            {"statement": "Prices rose 3.2%.", "ref": "P2.1", "quote": "rose 3.2 per cent", "table_value": False,
             "additional_sources": [{"ref": "P3.4", "quote": "in October", "table_value": False}]}],
            "limitation": None}}
        failed = saved("a", outcome="citation_failure")
        failed.tool_calls = [{"name": "search_articles", "args": {"query": "cpi"}}, draft]
        run.run_gate(cases("a"), self.folder, FakeAnswer({"question a": failed}))
        text = self.sheet.read_text(encoding="utf-8")
        self.assertIn('Refused draft:\n- Prices rose 3.2%. [P2.1] "rose 3.2 per cent" [P3.4] "in October"', text)

    def test_a_rerun_with_a_mark_the_sheet_does_not_know_stops_before_asking_anything(self):
        run.run_gate(cases("a", "b"), self.folder, FakeAnswer({"question a": saved("a", cited=CITED),
                                                                "question b": TimeoutError("slow")}))
        fill(self.sheet, "a", mark="mostly right")
        again = FakeAnswer({"question b": saved("b2", cited=CITED)})
        with self.assertRaisesRegex(ValueError, "question a"):
            run.rerun_errors(self.folder, again)
        self.assertEqual(again.asked, [])

    def test_a_mark_or_cause_the_sheet_does_not_know_is_reported_with_its_question(self):
        run.run_gate(cases("a"), self.folder, FakeAnswer({"question a": saved("a", cited=CITED)}))
        fill(self.sheet, "a", mark="mostly right")
        with self.assertRaisesRegex(ValueError, "question a: 'mostly right' is not a mark"):
            review.read_sheet(self.sheet)


class VerdictTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.sheet = self.folder / review.SHEET

    def gate(self, citation_failures, errors=0, questions=30):
        """A gate run of 30 questions, the first ones ending in citation failures and the last ones in errors."""
        ids = [f"q{n:02}" for n in range(1, questions + 1)]
        scripted = {}
        for n, i in enumerate(ids):
            if n < citation_failures:
                scripted[f"question {i}"] = saved(i, outcome="citation_failure")
            elif n >= questions - errors:
                scripted[f"question {i}"] = TimeoutError("slow")
            else:
                scripted[f"question {i}"] = saved(i, cited=CITED)
        run.run_gate(cases(*ids), self.folder, FakeAnswer(scripted))
        return ids

    def mark_all(self, ids, citation_failures, cause="misquote"):
        """Every citation failure marked incomplete with a cause, every other answer correct."""
        for n, i in enumerate(ids):
            if n < citation_failures:
                fill(self.sheet, i, mark="incomplete", cause=cause)
            else:
                fill(self.sheet, i, mark="correct")

    def test_two_citation_failures_of_thirty_pass_and_three_fail(self):
        ids = self.gate(citation_failures=2)
        self.mark_all(ids, 2)
        result = review.verdict(self.folder)
        self.assertEqual((result["verdict"], result["citation_failures"], result["reasons"]), ("pass", 2, []))
        ids = self.gate(citation_failures=3)
        self.mark_all(ids, 3)
        result = review.verdict(self.folder)
        self.assertEqual((result["verdict"], result["citation_failures"]), ("fail", 3))
        self.assertEqual(result["reasons"], ["3 citation failures, more than 2"])

    def test_one_answer_wrong_while_looking_right_fails_the_gate(self):
        ids = self.gate(citation_failures=0)
        self.mark_all(ids, 0)
        fill(self.sheet, "q07", mark="wrong", cause="dropped-fact")
        result = review.verdict(self.folder)
        self.assertEqual((result["verdict"], result["wrong_while_looking_right"]), ("fail", ["q07"]))
        self.assertEqual(result["reasons"], ["q07 marked wrong while looking right"])

    def test_an_unmarked_answer_an_error_not_rerun_or_a_failure_without_a_cause_is_incomplete(self):
        ids = self.gate(citation_failures=1)
        self.mark_all(ids, 1)
        fill(self.sheet, "q05", mark="")
        self.assertEqual(review.verdict(self.folder)["verdict"], "incomplete")
        self.assertEqual(review.verdict(self.folder)["reasons"], ["q05 not marked"])
        fill(self.sheet, "q05", mark="incomplete")
        self.assertEqual(review.verdict(self.folder)["reasons"], ["q05 is a failure without a cause"])
        ids = self.gate(citation_failures=0, errors=1)
        self.mark_all(ids[:-1], 0)
        result = review.verdict(self.folder)
        self.assertEqual((result["verdict"], result["errors"]), ("incomplete", ["q30"]))
        self.assertEqual(result["reasons"], ["q30 errored and was not rerun"])

    def test_a_gate_already_failed_stays_failed_while_marks_are_missing(self):
        self.gate(citation_failures=3, errors=1)
        self.assertEqual(review.verdict(self.folder)["verdict"], "fail")

    def test_the_verdict_counts_marks_and_failures_by_cause(self):
        ids = self.gate(citation_failures=2)
        self.mark_all(ids, 2)
        fill(self.sheet, "q02", mark="incomplete", cause="not-shown")
        fill(self.sheet, "q10", mark="incomplete", cause="wrong-route")
        fill(self.sheet, "q11", mark="refusal")
        fill(self.sheet, "q12", mark="correct", cause="misquote")  # a cause on a passing answer is not a failure
        result = review.verdict(self.folder)
        self.assertEqual(result["marks"], {"correct": 26, "incomplete": 3, "wrong": 0, "refusal": 1})
        self.assertEqual(result["causes"], {"not-shown": 1, "misquote": 1, "dropped-fact": 0, "wrong-route": 1})
        self.assertEqual(result["verdict"], "pass")

    def test_the_verdict_is_saved_with_the_run(self):
        ids = self.gate(citation_failures=0, questions=2)
        self.mark_all(ids, 0)
        result = review.save_verdict(self.folder)
        self.assertEqual(json.loads((self.folder / review.VERDICT).read_text()), result)

    def test_a_run_saved_before_the_sheet_existed_still_reruns_its_errors(self):
        run.run_gate(cases("a"), self.folder, FakeAnswer({"question a": TimeoutError("slow")}))
        self.sheet.unlink()
        run.rerun_errors(self.folder, FakeAnswer({"question a": saved("a2", cited=CITED)}))
        self.assertEqual(review.read_sheet(self.sheet)["a"]["run_id"], "a2")
