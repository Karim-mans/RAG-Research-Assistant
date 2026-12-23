"""EIA's US consumer price index in the forecast values table. The values are those of EIA's own workbooks: the months of
late 2025 and, a year later, 2026, as the editions named give them."""

from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

from scripts.forecasts import build_forecast_values
from scripts.forecasts.accuracy import forecast_errors
from scripts.forecasts.changes import changes, yearly_figures
from scripts.forecasts.outcomes import outcomes
from scripts.ingestion.storage import prepare_database
from tests import test_forecast_values as reader
from tests.test_forecast_values import every_series, steo_workbook

# September to December 2025, as each edition's workbook gives them. The outlook comes out before the official figure for
# its last "historical" month, which is then EIA's own estimate: it has more decimals than the official index can have.
EDITIONS = {
    "2025-11": ("2025-11-12", "2025-10", [3.24368, 3.2497297037, 3.257772, 3.265584]),
    "2025-12": ("2025-12-09", "2025-11", [3.24368, 3.2489362963, 3.2567707407, 3.265965]),
    "2026-01": ("2026-01-13", "2025-12", [3.24368, 3.2495242222, 3.2571718889, 3.2644148889]),
    "2026-02": ("2026-02-10", "2025-12", [3.24368, "-", 3.25031, 3.2603]),
}


class PriceIndexTests(unittest.TestCase):
    save = reader.ForecastValuesTests.save  # registers a workbook as the collector does

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.snapshots = 0

    def build(self, **changed):
        for edition, (released_on, last_history, index) in EDITIONS.items():
            values = {**every_series(3.0), "CICPIUS": index, **changed}
            self.save(edition, released_on, steo_workbook(edition, last_history, first="2025-09", values=values))
        build_forecast_values(self.db)

    def recorded(self, edition):
        return self.db.execute("SELECT target_period, value, kind, cell FROM forecast_values "
                               "WHERE series_id = 'CICPIUS' AND edition = ? ORDER BY 1", (edition,)).fetchall()

    def test_an_estimate_of_a_past_month_is_a_forecast_and_a_published_one_history(self):
        self.build()
        self.assertEqual(self.recorded("2025-12"), [
            ("2025-09", 3.24368, "history", "C6"), ("2025-10", 3.2489362963, "forecast", "D6"),
            ("2025-11", 3.2567707407, "forecast", "E6"), ("2025-12", 3.265965, "forecast", "F6")])

    def test_a_dash_is_no_figure_and_any_other_text_still_fails(self):
        self.build()
        self.assertEqual([row[0] for row in self.recorded("2026-02")], ["2025-09", "2025-11", "2025-12"])
        for changed in ({"CICPIUS": [3.24368, "NA", 3.25031, 3.2603]}, {"NGHHUUS": [3.0, "-", 3.1, 3.2]}):
            self.setUp()
            with self.subTest(changed), self.assertRaisesRegex(ValueError, "not a number"):
                self.build(**changed)

    def test_october_2025_has_no_outcome_whatever_its_decimals_and_no_estimate_becomes_one(self):
        self.build()
        found = {o["target_period"]: o for o in outcomes(self.db) if o["series_id"] == "CICPIUS"}
        self.assertEqual(sorted(found), ["2025-09", "2025-11", "2025-12"])
        # First recorded as published in February 2026, not in the editions that held EIA's estimates.
        self.assertEqual((found["2025-11"]["first_reported"]["edition"], found["2025-11"]["first_reported"]["value"]),
                         ("2026-02", 3.25031))
        self.setUp()
        self.build(CICPIUS=[3.24368, 3.2497, 3.25031, 3.2603])
        self.assertNotIn("2025-10", {o["target_period"] for o in outcomes(self.db) if o["series_id"] == "CICPIUS"})

    def test_the_month_becoming_published_is_the_realisation(self):
        self.build()
        november = [(c["to_edition"], c["kind"]) for c in changes(self.db)
                    if (c["series_id"], c["target_period"]) == ("CICPIUS", "2025-11")]
        self.assertEqual(november, [("2025-12", "revision"), ("2026-01", "revision"), ("2026-02", "realisation")])
        lacking = {f["edition"]: f["missing"] for f in yearly_figures(self.db)
                   if f["series_id"] == "CICPIUS" and f["year"] == "2025"}
        self.assertIn("2025-10", lacking["2026-02"])

    def test_an_estimate_that_happens_to_have_few_decimals_is_still_one_while_a_later_edition_estimates_the_month(self):
        lucky = {**EDITIONS, "2025-12": ("2025-12-09", "2025-11", [3.24368, 3.2489362963, 3.25677, 3.265965])}
        with patch.dict(EDITIONS, lucky):
            self.build()
        self.assertEqual([c["kind"] for c in changes(self.db) if (c["series_id"], c["target_period"]) == ("CICPIUS", "2025-11")],
                         ["revision", "revision", "realisation"])
        november = next(o for o in outcomes(self.db) if (o["series_id"], o["target_period"]) == ("CICPIUS", "2025-11"))
        self.assertEqual(november["first_reported"]["edition"], "2026-02")

    def test_the_index_stays_out_of_the_energy_series_errors(self):
        self.build()
        self.assertNotIn("CICPIUS", {e["series_id"] for e in forecast_errors(self.db)})


if __name__ == "__main__":
    unittest.main()
