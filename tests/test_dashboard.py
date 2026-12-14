"""The dashboard's API, offline: figures computed from a fixture event store, and refusal without the password."""

import sqlite3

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

    def add(self, at, visitor, outcome="cited_answer", event="question"):
        """One fixture event: the store's own schema, written directly so each row has a chosen time."""
        EventStore(self.store)
        with sqlite3.connect(self.store) as db:
            db.execute("INSERT INTO events (event, at, visitor, outcome) VALUES (?, ?, ?, ?)",
                       (event, at, visitor, outcome))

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
                                                      "out_of_scope", "capped", "error"])
        zero = dict.fromkeys(dashboard["outcome_kinds"], 0)
        self.assertEqual([d["outcomes"] for d in dashboard["days"]],
                         [{**zero, "cited_answer": 2, "refusal": 1}, {**zero, "evidence_gap": 1, "error": 1},
                          zero, {**zero, "cited_answer": 2, "capped": 1}])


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
