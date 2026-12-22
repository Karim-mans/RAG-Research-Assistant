"""Forecast errors and accuracy come from the forecast values the STEO reader saves from tiny workbooks."""

from contextlib import closing
import sqlite3
import unittest

from scripts.forecasts import build_forecast_values
from scripts.forecasts.accuracy import accuracy, forecast_errors
from scripts.ingestion.storage import prepare_database
from tests import test_forecast_values as reader
from tests.test_forecast_values import every_series, steo_workbook


def henry_hub(values, base=100.0):
    """Every series at `base` for as many months (so none is missing), Henry Hub at the given values."""
    return {**{code: [base] * len(values) for code in every_series(base)}, "NGHHUUS": values}


def edition(month, last_history, values):
    """A workbook whose columns run from December 2025, one per value."""
    return steo_workbook(month, last_history, first="2025-12", values=henry_hub(values), months=len(values))


class ForecastErrorTests(unittest.TestCase):
    save = reader.ForecastValuesTests.save  # registers a workbook as the collector does

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0

    def three_editions(self):
        # Columns Dec 2025 to Apr 2026. January's edition forecasts January to April. February's records January
        # as history (4.0); March's corrects January to 5.0 and first records February (6.0).
        self.january = self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", [1.0, 2.0, 2.5, 3.0, 3.5]))
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [1.0, 4.0, 4.5, 4.0, 4.0]))
        self.save("2026-03", "2026-03-10", edition("2026-03", "2026-02", [1.0, 5.0, 6.0, 4.0, 4.0]))
        build_forecast_values(self.db)

    def errors(self, **kwargs):
        return {(e["edition"], e["target_period"]): e for e in forecast_errors(self.db, **kwargs)
                if e["series_id"] == "NGHHUUS"}

    def test_an_error_is_the_forecast_minus_the_latest_outcome_with_the_first_reported_beside_it(self):
        self.three_editions()
        found = self.errors()
        january = found["2026-01", "2026-01"]
        self.assertEqual(january["horizon"], 0)
        self.assertEqual(january["forecast"], {"edition": "2026-01", "value": 2.0, "snapshot_id": self.january,
                                               "file_name": "jan26_base.xlsx", "sheet": "2tab", "cell": "D8"})
        self.assertEqual((january["latest"]["error"], january["latest"]["outcome"]["edition"],
                          january["latest"]["outcome"]["cell"]), (-3.0, "2026-03", "D8"))
        self.assertAlmostEqual(january["latest"]["percentage_error"], -60.0)
        self.assertEqual((january["first_reported"]["error"], january["first_reported"]["outcome"]["edition"]),
                         (-2.0, "2026-02"))
        self.assertAlmostEqual(january["first_reported"]["percentage_error"], -50.0)
        # February was forecast twice: one month ahead by January's edition, in its own month by February's.
        self.assertEqual((found["2026-01", "2026-02"]["horizon"], found["2026-01", "2026-02"]["latest"]["error"]),
                         (1, -3.5))
        self.assertEqual((found["2026-02", "2026-02"]["horizon"], found["2026-02", "2026-02"]["latest"]["error"]),
                         (0, -1.5))
        # December is history in every edition; March and April are never history, so they have no error.
        self.assertEqual(sorted(found), [("2026-01", "2026-01"), ("2026-01", "2026-02"), ("2026-02", "2026-02")])

    def test_a_forecast_for_a_month_before_its_edition_fails_the_build(self):
        # March's edition says its history ends in January, so it forecasts February, a month before its own.
        self.save("2026-03", "2026-03-10", edition("2026-03", "2026-01", [1.0, 5.0, 6.0, 4.0, 4.0]))
        self.save("2026-04", "2026-04-07", edition("2026-04", "2026-03", [1.0, 5.0, 6.0, 4.0, 4.0]))
        build_forecast_values(self.db)
        with self.assertRaisesRegex(ValueError, "The 2026-03 edition forecasts .* for 2026-02, before its own month"):
            forecast_errors(self.db)

    def test_an_estimate_of_a_month_already_over_is_neither_scored_nor_scored_against(self):
        # Columns Dec 2025 to Apr 2026. For generation the last two historical months are estimates, so January is first
        # recorded in April's edition; March's estimate of it (5.0) is no forecast and February has no outcome yet.
        def generation(month, last_history, values):
            return steo_workbook(month, last_history, first="2025-12", months=5,
                                 values={**henry_hub([1.0] * 5), "TSEOTWH": values})
        self.save("2026-01", "2026-01-13", generation("2026-01", "2025-12", [1.0, 2.0, 2.5, 3.0, 3.5]))
        self.save("2026-03", "2026-03-10", generation("2026-03", "2026-02", [1.0, 5.0, 6.0, 4.0, 4.0]))
        self.save("2026-04", "2026-04-07", generation("2026-04", "2026-03", [1.0, 8.0, 7.0, 6.0, 4.0]))
        build_forecast_values(self.db)
        found = [e for e in forecast_errors(self.db) if e["series_id"] == "TSEOTWH"]
        self.assertEqual([(e["edition"], e["target_period"], e["latest"]["error"], e["first_reported"]["outcome"]["edition"])
                          for e in found], [("2026-01", "2026-01", -6.0, "2026-04")])

    def test_accuracy_can_use_the_first_reported_outcome(self):
        self.three_editions()
        band = {a["band"]: a for a in accuracy(self.db, outcome="first_reported")
                if a["series_id"] == "NGHHUUS"}["0-3"]
        # January's January against 4.0 (not 5.0), and February's two forecasts against 6.0.
        self.assertEqual((band["outcome"], band["count"]), ("first_reported", 3))
        self.assertAlmostEqual(band["mean_error"], (-2.0 - 3.5 - 1.5) / 3)
        self.assertEqual({c["outcome"]["edition"] for c in band["cells"]}, {"2026-02", "2026-03"})


