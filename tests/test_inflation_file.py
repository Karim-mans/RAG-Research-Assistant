"""The Inflation page's file, written from what the collectors saved: the ONS series and bulletins, the Treasury's averages
and the BLS index, all from saved copies of the real files, and EIA's index as its own workbooks give it."""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.daily.forecasts import build_economy
from scripts.economy import fed_projections
from scripts.economy.forecast_rules import RULES
from scripts.economy.inflation import write_inflation
from scripts.ingestion import cli
from scripts.forecasts import build_forecast_values
from scripts.ingestion.collectors import hmt_forecasts, ons
from scripts.ingestion.storage import prepare_database, store_article
from tests import test_forecast_values as reader
from tests.test_forecast_values import every_series, steo_workbook
from tests.test_fed_projections import PCE, hold
from tests.test_hmt_forecasts import AVERAGES, NAMED, GovUk

SAMPLES = Path(__file__).parent / "fixtures" / "collectors" / "ons"
ONS = "https://www.ons.gov.uk/economy/inflationandpriceindices/"
BULLETIN = ONS + "bulletins/consumerpriceinflation/october2026"
PAGES = {ONS + "bulletins/consumerpriceinflation/previousreleases": "previousreleases.htm", BULLETIN: "october2026.htm",
         ONS + "timeseries/d7g7/mm23/data": "d7g7.json", ONS + "timeseries/l55o/mm23/data": "l55o.json"}

BLS_COPY = (SAMPLES.parent / "bls" / "CUUR0000SA0.json").read_bytes()  # January 2025 to November 2026
BLS_API = "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0"
OCTOBER_2025 = ("the Bureau of Labor Statistics published no figure for October 2025, because of that year's lapse in "
                "government funding")
# EIA's index from September 2024 to December 2026, as its workbooks of January and November 2026 give it.
EIA_INDEX = {
    "2026-01": [3.14851, 3.15564, 3.16449, 3.17603, 3.19086, 3.19775, 3.19615, 3.20321, 3.2058, 3.215, 3.22132, 3.23364,
                3.24368, 3.2495242222, 3.2571718889, 3.2644148889, 3.271317, 3.277703, 3.283636, 3.288047, 3.293878,
                3.30006, 3.307191, 3.313622, 3.319954, 3.326354, 3.33236, 3.338141],
    "2026-11": [3.14732, 3.15631, 3.16528, 3.17604, 3.18961, 3.19679, 3.19785, 3.20302, 3.2062, 3.21435, 3.22169, 3.23291,
                3.24245, "-", 3.25063, 3.26031, 3.26588, 3.2746, 3.30293, 3.32407, 3.33979, 3.32568, 3.32813, 3.34131,
                3.36298, 3.3519068889, 3.354408, 3.356079],
}


def save_bls(db, raw, years):
    """A reply of the BLS data service, saved as its collector and the file preparation do."""
    store_article(db, {"source": "bls", "title": "CUUR0000SA0", "url": f"{BLS_API}?{years}", "published_on": None,
                       "metadata": {"document_id": f"file:bls:{years}", "document_type": "source_file"}}, raw)


