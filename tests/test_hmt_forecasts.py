"""HM Treasury's collected forecasts of UK inflation and Bank Rate: the average, highest and lowest are kept with where
they were read, and no one forecaster's figure is, in the archive or in a published file.

tests/fixtures/collectors/hmt_forecasts/ holds the publication's listing as GOV.UK's content API gave it on 2026-12-20
(every attachment; contact addresses and page text left out) and rows cut from the real spreadsheet of averages: five
editions, with their own values, columns and encoding. The real file names no forecaster, so the tests put one in.
"""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import re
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
NAMED_RATE = b"2027,46327,46327,Example Bank,7.6543,Official Bank rate (Q4),5\r\n"
KEPT = 47  # figures kept from the fixture: 25 of inflation and 22 of Bank Rate


def full_length(collapsed=()):
    """Averages for as many editions as the real file has, 197 to November 2026, each with two years of both series: in
    a file this long, one edition is a small share. In each (edition, series, target year) of `collapsed`, the highest
    figure stands in all three rows."""
    rows = [(SAMPLES / "averages.csv").read_bytes().splitlines()[0].decode("cp1252")]
    for n in range(2010 * 12 + 6, 2026 * 12 + 11):
        year, month = n // 12, n % 12 + 1
        day = (date(year, month, 1) - date(1899, 12, 30)).days
        for series in ("CPI (Q4)", "Official Bank rate (Q4)"):
            for target in (year, year + 1):
                one = (f"{year}-{month:02}", series, target) in collapsed
                rows += [f"{target},{day},{day},{who},{4.5 if one else value},{series},5"
                         for who, value in (("Independent", 3.1), ("Highest", 4.5), ("Lowest", 2.2))]
    return ("\r\n".join(rows) + "\r\n").encode("cp1252")


