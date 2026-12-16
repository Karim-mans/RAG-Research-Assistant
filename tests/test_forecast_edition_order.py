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

    def test_first_reported_is_the_kept_copy_of_the_earliest_edition(self):
        # March came out on 10 March with February at 3.0 and was re-issued after April with 3.5. The archive keeps
        # only the re-issue, so March still reported February first, but at the re-issue's value.
        self.save("2026-03", "2026-03-10", fixtures.steo_workbook("2026-03", "2026-02",
                                                                  values=fixtures.every_series(2.0)))
        self.save("2026-04", "2026-04-07", fixtures.steo_workbook("2026-04", "2026-03",
                                                                  values=fixtures.every_series(12.0)))
        self.save("2026-03", "2026-04-20", fixtures.steo_workbook("2026-03", "2026-02",
                                                                  values=fixtures.every_series(2.5)),
                  name="mar26_base.xlsx", retrieved_at="2026-04-21T00:00:00+00:00")
        build_forecast_values(self.db)
        found = {o["target_period"]: o for o in outcomes(self.db) if o["series_id"] == "NGHHUUS"}
        first = found["2026-02"]["first_reported"]
        self.assertEqual((first["edition"], first["value"]), ("2026-03", 3.5))
        # January is history in both; the re-issue, published last, gives the latest outcome.
        self.assertEqual(found["2026-01"]["latest"]["edition"], "2026-03")
        self.assertEqual([c["from_edition"] for c in changes(self.db) if c["series_id"] == "NGHHUUS"][:1],
                         ["2026-03"])


if __name__ == "__main__":
    unittest.main()
