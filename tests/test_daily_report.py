"""After each daily run: an alert email for a run that did not succeed, and a row for the dashboard for every run.

The sender is a fake that keeps what it was given, and the event store is a temporary file, so nothing is sent.
"""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.daily import checkout, cli, report
from scripts.ingestion.storage import ROOT

STARTED = "2026-12-14T03:00:00+00:00"
ENDED = "2026-12-14T03:04:10+00:00"
ADDED = {"eia_news": {"documents": 2, "checked": 5, "files": 0}, "bls": {"documents": 0, "checked": 1, "files": 0}}


def record(status, steps, **extra):
    return {"version": "daily-20261214T030000Z", "day": "2026-12-14", "started_at": STARTED, "ended_at": ENDED,
            "status": status, "steps": steps, "added": ADDED,
            "spend": {"cap": 0.2, "spent_earlier_today": 0.0, "dollars": 0.0031, "by_model": {}}, **extra}


SUCCEEDED = record("succeeded", [{"step": "collect", "outcome": "ok", "detail": ADDED},
                                 {"step": "embed", "outcome": "ok", "detail": {"embedded": 14, "already_embedded": 9}},
                                 {"step": "switch", "outcome": "ok", "detail": {}}],
                   coverage={"eia_news": {"latest_release": "2026-12-13", "collected_through": "2026-12-14"}})
FAILED = record("failed", [{"step": "collect", "outcome": "failed",
                            "error": "RuntimeError: Collecting bls failed: HTTPError: 503"},
                           {"step": "embed", "outcome": "not run"}])
CAPPED = record("capped", [{"step": "collect", "outcome": "ok", "detail": ADDED},
                           {"step": "embed", "outcome": "capped", "error": "Ingestion's daily spend cap is reached."}])
PARTIAL = record("partial", [{"step": "collect", "outcome": "partial", "detail": ADDED,
                              "error": "Collecting ofgem failed: HTTPError: 403"},
                             {"step": "switch", "outcome": "ok", "detail": {}}],
                 coverage={"eia_news": {"latest_release": "2026-12-13", "collected_through": "2026-12-14"}})
# A status this module does not know (a later ticket's) still alerts, from the step that did not end ok.
BLOCKED = record("blocked", [{"step": "check", "outcome": "blocked", "error": "CheckFailed: passage_count fell"}])