def bls_reply(**values):
    """A reply holding these months (m2024_10="315.664"), in the form of the real one."""
    data = [{"year": month[1:5], "period": f"M{month[6:]}", "value": value} for month, value in values.items()]
    return json.dumps({"status": "REQUEST_SUCCEEDED", "message": [],
                       "Results": {"series": [{"seriesID": "CUUR0000SA0", "data": data}]}}).encode()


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
            self.assertEqual(write_inflation(db, self.folder), [])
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
        with patch.multiple(hmt_forecasts, MAX_SINGLE=0.5, MAX_SINGLE_NEWEST=2):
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

    def us(self, *copies, edition=None, also=lambda db: None):
        """The US part, from saved BLS copies and an edition of EIA's outlook."""
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
            for n, raw in enumerate(copies):
                save_bls(db, raw, f"startyear={2000 + n}")
            if edition:
                saver = unittest.TestCase()
                saver.db, saver.snapshots = db, 0
                last_history, released_on = {"2026-01": ("2025-12", "2026-01-13"), "2026-11": ("2026-10", "2026-11-10")}[edition]
                index = EIA_INDEX[edition]
                values = {code: [1.0] * len(index) for code in every_series(0)} | {"CICPIUS": index}
                reader.ForecastValuesTests.save(saver, edition, released_on, steo_workbook(
                    edition, last_history, first="2024-09", values=values, months=len(index)))
                build_forecast_values(db)
            also(db)
        return next((part for part in self.written()["parts"] if part["country"] == "us"), None)

    def test_the_official_us_rate_is_worked_out_from_the_index_and_carries_its_release(self):
        release = {"source": "bls", "title": "Consumer Price Index — September 2026", "published_on": "2026-10-14",
                   "url": "https://www.bls.gov/news.release/archives/cpi_10142026.htm",
                   "metadata": {"document_id": "bls:cpi_10142026.htm", "document_type": "cpi_release"}}
        us = self.us(BLS_COPY, also=lambda db: store_article(db, release, b""))
        figures = us["figures"]
        self.assertEqual((figures["series_id"], figures["unit"]), ("CUUR0000SA0", "%"))
        by_month = {v["period"]: v for v in figures["values"]}
        # 336.940 against 324.800 a year earlier; the release of 14 October 2026.
        self.assertAlmostEqual(by_month["2026-09"]["value"], 3.7376847, places=6)
        self.assertEqual((by_month["2026-09"]["released_on"], by_month["2026-09"]["url"], by_month["2026-09"]["missing"]),
                         ("2026-10-14", release["url"], None))
        self.assertAlmostEqual(by_month["2026-11"]["value"], 3.6770105, places=6)  # 336.040 against 324.122
        self.assertEqual((by_month["2026-11"]["released_on"], by_month["2026-11"]["url"]), (None, None))
        self.assertEqual(min(by_month), "2026-01")  # the copy's first year only gives the others their base
        self.assertIsNone(us["outlook"])

    def test_saved_copies_are_joined_the_newer_winning_and_both_months_without_a_rate_say_why(self):
        older = bls_reply(m2024_09="315.301", m2024_10="315.664", m2024_11="315.493", m2025_09="300.000")
        values = {v["period"]: v for v in self.us(older, BLS_COPY)["figures"]["values"]}
        self.assertAlmostEqual(values["2025-09"]["value"], 3.0126768, places=6)  # 324.800 against 315.301, not 300.000
        self.assertEqual((values["2025-10"]["value"], values["2025-10"]["missing"]), (None, OCTOBER_2025))
        self.assertEqual((values["2026-10"]["value"], values["2026-10"]["missing"]),
                         (None, f"it compares prices with October 2025, and {OCTOBER_2025}"))
        self.assertEqual(values["2025-12"]["missing"], "the site holds no figure for December 2024")

    def test_eias_rates_compare_two_months_of_the_same_edition_and_name_both_cells(self):
        outlook = self.us(edition="2026-11")["outlook"]
        self.assertEqual({k: outlook[k] for k in ("series_id", "unit", "edition", "released_on", "file_name", "sheet", "url")}, {
            "series_id": "CICPIUS", "unit": "%", "edition": "2026-11", "released_on": "2026-11-10",
            "file_name": "nov26_base.xlsx", "sheet": "9atab",
            "url": "https://www.eia.gov/outlooks/steo/archives/nov26_base.xlsx"})
        rates = {v["period"]: v for v in outlook["values"]}
        self.assertEqual(min(rates), "2025-09")  # no edition's index is compared with another's
        september = rates["2026-09"]
        self.assertAlmostEqual(september["value"], 3.7172508, places=6)  # 3.36298 / 3.24245
        self.assertEqual((september["kind"], september["index"], september["year_before"]),
                         ("history", {"value": 3.36298, "cell": "AA6"}, {"value": 3.24245, "cell": "O6"}))
        self.assertAlmostEqual(rates["2025-12"]["value"], 2.6533041, places=6)  # 3.26031 / 3.17604
        self.assertAlmostEqual(rates["2026-12"]["value"], 2.9374201, places=6)  # 3.356079 / 3.26031
        self.assertEqual(rates["2026-12"]["kind"], "forecast")
        self.assertEqual((rates["2025-10"]["value"], rates["2025-10"]["kind"], rates["2025-10"]["index"],
                          rates["2025-10"]["missing"]), (None, None, None, OCTOBER_2025))
        # October 2026's own index is EIA's estimate, made before the official figure came out.
        self.assertEqual((rates["2026-10"]["value"], rates["2026-10"]["kind"], rates["2026-10"]["index"]["value"]),
                         (None, "estimate", 3.3519068889))
        self.assertIn("October 2025", rates["2026-10"]["missing"])

    def test_an_edition_with_its_own_estimate_of_october_2025_labels_it_and_works_no_rate_out_from_it(self):
        rates = {v["period"]: v for v in self.us(edition="2026-01")["outlook"]["values"]}
        for month in ("2025-10", "2026-10"):
            self.assertIsNone(rates[month]["value"])
            self.assertIn(OCTOBER_2025, rates[month]["missing"])
        self.assertEqual((rates["2025-10"]["kind"], rates["2025-10"]["index"]), ("estimate", {"value": 3.2495242222, "cell": "P6"}))
        self.assertEqual((rates["2025-11"]["kind"], rates["2025-09"]["kind"]), ("estimate", "history"))
        self.assertAlmostEqual(rates["2025-11"]["value"], 2.9288097, places=6)  # 3.2571718889 / 3.16449

    def test_each_country_is_written_without_the_other(self):
        self.us(BLS_COPY)
        self.assertEqual([part["country"] for part in self.written()["parts"]], ["us"])
        self.archive.unlink()
        collected(self.archive)
        alone = self.written()["parts"]
        self.assertEqual([part["country"] for part in alone], ["uk"])
        self.us(BLS_COPY)
        self.assertEqual(self.written()["parts"][0], alone[0])

    def test_the_outlooks_release_and_link_are_those_of_the_workbook_its_values_were_read_from(self):
        def reissue(db):
            """EIA re-issues the edition's workbook, and that night's build of the values fails."""
            saver = unittest.TestCase()
            saver.db, saver.snapshots = db, 50
            reader.ForecastValuesTests.save(saver, "2026-11", "2026-11-20", b"a workbook nobody has read", "nov26v2_base.xlsx")
        outlook = self.us(edition="2026-11", also=reissue)["outlook"]
        self.assertEqual((outlook["released_on"], outlook["file_name"], outlook["url"]), (
            "2026-11-10", "nov26_base.xlsx", "https://www.eia.gov/outlooks/steo/archives/nov26_base.xlsx"))

    def test_the_feds_pce_projections_are_a_block_of_their_own_with_each_meetings_medians(self):
        def projections(db):
            hold(db)
            fed_projections.save(db)
        us = self.us(BLS_COPY, edition="2026-11", also=projections)
        block = us["projections"]
        self.assertEqual((block["series_id"], block["unit"]), ("FED_PCE_Q4", "%"))
        self.assertEqual([m["edition"] for m in block["meetings"]], list(PCE))
        for meeting in block["meetings"]:
            self.assertEqual({t["period"]: (t["median"]["value"], t["lowest"]["value"], t["highest"]["value"])
                              for t in meeting["targets"]}, {f"{year}-Q4": figures for year, figures in PCE[meeting["edition"]].items()})
        self.assertEqual(block["rule"], RULES["FED_PCE_Q4"].shown())
        # PCE is never in the consumer price blocks the CPI chart draws: their months are the BLS and EIA ones alone.
        drawn = json.dumps([us["figures"], us["outlook"]])
        self.assertNotIn("FED_PCE_Q4", drawn)
        self.assertNotIn("fomcprojtabl", drawn)
        self.assertTrue(all(len(v["period"]) == 7 for v in us["figures"]["values"] + us["outlook"]["values"]))

    def test_the_projections_alone_give_a_us_part_without_any_pce_or_cpi_figure(self):
        def projections(db):
            hold(db, statements_too=False)
            fed_projections.save(db)
        us = self.us(also=projections)
        self.assertEqual((us["figures"], us["outlook"], len(us["projections"]["meetings"])), (None, None, 7))

    def rebuilt(self, served, archive=None):
        """What a night stages when the file being served holds these bytes: its content or None, and the problem."""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "served").mkdir()
        (folder / "served" / "inflation.json").write_bytes(served)
        steps = SimpleNamespace(served_files=folder / "served", paths=SimpleNamespace(archive=archive or self.archive))
        problem = build_economy(steps, folder / "out", "inflation")
        staged = folder / "out" / "inflation.json"
        return staged.read_bytes() if staged.exists() else None, problem

    def test_a_served_file_that_cannot_be_read_counts_as_none_and_never_holds_up_the_next(self):
        self.us(BLS_COPY)
        good = (self.folder / "inflation.json").read_bytes()
        lost = self.folder / "nowhere" / "eia.sqlite3"
        for served in (b"{", b"\xff", b"[]", b"null", b'{"parts": null}', b'{"parts": {"uk": 1}}', b'{"parts": [1]}',
                       b'{"parts": [{"figures": null}]}', b'{"parts": [{"country": ["uk"]}]}'):
            with self.subTest(served):
                self.assertEqual(self.rebuilt(served), (good, None))
                staged, problem = self.rebuilt(served, archive=lost)
                self.assertIsNone(staged)
                self.assertIn("unable to open", problem)
        staged, problem = self.rebuilt(good, archive=lost)
        self.assertEqual(staged, good)
        self.assertIn("unable to open", problem)

    def test_an_archive_without_the_series_gives_no_file(self):
        with closing(sqlite3.connect(self.archive)) as db:
            cli.prepare_database(db)
            self.assertEqual(write_inflation(db, self.folder), [])
        self.assertFalse((self.folder / "inflation.json").exists())


if __name__ == "__main__":
    unittest.main()
