"""The global spend cap's measures (api/spend.py), offline: the gateway is a fake HTTP transport."""

from datetime import date
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

import httpx

from api.config import from_environment
from api.events import EventStore
from api.spend import GatewaySpend, SpendCap, spend_meter


def fake_gateway(rows, status=200, seen=None):
    """A LiteLLM gateway that answers /spend/logs with `rows`, recording each request in `seen`."""
    def handle(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=rows)
    return httpx.Client(transport=httpx.MockTransport(handle))


class GatewaySpendTests(unittest.TestCase):
    def test_a_days_spend_is_its_item_in_the_gateways_daily_summary(self):
        seen = []
        # LiteLLM's summary from the day to the next: one item per UTC day with spend, the next day's included.
        meter = GatewaySpend("http://gateway:4000/", "sk-test", client=fake_gateway(
            [{"startTime": "2026-12-14", "spend": 1.75, "models": {"gpt-6-luna": 1.25, "rerank-v5.0-pro": 0.5}},
             {"startTime": "2026-12-15", "spend": 0.02, "models": {"gpt-6-luna": 0.02}}], seen=seen))
        self.assertAlmostEqual(meter.spent(date(2026, 12, 14)), 1.75)
        request = seen[0]
        self.assertEqual(str(request.url), "http://gateway:4000/spend/logs?start_date=2026-12-14"
                                           "&end_date=2026-12-15&summarize=true")
        self.assertEqual(request.headers["authorization"], "Bearer sk-test")

    def test_a_day_with_no_calls_has_spent_nothing(self):
        self.assertEqual(GatewaySpend("http://gateway:4000", "k", client=fake_gateway([])).spent(date(2026, 12, 14)), 0)

    def test_an_error_reply_or_a_reply_that_is_not_spend_raises(self):
        for client, error in ((fake_gateway({"error": "unauthorised"}, status=401), httpx.HTTPStatusError),
                              (fake_gateway({"detail": "x"}), TypeError),
                              (fake_gateway([{"startTime": "2026-12-14", "spend": -1}]), ValueError)):
            with self.assertRaises(error):
                GatewaySpend("http://gateway:4000", "k", client=client).spent(date(2026, 12, 14))


class EventSpendTests(unittest.TestCase):
    def test_the_event_store_sums_the_costs_of_the_questions_feedback_and_mcp_calls_ended_on_a_utc_day(self):
        with TemporaryDirectory() as folder:
            store = EventStore(Path(folder) / "events.sqlite3")
            with sqlite3.connect(store.path) as db:
                db.executemany("INSERT INTO events (event, at, visitor, outcome, cost_usd) VALUES (?, ?, ?, ?, ?)",
                               [("question", "2026-12-13T23:59:59+00:00", "v", "cited_answer", 5.0),
                                ("question", "2026-12-14T00:00:00+00:00", "v", "cited_answer", 0.25),
                                ("question", "2026-12-14T23:59:59+00:00", "v", "refusal", 0.5),
                                ("question", "2026-12-14T12:00:00+00:00", "v", "capped", None),
                                ("question", "2026-12-15T00:00:00+00:00", "v", "cited_answer", 7.0)])
                db.executemany("INSERT INTO feedback (at, visitor, ask_id, retry, cost_usd) VALUES (?, 'v', 'a', ?, ?)",
                               [("2026-12-14T09:00:00+00:00", "retried", 0.125),
                                ("2026-12-14T10:00:00+00:00", "failed", None),
                                ("2026-12-15T00:00:00+00:00", "retried", 9.0)])
                db.execute("INSERT INTO mcp_calls (at, caller, kind, outcome, cost_usd) "
                           "VALUES ('2026-12-14T09:00:00+00:00', 'c', 'search', 'served', 0.0625)")
            self.assertAlmostEqual(store.spent(date(2026, 12, 14)), 0.9375)
            self.assertEqual(store.spent(date(2026, 12, 1)), 0)


class SpendMeterTests(unittest.TestCase):
    def test_the_gateway_measures_spend_when_the_api_calls_through_one_else_the_event_store(self):
        store = object()
        meter = spend_meter(store, {"RAG_GATEWAY_URL": "http://gateway:4000", "RAG_GATEWAY_KEY": "sk-test"})
        self.assertIsInstance(meter, GatewaySpend)
        self.assertEqual((meter.url, meter.key), ("http://gateway:4000", "sk-test"))
        self.assertIs(spend_meter(store, {"RAG_GATEWAY_URL": ""}), store)

    def test_a_separate_admin_key_reads_the_spend_when_set(self):
        meter = spend_meter(object(), {"RAG_GATEWAY_URL": "http://gateway:4000", "RAG_GATEWAY_KEY": "sk-virtual",
                                       "RAG_API_SPEND_KEY": "sk-admin"})
        self.assertEqual(meter.key, "sk-admin")


class SpendCapTests(unittest.TestCase):
    class Meter:
        def __init__(self, dollars):
            self.dollars = dollars

        def spent(self, day):
            return self.dollars

    def test_the_cap_is_reached_at_the_amount_not_before(self):
        self.assertFalse(SpendCap(self.Meter(1.99), 2.0).reached(date(2026, 12, 14)))
        self.assertTrue(SpendCap(self.Meter(2.0), 2.0).reached(date(2026, 12, 14)))

    def test_the_cap_defaults_to_two_dollars_and_comes_from_the_environment(self):
        self.assertEqual(from_environment({}).spend_cap_usd, 2.0)
        self.assertEqual(from_environment({"RAG_API_SPEND_CAP_USD": "5.5"}).spend_cap_usd, 5.5)
        for wrong in ("0", "-1", "nan"):
            with self.assertRaisesRegex(ValueError, "RAG_API_SPEND_CAP_USD"):
                from_environment({"RAG_API_SPEND_CAP_USD": wrong})


if __name__ == "__main__":
    unittest.main()
