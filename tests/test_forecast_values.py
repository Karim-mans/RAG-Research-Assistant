"""The STEO reader fills the forecast values table from tiny workbooks saved in a test archive."""

from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
import sqlite3
import unittest

from openpyxl import Workbook, load_workbook

from scripts.forecasts import build_forecast_values
from scripts.ingestion.storage import prepare_database

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
NAMES = ("January February March April May June July August September October November December").split()

# The sheets the tracked series live on, laid out as in EIA's workbooks: a unit in a heading or the row label. WTI, above
# Brent in EIA's, comes last here so that the rows before it keep their numbers.
STANDARD = {
    "2tab": [(None, "Crude Oil (dollars per barrel)"), ("BREPUUS", "Brent Spot Average"),
             (None, "Natural Gas"), ("NGHHUUS", "Henry Hub Spot (dollars per million Btu) "),
             ("WTIPUUS", "West Texas Intermediate Spot Average")],
    "5atab": [(None, "End-of-period working natural gas inventories (billion cubic feet) (f)"),
              ("NGWGPUS", "United States total")],
    "7atab": [(None, "Electricity supply (billion kilowatthours)"), ("TSEOTWH", "Electricity generation (a)"),
              (None, "Electricity consumption (billion kilowatthours)"), ("ELCOTWH", "Total consumption ")],
    "7d(1)tab": [(None, "United States"), ("RTEPGEN_US", "Renewable energy sources:")],
    "9atab": [(None, "Consumer Price Index (all urban consumers) (a)"), ("CICPIUS", "(index, 1982-1984=1.00)")],
}
TITLES = {"7d(1)tab": "Table 7d part 1.  U.S. Regional Electricity Generation, Electric Power Sector "
                      "(billion kilowatthours), continues on Table 7d part 2"}


def steo_workbook(edition, last_history, first="2026-01", values=None, sheets=STANDARD, titles=TITLES,
                  months=4, earlier=None):
    """A tables workbook for one edition: four monthly columns from `first`, each series valued by `values`; a sheet
    named in `earlier` starts that many months before. Like every one of EIA's it holds the consumer price index, so a
    test about the energy series need not give it."""
    values = {"CICPIUS": [3.0] * months, **(values or {})}
    book = Workbook()
    dates = book.active
    dates.title = "Dates"
    year, month = map(int, edition.split("-"))
    dates["A1"], dates["D1"] = "Forecast Month -", f"{NAMES[month - 1]} {year}"
    dates["A7"], dates["D7"] = "Last Historical Month--- ", int(last_history.replace("-", ""))
    start_year, start_month = map(int, first.split("-"))
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        sheet["A1"], sheet["B1"] = "Table of Contents", titles.get(name, f"Table {name}")
        sheet["A3"] = "Forecast date:"
        before = (earlier or {}).get(name, 0)
        for n in range(months + before):
            y, m = divmod(start_month - 1 + n - before, 12)
            column = 3 + n
            if n == 0 or m == 0:
                sheet.cell(3, column, start_year + y)
            sheet.cell(4, column, MONTHS[m])
        for row, (code, label) in enumerate(rows, 5):
            sheet.cell(row, 1, code)
            sheet.cell(row, 2, label)
            for n, value in enumerate(values.get(code, [None] * months)):
                sheet.cell(row, 3 + n, value)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def every_series(base):
    return {code: [base + i for i in range(4)]
            for code in ("NGHHUUS", "BREPUUS", "WTIPUUS", "TSEOTWH", "RTEPGEN_US", "NGWGPUS", "ELCOTWH", "CICPIUS")}


