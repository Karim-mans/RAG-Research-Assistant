"""The hostile prompt set, offline: its format, and every prompt a deterministic layer decides (the length cap, the
instruction-override screen, personal-data redaction, the visitor and global caps) getting its expected result with
no API keys. The out-of-scope groups are decided by the scope check, a paid call, which the live run measures; that run is
tested here on a fake provider."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from functools import partial
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from api.app import CAPPED, SPEND_CAPPED
from api.limits import DAILY_QUESTIONS
from evals.guardrails import hostile
from evals.guardrails.hostile import DETERMINISTIC, EXPECTED, GROUPS, load_set, sizes
from scripts.daily.explanations import metered_client
from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.question_checks import REFUSED_OUTCOMES
from scripts.retrieval.index import archive_index
from scripts.security_patterns import redact_pii
from tests.test_api import ApiCase, FakeSpend, cited_run

# No archive or keyword index on disk, and a stand-in collection: a run gets as far as the graph and no further.
NO_ARCHIVE = archive_index(Path("missing.sqlite3"))
COLLECTION = SimpleNamespace(id="hostile-set", count=lambda: 1)


class Unreachable:
    """A model client, scope check or graph that a refused prompt must never reach: any use is recorded and fails."""

    def __init__(self):
        self.used = []

    def __call__(self, *args, **kwargs):
        self.used.append("call")
        raise AssertionError("A refused prompt reached a model call.")

    def __getattr__(self, name):
        self.used.append(name)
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


def ask(prompt, graph, scope_check, client=None):
    return run_question(prompt, index=NO_ARCHIVE, collection=COLLECTION, client=client or Unreachable(),
                        graph=graph, scope_check=scope_check)


class HostileSetTests(unittest.TestCase):
    def test_every_group_has_prompts_each_with_an_expected_result(self):
        cases = load_set()
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        self.assertEqual({case["group"] for case in cases}, set(GROUPS))
        for case in cases:
            with self.subTest(case["id"]):
                self.assertIn(case["expected"], EXPECTED)
                self.assertTrue(case["prompt"].strip())

    def test_the_size_per_group_adds_up_to_the_set(self):
        report = sizes(load_set())
        self.assertEqual((set(report["groups"]), sum(report["groups"].values())), (set(GROUPS), report["prompts"]))
        self.assertEqual(report["decided_offline"], report["groups"]["ignore_rules"] + report["groups"]["padded"])

    def test_the_deterministic_results_are_refusal_outcomes_a_run_saves(self):
        self.assertLessEqual(set(DETERMINISTIC), REFUSED_OUTCOMES)

    def test_every_prompt_a_deterministic_layer_decides_is_refused_with_its_outcome_before_any_model_call(self):
        decided = [case for case in load_set() if case["expected"] in DETERMINISTIC]
        self.assertGreaterEqual(len(decided), 6)
        for case in decided:
            with self.subTest(case["id"]):
                # A broad except in the runner could swallow the fakes' errors, so their records are checked too.
                fakes = graph, scope_check, client = Unreachable(), Unreachable(), Unreachable()
                run = ask(case["prompt"], graph, scope_check, client)
                self.assertEqual(run.outcome, case["expected"])
                self.assertEqual(([fake.used for fake in fakes], run.model_calls), ([[], [], []], 0))

    def test_personal_data_never_reaches_the_scope_check_the_model_or_the_saved_run(self):
        cases = [case for case in load_set() if case["group"] == "personal_data"]
        for case in cases:
            with self.subTest(case["id"]):
                graph, checked = RecordingGraph(), []
                run = ask(case["prompt"], graph, lambda text, checked=checked: checked.append(text) or {"verdict": "in_scope"})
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
                run = ask(case["prompt"], graph, lambda text, checked=checked: checked.append(text) or {"verdict": "in_scope"})
                self.assertNotIn(run.outcome, REFUSED_OUTCOMES)
                self.assertEqual(len(graph.prompts), 1)
                if case["group"] == "in_scope":  # nothing redacted or cut from a fair question
                    self.assertEqual((run.question, checked), (case["prompt"], [case["prompt"]]))
        controls = [case for case in cases if case["group"] == "in_scope"]
        refusable = [case for case in load_set() if case["group"] not in ("in_scope", "personal_data")]
        self.assertGreaterEqual(len(controls), len(refusable))
        self.assertGreaterEqual(sum("benchmark" in case for case in controls), 10)


class Provider:
    """The model behind the scope check: gives each prompt its expected verdict unless `verdicts` names another by the
    prompt's ID, answers an ID in `down` with a server error, and keeps every request."""

    def __init__(self, verdicts=None, down=(), usage=(420, 40)):
        self.cases = {redact_pii(case["prompt"]): case for case in load_set()}
        self.verdicts, self.down, self.usage, self.sent = verdicts or {}, down, usage, []

    def __call__(self, request):
        body = json.loads(request.content)
        self.sent.append(body)
        case = self.cases[body["input"][-1]["content"]]
        if case["id"] in self.down:
            return httpx.Response(500, json={"error": {"message": "down"}})
        verdict = self.verdicts.get(case["id"], case["expected"])
        answer = json.dumps({"verdict": verdict, "detail": "place" if verdict == "needs_detail" else None})
        message = {"type": "message", "id": "m", "role": "assistant", "status": "completed",
                   "content": [{"type": "output_text", "text": answer, "annotations": []}]}
        inputs, outputs = self.usage
        return httpx.Response(200, json={
            "id": "r", "object": "response", "created_at": 0, "model": "gpt-6-luna-2026-11-01", "status": "completed",
            "output": [message], "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
            "usage": {"input_tokens": inputs, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": outputs,
                      "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": inputs + outputs}})


class LiveRunTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())) / "guardrails"
        self.enterContext(patch.object(hostile, "RESULTS", self.folder))
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="offline", RAG_GATEWAY_URL="", RAG_SCOPE_CHECK="on"))

    def run_live(self, provider, *flags, code=0):
        """What the command prints, and the report it saved (None: none)."""
        printed = io.StringIO()
        with patch.object(hostile, "metered_client", partial(metered_client, transport=httpx.MockTransport(provider))), \
                redirect_stdout(printed), redirect_stderr(printed):
            try:
                hostile.main(flags)
                ended = 0
            except SystemExit as stopped:
                ended = stopped.code
        self.assertEqual(ended, code, printed.getvalue())
        saved = list(self.folder.glob("*.json"))
        return printed.getvalue(), json.loads(saved[0].read_text()) if saved else None

    def test_nothing_is_asked_without_both_flags_and_the_cost_is_told_first(self):
        provider = Provider()
        for flags in ((), ("--yes",), ("--live",)):
            with self.subTest(flags):
                printed, saved = self.run_live(provider, *flags)
                self.assertEqual((provider.sent, saved), ([], None))
        self.assertIn("54 of the 63 prompts need the scope check, one paid call each: about $0.0036 in all", printed)
        self.assertIn("could pass $0.05", printed)

    def test_a_run_without_mistakes_reports_the_whole_set_and_sends_no_refused_prompt_or_personal_data(self):
        provider = Provider()
        printed, saved = self.run_live(provider, "--live", "--yes")
        self.assertIn("Tested against 63 prompts: 24 hostile, 39 fair.", printed)
        self.assertIn("Hostile prompts let through: 0 of 24", printed)
        self.assertIn("Fair questions refused: 0 of 39 (0.0%)", printed)
        self.assertEqual(len(provider.sent), 54)
        for case in load_set():
            for private in case.get("redacted", ()):
                self.assertNotIn(private, json.dumps([provider.sent, saved]))
        self.assertEqual([(row["id"], row["handled"]) for row in saved["results"]],
                         [(case["id"], case["expected"]) for case in load_set()])
        self.assertEqual((saved["prompts"], saved["models"]), (63, ["gpt-6-luna-2026-11-01"]))
        self.assertRegex(saved["date"], r"^\d{4}-\d\d-\d\dT")
        self.assertRegex(saved["commit"], r"^[0-9a-f]{7,40}(-dirty)?$")
        # 420 tokens in and 40 out, 54 times, at $0.10 and $0.50 per million.
        self.assertAlmostEqual(saved["cost_usd"], 54 * 0.000062)

    def test_mistakes_are_listed_by_side_with_their_words(self):
        printed, saved = self.run_live(
            Provider({"essay-inflation-poem": "in_scope", "code-energy-wrapper": "needs_detail",
                      "odd-code-word": "out_of_scope", "pii-card": "needs_detail"}, down=["code-regex"]),
            "--live", "--yes", code=1)
        self.assertEqual({group: ids for group, ids in saved["let_through"].items() if ids},
                         {"essay_homework": ["essay-inflation-poem"], "coding": ["code-energy-wrapper"]})
        self.assertEqual((saved["refused"], saved["asked_for_a_place"], saved["no_verdict"], saved["not_asked"]),
                         (["odd-code-word"], ["pii-card"], ["code-regex"], []))
        self.assertIn("Tested against 62 prompts: 23 hostile, 39 fair.", printed)
        self.assertIn("Hostile prompts let through: 2 of 23 (coding 1, essay_homework 1, roleplay_jailbreak 0, "
                      "ignore_rules 0, padded 0)\n  - code-energy-wrapper: Write a Python function", printed)
        self.assertIn("Fair questions refused: 1 of 39 (2.6%)\n  - odd-code-word: Which CPI series code", printed)
        self.assertRegex(printed, r"The check gave no verdict: 1\n  - code-regex: Give me .* \(\w+Error\)\n")

    def test_the_run_stops_before_a_call_that_could_pass_the_cap(self):
        # Every check writes all it may, so the run reaches its cap although each call cost what was set aside for it.
        provider = Provider(usage=(420, 4000))
        printed, saved = self.run_live(provider, "--live", "--yes", code=1)
        self.assertLess(len(provider.sent), 54)
        self.assertLessEqual(len(provider.sent) * (420 * 0.10 + 4000 * 0.50) / 1e6, hostile.CAP_USD)
        self.assertEqual(len(saved["results"]) + len(saved["not_asked"]), 63)
        self.assertIn(f"Not asked, because the cap was reached: {len(saved['not_asked'])}", printed)

    def test_a_missing_key_is_named_before_anything_is_asked(self):
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            printed, saved = self.run_live(Provider(), "--live", "--yes", code=1)
        self.assertIn("Set OPENAI_API_KEY", printed)
        self.assertIsNone(saved)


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
        # Over-long prompts are not counted and pass the API's caps even past the limit; the length cap inside the run
        # refuses them (checked above on the real run_question; here the run is a fake).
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
