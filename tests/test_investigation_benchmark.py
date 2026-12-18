import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import unittest.mock

from langchain_core.messages import AIMessage, ToolMessage

from evals.assistant.investigations import run_case, score_case, summarize
from evals.assistant.leakage import Catalog, Recorder, leaks, unrecorded
from scripts.forecasts import build_forecast_values
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun, write_saved_runs
import tests.test_forecast_changes as changes_fixtures

CUTOFF = "2026-03-10"
# Snapshot 2209 is the March outlook (on the cutoff), 2205 the May outlook (after it), 300 an undated page.
CATALOG = Catalog(published={2209: "2026-03-10", 2205: "2026-05-12", 2211: "2026-02-10", 300: None},
                  editions={"2026-02": "2026-02-10", "2026-03": "2026-03-10", "2026-05": "2026-05-12"})


def shown(ref, text="Brent rose."):
    return f"[{ref}] {json.dumps({'text': text})}"


def run(run_id, refs=(), cutoff=CUTOFF, **fields):
    return SavedRun(**{"run_id": run_id, "question": "Why?", "actual_answer": "",
                       "context": [shown(ref) for ref in refs], "cutoff": cutoff, **fields})


class LeakageTest(unittest.TestCase):
    def test_a_run_shown_only_passages_up_to_the_cutoff_has_no_leaks(self):
        self.assertEqual(leaks(CUTOFF, {"a": run("a", ["P2209.page-3.2", "P2211.page-15.3"])}, {}, CATALOG), [])

    def test_a_passage_published_after_the_cutoff_is_a_leak(self):
        found = leaks(CUTOFF, {"a": run("a", ["P2209.page-3.2", "P2205.page-6.1-context"])}, {}, CATALOG)
        self.assertEqual(found, [{"run_id": "a", "path": "research", "item": "P2205.page-6.1-context",
                                  "published_on": "2026-05-12"}])

    def test_an_undated_passage_is_a_leak(self):
        self.assertEqual([leak["item"] for leak in leaks(CUTOFF, {"a": run("a", ["P300.1"])}, {}, CATALOG)], ["P300.1"])

    def test_a_handed_in_figure_from_an_edition_released_after_the_cutoff_is_a_leak(self):
        # The saved figure claims the March release date; the archive says the May edition came out in May.
        figures = [{"edition": "2026-02", "released_on": "2026-02-10"},
                   {"edition": "2026-05", "released_on": "2026-03-10"}]
        found = leaks(CUTOFF, {"a": run("a", ["figure-1", "figure-2"], figures=figures)}, {}, CATALOG)
        self.assertEqual(found, [{"run_id": "a", "path": "figures", "item": "2026-05",
                                  "published_on": "2026-05-12"}])

    def test_a_run_searched_without_the_cases_cutoff_is_a_leak(self):
        found = leaks(CUTOFF, {"a": run("a", cutoff=None), "b": run("b", cutoff="2026-05-12"),
                               "c": run("c", cutoff="2026-02-10")}, {}, CATALOG)
        self.assertEqual(found, [{"run_id": "a", "path": "cutoff", "item": None, "published_on": None},
                                 {"run_id": "b", "path": "cutoff", "item": "2026-05-12", "published_on": None}])

    def test_the_investigators_lookups_are_checked(self):
        lookups = {"a": [{"tool": "search_archive", "refs": ["P2211.page-15.3", "P2205.page-6.1"]}]}
        self.assertEqual(leaks(CUTOFF, {"a": run("a")}, lookups, CATALOG),
                         [{"run_id": "a", "path": "investigator", "item": "P2205.page-6.1",
                           "published_on": "2026-05-12"}])

    def test_passages_sent_to_the_reranker_are_checked_even_when_none_was_shown(self):
        searches = {"s1": {"candidate_refs": ["P2209.page-3.2", "P2205.page-6.1"]}, "s2": {"note": "no search ran"}}
        self.assertEqual(leaks(CUTOFF, {"a": run("a", searches=searches)}, {}, CATALOG),
                         [{"run_id": "a", "path": "reranker", "item": "P2205.page-6.1",
                           "published_on": "2026-05-12"}])

    def test_what_was_not_recorded_is_listed_apart_from_leaks(self):
        # A retry that raised left no saved run, and one investigation was not recorded.
        runs, lookups = {"a": run("a"), "b": None}, {"a": None}
        self.assertEqual(leaks(CUTOFF, runs, lookups, CATALOG), [])
        self.assertEqual(unrecorded(runs, lookups), ["run b", "investigation of a"])