class AccuracyTests(unittest.TestCase):
    save = reader.ForecastValuesTests.save

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0
        # January 2026's edition forecasts January 2026 to February 2027, 0 to 13 months ahead: below the outcome
        # by the horizon up to three months ahead, above it by the horizon after that. March 2027's edition
        # records every one of those months as 10.0. The API's daily price for March 2027, which no edition
        # records, must not count.
        forecasts = [10.0] + [10.0 - h if h <= 3 else 10.0 + h for h in range(14)]
        self.save("2026-01", "2026-01-13", edition("2026-01", "2025-12", forecasts))
        self.save("2027-03", "2027-03-09", edition("2027-03", "2027-02", [10.0] * 16))
        build_forecast_values(self.db)
        with self.db:
            self.db.execute("INSERT INTO latest_observations VALUES ('NGHHUUS', '2027-03-02', 'daily', 99.0, 'q')")

    def bands(self, **kwargs):
        return {a["band"]: a for a in accuracy(self.db, **kwargs) if a["series_id"] == "NGHHUUS"}

    def test_each_band_has_its_mean_error_mean_absolute_percentage_error_and_count(self):
        bands = self.bands()
        self.assertEqual(list(bands), ["0-3", "4-6", "7-12", "13+"])
        found = {name: (b["count"], b["mean_error"], b["mean_absolute_percentage_error"])
                 for name, b in bands.items()}
        # Errors 0, -1, -2, -3 up to three months ahead: under on average by 1.5, off by 15% of 10.
        self.assertEqual(found, {"0-3": (4, -1.5, 15.0), "4-6": (3, 5.0, 50.0), "7-12": (6, 9.5, 95.0),
                                 "13+": (1, 13.0, 130.0)})
        self.assertEqual((bands["13+"]["editions"], bands["13+"]["target_periods"]), (1, 1))
        self.assertEqual((bands["4-6"]["outcome"], bands["4-6"]["unit"]), ("latest", "dollars per million Btu"))

    def test_each_band_states_the_months_and_editions_it_covers(self):
        bands = self.bands()
        self.assertEqual({name: (b["count"], b["target_periods"], b["evaluation_period"]) for name, b in bands.items()},
                         {"0-3": (4, 4, {"from": "2026-01", "through": "2026-04"}),
                          "4-6": (3, 3, {"from": "2026-05", "through": "2026-07"}),
                          "7-12": (6, 6, {"from": "2026-08", "through": "2027-01"}),
                          "13+": (1, 1, {"from": "2027-02", "through": "2027-02"})})
        # Each band rests on different months here, so no two are comparable like for like.
        self.assertTrue(all(b["periods_differ_between_bands"] for b in bands.values()))

    def test_bands_without_forecasts_are_left_out_of_the_comparison(self):
        # Only January and February stay forecast, both in the 0-3 band, so no other band covers other months.
        self.db.execute("DELETE FROM forecast_values WHERE series_id = 'NGHHUUS' AND kind = 'forecast' "
                        "AND target_period > '2026-02'")
        bands = self.bands()
        self.assertFalse(bands["0-3"]["periods_differ_between_bands"])
        self.assertIsNone(bands["13+"]["evaluation_period"])

    def test_a_band_records_every_cell_it_used(self):
        band = self.bands()["13+"]
        self.assertEqual(band["cells"], [{
            "forecast": {"edition": "2026-01", "value": 23.0, "snapshot_id": 101, "file_name": "jan26_base.xlsx",
                         "sheet": "2tab", "cell": "Q8"},
            "outcome": {"edition": "2027-03", "value": 10.0, "snapshot_id": 102, "file_name": "mar27_base.xlsx",
                        "sheet": "2tab", "cell": "Q8"}}])

    def test_bands_under_the_stated_minimum_of_target_months_are_flagged_thin(self):
        bands = self.bands(min_target_periods=4)
        self.assertEqual({name: b["thin"] for name, b in bands.items()},
                         {"0-3": False, "4-6": True, "7-12": False, "13+": True})
        self.assertEqual(bands["0-3"]["min_target_periods"], 4)

    def test_many_forecasts_of_few_months_are_still_thin(self):
        # February's edition forecasts June to August 4 to 6 months ahead, January's May to July: six forecasts
        # of only four months, so under a minimum of five months the band is thin.
        self.save("2026-02", "2026-02-10", edition("2026-02", "2026-01", [10.0] * 15))
        build_forecast_values(self.db)
        band = self.bands(min_target_periods=5)["4-6"]
        self.assertEqual((band["count"], band["editions"], band["target_periods"], band["thin"]), (6, 2, 4, True))

    def test_a_band_with_no_forecasts_has_no_figures_rather_than_zeros(self):
        self.db.execute("DELETE FROM forecast_values WHERE series_id = 'NGHHUUS' AND target_period = '2027-02'")
        band = self.bands()["13+"]
        self.assertEqual((band["count"], band["mean_error"], band["mean_absolute_percentage_error"], band["thin"],
                          band["cells"]), (0, None, None, True, []))


if __name__ == "__main__":
    unittest.main()
