"""The clarifying question through the API, offline: a fake run_question returns a fixture needs_detail run, then
the run that answers with the visitor's reply."""

from dataclasses import replace
from datetime import date
import json
import os
import sqlite3
import threading
import unittest
from unittest.mock import patch

import httpx
from openai import APIConnectionError

from api.events import EventStore
from api.store import RunStore
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from scripts.rag_assistant.research_agent.utils.question_checks import CLARIFYING_QUESTIONS
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from api.app import PROVIDER_DOWN, SPEND_CAPPED
from api.limits import DAILY_QUESTIONS
from tests.test_api import ApiCase, FakeAssistant, FakeSpend, cited_run, read_events, retry_run

QUESTION = "Why are food prices still going up?"
PLACE_QUESTION = CLARIFYING_QUESTIONS["place"]


def clarifying_run():
    return SavedRun(run_id="run-clarify", question=QUESTION, outcome="needs_detail", actual_answer=PLACE_QUESTION,
                    detail_kind="place", cited=None, context=['[P1.1] {"text": "Food prices rose."}'])


def call(input_tokens, dollars):
    return {"model": "m", "seconds": 1.0, "input_tokens": input_tokens, "cached_tokens": 0, "output_tokens": 1,
            "cost_usd": dollars}


def replied_run(reply="UK"):
    return replace(cited_run(), run_id="run-replied", question=QUESTION, detail_reply=reply)


class Assistant(FakeAssistant):
    """A FakeAssistant whose fixture runs may be functions, called when their turn comes (to wait first)."""

    def __call__(self, question, **options):
        run = super().__call__(question, **options)
        return run() if callable(run) else run


class Clarifying(ApiCase):
    def asked(self, *runs):
        self.assistant = Assistant(*runs)
        client = self.client(self.assistant)
        ask_id = self.ask(client, QUESTION)
        return client, ask_id, self.stream(client, ask_id)

    def reply(self, client, ask_id, reply="UK"):
        return client.post(f"/api/runs/{ask_id}/reply", json={"reply": reply})


