"""The event store, offline: one event per question, read from fixture saved runs, with an anonymised visitor ID."""

from datetime import date
import hashlib
import sqlite3
import time
import unittest

from api.events import EventStore, read_only_feedback
from api.visitors import visitor_id
from scripts.monitoring import ModelUsage
from scripts.rag_assistant.research_agent.utils.question_checks import OVER_LENGTH
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun
from tests.test_api import ApiCase, FakeAssistant, FakeSpend, cited_run, citation_failure_run, refusal_run

KEY = "test-visitor-key"
# The events table as dashboard 01 created it, before costs by model (2026-12-14).
SCHEMA_BEFORE_COSTS = """CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT NOT NULL, at TEXT NOT NULL,
    visitor TEXT NOT NULL, ask_id TEXT, run_id TEXT, question TEXT, outcome TEXT NOT NULL, refusal_kind TEXT,
    error TEXT, seconds REAL, steps TEXT, input_tokens INTEGER, cached_tokens INTEGER, output_tokens INTEGER,
    cost_usd REAL, models TEXT, escalated TEXT)"""


class VisitorIdTests(unittest.TestCase):
    def test_the_same_address_gets_the_same_id_on_any_day(self):
        # No clock goes in, so the ID cannot change between days; two calls stand for two visits.
        self.assertEqual(visitor_id("203.0.113.7", KEY), visitor_id("203.0.113.7", KEY))

    def test_different_addresses_get_different_ids(self):
        self.assertNotEqual(visitor_id("203.0.113.7", KEY), visitor_id("203.0.113.8", KEY))

    def test_the_id_depends_on_the_secret_key_so_it_cannot_be_rebuilt_from_the_address_alone(self):
        self.assertNotEqual(visitor_id("203.0.113.7", KEY), visitor_id("203.0.113.7", "another-key"))

    def test_the_id_is_short_hex_and_not_a_plain_hash_of_the_address(self):
        # A plain hash of an IPv4 address is reversed by hashing all 2^32 addresses; the keyed one is not.
        ident = visitor_id("203.0.113.7", KEY)
        self.assertRegex(ident, r"^[0-9a-f]{16}$")
        self.assertFalse(hashlib.sha256(b"203.0.113.7").hexdigest().startswith(ident))

    def test_a_missing_key_is_refused(self):
        with self.assertRaises(ValueError):
            visitor_id("203.0.113.7", "")



def timed_run(**fields):
    """A cited answer with what spec 1 saves: per-call model log, timed searches, elapsed seconds, escalation."""
    run = cited_run()
    run.model_call_log = [
        {"model": "gpt-6-luna", "seconds": 1.2, "input_tokens": 6000, "output_tokens": 400, "cached_tokens": 1000},
        {"model": "gpt-6-luna", "seconds": 2.1, "input_tokens": 2000, "output_tokens": 100, "cached_tokens": None}]
    run.searches = {"S1": {"seconds": {"total": 3.4, "keyword": 0.1, "vector": 0.8, "rerank": 2.5}}}
    run.input_tokens, run.output_tokens, run.elapsed_seconds = 8000, 500, 6.6
    for name, value in fields.items():
        setattr(run, name, value)
    return run


class EventCase(ApiCase):
    def client(self, answer, **settings):
        return super().client(answer, event_store=self.folder / "events.sqlite3", visitor_key=KEY, **settings)

    def events(self, count=1):
        # The event is written on the run's thread after the run store, so wait for it like the page waits.
        for _ in range(200):
            events = EventStore(self.folder / "events.sqlite3").events()
            if len(events) >= count:
                return events
            time.sleep(0.01)
        self.fail("No event was written.")


