"""The Interest rates page's file, written from what the collectors saved: Bank Rate from saved downloads of the Bank of
England Database (tests/fixtures/collectors/boe_database/) and the Treasury's averages from rows of its real file."""

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from scripts.daily.forecasts import build_economy
from scripts.economy.forecast_rules import RULES
from scripts.economy import fed_projections
from scripts.economy.rates import write_rates
from scripts.ingestion.collectors import boe_database
from scripts.ingestion.storage import prepare_database, store_article
from tests.test_boe_database import collected as bank_collected
from tests.test_fed_projections import HELD, RATE, hold, statements
from tests.test_hmt_forecasts import AVERAGES, NAMED_RATE, GovUk
from tests.test_inflation_file import collected as treasury_collected

# A value's link is the Database's download of its year.
YEARS = {year: boe_database.series_url("IUDBEDR", date(year, 1, 1), date(year, 12, 31)) for year in (2025, 2026)}
# The Bank's own publications, which the site may link to but not show: a minutes page and a Monetary Policy Report,
# each stating a rate and a projection in words and in a table, as the `boe` collector saves them.
MINUTES = {"source": "boe", "title": "Monetary Policy Summary and minutes - November 2026",
           "url": "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026",
           "published_on": "2026-11-05",
           "paragraphs": ["The MPC voted by a majority of 6–3 to increase Bank Rate by 0.25 percentage points, to 4.1234%."],
           "tables": [{"ordinal": 1, "caption": "Bank Rate", "rows": [[{"text": "Date"}, {"text": "Per cent"}],
                                                                       [{"text": "05 Nov 2026"}, {"text": "4.1234"}]]}],
           "metadata": {"document_id": "boe:minutes-november-2026", "document_type": "minutes", "series_id": "IUDBEDR"}}
REPORT = {"source": "boe", "title": "Monetary Policy Report - November 2026",
          "url": "https://www.bankofengland.co.uk/monetary-policy-report/2026/november-2026-monetary-policy-report",
          "published_on": "2026-11-05",
          "paragraphs": ["CPI inflation is projected to fall to 2.3456% in two years' time, with Bank Rate at 3.4567%."],
          "metadata": {"document_id": "boe:mpr-november-2026", "document_type": "monetary_policy_report"}}


class RatesFileTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "eia.sqlite3"
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)

    def collect(self, bank=True, treasury=None, also=lambda db: None):
        if treasury:
            treasury_collected(self.archive, treasury)  # the ONS release too, which this page does not read
        with closing(sqlite3.connect(self.archive)) as db:
            if bank:
                bank_collected(db)
            also(db)

    def written(self):
        with closing(sqlite3.connect(self.archive)) as db:
            self.assertEqual(write_rates(db, self.folder), [])
        path = self.folder / "rates.json"
        return json.loads(path.read_text()) if path.exists() else None

    def test_bank_rate_is_the_first_day_held_and_each_change_with_the_download_it_was_read_from(self):
        self.collect()
        uk, = self.written()["parts"]
        rate = uk["rate"]
        self.assertEqual((uk["country"], rate["series_id"], rate["unit"]), ("uk", "IUDBEDR", "%"))
        # The saved downloads: 4.75% on the first business day of 2025, four cuts that year and a rise in November 2026.
        self.assertEqual([(v["day"], v["value"], v["changed"]) for v in rate["values"]],
                         [("2025-01-02", 4.75, False), ("2025-02-06", 4.5, True), ("2025-05-08", 4.25, True),
                          ("2025-08-07", 4.0, True), ("2025-12-18", 3.75, True), ("2026-11-05", 4.0, True)])
        self.assertEqual([v["url"] for v in rate["values"]], [YEARS[2025]] * 5 + [YEARS[2026]])
        self.assertEqual(rate["url"], YEARS[2026])
        self.assertEqual(rate["read_on"], "2026-12-14")  # the day the downloads were found
        self.assertIsNone(uk["forecasts"])

    def test_the_rate_is_known_to_the_last_day_any_database_series_was_saved(self):
        # Bank Rate is read first in every run, so a monthly series saved later in the run vouches for it; its own year
        # is saved again only when the rate changes.
        self.assertEqual(next(iter(boe_database.SERIES)), "IUDBEDR")

        def later(db):
            doc = json.loads(db.execute("SELECT document_json FROM snapshots WHERE document_json ->> "
                                        "'$.metadata.document_id' = 'boe_database:IUMBV34:2026'").fetchone()[0])
            doc.update(published_on="2027-01-12", paragraphs=[*doc["paragraphs"], "December's value."])
            store_article(db, doc, b"a later download")
        self.collect(also=later)
        self.assertEqual(self.written()["parts"][0]["rate"]["read_on"], "2027-01-12")

    def test_a_years_first_day_is_no_change_when_the_year_before_is_not_held(self):
        def without_2025(db):
            db.execute("DELETE FROM snapshots WHERE document_json ->> '$.metadata.document_id' = 'boe_database:IUDBEDR:2025'")
            db.commit()
        self.collect(also=without_2025)
        rate = self.written()["parts"][0]["rate"]
        self.assertEqual([(v["day"], v["value"], v["changed"]) for v in rate["values"]],
                         [("2026-01-02", 3.75, False), ("2026-11-05", 4.0, True)])

    def test_the_newest_copy_of_a_year_is_read(self):
        def revised(db):
            doc = json.loads(db.execute("SELECT document_json FROM snapshots WHERE document_json ->> "
                                        "'$.metadata.document_id' = 'boe_database:IUDBEDR:2026'").fetchone()[0])
            doc["tables"][0]["rows"].append([boe_database.cell("17 Dec 2026"), boe_database.cell("3.75")])
            store_article(db, doc, b"a later download")
        self.collect(also=revised)
        values = self.written()["parts"][0]["rate"]["values"]
        self.assertEqual([(v["day"], v["value"]) for v in values[-2:]], [("2026-11-05", 4.0), ("2026-12-17", 3.75)])

    def test_the_forecasts_are_the_treasurys_newest_edition_with_their_rows_and_rule(self):
        self.collect(treasury=GovUk())
        forecasts = self.written()["parts"][0]["forecasts"]
        self.assertEqual((forecasts["series_id"], forecasts["edition"], forecasts["url"]),
                         ("HMT_BANK_RATE_Q4", "2026-11", AVERAGES))
        self.assertEqual([(t["period"], t["average"]["value"], t["lowest"]["value"], t["highest"]["value"])
                          for t in forecasts["targets"]],
                         [("2026-Q4", 3.939163333, 3.75, 4.0), ("2027-Q4", 4.064165, 3.75, 4.5)])
        self.assertRegex(forecasts["targets"][1]["highest"]["read_from"], r"^row \d+$")
        # Not settled yet, so nothing is compared with an outcome and the file says why.
        self.assertEqual(forecasts["rule"], RULES["HMT_BANK_RATE_Q4"].shown())
        self.assertIsNone(forecasts["rule"]["outcome"])
        self.assertIn("level in Q4", forecasts["rule"]["stated"])
        self.assertTrue(forecasts["rule"]["why_not_scored"])

    def test_no_named_forecaster_reaches_the_file(self):
        treasury = GovUk()
        treasury.raw += NAMED_RATE
        self.collect(treasury=treasury)
        text = (self.folder / "rates.json").read_text() if self.written() else ""
        for kept_out in ("Example Bank", "7.6543", "City", "3.969690909"):
            self.assertNotIn(kept_out, text)

    def test_no_bank_of_england_minutes_or_forecasts_are_read_or_written(self):
        def bank_publications(db):
            store_article(db, MINUTES, b"<html>minutes</html>")
            store_article(db, REPORT, b"<html>report</html>")
        self.collect(also=bank_publications)
        text = (self.folder / "rates.json").read_text() if self.written() else ""
        for kept_out in ("4.1234", "2.3456", "3.4567", "minutes", "monetary-policy-report", "Monetary Policy", "boe:"):
            self.assertNotIn(kept_out, text)
        # Even when they are all the archive has of Bank Rate, they give no file.
        with closing(sqlite3.connect(self.archive)) as db:
            db.execute("DELETE FROM snapshots WHERE document_json ->> '$.source' = 'boe_database'")
            db.commit()
        (self.folder / "rates.json").unlink()
        self.assertIsNone(self.written())

    def test_an_archive_without_bank_rate_or_its_forecasts_gives_no_file(self):
        self.assertIsNone(self.written())

    def test_the_nightly_step_keeps_the_served_file_when_the_archive_cannot_be_read(self):
        self.collect()
        self.written()
        good = (self.folder / "rates.json").read_bytes()
        (self.folder / "served").mkdir()
        (self.folder / "served" / "rates.json").write_bytes(good)
        steps = SimpleNamespace(served_files=self.folder / "served",
                                paths=SimpleNamespace(archive=self.folder / "nowhere" / "eia.sqlite3"))
        problem = build_economy(steps, self.folder / "out", "rates")
        self.assertEqual((self.folder / "out" / "rates.json").read_bytes(), good)
        self.assertRegex(problem, r"^Interest rates page not rebuilt, what is served is kept: .*unable to open")


