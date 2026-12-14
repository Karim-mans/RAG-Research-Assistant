"""The clarifying question through the API, offline: a fake run_question returns a fixture needs_detail run, then
the run that answers with the visitor's reply."""

from dataclasses import replace
import threading
import unittest

from scripts.rag_assistant.research_agent.utils.question_checks import CLARIFYING_QUESTIONS
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from tests.test_api import ApiCase, FakeAssistant, cited_run, read_events

QUESTION = "Why are food prices still going up?"
PLACE_QUESTION = CLARIFYING_QUESTIONS["place"]


def clarifying_run():
    return SavedRun(run_id="run-clarify", question=QUESTION, outcome="needs_detail", actual_answer=PLACE_QUESTION,
                    detail_kind="place", cited=None, context=['[P1.1] {"text": "Food prices rose."}'])


def replied_run(reply="UK"):
    return replace(cited_run(), run_id="run-replied", question=QUESTION, detail_reply=reply)


class Assistant(FakeAssistant):
    """A FakeAssistant whose fixture runs may be functions, called when their turn comes (to wait first)."""

    def __call__(self, question, **options):
        run = super().__call__(question, **options)
        return run() if callable(run) else run


class ClarifyTests(ApiCase):
    def asked(self, *runs):
        self.assistant = Assistant(*runs)
        client = self.client(self.assistant)
        ask_id = self.ask(client, QUESTION)
        return client, ask_id, self.stream(client, ask_id)

    def test_a_question_missing_its_place_streams_the_fixed_clarifying_question_and_ends_clarify(self):
        _, ask_id, events = self.asked(clarifying_run())
        self.assertEqual([name for name, _ in events][-2:], ["answer", "end"])
        answer, end = events[-2][1], events[-1][1]
        self.assertEqual((answer["kind"], answer["message"], answer["detail_kind"], answer["claims"]),
                         ("clarify", PLACE_QUESTION, "place", []))
        self.assertEqual(end, {"status": "finished", "kind": "clarify"})
        # Nothing from the run's evidence leaves the API.
        self.assertNotIn("Food prices rose", str(events))

    def reply(self, client, ask_id, reply="UK"):
        return client.post(f"/api/runs/{ask_id}/reply", json={"reply": reply})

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

    def test_answer_without_it_answers_the_question_as_asked(self):
        client, ask_id, _ = self.asked(clarifying_run(), replace(replied_run(), detail_reply=None))
        self.assertEqual(client.post(f"/api/runs/{ask_id}/skip").status_code, 202)
        answer = self.finished(client, ask_id).json()["answer"]
        self.assertEqual((answer["kind"], answer["detail_reply"]), ("answer", None))
        question, options = self.assistant.calls[1]
        self.assertEqual((question, options["clarify"]), (QUESTION, False))
        self.assertNotIn("detail", options)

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


if __name__ == "__main__":
    unittest.main()