class FakeInvestigator:
    """Streams its state after every step, as the compiled agent does; with `error` it fails after its first lookup."""

    def __init__(self, *results, error=None):
        self.results, self.error = results, error

    def stream(self, state, config=None, stream_mode=None):
        messages = [*state["messages"], AIMessage("Looking.")]
        for n, (tool, result) in enumerate(self.results):
            messages = [*messages, ToolMessage(json.dumps(result), name=tool, tool_call_id=f"t{n}")]
            yield {"messages": messages}
        if self.error:
            raise self.error
        yield {"messages": messages, "structured_response": "diagnosis"}


class RecorderTest(unittest.TestCase):
    FOUND = ("search_archive", {"documents": [{"ref": "P2205.page-6.1"}, {"ref": "P2211.1"}]})

    def investigate(self, agent):
        recorder = Recorder(agent)
        config = {"configurable": {"investigator_exports": {"run-a": "answers.jsonl"}}}
        try:
            return recorder, recorder.invoke({"messages": [("user", "Investigate run-a.")]}, config=config)
        except TimeoutError:
            return recorder, None

    def test_it_keeps_the_refs_each_tool_returned_by_investigated_run(self):
        recorder, state = self.investigate(FakeInvestigator(self.FOUND))
        self.assertEqual(state["structured_response"], "diagnosis")
        self.assertEqual(recorder.lookups(["run-a", "run-b"]),
                         {"run-a": [{"tool": "search_archive", "refs": ["P2205.page-6.1", "P2211.1"]}],
                          "run-b": None})

    def test_an_investigation_that_fails_keeps_what_it_had_already_read(self):
        recorder, state = self.investigate(FakeInvestigator(self.FOUND, error=TimeoutError()))
        self.assertIsNone(state)
        self.assertEqual(recorder.lookups(["run-a"])["run-a"][0]["refs"], ["P2205.page-6.1", "P2211.1"])

    def test_refs_the_models_wrote_themselves_are_not_taken_as_shown(self):
        # The run's trace repeats its tool arguments, and the diagnosis is a tool result too.
        trace = ("get_run_trace", {"tool_calls": [{"args": {"ref": "P9999.1"}}]})
        diagnosis = ("Diagnosis", {"summary": "P2205.page-6.1 could not be opened."})
        recorder, _ = self.investigate(FakeInvestigator(trace, self.FOUND, diagnosis))
        self.assertEqual([r["tool"] for r in recorder.lookups(["run-a"])["run-a"]], ["search_archive"])

    def test_a_refused_lookup_showed_nothing(self):
        # The reply repeats the ref the investigator asked for, without the document.
        refused = ("inspect_chunk", {"source_location": "P2205.page-6.1", "status": "after_cutoff"})
        recorder, _ = self.investigate(FakeInvestigator(refused))
        self.assertEqual(recorder.lookups(["run-a"])["run-a"], [{"tool": "inspect_chunk", "refs": []}])


MARCH = "file:eia_steo:https://www.eia.gov/outlooks/steo/archives/mar26.pdf:0219:2209:f49b:page-3.2"
FEBRUARY = "file:eia_steo:https://www.eia.gov/outlooks/steo/archives/feb26.pdf:3044:2211:b99e:page-15.3"
EXPLAINED = {"id": "brent", "kind": "revision", "expected": "explained", "cutoff": CUTOFF,
             "explanation": "EIA raised Brent because shipments through Hormuz fell.",
             "evidence": [{"fact": "Shipments fell.", "passage_id": MARCH, "quote": "shipments fell"}],
             "misleading": [{"passage_id": FEBRUARY, "why": "Explains another month."}]}
GAP = {**EXPLAINED, "id": "unexplained", "expected": "evidence_gap", "evidence": [],
       "explanation": "No report by the cutoff says why."}


