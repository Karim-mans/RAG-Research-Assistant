"""A publisher that rewords or moves its page: the night still succeeds, but says that something was not understood."""

from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from scripts.daily import report
from scripts.daily.quiet import LONGEST, quiet
from scripts.ingestion.collectors import eia_api, ons
from scripts.ingestion.common import Collection, document
from scripts.ingestion.storage import prepare_database
from scripts.sources.registry import public_publishers, unsearched_publishers
from tests import test_corrections, test_daily_run
from tests.test_daily_run import article, two_page_report
from tests.test_forecast_files import edition


class QuietNightTest(unittest.TestCase):
    setUp, steps, run_daily = (vars(test_daily_run.DailyRunTest)[name] for name in ("setUp", "steps", "run_daily"))
    no_waiting = vars(test_daily_run.DailyRunTest)["no_waiting"]
    first = date(2026, 12, 14)  # a Monday

    def night(self, after):
        record = self.run_daily(self.first + timedelta(days=after))
        self.assertEqual(record["status"], "succeeded", record["steps"])
        return report.alert(record)

    def test_a_source_silent_for_longer_than_it_ever_is_is_told_once_and_then_on_mondays(self):
        self.collectors.articles = [article(self.first, "1", "Henry Hub prices rose.")]
        self.assertIsNone(self.night(0))
        self.assertIsNone(self.night(LONGEST["eia_news"]))
        subject, body = self.night(LONGEST["eia_news"] + 1)
        self.assertIn("with a notice", subject)
        self.assertRegex(body, "eia_news has given nothing published after 2026-12-14")
        self.assertIsNone(self.night(LONGEST["eia_news"] + 2))
        self.assertIn("eia_news", self.night(28)[1])
        self.collectors.articles.append(article(self.first + timedelta(days=28), "2", "Henry Hub prices fell."))
        self.assertIsNone(self.night(29))

    def test_a_publisher_whose_bulletins_stop_is_told_though_its_data_series_still_change(self):
        url = "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/l55o/mm23/data"

        def collect(run):
            if run.until == self.first:
                bulletin = document("ons", "https://www.ons.gov.uk/bulletins/november2026", "Consumer price inflation",
                                    self.first, "statistical_bulletin")
                run.save({**bulletin, "paragraphs": ["Prices rose by 3.2% in the year."]}, b"<html>bulletin</html>")
            raw = json.dumps({"months": [{"date": f"{run.until:%Y %b}", "value": "3.2"}]}).encode()
            _, digest, _ = run.asset("ons", "index_series", url, raw, Path("research_sources/ons"), "L55O.json",
                                     series_id="L55O", title="L55O")
            with run.db:  # collected on the night's own day, not the test's
                run.db.execute("UPDATE source_assets SET retrieved_at = ? WHERE sha256 = ?",
                               (f"{run.until}T03:40:00+00:00", digest))

        with patch.object(ons, "collect", collect):
            for after in (0, 31, LONGEST["ons"]):
                self.assertIsNone(self.night(after))
            record = self.run_daily(self.first + timedelta(days=LONGEST["ons"] + 1))
        self.assertEqual(record["coverage"]["ons"]["latest_release"], "2027-01-29")
        self.assertRegex(report.alert(record)[1], "ons has given nothing published after 2026-12-14 apart from its data series")

    def test_a_source_that_failed_that_night_is_reported_by_its_failure_alone(self):
        self.collectors.articles = [article(self.first, "1", "Henry Hub prices rose.")]
        self.night(0)
        self.collectors.fail = "eia_news"
        record = self.run_daily(self.first + timedelta(days=40))
        self.assertEqual(record["status"], "partial")
        self.assertNotIn("given nothing", report.alert(record)[1])

    def test_a_check_that_fails_does_not_mark_the_served_night_failed(self):
        self.collectors.articles = [article(self.first, "1", "Henry Hub prices rose.")]
        with patch("scripts.daily.run.quiet", side_effect=ValueError("no such day")):
            self.assertIn("no such day", self.night(0)[1])

    def test_every_publisher_searched_and_collected_at_night_has_a_limit(self):
        from scripts.daily import run

        watched = set(run.DAILY_SOURCES) - set(run.PAUSED_SOURCES) - set(unsearched_publishers()) - {"bls"}  # only data series
        self.assertEqual(watched & set(public_publishers()) - LONGEST.keys(), set())

    def test_only_the_sources_read_that_night_count(self):
        old = {"fed": {"latest_release": "2026-01-01"}, "ons": {"latest_release": None}, "bls": {"latest_release": "2026-01-01"}}
        self.assertEqual(quiet(old, ("ons", "bls", "clew"), self.first), [])
        line, = quiet(old, ("fed", "ons"), self.first)
        self.assertNotIn("data series", line)


