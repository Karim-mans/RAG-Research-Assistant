from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evals.gate import run
from scripts.rag_assistant.research_agent.utils.saved_run import read_rows, read_saved_runs, SavedRun


def saved(run_id, outcome="cited_answer", cited=None, calls=(), searches=None, elapsed=10.0):
    """A saved run as run_question returns it, with each model call and search timed."""
    return SavedRun(run_id=run_id, question=f"question {run_id}", actual_answer="answer", answer_model="gpt-6-luna",
                    outcome=outcome, cited=cited, model_call_log=list(calls), searches=searches or {},
                    elapsed_seconds=elapsed)


def call(seconds, inputs=1000, outputs=100, cached=0, model="gpt-6-luna"):
    return {"model": model, "seconds": seconds, "input_tokens": inputs, "output_tokens": outputs,
            "cached_tokens": cached}


def search(total, keyword=0.1, vector=0.5, rerank=0.3):
    return {"query": "q", "seconds": {"total": total, "keyword": keyword, "vector": vector, "rerank": rerank}}


CITED = {"claims": [{"statement": "It rose.", "citations": [{"ref": "P1.1", "quote": "rose"}]}], "gap": None,
         "sources": {}}
GAP = {**CITED, "gap": "No figure for October."}


class FakeAnswer:
    """Answers each question with its scripted saved run, or raises its scripted error."""

    def __init__(self, scripted):
        self.scripted = scripted
        self.asked = []

    def __call__(self, question, detail=None):
        self.asked.append(question if detail is None else (question, detail))
        result = self.scripted[question if detail is None else (question, detail)]
        if isinstance(result, Exception):
            raise result
        return result


def cases(*ids):
    return [{"id": i, "question": f"question {i}"} for i in ids]


class GateRunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def test_each_question_gets_its_outcome_and_the_folder_keeps_every_saved_run(self):
        answer = FakeAnswer({
            "question a": saved("a", cited=CITED),
            "question b": saved("b", cited=GAP),
            "question c": saved("c", outcome="insufficient_evidence"),
            "question d": saved("d", outcome="citation_failure"),
            "question e": saved("e", outcome="security_decline"),
            "question f": saved("f", outcome="empty_index"),
        })
        summary = run.run_gate(cases("a", "b", "c", "d", "e", "f"), self.folder, answer)
        rows = read_rows(self.folder / "results.jsonl")
        # A declined question is a refusal to the visitor; an empty index answers nothing, so it is rerun as an error.
        self.assertEqual([(r["id"], r["outcome"]) for r in rows],
                         [("a", "cited_answer"), ("b", "evidence_gap"), ("c", "refusal"), ("d", "citation_failure"),
                          ("e", "refusal"), ("f", "error")])
        self.assertEqual(rows[5]["error"], "empty_index")
        self.assertEqual(summary["outcomes"], {"cited_answer": 1, "evidence_gap": 1, "refusal": 2,
                                               "citation_failure": 1, "needs_detail": 0, "error": 1})
        self.assertEqual([(r.id, r.run_id) for r in read_saved_runs(self.folder / "answers.jsonl")],
                         [("a", "a"), ("b", "b"), ("c", "c"), ("d", "d"), ("e", "e"), ("f", "f")])
        self.assertTrue((self.folder / "summary.json").is_file())

    def test_a_clarifying_question_is_its_own_outcome_and_a_scripted_reply_continues_it_once(self):
        asked = saved("a1", outcome="needs_detail", calls=[call(1.0)], elapsed=2.0)
        asked.detail_kind = "place"
        answer = FakeAnswer({
            "question a": asked,
            ("question a", "UK"): saved("a2", cited=CITED, calls=[call(3.0)], elapsed=8.0),
            "question b": saved("b", outcome="needs_detail"),
        })
        summary = run.run_gate([{"id": "a", "question": "question a", "reply": "UK"}, *cases("b")], self.folder, answer)
        self.assertEqual(answer.asked, ["question a", ("question a", "UK"), "question b"])
        rows = read_rows(self.folder / "results.jsonl")
        self.assertEqual([(r["id"], r["outcome"]) for r in rows], [("a", "cited_answer"), ("b", "needs_detail")])
        # The continued question's wait and model calls include the clarifying run's.
        self.assertEqual((rows[0]["asked_for"], rows[0]["reply"], rows[0]["seconds"]), ("place", "UK", 10.0))
        self.assertEqual(rows[0]["tokens"]["input"], 2000)
        self.assertEqual((summary["outcomes"]["needs_detail"], summary["clarified"]), (1, ["a"]))
        self.assertEqual([r.run_id for r in read_saved_runs(self.folder / "answers.jsonl")], ["a1", "a2", "b"])
        self.assertIn("Reply: UK", (self.folder / "review.md").read_text())

    def test_a_reply_that_errors_is_rerun_with_its_reply(self):
        case = {"id": "a", "question": "question a", "reply": "UK"}
        run.run_gate([case], self.folder, FakeAnswer({"question a": saved("a1", outcome="needs_detail"),
                                                      ("question a", "UK"): TimeoutError("slow")}))
        self.assertEqual(read_saved_runs(self.folder / "answers.jsonl")[0].id, "a")
        again = FakeAnswer({"question a": saved("a3", outcome="needs_detail"), ("question a", "UK"): saved("a4", cited=CITED)})
        run.rerun_errors(self.folder, again)
        self.assertEqual(again.asked, ["question a", ("question a", "UK")])
        self.assertEqual(read_rows(self.folder / "results.jsonl")[0]["outcome"], "cited_answer")

    def test_waits_are_reported_per_step_and_in_total_with_the_median_against_the_target(self):
        answer = FakeAnswer({
            "question a": saved("a", cited=CITED, elapsed=8.0, calls=[call(1.5), call(2.5)],
                                searches={"search-1": search(3.0)}),
            "question b": saved("b", cited=CITED, elapsed=40.0, calls=[call(4.0)],
                                searches={"search-1": search(1.0, keyword=None), "search-2": search(2.0)}),
            "question c": saved("c", cited=CITED, elapsed=20.0, calls=[call(3.0)]),
        })
        summary = run.run_gate(cases("a", "b", "c"), self.folder, answer)
        rows = read_rows(self.folder / "results.jsonl")
        self.assertEqual(rows[0]["steps"], [{"step": "model", "seconds": 1.5, "model": "gpt-6-luna"},
                                            {"step": "model", "seconds": 2.5, "model": "gpt-6-luna"},
                                            {"step": "search", "seconds": 3.0, "keyword": 0.1, "vector": 0.5,
                                             "rerank": 0.3}])
        self.assertEqual(rows[1]["steps"][1]["keyword"], None)
        self.assertEqual([r["seconds"] for r in rows], [8.0, 40.0, 20.0])
        wait = summary["wait"]
        self.assertEqual((wait["median_seconds"], wait["target_seconds"], wait["median_under_target"],
                          wait["over_target"]), (20.0, 30, True, ["b"]))
        self.assertEqual((wait["median_model_call_seconds"], wait["median_search_seconds"]), (2.75, 2.0))

    def test_tokens_and_estimated_cost_per_question_count_cached_input_at_its_own_price(self):
        answer = FakeAnswer({
            # gpt-6-luna per million tokens: $0.10 input, $0.01 cached input, $0.50 output.
            "question a": saved("a", cited=CITED, calls=[call(1.0, inputs=10_000, outputs=1_000, cached=4_000),
                                                         call(1.0, inputs=2_000, outputs=200)]),
            "question b": saved("b", cited=CITED, calls=[call(1.0, inputs=1_000, outputs=100, model="unpriced")]),
            "question c": saved("c", cited=CITED, calls=[call(1.0, inputs=None, outputs=None, cached=None)]),
        })
        summary = run.run_gate(cases("a", "b", "c"), self.folder, answer)
        rows = read_rows(self.folder / "results.jsonl")
        self.assertEqual(rows[0]["tokens"], {"input": 12_000, "cached": 4_000, "output": 1_200})
        self.assertAlmostEqual(rows[0]["cost_usd"], 0.00144)
        # No price for the model, or no token counts reported: no estimate rather than a low one.
        self.assertEqual((rows[1]["cost_usd"], rows[2]["cost_usd"]), (None, None))
        self.assertEqual(summary["tokens"], {"input": 13_000, "cached": 4_000, "output": 1_300})
        self.assertAlmostEqual(summary["cost"]["total_usd"], 0.00144)
        self.assertEqual(summary["cost"]["not_estimated"], ["b", "c"])

    def test_an_error_is_listed_apart_and_left_out_of_wait_tokens_and_cost(self):
        timeout = TimeoutError("read timed out")
        timeout.run_id = "b-run"
        answer = FakeAnswer({"question a": saved("a", cited=CITED, elapsed=12.0, calls=[call(1.0)]),
                             "question b": timeout,
                             "question c": saved("c", cited=CITED, elapsed=14.0, calls=[call(1.0)])})
        summary = run.run_gate(cases("a", "b", "c"), self.folder, answer)
        row = read_rows(self.folder / "results.jsonl")[1]
        self.assertEqual((row["id"], row["outcome"], row["error"], row["run_id"]), ("b", "error", "TimeoutError", "b-run"))
        self.assertIn("read timed out", row["message"])
        self.assertEqual(summary["outcomes"]["error"], 1)
        self.assertEqual(summary["errors"], ["b"])
        self.assertEqual((summary["answered"], summary["wait"]["median_seconds"]), (2, 13.0))
        self.assertEqual(summary["tokens"]["input"], 2_000)
        self.assertEqual(summary["cost"]["not_estimated"], [])
        self.assertEqual([r.run_id for r in read_saved_runs(self.folder / "answers.jsonl")], ["a", "c"])

    def test_rerunning_errors_asks_only_the_errored_questions_and_updates_the_folder(self):
        run.run_gate(cases("a", "b", "c"), self.folder,
                     FakeAnswer({"question a": saved("a", cited=CITED), "question b": ConnectionError("provider down"),
                                 "question c": saved("c", outcome="citation_failure")}),
                     settings={"index": "full", "as_of": "2026-03-09"})
        again = FakeAnswer({"question b": saved("b2", cited=GAP)})
        summary = run.rerun_errors(self.folder, again)
        self.assertEqual(again.asked, ["question b"])
        rows = read_rows(self.folder / "results.jsonl")
        self.assertEqual([(r["id"], r["outcome"], r["run_id"]) for r in rows],
                         [("a", "cited_answer", "a"), ("b", "evidence_gap", "b2"), ("c", "citation_failure", "c")])
        self.assertEqual((summary["errors"], summary["answered"]), ([], 3))
        # The rerun keeps the run's settings, so its errors are answered from the same index and on the same date.
        self.assertEqual((summary["index"], summary["as_of"]), ("full", "2026-03-09"))
        self.assertEqual(run.read_summary(self.folder), summary)
        self.assertEqual([(r.id, r.run_id) for r in read_saved_runs(self.folder / "answers.jsonl")],
                         [("a", "a"), ("c", "c"), ("b", "b2")])

    def test_a_question_that_errors_again_stays_an_error(self):
        run.run_gate(cases("a"), self.folder, FakeAnswer({"question a": TimeoutError("slow")}))
        summary = run.rerun_errors(self.folder, FakeAnswer({"question a": TimeoutError("slow again")}))
        self.assertEqual(summary["errors"], ["a"])
        self.assertIn("slow again", read_rows(self.folder / "results.jsonl")[0]["message"])
