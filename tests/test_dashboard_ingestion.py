"""The dashboard's ingestion section, offline: the daily run's own rows, written by its report step, read back as the
last run, what it added per source, and recent failures."""

from scripts.daily.report import IngestionRuns
from tests.test_daily_report import ADDED, FAILED, SUCCEEDED, record
from tests.test_dashboard import DashboardCase


class IngestionTests(DashboardCase):
    def ingestion(self):
        return self.dashboard(self.client())["ingestion"]

    def test_a_successful_last_run_shows_what_it_added_per_source(self):
        IngestionRuns(self.store).add(FAILED)
        IngestionRuns(self.store).add(SUCCEEDED)
        last = self.ingestion()["last"]
        self.assertEqual({key: last[key] for key in ("version", "status", "step", "reason", "documents_added",
                                                     "passages_embedded", "spend_usd", "added")},
                         {"version": "daily-20261214T030000Z", "status": "succeeded", "step": None, "reason": None,
                          "documents_added": 2, "passages_embedded": 14, "spend_usd": 0.0031, "added": ADDED})
        self.assertEqual((last["started_at"], last["ended_at"]),
                         ("2026-12-14T03:00:00+00:00", "2026-12-14T03:04:10+00:00"))

    def test_a_failed_last_run_shows_the_step_and_reason_and_failures_are_listed_newest_first(self):
        IngestionRuns(self.store).add({**FAILED, "version": "daily-20261212T030000Z", "day": "2026-12-12"})
        IngestionRuns(self.store).add(SUCCEEDED)
        IngestionRuns(self.store).add(record("capped", [{"step": "embed", "outcome": "capped",
                                                         "error": "Ingestion's daily spend cap is reached."}],
                                             version="daily-20261215T030000Z", day="2026-12-15"))
        ingestion = self.ingestion()
        self.assertEqual((ingestion["last"]["status"], ingestion["last"]["step"], ingestion["last"]["reason"]),
                         ("capped", "embed", "Ingestion's daily spend cap is reached."))
        self.assertEqual([(run["version"], run["status"], run["step"]) for run in ingestion["failures"]],
                         [("daily-20261215T030000Z", "capped", "embed"),
                          ("daily-20261212T030000Z", "failed", "collect")])

    def test_a_busy_run_that_never_started_is_a_failure_but_does_not_hide_the_last_run(self):
        IngestionRuns(self.store).add(SUCCEEDED)
        IngestionRuns(self.store).add({"status": "busy", "error": "Another run holds the archive."})
        ingestion = self.ingestion()
        self.assertEqual(ingestion["last"]["version"], "daily-20261214T030000Z")
        self.assertEqual([(run["status"], run["reason"]) for run in ingestion["failures"]],
                         [("busy", "Another run holds the archive.")])

    def test_with_no_runs_recorded_there_is_no_last_run(self):
        self.assertEqual(self.ingestion(), {"last": None, "failures": []})