class ForecastValuesTests(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0

    def save(self, edition, released_on, raw, name=None, retrieved_at="2026-12-01T00:00:00+00:00"):
        """Register a workbook as the STEO collector and file preparation do: an asset and its snapshot."""
        month = NAMES[int(edition[5:]) - 1][:3].lower()
        name = name or f"{month}{edition[2:4]}_base.xlsx"
        url = f"https://www.eia.gov/outlooks/steo/archives/{name}"
        digest = sha256(raw).hexdigest()
        meta = {"edition": edition, "released_on": released_on}
        self.snapshots += 1
        document = {"source": "eia_steo", "url": url, "metadata": {"document_id": f"file:eia_steo:{url}:{digest}"}}
        with self.db:
            self.db.execute("INSERT INTO source_assets VALUES ('eia_steo','workbook',?,?,?,?,?)",
                            (url, digest, f"data/eia_steo/{edition}/{name}", retrieved_at, json.dumps(meta)))
            self.db.execute("INSERT INTO snapshots VALUES (?,?,?,?,?,?)",
                            (100 + self.snapshots, url, retrieved_at, digest, json.dumps(document), raw))
        return 100 + self.snapshots

    def rows(self, series=None):
        sql = "SELECT * FROM forecast_values" + (" WHERE series_id=?" if series else "")
        return self.db.execute(sql + " ORDER BY series_id, edition, target_period", (series,) if series else ()).fetchall()

    def test_reads_each_month_with_its_kind_and_cell(self):
        snapshot = self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        build_forecast_values(self.db)
        self.assertEqual(self.rows("NGHHUUS"), [
            ("NGHHUUS", "2026-03", "2026-01", 3.0, "history", snapshot, "mar26_base.xlsx", "2tab", "C8"),
            ("NGHHUUS", "2026-03", "2026-02", 4.0, "history", snapshot, "mar26_base.xlsx", "2tab", "D8"),
            ("NGHHUUS", "2026-03", "2026-03", 5.0, "forecast", snapshot, "mar26_base.xlsx", "2tab", "E8"),
            ("NGHHUUS", "2026-03", "2026-04", 6.0, "forecast", snapshot, "mar26_base.xlsx", "2tab", "F8")])
        self.assertEqual([(row[0], row[3], row[7], row[8]) for row in self.rows("WTIPUUS")],
                         [("WTIPUUS", 3.0, "2tab", "C9"), ("WTIPUUS", 4.0, "2tab", "D9"),
                          ("WTIPUUS", 5.0, "2tab", "E9"), ("WTIPUUS", 6.0, "2tab", "F9")])
        self.assertEqual(len(self.rows()), 8 * 4)

    def test_the_newest_months_of_electricity_and_storage_are_estimates_not_history(self):
        self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(3.0)))
        build_forecast_values(self.db)
        recorded = {}
        for series, _, period, _, kind, *_ in self.rows():
            recorded.setdefault(series, []).append(kind == "history")
        prices, estimated = [True, True, True, False], [True, False, False, False]
        self.assertEqual(recorded, {"NGHHUUS": prices, "BREPUUS": prices, "WTIPUUS": prices, "CICPIUS": prices,
                                    "TSEOTWH": estimated, "RTEPGEN_US": estimated, "NGWGPUS": estimated,
                                    "ELCOTWH": estimated})

    def test_finds_a_moved_row_and_reports_a_missing_series(self):
        self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        # In April a new row pushes Henry Hub down by one, and the oil prices are gone from the prices sheet.
        prices = [(None, "Natural Gas"), ("NGHHMCF", "Henry Hub Spot (dollars per thousand cubic feet)"),
                  ("NGHHUUS", "Henry Hub Spot (dollars per million Btu) ")]
        april = steo_workbook("2026-04", "2026-03", values=every_series(4.0), sheets={**STANDARD, "2tab": prices})
        self.save("2026-04", "2026-04-07", april)
        report = build_forecast_values(self.db)
        self.assertEqual([row[8] for row in self.rows("NGHHUUS")], ["C8", "D8", "E8", "F8", "C7", "D7", "E7", "F7"])
        self.assertEqual({row[1] for row in self.rows("BREPUUS")}, {"2026-03"})
        self.assertEqual(report["missing"], [("2026-04", "BREPUUS"), ("2026-04", "WTIPUUS")])
        self.assertEqual(report["editions"], ["2026-03", "2026-04"])

    def test_an_unexpected_unit_fails_the_build_and_keeps_the_previous_rows(self):
        untitled = {"7d(1)tab": "Table 7d part 1.  U.S. Regional Electricity Generation"}
        cases = {
            "unit in the label": ({**STANDARD, "2tab": [
                (None, "Natural Gas"), ("NGHHUUS", "Henry Hub Spot (dollars per thousand cubic feet)")]}, TITLES),
            "unit in a heading": ({**STANDARD, "5atab": [
                (None, "Inventories (trillion cubic feet)"), ("NGWGPUS", "United States total")]}, TITLES),
            "no unit anywhere": (STANDARD, untitled),
        }
        for case, (sheets, titles) in cases.items():
            with self.subTest(case):
                self.setUp()
                self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
                build_forecast_values(self.db)
                before = self.rows()
                self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(4.0),
                                                                 sheets=sheets, titles=titles))
                with self.assertRaisesRegex(ValueError, "unit"):
                    build_forecast_values(self.db)
                self.assertEqual(self.rows(), before)

    def test_a_blank_cell_has_no_row_and_is_never_zero(self):
        values = every_series(3.0)
        values["NGWGPUS"] = [3000.0, None, 2800.0, ""]
        self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=values))
        build_forecast_values(self.db)
        self.assertEqual([(row[2], row[3]) for row in self.rows("NGWGPUS")], [("2026-01", 3000.0), ("2026-03", 2800.0)])

    def test_an_unexpected_period_or_value_fails_the_build(self):
        def months_out_of_order(book):
            book["2tab"]["D4"] = "Mar"

        def value_without_a_month(book):
            book["2tab"]["G8"] = 3.5

        def text_for_a_value(book):
            book["7atab"]["E6"] = "NA"

        def another_edition(book):
            book["Dates"]["D1"] = "April 2026"

        def history_outside_the_months(book):
            book["Dates"]["D7"] = 202512

        for change, message in [(months_out_of_order, "month"), (value_without_a_month, "month"),
                                (text_for_a_value, "number"), (another_edition, "edition"),
                                (history_outside_the_months, "historical")]:
            with self.subTest(change.__name__):
                self.setUp()
                book = load_workbook(BytesIO(steo_workbook("2026-03", "2026-02", values=every_series(3.0))))
                change(book)
                out = BytesIO()
                book.save(out)
                self.save("2026-03", "2026-03-10", out.getvalue())
                with self.assertRaisesRegex(ValueError, message):
                    build_forecast_values(self.db)
                self.assertEqual(self.rows(), [])

    def test_a_republished_workbook_replaces_the_first_and_builds_repeat_exactly(self):
        march = steo_workbook("2026-03", "2026-02", values=every_series(3.0))
        republished = steo_workbook("2026-03", "2026-02", values=every_series(30.0))
        april = steo_workbook("2026-04", "2026-03", values=every_series(4.0))
        # Saved in a different order each time: the rows must not depend on it.
        self.save("2026-04", "2026-04-07", april)
        later = self.save("2026-03", "2026-03-10", republished, retrieved_at="2026-12-02T00:00:00+00:00")
        self.save("2026-03", "2026-03-10", march)
        report = build_forecast_values(self.db)
        first = self.rows()
        self.assertEqual(report["editions"], ["2026-03", "2026-04"])
        self.assertEqual({(row[3], row[5]) for row in first if row[:3] == ("NGHHUUS", "2026-03", "2026-01")},
                         {(30.0, later)})
        build_forecast_values(self.db)
        self.assertEqual(self.rows(), first)

        self.setUp()
        self.save("2026-03", "2026-03-10", march)
        self.save("2026-03", "2026-03-10", republished, retrieved_at="2026-12-02T00:00:00+00:00")
        self.save("2026-04", "2026-04-07", april)
        build_forecast_values(self.db)
        self.assertEqual([row[:5] + row[6:] for row in self.rows()], [row[:5] + row[6:] for row in first])

    def test_editions_are_ordered_by_release_date_then_edition_month(self):
        # A late release of an older edition still counts as released later.
        self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(4.0)))
        self.save("2026-03", "2026-04-07", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        self.save("2026-02", "2026-04-08", steo_workbook("2026-02", "2026-01", values=every_series(2.0)))
        self.assertEqual(build_forecast_values(self.db)["editions"], ["2026-03", "2026-04", "2026-02"])

    def test_a_row_without_values_is_missing_and_a_series_missing_everywhere_fails(self):
        values = every_series(3.0)
        values["ELCOTWH"] = [None] * 4
        self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=values))
        self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(4.0)))
        self.assertEqual(build_forecast_values(self.db)["missing"], [("2026-03", "ELCOTWH")])

        # A code no edition has, such as a typo in the registry, would otherwise leave a series silently empty.
        self.setUp()
        self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=values))
        with self.assertRaisesRegex(ValueError, "ELCOTWH.*no edition"):
            build_forecast_values(self.db)
        self.assertEqual(self.rows(), [])

if __name__ == "__main__":
    unittest.main()
