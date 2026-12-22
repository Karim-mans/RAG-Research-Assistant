"""The nights after the archive is restored from a night's copy: the real run with fake collectors
(tests/test_daily_run.py). The restore script itself is in tests/test_aws_backup.py."""

from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from scripts.daily.checks import RESTORED
from scripts.deploy import bundle
from tests import test_daily_run
from tests.test_daily_run import article, step


class RestoredArchiveTests(unittest.TestCase):
    """The archive is put back from the copy a night took, as deploy/aws/server/restore-archive.sh does, while the
    served index keeps what was collected after that copy."""

    setUp = test_daily_run.DailyRunTest.setUp
    steps = test_daily_run.DailyRunTest.steps
    run_daily = test_daily_run.DailyRunTest.run_daily
    no_waiting = test_daily_run.DailyRunTest.no_waiting

    def article(self, day, slug, text):
        doc = article(day, slug, text)
        doc["metadata"]["document_id"] = f"eia_news:{slug}"  # as the real collector names it, one per article
        return doc

    def restored(self, *collected_again, note=True):
        """Two nights, then the archive as it was before the second; the next night collects these, in this order."""
        first, second = date(2026, 12, 14), date(2026, 12, 15)
        self.collectors.articles = [self.article(first, "1", "Henry Hub prices rose.")]
        self.assertEqual(self.run_daily(first)["status"], "succeeded")
        self.collectors.articles = [self.article(second, "2", "Brent prices fell after the meeting.")]
        night = self.run_daily(second)
        self.assertEqual(night["status"], "succeeded")
        self.paths.archive.write_bytes((self.paths.backups / step(night, "backup")["detail"]["file"]).read_bytes())
        if note:
            (self.paths.bundle_root / RESTORED).write_text("2026-12-15\n")
        self.collectors.articles = list(collected_again)
        return date(2026, 12, 16)

    def newer(self):
        return self.article(date(2026, 12, 16), "3", "Coal stocks grew in November.")

    def again(self):
        return self.article(date(2026, 12, 15), "2", "Brent prices fell after the meeting.")

    def served_texts(self):
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            return " ".join(row[0] for row in db.execute("SELECT text FROM passages"))

    def test_without_the_note_a_document_collected_again_under_another_number_stops_every_night(self):
        day = self.restored(self.newer(), self.again(), note=False)
        for _ in range(2):
            self.assertEqual(step(self.run_daily(day), "check")["failed_check"], "existing_passages")

    def test_the_night_after_a_restore_serves_its_index_and_later_ones_are_compared_as_before(self):
        day = self.restored(self.newer(), self.again())
        record = self.run_daily(day)
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertEqual(step(record, "check")["detail"]["restored_archive"]["gone"], 0)
        self.assertNotIn("notice", step(record, "check")["detail"])
        for text in ("Henry Hub", "Brent", "Coal stocks"):
            self.assertIn(text, self.served_texts())
        self.assertFalse((self.paths.bundle_root / RESTORED).exists())
        after = self.run_daily(date(2026, 12, 17))
        self.assertEqual(after["status"], "succeeded")
        self.assertEqual(step(after, "check")["detail"]["existing_passages"], {"compared": 3})

    def test_texts_that_cannot_be_collected_again_are_left_out_and_reported(self):
        record = self.run_daily(self.restored(self.newer()))
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertIn("1 passages of the index served until now are not in the new one",
                      step(record, "check")["detail"]["notice"])
        self.assertNotIn("Brent", self.served_texts())
        store = bundle.served(self.paths.bundle_root).chroma_dir  # nor in the files of the vector store it serves
        for file in filter(Path.is_file, store.rglob("*")):
            self.assertNotIn(b"Brent prices", file.read_bytes(), file)

    def test_while_a_source_cannot_be_read_the_served_index_stays_until_a_night_that_reads_them_all(self):
        day = self.restored(self.newer(), self.again())
        self.collectors.fail = "eia_news"
        record = self.run_daily(day)
        self.assertEqual(record["status"], "failed")
        self.assertIn("tonight eia_news could not", step(record, "check")["error"])
        self.assertIn("Brent", self.served_texts())
        self.collectors.fail = None
        self.assertEqual(self.run_daily(day)["status"], "succeeded")
        self.assertIn("Brent", self.served_texts())

    def test_a_night_that_fails_after_the_check_keeps_the_note(self):
        day = self.restored(self.newer(), self.again())
        with patch.object(bundle, "stage", side_effect=OSError("no disk space")):
            self.assertEqual(self.run_daily(day)["status"], "failed")
        self.assertTrue((self.paths.bundle_root / RESTORED).exists())
        self.assertEqual(self.run_daily(day)["status"], "succeeded")


if __name__ == "__main__":
    unittest.main()
