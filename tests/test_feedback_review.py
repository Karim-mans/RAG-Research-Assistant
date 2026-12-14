"""Feedback review, offline: each piece of feedback becomes an event, the dashboard lists it, and the export of
feedback with its runs loads back without loss."""

from dataclasses import replace
import json
import os
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from api.dashboard import PASSWORD_HEADER, load_feedback_export
from scripts.rag_assistant.investigator_agent.utils.objects import Diagnosis
from tests.test_api import ApiCase, FakeAssistant, cited_run, read_events, retry_run

PASSWORD = "test-dashboard-password"
REASON = "It ignored the March figure."


class FeedbackReviewCase(ApiCase):
    def setUp(self):
        super().setUp()
        # Investigate and retry must never touch the live-runs folder under data/.
        live = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"RAG_LIVE_RUN_DIR": live}))
        self.diagnose = self.enterContext(patch("scripts.rag_assistant.investigator_agent.agent.investigate"))
        self.diagnosis(stage="retrieval", retry_hint="Search EIA news for the March storage report.")

    def diagnosis(self, **fields):
        self.diagnose.return_value = Diagnosis(evidence="The March report was never searched.", **fields)

    def client(self, answer, **settings):
        return super().client(answer, event_store=self.folder / "events.sqlite3", dashboard_password=PASSWORD,
                              **settings)

    def feedback_given(self, *runs, reason=REASON):
        """Ask once (answered with runs[0]), give feedback, and follow it to the end; the client and the ask ID."""
        client = self.client(FakeAssistant(*runs))
        ask_id = self.ask(client)
        self.stream(client, ask_id)
        response = client.post(f"/api/runs/{ask_id}/feedback", json={"reason": reason})
        self.assertEqual(response.status_code, 202, response.text)
        read_events(client.get(f"/api/feedback/{response.json()['id']}/events").text)
        return client, ask_id

    def listed(self, client, count=1):
        """The dashboard's feedback list, once `count` pieces are recorded (written after the stream ends)."""
        for _ in range(200):
            response = client.get("/api/dashboard", headers={PASSWORD_HEADER: PASSWORD})
            self.assertEqual(response.status_code, 200, response.text)
            if len(response.json()["feedback"]) >= count:
                return response.json()["feedback"]
            time.sleep(0.01)
        self.fail("No feedback was listed.")


class FeedbackEventTests(FeedbackReviewCase):
    def test_feedback_with_a_retry_is_listed_with_its_question_reason_diagnosis_and_retry_result(self):
        client, ask_id = self.feedback_given(cited_run(), retry_run())
        [feedback] = self.listed(client)
        self.assertEqual((feedback["question"], feedback["reason"], feedback["stage"], feedback["retry"]),
                         ("How did US gas stocks change?", REASON, "retrieval", "retried"))
        self.assertEqual((feedback["ask_id"], feedback["run_id"], feedback["retry_run_id"]),
                         (ask_id, "run-cited", "run-retry"))

    def test_feedback_without_a_retry_is_listed_with_its_diagnosis_and_no_retry_run(self):
        self.diagnosis(stage="evaluation")
        client, _ = self.feedback_given(cited_run())
        [feedback] = self.listed(client)
        self.assertEqual((feedback["stage"], feedback["retry"], feedback["retry_run_id"]),
                         ("evaluation", "no_retry", None))

    def test_a_failed_investigation_is_listed_as_failed_with_no_diagnosis(self):
        self.diagnose.side_effect = RuntimeError("OpenAI key sk-secret rejected")
        with self.assertLogs("api.app", "ERROR"):
            client, _ = self.feedback_given(cited_run())
            [feedback] = self.listed(client)
        self.assertEqual((feedback["stage"], feedback["retry"]), (None, "failed"))

    def test_the_reason_is_redacted_before_it_is_recorded(self):
        client, _ = self.feedback_given(cited_run(), retry_run(), reason="Wrong; email me at jane.doe@example.com")
        [feedback] = self.listed(client)
        self.assertNotIn("jane.doe", feedback["reason"])

    def test_feedback_is_listed_newest_first(self):
        self.diagnosis(stage="evaluation")
        client = self.client(FakeAssistant(cited_run(), replace(cited_run(), run_id="run-second")))
        for reason in ("First.", "Second."):
            ask_id = self.ask(client)
            self.stream(client, ask_id)
            given = client.post(f"/api/runs/{ask_id}/feedback", json={"reason": reason}).json()
            read_events(client.get(f"/api/feedback/{given['id']}/events").text)
            self.listed(client, 1 if reason == "First." else 2)
        self.assertEqual([feedback["reason"] for feedback in self.listed(client, 2)], ["Second.", "First."])


class ExportTests(FeedbackReviewCase):
    def export(self, client, password=PASSWORD):
        return client.get("/api/dashboard/feedback/export", headers={PASSWORD_HEADER: password})

    def test_the_export_holds_each_feedback_with_its_saved_runs_and_loads_back_without_loss(self):
        client, ask_id = self.feedback_given(cited_run(), retry_run())
        self.listed(client)
        response = self.export(client)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("attachment", response.headers["content-disposition"])
        [feedback] = load_feedback_export(response.text)
        self.assertEqual((feedback["ask_id"], feedback["reason"], feedback["stage"], feedback["retry"]),
                         (ask_id, REASON, "retrieval", "retried"))
        self.assertEqual(feedback["run"], cited_run())
        # The retry is saved with the run it retried and the hint it was given.
        self.assertEqual(feedback["retry_run"], replace(retry_run(), retry_of="run-cited",
                                                        retry_hint="Search EIA news for the March storage report."))
        # Loading the file and writing it again gives the same file.
        self.assertEqual(json.loads(response.text), json.loads(json.dumps(
            {"feedback": [{**feedback, "run": feedback["run"].to_row(), "retry_run": feedback["retry_run"].to_row()}]},
            ensure_ascii=False)))

    def test_feedback_without_a_retry_exports_no_retry_run(self):
        self.diagnosis(stage="evaluation")
        client, _ = self.feedback_given(cited_run())
        self.listed(client)
        [feedback] = load_feedback_export(self.export(client).text)
        self.assertEqual((feedback["run"], feedback["retry_run"]), (cited_run(), None))

    def test_the_export_needs_the_password(self):
        client = self.client(FakeAssistant())
        self.assertEqual(self.export(client, password="guess").status_code, 401)