def whole(*editions):
    return {(edition, series, int(edition[:4]) + ahead) for edition in editions
            for series in ("CPI (Q4)", "Official Bank rate (Q4)") for ahead in (0, 1)}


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
        self.assertEqual((run.observations, run.added), (KEPT, 0))

    def test_bank_rate_is_kept_the_same_way_under_its_own_series(self):
        self.collect()
        self.assertEqual(self.query("SELECT target_period, statistic, value FROM yearly_forecasts "
                                    "WHERE series_id='HMT_BANK_RATE_Q4' AND edition='2026-11' ORDER BY 1, 2"),
                         [("2026-Q4", "average", 3.939163333), ("2026-Q4", "highest", 4.0), ("2026-Q4", "lowest", 3.75),
                          ("2027-Q4", "average", 4.064165), ("2027-Q4", "highest", 4.5), ("2027-Q4", "lowest", 3.75)])
        (locator,), = self.query("SELECT locator FROM yearly_forecasts WHERE series_id='HMT_BANK_RATE_Q4' "
                                 "AND edition='2026-11' AND target_period='2027-Q4' AND statistic='highest'")
        row = self.site.raw.decode("cp1252").splitlines()[int(locator.removeprefix("row ")) - 1]
        self.assertEqual(row, "2027,46327,46327,Highest,4.5,Official Bank rate (Q4),5")

    def test_each_figure_says_which_row_of_which_file_it_was_read_from(self):
        self.collect()
        (url, locator), = self.query("SELECT url, locator FROM yearly_forecasts WHERE edition='2026-11' "
                                     "AND series_id='HMT_CPI_Q4' AND target_period='2026-Q4' AND statistic='average'")
        self.assertEqual(url, AVERAGES)
        row = self.site.raw.decode("cp1252").splitlines()[int(locator.removeprefix("row ")) - 1]
        self.assertEqual(row, "2026,46327,46327,Independent,3.691560592,CPI (Q4),2")

    def test_a_named_forecasters_row_is_nowhere_in_the_archive_or_beside_it(self):
        # Between the rows kept, in a kept variable, as the file of every forecaster's figures writes them.
        self.site.raw += NAMED + NAMED_RATE
        self.collect()
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts"), [(KEPT,)])
        with closing(sqlite3.connect(self.archive)) as db:
            everything = "\n".join(db.iterdump())
        self.assertIn("3.691560592", everything)
        for path in self.archive.parent.rglob("*"):
            everything += path.read_bytes().decode("latin-1") if path.is_file() else ""
        # Nor an average of some of them: the City forecasters' figures for inflation and for Bank Rate.
        for kept_out in ("Example Bank", "98.7654", "7.6543", "City", "3.72998881", "3.969690909"):
            self.assertNotIn(kept_out, everything)

    def test_a_range_whose_ends_are_one_number_is_not_kept_nor_an_average_that_is_that_number_too(self):
        self.collect()
        # January 2019's edition: 2018 has 2.5 at both ends and an average of 2.32; 2019 has 2.3 three times, which
        # may be one forecaster's figure.
        self.assertEqual(self.query("SELECT target_period, statistic, value FROM yearly_forecasts "
                                    "WHERE edition='2019-01' AND series_id='HMT_CPI_Q4'"), [("2018-Q4", "average", 2.323334125)])
        # Bank Rate in the same edition: 2018 reads 0 to 0 around an average of 0.77, and 2019 has 1.25 three times.
        self.assertEqual(self.query("SELECT target_period, statistic, value FROM yearly_forecasts "
                                    "WHERE edition='2019-01' AND series_id='HMT_BANK_RATE_Q4'"),
                         [("2018-Q4", "average", 0.768518519)])

    def test_a_range_given_without_an_average_is_left_out_when_its_ends_are_one_number(self):
        # As in the real file's editions of March to May 2019, whose Bank Rate for 2019 reads 0 to 0 with no average.
        self.site.raw = self.site.raw.replace(b"2019,43466,43466,Independent,1.25,Official Bank rate (Q4),5\r\n", b"")
        self.collect()
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts WHERE edition='2019-01' "
                                    "AND series_id='HMT_BANK_RATE_Q4' AND target_period='2019-Q4'"), [(0,)])

    def test_many_ranges_of_one_number_for_quarters_still_ahead_mean_the_file_has_changed(self):
        # Every Bank Rate range of October and November 2026 reads 4 to 4: with the two for 2019, 6 of 16 ranges still ahead.
        self.site.raw = re.sub(rb"(,46296|,46327),(\d+),(Highest|Lowest),[\d.]+,Official", rb"\1,\2,\3,4,Official",
                               self.site.raw)
        with self.assertRaisesRegex(ValueError, "6 of the 16 ranges are one number"):
            self.collect()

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
        self.assertEqual(self.query("SELECT value FROM yearly_forecasts WHERE edition='2026-11' AND series_id='HMT_CPI_Q4' "
                                    "AND target_period='2026-Q4' AND statistic='average'"), [(3.7123,)])
        self.assertEqual(self.query("SELECT count(*), count(DISTINCT sha256) FROM yearly_forecasts"), [(KEPT, 1)])

    def test_a_file_that_is_not_as_expected_is_refused_and_the_saved_figures_stay(self):
        self.collect()
        good, rows = self.site.raw, self.query("SELECT * FROM yearly_forecasts")
        lines = good.splitlines(keepends=True)
        for problem, raw in (
                ("other columns", good.replace(b"forecaster", b"source")),
                ("no rows for", lines[0]),
                ("lacks [0-9]+ figures saved before, .* in editions 2010-01 to 2019-01", lines[0] + b"".join(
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

    def test_a_file_that_lost_rows_inside_its_editions_is_refused_naming_them(self):
        self.collect()
        good, rows = self.site.raw, self.query("SELECT * FROM yearly_forecasts")
        lines = good.splitlines(keepends=True)
        without = lambda *texts: b"".join(line for line in lines if not all(text in line for text in texts))
        for problem, raw in (
                ("lacks 22 figures saved before, of HMT_BANK_RATE_Q4, in editions 2010-01 to 2026-11", without(b"Bank rate")),
                ("lacks 3 figures saved before, of HMT_CPI_Q4, in editions 2026-11 to 2026-11, the first the average for 2027-Q4",
                 without(b"2027,46327,", b"CPI (Q4)")),
                # The averages alone, as when their label changes: every forecast still has its range.
                ("lacks [0-9]+ figures saved before, of HMT_BANK_RATE_Q4, HMT_CPI_Q4", without(b",Independent,"))):
            with self.subTest(problem):
                self.site.raw = raw
                with self.assertRaisesRegex(ValueError, problem):
                    self.collect()
                self.assertEqual(self.query("SELECT * FROM yearly_forecasts"), rows)

    def test_a_range_corrected_to_one_number_leaves_the_archive_and_is_not_taken_for_a_lost_row(self):
        self.collect()
        corrected = re.sub(rb"(?m)^(2027,46327,46327,(?:Highest|Lowest)),[^,]*,(CPI \(Q4\))", rb"\1,2.5,\2", self.site.raw)
        self.assertNotEqual(corrected, self.site.raw)
        self.site.raw = re.sub(rb"(?m)^(2027,46327,46327,Independent),[^,]*,(CPI \(Q4\))", rb"\1,2.5,\2", corrected)
        self.collect()
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts WHERE edition='2026-11' "
                                    "AND series_id='HMT_CPI_Q4' AND target_period='2027-Q4'"), [(0,)])

    def test_a_file_of_the_real_length_that_would_take_several_saved_forecasts_away_is_refused(self):
        self.site.raw = full_length()
        self.assertEqual(self.collect().observations, 2364)
        rows = self.query("SELECT * FROM yearly_forecasts")
        years = [f"{year}-{month:02}" for year in (2023, 2024, 2025) for month in range(1, 13)]
        for editions, said in ((["2026-11"], "in the newest edition, 2026-11, 4 of the 4 ranges are one number"),
                               (["2020-05"], "would take 4 forecasts saved before away, the first HMT_BANK_RATE_Q4 for 2020-Q4 in 2020-05"),
                               (years, "would take 144 forecasts saved before away, the first .* in 2023-01")):
            with self.subTest(said):
                self.site.raw = full_length(whole(*editions))
                with self.assertRaisesRegex(ValueError, said):
                    self.collect()
                self.assertEqual(self.query("SELECT * FROM yearly_forecasts"), rows)
        self.site.raw = full_length({("2026-11", "CPI (Q4)", 2027), ("2020-05", "CPI (Q4)", 2020)})
        self.collect()  # two forecasts corrected to one number
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts"), [(2364 - 6,)])

    def test_a_newest_edition_mostly_of_one_number_is_refused_though_nothing_of_it_was_saved(self):
        for collapsed in (whole("2026-11"), {("2026-11", "CPI (Q4)", 2026), ("2026-11", "CPI (Q4)", 2027)}):
            self.site.raw = full_length(collapsed)
            for read in (self.collect, lambda: hmt_forecasts.dry_run(self.site)):
                with redirect_stdout(io.StringIO()), self.assertRaisesRegex(
                        ValueError, f"in the newest edition, 2026-11, {len(collapsed)} of the 4 ranges are one number"):
                    read()
        self.site.raw = full_length(whole("2018-11"))  # as real older editions are
        self.assertEqual(self.collect().observations, 2364 - 12)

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

    def test_a_file_with_far_more_figures_than_the_real_one_is_refused(self):
        for read in (self.collect, lambda: hmt_forecasts.dry_run(self.site)):
            with patch.object(hmt_forecasts, "MAX_FIGURES", 40), redirect_stdout(io.StringIO()), \
                    self.assertRaisesRegex(ValueError, "47 figures, over 40"):
                read()
        self.assertEqual(self.query("SELECT count(*) FROM yearly_forecasts"), [(0,)])

    def test_the_dry_run_lists_the_files_and_editions_and_saves_nothing(self):
        said = io.StringIO()
        with redirect_stdout(said):
            hmt_forecasts.dry_run(self.site)
        self.assertIn("4,216,180 bytes  Database of Average Forecasts for the UK Economy (read)", said.getvalue())
        self.assertIn("25,801,958 bytes  Database of Forecasts for the UK Economy (never downloaded)", said.getvalue())
        self.assertIn(f"5 editions, 2010-01 to 2026-11; {KEPT} figures would be kept.", said.getvalue())
        self.assertIn("HMT_CPI_Q4, edition 2019-01, forecast for 2019-Q4", said.getvalue())
        self.assertIn("HMT_BANK_RATE_Q4, edition 2010-01, forecast for 2009-Q4", said.getvalue())
        self.assertFalse(self.archive.exists())


if __name__ == "__main__":
    unittest.main()
