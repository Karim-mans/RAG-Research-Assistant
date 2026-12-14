import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evals.answer_quality import collect
from scripts.rag_assistant import steps
from scripts.rag_assistant.research_agent.utils.saved_run import (SavedRun, load_saved_run, read_rows,
                                                                  read_saved_runs, write_rows)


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
        self.assertEqual({k: v for k, v in saved.to_row().items() if k in row}, row)
        with self.assertRaisesRegex(KeyError, "run-2"):
            load_saved_run(self.folder / "answers.jsonl", "run-2")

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
        self.assertIn(steps.RETRY_NOTE + "Search EIA news.", asked.call_args.args[0])
        row = read_rows(steps.live_folder(saved.run_id) / "answers.jsonl")[0]
        self.assertEqual((row["question"], row["retry_of"], row["retry_hint"]),
                         ("How did gas stocks change?", "run-0", "Search EIA news."))


if __name__ == "__main__":
    unittest.main()
