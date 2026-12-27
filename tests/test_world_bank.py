"""The World Bank's price forecasts: the right cells of each edition's spreadsheet are kept, a changed file is refused
and the saved figures stay, and a corrected figure is saved beside the first.

tests/fixtures/collectors/world_bank/ holds the spreadsheets of all four editions since April 2025 as downloaded on
2026-12-27, and page.html every link of the page that leads to the newest, as it was that day.
"""

from contextlib import closing, redirect_stdout
from datetime import date, datetime, timezone
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import load_workbook

from scripts.forecasters import store
from scripts.ingestion import cli
from scripts.ingestion.collectors import world_bank

SAMPLES = Path(__file__).parent / "fixtures" / "collectors" / "world_bank"
PAGE = "https://www.worldbank.org/en/research/commodity-markets"
APRIL_25, OCTOBER_25, APRIL_26, OCTOBER_26 = world_bank.EARLIER
LINKED = OCTOBER_26.replace(".xlsx", ".pdf")


def page(address=""):
    """The World Bank's page with this address as its link to the price forecasts."""
    real = (SAMPLES / "page.html").read_text()
    if real.count(LINKED) != 1:
        raise ValueError("The saved page does not link October 2026's forecasts once.")
    return real.replace(LINKED, address).encode()


def swap_groups(sheet):
    """Put the forecasts of the edition before first, under the same headings, and the edition's own last."""
    for merged in [*sheet.merged_cells.ranges]:
        sheet.unmerge_cells(str(merged))
    for row in range(3, 95):
        prices, earlier = ([sheet.cell(row, first + n).value for n in range(5)] for first in (9, 19))
        for n in range(5):
            sheet.cell(row, 9 + n).value, sheet.cell(row, 19 + n).value = earlier[n], prices[n]


class WorldBank:
    """The page and the spreadsheets; anything else asked for is an error."""

    def __init__(self):
        self.pages = {PAGE: page(LINKED),
                      **{url: (SAMPLES / url.rsplit("/", 1)[1]).read_bytes() for url in world_bank.EARLIER}}
        self.requested = []

    def __call__(self, url):
        self.requested.append(url)
        return self.pages[url]

    def edit(self, url, change, to=None):
        """Change a spreadsheet's sheet with `change`, and serve it at `to` instead if given."""
        book, raw = load_workbook(io.BytesIO(self.pages[url])), io.BytesIO()
        change(book.worksheets[0])
        book.save(raw)
        self.pages[to or url] = raw.getvalue()