class FakeSender:
    def __init__(self):
        self.sent = []

    def send(self, subject, body):
        self.sent.append((subject, body))


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.store = Path(self.enterContext(tempfile.TemporaryDirectory())) / "events.sqlite3"
        self.sender = FakeSender()

    def test_a_successful_run_sends_nothing(self):
        report.report(SUCCEEDED, self.sender, self.store)
        self.assertEqual(self.sender.sent, [])

    def test_a_failed_run_sends_one_email_with_the_step_the_reason_and_the_run_time(self):
        report.report(FAILED, self.sender, self.store)
        self.assertEqual(len(self.sender.sent), 1)
        subject, body = self.sender.sent[0]
        self.assertIn("failed", subject)
        self.assertIn("collect", subject)
        self.assertIn("Collecting bls failed: HTTPError: 503", body)
        self.assertIn(STARTED, body)
        self.assertIn("daily-20261214T030000Z", body)

    def test_a_capped_run_sends_one_email_naming_the_cap(self):
        report.report(CAPPED, self.sender, self.store)
        [(subject, body)] = self.sender.sent
        self.assertIn("capped", subject)
        self.assertIn("embed", subject)
        self.assertIn("spend cap is reached", body)
        self.assertIn("$0.0031", body)

    def test_every_step_that_went_wrong_is_in_the_email(self):
        both = record("partial", [{"step": "collect", "outcome": "partial", "error": "Collecting ons failed."},
                                  {"step": "check", "outcome": "partial", "error": "vector search lost a passage."}])
        _, body = report.alert(both)
        self.assertIn("Reason: Collecting ons failed.", body)
        self.assertIn("Also partial at check: vector search lost a passage.", body)

    def test_a_partial_run_alerts_and_says_the_new_index_is_served(self):
        report.report(PARTIAL, self.sender, self.store)
        [(subject, body)] = self.sender.sent
        self.assertIn("partial at collect", subject)
        self.assertIn("Collecting ofgem failed", body)
        self.assertIn("The new index is served", body)
        self.assertNotIn("previous index is still served", body)

    def test_any_status_other_than_succeeded_sends_one_email(self):
        report.report(BLOCKED, self.sender, self.store)
        [(subject, body)] = self.sender.sent
        self.assertIn("blocked", subject)
        self.assertIn("check", subject)
        self.assertIn("passage_count fell", body)

    def test_every_run_is_recorded_for_the_dashboard_with_what_it_added(self):
        for run in (SUCCEEDED, FAILED, CAPPED):
            report.report(run, self.sender, self.store)
        runs = report.IngestionRuns(self.store).runs()
        self.assertEqual([r["status"] for r in runs], ["succeeded", "failed", "capped"])
        ok, failed, capped = runs
        self.assertEqual(ok["added"], ADDED)
        self.assertEqual(ok["documents_added"], 2)
        self.assertEqual(ok["passages_embedded"], 14)
        self.assertEqual(ok["coverage"]["eia_news"]["latest_release"], "2026-12-13")
        self.assertIsNone(ok["step"])
        self.assertEqual((failed["step"], failed["reason"]), ("collect", "RuntimeError: Collecting bls failed: HTTPError: 503"))
        self.assertIsNone(failed["passages_embedded"])
        self.assertEqual(capped["step"], "embed")
        self.assertEqual(capped["spend_usd"], 0.0031)
        self.assertEqual((ok["started_at"], ok["ended_at"]), (STARTED, ENDED))

    def test_a_finished_run_replaces_the_row_it_kept_while_it_was_going(self):
        runs = report.IngestionRuns(self.store)
        for steps in (SUCCEEDED["steps"][:1], SUCCEEDED["steps"][:2]):
            runs.add({**record("interrupted", steps), "ended_at": None})
        report.report(SUCCEEDED, self.sender, self.store)
        [row] = runs.runs()
        self.assertEqual((row["status"], row["ended_at"]), ("succeeded", ENDED))

    def test_a_store_from_before_the_measurements_gains_them(self):
        with sqlite3.connect(self.store) as db:
            db.execute(report.SCHEMA.replace("    measurements TEXT,", ""))
            db.execute("INSERT INTO ingestion_runs (version, status) VALUES ('daily-old', 'succeeded')")
        self.assertNotIn("measurements", [r[1] for r in db.execute("PRAGMA table_info(ingestion_runs)")])
        db.close()
        report.report(SUCCEEDED, self.sender, self.store)
        old, new = report.IngestionRuns(self.store).runs()
        self.assertIsNone(old["measurements"])
        self.assertEqual([entry["step"] for entry in new["measurements"]["steps"]], ["collect", "embed", "switch"])

    def test_the_rows_sit_beside_the_question_events_without_touching_them(self):
        with sqlite3.connect(self.store) as db:
            db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, event TEXT NOT NULL)")
            db.execute("INSERT INTO events (event) VALUES ('question')")
        report.report(SUCCEEDED, self.sender, self.store)
        with sqlite3.connect(self.store) as db:
            self.assertEqual(db.execute("SELECT event FROM events").fetchall(), [("question",)])
        self.assertEqual(len(report.IngestionRuns(self.store).runs()), 1)

    def test_a_failed_alert_still_records_the_run_and_does_not_raise(self):
        class Broken:
            def send(self, subject, body):
                raise OSError("no route")
        with redirect_stderr(io.StringIO()) as errors:
            report.report(FAILED, Broken(), self.store)
        self.assertIn("Could not send", errors.getvalue())
        self.assertEqual(len(report.IngestionRuns(self.store).runs()), 1)

    def test_a_failed_dashboard_write_still_sends_the_alert(self):
        unwritable = Path(self.enterContext(tempfile.TemporaryDirectory()))  # a folder, not a file
        with redirect_stderr(io.StringIO()) as errors:
            report.report(FAILED, self.sender, unwritable)
        self.assertIn("Could not record", errors.getvalue())
        self.assertEqual(len(self.sender.sent), 1)

    def test_until_the_email_channel_exists_the_alert_is_written_to_standard_error(self):
        with redirect_stderr(io.StringIO()) as errors:
            report.AlertChannelNotSetUp().send("Daily ingestion failed at collect", "body text")
        self.assertIn("Daily ingestion failed at collect", errors.getvalue())
        self.assertIn("body text", errors.getvalue())