class OfgemPageTest(test_corrections.Nights):
    source, out = "ofgem", test_corrections.OfgemTest.out
    site, article = test_corrections.OfgemTest.site, test_corrections.OfgemTest.article

    def notes(self, listing, day, **pages):
        site = self.site(**pages)
        site.pages["default-tariff-levels"] = listing(site.pages["default-tariff-levels"])
        return self.nights(site, day)[0].notes

    def test_an_ordinary_page_is_not_noted(self):
        self.assertEqual(self.notes(lambda page: page, self.out), [])

    def test_files_linked_under_other_words_are_noted(self):
        note, = self.notes(lambda page: page.replace(b"Energy price cap levels", b"Cap workbook v1.0"), self.out)
        self.assertRegex(note, "2 of the usual 4")

    def test_a_missing_press_release_is_noted(self):
        note, = self.notes(lambda page: page, self.out, **{"sitemap.xml": b"<urlset></urlset>"})
        self.assertRegex(note, "no matching press release.*2026-11-25")

    def test_a_quarter_missing_from_the_page_shortly_before_it_starts_is_noted(self):
        # Ofgem headed the next quarter in words the collector does not know.
        def reworded(page):
            return page + b"<section><h2>Spring 2027 (April to June)</h2><a href='/x.xlsx'>Energy price cap levels</a></section>"
        self.assertEqual(self.notes(reworded, date(2027, 3, 10)), [])
        note, = self.notes(reworded, date(2027, 3, 13))
        self.assertIn("2027-04-01", note)


class OutlookPageTest(test_corrections.Nights):
    source = "eia_steo"
    row = "<tr><td>{}</td><td>{}</td><td><a href='{}.pdf'>Report</a>{}</td></tr>"

    def notes(self, *rows, nights=(date(2027, 1, 12), date(2027, 1, 14))):
        site = test_corrections.Publisher({
            "outlook.php": f"<table>{''.join(rows)}</table>".encode(), ".pdf": two_page_report("We expect prices to rise."),
            "_base.xlsx": edition("2027-01", "2026-12", [2.] * 13),
            "_tables.xlsx": edition("2027-01", "2026-12", [2.] * 13)})
        return [run.notes for run in self.nights(site, *nights)]

    def test_a_new_row_that_cannot_be_read_is_noted_and_an_old_one_is_not(self):
        december = self.row.format("December 2026", "12/08/2026", "dec26", "<a href='dec26_base.xlsx'>Tables</a>")
        old = self.row.format("March 2009", "Delayed", "mar09", "")
        self.assertEqual(self.notes(december, old), [[], []])
        for new in (("January 2027", "2027-01-12"), ("Jan. 2027 edition", "01/12/2027")):
            with self.subTest(new=new):
                self.setUp()
                _, (note,) = self.notes(self.row.format(*new, "jan27", ""), december, old)
                self.assertIn(new[0], note)

    def test_an_edition_without_its_tables_workbook_is_noted_from_the_day_after(self):
        january = ("January 2027", "01/12/2027", "jan27")
        self.assertEqual(self.notes(self.row.format(*january, "<a href='jan27_base.xlsx'>Tables</a>")), [[], []])
        for other in ("", "<a href='jan27_tables.xlsx'>Tables</a>"):
            with self.subTest(other=other):
                self.setUp()
                first, (note,) = self.notes(self.row.format(*january, other))
                self.assertEqual(first, [])
                self.assertRegex(note, "January 2027|2027-01")
                self.assertIn("Forecast Explorer", note)


class ObservationsTest(unittest.TestCase):
    def test_a_series_whose_values_stop_is_noted(self):
        feeds = [feed for feed in eia_api.FEEDS if not feed.on_hold]
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            for days, noted in ((3, 0), (40, len(feeds))):
                until = date(2026, 12, 14) + timedelta(days=days)
                run = Collection(db, None, until, until, lambda url: b"", reconcile_since=date(2026, 12, 1))
                with patch.dict("os.environ", {eia_api.KEY_SETTING: "test"}), patch.object(eia_api, "download"), \
                        patch.object(eia_api, "parse", return_value=[(date(2026, 12, 14), 3.5)]):
                    eia_api.collect(run)
                self.assertEqual(len(run.notes), noted, run.notes)
            self.assertTrue(all("2026-12-14" in note for note in run.notes))


