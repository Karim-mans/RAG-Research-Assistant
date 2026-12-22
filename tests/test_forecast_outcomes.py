"""Outcomes come from the forecast values the STEO reader saves from tiny workbooks in a test archive."""

from contextlib import closing
import sqlite3
import unittest

from scripts.forecasts import build_forecast_values
from scripts.forecasts.outcomes import outcomes
from scripts.ingestion.storage import prepare_database
from tests import test_forecast_values as reader
from tests.test_forecast_values import every_series, steo_workbook


class OutcomeTests(unittest.TestCase):
    save = reader.ForecastValuesTests.save  # registers a workbook as the collector does

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0

    def henry_hub(self):
        return {o["target_period"]: o for o in outcomes(self.db) if o["series_id"] == "NGHHUUS"}

    def test_latest_and_first_reported_outcomes_carry_their_edition_and_cell(self):
        # Columns Jan to Apr 2026. February is forecast in the February edition, first recorded as history in
        # March (4.0, cell D8) and corrected in April (14.0). April is never history, so it has no outcome.
        self.save("2026-02", "2026-02-10", steo_workbook("2026-02", "2026-01", values=every_series(1.0)))
        march = self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        april = self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(13.0)))
        build_forecast_values(self.db)
        found = self.henry_hub()
        self.assertEqual(found["2026-02"], {
            "series_id": "NGHHUUS", "target_period": "2026-02",
            "latest": {"edition": "2026-04", "value": 14.0, "snapshot_id": april, "file_name": "apr26_base.xlsx",
                       "sheet": "2tab", "cell": "D8"},
            "first_reported": {"edition": "2026-03", "value": 4.0, "snapshot_id": march,
                               "file_name": "mar26_base.xlsx", "sheet": "2tab", "cell": "D8"}})
        self.assertEqual(found["2026-01"]["first_reported"]["edition"], "2026-02")
        self.assertEqual(found["2026-03"]["first_reported"], found["2026-03"]["latest"])
        self.assertNotIn("2026-04", found)
        # Three price series and the price index, January to March each; the other four's newest two months are EIA's
        # estimates.
        self.assertEqual(len(outcomes(self.db)), 4 * 3 + 4 * 1)

    def test_an_estimated_month_has_no_outcome_until_an_edition_records_the_real_figure(self):
        # Columns Jan to Apr 2026. March and April's editions call February historical, but for storage it is an estimate.
        self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(13.0)))
        self.save("2026-05", "2026-05-06", steo_workbook("2026-05", "2026-04", values=every_series(23.0)))
        build_forecast_values(self.db)
        storage = {o["target_period"]: o for o in outcomes(self.db) if o["series_id"] == "NGWGPUS"}
        self.assertEqual(sorted(storage), ["2026-01", "2026-02"])
        february = storage["2026-02"]
        self.assertEqual((february["first_reported"]["edition"], february["first_reported"]["value"]), ("2026-05", 24.0))
        self.assertEqual(self.henry_hub()["2026-02"]["first_reported"]["edition"], "2026-03")

    def test_a_blank_in_the_newest_edition_is_passed_over_and_observations_never_count(self):
        march = self.save("2026-03", "2026-03-10", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        # April leaves Henry Hub's February blank and records March. The API has daily prices for February, which
        # March records, and for April, which no edition records: neither may become an outcome.
        values = {**every_series(13.0), "NGHHUUS": [13.0, None, 15.0, 16.0]}
        self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=values))
        build_forecast_values(self.db)
        with self.db:
            self.db.executemany("INSERT INTO latest_observations VALUES ('NGHHUUS', ?, 'daily', 2.9, 'q')",
                                [("2026-02-16",), ("2026-04-02",)])
        found = self.henry_hub()
        self.assertEqual((found["2026-02"]["latest"]["edition"], found["2026-02"]["latest"]["value"]),
                         ("2026-03", 4.0))
        self.assertEqual(found["2026-02"]["latest"]["snapshot_id"], march)
        self.assertEqual(sorted(found), ["2026-01", "2026-02", "2026-03"])

    def test_a_reissued_edition_is_the_newest_but_still_reported_first(self):
        # A re-issued March edition released after April's is the newest for the latest outcome, while March,
        # whose original came out before April, still reported February first.
        self.save("2026-04", "2026-04-07", steo_workbook("2026-04", "2026-03", values=every_series(13.0)))
        self.save("2026-03", "2026-04-20", steo_workbook("2026-03", "2026-02", values=every_series(3.0)))
        build_forecast_values(self.db)
        found = self.henry_hub()["2026-02"]
        self.assertEqual((found["latest"]["edition"], found["first_reported"]["edition"]), ("2026-03", "2026-03"))


if __name__ == "__main__":
    unittest.main()
