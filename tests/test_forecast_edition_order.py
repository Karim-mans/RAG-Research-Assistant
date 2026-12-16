"""Changes and outcomes agree on the order of editions when an edition is re-issued after the next one."""

import unittest

from scripts.forecasts import build_forecast_values
from scripts.forecasts.changes import changes, yearly_changes
from scripts.forecasts.outcomes import outcomes
import tests.test_forecast_values as fixtures


class ReissuedEditionTests(unittest.TestCase):
    setUp = fixtures.ForecastValuesTests.setUp
    save = fixtures.ForecastValuesTests.save

    def test_a_reissued_edition_keeps_its_place_between_editions(self):
        # April came out on 7 April; March was re-issued on 20 April, after it. The archive keeps only the re-issue.
        april = {code: [4.0] * 12 for code in fixtures.every_series(0)}
        march = {code: [3.0] * 12 for code in fixtures.every_series(0)}
        self.save("2026-04", "2026-04-07", fixtures.steo_workbook("2026-04", "2026-03", months=12, values=april))
        self.save("2026-03", "2026-04-20", fixtures.steo_workbook("2026-03", "2026-02", months=12, values=march))
        build_forecast_values(self.db)
        # March is compared with April, not April with March: March 2026 is realised, never un-recorded.
        henry_hub = [(c["from_edition"], c["to_edition"], c["target_period"], c["kind"])
                     for c in changes(self.db) if c["series_id"] == "NGHHUUS"]
        self.assertEqual(henry_hub[:4], [("2026-03", "2026-04", "2026-01", "correction"),
                                         ("2026-03", "2026-04", "2026-02", "correction"),
                                         ("2026-03", "2026-04", "2026-03", "realisation"),
                                         ("2026-03", "2026-04", "2026-04", "revision")])
        year = next(c for c in yearly_changes(self.db) if c["series_id"] == "NGHHUUS")
        self.assertEqual((year["from_edition"], year["to_edition"], year["total"]), ("2026-03", "2026-04", 1.0))
        self.assertAlmostEqual(year["parts"]["correction"], 2 / 12)
        self.assertAlmostEqual(year["parts"]["realisation"], 1 / 12)
        self.assertAlmostEqual(year["parts"]["revision"], 9 / 12)
        # Outcomes: February was first reported by March; the re-issue, published last, is the latest outcome.
        february = next(o for o in outcomes(self.db) if (o["series_id"], o["target_period"]) == ("NGHHUUS", "2026-02"))
        self.assertEqual((february["first_reported"]["edition"], february["latest"]["edition"]),
                         ("2026-03", "2026-03"))


if __name__ == "__main__":
    unittest.main()