class ClarifyTests(Clarifying):
    def test_a_question_missing_its_place_streams_the_fixed_clarifying_question_and_ends_clarify(self):
        _, ask_id, events = self.asked(clarifying_run())
        self.assertEqual([name for name, _ in events][-2:], ["answer", "end"])
        answer, end = events[-2][1], events[-1][1]
        self.assertEqual((answer["kind"], answer["message"], answer["detail_kind"], answer["claims"]),
                         ("clarify", PLACE_QUESTION, "place", []))
        self.assertEqual(end, {"status": "finished", "kind": "clarify"})
        self.assertEqual(self.client(FakeAssistant()).get(f"/api/answers/{ask_id}").status_code, 404)
        # Nothing from the run's evidence leaves the API.
        self.assertNotIn("Food prices rose", str(events))

    def test_a_reply_continues_the_same_ask_and_streams_progress_then_the_answer(self):
        release = threading.Event()
        client, ask_id, _ = self.asked(clarifying_run(), lambda: release.wait(5) and replied_run())
        response = self.reply(client, ask_id)
        self.assertEqual((response.status_code, response.json()), (202, {"id": ask_id}))
        # The reply's run waits until its stream has connected, so the stream sees its steps.
        threading.Timer(0.1, release.set).start()
        events = self.stream(client, ask_id)
        self.assertEqual([name for name, _ in events], ["progress", "answer", "claim", "end"])
        self.assertEqual(events[0][1], {"step": "start"})
        answer = events[1][1]
        self.assertEqual((answer["kind"], answer["question"], answer["detail_reply"]), ("answer", QUESTION, "UK"))
        self.assertEqual(events[-1][1], {"status": "finished", "kind": "answer"})
        # The original question is answered with the reply, and is not asked about again.
        question, options = self.assistant.calls[1]
        self.assertEqual((question, options["detail"]), (QUESTION, "UK"))
        self.assertEqual(self.finished(client, ask_id).json()["answer"]["detail_reply"], "UK")
        # Its share link shows the question and the reply; while it only asked, it had none.
        shared = client.get(f"/api/answers/{ask_id}").json()
        self.assertEqual((shared["question"], shared["detail_reply"]), (QUESTION, "UK"))

    def test_answer_without_it_answers_the_question_as_asked(self):
        client, ask_id, _ = self.asked(clarifying_run(), replace(replied_run(), detail_reply=None))
        self.assertEqual(client.post(f"/api/runs/{ask_id}/skip").status_code, 202)
        answer = self.finished(client, ask_id).json()["answer"]
        self.assertEqual((answer["kind"], answer["detail_reply"]), ("answer", None))
        question, options = self.assistant.calls[1]
        self.assertEqual((question, options["clarify"]), (QUESTION, False))
        self.assertNotIn("detail", options)

    def test_the_answer_to_a_clarified_question_keeps_its_cutoff(self):
        clarifying = replace(clarifying_run(), cutoff="2025-06-30")
        client, ask_id, _ = self.asked(clarifying, replied_run())
        self.assertEqual(self.reply(client, ask_id).status_code, 202)
        self.finished(client, ask_id)
        first, reply = (options for _, options in self.assistant.calls)
        self.assertNotIn("filters", first)
        self.assertEqual(reply["filters"].published_through, "2025-06-30")

    def test_a_second_reply_a_reply_to_an_answer_and_a_reply_to_an_unknown_id_are_refused(self):
        client, ask_id, _ = self.asked(clarifying_run(), replied_run(), cited_run())
        self.assertEqual(self.reply(client, ask_id).status_code, 202)
        self.finished(client, ask_id)
        for refused in (self.reply(client, ask_id, "US"), client.post(f"/api/runs/{ask_id}/skip")):
            self.assertEqual((refused.status_code, refused.json()["status"]), (409, "refused"))
        answered = self.ask(client)
        self.finished(client, answered)
        self.assertEqual(self.reply(client, answered).status_code, 409)
        self.assertEqual(self.reply(client, "no-such-id").status_code, 404)
        self.assertEqual(len(self.assistant.calls), 3)

    def test_two_replies_sent_at_once_run_once(self):
        release = threading.Event()
        client, ask_id, _ = self.asked(clarifying_run(), lambda: release.wait(5) and replied_run())
        first, second = self.reply(client, ask_id), self.reply(client, ask_id, "US")
        release.set()
        self.assertEqual((first.status_code, second.status_code), (202, 409))
        self.finished(client, ask_id)
        self.assertEqual(len(self.assistant.calls), 2)

    def test_an_empty_reply_is_rejected_before_any_run(self):
        client, ask_id, _ = self.asked(clarifying_run())
        self.assertEqual(self.reply(client, ask_id, "   ").status_code, 422)
        self.assertEqual(len(self.assistant.calls), 1)

    def test_a_clarified_question_is_one_event_flagged_clarified_with_both_runs_costs(self):
        asking = replace(clarifying_run(), model_call_log=[call(10, 0.01)])
        answering = replace(replied_run(), model_call_log=[call(100, 0.1)])
        client, ask_id, _ = self.asked(asking, answering)
        events = EventStore(self.folder / "events.sqlite3")
        [waiting] = events.events()
        self.assertEqual((waiting["ask_id"], waiting["outcome"], waiting["clarified"]), (ask_id, "clarify", None))
        self.reply(client, ask_id)
        self.stream(client, ask_id)  # ends after the event is written; the status reads finished just before
        [event] = events.events()
        self.assertEqual((event["ask_id"], event["run_id"], event["outcome"], event["clarified"]),
                         (ask_id, "run-replied", "evidence_gap", 1))
        self.assertAlmostEqual(event["cost_usd"], 0.11)
        self.assertEqual(event["input_tokens"], 110)
        # The spend cap reads the reply's cost, as it reads every question's.
        self.assertAlmostEqual(events.spent(date.fromisoformat(event["at"][:10])), 0.11)

    def test_a_reply_uses_none_of_the_visitors_questions_but_is_capped_by_the_days_spend(self):
        day, spend = date(2026, 12, 14), FakeSpend()
        self.assistant = Assistant(*[clarifying_run()] * (DAILY_QUESTIONS + 1))
        client = self.client(self.assistant, today=lambda: day, spend=spend, spend_cap_usd=1.0)
        asks = [self.ask(client, QUESTION) for _ in range(DAILY_QUESTIONS)]
        self.finished(client, asks[-1])
        spend.by_day[day] = 1.0
        capped = self.reply(client, asks[0])
        self.assertEqual((capped.status_code, capped.json()), (429, {"status": "capped", "message": SPEND_CAPPED}))
        spend.by_day[day] = 0.0
        self.assistant.runs.insert(0, replied_run())
        # Twenty questions used, and their replies still run.
        self.assertEqual(self.reply(client, asks[0]).status_code, 202)
        self.assertEqual(self.finished(client, asks[0]).json()["answer"]["kind"], "answer")
        self.assertEqual(client.post("/api/questions", json={"question": QUESTION}).status_code, 429)

    def test_an_outage_while_answering_a_reply_or_a_skip_hands_the_question_back(self):
        def outage():
            raise APIConnectionError(request=httpx.Request("POST", "http://gateway:4000/v1/responses"))

        for continued in ("reply", "skip"):
            with self.subTest(continued):
                client, ask_id, _ = self.asked(clarifying_run(), outage)
                counted = self.questions_counted()
                path = f"/api/runs/{ask_id}/{continued}"
                with self.assertLogs("api.app", "ERROR"):
                    sent = client.post(path, json={"reply": "UK"}) if continued == "reply" else client.post(path)
                    self.assertEqual(sent.status_code, 202)
                    self.assertEqual(self.finished(client, ask_id).json()["message"], PROVIDER_DOWN)
                # The question was counted when first asked and never got an answer.
                self.assertEqual(self.questions_counted(), counted - 1)

    def questions_counted(self):
        with sqlite3.connect(self.folder / "events.sqlite3") as db:
            return db.execute("SELECT COALESCE(SUM(questions), 0) FROM visitor_days").fetchone()[0]

    def test_the_store_keeps_both_runs_and_the_screened_reply_and_a_store_from_before_still_reads(self):
        path = self.folder / "runs.sqlite3"
        with sqlite3.connect(path) as db:  # the runs table as it was before clarifying questions
            db.execute("CREATE TABLE runs (id TEXT PRIMARY KEY, question TEXT NOT NULL, status TEXT NOT NULL, "
                       "asked_at TEXT NOT NULL, finished_at TEXT, run_id TEXT, saved_run TEXT, error TEXT)")
            db.execute("INSERT INTO runs VALUES ('old', 'q', 'finished', 't', 't', 'run-cited', ?, NULL)",
                       (json.dumps(cited_run().to_row()),))
        db.close()
        store = RunStore(path)
        old = store.get("old")
        self.assertEqual((old.run, old.clarifying, old.reply), (cited_run(), None, None))
        store.start("ask", QUESTION)
        store.finish("ask", clarifying_run())
        self.assertTrue(store.continue_ask("ask", "UK, mail me at visitor@example.test"))
        self.assertFalse(store.continue_ask("ask", "US"))
        store.finish("ask", replace(replied_run(), detail_reply="UK, mail me at [EMAIL]"))
        entry = store.get("ask")
        self.assertEqual((entry.run.run_id, entry.clarifying, entry.reply),
                         ("run-replied", clarifying_run(), "UK, mail me at [EMAIL]"))


