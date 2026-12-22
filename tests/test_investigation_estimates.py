"""An investigation calls EIA's figure for a month already over an estimate, never a forecast."""

from contextlib import closing
import sqlite3
import unittest

from scripts.forecasts import build_forecast_values
from scripts.forecasts.investigation import Change, NotInvestigable, change_title, prepare
from scripts.ingestion.storage import prepare_database
from tests import test_forecast_values as reader
from tests.test_forecast_values import every_series, steo_workbook


class EstimatedMonthTests(unittest.TestCase):
    save = reader.ForecastValuesTests.save

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0
        for n, month in enumerate((3, 4, 5)):  # February 2026: 4, 14 and 24 billion cubic feet
            self.save(f"2026-0{month}", f"2026-0{month}-07",
                      steo_workbook(f"2026-0{month}", f"2026-0{month - 1}", values=every_series(3.0 + 10 * n)))
        build_forecast_values(self.db)

    def test_a_changed_estimate_and_its_replacement_are_worded_as_estimates(self):
        revised = prepare(self.db, Change("NGWGPUS", "2026-02", "revision", "2026-03", "2026-04"))
        self.assertIn("Why did EIA revise its estimate of Working natural gas", revised.question)
        self.assertEqual(change_title(*revised.figures),
                         "Why did the February 2026 gas storage estimate change between the March and April 2026 outlooks?")
        recorded = prepare(self.db, Change("NGWGPUS", "2026-02", "realisation", "2026-04", "2026-05"))
        self.assertIn("had estimated 14.0 billion cubic feet", recorded.question)
        self.assertIn("comparing the estimate in the April 2026", recorded.follow_up("Why?"))
        self.assertEqual(change_title(*recorded.figures), "Why did February 2026 gas storage differ from the April 2026 estimate?")

    def test_an_estimate_has_no_forecast_error(self):
        with self.assertRaisesRegex(NotInvestigable, "a month already over"):
            prepare(self.db, Change("NGWGPUS", "2026-02", "forecast_error", "2026-04", "2026-05"))


if __name__ == "__main__":
    unittest.main()
