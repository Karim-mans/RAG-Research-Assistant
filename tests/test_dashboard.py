"""The dashboard's API, offline: figures computed from a fixture event store, and refusal without the password."""

import json
import sqlite3
from unittest.mock import patch

from api.config import from_environment
from api.dashboard import PASSWORD_HEADER
from api.events import EventStore
from tests.test_api import ApiCase, FakeAssistant

PASSWORD = "test-dashboard-password"


class DashboardCase(ApiCase):
    def setUp(self):
        super().setUp()
        self.store = self.folder / "events.sqlite3"

    def client(self, **settings):
        return super().client(FakeAssistant(), event_store=self.store,
                              **{"dashboard_password": PASSWORD, **settings})

    def add(self, at, visitor, outcome="cited_answer", event="question", cost=None, by_model=None, unpriced=None):
        """One fixture event: the store's own schema, written directly so each row has a chosen time."""
        EventStore(self.store)
        with sqlite3.connect(self.store) as db:
            db.execute("INSERT INTO events (event, at, visitor, outcome, cost_usd, cost_by_model, unpriced_calls) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (event, at, visitor, outcome, cost, json.dumps(by_model) if by_model else None, unpriced))

    def dashboard(self, client, password=PASSWORD):
        response = client.get("/api/dashboard", headers={PASSWORD_HEADER: password})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


class RefusalTests(DashboardCase):
    def test_without_the_password_the_dashboard_is_refused(self):
        response = self.client().get("/api/dashboard")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("days", response.json())

    def test_a_wrong_password_is_refused(self):
        response = self.client().get("/api/dashboard", headers={PASSWORD_HEADER: "guess"})
        self.assertEqual(response.status_code, 401)

    def test_when_no_password_is_set_every_request_is_refused_even_an_empty_one(self):
        client = self.client(dashboard_password=None)
        for password in ("", PASSWORD):
            self.assertEqual(client.get("/api/dashboard", headers={PASSWORD_HEADER: password}).status_code, 401)

    def test_the_password_in_the_query_string_is_not_accepted(self):
        response = self.client().get("/api/dashboard", params={"password": PASSWORD})
        self.assertEqual(response.status_code, 401)

    def test_the_right_password_opens_it(self):
        self.assertIn("days", self.dashboard(self.client()))


class LockoutTests(DashboardCase):
    """Five wrong passwords within ten minutes lock the dashboard for ten minutes, for everyone (Karim's default,
    2026-12-14): a guesser who changes address gains nothing."""

    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.enterContext(patch("api.dashboard.monotonic", lambda: self.now))

    def guess(self, client, password="guess", path="/api/dashboard"):
        return client.get(path, headers={PASSWORD_HEADER: password})

    def test_five_wrong_passwords_lock_out_even_the_right_one_until_ten_minutes_pass(self):
        client = self.client()
        for _ in range(4):
            self.assertEqual(self.guess(client).status_code, 401)
        with self.assertLogs("api.dashboard", "WARNING") as logs:
            self.assertEqual(self.guess(client).status_code, 401)
            self.assertEqual(self.guess(client, PASSWORD).status_code, 429)
            self.assertEqual(self.guess(client, PASSWORD, "/api/dashboard/feedback/export").status_code, 429)
        # The lockout is logged once, without the password tried or anyone's address.
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("guess", logs.output[0])
        self.assertNotIn("testclient", logs.output[0])
        self.now += 9 * 60
        self.assertEqual(self.guess(client, PASSWORD).status_code, 429)
        self.now += 61
        self.assertIn("days", self.dashboard(client))

    def test_wrong_passwords_spread_over_more_than_ten_minutes_do_not_lock_it(self):
        client = self.client()
        for _ in range(4):
            self.guess(client)
        self.now += 10 * 60 + 1
        self.assertEqual(self.guess(client).status_code, 401)
        self.assertIn("days", self.dashboard(client))

    def test_a_request_without_a_password_is_not_counted_as_a_guess(self):
        client = self.client()
        for _ in range(6):
            self.assertEqual(client.get("/api/dashboard").status_code, 401)
        self.assertIn("days", self.dashboard(client))


class FigureTests(DashboardCase):
    def add_fixture_week(self):
        # 10 Dec: A asks twice, B once. 11 Dec: A again (returning), C's run errors. 12 Dec: nobody.
        # 13 Dec: B and C return, D is capped (a question turned away still counts as asked).
        for at, visitor, outcome in [
                ("2026-12-10T09:00:00+00:00", "A", "cited_answer"), ("2026-12-10T23:59:59+00:00", "A", "refusal"),
                ("2026-12-10T12:00:00+00:00", "B", "cited_answer"),
                ("2026-12-11T00:00:00+00:00", "A", "evidence_gap"), ("2026-12-11T08:00:00+00:00", "C", "error"),
                ("2026-12-13T10:00:00+00:00", "B", "cited_answer"), ("2026-12-13T11:00:00+00:00", "C", "cited_answer"),
                ("2026-12-13T12:00:00+00:00", "D", "capped")]:
            self.add(at, visitor, outcome, event="error" if outcome == "error" else "question")

    def test_questions_visitors_and_returning_visitors_per_day_match_a_hand_count(self):
        self.add_fixture_week()
        days = self.dashboard(self.client())["days"]
        self.assertEqual([(d["day"], d["questions"], d["visitors"], d["returning_visitors"]) for d in days],
                         [("2026-12-10", 3, 2, 0), ("2026-12-11", 2, 2, 1),
                          ("2026-12-12", 0, 0, 0), ("2026-12-13", 3, 3, 2)])

    def test_an_empty_store_shows_no_days(self):
        self.assertEqual(self.dashboard(self.client())["days"], [])

    def test_outcomes_are_counted_per_day_for_every_outcome_kind(self):
        self.add_fixture_week()
        dashboard = self.dashboard(self.client())
        self.assertEqual(dashboard["outcome_kinds"], ["cited_answer", "evidence_gap", "refusal", "citation_failure",
                                                      "out_of_scope", "clarify", "capped", "error"])
        zero = dict.fromkeys(dashboard["outcome_kinds"], 0)
        self.assertEqual([d["outcomes"] for d in dashboard["days"]],
                         [{**zero, "cited_answer": 2, "refusal": 1}, {**zero, "evidence_gap": 1, "error": 1},
                          zero, {**zero, "cited_answer": 2, "capped": 1}])


class MoneyTests(DashboardCase):
    def add_fixture_spend(self):
        # 12 Dec: one answer. 13 Dec: two answers (one call unpriced), a capped question and an error with no run.
        self.add("2026-12-12T09:00:00+00:00", "A", cost=0.004, by_model={"gpt-6-luna": 0.003, "rerank-v5.0-pro": 0.001},
                 unpriced=0)
        self.add("2026-12-13T09:00:00+00:00", "A", cost=0.002, by_model={"gpt-6-luna": 0.002}, unpriced=0)
        self.add("2026-12-13T10:00:00+00:00", "B", "refusal", cost=0.006,
                 by_model={"gpt-6-luna": 0.005, "rerank-v5.0-pro": 0.001}, unpriced=1)
        self.add("2026-12-13T11:00:00+00:00", "C", "capped")
        self.add("2026-12-13T12:00:00+00:00", "D", "error", event="error")

    def test_spend_cost_per_question_and_spend_by_model_per_day_match_a_hand_count(self):
        self.add_fixture_spend()
        days = self.dashboard(self.client())["days"]
        self.assertEqual([(d["day"], d["spend_usd"], d["questions_costed"], d["cost_per_question_usd"],
                           d["spend_by_model"], d["unpriced_calls"]) for d in days],
                         [("2026-12-12", 0.004, 1, 0.004, {"gpt-6-luna": 0.003, "rerank-v5.0-pro": 0.001}, 0),
                          # A capped question and a run that raised cost nothing and are not averaged in.
                          ("2026-12-13", 0.008, 2, 0.004, {"gpt-6-luna": 0.007, "rerank-v5.0-pro": 0.001}, 1)])

    def test_today_is_the_current_utc_day_even_before_its_first_question(self):
        self.add_fixture_spend()
        client = self.client()
        with patch("api.dashboard.utc_today", return_value="2026-12-13"):
            self.assertEqual(self.dashboard(client)["today"]["spend_usd"], 0.008)
        with patch("api.dashboard.utc_today", return_value="2026-12-14"):
            today = self.dashboard(client)["today"]
        self.assertEqual((today["day"], today["spend_usd"], today["cost_per_question_usd"], today["spend_by_model"]),
                         ("2026-12-14", 0, None, {}))


class ReadOnlyTests(DashboardCase):
    def test_the_dashboard_reads_a_store_it_has_no_permission_to_write_and_leaves_it_unchanged(self):
        client = self.client()
        self.add("2026-12-10T09:00:00+00:00", "A")
        before = self.store.read_bytes()
        self.store.chmod(0o444)
        self.addCleanup(self.store.chmod, 0o644)
        self.assertEqual(self.dashboard(client)["days"][0]["questions"], 1)
        self.assertEqual(self.store.read_bytes(), before)

    def test_no_dashboard_request_can_write(self):
        client = self.client()
        for method in ("post", "put", "patch", "delete"):
            response = client.request(method, "/api/dashboard", headers={PASSWORD_HEADER: PASSWORD})
            self.assertEqual(response.status_code, 405, method)


class SettingTests(DashboardCase):
    def test_the_password_comes_from_the_environment_and_is_kept_out_of_the_settings_repr(self):
        settings = from_environment({"RAG_API_DASHBOARD_PASSWORD": PASSWORD})
        self.assertEqual(settings.dashboard_password, PASSWORD)
        self.assertNotIn(PASSWORD, repr(settings))


class McpFigureTests(DashboardCase):
    def add_call(self, at, caller, kind, outcome, cost=None):
        EventStore(self.store)
        with sqlite3.connect(self.store) as db:
            db.execute("INSERT INTO mcp_calls (at, caller, kind, outcome, seconds, cost_usd) VALUES (?, ?, ?, ?, 0.5, ?)",
                       (at, caller, kind, outcome, cost))

    def test_mcp_calls_are_their_own_line_and_site_figures_do_not_count_them(self):
        self.add("2026-12-10T09:00:00+00:00", "visitor-a", cost=0.01, by_model={"m": 0.01})
        self.add_call("2026-12-10T10:00:00+00:00", "caller-a", "search", "served", 0.002)
        self.add_call("2026-12-10T10:01:00+00:00", "caller-a", "search", "capped")
        self.add_call("2026-12-10T11:00:00+00:00", "caller-b", "publishers", "served")
        self.add_call("2026-12-12T08:00:00+00:00", "caller-b", "search", "screened")
        self.add_call("2026-12-12T08:30:00+00:00", "caller-c", "search", "error", 0.0002)
        figures = self.dashboard(self.client())
        zero = {"served": 0, "screened": 0, "capped": 0, "error": 0}
        self.assertEqual(figures["mcp"], {"kinds": ["search", "publishers", "expansion"],
                                          "outcome_kinds": ["served", "screened", "capped", "error"], "days": [
            {"day": "2026-12-10", "calls": 3, "callers": 2, "by_kind": {"search": 2, "publishers": 1, "expansion": 0},
             "outcomes": {**zero, "served": 2, "capped": 1}, "refusals": 1, "spend_usd": 0.002},
            {"day": "2026-12-11", "calls": 0, "callers": 0, "by_kind": {"search": 0, "publishers": 0, "expansion": 0},
             "outcomes": zero, "refusals": 0, "spend_usd": 0.0},
            {"day": "2026-12-12", "calls": 2, "callers": 2, "by_kind": {"search": 2, "publishers": 0, "expansion": 0},
             "outcomes": {**zero, "screened": 1, "error": 1}, "refusals": 1, "spend_usd": 0.0002}]})
        # The site's own figures are the one question.
        self.assertEqual([(day["day"], day["questions"], day["spend_usd"]) for day in figures["days"]],
                         [("2026-12-10", 1, 0.01)])