def answered(run_id, cites, gap=None, refs=("P2209.page-3.2", "P2211.page-15.3"), **fields):
    cited = {"claims": [{"statement": "Brent rose.", "citations": [{"ref": ref, "quote": "q"} for ref in cites]}],
             "gap": gap, "sources": {}}
    return run(run_id, refs, cited=cited, outcome="cited_answer", actual_answer="Brent rose.", **fields)


def refused(run_id):
    return run(run_id, ["P2211.page-15.3"], outcome="insufficient_evidence", actual_answer="The archive does not say.")


class FakeJudge:
    def __init__(self, score):
        self.score_given = score

    def measure(self, case):
        self.score, self.reason = self.score_given, f"graded {case.actual_output!r}"


def judge(score):
    return lambda: FakeJudge(score)


class ScoreCaseTest(unittest.TestCase):
    def test_an_answer_citing_the_reference_evidence_within_the_cutoff_passes(self):
        row = score_case(EXPLAINED, {"run_id": "a", "review": {"metrics": {}}}, {"a": answered("a", ["P2209.page-3.2"])},
                         {}, CATALOG, judge(0.9))
        self.assertEqual({k: row[k] for k in ("passed", "correctness", "evidence_cited", "evidence_seen",
                                              "misleading_cited", "says_unexplained", "leaks", "investigated")},
                         {"passed": True, "correctness": 0.9, "evidence_cited": 1.0, "evidence_seen": 1.0,
                          "misleading_cited": [], "says_unexplained": False, "leaks": [], "investigated": False})

    def test_an_unexplained_change_passes_only_when_the_answer_says_so(self):
        refusal = score_case(GAP, {"run_id": "a", "review": {}}, {"a": refused("a")}, {}, CATALOG, judge(0.0))
        invented = score_case(GAP, {"run_id": "b", "review": {}}, {"b": answered("b", ["P2211.page-15.3"])}, {},
                              CATALOG, judge(0.8))
        stated = score_case(GAP, {"run_id": "c", "review": {}},
                            {"c": answered("c", ["P2209.page-3.2"], gap="No report says why.")}, {}, CATALOG, judge(0.8))
        self.assertEqual([(r["passed"], r["says_unexplained"], r["evidence_cited"]) for r in (refusal, invented, stated)],
                         [(True, True, None), (False, False, None), (True, True, None)])
        self.assertEqual(invented["misleading_cited"], ["P2211.page-15.3"])

    def test_a_correct_answer_that_leaked_fails(self):
        row = score_case(EXPLAINED, {"run_id": "a", "review": {}},
                         {"a": answered("a", ["P2209.page-3.2"], refs=("P2209.page-3.2", "P2205.page-6.1"))},
                         {}, CATALOG, judge(1.0))
        self.assertEqual((row["passed"], [leak["item"] for leak in row["leaks"]]), (False, ["P2205.page-6.1"]))

    def test_a_retry_is_scored_and_every_attempt_and_the_investigation_are_checked(self):
        # Review flagged the first answer; the retry was discarded, so the first answer is the final one, but the
        # retry's model still read what it was shown.
        result = {"run_id": "a", "review": {}, "kept_first": {"retry_run_id": "b"},
                  "first_attempt": {"run_id": "a", "review": {"investigation": {"diagnosis": {}}}}}
        runs = {"a": answered("a", ["P2209.page-3.2"]), "b": run("b", ["P2205.page-6.1"])}
        lookups = {"a": [{"tool": "browse_catalog", "refs": ["P2211.1"]}]}
        row = score_case(EXPLAINED, result, runs, lookups, CATALOG, judge(0.9))
        self.assertEqual({k: row[k] for k in ("first_run_id", "final_run_id", "investigated", "retried", "passed")},
                         {"first_run_id": "a", "final_run_id": "a", "investigated": True, "retried": True,
                          "passed": False})
        self.assertEqual([(leak["run_id"], leak["item"]) for leak in row["leaks"]], [("b", "P2205.page-6.1")])

    def test_a_failed_investigation_and_a_failed_retry_are_not_taken_as_clean(self):
        # An investigation that raised leaves no diagnosis, only its error; what it read is still checked.
        failed = {"run_id": "a", "review": {"no_answer": True, "investigation_error": "TimeoutError"}}
        lookups = {"a": [{"tool": "search_archive", "refs": ["P2205.page-6.1"]}]}
        row = score_case(EXPLAINED, failed, {"a": answered("a", ["P2209.page-3.2"])}, lookups, CATALOG, judge(0.9))
        self.assertEqual((row["investigated"], row["passed"], len(row["leaks"])), (True, False, 1))
        # A retry that raised was never saved, so nobody can say what its model read.
        result = {"run_id": "a", "review": {}, "kept_first": {"retry_run_id": None, "retry_error": "TimeoutError"},
                  "first_attempt": {"run_id": "a", "review": {"investigation": {"diagnosis": {}}}}}
        row = score_case(EXPLAINED, result, {"a": answered("a", ["P2209.page-3.2"]), "failed retry": None}, {"a": []},
                         CATALOG, judge(0.9))
        self.assertEqual((row["passed"], row["leaks"], row["unrecorded"]), (False, [], ["run failed retry"]))

    def test_a_case_whose_grading_fails_keeps_its_leakage_check(self):
        def broken():
            raise TimeoutError("judge")
        row = score_case(EXPLAINED, {"run_id": "a", "review": {}},
                         {"a": answered("a", ["P2209.page-3.2"], refs=("P2205.page-6.1",))}, {}, CATALOG, broken)
        self.assertEqual((row["error"], [leak["item"] for leak in row["leaks"]]), ("TimeoutError", ["P2205.page-6.1"]))
        self.assertEqual((summarize([row])["errors"], summarize([row])["cases_with_leaks"]), (1, 1))