# The real command in a process of its own, killed as the kernel does when memory runs out: nothing after it runs.
KILLED_RUN = """
import os, signal, sys
from unittest.mock import patch
from scripts.daily import cli, run

def killed(steps):
    os.kill(os.getpid(), signal.SIGKILL)

with patch.object(cli, "load_dotenv"), patch.multiple(
        run.Steps, backup=lambda steps: {"file": "copy"}, collect=lambda steps: {}, summarize=killed):
    cli.main(["--bundle-root", sys.argv[1] + "/served", "--db", sys.argv[1] + "/eia.sqlite3"])
"""


class KilledRunTest(unittest.TestCase):
    def test_a_run_killed_for_memory_leaves_the_measurements_of_the_steps_before_it(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "eia.sqlite3").write_bytes(b"")
        store = folder / "events.sqlite3"
        done = subprocess.run([sys.executable, "-c", KILLED_RUN, str(folder)], cwd=ROOT, capture_output=True, check=False,
                              env={**os.environ, "OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                                   cli.EVENT_STORE_SETTING: str(store)})
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr.decode())
        (saved,) = (folder / "daily-runs").glob("*.json")
        left = json.loads(saved.read_text())
        self.assertEqual(left["status"], "interrupted")
        self.assertEqual([(entry["step"], entry["outcome"]) for entry in left["steps"]],
                         [("backup", "ok"), ("collect", "ok"), ("headlines", "ok"), ("news_attention", "ok"),
                          ("summarize", "interrupted")])
        for entry in left["steps"][:4]:
            self.assertGreater(entry["peak_memory_bytes"], 0)
            self.assertIn("seconds", entry)
        self.assertNotIn("seconds", left["steps"][4])
        # And the dashboard has the run, as one that stopped at the step it was killed in.
        [row] = report.IngestionRuns(store).runs()
        self.assertEqual((row["status"], row["step"], row["ended_at"]), ("interrupted", "summarize", None))
        self.assertIn("without a report", row["reason"])
        self.assertEqual(row["measurements"]["steps"][0]["peak_memory_bytes"], left["steps"][0]["peak_memory_bytes"])


class DailyCommandReportTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = folder / "eia.sqlite3"
        self.archive.write_bytes(b"")
        self.store = folder / "events.sqlite3"
        self.sender = FakeSender()
        self.enterContext(patch.dict("os.environ", {"OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                                                    cli.EVENT_STORE_SETTING: str(self.store)}))
        self.enterContext(patch.object(cli, "load_dotenv"))
        self.enterContext(patch.object(cli, "Steps"))
        cli.Steps.return_value.version = "daily-20261214T030000Z"

    def main(self):
        cli.main(["--bundle-root", str(self.archive.parent / "served"), "--db", str(self.archive)], sender=self.sender)

    def test_the_command_reports_each_run(self):
        self.enterContext(patch.object(cli, "run", return_value=SUCCEEDED))
        with redirect_stdout(io.StringIO()):
            self.main()
        self.assertEqual(self.sender.sent, [])
        self.assertEqual([r["status"] for r in report.IngestionRuns(self.store).runs()], ["succeeded"])

    def test_on_the_server_the_alert_is_written_for_the_server_to_email(self):
        alert = self.archive.parent / "alert.txt"
        self.enterContext(patch.dict("os.environ", {cli.ALERT_FILE_SETTING: str(alert)}))
        self.enterContext(patch.object(cli, "run", side_effect=cli.Busy("Another run is writing eia.sqlite3.")))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["--bundle-root", str(self.archive.parent / "served"), "--db", str(self.archive)])
        subject, _, body = alert.read_text().partition("\n")
        self.assertIn("busy", subject)
        self.assertIn("Another run is writing eia.sqlite3.", body)

    def test_a_run_that_finds_the_archive_busy_did_not_happen_so_it_alerts(self):
        self.enterContext(patch.object(cli, "run", side_effect=cli.Busy("Another run is writing eia.sqlite3.")))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit:
            self.main()
        self.assertEqual(exit.exception.code, 2)
        [(subject, body)] = self.sender.sent
        self.assertIn("busy", subject)
        self.assertIn("Another run is writing", body)
        [row] = report.IngestionRuns(self.store).runs()
        self.assertEqual((row["status"], row["reason"]), ("busy", "Another run is writing eia.sqlite3."))

    def test_a_run_that_crashes_partway_is_reported_with_the_steps_it_had_measured(self):
        def crash(steps, on_step):
            on_step({**record("interrupted", [{"step": "backup", "outcome": "ok", "seconds": 3.5}]), "ended_at": None})
            raise KeyboardInterrupt

        self.enterContext(patch.object(cli, "run", side_effect=crash))
        with redirect_stderr(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            self.main()
        [row] = report.IngestionRuns(self.store).runs()
        self.assertEqual((row["status"], row["started_at"]), ("interrupted", STARTED))
        self.assertIsNotNone(row["ended_at"])
        self.assertEqual(row["measurements"]["steps"], [{"step": "backup", "outcome": "ok", "seconds": 3.5}])

    def test_a_run_that_crashes_outside_its_steps_is_reported_as_interrupted(self):
        self.enterContext(patch.object(cli, "run", side_effect=KeyboardInterrupt()))
        with redirect_stderr(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            self.main()
        [(subject, _)] = self.sender.sent
        self.assertIn("interrupted", subject)
        [row] = report.IngestionRuns(self.store).runs()
        self.assertEqual((row["status"], row["version"]), ("interrupted", "daily-20261214T030000Z"))

    def test_a_status_the_command_does_not_know_does_not_exit_as_a_success(self):
        halted = {**BLOCKED, "status": "halted"}
        self.enterContext(patch.object(cli, "run", return_value=halted))
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exit:
            self.main()
        self.assertEqual(exit.exception.code, 1)
        self.assertIn("halted at check", errors.getvalue())
        self.assertEqual(len(self.sender.sent), 1)

    def test_a_stale_checkout_recorded_as_blocked_alerts_and_exits_4(self):
        blocked = record("blocked", [], error="The archive is checked out by karims-mac since 2026-12-01 without a "
                                              "check-in.", blocked_by={"holder": "karims-mac", "stale": True})
        self.enterContext(patch.object(cli, "run", return_value=blocked))
        with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as exit:
            self.main()
        self.assertEqual(exit.exception.code, 4)
        self.assertIn("did not start", errors.getvalue())
        [(subject, body)] = self.sender.sent
        self.assertIn("blocked", subject)
        self.assertIn("checked out by karims-mac", body)
        [row] = report.IngestionRuns(self.store).runs()
        self.assertEqual(row["status"], "blocked")
        self.assertIn("karims-mac", row["reason"])

    def test_a_stale_checkout_that_stops_the_run_before_any_record_still_alerts_and_exits_4(self):
        held = {"holder": "karims-mac", "checked_out_at": "2026-12-01T09:00:00+00:00"}
        self.enterContext(patch.object(cli, "run", side_effect=checkout.StaleCheckout(held)))
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit:
            self.main()
        self.assertEqual(exit.exception.code, 4)
        [(subject, body)] = self.sender.sent
        self.assertIn("blocked", subject)
        self.assertIn("karims-mac", body)
        [row] = report.IngestionRuns(self.store).runs()
        self.assertEqual((row["status"], row["version"]), ("blocked", "daily-20261214T030000Z"))

    def test_without_its_own_setting_the_event_store_sits_beside_the_api_run_store(self):
        runs = self.store.parent / "api-runs" / "runs.sqlite3"
        with patch.dict("os.environ", {"RAG_API_RUN_STORE": str(runs), cli.EVENT_STORE_SETTING: ""}):
            self.assertEqual(cli.event_store(), runs.parent / "events.sqlite3")


if __name__ == "__main__":
    unittest.main()
