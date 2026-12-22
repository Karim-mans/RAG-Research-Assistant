"""Changes between STEO editions and yearly figures, read from tiny workbooks saved in a test archive."""

import unittest

from scripts.forecasts import SERIES, build_forecast_values
from scripts.forecasts.changes import changes, yearly_changes, yearly_figures
import tests.test_forecast_values as fixtures


def values(**series):
    """Every tracked series at 1.0 a month, except those given."""
    months = len(next(iter(series.values())))
    return {s.code: series.get(s.code, [1.0] * months) for s in SERIES}


class ForecastChangesTests(unittest.TestCase):
    setUp = fixtures.ForecastValuesTests.setUp
    save = fixtures.ForecastValuesTests.save

    def edition(self, edition, released_on, last_history, months=4, first="2026-01", **series):
        """Save one edition's workbook, its months starting at `first`."""
        raw = fixtures.steo_workbook(edition, last_history, first=first, months=months, values=values(**series))
        return self.save(edition, released_on, raw)

    def test_each_change_between_consecutive_editions_has_its_kind_size_and_cells(self):
        march = self.edition("2026-03", "2026-03-10", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
        april = self.edition("2026-04", "2026-04-07", "2026-02", NGHHUUS=[3.25, 3.0, 4.0, 5.0])
        build_forecast_values(self.db)
        henry_hub = [c for c in changes(self.db) if c["series_id"] == "NGHHUUS"]
        self.assertEqual([(c["target_period"], c["kind"], c["size"]) for c in henry_hub], [
            ("2026-01", "correction", 0.25),   # history in both
            ("2026-02", "realisation", -0.5),  # forecast in March, history in April
            ("2026-03", "revision", 0.0),      # forecast in both, unchanged
            ("2026-04", "revision", 0.5)])
        first = henry_hub[0]
        self.assertEqual((first["from_edition"], first["to_edition"]), ("2026-03", "2026-04"))
        self.assertEqual(first["from"], {"value": 3.0, "kind": "history", "snapshot_id": march,
                                         "file_name": "mar26_base.xlsx", "sheet": "2tab", "cell": "C8"})
        self.assertEqual(first["to"], {"value": 3.25, "kind": "history", "snapshot_id": april,
                                       "file_name": "apr26_base.xlsx", "sheet": "2tab", "cell": "C8"})

    def test_a_month_is_compared_only_between_consecutive_editions_that_both_value_it(self):
        self.edition("2026-03", "2026-03-10", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
        self.edition("2026-04", "2026-04-07", "2026-02", NGHHUUS=[None, 3.0, 4.0, 5.0], BREPUUS=[None] * 4)
        self.edition("2026-05", "2026-05-06", "2026-03", NGHHUUS=[3.0, 3.0, 4.5, 5.0])
        build_forecast_values(self.db)
        found = {(c["series_id"], c["target_period"], c["from_edition"]) for c in changes(self.db)}
        # January is blank in April, so neither March to April nor April to May compares it; nor does March to May.
        self.assertFalse({("NGHHUUS", "2026-01", e) for e in ("2026-03", "2026-04")} & found)
        self.assertIn(("NGHHUUS", "2026-02", "2026-03"), found)
        self.assertFalse({c for c in found if c[0] == "BREPUUS"})  # Brent is missing from April

    def test_a_month_recorded_as_history_then_forecast_fails_the_build(self):
        self.edition("2026-03", "2026-03-10", "2026-02", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
        self.edition("2026-04", "2026-04-07", "2026-01", NGHHUUS=[3.0, 3.5, 4.0, 4.5])
        build_forecast_values(self.db)
        with self.assertRaisesRegex(ValueError, "history became forecast"):
            changes(self.db)

    def test_yearly_figures_follow_each_series_rule_and_flag_an_incomplete_year(self):
        # July 2025 to December 2026: 2025 lacks January to June, 2026 is whole.
        months = [float(n) for n in range(1, 19)]
        self.edition("2026-03", "2026-03-10", "2026-02", months=18, first="2025-07",
                     NGHHUUS=months, TSEOTWH=months, NGWGPUS=[3000.0 + n for n in months])
        build_forecast_values(self.db)
        figures = {(f["series_id"], f["year"]): f for f in yearly_figures(self.db)}
        whole = {code: figures[code, "2026"] for code in ("NGHHUUS", "TSEOTWH", "NGWGPUS")}
        self.assertEqual({code: (f["rule"], f["value"], f["complete"]) for code, f in whole.items()}, {
            "NGHHUUS": ("mean", 12.5, True),     # the mean of 7 to 18
            "TSEOTWH": ("sum", 150.0, True),     # 7 + 8 + ... + 18
            "NGWGPUS": ("december", 3018.0, True)})
        self.assertEqual([c["cell"] for c in whole["NGHHUUS"]["cells"]],
                         [f"{column}8" for column in "IJKLMNOPQRST"])
        self.assertEqual([c["cell"] for c in whole["NGWGPUS"]["cells"]], ["T6"])
        self.assertEqual(whole["NGHHUUS"]["history_months"], 2)  # January and February 2026
        partial = figures["NGHHUUS", "2025"]
        self.assertEqual((partial["value"], partial["complete"]), (None, False))
        self.assertEqual(partial["missing"], [f"2025-{m:02d}" for m in range(1, 7)])
        # Storage needs only December, which 2025 has.
        self.assertEqual((figures["NGWGPUS", "2025"]["value"], figures["NGWGPUS", "2025"]["complete"]),
                         (3006.0, True))

    def test_a_yearly_change_splits_into_revision_realisation_and_correction_under_each_rule(self):
        # The older edition records January 2026 as history, the newer January and February: January is corrected, February
        # realised and March to December revised, December by more than the rest. Generation's last two historical months
        # are estimates, so its editions come two months later for the same split.
        older = [3.0, 3.5] + [4.0] * 10
        newer = [3.3, 3.2] + [4.1] * 9 + [4.6]
        self.edition("2026-03", "2026-03-10", "2026-01", months=12, NGHHUUS=older, NGWGPUS=older)
        self.edition("2026-04", "2026-04-07", "2026-02", months=12, NGHHUUS=newer, NGWGPUS=newer, TSEOTWH=older)
        self.edition("2026-05", "2026-05-06", "2026-03", months=12, NGHHUUS=newer, NGWGPUS=newer, TSEOTWH=older)
        self.edition("2026-06", "2026-06-09", "2026-04", months=12, NGHHUUS=newer, NGWGPUS=newer, TSEOTWH=newer)
        build_forecast_values(self.db)
        found = {(c["series_id"], c["to_edition"]): c for c in yearly_changes(self.db) if c["year"] == "2026"}
        pairs = {"NGHHUUS": ("2026-03", "2026-04"), "NGWGPUS": ("2026-03", "2026-04"), "TSEOTWH": ("2026-05", "2026-06")}
        expected = {  # worked by hand: (total, revision, realisation, correction)
            "NGHHUUS": (0.125, 0.125, -0.025, 0.025),  # mean: (0.3 - 0.3 + 9 x 0.1 + 0.6) / 12
            "TSEOTWH": (1.5, 1.5, -0.3, 0.3),          # sum: the same changes, each counted once
            "NGWGPUS": (0.6, 0.6, 0.0, 0.0)}           # December: only December's revision counts
        for code, (total, revision, realisation, correction) in expected.items():
            with self.subTest(code):
                change = found[code, pairs[code][1]]
                self.assertEqual((change["from_edition"], change["to_edition"]), pairs[code])
                self.assertAlmostEqual(change["total"], total, places=12)
                self.assertAlmostEqual(change["to_value"] - change["from_value"], total, places=12)
                parts = change["parts"]
                for kind, part in (("revision", revision), ("realisation", realisation),
                                   ("correction", correction)):
                    self.assertAlmostEqual(parts[kind], part, places=12)
                # Reconciliation: the three parts add up to the whole change before rounding.
                self.assertAlmostEqual(sum(parts.values()), change["total"], places=12)

    def test_an_end_of_year_value_is_realised_then_corrected(self):
        # December 2026 is estimated in March 2027, recorded in April and restated in May.
        self.edition("2027-03", "2027-03-10", "2027-01", months=15, NGWGPUS=[3000.0] * 11 + [3100.0] * 4)
        self.edition("2027-04", "2027-04-07", "2027-02", months=15, NGWGPUS=[3000.0] * 11 + [3050.0] * 4)
        self.edition("2027-05", "2027-05-06", "2027-03", months=15, NGWGPUS=[2990.0] * 11 + [3060.0] + [2900.0] * 3)
        build_forecast_values(self.db)
        found = [(c["to_edition"], c["total"], c["parts"]) for c in yearly_changes(self.db)
                 if c["series_id"] == "NGWGPUS"]
        # The other months' corrections in May do not count: the year is its December value alone.
        self.assertEqual(found, [
            ("2027-04", -50.0, {"revision": 0.0, "realisation": -50.0, "correction": 0.0}),
            ("2027-05", 10.0, {"revision": 0.0, "realisation": 0.0, "correction": 10.0})])

    def test_a_yearly_change_is_split_only_when_both_years_are_complete(self):
        self.edition("2026-03", "2026-03-10", "2026-01", months=12, NGHHUUS=[3.0] * 12)
        self.edition("2026-04", "2026-04-07", "2026-02", months=12, NGHHUUS=[3.0] * 11 + [None])
        build_forecast_values(self.db)
        found = {(c["series_id"], c["year"]) for c in yearly_changes(self.db)}
        self.assertNotIn(("NGHHUUS", "2026"), found)  # April lacks December 2026
        self.assertIn(("BREPUUS", "2026"), found)

    def legacy_table_2(self, *rows):
        """The legacy price tables that hold the report's Table 2 yearly figures for Henry Hub and Brent."""
        with self.db:
            self.db.execute("CREATE TABLE steo_assets (edition, released_on, kind, sha256, url, local_path, "
                            "retrieved_at)")
            self.db.execute("CREATE TABLE steo_prices (edition, kind, sha256, series, unit, frequency, "
                            "reference_period, value, locator)")
            self.db.execute("INSERT INTO steo_assets VALUES ('2026-03', '2026-03-10', 'report', 'abc', "
                            "'https://www.eia.gov/outlooks/steo/archives/mar26.pdf', 'x', '2026-03-10')")
            self.db.executemany("INSERT INTO steo_prices VALUES ('2026-03', 'report', 'abc', ?, ?, 'annual', "
                                "'2026', ?, ?)", rows)

    def test_the_reports_own_yearly_figure_is_attached_with_its_cell(self):
        self.edition("2026-03", "2026-03-10", "2026-02", months=12, NGHHUUS=[4.0] * 12)
        build_forecast_values(self.db)
        without = {(f["series_id"], f["year"]): f for f in yearly_figures(self.db)}
        self.assertIsNone(without["NGHHUUS", "2026"]["reported"])  # an archive without the legacy table
        self.legacy_table_2(("NGHHUUS", "USD/MMBtu", 4.01, "PDF p.34, Table 2, Henry Hub Spot, 2026"))
        figures = {(f["series_id"], f["year"]): f for f in yearly_figures(self.db)}
        self.assertEqual(figures["NGHHUUS", "2026"]["value"], 4.0)
        self.assertEqual(figures["NGHHUUS", "2026"]["reported"], {
            "value": 4.01, "unit": "USD/MMBtu", "locator": "PDF p.34, Table 2, Henry Hub Spot, 2026",
            "sha256": "abc", "url": "https://www.eia.gov/outlooks/steo/archives/mar26.pdf"})
        self.assertIsNone(figures["TSEOTWH", "2026"]["reported"])  # Table 2 holds prices only

    def test_a_reported_figure_in_an_unexpected_unit_fails(self):
        self.edition("2026-03", "2026-03-10", "2026-02", months=12, NGHHUUS=[4.0] * 12)
        build_forecast_values(self.db)
        self.legacy_table_2(("NGHHUUS", "USD/Mcf", 4.1, "PDF p.34, Table 2, Henry Hub Spot (Mcf), 2026"))
        with self.assertRaisesRegex(ValueError, "unit"):
            yearly_figures(self.db)


if __name__ == "__main__":
    unittest.main()