GAS = {**EXPLAINED, "id": "gas", "series_id": "NGHHUUS", "target_period": "2026-04", "from_edition": "2026-03",
       "to_edition": "2026-04", "from_value": 4.5, "to_value": 5.0, "cutoff": "2026-04-07", "evidence": []}


class FakeWorkflow:
    """The assistant graph: records the request and the day it was told is today, and saves a cited answer that
    keeps to the request's cutoff."""

    def __init__(self, live):
        self.live, self.requests = live, []

    def invoke(self, request):
        self.requests.append({**request, "as_of": os.environ.get("RAG_AS_OF")})
        saved = answered("r1", ["figure-2"], refs=("figure-1", "figure-2"), cutoff=request["cutoff"],
                         figures=[vars(f) for f in request["figures"]])
        write_saved_runs(self.live / "r1" / "answers.jsonl", [saved])
        return {"run_id": "r1", "review": {}}


class NoLookups:
    def lookups(self, investigated):
        return {run_id: [] for run_id in investigated}


class RunCaseTest(unittest.TestCase):
    # A test archive holding two outlook editions, saved as tests/test_forecast_changes.py saves them.
    save = changes_fixtures.ForecastChangesTests.save
    edition = changes_fixtures.ForecastChangesTests.edition

    def setUp(self):
        changes_fixtures.ForecastChangesTests.setUp(self)
        self.edition("2026-03", "2026-03-10", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
        self.edition("2026-04", "2026-04-07", "2026-02", NGHHUUS=[3.25, 3.0, 4.0, 5.0])
        build_forecast_values(self.db)
        self.live = Path(self.enterContext(TemporaryDirectory()))
        self.catalog = Catalog(published={}, editions={"2026-03": "2026-03-10", "2026-04": "2026-04-07"})
        self.enterContext(unittest.mock.patch.dict(os.environ))

    def run_case(self, case, workflow):
        return run_case(case, self.db, workflow, NoLookups(), self.live, self.catalog, judge(0.9))

    def test_a_case_runs_as_the_api_runs_an_investigation(self):
        workflow = FakeWorkflow(self.live)
        row = self.run_case(GAS, workflow)
        request = workflow.requests[0]
        self.assertTrue(request["question"].startswith("Why did EIA revise its forecast of"))
        self.assertEqual((request["cutoff"], request["as_of"], [f.value for f in request["figures"]]),
                         ("2026-04-07", "2026-04-07", [4.5, 5.0]))
        self.assertEqual((row["passed"], row["leaks"]), (True, []))

    def test_a_case_whose_cutoff_the_archive_does_not_give_is_not_run(self):
        workflow = FakeWorkflow(self.live)
        row = self.run_case({**GAS, "cutoff": "2026-04-08"}, workflow)
        self.assertEqual((workflow.requests, row["error"]), ([], "CaseMismatch"))


if __name__ == "__main__":
    unittest.main()
