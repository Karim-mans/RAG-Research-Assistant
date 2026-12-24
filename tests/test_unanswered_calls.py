"""Model calls that are never answered, offline, against a local server: how long they wait, how often they are sent, what
they are charged, and what the visitor and the spend cap get."""

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

import openai

from api.app import PROVIDER_DOWN
from api.events import EventStore
from scripts import gateway
from scripts.daily.spend import price
from scripts.indexing import embeddings
from scripts.rag_assistant.research_agent.runner import retry_prompt, run_question
from scripts.rag_assistant.research_agent.utils import models, question_checks
from scripts.retrieval.index import archive_index
from tests.test_api import ApiCase, cited_run

NO_ARCHIVE = archive_index(Path("missing.sqlite3"))


class Server:
    """Takes every request and answers none: it keeps the connection open or, with `drop`, closes it."""

    def __init__(self, test, drop=False):
        self.sizes, closing = [], threading.Event()  # the bytes of each request's body

        class Handler(BaseHTTPRequestHandler):
            def do_POST(handler):
                self.sizes.append(len(handler.rfile.read(int(handler.headers["Content-Length"]))))
                if not drop:
                    closing.wait(30)
                handler.close_connection = True

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.env = {"RAG_GATEWAY_URL": f"http://127.0.0.1:{server.server_port}", "RAG_GATEWAY_KEY": "offline"}
        test.addCleanup(server.server_close)
        test.addCleanup(server.shutdown)
        test.addCleanup(closing.set)

    def most(self):
        """The most the requests it took can have cost."""
        return sum(price(models.ANSWER_MODEL, size, models.MAX_TOKENS) for size in self.sizes)


def impatient_model(test, env, seconds=0.3):
    with patch.object(models, "ANSWER_SECONDS", seconds):
        return models.chat_model(env)


class CallTests(unittest.TestCase):
    def failed(self, server, model=None):
        """The error of one call to `server`, and what it charged."""
        with gateway.metering([]) as charged, self.assertRaises(openai.APIConnectionError) as raised:
            impatient_model(self, server.env).invoke("How did gas stocks change?", model=model or models.ANSWER_MODEL)
        return raised.exception, charged

    def test_a_silent_call_is_given_up_not_sent_again_and_charged_the_most_it_can_have_cost(self):
        server = Server(self)
        error, charged = self.failed(server)
        self.assertIsInstance(error, openai.APITimeoutError)
        self.assertEqual(len(server.sizes), 1)
        self.assertEqual(charged, [{"kind": "unanswered", "model": models.ANSWER_MODEL, "cost_usd": server.most(),
                                    "cost_source": "estimate"}])
        self.assertGreater(server.most(), price(models.ANSWER_MODEL, 0, models.MAX_TOKENS))

    def test_a_dropped_call_is_sent_again_and_each_attempt_is_charged(self):
        server = Server(self, drop=True)
        with patch("openai._base_client.SyncAPIClient._sleep_for_retry"):
            _, charged = self.failed(server)
        self.assertEqual(len(server.sizes), 3)
        self.assertEqual([call["kind"] for call in charged], ["unanswered"] * 3)
        self.assertAlmostEqual(sum(call["cost_usd"] for call in charged), server.most())

    def test_a_call_that_was_never_taken_is_not_charged(self):
        server = Server(self)
        server.env["RAG_GATEWAY_URL"] = "http://127.0.0.1:1"  # nothing listens there
        with patch("openai._base_client.SyncAPIClient._sleep_for_retry"):
            _, charged = self.failed(server)
        self.assertEqual(charged, [])

    def test_a_model_without_a_price_still_times_out_and_is_recorded_without_a_cost(self):
        error, charged = self.failed(Server(self), model="gpt-unknown")
        self.assertIsInstance(error, openai.APITimeoutError)
        self.assertEqual([(call["model"], call["cost_usd"], call["cost_source"]) for call in charged],
                         [("gpt-unknown", None, None)])

    def test_the_answer_model_and_the_embedder_wait_no_longer_than_their_limits(self):
        with patch.dict(os.environ, OPENAI_API_KEY="offline"):
            chat = models.chat_model({"OPENAI_API_KEY": "offline"})
            embedder = embeddings.article_embedder({"OPENAI_API_KEY": "offline"})
        self.assertEqual((chat.root_client.timeout.read, chat.root_client.timeout.connect), (models.ANSWER_SECONDS, 5))
        self.assertEqual((embedder.client.timeout.read, embedder.client.timeout.connect), (embeddings.EMBEDDING_SECONDS, 5))


