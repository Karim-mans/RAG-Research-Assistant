"""HM Treasury's collected forecasts: the average, highest and lowest are kept with where they were read, and no one
forecaster's figure is, in the archive or in a published file.

tests/fixtures/collectors/hmt_forecasts/ holds the publication's listing as GOV.UK's content API gave it on 2026-12-20
(every attachment; contact addresses and page text left out) and rows cut from the real spreadsheet of averages: five
editions, with their own values, columns and encoding. The real file names no forecaster, so the tests put one in.
"""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.ingestion import cli
from scripts.ingestion.collectors import hmt_forecasts

SAMPLES = Path(__file__).parent / "fixtures" / "collectors" / "hmt_forecasts"
LISTING = "https://www.gov.uk/api/content/government/statistics/database-of-forecasts-for-the-uk-economy"
AVERAGES = ("https://assets.publishing.service.gov.uk/media/6afd6d1cbbb9d6dfe1745c42/"
            "database_of_average_forecasts_for_the_UK_economy.csv")
NAMED = b"2027,46327,46327,Example Bank,98.7654,CPI (Q4),5\r\n"


class GovUk:
    """GOV.UK's listing and the one file that may be read; anything else asked for is an error."""

    def __init__(self):
        self.listing = json.loads((SAMPLES / "listing.json").read_text())
        self.raw = (SAMPLES / "averages.csv").read_bytes()
        self.requested = []

    def __call__(self, url):
        self.requested.append(url)
        return {LISTING: json.dumps(self.listing).encode(), AVERAGES: self.raw}[url]


