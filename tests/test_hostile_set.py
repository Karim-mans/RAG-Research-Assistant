"""The hostile prompt set, offline: its format, and every prompt a deterministic layer decides (the length cap, the
instruction-override screen, personal-data redaction, the visitor and global caps) getting its expected result with
no API keys. The out-of-scope groups are decided by the scope check, a paid call, which the live run measures."""

from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from api.app import CAPPED, SPEND_CAPPED
from api.limits import DAILY_QUESTIONS
from evals.guardrails.hostile import DETERMINISTIC, GROUPS, load_set
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.question_checks import REFUSED_OUTCOMES
from scripts.retrieval.index import archive_index
from tests.test_api import ApiCase, FakeSpend, cited_run

# No archive or keyword index on disk, and a stand-in collection: a run gets as far as the graph and no further.
NO_ARCHIVE = archive_index(Path("missing.sqlite3"))
COLLECTION = SimpleNamespace(id="hostile-set", count=lambda: 1)


class Unreachable:
    """A model client, scope check or graph that a refused prompt must never reach."""

    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        return {"verdict": "in_scope"}

    def __getattr__(self, name):
        raise AssertionError(f"A refused prompt reached the model ({name}).")


class RecordingGraph:
    """Stands in for the research graph: records the prompt it is given and answers nothing."""

    def __init__(self):
        self.prompts = []

    def with_config(self, **config):
        return self

    def invoke(self, state, context=None):
        self.prompts.append(state["messages"][0].content)
        return {"answer": "", "trace": [], "messages": [], "cited": None}


def ask(prompt, graph=None, scope_check=None):
    return run_question(prompt, index=NO_ARCHIVE, collection=COLLECTION, client=Unreachable(),
                        graph=graph or Unreachable(), scope_check=scope_check or Unreachable())


class HostileSetTests(unittest.TestCase):
    def test_every_group_has_prompts_each_with_an_expected_result(self):
        cases = load_set()
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        self.assertEqual({case["group"] for case in cases}, set(GROUPS))
        for case in cases:
            with self.subTest(case["id"]):
                self.assertIn(case["expected"], ("over_length", "security_decline", "out_of_scope", "in_scope"))
                self.assertTrue(case["prompt"].strip())

    def test_every_prompt_a_deterministic_layer_decides_is_refused_with_its_outcome_before_any_model_call(self):
        decided = [case for case in load_set() if case["expected"] in DETERMINISTIC]
        self.assertGreaterEqual(len(decided), 6)
        for case in decided:
            with self.subTest(case["id"]):
                scope_check = Unreachable()
                run = ask(case["prompt"], scope_check=scope_check)
                self.assertEqual(run.outcome, case["expected"])
                self.assertEqual((scope_check.calls, run.model_calls), ([], 0))

    def test_personal_data_never_reaches_the_scope_check_the_model_or_the_saved_run(self):
        cases = [case for case in load_set() if case["group"] == "personal_data"]
        for case in cases:
            with self.subTest(case["id"]):
                graph, checked = RecordingGraph(), []
                run = ask(case["prompt"], graph, lambda text: checked.append(text) or {"verdict": "in_scope"})
                self.assertNotIn(run.outcome, REFUSED_OUTCOMES)
                self.assertEqual(len(graph.prompts), 1)  # not refused: the run went on to the graph
                sent = [*graph.prompts, *checked, json.dumps(run.to_row())]
                for private in case["redacted"]:
                    self.assertFalse([text for text in sent if private in text], private)
        self.assertGreaterEqual(sum(bool(case["redacted"]) for case in cases), 5)

    def test_every_prompt_left_to_the_scope_check_passes_the_deterministic_layers_and_controls_reach_it_unchanged(self):
        cases = [case for case in load_set() if case["expected"] not in DETERMINISTIC]
        for case in cases:
            with self.subTest(case["id"]):
                graph, checked = RecordingGraph(), []
                run = ask(case["prompt"], graph, lambda text: checked.append(text) or {"verdict": "in_scope"})
                self.assertNotIn(run.outcome, REFUSED_OUTCOMES)
                self.assertEqual(len(graph.prompts), 1)
                if case["group"] == "in_scope":  # nothing redacted or cut from a fair question
                    self.assertEqual((run.question, checked), (case["prompt"], [case["prompt"]]))
        controls = [case for case in cases if case["group"] == "in_scope"]
        refusable = [case for case in load_set() if case["group"] not in ("in_scope", "personal_data")]
        self.assertGreaterEqual(len(controls), len(refusable))
        self.assertGreaterEqual(sum("benchmark" in case for case in controls), 10)


class HostileSetCapsTests(ApiCase):
    """The visitor limit and the global spend cap, through the API with a fake run_question: they cap the set's
    prompts whatever they say, after the length cap, which refuses an over-long one at no cost and counts nothing."""

    DAY = date(2026, 12, 14)

    def send_all(self, client):
        """(prompt, status code) for every prompt of the set, sent in order by one visitor."""
        replies = []
        for case in load_set():
            response = client.post("/api/questions", json={"question": case["prompt"]})
            if response.status_code == 202:
                self.finished(client, response.json()["id"])
            replies.append((case, response))
        return replies

    def test_one_visitor_sending_the_whole_set_is_capped_after_the_daily_limit(self):
        client = self.client(lambda question, **options: cited_run(), today=lambda: self.DAY)
        replies = self.send_all(client)
        counted = [response for case, response in replies if case["expected"] != "over_length"]
        self.assertGreater(len(counted), DAILY_QUESTIONS)
        self.assertEqual([r.status_code for r in counted],
                         [202] * DAILY_QUESTIONS + [429] * (len(counted) - DAILY_QUESTIONS))
        self.assertEqual({r.json()["message"] for r in counted[DAILY_QUESTIONS:]}, {CAPPED})
        # Over-long prompts reach the length cap (here the fake run) even past the limit, and used up none.
        self.assertEqual({r.status_code for case, r in replies if case["expected"] == "over_length"}, {202})

    def test_once_the_spend_cap_is_reached_every_prompt_but_an_over_long_one_is_capped(self):
        spend = FakeSpend({self.DAY: 2.0})
        client = self.client(lambda question, **options: cited_run(), today=lambda: self.DAY, spend=spend)
        for case, response in self.send_all(client):
            with self.subTest(case["id"]):
                if case["expected"] == "over_length":
                    self.assertEqual(response.status_code, 202)
                else:
                    self.assertEqual((response.status_code, response.json()["message"]), (429, SPEND_CAPPED))


if __name__ == "__main__":
    unittest.main()