class QuestionTests(ApiCase):
    """The API with one answer slot, whose answer model and scope check are never answered."""

    def setUp(self):
        super().setUp()
        self.server = Server(self)
        # No gateway for the API itself, so the spend cap reads the API's own costs, as on the server.
        self.enterContext(patch.dict(os.environ, RAG_GATEWAY_URL="", OPENAI_API_KEY="offline", RAG_SCOPE_CHECK="on"))
        model = impatient_model(self, self.server.env)
        self.enterContext(patch("scripts.rag_assistant.research_agent.utils.nodes.llm", model))
        self.enterContext(patch("scripts.rag_assistant.research_agent.runner.llm", model))
        self.collection = Mock()
        self.collection.count.return_value = 1

    def spent(self):
        return EventStore(self.folder / "events.sqlite3").spent(datetime.now(timezone.utc).date())

    def run_question(self, question, **options):
        return run_question(question, **{**options, "collection": self.collection, "index": NO_ARCHIVE})

    def test_the_visitor_is_told_the_slot_is_freed_and_the_cap_counts_both_calls(self):
        client = self.client(self.run_question, max_runs=1)
        for asked in (1, 2):  # the second question finds the only slot free
            with self.assertLogs("api.app", "ERROR"):
                reply = self.finished(client, self.ask(client)).json()
            self.assertEqual((reply["status"], reply["message"]), ("failed", PROVIDER_DOWN))
            self.assertEqual(len(self.server.sizes), 2 * asked)  # the first decision and the scope check, once each
            # The check is counted at its own ceiling if the run ends before the check gives up.
            self.assertGreaterEqual(self.spent(), self.server.most() - 1e-5)

    def test_feedback_counts_an_investigation_that_was_never_answered(self):
        client = self.client(lambda question, **options: cited_run())
        ask_id = self.ask(client)
        self.finished(client, ask_id)
        before = self.spent()
        investigate = self.enterContext(patch("scripts.rag_assistant.investigator_agent.agent.investigate"))
        investigate.side_effect = lambda *args, **options: impatient_model(self, self.server.env).invoke("Why?")
        with self.assertLogs("api.app", "ERROR"):
            feedback = client.post(f"/api/runs/{ask_id}/feedback", json={"reason": "The figure is wrong."}).json()["id"]
            self.assertIn('"failed"', client.get(f"/api/feedback/{feedback}/events").text)
        self.assertEqual(len(self.server.sizes), 1)
        self.assertAlmostEqual(self.spent() - before, self.server.most(), places=5)


class ScopeCheckTests(unittest.TestCase):
    def test_a_check_the_run_stopped_waiting_for_costs_no_more_than_it_is_charged(self):
        server = Server(self)
        longest = question_checks.MAX_QUESTION_CHARS * "\N{SLIGHTLY SMILING FACE}"
        model = impatient_model(self, server.env)
        with self.assertRaises(openai.APITimeoutError):
            question_checks.check_scope(retry_prompt(longest, detail=longest), model)
        self.assertLessEqual(server.most(), question_checks.UNREAD_CHECK_USD)

    def test_the_check_runs_with_the_runs_meter(self):
        with gateway.metering([]) as charged:
            pending = question_checks.start_scope_check(
                lambda question: gateway.charge("unanswered", "gpt-6-luna", 0.003, "estimate") or {"verdict": "in_scope"}, "q")
            pending.result(5)
        self.assertEqual([call["cost_usd"] for call in charged], [0.003])


if __name__ == "__main__":
    unittest.main()