class HmtForecastsTest(unittest.TestCase):
    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        self.site = GovUk()
        self.enterContext(patch.object(cli, "fetch", self.site))
        self.enterContext(patch.object(hmt_forecasts, "REQUEST_INTERVAL", 0))

    def collect(self):
        with redirect_stdout(io.StringIO()):
            return cli.refresh("hmt_forecasts", None, date(2026, 12, 20), self.archive, server=True)

    def query(self, sql, *args):
        with closing(sqlite3.connect(self.archive)) as db:
            return db.execute(sql, args).fetchall()

    def test_the_average_highest_and_lowest_are_saved_by_edition_and_fourth_quarter(self):
        run = self.collect()
        # The November 2026 publication prints 3.7, 4.0 and 3.3 for 2026, and 2.8, 4.0 and 1.8 for 2027 (page 3).
        self.assertEqual(self.query("SELECT target_period, statistic, value FROM yearly_forecasts "
                                    "WHERE source_id='hmt_forecasts' AND series_id='HMT_CPI_Q4' AND edition='2026-11' "
                                    "ORDER BY 1, 2"),
                         [("2026-Q4", "average", 3.691560592), ("2026-Q4", "highest", 4.0), ("2026-Q4", "lowest", 3.3),
                          ("2027-Q4", "average", 2.7676049), ("2027-Q4", "highest", 4.0),
                          ("2027-Q4", "lowest", 1.795188564)])
        self.assertEqual(self.query("SELECT DISTINCT edition FROM yearly_forecasts ORDER BY 1"),
                         [("2010-01",), ("2018-06",), ("2019-01",), ("2026-10",), ("2026-11",)])
        self.assertEqual((run.observations, run.added), (25, 0))

    def test_each_figure_says_which_row_of_which_file_it_was_read_from(self):
        self.collect()
        (url, locator), = self.query("SELECT url, locator FROM yearly_forecasts WHERE edition='2026-11' "
                                     "AND target_period='2026-Q4' AND statistic='average'")
        self.assertEqual(url, AVERAGES)
        row = self.site.raw.decode("cp1252").splitlines()[int(locator.removeprefix("row ")) - 1]
        self.assertEqual(row, "2026,46327,46327,Independent,3.691560592,CPI (Q4),2")

    def test_a_named_forecasters_row_is_nowhere_in_the_archive_or_beside_it(self):
        # Between the rows kept, in a kept variable, as the file of every forecaster's figures writes them.
        self.site.raw += NAMED
        self.collect()
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts"), [(25,)])
        with closing(sqlite3.connect(self.archive)) as db:
            everything = "\n".join(db.iterdump())
        self.assertIn("3.691560592", everything)
        for path in self.archive.parent.rglob("*"):
            everything += path.read_bytes().decode("latin-1") if path.is_file() else ""
        for kept_out in ("Example Bank", "98.7654", "City", "3.72998881"):  # nor an average of some of them
            self.assertNotIn(kept_out, everything)

    def test_a_range_whose_ends_are_one_number_is_not_kept_nor_an_average_that_is_that_number_too(self):
        self.collect()
        # January 2019's edition: 2018 has 2.5 at both ends and an average of 2.32; 2019 has 2.3 three times, which
        # may be one forecaster's figure.
        self.assertEqual(self.query("SELECT target_period, statistic, value FROM yearly_forecasts "
                                    "WHERE edition='2019-01'"), [("2018-Q4", "average", 2.323334125)])

    def test_the_file_that_names_every_forecaster_is_never_asked_for(self):
        self.collect()
        self.assertEqual(self.site.requested, [LISTING, AVERAGES])

    def test_a_second_run_writes_nothing_and_a_corrected_figure_is_replaced(self):
        self.collect()
        before = self.query("SELECT * FROM yearly_forecasts ORDER BY 1, 2, 3, 4, 5")
        self.assertEqual(self.collect().observations, 0)
        self.assertEqual(self.query("SELECT * FROM yearly_forecasts ORDER BY 1, 2, 3, 4, 5"), before)
        self.site.raw = self.site.raw.replace(b"Independent,3.691560592,CPI (Q4)", b"Independent,3.7123,CPI (Q4)")
        self.assertEqual(self.collect().observations, 1)
        self.assertEqual(self.query("SELECT value FROM yearly_forecasts WHERE edition='2026-11' AND "
                                    "target_period='2026-Q4' AND statistic='average'"), [(3.7123,)])
        self.assertEqual(self.query("SELECT count(*), count(DISTINCT sha256) FROM yearly_forecasts"), [(25, 1)])

    def test_a_file_that_is_not_as_expected_is_refused_and_the_saved_figures_stay(self):
        self.collect()
        good, rows = self.site.raw, self.query("SELECT * FROM yearly_forecasts")
        lines = good.splitlines(keepends=True)
        for problem, raw in (
                ("other columns", good.replace(b"forecaster", b"source")),
                ("no rows for", lines[0]),
                ("no longer has 2 editions, 2010-01", lines[0] + b"".join(
                    x for x in lines[1:] if b",40179," not in x and b",43466," not in x)),
                ("outside its range", good.replace(b"Independent,3.691560592,CPI (Q4)", b"Independent,36.9,CPI (Q4)")),
                ("repeats a figure or holds none", good.replace(b"Highest,4,CPI (Q4)", b"Highest,nan,CPI (Q4)")),
                ("not the first day of a month", good.replace(b",46327,46327,", b",46328,46327,"))):
            with self.subTest(problem):
                self.assertNotEqual(raw, good)
                self.site.raw = raw
                with self.assertRaisesRegex(ValueError, problem):
                    self.collect()
                self.assertEqual(self.query("SELECT * FROM yearly_forecasts"), rows)

    def test_only_the_spreadsheet_of_averages_is_read_and_only_at_its_usual_size(self):
        every, averages = self.site.listing["details"]["attachments"]
        for problem, change in (("0 CSV files", {"title": every["title"]}), ("0 CSV files", {"content_type": "application/pdf"}),
                                ("0 CSV files", {"url": "https://example.org/averages.csv"}),
                                ("42,161,800 bytes", {"file_size": 42_161_800})):
            with self.subTest(change):
                self.site.requested.clear()
                self.site.listing["details"]["attachments"] = [every, {**averages, **change}]
                with self.assertRaisesRegex(ValueError, problem):
                    self.collect()
                self.assertEqual(self.site.requested, [LISTING])

    def test_a_download_larger_than_its_listing_says_is_refused_before_it_is_read(self):
        self.site.raw += b"x" * hmt_forecasts.MAX_BYTES  # the listing still gives the usual size
        for read in (self.collect, lambda: hmt_forecasts.dry_run(self.site)):
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "is [0-9,]+ bytes, over 12,000,000"):
                read()
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts"), [(0,)])

    def test_the_dry_run_lists_the_files_and_editions_and_saves_nothing(self):
        said = io.StringIO()
        with redirect_stdout(said):
            hmt_forecasts.dry_run(self.site)
        self.assertIn("4,216,180 bytes  Database of Average Forecasts for the UK Economy (read)", said.getvalue())
        self.assertIn("25,801,958 bytes  Database of Forecasts for the UK Economy (never downloaded)", said.getvalue())
        self.assertIn("5 editions, 2010-01 to 2026-11; 25 figures would be kept.", said.getvalue())
        self.assertIn("edition 2019-01, forecast for 2019-Q4", said.getvalue())
        self.assertFalse(self.archive.exists())


if __name__ == "__main__":
    unittest.main()
