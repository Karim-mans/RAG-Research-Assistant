"""The dashboard's speed, service and routing sections, offline: figures from a fixture event store, checked against
values worked out by hand, and health checks recorded for uptime."""

from datetime import date
import json
import sqlite3
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.app import create_app
from api.config import Settings
from api.events import EventStore
from tests.test_api import FakeAssistant, FakeSpend
from tests.test_dashboard import PASSWORD, DashboardCase


class ServiceCase(DashboardCase):
    def add_run(self, at, seconds=None, steps=(), outcome="cited_answer", escalated=None, visitor="A"):
        EventStore(self.store)
        with sqlite3.connect(self.store) as db:
            db.execute("INSERT INTO events (event, at, visitor, outcome, seconds, steps, escalated) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       ("error" if outcome == "error" else "question", at, visitor, outcome, seconds,
                        json.dumps(list(steps)) if seconds is not None else None, escalated))


def model(seconds):
    return {"step": "model", "seconds": seconds, "model": "gpt-6-luna"}


def search(seconds):
    return {"step": "search", "seconds": seconds, "keyword": 0.1, "vector": 0.2, "rerank": 0.3}


class SpeedTests(ServiceCase):
    def test_median_and_95th_percentile_wait_overall_and_per_step_match_a_hand_count(self):
        # Waits 10, 20, 30, 40 and 100 s: median 30; nearest-rank 95th percentile of five is the 5th, 100.
        for at, seconds, steps in [
                ("2026-12-10T09:00:00+00:00", 10, [model(2), search(3)]),
                ("2026-12-10T10:00:00+00:00", 20, [model(4), search(5), model(6)]),
                ("2026-12-11T09:00:00+00:00", 30, [model(8)]),
                ("2026-12-11T10:00:00+00:00", 40, [search(7)]),
                ("2026-12-11T11:00:00+00:00", 100, [model(50), search(9)])]:
            self.add_run(at, seconds, steps)
        self.add_run("2026-12-11T12:00:00+00:00", outcome="capped")  # never ran: no wait
        speed = self.dashboard(self.client())["speed"]
        self.assertEqual(speed["overall"], {"count": 5, "median_seconds": 30, "p95_seconds": 100})
        # Model calls 2, 4, 6, 8, 50: median 6, 95th 50. Searches 3, 5, 7, 9: median 6, 95th 9.
        self.assertEqual(speed["steps"], {"model": {"count": 5, "median_seconds": 6, "p95_seconds": 50},
                                          "search": {"count": 4, "median_seconds": 6, "p95_seconds": 9}})

    def test_no_runs_give_no_figures(self):
        self.assertEqual(self.dashboard(self.client())["speed"],
                         {"overall": {"count": 0, "median_seconds": None, "p95_seconds": None}, "steps": {}})


class ServiceTests(ServiceCase):
    def test_throughput_and_error_rate_match_a_hand_count(self):
        # 10 Dec: two questions at 9 o'clock (one errors), one at 10. 11 Dec: a refusal, then a capped question.
        for at, outcome in [("2026-12-10T09:00:00+00:00", "cited_answer"), ("2026-12-10T09:30:00+00:00", "error"),
                            ("2026-12-10T10:00:00+00:00", "cited_answer"), ("2026-12-11T12:00:00+00:00", "refusal"),
                            ("2026-12-11T12:05:00+00:00", "capped")]:
            self.add_run(at, outcome=outcome)
        service = self.dashboard(self.client())["service"]
        # Five questions over two days: 2.5 a day, 5/48 an hour. Four ran (the capped one did not), one errored.
        self.assertEqual(service["throughput"], {"questions": 5, "days": 2, "per_day": 2.5, "per_hour": 0.104,
                                                 "busiest_hour": {"hour": "2026-12-10T09", "questions": 2}})
        self.assertEqual(service["errors"], {"ran": 4, "errors": 1, "error_rate": 0.25})

    def test_an_empty_store_has_no_rates(self):
        service = self.dashboard(self.client())["service"]
        self.assertEqual(service["throughput"], {"questions": 0, "days": 0, "per_day": None, "per_hour": None,
                                                 "busiest_hour": None})
        self.assertEqual(service["errors"], {"ran": 0, "errors": 0, "error_rate": None})


