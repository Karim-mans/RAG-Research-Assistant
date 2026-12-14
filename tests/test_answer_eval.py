import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from evals.answer_quality import __main__ as pipeline, collect, score
from evals.answer_quality.files import CORRECTNESS_RUBRIC, METRICS
from evals.answer_quality.report import render
from scripts.rag_assistant.research_agent.utils.objects import CitedAnswer
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun, read_rows, write_rows


class AnswerEvaluationTests(unittest.TestCase):
    def test_all_split_has_unique_cases_and_preserves_split_labels(self):
        # main() pins the date, the escalation model and the scope check for its process; keep them out of later tests.
        with TemporaryDirectory() as tmp, patch("sys.argv", ["collect", "--split", "all", "--run-dir", tmp]), \
                patch.dict(os.environ):
            with patch.object(collect, "collect_cases") as run:
                collect.main()
            cases = run.call_args.args[0]
            self.assertEqual(len(cases), 80)
            self.assertEqual(len({c["id"] for c in cases}), 80)
            self.assertEqual([sum(c["split"] == s for c in cases) for s in
                              ("development", "validation", "release")], [40, 20, 20])

    def test_resume_only_calls_unfinished_questions(self):
        self.enterContext(patch.object(collect, "local_collection"))
        cases = [{"id": n, "question": n, "expected_answer": "answer"} for n in ("first", "second")]
        calls = [{"name": "search_articles", "args": {"query": "first"}}]
        cited = CitedAnswer([{"statement": "answer", "citations": [{"ref": "P1.1", "quote": "answer"}]}])
        result = SavedRun(run_id="local", question="first", actual_answer="answer [P1.1]", answer_model="offline",
                          outcome="cited_answer", cited=cited.to_dict(), tool_calls=calls, elapsed_seconds=0.01,
                          rerank_model=collect.RERANK_MODEL)
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {"LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false",
                                                            "RAG_ANSWER_MODEL": "offline"}):
            folder = Path(tmp)
            with patch.object(collect, "run_question", side_effect=[result, RuntimeError("interrupted")]):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    collect.collect_cases(cases, folder, checkpoint=True, custom=True)
            self.assertFalse((folder / "answers.jsonl").exists())
            with patch.object(collect, "run_question", return_value=result) as resumed:
                collect.collect_cases(cases, folder, checkpoint=True, custom=True)
                self.assertEqual(resumed.call_count, 1)
                self.assertEqual(resumed.call_args.args[0], "second")
            rows = read_rows(folder / "answers.jsonl")
            self.assertEqual([r["id"] for r in rows], ["first", "second"])
            self.assertEqual(rows[0]["tool_calls"], calls)
            self.assertEqual(rows[0]["cited"], {"claims": cited.claims, "gap": None, "sources": {}})

    def test_parallel_collection_resumes_by_id_and_finishes_in_dataset_order(self):
        cases = [{"id": key, "question": key, "expected_answer": key} for key in ("a", "b", "c")]
        barrier = Barrier(2)
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"RAG_ANSWER_MODEL": "offline"}))
        archive = self.enterContext(patch.object(collect, "local_collection"))

        def answer(key, case, model, collection, custom, index=None):
            barrier.wait(timeout=5)
            return {**case, "answer_model": model, "elapsed_seconds": 0.01}

        write_rows(folder / "answers.partial.jsonl", [{**cases[1], "answer_model": "offline", "rerank_model": collect.RERANK_MODEL}])
        with patch.object(collect, "collect_answer", side_effect=answer) as ask:
            collect.collect_cases(cases, folder, checkpoint=True, custom=True, concurrency=2)
            collect.collect_cases(cases, folder, checkpoint=True, custom=True, concurrency=2)
        self.assertEqual({c.args[0] for c in ask.call_args_list}, {"a", "c"})
        self.assertEqual(ask.call_count, 2)
        archive.assert_called_once()
        self.assertEqual([r["id"] for r in read_rows(folder / "answers.jsonl")], ["a", "b", "c"])
        self.assertFalse((folder / "answers.partial.jsonl").exists())

    def test_collection_waits_for_its_pace_before_each_question(self):
        cases = [{"id": key, "question": key, "expected_answer": key} for key in ("a", "b")]
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"RAG_ANSWER_MODEL": "offline"}))
        self.enterContext(patch.object(collect, "local_collection"))
        answer = lambda key, case, *_, **__: {**case, "answer_model": "offline", "elapsed_seconds": 0.01}  # noqa: E731
        with patch.object(collect, "collect_answer", side_effect=answer), patch.object(collect, "Pacer") as pacer:
            collect.collect_cases(cases, folder, checkpoint=False, custom=True, concurrency=2, pace=25)
        pacer.assert_called_once_with(25)
        self.assertEqual(pacer.return_value.wait.call_count, 2)

    def test_correctness_judge_reads_the_question(self):
        from deepeval.test_case import SingleTurnParams
        from evals.answer_quality.metrics import make_metrics

        with patch.dict("os.environ", {"OPENAI_API_KEY": "offline"}):
            metric = make_metrics("gpt-6-luna")["correctness"]
        self.assertEqual(metric.evaluation_params[0], SingleTurnParams.INPUT)
        self.assertIn("optional", " ".join(metric.evaluation_steps))

    def test_the_judge_sees_the_claims_and_gap_without_the_source_list(self):
        from evals.answer_quality.metrics import test_case

        body = "Stocks rose. [P2.1-context]\nEvidence gap: March is missing."
        text = body + "\n\n[P2.1-context] Gas storage · 2026-11-18 · snapshot 2 · paragraphs 1–3\nhttps://example.com/gas"
        cited = {"claims": [{"statement": "Stocks rose.", "citations": [{"ref": "P2.1-context", "quote": "rose"}]}],
                 "gap": "March is missing.", "sources": {}}
        row = {"id": 1, "question": "Gas?", "context": [], "actual_answer": text}
        self.assertEqual(test_case({**row, "cited": cited}).actual_output, body)
        self.assertEqual(test_case(row).actual_output, body)  # a row saved before the cited answer
        refusal = "I couldn’t verify an answer from the passages retrieved for this question."
        self.assertEqual(test_case({**row, "actual_answer": refusal, "cited": None}).actual_output, refusal)

    def test_scoring_reuses_batches_only_for_matching_answers_and_judge(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        args = SimpleNamespace(run_dir=folder, checkpoint=True, concurrency=1, metric=None, case=None)
        rows = [{"id": i, "actual_answer": str(i)} for i in range(3)]
        graded = {"judge": "luna", "judge_rubric": CORRECTNESS_RUBRIC}
        first = [{**r, **graded, "correctness": 1.0} for r in rows[:2]]
        last = {**rows[2], **graded, "correctness": 0.0}
        with patch.object(score, "grade_group", side_effect=[first, RuntimeError("interrupted")]):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                score.score_rows(rows, {"correctness": None}, "luna", args)
        self.assertFalse((folder / "scores.jsonl").exists())
        with patch.object(score, "grade_group", return_value=[last]) as resumed:
            score.score_rows(rows, {"correctness": None}, "luna", args)
            score.score_rows(rows, {"correctness": None}, "luna", args)
            resumed.assert_called_once()
            self.assertEqual(list(resumed.call_args.args[0]), rows[2:])
        self.assertEqual(read_rows(folder / "scores.jsonl"), [*first, last])
        with self.assertRaisesRegex(ValueError, "judge"):
            score.score_rows(rows, {"correctness": None}, "another-judge", args)
        # Scores from an earlier correctness rubric are never mixed with new ones.
        write_rows(folder / "scores.jsonl", [{**r, "judge_rubric": "correctness-v1"} for r in [*first, last]])
        with self.assertRaisesRegex(ValueError, "rubric"):
            score.score_rows(rows, {"correctness": None}, "luna", args)
        rows[0]["actual_answer"] = "different"
        with self.assertRaisesRegex(ValueError, "answers"):
            score.score_rows(rows, {"correctness": None}, "luna", args)

    def test_runner_resumes_legacy_all_folder_and_forwards_concurrency(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        folder = root / "all-example"
        folder.mkdir()
        write_rows(folder / "answers.partial.jsonl", [{"id": "first"}])
        with patch("sys.argv", ["eval", "--resume", str(folder), "--concurrency", "3"]), \
                patch.object(pipeline.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            pipeline.main()
        commands = [c.args[0] for c in run.call_args_list]
        self.assertEqual([c[2].split(".")[-1] for c in commands], ["collect", "score", "summary", "report"])
        self.assertEqual(commands[0][commands[0].index("--split")+1], "all")
        for cmd in commands[:2]:
            self.assertIn("--checkpoint", cmd)
            self.assertEqual(cmd[cmd.index("--concurrency")+1], "3")

    def test_runner_passes_the_pinned_date_to_collection_only(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(pipeline, "RUN_DIR", root))
        run = self.enterContext(patch.object(pipeline.subprocess, "run", return_value=SimpleNamespace(returncode=0)))
        with patch("sys.argv", ["eval", "--split", "development", "--as-of", "2026-03-09"]):
            pipeline.main()
        collect_step, *others = [c.args[0] for c in run.call_args_list]
        self.assertEqual(collect_step[collect_step.index("--as-of") + 1], "2026-03-09")
        self.assertTrue(all("--as-of" not in cmd for cmd in others))

    def test_report_accepts_legacy_scores_and_escapes_evidence(self):
        row = dict(id="one", question="Compare the releases", expected_answer="lower",
                   actual_answer="higher", outcome="cited_answer", judge="local", reasons={},
                   context=["<b>sample</b>"], **dict.fromkeys(METRICS, 1.0))
        row["correctness"] = 0.5
        html = render([row])
        self.assertIn("3/4 passed", html)
        self.assertIn("0 of 1 passed", html)
        self.assertIn("unrecorded", html)
        self.assertIn("&lt;b&gt;sample&lt;/b&gt;", html)
        self.assertNotIn("<b>sample</b>", html)
