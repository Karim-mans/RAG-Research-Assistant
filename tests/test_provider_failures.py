"""Provider failures, offline, against a fake gateway on localhost: the real OpenAI and Cohere clients raise on its
replies, and each error is read as the gateway's budget refusal, a provider outage, or neither."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sqlite3
import threading
import unittest

import cohere
from openai import OpenAI

from api.app import PROVIDER_DOWN, SPEND_CAPPED
from api.events import EventStore
from api.provider import failure_kind
from scripts.retrieval.rerank import RerankError
from tests.test_api import ApiCase

# LiteLLM's refusal once the proxy's budget is spent: its error type is "budget_exceeded" (ProxyErrorTypes in
# litellm/proxy/_types.py) and BudgetExceededError's message starts "Budget has been exceeded!". The status code is
# not documented, so the fake answers 400 and the check reads only the body.
BUDGET = (400, {"error": {"message": "Budget has been exceeded! Current cost: 2.01, Max budget: 2.0",
                          "type": "budget_exceeded", "param": None, "code": "400"}})
DOWN = (503, {"error": {"message": "The upstream provider is unavailable.", "type": "service_unavailable"}})
BAD_REQUEST = (400, {"error": {"message": "Invalid value for 'model'.", "type": "invalid_request_error"}})


class FakeGateway:
    """A local server that answers every request with one fixed status and body."""

    def __init__(self, reply):
        status, body = reply

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def chat_error(url):
    try:
        OpenAI(base_url=f"{url}/v1", api_key="test", max_retries=0).chat.completions.create(
            model="gpt-6-luna", messages=[{"role": "user", "content": "hello"}])
    except Exception as error:
        return error
    raise AssertionError("The call did not fail.")


def rerank_error(url):
    """A rerank failure as the search raises it: a RerankError caused by the Cohere client's error."""
    try:
        try:
            cohere.ClientV2(api_key="test", base_url=url).rerank(model="rerank-v5.0-pro", query="q", documents=["d"],
                                                                       request_options={"max_retries": 0})
        except Exception as error:
            raise RerankError("Cohere reranking failed.") from error
    except RerankError as error:
        return error
    raise AssertionError("The call did not fail.")


class FailureKindTests(unittest.TestCase):
    def gateway(self, reply):
        gateway = FakeGateway(reply)
        self.addCleanup(gateway.close)
        return gateway.url

    def test_the_gateways_budget_refusal_is_read_as_the_budget(self):
        url = self.gateway(BUDGET)
        self.assertEqual(failure_kind(chat_error(url)), "gateway_budget")
        self.assertEqual(failure_kind(rerank_error(url)), "gateway_budget")

    def test_a_provider_error_status_is_an_outage(self):
        url = self.gateway(DOWN)
        self.assertEqual(failure_kind(chat_error(url)), "provider_unavailable")
        self.assertEqual(failure_kind(rerank_error(url)), "provider_unavailable")

    def test_an_unreachable_gateway_is_an_outage(self):
        gateway = FakeGateway(DOWN)
        url = gateway.url
        gateway.close()
        self.assertEqual(failure_kind(chat_error(url)), "provider_unavailable")

    def test_other_errors_are_neither(self):
        self.assertIsNone(failure_kind(chat_error(self.gateway(BAD_REQUEST))))
        self.assertIsNone(failure_kind(ValueError("A bug.")))
        # Text alone is not the gateway's reply: an error may quote the visitor's question.
        self.assertIsNone(failure_kind(ValueError("Why has the Budget has been exceeded line moved?")))

    def test_a_bug_raised_while_handling_an_outage_stays_a_bug(self):
        outage = chat_error(self.gateway(DOWN))
        try:
            try:
                raise outage
            except Exception:
                raise KeyError("a bug in the handler")
        except KeyError as error:
            self.assertIsNone(failure_kind(error))


class VisitorTests(ApiCase):
    """A run that fails on the gateway's reply: what the visitor reads, what the event records, and the visitor's
    question handed back, since it never got an answer."""

    def failing_run(self, reply):
        gateway = FakeGateway(reply)
        self.addCleanup(gateway.close)

        def run(question, **options):
            raise chat_error(gateway.url)
        client = self.client(run)
        # Listening from before the question is sent: the run's thread can fail and log before ask() returns.
        with self.assertLogs("api.app", "ERROR"):
            ask_id = self.ask(client)
            response = self.finished(client, ask_id).json()
        end = client.get(f"/api/runs/{ask_id}/events").text.strip().splitlines()[-1]
        return response, json.loads(end.removeprefix("data: ")), EventStore(self.folder / "events.sqlite3").events()[-1]

    def questions_counted(self):
        with sqlite3.connect(self.folder / "events.sqlite3") as db:
            return db.execute("SELECT COALESCE(SUM(questions), 0) FROM visitor_days").fetchone()[0]

    def test_the_gateways_budget_refusal_gives_the_capped_message_and_a_capped_event(self):
        response, end, event = self.failing_run(BUDGET)
        self.assertEqual((response["status"], response["message"]), ("failed", SPEND_CAPPED))
        self.assertEqual(end, {"status": "failed", "message": SPEND_CAPPED})
        self.assertEqual((event["outcome"], event["refusal_kind"], event["error"]), ("capped", "gateway_budget", None))
        self.assertEqual(self.questions_counted(), 0)

    def test_an_outage_gives_the_try_again_message_and_a_provider_error_event(self):
        response, end, event = self.failing_run(DOWN)
        self.assertEqual((response["status"], response["message"]), ("failed", PROVIDER_DOWN))
        self.assertIn("try again later", PROVIDER_DOWN)
        self.assertEqual(end["message"], PROVIDER_DOWN)
        self.assertEqual((event["outcome"], event["error"]), ("error", "provider_unavailable"))
        self.assertEqual(self.questions_counted(), 0)

    def test_another_error_keeps_the_plain_failure_and_counts_the_question(self):
        response, _, event = self.failing_run(BAD_REQUEST)
        self.assertNotIn(response["message"], (SPEND_CAPPED, PROVIDER_DOWN))
        self.assertEqual((event["outcome"], event["error"]), ("error", "BadRequestError"))
        self.assertEqual(self.questions_counted(), 1)


if __name__ == "__main__":
    unittest.main()
