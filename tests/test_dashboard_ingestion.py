"""The dashboard's ingestion section, offline: the daily run's own rows, written by its report step, read back as the
last run, what it added per source, and recent failures."""

from datetime import UTC, datetime, timedelta
import sqlite3

from api.events import read_only_freshness
from scripts.daily.report import SCHEMA, IngestionRuns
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

    def test_the_last_measured_runs_are_listed_newest_first_with_what_each_step_took(self):
        machine = {"memory_bytes": 2_000_000_000, "swap_bytes": 4_000_000_000}
        backup = {"step": "backup", "outcome": "ok", "seconds": 4.2, "peak_memory_bytes": 300_000_000,
                  "peak_swap_bytes": None, "least_free_bytes": 5_000_000_000, "unread": {"peak_swap_bytes": "no figure"}}
        for day in range(1, 9):
            run = record("succeeded", [{**backup, "detail": {"file": "copy"}}], version=f"daily-{day}", machine=machine)
            IngestionRuns(self.store).add(run)
        IngestionRuns(self.store).add({"status": "busy", "error": "Another run holds the archive."})
        ingestion = self.ingestion()
        self.assertEqual([run["version"] for run in ingestion["measured_runs"]], [f"daily-{day}" for day in (8, 7, 6, 5, 4)])
        self.assertEqual(ingestion["measured_runs"][0], {"version": "daily-8", "started_at": "2026-12-14T03:00:00+00:00",
                                                "status": "succeeded", "machine": machine, "steps": [backup]})

    def test_a_store_from_before_the_measurements_still_shows_its_runs(self):
        with sqlite3.connect(self.store) as db:
            db.execute(SCHEMA.replace("    measurements TEXT,", ""))
            db.execute("INSERT INTO ingestion_runs (version, started_at, status) "
                       "VALUES ('daily-old', '2026-12-14T03:00:00+00:00', 'succeeded')")
        db.close()
        ingestion = self.ingestion()
        self.assertEqual((ingestion["last"]["version"], ingestion["measured_runs"]), ("daily-old", []))

    def test_a_killed_run_shows_where_it_stopped_and_the_public_page_calls_it_interrupted(self):
        IngestionRuns(self.store).add(SUCCEEDED)
        IngestionRuns(self.store).add({**record("interrupted", [{"step": "embed", "outcome": "interrupted"}],
                                                version="daily-20261215T030000Z"), "ended_at": None})
        ingestion = self.ingestion()
        self.assertEqual((ingestion["last"]["status"], ingestion["last"]["step"]), ("interrupted", "embed"))
        self.assertEqual(ingestion["measured_runs"][0]["status"], "interrupted")
        last_run, _ = read_only_freshness(self.store)
        self.assertEqual(last_run, {"day": "2026-12-14", "finished_at": None, "status": "interrupted"})

    def test_a_run_still_going_leaves_the_public_freshness_alone(self):
        IngestionRuns(self.store).add(SUCCEEDED)
        IngestionRuns(self.store).add({**record("interrupted", [{"step": "embed", "outcome": "interrupted"}],
                                                version="daily-20261215T030000Z"), "ended_at": None,
                                       "started_at": (datetime.now(UTC) - timedelta(hours=3)).isoformat()})
        last_run, _ = read_only_freshness(self.store)
        self.assertEqual((last_run["status"], last_run["finished_at"]), ("succeeded", "2026-12-14T03:04:10+00:00"))

    def test_with_no_runs_recorded_there_is_no_last_run(self):
        self.assertEqual(self.ingestion(), {"last": None, "failures": [], "measured_runs": []})
