"""The Compare forecasters view's file as the nightly run writes it: each forecaster's figure for each edition and year,
the real yearly price once all of it is recorded, and the served file whenever the new one cannot be built.

EIA's workbooks are invented, one figure a month; the World Bank's spreadsheets are its own (tests/test_world_bank.py).
"""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts.daily.forecasts import build_forecasters
from scripts.daily.sections import SECTIONS
from scripts.forecasters import entered, file_format, store
from scripts.forecasters.file_format import problems
from scripts.forecasters.files import write_forecasters
from scripts.forecasts import build_forecast_values
from scripts.ingestion.collectors import world_bank
from scripts.ingestion.storage import prepare_database
from tests import test_forecast_values as reader
from tests.forecast_fixtures import WORLD_BANK
from tests.test_entered_forecasts import APPROVED

IMF = {"source_id": "imf_weo", "series_id": "IMF_WEO_OIL", "edition": "2026-10", "edition_name": "October 2026",
       "target_year": "2027", "copy": 1, "value": 83.1, "contributors": None, "published_on": "2026-10-13",
       "available_from": "2026-10-13", "url": "https://example.org/weo", "sha256": "", "locator": "Table 1.1",
       "retrieved_at": "2026-12-27"}


class ForecastersFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "eia.sqlite3"
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)

    def outlook(self, *editions, build=True):
        """Save EIA editions, each (edition, release day, last recorded month, Brent's 24 months from January 2026)."""
        with closing(sqlite3.connect(self.archive)) as db:
            saver = unittest.TestCase()
            saver.db, saver.snapshots = db, db.execute("SELECT count(*) FROM snapshots").fetchone()[0]
            for edition, day, history, brent in editions:
                values = {code: [3.0] * 24 for code in reader.every_series(1.0)} | {"BREPUUS": brent}
                reader.ForecastValuesTests.save(saver, edition, day, reader.steo_workbook(
                    edition, history, first="2026-01", values=values, months=24))
            if build:
                build_forecast_values(db)

    def world_bank(self, *urls):
        with closing(sqlite3.connect(self.archive)) as db:
            for url in urls or world_bank.EARLIER:
                store.save(db, world_bank.parse((WORLD_BANK / url.rsplit("/", 1)[1]).read_bytes(), url))
            with db:
                db.execute("INSERT OR REPLACE INTO source_refresh_state VALUES ('world_bank', '2026-12-28')")

    def change(self, sql, *args):
        with closing(sqlite3.connect(self.archive)) as db, db:
            db.execute(sql, args)

    def written(self, entered=()):
        out = self.folder / "written"
        out.mkdir(exist_ok=True)
        with closing(sqlite3.connect(self.archive)) as db:
            if not write_forecasters(db, out, entered):
                return None
        data = json.loads((out / "forecasters.json").read_text())
        self.assertEqual(problems(data), [])
        return {price["id"]: price for price in data["prices"]}

    def lines(self, price):
        """{forecaster: {(edition, year): value}}, each figure's newest copy."""
        return {f["series_id"]: {(e["edition"], g["year"]): g["value"] for e in f["editions"] for g in e["figures"]}
                for f in price["forecasters"]}

    def test_each_forecasters_figure_stands_under_its_edition_and_year(self):
        self.outlook(("2026-10", "2026-10-07", "2026-09", [60.0] * 12 + [72.0] * 12))
        self.world_bank()
        brent = self.lines(self.written()["brent"])
        self.assertEqual(list(brent), ["BREPUUS", "WB_BRENT"])
        self.assertEqual(brent["BREPUUS"], {("2026-10", "2026"): 60, ("2026-10", "2027"): 72})
        self.assertEqual(brent["WB_BRENT"], {
            ("2025-04", "2025"): 64, ("2025-04", "2026"): 60, ("2025-10", "2025"): 68, ("2025-10", "2026"): 60,
            ("2025-10", "2027"): 65, ("2026-04", "2026"): 86, ("2026-04", "2027"): 70, ("2026-10", "2026"): 91,
            ("2026-10", "2027"): 79, ("2026-10", "2028"): 70})
        gas = self.lines(self.written()["us_gas"])["WB_US_GAS"]
        self.assertEqual((gas["2026-10", "2027"], len(gas)), (3.7, 10))

    def test_a_figure_says_where_it_was_read_and_a_forecaster_when(self):
        self.outlook(("2026-10", "2026-10-07", "2026-09", [60.0] * 24))
        self.world_bank()
        eia, bank = self.written()["brent"]["forecasters"]
        self.assertEqual((bank["read_on"], eia["read_on"]), ("2026-12-28", None))
        edition = bank["editions"][-1]
        self.assertEqual((edition["name"], edition["published_on"], edition["url"]),
                         ("October 2026", "2026-10-28", world_bank.EARLIER[-1]))
        self.assertEqual(edition["figures"][0]["locator"], "Forecast vs CMO!K27")
        this_year, next_year = eia["editions"][0]["figures"]
        self.assertEqual((eia["editions"][0]["name"], this_year["recorded_months"], next_year["recorded_months"]),
                         ("October 2026", 9, 0))
        self.assertRegex(this_year["locator"], r"^2tab!C\d+:N\d+, averaged$")

    def test_the_real_price_waits_for_the_twelfth_month_and_comes_from_the_newest_edition(self):
        december = ("2026-12", "2026-12-08", "2026-11", [60.0] * 24)
        january = ("2027-01", "2027-01-12", "2026-11", [60.0] * 11 + [84.0] + [70.0] * 12)
        self.outlook(december, january)
        self.assertEqual(self.written()["brent"]["real"], {"series_id": "BREPUUS", "years": []})
        # January's edition came out after 2026, so what it still estimates for 2026 is no forecast of it.
        self.assertNotIn(("2027-01", "2026"), self.lines(self.written()["brent"])["BREPUUS"])
        self.outlook(("2027-02", "2027-02-09", "2027-01", [60.0] * 11 + [96.0] + [70.0] * 12))
        brent = self.written()["brent"]
        (real,) = brent["real"]["years"]
        self.assertEqual((real["year"], real["value"], real["edition"], real["published_on"]),
                         ("2026", 63, "2027-02", "2027-02-09"))
        self.assertEqual(self.lines(brent)["BREPUUS"],
                         {("2026-12", "2026"): 60, ("2026-12", "2027"): 60, ("2027-01", "2027"): 70, ("2027-02", "2027"): 70})

    def test_a_reissued_edition_says_so(self):
        self.outlook(("2026-09", "2026-10-02", "2026-08", [60.0] * 24), ("2026-10", "2026-10-07", "2026-09", [61.0] * 24))
        eia, = self.written()["brent"]["forecasters"]
        self.assertEqual([e.get("reissued") for e in eia["editions"]], [True, None])

    def test_a_corrected_figure_stands_after_the_first_unless_the_year_was_over(self):
        self.world_bank()
        for year, day in (("2027", "2027-01-05"), ("2026", "2027-01-05")):
            self.change("INSERT INTO forecaster_figures SELECT source_id, series_id, edition, edition_name, target_year, 2, 88, "
                        "contributors, published_on, ?, url, sha256, locator, retrieved_at FROM forecaster_figures "
                        "WHERE series_id = 'WB_BRENT' AND edition = '2026-10' AND target_year = ?", day, year)
        figures = self.written()["brent"]["forecasters"][0]["editions"][-1]["figures"]
        self.assertEqual([(f["year"], f["value"], f["available_from"], f.get("corrected")) for f in figures], [
            ("2026", 91, "2026-10-28", None), ("2027", 79, "2026-10-28", None), ("2027", 88, "2027-01-05", True),
            ("2028", 70, "2026-10-28", None)])

    def test_figures_entered_by_hand_join_the_others_with_their_own_mark(self):
        self.world_bank()
        brent = self.written(entered=[IMF])["brent"]
        self.assertEqual([(f["name"], f["counted"], f["read_on"]) for f in brent["forecasters"]],
                         [("World Bank", True, "2026-12-28"), ("IMF", False, "2026-12-27")])

    def test_an_archive_without_figures_gives_no_file(self):
        self.assertIsNone(self.written())

    def night(self, served):
        """Stage the file for a site that serves `served`, or nothing for None; returns what was staged and why the served
        file was kept or none built. What was left out of the staged file is kept in self.left_out."""
        for name in ("served", "out"):
            (self.folder / name).mkdir(exist_ok=True)
        if served is not None:
            (self.folder / "served" / "forecasters.json").write_text(served)
        steps = SimpleNamespace(served_files=self.folder / "served", paths=SimpleNamespace(archive=self.archive))
        problem, self.left_out = build_forecasters(steps, self.folder / "out")
        staged = self.folder / "out" / "forecasters.json"
        return staged.read_text() if staged.exists() else None, problem

    def test_a_first_night_that_cannot_build_the_file_does_not_say_that_one_is_kept(self):
        self.outlook(("2026-09", "2026-09-09", "2026-08", [60.0] * 24), build=False)
        self.assertEqual(self.night(None), (None, "Compare forecasters not built: ValueError: the saved values of EIA's "
                                                  "outlook are not those of the workbooks the archive holds"))

    def test_the_nightly_step_keeps_the_served_file_when_a_figure_cannot_be_right(self):
        self.world_bank()
        self.assertEqual(self.night("{}")[1], None)
        self.change("UPDATE forecaster_figures SET value = 7.9 WHERE locator = 'Forecast vs CMO!L27'")
        staged, problem = self.night('{"served": 1}')
        self.assertEqual(staged, '{"served": 1}')
        self.assertEqual(problem, "Compare forecasters not rebuilt, what is served is kept: ValueError: brent: WB_BRENT "
                                  "2026-10: 2027: 7.9 is no plausible price")

    def test_the_nightly_step_keeps_the_served_file_when_eias_newest_workbook_was_not_read(self):
        self.outlook(("2026-09", "2026-09-09", "2026-08", [60.0] * 24))
        self.assertIsNone(self.night("{}")[1])
        for unread in (("2026-10", "2026-10-07", "2026-09", [61.0] * 24),  # a new edition, then a re-issue
                       ("2026-09", "2026-10-20", "2026-08", [62.0] * 24)):
            with self.subTest(unread[:2]):
                self.outlook(unread, build=False)
                staged, problem = self.night('{"served": 1}')
                self.assertEqual(staged, '{"served": 1}')
                self.assertIn("are not those of the workbooks the archive holds", problem)
                with closing(sqlite3.connect(self.archive)) as db:
                    build_forecast_values(db)
                self.assertIsNone(self.night("{}")[1])

    def test_a_site_whose_archive_never_held_a_forecaster_is_rebuilt_with_the_figures_entered_by_hand_each_night(self):
        staged, problem = self.night(None)
        self.assertIsNone(problem)
        self.assertEqual([f["series_id"] for f in self.staged_lines()], ["AU_REQ_BRENT", "IMF_WEO_OIL"])
        self.assertEqual(self.night(staged), (staged, None))
        (self.folder / "entered.json").write_text("{")
        with patch.object(entered, "FILE", self.folder / "entered.json"):
            self.assertEqual(self.night(staged), (staged, "Compare forecasters not rebuilt, what is served is kept: "
                                                          "ValueError: the archive no longer holds any forecaster's figures"))
        self.assertRegex(self.left_out, "^Compare forecasters published without the figures entered by hand: JSONDecodeError: ")

    def test_the_nightly_step_keeps_the_served_file_when_the_figures_are_gone(self):
        staged, problem = self.night('{"served": 1}')
        self.assertEqual(staged, '{"served": 1}')
        self.assertIn("no longer holds any forecaster's figures", problem)

    def staged_lines(self):
        brent, = (price for price in json.loads((self.folder / "out" / "forecasters.json").read_text())["prices"]
                  if price["id"] == "brent")
        return brent["forecasters"]

    def test_the_nightly_step_publishes_the_figures_entered_by_hand_beside_the_others(self):
        self.world_bank()
        self.assertIsNone(self.night("{}")[1])
        lines = {f["series_id"]: f for f in self.staged_lines()}
        self.assertEqual(list(lines), ["WB_BRENT", "AU_REQ_BRENT", "IMF_WEO_OIL"])
        for series, approved in APPROVED.items():
            with self.subTest(series):
                self.assertEqual(sorted((e["edition"], e["published_on"], g["year"], g["value"])
                                        for e in lines[series]["editions"] for g in e["figures"]), sorted(approved))
                self.assertEqual(lines[series]["read_on"], "2026-12-27")
        self.assertEqual((lines["IMF_WEO_OIL"]["counted"], lines["AU_REQ_BRENT"]["counted"]), (False, True))
        self.assertIn("not Brent alone", lines["IMF_WEO_OIL"]["note"])

    def test_a_fault_in_the_figures_entered_by_hand_leaves_them_all_out_and_the_others_published(self):
        self.world_bank()
        faulty = json.loads(entered.FILE.read_text())
        faulty["series"][0]["editions"][0]["figures"][0]["value"] = 5850
        (self.folder / "entered.json").write_text(json.dumps(faulty))
        with patch.object(entered, "FILE", self.folder / "entered.json"):
            self.assertIsNone(self.night('{"served": 1}')[1])
        self.assertEqual([f["series_id"] for f in self.staged_lines()], ["WB_BRENT"])
        self.assertRegex(self.left_out, r"^Compare forecasters published without the figures entered by hand: EnteredError: "
                                        r".*5850 is no plausible price")
        self.night("{}")
        self.assertIsNone(self.left_out)

    def test_figures_entered_by_hand_that_would_make_the_file_too_big_are_left_out_and_the_others_published(self):
        self.world_bank()
        self.written()  # without the figures entered by hand
        alone = len((self.folder / "written" / "forecasters.json").read_bytes())
        with patch.dict(file_format.BUDGET, bytes=alone + 100):
            self.assertIsNone(self.night('{"served": 1}')[1])
        self.assertEqual([f["series_id"] for f in self.staged_lines()], ["WB_BRENT"])
        self.assertRegex(self.left_out, r"^Compare forecasters published without the figures entered by hand: ValueError: "
                                        r"forecasters.json: \d+ bytes, over the budget")

    def test_a_night_that_only_read_the_publishers_again_is_no_change_of_the_section(self):
        content = SECTIONS["forecasters"].content
        self.world_bank()
        self.night("{}")
        before = content(self.folder / "out")
        self.change("UPDATE source_refresh_state SET through_date = '2026-12-29'")
        self.night("{}")
        self.assertEqual(content(self.folder / "out"), before)
        self.change("UPDATE forecaster_figures SET value = 80 WHERE locator = 'Forecast vs CMO!L27'")
        self.night("{}")
        self.assertNotEqual(content(self.folder / "out"), before)


if __name__ == "__main__":
    unittest.main()