class UptimeTests(ServiceCase):
    def test_each_health_check_is_recorded_and_uptime_is_the_share_that_passed(self):
        opened = []

        def open_collection(index):
            opened.append(index.name)
            if len(opened) == 1:
                raise FileNotFoundError("No bundle is installed.")
            return "collection"

        settings = Settings(run_store=self.folder / "runs.sqlite3", event_store=self.store, visitor_key="k",
                            dashboard_password=PASSWORD)
        client = self.enterContext(TestClient(create_app(settings, answer=FakeAssistant(),
                                                         open_collection=open_collection)))
        # The first check fails (no index yet); the next three pass.
        self.assertEqual([client.get("/api/health").status_code for _ in range(4)], [503, 200, 200, 200])
        uptime = self.dashboard(client)["service"]["uptime"]
        self.assertEqual({key: uptime[key] for key in ("checks", "passed", "uptime", "last_ok")},
                         {"checks": 4, "passed": 3, "uptime": 0.75, "last_ok": True})
        self.assertRegex(uptime["last_check"], r"^\d{4}-\d\d-\d\dT")

    def test_a_failed_write_leaves_the_health_check_unchanged(self):
        client = self.client()
        with patch.object(EventStore, "_connect", side_effect=sqlite3.OperationalError("database is locked")):
            response = client.get("/api/health")
        self.assertEqual((response.status_code, response.json()["status"]), (200, "ok"))

    def test_with_no_checks_there_is_no_uptime(self):
        self.assertEqual(self.dashboard(self.client())["service"]["uptime"],
                         {"checks": 0, "passed": 0, "uptime": None, "last_check": None, "last_ok": None})


class RoutingTests(ServiceCase):
    def test_escalations_are_counted_by_reason_with_how_many_ended_in_a_cited_answer(self):
        # Six runs: two citation repairs (one cited, one still a citation failure), two retries (one cited with a gap
        # line, one refusal), and two that never escalated. A capped question never ran.
        for outcome, escalated in [("cited_answer", "citation_repair"), ("citation_failure", "citation_repair"),
                                   ("evidence_gap", "retry"), ("refusal", "retry"),
                                   ("cited_answer", None), ("refusal", None), ("capped", None)]:
            self.add_run("2026-12-10T09:00:00+00:00", outcome=outcome, escalated=escalated)
        self.assertEqual(self.dashboard(self.client())["routing"],
                         {"ran": 6, "escalated": 4, "cited": 2,
                          "by_reason": {"citation_repair": {"escalated": 2, "cited": 1},
                                        "retry": {"escalated": 2, "cited": 1}}})

    def test_no_escalations(self):
        self.assertEqual(self.dashboard(self.client())["routing"],
                         {"ran": 0, "escalated": 0, "cited": 0, "by_reason": {}})


class SpendCapTests(ServiceCase):
    def client_spending(self, spend):
        return super(DashboardCase, self).client(FakeAssistant(), today=lambda: date(2026, 12, 14), spend=spend,
                                                 event_store=self.store, dashboard_password=PASSWORD,
                                                 spend_cap_usd=2.0)

    def test_todays_spend_is_shown_against_the_cap_from_the_caps_own_measure(self):
        spend = FakeSpend({date(2026, 12, 14): 1.5})
        self.assertEqual(self.dashboard(self.client_spending(spend))["spend_cap"],
                         {"day": "2026-12-14", "cap_usd": 2.0, "spent_usd": 1.5, "reached": False})

    def test_an_unreadable_spend_shows_no_figure_and_the_cap_as_reached(self):
        spend = FakeSpend(error=RuntimeError("The gateway is down."))
        with self.assertLogs("api.spend", "ERROR"):
            figures = self.dashboard(self.client_spending(spend))["spend_cap"]
        self.assertEqual(figures, {"day": "2026-12-14", "cap_usd": 2.0, "spent_usd": None, "reached": True})
