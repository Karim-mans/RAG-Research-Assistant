from dataclasses import replace
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evals.answer_quality import collect
from scripts.rag_assistant import steps
from scripts.rag_assistant.investigator_agent.utils.data import load_trace
from scripts.rag_assistant.research_agent.utils.saved_run import (SavedRun, load_saved_run, read_rows,
                                                                  read_saved_runs, write_rows, write_saved_runs)


def research_run():
    return SavedRun(run_id="run-1", question="How did gas stocks change?", actual_answer="They rose. [P1.1]",
                    answer_model="offline", outcome="cited_answer", tool_calls=[{"name": "finish_answer", "args": {}}],
                    context=['[P1.1] {"text": "They rose."}'], model_contexts={"call-1": {"ordered_evidence": ["P1.1"]}},
                    retrievals=1, model_calls=2, rerank_model="rerank", rerank_calls=1, elapsed_seconds=1.5)


class SavedRunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_a_row_saved_before_the_record_existed_loads_and_writes_back_unchanged(self):
        # The keys a live answer step saved before this record, plus a benchmark label.
        row = {"id": "case-1", "run_id": "run-1", "question": "q", "actual_answer": "a", "cited": None,
               "expected_answer": None, "answer_model": "m", "outcome": "cited_answer", "tool_calls": [],
               "context": [], "searches": {}, "model_contexts": {}, "model_calls": 3, "rerank_calls": 1,
               "rerank_model": "rerank", "split": "development"}
        write_rows(self.folder / "answers.jsonl", [row])
        saved = load_saved_run(self.folder / "answers.jsonl", "run-1")
        self.assertEqual((saved.id, saved.model_calls, saved.labels), ("case-1", 3, {"split": "development"}))
        self.assertIsNone(saved.input_tokens)
        self.assertIsNone(saved.model_call_log)
        self.assertIsNone(saved.escalated)
        self.assertEqual({k: v for k, v in saved.to_row().items() if k in row}, row)
        with self.assertRaisesRegex(KeyError, "run-2"):
            load_saved_run(self.folder / "answers.jsonl", "run-2")

    def test_labels_are_saved_as_top_level_keys_only(self):
        run = research_run()
        run.labels = {"split": "development"}
        write_rows(self.folder / "answers.jsonl", [run.to_row()])
        [row] = read_rows(self.folder / "answers.jsonl")
        self.assertNotIn("labels", row)
        self.assertEqual(load_saved_run(self.folder / "answers.jsonl", "run-1").labels, {"split": "development"})

    def test_step_timings_survive_a_write_and_load(self):
        run = research_run()
        run.model_call_log = [{"model": "offline", "seconds": 1.25, "input_tokens": 1200, "output_tokens": 40,
                               "cached_tokens": 1024},
                              {"model": "offline", "seconds": 0.5, "input_tokens": None, "output_tokens": None,
                               "cached_tokens": None}]
        run.searches = {"search-1": {"query": "gas", "seconds": {"total": 0.9, "keyword": None, "vector": 0.4,
                                                                 "rerank": 0.3}}}
        run.escalated = "citation_repair"
        write_rows(self.folder / "answers.jsonl", [run.to_row()])
        loaded = load_saved_run(self.folder / "answers.jsonl", "run-1")
        self.assertEqual((loaded.model_call_log, loaded.searches, loaded.escalated, loaded.labels),
                         (run.model_call_log, run.searches, "citation_repair", {}))

    def test_a_run_that_did_not_escalate_saves_no_escalated_key(self):
        write_rows(self.folder / "answers.jsonl", [research_run().to_row()])
        [row] = read_rows(self.folder / "answers.jsonl")
        self.assertNotIn("escalated", row)
        self.assertIsNone(load_saved_run(self.folder / "answers.jsonl", "run-1").escalated)

    def test_a_row_with_only_the_required_fields_loads(self):
        write_rows(self.folder / "answers.jsonl", [{"run_id": "r", "question": "q", "actual_answer": "a"}])
        [saved] = read_saved_runs(self.folder / "answers.jsonl")
        self.assertEqual((saved.id, saved.outcome, saved.context), ("r", None, []))

    def test_live_and_collected_runs_save_the_same_fields(self):
        """Apart from a benchmark question's labels, a live run and a collected run are the same record."""
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": str(self.folder / "live"),
                                                  "RAG_ANSWER_MODEL": "offline"}))
        self.enterContext(patch.object(steps, "run_question", return_value=research_run()))
        self.enterContext(patch.object(collect, "run_question", return_value=research_run()))
        live = steps.answer(None, "How did gas stocks change?", "They rose.")
        live_row = read_rows(steps.live_folder(live.run_id) / "answers.jsonl")[0]
        case = {"id": "gas", "question": "How did gas stocks change?", "expected_answer": "They rose.",
                "split": "development", "kind": "k", "origin": "o", "family": "f", "answerability": "a"}
        collected = collect.collect_answer("gas", case, "offline", None, custom=False)
        labels = {"split", "kind", "origin", "family", "answerability"}
        self.assertEqual(set(collected) - labels, set(live_row))
        self.assertEqual(live_row["expected_answer"], "They rose.")
        self.assertEqual(collected["id"], "gas")
        self.assertNotIn("retry_of", live_row)

    def test_a_retry_saves_the_users_question_and_the_hint(self):
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": str(self.folder / "live")}))
        asked = self.enterContext(patch.object(steps, "run_question", return_value=research_run()))
        saved = steps.answer(None, "How did gas stocks change?", hint="Search EIA news.", retry_of="run-0")
        self.assertEqual((asked.call_args.args[0], asked.call_args.kwargs["hint"]),
                         ("How did gas stocks change?", "Search EIA news."))
        row = read_rows(steps.live_folder(saved.run_id) / "answers.jsonl")[0]
        self.assertEqual((row["question"], row["retry_of"], row["retry_hint"]),
                         ("How did gas stocks change?", "run-0", "Search EIA news."))

    def test_a_retry_assumes_the_date_of_the_run_it_retries(self):
        """A retry asked on a later day still reads "latest" from the first attempt's date, so the two compare."""
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": str(self.folder / "live")}))
        earlier = replace(research_run(), run_id="run-0", as_of="2026-03-09")
        write_saved_runs(steps.live_folder("run-0") / "answers.jsonl", [earlier])
        asked = self.enterContext(patch.object(steps, "run_question", return_value=research_run()))
        steps.answer_again(None, {"retry_of": "run-0", "hint": "Search EIA news."})
        self.assertEqual(asked.call_args.kwargs["as_of"], "2026-03-09")
        steps.answer(None, "How did gas stocks change?")
        self.assertIsNone(asked.call_args.kwargs["as_of"])  # a new question assumes today

    def test_a_run_saved_without_a_date_loads_and_saves_without_one(self):
        old = SavedRun.from_row({"run_id": "r", "question": "q", "actual_answer": "a"})
        self.assertIsNone(old.as_of)
        self.assertNotIn("as_of", old.to_row())

    def test_the_investigator_sees_the_date_a_run_assumed(self):
        write_saved_runs(self.folder / "answers.jsonl", [replace(research_run(), as_of="2026-03-09")])
        self.assertEqual(load_trace(self.folder / "answers.jsonl", "run-1").as_of, "2026-03-09")

    def test_shown_passages_read_lines_and_dicts_and_skip_notes(self):
        saved = SavedRun(run_id="r", question="q", actual_answer="a", context=[
            '[P1.1] {"text": "one", "title": "CPI"}', {"ref": "P2.1", "text": "two"},
            "2025-03: no indexed edition from bls reports on this month", "[P3.1] not json"])
        self.assertEqual(saved.passages(), {"P1.1": {"text": "one", "title": "CPI"},
                                            "P2.1": {"ref": "P2.1", "text": "two"}})

    def test_the_investigator_reads_an_old_row_under_its_own_names(self):
        row = {"run_id": "r", "question": "q", "actual_answer": "a [P1.1]", "context": ['[P1.1] {"text": "a"}'],
               "model_calls": 2, "model_contexts": {"call-1": {"ordered_evidence": ["P1.1"]}}, "archive": "x"}
        write_rows(self.folder / "answers.jsonl", [row])
        trace = load_trace(self.folder / "answers.jsonl", "r")
        self.assertEqual(trace.model_dump(exclude_none=True, exclude={"passages_by_ref"}), {
            "run_id": "r", "question": "q", "actual_answer": "a [P1.1]",
            "model_visible_context": ['[P1.1] {"text": "a"}'], "model_call_count": 2,
            "model_calls": {"call-1": {"ordered_evidence": ["P1.1"]}}})
        self.assertEqual(list(trace.passages_by_ref), ["P1.1"])
        # A stage the run did not record stays unrecorded, so a comparison can say so.
        self.assertIsNone(trace.searches)
        write_rows(self.folder / "answers.jsonl", [{**row, "model_calls": -1}])
        with self.assertRaisesRegex(ValueError, "nonnegative"):
            load_trace(self.folder / "answers.jsonl", "r")


if __name__ == "__main__":
    unittest.main()
