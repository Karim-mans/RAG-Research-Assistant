"""The Mac's backfill command and the spike check. The dry run reads a copy of GDELT's real list of files, as saved on
2026-12-20 (tests/fixtures/gdelt/daily/filesizes); downloads are faked with the real excerpt of 9 December 2026."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
import io
from pathlib import Path
import shutil
import tempfile
import unittest

from scripts.news_attention import backfill, history, spikes

FIXTURES = Path(__file__).parent / "fixtures" / "gdelt" / "daily"
LISTING = (FIXTURES / "filesizes").read_text()
EXCERPT = FIXTURES / "20261209-excerpt.gkg.csv.zip"
NOW = "2026-12-21T12:00:00+00:00"


class Downloads:
    def __init__(self):
        self.asked = []

    def __call__(self, day, path):
        self.asked.append(day)
        shutil.copyfile(EXCERPT, path)


class BackfillTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.folder / "news-attention.json"
        self.downloads = Downloads()

    def command(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = backfill.main(list(argv), read_listing=lambda: LISTING, fetch=self.downloads,
                                 sleep=lambda seconds: None)
        return code, out.getvalue()

    def test_the_dry_run_of_two_years_counts_the_real_files_and_downloads_nothing(self):
        code, out = self.command("--from", "2024-12-16", "--to", "2026-12-13")
        self.assertEqual(code, 0)
        # Figures from GDELT's list itself, added up with awk: 710 files, 21,621,966,916 bytes, the largest 43,855,285.
        self.assertIn("710 files to read, 21.62 GB, the largest 43.9 MB", out)
        self.assertIn("Not in GDELT's list, so their weeks will be missing: 2025-06-14 to 2025-07-01 (18 days)", out)
        self.assertIn("Nothing was downloaded", out)
        self.assertEqual(self.downloads.asked, [])
        self.assertFalse(self.file.exists())

    def test_downloading_needs_a_size_limit_and_a_file(self):
        for argv in (["--download", "--file", str(self.file)], ["--download", "--max-gb", "1"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                backfill.main(["--from", "2026-12-07", "--to", "2026-12-13", *argv], read_listing=lambda: LISTING,
                              fetch=self.downloads, sleep=lambda seconds: None)
        self.assertEqual(self.downloads.asked, [])

    def test_it_stops_before_the_file_that_would_pass_the_limit_then_resumes_and_marks_its_weeks(self):
        # GDELT's list: 7 to 9 December are 88.9 MB together, and 10 December's 30.9 MB would pass 0.1 GB.
        code, out = self.command("--from", "2026-12-07", "--to", "2026-12-13", "--download", "--max-gb", "0.1",
                                 "--file", str(self.file))
        self.assertEqual(code, 0)
        self.assertEqual(self.downloads.asked, [date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9)])
        self.assertIn("Stopped before 2026-12-10", out)
        self.command("--from", "2026-12-07", "--to", "2026-12-13", "--download", "--max-gb", "1",
                     "--file", str(self.file))
        self.assertEqual(len(self.downloads.asked), 7)  # the days already saved are skipped
        saved = history.current(history.load(self.file))
        week = saved["weeks"]["oil"]["2026-12-07"][-1]
        self.assertTrue(week["backfilled"])
        self.assertEqual(week["attention"], 24.7059)
        self.assertTrue(all(day["backfilled"] for day in saved["days"].values()))

    def test_days_missing_from_gdelts_list_are_saved_as_missing_without_a_request(self):
        self.command("--from", "2025-06-09", "--to", "2025-06-15", "--download", "--max-gb", "1",
                     "--file", str(self.file))
        self.assertEqual(self.downloads.asked, [date(2025, 6, 9) + timedelta(days=n) for n in range(5)])
        week = history.current(history.load(self.file))["weeks"]["gas"]["2025-06-09"][-1]
        self.assertIn("2025-06-14: not in GDELT's list of files", week["attention_missing"])


class SpikeTests(unittest.TestCase):
    def test_the_largest_weeks_are_listed_with_known_events_near_them(self):
        saved = history.empty()
        stored = history.current(saved)
        week = {"stories": 1000, "topic_stories": 10, "attention": 1.0, "attention_missing": None, "prices": 5,
                "movement": None, "movement_missing": "x", "complete": False, "backfilled": True,
                "made_at": NOW, "revised": False}
        stored["weeks"]["oil"] = {
            "2025-05-12": [dict(week)],
            "2025-06-09": [{**week, "attention": 2.5, "topic_stories": 25}],  # Israel strikes Iran, 13 June 2025
            "2025-06-16": [{**week, "attention": None, "attention_missing": "2025-06-16: not in GDELT's list"}],
        }
        out = spikes.report(saved, top=2)
        lines = out.splitlines()
        first = lines.index(next(line for line in lines if line.startswith("Oil: the largest weeks by attention")))
        self.assertIn("2025-06-09 to 2025-06-15", lines[first + 1])
        self.assertIn("2.50%", lines[first + 1])
        self.assertIn("near: Israel strikes Iran (2025-06-13)", lines[first + 1])
        self.assertIn("2025-05-12 to 2025-05-18", lines[first + 2])
        self.assertIn("no known event near", lines[first + 2])
        self.assertIn("Only the 2 weeks with a news figure in the file are covered", out)
        self.assertIn("1 missing", out)
        self.assertIn("Gas: no week with a news figure", out)


if __name__ == "__main__":
    unittest.main()
