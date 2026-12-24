"""The 90-day retention job, offline, on fixture stores: old question and feedback text is removed, the counts the
dashboard shows are unchanged, a second run changes nothing, and shared answers stay up."""

from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
import io
import json
import os
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from api.__main__ import main as api_main
from api.dashboard import PASSWORD_HEADER
from api.events import EventStore
from api.retention import main, reduce_old_records, run_daily
from api.store import RunStore
from tests.test_api import ApiCase, FakeAssistant, cited_run, refusal_run

PASSWORD = "test-dashboard-password"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
# Older than 90 days but on the cutoff day itself, so the row stays without its text; a day before it is rolled up.
OLD, RECENT = "2026-09-15T09:00:00+00:00", "2026-11-30T09:00:00+00:00"
ROLLED = "2026-09-01T09:00:00+00:00"


class RetentionCase(ApiCase):
    def setUp(self):
        super().setUp()
        self.events, self.runs = self.folder / "events.sqlite3", self.folder / "runs.sqlite3"
        EventStore(self.events)

    def client(self):
        return super().client(FakeAssistant(), event_store=self.events, dashboard_password=PASSWORD)

    def add_question(self, at, visitor, question, outcome="cited_answer", cost=0.004):
        with sqlite3.connect(self.events) as db:
            db.execute("INSERT INTO events (event, at, visitor, question, outcome, cost_usd, cost_by_model) "
                       "VALUES ('question', ?, ?, ?, ?, ?, ?)",
                       (at, visitor, question, outcome, cost, json.dumps({"gpt-6-luna": cost})))

    def questions(self):
        with sqlite3.connect(self.events) as db:
            return db.execute("SELECT at, question FROM events ORDER BY id").fetchall()

    def dashboard(self):
        response = self.client().get("/api/dashboard", headers={PASSWORD_HEADER: PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def reduce(self):
        return reduce_old_records(self.events, self.runs, now=NOW)


class EventTextTests(RetentionCase):
    def test_question_text_older_than_90_days_is_removed_and_newer_text_kept(self):
        self.add_question(OLD, "A", "How did US gas stocks change?")
        self.add_question(RECENT, "B", "Why did diesel rise?")
        self.reduce()
        self.assertEqual(self.questions(), [(OLD, None), (RECENT, "Why did diesel rise?")])

    def test_the_dashboards_figures_for_old_days_are_unchanged(self):
        self.add_question(ROLLED, "A", "How did US gas stocks change?")
        self.add_question(ROLLED, "B", "Why?", outcome="refusal")
        self.add_question("2026-09-02T09:00:00+00:00", "A", "And in March?", outcome="evidence_gap")
        self.add_question(OLD, "B", "And gas?")
        self.add_question(RECENT, "A", "Why did diesel rise?")
        old = lambda: [day for day in self.dashboard()["days"] if day["day"] < OLD[:10]]  # the days rolled up
        before = old()
        self.reduce()
        self.assertEqual(old(), before)

    def test_days_before_the_cutoff_keep_their_figures_but_lose_their_rows_and_visitor_ids(self):
        self.add_question(ROLLED, "A", "How did US gas stocks change?")
        self.add_question(ROLLED, "B", "Why?", outcome="refusal")
        self.add_question("2026-09-02T09:00:00+00:00", "A", "And in March?", outcome="evidence_gap")
        self.add_question(RECENT, "C", "Why did diesel rise?")
        before = self.dashboard()["days"]
        self.assertEqual(self.reduce()["days_rolled_up"], 2)
        with sqlite3.connect(self.events) as db:
            self.assertEqual(db.execute("SELECT at, visitor FROM events").fetchall(), [(RECENT, "C")])
        self.assertEqual(self.dashboard()["days"], before)
        self.assertEqual(self.reduce()["days_rolled_up"], 0)
        self.assertEqual(self.dashboard()["days"], before)

    def test_a_visitor_back_after_their_old_days_are_rolled_up_is_counted_as_new(self):
        self.add_question(ROLLED, "A", "How did US gas stocks change?")
        self.reduce()
        self.add_question(RECENT, "A", "Why did diesel rise?")
        recent = [day for day in self.dashboard()["days"] if day["day"] == RECENT[:10]]
        self.assertEqual(recent[0]["returning_visitors"], 0)

    def test_old_feedback_rows_are_counted_per_day_then_deleted(self):
        with sqlite3.connect(self.events) as db:
            db.execute("INSERT INTO feedback (at, visitor, ask_id, reason, stage, retry) "
                       "VALUES (?, 'A', 'ask-1', 'Wrong.', 'retrieval', 'retried')", (ROLLED,))
        self.add_question(ROLLED, "A", "How did US gas stocks change?")
        self.reduce()
        with sqlite3.connect(self.events) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM feedback").fetchone(), (0,))
        self.assertEqual(self.dashboard()["days"][0]["feedback"], 1)

    def test_old_daily_limit_counts_are_deleted_even_when_nobody_has_asked_since(self):
        with sqlite3.connect(self.events) as db:
            db.execute("CREATE TABLE IF NOT EXISTS visitor_days (visitor TEXT, day TEXT, questions INTEGER)")
            db.executemany("INSERT INTO visitor_days VALUES (?, ?, 1)", [("A", ROLLED[:10]), ("B", RECENT[:10])])
        self.reduce()
        with sqlite3.connect(self.events) as db:
            self.assertEqual(db.execute("SELECT visitor FROM visitor_days").fetchall(), [("B",)])

    def test_running_the_job_twice_changes_nothing_the_second_time(self):
        self.add_question(OLD, "A", "How did US gas stocks change?")
        self.assertEqual(self.reduce()["questions"], 1)
        before = self.questions()
        self.assertEqual(self.reduce()["questions"], 0)
        self.assertEqual(self.questions(), before)


class HealthCheckTests(RetentionCase):
    def test_health_checks_older_than_90_days_are_deleted_so_uptime_covers_the_last_90_days(self):
        with sqlite3.connect(self.events) as db:
            db.executemany("INSERT INTO health_checks (at, ok) VALUES (?, ?)", [(OLD, 0), (OLD, 1), (RECENT, 1)])
        self.assertEqual(self.reduce()["health_checks"], 2)
        uptime = self.dashboard()["service"]["uptime"]
        self.assertEqual((uptime["checks"], uptime["uptime"]), (1, 1.0))
        self.assertEqual(self.reduce()["health_checks"], 0)


class FeedbackTextTests(RetentionCase):
    def add_feedback(self, at, reason):
        with sqlite3.connect(self.events) as db:
            db.execute("INSERT INTO feedback (at, visitor, ask_id, run_id, question, reason, stage, retry) "
                       "VALUES (?, 'A', 'ask-1', 'run-cited', 'How did US gas stocks change?', ?, 'retrieval', "
                       "'retried')", (at, reason))

    def test_feedback_question_and_reason_older_than_90_days_are_removed_and_its_diagnosis_kept(self):
        self.add_feedback(OLD, "It ignored the March figure.")
        self.add_feedback(RECENT, "Wrong month.")
        self.assertEqual(self.reduce()["feedback"], 1)
        with sqlite3.connect(self.events) as db:
            rows = db.execute("SELECT at, question, reason, stage, retry FROM feedback ORDER BY id").fetchall()
        self.assertEqual(rows, [(OLD, None, None, "retrieval", "retried"),
                                (RECENT, "How did US gas stocks change?", "Wrong month.", "retrieval", "retried")])
        self.assertEqual(self.reduce()["feedback"], 0)


class RunStoreTests(RetentionCase):
    def add_run(self, ask_id, run, asked_at):
        store = RunStore(self.runs)
        store.start(ask_id, run.question)
        store.finish(ask_id, run)
        with sqlite3.connect(self.runs) as db:
            db.execute("UPDATE runs SET asked_at = ?, finished_at = ? WHERE id = ?", (asked_at, asked_at, ask_id))
        return store

    def test_an_old_shared_answer_still_opens_by_its_link(self):
        self.add_run("ask-cited", cited_run(), OLD)
        self.reduce()
        response = self.client().get("/api/answers/ask-cited")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["claims"][0]["statement"], "Stocks rose 5%.")

    def test_an_old_run_no_link_can_open_is_deleted_and_reads_as_unknown(self):
        self.add_run("ask-refused", refusal_run(), OLD)
        self.add_run("ask-recent", replace(refusal_run(), run_id="run-recent"), RECENT)
        self.assertEqual(self.reduce()["runs"], 1)
        client = self.client()
        self.assertEqual(client.get("/api/runs/ask-refused").status_code, 404)
        self.assertEqual(client.get("/api/runs/ask-recent").json()["status"], "finished")
        self.assertEqual(self.reduce()["runs"], 0)

    def test_an_old_answer_that_was_taken_down_is_deleted_and_a_recent_one_kept(self):
        store = self.add_run("ask-old", cited_run(), OLD)
        self.add_run("ask-recent", replace(cited_run(), run_id="run-recent"), RECENT)
        for ask_id in ("ask-old", "ask-recent"):
            store.hide(ask_id)
        self.assertEqual(self.reduce()["runs"], 1)
        self.assertIsNone(store.get("ask-old"))
        self.assertTrue(store.get("ask-recent").hidden)
        self.assertEqual(self.client().get("/api/answers/ask-old").json()["status"], "not_found")

    def test_an_old_run_still_marked_running_is_left_for_the_api_to_fail(self):
        RunStore(self.runs).start("ask-running", "How did US gas stocks change?")
        with sqlite3.connect(self.runs) as db:
            db.execute("UPDATE runs SET asked_at = ? WHERE id = 'ask-running'", (OLD,))
        self.assertEqual(self.reduce()["runs"], 0)
        self.assertEqual(RunStore(self.runs).get("ask-running").status, "running")

    def test_old_feedback_reasons_and_investigations_in_the_run_store_are_removed(self):
        store = self.add_run("ask-cited", cited_run(), OLD)
        store.start_feedback("feedback-old", "ask-cited", "It ignored the March figure.")
        store.finish_feedback("feedback-old", "no_retry", {"diagnosis": {"stage": "evaluation", "evidence": "x"}}, None)
        self.add_run("ask-recent", replace(cited_run(), run_id="run-recent"), RECENT)
        store.start_feedback("feedback-new", "ask-recent", "Wrong month.")
        with sqlite3.connect(self.runs) as db:
            db.execute("UPDATE feedback SET given_at = ? WHERE id = 'feedback-old'", (OLD,))
            db.execute("UPDATE feedback SET given_at = ? WHERE id = 'feedback-new'", (RECENT,))
        self.reduce()
        old, new = store.feedback("feedback-old"), store.feedback("feedback-new")
        self.assertEqual((old["reason"], old["investigation"], old["outcome"]), ("", None, "no_retry"))
        self.assertEqual(new["reason"], "Wrong month.")

    def test_old_investigation_folders_are_deleted(self):
        old = self.folder / "investigations" / "run-old"
        new = self.folder / "investigations" / "run-new"
        for folder in (old, new):
            folder.mkdir(parents=True)
            (folder / "answers.jsonl").write_text("{}")
        stamp = datetime.fromisoformat(OLD).timestamp()
        os.utime(old / "answers.jsonl", (stamp, stamp))
        os.utime(old, (stamp, stamp))
        RunStore(self.runs)
        self.assertEqual(self.reduce()["investigations"], 1)
        self.assertEqual(sorted(p.name for p in (self.folder / "investigations").iterdir()), ["run-new"])


class DailyTests(RetentionCase):
    def test_the_daily_loop_runs_the_job_then_waits_a_day_and_survives_a_failure(self):
        calls, waits = [], []

        class Stop:
            def wait(self, seconds):
                waits.append(seconds)
                return len(waits) == 2  # stop after the second run

        def job():
            calls.append(1)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database is locked")

        with self.assertLogs("api.retention", "ERROR") as logs:
            run_daily(job, Stop())
        self.assertEqual((len(calls), waits), (2, [86400, 86400]))
        self.assertIn("OperationalError", logs.output[0])

    def test_the_command_reduces_the_stores_named_in_the_environment_and_prints_the_counts(self):
        self.add_question(OLD, "A", "How did US gas stocks change?")
        RunStore(self.runs)
        environment = {"RAG_API_EVENT_STORE": str(self.events), "RAG_API_RUN_STORE": str(self.runs)}
        output = io.StringIO()
        # The command reads the clock: pinned to NOW, OLD is past the cutoff but on its day, so not yet rolled up.
        with patch.dict(os.environ, environment), redirect_stdout(output), \
                patch("api.retention.reduce_old_records", partial(reduce_old_records, now=NOW)):
            main([])
        self.assertEqual(json.loads(output.getvalue())["questions"], 1)
        self.assertEqual(self.questions(), [(OLD, None)])


class ServerTests(unittest.TestCase):
    def test_the_server_starts_the_daily_job_on_its_own_stores(self):
        with patch("api.__main__.uvicorn.run"), patch("api.__main__.create_app"), patch("sys.argv", ["api"]), \
                patch("api.__main__.load_dotenv"), patch("api.__main__.threading.Thread") as thread, \
                patch.dict(os.environ, {"RAG_API_RUN_STORE": "/srv/rag/runs/runs.sqlite3"}):
            api_main()
        self.assertTrue(thread.call_args.kwargs["daemon"])
        thread.return_value.start.assert_called_once()
        job, _stop = thread.call_args.kwargs["args"]
        self.assertIs(job.func, reduce_old_records)
        self.assertEqual(job.args, (Path("/srv/rag/runs/events.sqlite3"), Path("/srv/rag/runs/runs.sqlite3")))


class McpCallTests(RetentionCase):
    def add_call(self, at, caller, outcome="served", cost=0.002):
        with sqlite3.connect(self.events) as db:
            db.execute("INSERT INTO mcp_calls (at, caller, kind, outcome, seconds, cost_usd) "
                       "VALUES (?, ?, 'search', ?, 0.5, ?)", (at, caller, outcome, cost))

    def test_mcp_calls_older_than_90_days_are_kept_only_as_the_days_figures(self):
        self.add_call(ROLLED, "caller-a")
        self.add_call(ROLLED, "caller-b", "capped", None)
        self.add_call(RECENT, "caller-a")
        before = self.dashboard()["mcp"]["days"]
        self.reduce()
        with sqlite3.connect(self.events) as db:
            self.assertEqual(db.execute("SELECT at, caller FROM mcp_calls").fetchall(), [(RECENT, "caller-a")])
        after = self.dashboard()["mcp"]["days"]
        self.assertEqual(after, before)
        self.assertEqual(after[0], {"day": ROLLED[:10], "calls": 2, "callers": 2,
                                    "by_kind": {"search": 2, "publishers": 0, "expansion": 0},
                                    "outcomes": {"served": 1, "screened": 0, "capped": 1, "error": 0},
                                    "refusals": 1, "spend_usd": 0.002})
        # Running it again changes nothing.
        self.reduce()
        self.assertEqual(self.dashboard()["mcp"]["days"], before)