class WorldBankTest(unittest.TestCase):
    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "eia.sqlite3"
        self.site = WorldBank()
        self.enterContext(patch.object(cli, "fetch", self.site))
        self.enterContext(patch.object(world_bank, "REQUEST_INTERVAL", 0))

    def collect(self, day=date(2026, 12, 28)):
        with redirect_stdout(io.StringIO()), patch.object(store, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(day.year, day.month, day.day, 3, 40, tzinfo=timezone.utc)
            return cli.refresh("world_bank", None, day, self.archive, server=True)

    def saved(self, columns="series_id, edition, target_year, value", where="copy > 0"):
        with closing(sqlite3.connect(self.archive)) as db:
            return db.execute(f"SELECT {columns} FROM forecaster_figures WHERE {where} "
                              "ORDER BY series_id, edition, target_year, copy").fetchall()

    def refused(self, message, day=date(2026, 12, 28)):
        """The collection fails with this message, and the figures saved before stay as they were."""
        before = self.saved("*") if self.archive.exists() else []
        with self.assertRaisesRegex(ValueError, message):
            self.collect(day)
        self.assertEqual(self.saved("*"), before)

    def test_the_forecast_columns_of_all_four_editions_are_saved_and_nothing_else(self):
        run = self.collect()
        # As the World Bank prints them. The columns after them, for percent changes and earlier forecasts, are not read.
        self.assertEqual(self.saved(), [
            ("WB_BRENT", "2025-04", "2025", 64), ("WB_BRENT", "2025-04", "2026", 60),
            ("WB_BRENT", "2025-10", "2025", 68), ("WB_BRENT", "2025-10", "2026", 60), ("WB_BRENT", "2025-10", "2027", 65),
            ("WB_BRENT", "2026-04", "2026", 86), ("WB_BRENT", "2026-04", "2027", 70),
            ("WB_BRENT", "2026-10", "2026", 91), ("WB_BRENT", "2026-10", "2027", 79), ("WB_BRENT", "2026-10", "2028", 70),
            ("WB_US_GAS", "2025-04", "2025", 3.3), ("WB_US_GAS", "2025-04", "2026", 3.4),
            ("WB_US_GAS", "2025-10", "2025", 3.5), ("WB_US_GAS", "2025-10", "2026", 3.9), ("WB_US_GAS", "2025-10", "2027", 3.9),
            ("WB_US_GAS", "2026-04", "2026", 3.8), ("WB_US_GAS", "2026-04", "2027", 4),
            ("WB_US_GAS", "2026-10", "2026", 3.5), ("WB_US_GAS", "2026-10", "2027", 3.7), ("WB_US_GAS", "2026-10", "2028", 3.9)])
        self.assertEqual((run.observations, run.added, run.notes), (20, 0, []))

    def test_each_figure_says_when_it_came_out_and_which_cell_of_which_file_it_is(self):
        self.collect()
        found, = self.saved("edition_name, copy, published_on, available_from, url, locator, contributors",
                            "series_id = 'WB_BRENT' AND edition = '2026-10' AND target_year = '2027'")
        self.assertEqual(found, ("October 2026", 1, "2026-10-28", "2026-10-28", OCTOBER_26, "Forecast vs CMO!L27", None))
        book = load_workbook(SAMPLES / "CMO-October-2026-Forecasts.xlsx", data_only=True)
        self.assertEqual(book["Forecast vs CMO"]["L27"].value, 79)

    def test_a_later_run_reads_the_page_and_the_newest_spreadsheet_only_and_changes_nothing(self):
        self.collect()
        before, self.site.requested = self.saved("*"), []
        self.assertEqual(self.collect(date(2026, 12, 29)).observations, 0)
        self.assertEqual(self.site.requested, [PAGE, OCTOBER_26])
        self.assertEqual(self.saved("*"), before)

    def next_edition(self):
        """April 2027's: October 2026's sheet without its first forecast year, under the address the page then links."""
        url = OCTOBER_26.replace("October-2026", "April-2027")

        def move_on(sheet):
            sheet["T1"] = "Released: April 28, 2027"
            for cell, heading in (("I4", 2025), ("J4", 2026), ("K4", "2027f"), ("L4", "2028f"), ("M4", "2029f")):
                sheet[cell] = heading

        self.site.edit(OCTOBER_26, move_on, to=url)
        self.site.pages[PAGE] = page(url.replace(".xlsx", ".pdf"))
        return url

    def test_a_new_edition_whose_years_moved_on_is_accepted(self):
        self.collect()
        url = self.next_edition()
        self.site.requested = []
        self.assertEqual(self.collect(date(2027, 4, 29)).observations, 6)
        self.assertEqual(self.site.requested, [PAGE, url])
        self.assertEqual(self.saved("target_year, value", "edition = '2027-04' AND series_id = 'WB_BRENT'"),
                         [("2027", 91), ("2028", 79), ("2029", 70)])

    def test_a_corrected_figure_is_saved_beside_the_first_and_counts_from_the_day_it_was_collected(self):
        self.collect()
        self.site.edit(OCTOBER_26, lambda sheet: sheet.__setitem__("L27", 81))
        run = self.collect(date(2027, 1, 5))
        self.assertEqual(run.observations, 1)
        self.assertEqual(self.saved("copy, value, published_on, available_from",
                                    "series_id = 'WB_BRENT' AND edition = '2026-10' AND target_year = '2027'"),
                         [(1, 79, "2026-10-28", "2026-10-28"), (2, 81, "2026-10-28", "2027-01-05")])
        self.assertEqual(self.collect(date(2027, 1, 6)).observations, 0)  # it is compared with the newest copy

    def test_a_second_change_on_the_day_of_the_first_waits_for_the_next_run(self):
        self.collect()
        self.site.edit(OCTOBER_26, lambda sheet: sheet.__setitem__("L27", 81))
        self.collect(date(2027, 1, 5))
        self.site.edit(OCTOBER_26, lambda sheet: sheet.__setitem__("L27", 82))
        self.assertEqual(self.collect(date(2027, 1, 5)).observations, 0)
        self.assertEqual(self.collect(date(2027, 1, 6)).observations, 1)

    def test_a_year_added_to_an_edition_already_saved_is_refused(self):
        # It would count from October, when nobody could know it.
        whole = self.site.pages[OCTOBER_26]
        self.site.edit(OCTOBER_26, lambda sheet: sheet.__setitem__("M4", None))
        self.collect()
        self.site.pages[OCTOBER_26] = whole
        self.refused("WB_BRENT for 2028 in the 2026-10 edition of world_bank was not there when the edition was saved")

    def test_a_changed_spreadsheet_is_refused_and_the_saved_figures_stay(self):
        self.collect()
        good = self.site.pages[OCTOBER_26]
        for message, change in {
            "0 of its row for WB_BRENT": lambda sheet: sheet.__setitem__("A27", "Crude oil, average"),
            "2 of its row for WB_US_GAS": lambda sheet: sheet.__setitem__("A30", "Natural gas, U.S."),
            r"L27 holds no figure for 2027": lambda sheet: sheet.__setitem__("L27", None),
            r"K29 holds no figure for 2026: '3\.5\*'": lambda sheet: sheet.__setitem__("K29", "3.5*"),
            r"2027 in the 2026-10 edition of world_bank is 7\.9, no plausible price": lambda sheet: sheet.__setitem__("L27", 7.9),
            r"not in \$/bbl": lambda sheet: sheet.__setitem__("G27", "$/mt"),
            "not this edition's: 2024, 2025, 2026f, 2026f": lambda sheet: sheet.__setitem__("L4", "2026f"),
            "not this edition's: 2024, 2025, 2026, 2027f": lambda sheet: sheet.__setitem__("K4", 2026),
            "2028 in the 2026-10 edition of world_bank was saved before": lambda sheet: sheet.__setitem__("M4", None),
            "headed 2024, 2025, Q3 2026": lambda sheet: sheet.__setitem__("K4", "Q3 2026"),
            r"titled 'April 2026 forecasts \(indexes\)'": swap_groups,
            "not this edition's: 2026f, 2027f": lambda sheet: (swap_groups(sheet), sheet.__setitem__("I3", None)),
            "0 of its heading row": lambda sheet: sheet.__setitem__("A4", "Prices"),
            "0 of its release day": lambda sheet: sheet.__setitem__("T1", None),
            "released on 2026-06-28": lambda sheet: sheet.__setitem__("T1", "Released: June 28, 2026"),
        }.items():
            with self.subTest(message):
                self.site.edit(OCTOBER_26, change)
                self.refused(message)
                self.site.pages[OCTOBER_26] = good

    def test_a_reply_that_is_no_spreadsheet_or_is_too_large_is_refused(self):
        self.site.pages[OCTOBER_26] = b"<html>Service unavailable</html>"
        self.refused("October 2026 spreadsheet cannot be read")
        self.site.pages[OCTOBER_26] = b"x" * (world_bank.MAX_BYTES + 1)
        self.refused("1,000,001 bytes, over 1,000,000")
        packed = io.BytesIO()
        with ZipFile(packed, "w", ZIP_DEFLATED) as file:
            file.writestr("xl/sharedStrings.xml", b" " * (world_bank.MAX_UNPACKED + 1))
        self.assertLess(len(packed.getvalue()), 100_000)
        self.site.pages[OCTOBER_26] = packed.getvalue()
        self.refused("unpacks to 10,000,001 bytes, over 10,000,000")
        self.site.pages[PAGE] += b" " * world_bank.MAX_BYTES
        self.refused("page is 1,0")

    def test_a_page_without_the_link_or_with_an_older_edition_fails_the_source(self):
        self.collect()
        self.site.pages[PAGE] = page()
        self.refused("links no file of price forecasts")
        self.site.pages[PAGE] = page(OCTOBER_26.replace("https://thedocs.worldbank.org", "https://example.org"))
        self.refused("links no file of price forecasts")
        self.site.pages[PAGE] = page(APRIL_26)
        self.refused("April 2026 edition, older than one saved before")
        self.site.pages[PAGE] = page(LINKED) + page(LINKED.replace("2ac4", "0000"))
        self.refused("links 2 files for the October 2026 edition")

    def test_an_edition_that_is_overdue_is_noted_once_its_next_month_is_over(self):
        self.assertEqual(self.collect().notes, [])
        self.assertEqual(self.collect(date(2027, 5, 31)).notes, [])
        note, = self.collect(date(2027, 6, 1)).notes
        self.assertIn("Commodity Markets Outlook of 2027-04 should be out", note)
        self.next_edition()
        self.assertEqual(self.collect(date(2027, 6, 2)).notes, [])

    def test_the_dry_run_lists_every_file_and_figure_and_saves_nothing(self):
        with redirect_stdout(io.StringIO()) as output, patch.object(store, "save") as save, \
                patch("sqlite3.connect") as connect:
            world_bank.dry_run(self.site)
        for line in (f"{len(self.site.pages[APRIL_25]):,} bytes  {APRIL_25}", "WB_BRENT 2027 = 79 (Forecast vs CMO!L27)",
                     "published 2026-10-28; 6 figures"):
            self.assertIn(line, output.getvalue())
        self.assertEqual((save.call_count, connect.call_count), (0, 0))


if __name__ == "__main__":
    unittest.main()