class ClarifiedFeedbackTests(Clarifying):
    def setUp(self):
        super().setUp()
        # Investigate and retry must never touch the live-runs folder under data/.
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": str(self.folder / "live")}))
        diagnose = self.enterContext(patch("scripts.rag_assistant.investigator_agent.agent.investigate"))
        diagnose.return_value = Diagnosis(evidence="The March report was never searched.", stage="retrieval",
                                          retry_hint="Search EIA news for the March storage report.")

    def test_feedback_waits_for_an_answer_and_its_retry_keeps_the_reply(self):
        client, ask_id, _ = self.asked(clarifying_run(), replied_run(), replace(retry_run(), detail_reply="UK"))
        self.assertEqual(client.post(f"/api/runs/{ask_id}/feedback", json={"reason": "Wrong."}).status_code, 409)
        self.reply(client, ask_id)
        self.finished(client, ask_id)
        response = client.post(f"/api/runs/{ask_id}/feedback", json={"reason": "It ignored March."})
        self.assertEqual(response.status_code, 202, response.text)
        read_events(client.get(f"/api/feedback/{response.json()['id']}/events").text)
        question, options = self.assistant.calls[2]
        self.assertEqual((question, options["detail"], options["hint"]),
                         (QUESTION, "UK", "Search EIA news for the March storage report."))


if __name__ == "__main__":
    unittest.main()
