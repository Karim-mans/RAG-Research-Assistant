"""The Inflation page's file, written from what the collectors saved: the ONS series and bulletins and the Treasury's
averages, all from saved copies of the real files."""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.economy.inflation import write_inflation
from scripts.ingestion import cli
from scripts.ingestion.collectors import hmt_forecasts, ons
from tests.test_hmt_forecasts import AVERAGES, NAMED, GovUk

SAMPLES = Path(__file__).parent / "fixtures" / "collectors" / "ons"
ONS = "https://www.ons.gov.uk/economy/inflationandpriceindices/"
BULLETIN = ONS + "bulletins/consumerpriceinflation/october2026"
PAGES = {ONS + "bulletins/consumerpriceinflation/previousreleases": "previousreleases.htm", BULLETIN: "october2026.htm",
         ONS + "timeseries/d7g7/mm23/data": "d7g7.json", ONS + "timeseries/l55o/mm23/data": "l55o.json"}

def collected(archive, treasury=None):
    """Collect October 2026's ONS release into an archive and, if given, the Treasury's file."""
    def read(url):
        return (SAMPLES / PAGES[url]).read_bytes() if url in PAGES else treasury(url)

    with patch.object(cli, "fetch", read), patch.object(ons, "REQUEST_INTERVAL", 0), \
            patch.object(hmt_forecasts, "REQUEST_INTERVAL", 0), redirect_stdout(io.StringIO()):
        cli.refresh("ons", date(2026, 11, 18), date(2026, 11, 18), archive, server=True)
        if treasury:
            cli.refresh("hmt_forecasts", None, date(2026, 12, 20), archive, server=True)


class InflationFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "eia.sqlite3"

    def written(self):
        with closing(sqlite3.connect(self.archive)) as db:
            write_inflation(db, self.folder)
        return json.loads((self.folder / "inflation.json").read_text())

    def test_uk_inflation_is_the_collected_series_with_each_months_release_and_source(self):
        collected(self.archive)
        uk, = self.written()["parts"]
        figures = uk["figures"]
        self.assertEqual((uk["country"], figures["series_id"], figures["unit"]), ("uk", "D7G7", "%"))
        self.assertEqual(figures["url"], ONS + "timeseries/d7g7/mm23")
        # The bulletin of 18 November 2026: prices rose by 3.6% in the 12 months to October.
        self.assertEqual(figures["values"][-1],
                         {"period": "2026-10", "value": 3.6, "released_on": "2026-11-18", "url": BULLETIN})
        # A month whose bulletin the archive does not hold has no release date, rather than a guessed one.
        september = figures["values"][-2]
        self.assertEqual((september["period"], september["value"], september["released_on"], september["url"]),
                         ("2026-09", 3.5, None, None))
        self.assertIsNone(uk["forecasts"])

    def test_the_forecasts_are_the_newest_editions_with_the_row_each_was_read_from(self):
        collected(self.archive, GovUk())
        forecasts = self.written()["parts"][0]["forecasts"]
        self.assertEqual((forecasts["series_id"], forecasts["edition"], forecasts["url"]),
                         ("HMT_CPI_Q4", "2026-11", AVERAGES))
        self.assertEqual([(t["period"], t["average"]["value"], t["lowest"]["value"], t["highest"]["value"])
                          for t in forecasts["targets"]],
                         [("2026-Q4", 3.691560592, 3.3, 4.0), ("2027-Q4", 2.7676049, 1.795188564, 4.0)])
        self.assertRegex(forecasts["targets"][0]["average"]["read_from"], r"^row \d+$")

    def test_a_forecast_without_a_usable_range_has_its_average_alone(self):
        treasury = GovUk()  # the file as it was when January 2019's edition was the newest
        rows = treasury.raw.splitlines(keepends=True)
        later = (b",46296,", b",46327,")
        treasury.raw = rows[0] + b"".join(r for r in rows[1:] if not any(day in r for day in later))
        with patch.object(hmt_forecasts, "MAX_SINGLE", 0.5):
            collected(self.archive, treasury)
        forecasts = self.written()["parts"][0]["forecasts"]
        self.assertEqual(forecasts["edition"], "2019-01")
        first = forecasts["targets"][0]
        self.assertEqual((first["period"], first["average"]["value"], first["lowest"], first["highest"]),
                         ("2018-Q4", 2.323334125, None, None))

    def test_no_named_forecaster_reaches_the_file(self):
        treasury = GovUk()
        treasury.raw += NAMED
        collected(self.archive, treasury)
        self.written()
        text = (self.folder / "inflation.json").read_text()
        for kept_out in ("Example Bank", "98.7654", "City"):
            self.assertNotIn(kept_out, text)

    def test_an_archive_without_the_series_gives_no_file(self):
        with closing(sqlite3.connect(self.archive)) as db:
            cli.prepare_database(db)
            self.assertFalse(write_inflation(db, self.folder))
        self.assertFalse((self.folder / "inflation.json").exists())


if __name__ == "__main__":
    unittest.main()
