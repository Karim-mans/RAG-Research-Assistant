"""The nightly news-attention step with a fake downloader that copies the real excerpt of GDELT's file for 9 December
2026 (tests/fixtures/gdelt/daily): off unless switched on, the days it reads, and that nothing it meets stops the run.
One test is a whole night of the real run with fake collectors (tests/test_daily_run.py)."""

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.daily import cli, run as daily
from scripts.news_attention import history, meter
from tests import test_daily_run
from tests.test_daily_run import step

EXCERPT = Path(__file__).parent / "fixtures" / "gdelt" / "daily" / "20261209-excerpt.gkg.csv.zip"
NIGHT = date(2026, 12, 22)  # a Tuesday: GDELT's files reach Sunday 20 December by then


class Downloader:
    """GDELT in a test: each day's file is the excerpt, unless the day is set to fail."""

    def __init__(self, failing=()):
        self.asked, self.failing = [], set(failing)

    def __call__(self, day, path):
        self.asked.append(day)
        if day in self.failing:
            raise HTTPError("https://data.gdeltproject.org/gkg/", 404, "Not Found", {}, None)
        shutil.copyfile(EXCERPT, path)


def days(first, last):
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


class NewsStepTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = root / "eia.sqlite3"
        sqlite3.connect(archive).close()
        self.paths = daily.Paths(archive, root / "chroma", root / "served", root / "public")
        self.file = self.paths.bundle_root / history.FILE

    def step(self, downloader, *, on=True, today=NIGHT):
        steps = daily.Steps(self.paths, spend_cap=1.0, today=today, news_attention=on)
        steps.fetch_news_file, steps.news_sleep = downloader, lambda seconds: None
        return steps.news_attention()

    def test_it_is_off_unless_switched_on(self):
        downloader = Downloader()
        steps = daily.Steps(self.paths, spend_cap=1.0, today=NIGHT)
        steps.fetch_news_file = downloader
        self.assertEqual(steps.news_attention(), {"skipped": "switched off (RAG_DAILY_NEWS_ATTENTION is not on)"})
        self.assertEqual(downloader.asked, [])
        self.assertFalse(self.file.exists())

    def test_the_setting_must_say_on(self):
        for value, expected in (("on", True), (" ON ", True), ("off", False), ("", False), ("yes", False)):
            with self.subTest(value=value):
                self.assertIs(cli.switched_on(value), expected)

    def test_a_first_night_reads_the_last_complete_week_then_earlier_days_ten_files_at_most(self):
        downloader = Downloader()
        detail = self.step(downloader)
        self.assertEqual(downloader.asked, days(date(2026, 12, 14), date(2026, 12, 20))
                         + days(date(2026, 12, 7), date(2026, 12, 9)))
        self.assertEqual(detail["read"], 10)
        saved = history.current(history.load(self.file))
        self.assertEqual(saved["days"]["2026-12-14"]["stories"], 170)
        week = saved["weeks"]["oil"]["2026-12-14"][-1]
        self.assertEqual((week["attention"], week["movement"]), (24.7059, None))  # 42 of 170 stories, no prices yet
        self.assertNotIn("notice", detail)

    def test_later_nights_retry_missing_days_of_the_last_four_weeks_only(self):
        self.step(Downloader(failing={date(2026, 12, 16)}))
        retried = Downloader()
        self.step(retried)  # 19 days of the four weeks are unread: the newest week's first, ten at most
        self.assertEqual(retried.asked, [date(2026, 12, 16)] + days(date(2026, 12, 10), date(2026, 12, 13))
                         + days(date(2026, 11, 30), date(2026, 12, 4)))
        downloader = Downloader()
        self.step(downloader, today=NIGHT + timedelta(days=7))
        # 23 to 29 November, never read, are now more than four weeks back
        self.assertEqual(downloader.asked, days(date(2026, 12, 21), date(2026, 12, 27))
                         + [date(2026, 12, 5), date(2026, 12, 6)])

    def test_a_file_that_fails_is_a_notice_and_its_week_is_missing_never_zero(self):
        detail = self.step(Downloader(failing={date(2026, 12, 16)}))
        self.assertIn("2026-12-16", detail["notice"])
        self.assertIn("HTTP Error 404", detail["notice"])
        week = history.current(history.load(self.file))["weeks"]["gas"]["2026-12-14"][-1]
        self.assertIsNone(week["attention"])
        self.assertIn("2026-12-16: HTTPError", week["attention_missing"])

    def test_anything_else_that_goes_wrong_is_a_notice_and_the_step_still_ends_ok(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("not json")
        entry = {"step": "news_attention", "error": daily.KILLED}
        steps = daily.Steps(self.paths, spend_cap=1.0, today=NIGHT, news_attention=True)
        steps.fetch_news_file, steps.news_sleep = Downloader(), lambda seconds: None
        daily.run_step(steps.news_attention, entry)
        self.assertEqual(entry["outcome"], "ok")
        self.assertIn("News attention was not updated", entry["detail"]["notice"])
        self.assertEqual(self.file.read_text(), "not json")  # an unreadable file is left for Karim, not overwritten

    def test_days_read_are_kept_even_if_the_prices_cannot_be_read(self):
        self.paths.archive.unlink()
        detail = self.step(Downloader())
        self.assertIn("News attention was not updated", detail["notice"])
        self.assertEqual(len(history.current(history.load(self.file))["days"]), 10)

    def test_a_file_left_by_a_killed_run_is_removed(self):
        self.file.parent.mkdir(parents=True)
        leftover = self.file.parent / ".gdelt-killed.zip"
        leftover.write_bytes(b"part of a file")
        self.step(Downloader())
        self.assertEqual(sorted(path.name for path in self.file.parent.iterdir()), [".publish.lock", history.FILE, meter.DECISION])

    def test_prices_come_from_the_archive_without_writing_to_it(self):
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("CREATE TABLE latest_observations (series_id TEXT, observed_on TEXT, frequency TEXT, "
                       "value REAL, request TEXT)")
            db.executemany("INSERT INTO latest_observations VALUES ('BREPUUS', ?, 'daily', ?, 'r')",
                           [(day.isoformat(), 60.0 + n) for n, day in enumerate(days(date(2026, 12, 7),
                                                                                      date(2026, 12, 18)))])
        before = self.paths.archive.read_bytes()
        self.step(Downloader())
        self.step(Downloader())
        week = history.current(history.load(self.file))["weeks"]["oil"]["2026-12-14"][-1]
        self.assertEqual(week["movement"]["direction"], "rose")
        self.assertEqual(self.paths.archive.read_bytes(), before)

    def test_the_meter_is_published_after_the_night_and_says_when_the_files_were_looked_for(self):
        self.step(Downloader())
        published = json.loads((self.paths.public / meter.FILE).read_text())
        self.assertEqual(published["topics"]["oil"], {"series": "BREPUUS", "state": "waiting", "complete_weeks": 0,
                                                      "needed": 13})  # one week read, with no prices yet
        self.assertEqual(published["checked_at"], history.load(self.file)["checked_at"])

    def test_each_night_sets_the_meter_by_the_setting_off_on_and_off_again(self):
        meter_file = self.paths.public / meter.FILE
        self.step(Downloader(), on=False)
        self.assertEqual(json.loads(meter_file.read_text())["topics"], {})  # never switched on
        self.assertFalse(meter.switched_on(self.paths.bundle_root))
        self.step(Downloader())
        self.assertEqual(list(json.loads(meter_file.read_text())["topics"]), ["gas", "oil"])
        self.assertTrue(meter.switched_on(self.paths.bundle_root))
        downloader = Downloader()
        self.assertEqual(self.step(downloader, on=False), {"skipped": "switched off (RAG_DAILY_NEWS_ATTENTION is not on)"})
        self.assertEqual(downloader.asked, [])
        self.assertEqual(json.loads(meter_file.read_text()), {"format": "news-meter/1", "checked_at": None, "topics": {}})
        self.assertFalse(meter.switched_on(self.paths.bundle_root))  # so a start or a rollback publishes none either
        self.assertTrue(self.file.exists())  # the history stays

    def test_a_meter_that_cannot_be_published_is_a_notice_and_the_night_is_kept(self):
        with patch("scripts.news_attention.meter.publish", side_effect=OSError("disk full")):
            entry = {"step": "news_attention", "error": daily.KILLED}
            steps = daily.Steps(self.paths, spend_cap=1.0, today=NIGHT, news_attention=True)
            steps.fetch_news_file, steps.news_sleep = Downloader(failing={date(2026, 12, 16)}), lambda seconds: None
            daily.run_step(steps.news_attention, entry)
        self.assertEqual(entry["outcome"], "ok")
        self.assertEqual(entry["detail"]["read"], 9)
        self.assertIn("2026-12-16", entry["detail"]["notice"])
        self.assertIn("The news meter was not published (OSError: disk full).", entry["detail"]["notice"])
        self.assertEqual(len(history.current(history.load(self.file))["days"]), 10)


class NightTests(test_daily_run.DailyRunTest):
    def test_a_night_with_every_file_failing_still_succeeds(self):
        record = self.run_daily(reads_news_attention=True, fetch_news_file=Downloader(failing=set(days(
            date(2026, 11, 1), date(2026, 12, 31)))), news_sleep=lambda seconds: None)
        self.assertEqual(record["status"], "succeeded", [s for s in record["steps"] if s["outcome"] != "ok"])
        self.assertEqual(step(record, "news_attention")["outcome"], "ok")
        self.assertIn("not read", step(record, "news_attention")["detail"]["notice"])
        steps = [entry["step"] for entry in record["steps"]]
        self.assertEqual(steps.index("news_attention"), steps.index("headlines") + 1)

    def test_a_night_whose_meter_cannot_be_worked_out_still_succeeds(self):
        with patch("scripts.news_attention.meter.topics", side_effect=RuntimeError("a bug")):
            record = self.run_daily(reads_news_attention=True, fetch_news_file=Downloader(),
                                    news_sleep=lambda seconds: None)
        self.assertEqual(record["status"], "succeeded", [s for s in record["steps"] if s["outcome"] != "ok"])
        self.assertIn("The news meter was not published (RuntimeError: a bug).",
                      step(record, "news_attention")["detail"]["notice"])


# Only the night above: the run itself is tested in tests/test_daily_run.py.
for _name in dir(test_daily_run.DailyRunTest):
    if _name.startswith("test_"):
        setattr(NightTests, _name, None)


if __name__ == "__main__":
    unittest.main()