class QuestionEventTests(EventCase):
    def test_a_cited_answer_leaves_one_event_with_the_saved_runs_timings_tokens_cost_and_models(self):
        client = self.client(FakeAssistant(timed_run(cited={**cited_run().cited, "gap": None})))
        ask_id = self.ask(client, "How did US gas stocks change? Email me at jo@example.com")
        [event] = self.events()
        # TestClient connects from the address "testclient".
        self.assertEqual(event["visitor"], visitor_id("testclient", KEY))
        self.assertEqual((event["event"], event["ask_id"], event["run_id"], event["outcome"]),
                         ("question", ask_id, "run-cited", "cited_answer"))
        # The question is the run's own redacted copy.
        self.assertEqual(event["question"], "How did US gas stocks change?")
        self.assertEqual(event["seconds"], 6.6)
        self.assertEqual([(step["step"], step["seconds"]) for step in event["steps"]],
                         [("model", 1.2), ("model", 2.1), ("search", 3.4)])
        self.assertEqual((event["input_tokens"], event["cached_tokens"], event["output_tokens"]), (8000, 1000, 500))
        # gpt-6-luna at $0.10 input, $0.01 cached, $0.50 output per million:
        # 5000 x 0.10 + 1000 x 0.01 + 400 x 0.50 = 710; 2000 x 0.10 + 100 x 0.50 = 250; 960 per million.
        self.assertAlmostEqual(event["cost_usd"], 0.00096)
        self.assertEqual(event["models"], ["gpt-6-luna"])
        self.assertIsNone(event["escalated"])
        self.assertIsNone(event["refusal_kind"])
        self.assertRegex(event["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")

    def test_each_outcome_the_assistant_returns_is_recorded_as_what_the_visitor_got(self):
        runs = [(timed_run(), "evidence_gap", None, None),
                (refusal_run(), "refusal", "insufficient_evidence", None),
                (SavedRun(run_id="r-long", question="q", outcome="over_length", actual_answer=OVER_LENGTH),
                 "refusal", "over_length", None),
                (SavedRun(run_id="r-override", question="q", outcome="security_decline", actual_answer="no"),
                 "refusal", "security_decline", None),
                (citation_failure_run(), "citation_failure", None, None),
                (SavedRun(run_id="r-scope", question="Write me a poem", outcome="out_of_scope", actual_answer="no"),
                 "out_of_scope", None, None),
                (SavedRun(run_id="r-index", question="q", outcome="missing_index", actual_answer="no index"),
                 "error", None, "missing_index")]
        client = self.client(FakeAssistant(*[run for run, *_ in runs]))
        for count in range(1, len(runs) + 1):
            self.ask(client)
            self.events(count)  # one at a time, so the events keep the order of the runs
        got = [(e["run_id"], e["outcome"], e["refusal_kind"], e["error"], e["event"]) for e in self.events(len(runs))]
        self.assertEqual(got, [(run.run_id, outcome, kind, error, "error" if outcome == "error" else "question")
                               for run, outcome, kind, error in runs])

    def test_a_run_that_raises_is_recorded_as_an_error_event_with_the_exception_type_only(self):
        def broken(question, **options):
            error = RuntimeError("Cohere timed out on: How did US gas stocks change?")
            error.run_id = "run-broken"
            raise error

        client = self.client(broken)
        with self.assertLogs("api.app", "ERROR"):
            ask_id = self.ask(client, "How did US gas stocks change? Call 07700 900123")
            [event] = self.events()
        self.assertEqual((event["event"], event["outcome"], event["error"], event["run_id"], event["ask_id"]),
                         ("error", "error", "RuntimeError", "run-broken", ask_id))
        self.assertNotIn("07700", event["question"])
        self.assertIsNone(event["cost_usd"])

    def test_a_run_that_raises_keeps_the_cost_of_the_calls_made_before_it(self):
        def broken(question, **options):
            error = RuntimeError("Cohere timed out")
            error.usage = ModelUsage(calls=timed_run().model_call_log, service_calls=[
                {"kind": "embedding", "model": "text-embedding-3-small", "cost_usd": 0.00001, "cost_source": "estimate"}])
            raise error

        client = self.client(broken)
        with self.assertLogs("api.app", "ERROR"):
            self.ask(client)
            [event] = self.events()
        self.assertEqual(event["outcome"], "error")
        self.assertAlmostEqual(event["cost_usd"], 0.00097)
        self.assertEqual(event["cost_by_model"], {"gpt-6-luna": 0.00096, "text-embedding-3-small": 0.00001})

    def test_an_escalated_run_records_why_and_every_model_it_called(self):
        run = timed_run(escalated="citation_repair")
        run.model_call_log.append({"model": "gpt-6-sol", "seconds": 4.0, "input_tokens": 3000, "output_tokens": 200,
                                   "cached_tokens": None})
        client = self.client(FakeAssistant(run))
        self.ask(client)
        [event] = self.events()
        self.assertEqual((event["escalated"], event["models"]), ("citation_repair", ["gpt-6-luna", "gpt-6-sol"]))
        # gpt-6-sol has no price and no gateway cost: the event keeps what is known and counts the call it could not price.
        self.assertAlmostEqual(event["cost_usd"], 0.00096)
        self.assertEqual(event["unpriced_calls"], 1)

    def test_the_events_cost_is_the_sum_of_its_calls_costs_by_model(self):
        run = timed_run()
        run.model_call_log[0]["cost_usd"] = 0.002  # reported by the gateway; the second call is estimated: $0.00025
        run.service_call_log = [
            {"kind": "embedding", "model": "text-embedding-3-small", "cost_usd": 0.000001, "cost_source": "estimate"},
            {"kind": "rerank", "model": "rerank-v5.0-pro", "cost_usd": 0.0004, "cost_source": "gateway"},
            {"kind": "rerank", "model": "rerank-v5.0-pro", "cost_usd": 0.0003, "cost_source": "gateway"}]
        client = self.client(FakeAssistant(run))
        self.ask(client)
        [event] = self.events()
        self.assertEqual(event["cost_by_model"], {"gpt-6-luna": 0.00225, "text-embedding-3-small": 0.000001,
                                                  "rerank-v5.0-pro": 0.0007})
        self.assertAlmostEqual(event["cost_usd"], 0.002951)
        self.assertEqual(event["unpriced_calls"], 0)

    def test_a_store_from_before_costs_by_model_gains_the_new_columns_and_keeps_its_rows(self):
        path = self.folder / "events.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute(SCHEMA_BEFORE_COSTS)
            db.execute("INSERT INTO events (event, at, visitor, outcome) VALUES ('question', '2026-12-13', 'A', 'refusal')")
        store = EventStore(path)
        store.record_capped("B", "q", "visitor_limit")
        self.assertEqual([(e["visitor"], e["cost_by_model"], e["unpriced_calls"]) for e in store.events()],
                         [("A", None, None), ("B", None, None)])

    def test_a_store_from_before_feedback_had_a_cost_gains_its_columns_and_keeps_its_rows(self):
        path = self.folder / "events.sqlite3"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE feedback (id INTEGER PRIMARY KEY, at TEXT NOT NULL, visitor TEXT NOT NULL, "
                       "ask_id TEXT NOT NULL, run_id TEXT, question TEXT, reason TEXT, stage TEXT, retry TEXT NOT NULL, "
                       "retry_run_id TEXT)")
            db.execute("INSERT INTO feedback (at, visitor, ask_id, retry) VALUES ('2026-12-14T01:00:00+00:00', 'A', 'x', 'failed')")
        store = EventStore(path)
        self.assertEqual(store.spent(date(2026, 12, 14)), 0)
        self.assertEqual([item["ask_id"] for item in read_only_feedback(path)], ["x"])

    def test_the_event_store_holds_no_address(self):
        client = self.client(FakeAssistant(timed_run()))
        self.ask(client)
        self.events()
        stored = (self.folder / "events.sqlite3").read_bytes()
        self.assertNotIn(b"testclient", stored)

    def test_a_capped_question_is_recorded_with_its_cap_and_no_run(self):
        store = EventStore(self.folder / "events.sqlite3")
        store.record_capped(visitor_id("203.0.113.7", KEY), "How did US gas stocks change?", "visitor_limit")
        [event] = store.events()
        self.assertEqual((event["event"], event["outcome"], event["refusal_kind"], event["run_id"]),
                         ("question", "capped", "visitor_limit", None))

    def test_a_failure_to_write_the_event_does_not_fail_the_question(self):
        # The spend comes from elsewhere (the gateway): without one, an unreadable store caps questions (api/spend.py).
        client = self.client(FakeAssistant(timed_run()), spend=FakeSpend())
        (self.folder / "events.sqlite3").unlink()
        (self.folder / "events.sqlite3").mkdir()  # the store's file can no longer be opened
        with self.assertLogs("api.events", "ERROR") as logged:
            ask_id = self.ask(client, "How did US gas stocks change?")
            for _ in range(200):
                if logged.records:
                    break
                time.sleep(0.01)
        # The event is written after the run store, so the run has finished by the time its failure is logged.
        response = client.get(f"/api/runs/{ask_id}").json()
        self.assertEqual((response["status"], response["answer"]["kind"]), ("finished", "answer"))
        self.assertNotIn("gas stocks", "\n".join(logged.output))


if __name__ == "__main__":
    unittest.main()