STATEMENT = "https://www.federalreserve.gov/newsevents/pressreleases/monetary{}a.htm"


def goals_release():
    """The archive's copy of the release of 22 August 2025, saved as a statement though it sets no rate."""
    return json.loads((HELD / "monetary20250822a.json").read_text())


class FederalReserveTest(unittest.TestCase):
    """The US part, from the statements and projection pages the archive holds (tests/fixtures/collectors/fed/held/)."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(self.folder / "eia.sqlite3")))
        prepare_database(self.db)

    def us(self, **held):
        hold(self.db, **held)
        fed_projections.save(self.db)
        self.assertEqual(write_rates(self.db, self.folder), [])
        parts = json.loads((self.folder / "rates.json").read_text())["parts"]
        return next(part for part in parts if part["country"] == "us")

    def test_the_rate_is_the_middle_of_each_statements_target_range_with_the_statement_and_its_day(self):
        rate = self.us()["rate"]
        self.assertEqual((rate["series_id"], rate["unit"], rate["url"]), ("FED_TARGET_RANGE", "%", STATEMENT.format("20261028")))
        # Read by hand from the fifteen statements: 4-1/4 to 4-1/2 percent held to July 2025, three cuts of a quarter
        # point, held through 2026 to July, a rise in September.
        self.assertEqual([(v["day"], v["decision"], v["low"], v["high"], v["middle"]) for v in rate["values"]], [
            ("2025-01-29", "maintain", 4.25, 4.5, 4.375), ("2025-03-19", "maintain", 4.25, 4.5, 4.375),
            ("2025-05-07", "maintain", 4.25, 4.5, 4.375), ("2025-06-18", "maintain", 4.25, 4.5, 4.375),
            ("2025-07-30", "maintain", 4.25, 4.5, 4.375), ("2025-09-17", "lower", 4.0, 4.25, 4.125),
            ("2025-10-29", "lower", 3.75, 4.0, 3.875), ("2025-12-10", "lower", 3.5, 3.75, 3.625),
            ("2026-01-28", "maintain", 3.5, 3.75, 3.625), ("2026-03-18", "maintain", 3.5, 3.75, 3.625),
            ("2026-04-29", "maintain", 3.5, 3.75, 3.625), ("2026-06-17", "maintain", 3.5, 3.75, 3.625),
            ("2026-07-29", "maintain", 3.5, 3.75, 3.625), ("2026-09-16", "raise", 3.75, 4.0, 3.875),
            ("2026-10-28", "maintain", 3.75, 4.0, 3.875)])
        self.assertEqual(rate["values"][7]["url"], STATEMENT.format("20251210"))

    def test_a_year_end_is_known_once_a_statement_of_the_next_year_is_held(self):
        rate = self.us()["rate"]
        # 3-1/2 to 3-3/4 percent from 10 December 2025: its middle is 3.625. 2026 has no statement of a later year yet.
        self.assertEqual(rate["year_ends"], [{"year": "2025", "middle": 3.625, "day": "2025-12-10",
                                              "url": STATEMENT.format("20251210")}])

    def test_each_meetings_year_end_medians_come_with_the_meeting_day_the_page_and_the_rule(self):
        projections = self.us()["projections"]
        self.assertEqual(projections["series_id"], "FED_RATE_YEAR_END")
        self.assertEqual([m["meeting"] for m in projections["meetings"]],
                         ["2025-03-19", "2025-06-18", "2025-09-17", "2025-12-10", "2026-03-18", "2026-06-17", "2026-09-16"])
        for meeting in projections["meetings"]:
            self.assertEqual({t["period"]: (t["median"]["value"], t["lowest"]["value"], t["highest"]["value"])
                              for t in meeting["targets"]}, RATE[meeting["edition"]])
        last = projections["meetings"][-1]
        self.assertEqual((last["url"], last["targets"][0]["median"]["read_from"]), (
            "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20260916.htm", "Table 1, Federal funds rate, Median, 2026"))
        self.assertEqual(projections["rule"], RULES["FED_RATE_YEAR_END"].shown())
        self.assertIn("not a promise or a prediction", projections["rule"]["measures"])

    def test_the_rules_words_are_the_publishers_on_every_page(self):
        notes = [p for path in sorted(HELD.glob("fomcprojtabl*.json")) for p in json.loads(path.read_text())["paragraphs"]
                 if p.startswith("Note: Projections of change in real")]
        self.assertEqual(len(notes), 7)
        for note in notes:
            self.assertIn(RULES["FED_RATE_YEAR_END"].stated, note)
            self.assertIn(RULES["FED_PCE_Q4"].stated.split("; ")[1], note)

    def test_the_uk_part_is_written_as_before_beside_the_us_part(self):
        bank_collected(self.db)
        hold(self.db)
        self.assertEqual(write_rates(self.db, self.folder), [])
        uk, us = json.loads((self.folder / "rates.json").read_text())["parts"]
        self.assertEqual((uk["country"], sorted(uk), us["country"], sorted(us)),
                         ("uk", ["country", "forecasts", "rate"], "us", ["country", "projections", "rate"]))
        self.assertEqual(uk["rate"]["series_id"], "IUDBEDR")

    def test_a_statement_whose_decision_cannot_be_read_stops_the_us_part_and_says_why(self):
        bank_collected(self.db)
        doc = statements()[0]
        doc["paragraphs"] = [p.replace("decided to maintain", "decided to keep") for p in doc["paragraphs"]]
        store_article(self.db, doc, b"")
        problems = write_rates(self.db, self.folder)
        self.assertRegex(problems[0], r"^US part: ValueError: The statement .*monetary20250129a\.htm has 0 decisions")
        self.assertEqual([p["country"] for p in json.loads((self.folder / "rates.json").read_text())["parts"]], ["uk"])

    def test_the_release_on_longer_run_goals_is_no_rate_decision(self):
        before = self.us()["rate"]
        store_article(self.db, goals_release(), b"")
        self.assertEqual(self.us()["rate"], before)

    def test_a_yearly_reaffirmation_of_the_goals_is_left_out_too(self):
        before = self.us()["rate"]
        doc = goals_release()
        # The headline and first sentence of the release of 28 January 2026 (monetary20260128b.htm).
        doc["paragraphs"] = [
            "January 28, 2026", 'Federal Open Market Committee reaffirms its "Statement on Longer-Run Goals and Monetary '
            'Policy Strategy"', "For release at 2:00 p.m. EST",
            "The Federal Open Market Committee, at its annual organization meeting this week, unanimously reaffirmed its "
            '"Statement on Longer-Run Goals and Monetary Policy Strategy," often known as the consensus statement, which '
            "articulates its approach to monetary policy."]
        store_article(self.db, doc, b"")
        self.assertEqual(self.us()["rate"], before)

    def test_a_statement_that_only_mentions_the_goals_is_still_read_or_refused(self):
        mention = "The Committee also reaffirmed its Statement on Longer-Run Goals and Monetary Policy Strategy."
        doc = statements()[0]
        doc["paragraphs"].append(mention)
        store_article(self.db, doc, b"")
        self.assertEqual([v["middle"] for v in self.us(statements_too=False)["rate"]["values"]], [4.375])
        doc["paragraphs"] = [p.replace("decided to maintain", "decided to keep") for p in doc["paragraphs"]]
        store_article(self.db, doc, b"")
        self.assertRegex(write_rates(self.db, self.folder)[0], r"^US part: .* has 0 decisions")

    def test_a_release_on_the_goals_that_also_speaks_of_the_target_range_is_refused_not_left_out(self):
        doc = goals_release()
        doc["paragraphs"].append("The Committee decided to keep the target range for the federal funds rate at 4 percent.")
        store_article(self.db, doc, b"")
        self.assertRegex(write_rates(self.db, self.folder)[0], r"^US part: .*monetary20250822a\.htm has 0 decisions")

    def test_projections_alone_or_statements_alone_give_a_us_part(self):
        self.assertIsNone(self.us(statements_too=False)["rate"])
        self.db.execute("DELETE FROM snapshots")
        self.db.execute("DELETE FROM yearly_forecasts")
        self.db.commit()
        self.assertIsNone(self.us(meetings=())["projections"])


if __name__ == "__main__":
    unittest.main()
