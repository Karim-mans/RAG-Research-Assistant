"""EIA's weekly natural gas storage and petroleum reports: what their two collectors take, when they stop, and how the
nightly run treats them, each a source of its own.

The storage page is EIA's own, saved on 2026-12-24 (tests/fixtures/collectors/eia_gas_storage/), with other dates and
stocks filled in. THE PETROLEUM PAGES ARE MADE UP: EIA refused the project's requests when their collector was written
(2026-12-20), so `Eia` writes them in the form it expects, which the real page turned out not to have
(docs/ingestion.md). Those tests show only what the collector does with that form and with departures from it."""

from contextlib import closing, redirect_stderr, redirect_stdout
from ctypes import c_ushort
from datetime import date, timedelta
import io
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import pypdfium2 as pdfium

from scripts.daily import cli, dry_run, run as daily
from scripts.deploy import bundle
from scripts.ingestion import cli as ingestion_cli
from scripts.ingestion.collectors import eia_gas_storage, eia_petroleum
from scripts.ingestion.common import Collection
from scripts.ingestion.storage import prepare_database
from scripts.rag_assistant.research_agent.utils.objects import Search
from tests import test_daily_run, test_news
from tests.test_collector_samples import SAMPLES

STORAGE = "https://ir.eia.gov/ngs/ngs.html"
STORAGE_SAMPLE = (SAMPLES / "eia_gas_storage" / "ngs.html").read_text()
PETROLEUM = "https://www.eia.gov/petroleum/supply/weekly/"
TABLE = ("Stocks (million barrels) 12/11/26 12/4/26 Difference", "Crude oil 420.1 421.3 -1.2", "Distillate 110.0 108.9 1.1")
# The real collectors: the nightly tests' setup puts fakes in their place.
COLLECT = {"eia_gas_storage": eia_gas_storage.collect, "eia_petroleum": eia_petroleum.collect}


def words(day):
    return f"{day:%B} {day.day}, {day.year}"


def pdf(*lines):
    """A one-page PDF with these lines of text."""
    output = io.BytesIO()
    with pdfium.PdfDocument.new() as doc:
        page = doc.new_page(900, 800)
        for number, line in enumerate(lines):
            obj = pdfium.raw.FPDFPageObj_NewTextObj(doc, b"Helvetica", 10)
            pdfium.raw.FPDFText_SetText(obj, (c_ushort * (len(line) + 1))(*map(ord, line)))
            pdfium.raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 40, 760 - 14 * number)
            pdfium.raw.FPDFPage_InsertObject(page, obj)
        page.gen_content()
        page.close()
        doc.save(output)
    return output.getvalue()


def two_pages(first, second):
    output = io.BytesIO()
    with pdfium.PdfDocument.new() as doc:
        for raw in (first, second):
            with pdfium.PdfDocument(raw) as part:
                doc.import_pages(part)
        doc.save(output)
    return output.getvalue()


def highlights(week, inputs="16.2"):
    return (f"U.S. crude oil refinery inputs averaged {inputs} million barrels per day during the week ending",
            f"{words(week)}, which was 100 thousand barrels per day more than the previous week's average.",
            "U.S. crude oil imports averaged 6.1 million barrels per day last week. Over the past four weeks, the U.S.",
            "averaged 6.0 million barrels per day.")


class Eia:
    """EIA's site with the reports a test puts on it: the storage page as it is, the petroleum pages as this project
    supposed them to be."""

    def __init__(self):
        self.pages, self.requested, self.past = {}, [], []

    def __call__(self, url):
        self.requested.append(url)
        page = self.pages[url]
        if isinstance(page, Exception):
            raise page
        return page

    def petroleum(self, week, released, lines=None, *, past=False):
        """The petroleum report for a week: the current one, or a past one listed in the archive."""
        folder = f"{PETROLEUM}archive/{released:%Y}/{released:%Y_%m_%d}/" if past else PETROLEUM
        page = f"{folder}wpsr_{released:%Y_%m_%d}.php" if past else PETROLEUM
        self.pages[page] = f"""<html><head><title>Weekly Petroleum Status Report - EIA</title></head><body>
            <h1>Weekly Petroleum Status Report</h1>
            <p>Data for week ending {words(week)} | <b>Release Date:</b> {words(released)} |
               <b>Next Release Date:</b> {words(released + timedelta(days=7))}</p>
            <a href="pdf/wpsrall.pdf">Full report</a> <a href="pdf/highlights.pdf">Highlights</a>
            <a href="pdf/table1.pdf">Table 1</a> <a href="csv/table1.csv">CSV</a> <a href="xls/psw01.xls">XLS</a>
            <img src="chart.png"></body></html>""".encode()
        self.pages[folder + "pdf/highlights.pdf"] = pdf("Highlights", *(lines or highlights(week)), *TABLE)
        if past:
            self.past = [*self.past, released]
        links = "".join(f'<a href="/petroleum/supply/weekly/archive/{day:%Y}/{day:%Y_%m_%d}/wpsr_{day:%Y_%m_%d}.php">'
                        f"{day:%b %d}</a>" for day in self.past)
        self.pages[PETROLEUM + "archive/"] = f'<html><body><a href="/">EIA</a>{links}</body></html>'.encode()

    def past_editions(self, count, week=date(2026, 12, 11)):
        """The edition for a week as the current one, after this many weekly editions in the archive."""
        for n in range(1, count + 1):
            self.petroleum(week - timedelta(weeks=n), week + timedelta(days=5) - timedelta(weeks=n), past=True)
        self.petroleum(week, week + timedelta(days=5))

    def storage(self, week, released, stocks="3,200", note=""):
        """The storage report for the week that ended on `week`, in place of the one before it."""
        now = {"December 18, 2026": words(week), "December 23, 2026": words(released),
               "December 31, 2026": words(released + timedelta(days=7)), "3,655": stocks}
        page = re.sub("|".join(now), lambda found: now[found[0]], STORAGE_SAMPLE)
        self.pages[STORAGE] = page.replace("<img alt=", f"{note}<img alt=").encode()


class CollectorCase(unittest.TestCase):
    source = None

    def setUp(self):
        self.site = Eia()
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.site.petroleum(date(2026, 12, 11), date(2026, 12, 16))
        self.site.storage(date(2026, 12, 11), date(2026, 12, 17))

    def collect(self, since, until, *, reconcile_since=None):
        run = Collection(self.db, self.folder, since, until, self.site, reconcile_since=reconcile_since)
        self.printed = io.StringIO()
        with redirect_stdout(self.printed):
            COLLECT[self.source](run)
        return run

    def saved(self):
        return [json.loads(row) for row, in self.db.execute("SELECT document_json FROM snapshots ORDER BY id")]


class GasStorageTest(CollectorCase):
    source = "eia_gas_storage"

    def test_the_report_keeps_its_summary_under_its_release_date_and_nothing_else(self):
        run = self.collect(date(2026, 12, 16), date(2026, 12, 20))
        self.assertEqual((run.added, run.files), (1, 0))
        doc, = self.saved()
        self.assertEqual(doc["title"], "Weekly Natural Gas Storage Report, week ending December 11, 2026")
        self.assertEqual((doc["url"], doc["published_on"]), (STORAGE, "2026-12-17"))
        self.assertEqual(doc["metadata"]["document_id"], "eia_gas_storage:2026-12-11")
        self.assertEqual(doc["paragraphs"], [
            "Working gas in storage was 3,200 Bcf as of Friday, December 11, 2026, according to EIA estimates. This represents "
            "a net decrease of 101 Bcf from the previous week. Stocks were 218 Bcf higher than last year at this time and 227 "
            "Bcf above the five-year average of 3,428 Bcf. At 3,200 Bcf, total working gas is above the five-year historical "
            "range. For information on sampling error in this report, see Estimated Measures of Sampling Variability table "
            "below."])
        self.assertEqual((doc["tables"], doc["visuals"], doc["links"]), ([], [], []))
        self.assertEqual(self.site.requested, [STORAGE])

    def test_a_page_in_another_form_stops_the_collection_saying_what_it_saw(self):
        good = self.site.pages[STORAGE].decode()
        for seen, (old, new), error in (
                ("no release date", ("<strong>Released:</strong>", "<strong>Out:</strong>"), "release date.*found none.*week ending December 11"),
                ("two week endings", ("<h3>", "<p>for week ending December 4, 2026</p><h3>"), "week ending.*2026-12-04, 2026-12-11"),
                ("no such month", ("December 17", "Decembre 17"), "Decembre 17, 2026"),
                ("no such day", ("December 17", "December 32"), "December 32, 2026"),
                ("a week that ends on a Thursday", ("December 11", "December 10"), "2026-12-10.*Friday"),
                ("a release before the week's end", ("December 17", "December 9"), "2026-12-09"),
                ("a release long after it", ("December 17, 2026", "January 17, 2027"), "2027-01-17"),
                ("no summary", ("Working gas in storage was", "Stocks stood at"), "Working gas in storage was.*found 0"),
                ("a summary of another week", ("Friday, December 11", "Friday, December 4"), "summary.*December 4, 2026"),
                ("a block page", (good, "<html><body>Access Denied</body></html>"), "Access Denied")):
            with self.subTest(seen):
                self.assertIn(old, good)
                self.site.pages[STORAGE] = good.replace(old, new).encode()
                with self.assertRaisesRegex(ValueError, f"(?s){STORAGE}.*{error}"):
                    self.collect(date(2026, 12, 16), date(2026, 12, 28))
                self.assertEqual(self.saved(), [])

    def test_text_on_the_page_beside_the_summary_is_named_when_it_is_left_out(self):
        self.site.storage(date(2026, 12, 11), date(2026, 12, 17),
                          note="<p>A respondent reclassified 5 Bcf from working gas to base gas in the East region.</p>")
        self.collect(date(2026, 12, 16), date(2026, 12, 20))
        self.assertIn("left out: A respondent reclassified 5 Bcf", self.printed.getvalue())

    def test_a_corrected_report_is_a_new_copy_of_the_same_document_even_under_a_new_date(self):
        start = date(2025, 1, 1)
        self.collect(date(2026, 12, 16), date(2026, 12, 17), reconcile_since=start)
        self.assertEqual(self.collect(date(2026, 12, 17), date(2026, 12, 18), reconcile_since=start).added, 0)
        self.site.storage(date(2026, 12, 11), date(2026, 12, 18), stocks="3,210")
        self.assertEqual(self.collect(date(2026, 12, 19), date(2026, 12, 20), reconcile_since=start).added, 1)
        self.assertEqual([(doc["metadata"]["document_id"], doc["published_on"]) for doc in self.saved()],
                         [("eia_gas_storage:2026-12-11", "2026-12-17"), ("eia_gas_storage:2026-12-11", "2026-12-18")])

    def test_a_window_asked_for_by_hand_takes_no_report_released_outside_it(self):
        self.assertEqual(self.collect(date(2026, 12, 18), date(2026, 12, 20)).processed, 0)

    def test_a_current_report_that_is_weeks_old_stops_the_collection(self):
        with self.assertRaisesRegex(ValueError, "still 2026-12-17"):
            self.collect(date(2027, 1, 4), date(2027, 1, 5), reconcile_since=date(2025, 1, 1))

    def test_a_lost_week_is_an_error_once_and_the_new_report_is_saved(self):
        start = date(2025, 1, 1)
        self.collect(date(2026, 12, 16), date(2026, 12, 17), reconcile_since=start)
        self.site.storage(date(2026, 12, 25), date(2026, 12, 31))
        with self.assertRaisesRegex(ValueError, "2026-12-11 and 2026-12-25"):
            self.collect(date(2026, 12, 18), date(2026, 12, 31), reconcile_since=start)
        self.assertIn("eia_gas_storage:2026-12-25", [doc["metadata"]["document_id"] for doc in self.saved()])
        self.assertEqual(self.collect(date(2026, 12, 18), date(2026, 12, 31), reconcile_since=start).added, 0)
        self.site.storage(date(2026, 12, 25), date(2026, 12, 31), stocks="3,111")  # corrected: the loss is not said again
        self.assertEqual(self.collect(date(2026, 12, 31), date(2027, 1, 1), reconcile_since=start).added, 1)


class PetroleumTest(CollectorCase):
    source = "eia_petroleum"

    def test_the_report_keeps_its_highlights_and_reads_no_table_spreadsheet_or_picture(self):
        self.collect(date(2026, 12, 16), date(2026, 12, 20))
        doc, = self.saved()
        self.assertEqual(doc["title"], "Weekly Petroleum Status Report, week ending December 11, 2026")
        self.assertEqual((doc["url"], doc["published_on"]), (PETROLEUM + "pdf/highlights.pdf", "2026-12-16"))
        self.assertEqual(doc["metadata"]["document_id"], "eia_petroleum:2026-12-11")
        self.assertEqual(doc["paragraphs"], [
            "U.S. crude oil refinery inputs averaged 16.2 million barrels per day during the week ending December 11, 2026, "
            "which was 100 thousand barrels per day more than the previous week's average.",
            "U.S. crude oil imports averaged 6.1 million barrels per day last week. Over the past four weeks, the U.S. "
            "averaged 6.0 million barrels per day."])
        self.assertEqual((doc["tables"], doc["visuals"], doc["links"]), ([], [], []))
        self.assertEqual(self.site.requested, [PETROLEUM, PETROLEUM + "pdf/highlights.pdf"])

    def test_the_current_page_as_eia_sends_it_without_its_dates_stops_the_collection(self):
        # Its labels as they were on 2026-12-24. A script fills in the dates.
        self.site.pages[PETROLEUM] = b"""<html><body><h1>Weekly Petroleum Status Report</h1><div class="release-dates">
            <span>Data for week ending <span id="wpsr-week-ending"></span></span>
            <span class="label">Release Date:</span> <span class="date" id="wpsr-release-date"></span>
            <span class="label">Next Release Date:</span> <span class="date" id="wpsr-next-release-date"></span></div></body></html>"""
        with self.assertRaisesRegex(ValueError, "expected one week ending, found none"):
            self.collect(date(2026, 12, 16), date(2026, 12, 20))
        self.assertEqual((self.saved(), self.site.requested), ([], [PETROLEUM]))

    def test_highlights_in_another_form_stop_the_collection_saying_what_it_saw(self):
        week, text = date(2026, 12, 11), highlights(date(2026, 12, 11))
        for seen, raw, error in (
                ("a web page in place of the PDF", b"<html>Access Denied</html>", "not a PDF.*Access Denied"),
                ("no text", pdf(), "no readable text"),
                ("another opening", pdf("Highlights", "Refiners were busy last week."), "U.S. crude oil refinery inputs.*Refiners"),
                ("another week", pdf(*highlights(date(2026, 12, 4))), "2026-12-11.*December 4, 2026"),
                ("text after the table", pdf(*text, *TABLE, "Prices also rose in all regions last week."), "Prices also rose"),
                ("text before the opening", pdf("Corrected figures are marked in this edition.", *text), "Corrected figures"),
                ("a table in the middle of a sentence", pdf(*text[:3], *TABLE, text[3]), "Over the past four weeks"),
                ("a short last line after the table",
                 pdf(*text, *TABLE, "Prices for gasoline rose last week in nearly all", "regions."), "Prices for gasoline"),
                ("a last paragraph with no full stop",
                 pdf(*text, "The average price of diesel fuel rose last week to $3.45 per", "gallon (see Table 14)", *TABLE),
                 "The average price"),
                ("a page footer inside the text", pdf(*text[:3], "Weekly Petroleum Status Report 1", text[3]),
                 "Weekly Petroleum Status Report 1"),
                ("a second page with no text", two_pages(pdf(*text), pdf()), "no readable text"),
                ("no full sentence", pdf(text[0], words(week)), "full stop")):
            with self.subTest(seen):
                self.site.pages[PETROLEUM + "pdf/highlights.pdf"] = raw
                with self.assertRaisesRegex(ValueError, f"(?s)highlights.pdf.*{error}"):
                    self.collect(date(2026, 12, 16), date(2026, 12, 20))
                self.assertEqual(self.saved(), [])

    def test_only_a_highlights_file_in_the_reports_own_folder_is_downloaded(self):
        good = self.site.pages[PETROLEUM].decode()
        for link, error in (("https://example.org/pdf/highlights.pdf", "example.org"),
                            ("/petroleum/supply/monthly/pdf/highlights.pdf", "monthly"),
                            ("pdf/highlights.xls", "found none.*wpsrall.pdf")):
            with self.subTest(link):
                self.site.pages[PETROLEUM] = good.replace("pdf/highlights.pdf", link).encode()
                self.site.requested = []
                with self.assertRaisesRegex(ValueError, error):
                    self.collect(date(2026, 12, 16), date(2026, 12, 20))
                self.assertEqual(self.site.requested, [PETROLEUM])

    def test_past_reports_come_from_the_archive_each_a_document_of_its_own(self):
        self.site.past_editions(4)
        run = self.collect(date(2026, 11, 25), date(2026, 12, 20))
        self.assertEqual(run.added, 4)
        petroleum = self.saved()
        self.assertEqual({doc["metadata"]["document_id"]: doc["published_on"] for doc in petroleum}, {
            "eia_petroleum:2026-11-20": "2026-11-25", "eia_petroleum:2026-11-27": "2026-12-02",
            "eia_petroleum:2026-12-04": "2026-12-09", "eia_petroleum:2026-12-11": "2026-12-16"})
        self.assertIn(PETROLEUM + "archive/2026/2026_12_09/pdf/highlights.pdf", [doc["url"] for doc in petroleum])

    def test_an_archive_that_does_not_cover_the_window_or_disagrees_on_a_date_stops_the_collection(self):
        self.site.past_editions(6)
        listing = self.site.pages[PETROLEUM + "archive/"].decode()
        december = PETROLEUM + "archive/2026/2026_12_09/wpsr_2026_12_09.php"
        edition = self.site.pages[december].decode()
        for seen, address, page, error in (
                # First: an edition that a later case saves is not fetched again.
                ("another release date", december, edition.replace("December 9, 2026", "December 10, 2026"),
                 "2026-12-10.*2026-12-09"),
                ("another form of link", PETROLEUM + "archive/", listing.replace("wpsr_", "edition_"), "no past edition"),
                ("one week missing", PETROLEUM + "archive/", listing.replace("2026_12_02", "x"),
                 "between the weeks that ended on 2026-11-20 and 2026-12-04"),
                ("weeks missing", PETROLEUM + "archive/", listing.replace("2026_11_25", "x").replace("2026_12_02", "x"),
                 "none between 2026-11-18 and 2026-12-09"),
                ("only the newest", PETROLEUM + "archive/", listing.replace("2026_11_", "x"), "none between 2026-11-04")):
            with self.subTest(seen):
                self.site.pages[PETROLEUM + "archive/"], self.site.pages[december] = listing.encode(), edition.encode()
                self.assertNotEqual(self.site.pages[address], page.encode())
                self.site.pages[address] = page.encode()
                with self.assertRaisesRegex(ValueError, f"(?s){error}"):
                    self.collect(date(2026, 11, 4), date(2026, 12, 20))

    def test_a_corrected_report_is_a_new_copy_of_the_same_document_even_after_its_release_day(self):
        start = date(2025, 1, 1)
        self.collect(date(2026, 12, 16), date(2026, 12, 17), reconcile_since=start)
        self.assertEqual(self.collect(date(2026, 12, 17), date(2026, 12, 18), reconcile_since=start).added, 0)
        self.site.petroleum(date(2026, 12, 11), date(2026, 12, 16), highlights(date(2026, 12, 11), inputs="16.4"))
        self.assertEqual(self.collect(date(2026, 12, 19), date(2026, 12, 20), reconcile_since=start).added, 1)
        self.assertEqual([(doc["metadata"]["document_id"], doc["published_on"]) for doc in self.saved()],
                         [("eia_petroleum:2026-12-11", "2026-12-16")] * 2)

    def test_a_report_read_again_from_the_archive_is_no_new_copy(self):
        self.collect(date(2026, 12, 16), date(2026, 12, 17))
        self.site.petroleum(date(2026, 12, 11), date(2026, 12, 16), past=True)
        self.site.petroleum(date(2026, 12, 18), date(2026, 12, 23))
        self.assertEqual(self.collect(date(2026, 12, 16), date(2026, 12, 24)).added, 1)

    def test_a_window_asked_for_by_hand_takes_no_report_released_outside_it(self):
        self.assertEqual(self.collect(date(2026, 12, 18), date(2026, 12, 20)).processed, 0)
        self.site.past_editions(2)
        self.assertEqual(self.collect(date(2026, 12, 2), date(2026, 12, 9)).processed, 2)

    def test_a_current_report_that_is_weeks_old_stops_the_collection(self):
        with self.assertRaisesRegex(ValueError, "still 2026-12-16"):
            self.collect(date(2027, 1, 4), date(2027, 1, 5), reconcile_since=date(2025, 1, 1))

    def test_a_week_that_the_current_page_skipped_is_fetched_from_the_archive(self):
        start = date(2025, 1, 1)
        self.collect(date(2026, 12, 16), date(2026, 12, 17), reconcile_since=start)
        self.collect(date(2026, 12, 27), date(2026, 12, 28), reconcile_since=start)  # EIA still shows the old report
        self.site.past_editions(3, week=date(2026, 12, 25))
        self.assertEqual(self.collect(date(2026, 12, 30), date(2026, 12, 31), reconcile_since=start).added, 2)
        self.assertIn("eia_petroleum:2026-12-18", [doc["metadata"]["document_id"] for doc in self.saved()])

    def test_a_window_that_ended_weeks_ago_is_collected_without_the_current_report(self):
        self.site.past_editions(9)
        self.assertEqual(self.collect(date(2026, 10, 21), date(2026, 11, 11)).processed, 4)

    def test_reports_already_saved_are_not_fetched_again_while_an_older_one_fails(self):
        self.site.past_editions(4)
        self.site.pages[PETROLEUM + "archive/2026/2026_12_09/wpsr_2026_12_09.php"] = b"<html><body>A new design</body></html>"
        for archived in (4, 1):  # the oldest first, so the three before it are saved on the first run
            self.site.requested = []
            with self.assertRaisesRegex(ValueError, "A new design"):
                self.collect(date(2026, 11, 18), date(2026, 12, 20))
            self.assertEqual(sum("/wpsr_" in url for url in self.site.requested), archived)

    def test_a_refusal_is_not_tried_again(self):
        self.site.pages[PETROLEUM] = HTTPError(PETROLEUM, 403, "Forbidden", None, None)
        with self.assertRaisesRegex(OSError, "HTTP Error 403: Forbidden"):
            self.collect(date(2026, 12, 16), date(2026, 12, 20))
        self.assertEqual((self.saved(), self.site.requested), ([], [PETROLEUM]))


def own(steps, *names):
    """The run, collecting these sources alone."""
    steps.sources = names
    return steps


class NightlyTest(test_daily_run.DailyRunTest):
    """The nightly run with the two real collectors on those pages, and fake collectors for every other source. Nights are
    in December 2026. A source is switched on for a night by naming it."""

    night = test_news.NewsTest.night
    news, listed, section = test_news.NewsTest.news, test_news.NewsTest.listed, test_news.NewsTest.section
    status = test_news.NewsTest.status

    def setUp(self):
        super().setUp()
        self.site = Eia()
        self.site.past_editions(100, week=date(2026, 12, 4))  # back to the registry's coverage start, January 2025
        self.site.storage(date(2026, 12, 4), date(2026, 12, 10))
        for collector in (eia_gas_storage, eia_petroleum):
            self.enterContext(patch.object(collector, "collect", COLLECT[collector.SOURCE]))
        self.enterContext(patch.object(ingestion_cli, "fetch", lambda url: self.site(url)))
        self.enterContext(patch.object(ingestion_cli, "paced", lambda read, seconds: read))
        self.collectors.articles = [test_news.article(date(2026, 12, 12), "1", "Henry Hub prices rose.")]

    def nights_without_them(self, *days):
        ordinary, self.steps = self.steps, lambda *args: own(ordinary(*args), "eia_news", "fed")
        for day in days:
            self.assertEqual(self.night(day)["status"], "succeeded")
        self.steps = ordinary

    def passages(self):
        """Each passage in the served index by publisher: its ID and text."""
        with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
            found = {}
            for key, text, source in db.execute("SELECT id, text, metadata ->> '$.source_id' FROM passages"):
                found.setdefault(source, {})[key] = text
        return found

    def test_the_command_leaves_each_out_until_it_is_named(self):
        archive = self.paths.archive
        for extra, collected in (([], set()), *((["--sources", source], {source}) for source in COLLECT)):
            with patch.dict("os.environ", {"OPENAI_API_KEY": "test", cli.CAP_SETTING: "0.20",
                                           cli.EVENT_STORE_SETTING: str(archive.parent / "events.sqlite3")}), \
                    patch.object(cli, "load_dotenv"), patch.object(cli, "Steps") as steps, \
                    patch.object(cli, "run", return_value={"version": "1", "status": "succeeded", "steps": []}), \
                    redirect_stdout(io.StringIO()):
                cli.main(["--bundle-root", str(self.paths.bundle_root), "--db", str(archive), *extra])
            self.assertEqual(COLLECT.keys() & set(steps.call_args.kwargs["sources"]), collected)

    def test_the_storage_report_is_collected_alone_whatever_the_petroleum_page_has_become(self):
        self.nights_without_them(15)
        del self.site.pages[PETROLEUM]
        self.steps = lambda *args, ordinary=self.steps: own(ordinary(*args), "eia_news", "eia_gas_storage")
        record = self.night(16)
        self.assertEqual((record["status"], record["added"]["eia_gas_storage"]["documents"]), ("succeeded", 1))
        self.assertEqual(self.site.requested, [STORAGE])
        self.site.storage(date(2026, 12, 11), date(2026, 12, 17))
        self.night(18)
        self.assertEqual([title for title, *_ in self.listed()], ["Weekly Natural Gas Storage Report, week ending December 11, 2026"])
        self.assertEqual(self.news()["new"][0]["publisher"], "EIA · Weekly Natural Gas Storage Report")

    def test_nights_without_them_publish_as_before_and_say_they_are_not_collected(self):
        searches = json.loads((Path(daily.__file__).parent / "sanity_searches.json").read_text())
        ordinary, self.steps = self.steps, lambda *args: own(ordinary(*args), "eia_news")
        record = self.night(14, sanity_searches=[s for s in searches if s["publisher"] in ("eia_news", *COLLECT)])
        self.assertEqual(record["status"], "succeeded")
        found = test_daily_run.step(record, "check")["detail"]["sanity_searches"]
        self.assertEqual((list(found["top_passage"]), found["not_collected"]), (["eia_news"], list(COLLECT)))
        self.collectors.articles = [test_news.article(date(2026, 12, 14), "2", "Brent prices fell.")]
        self.assertEqual(self.night(15)["status"], "succeeded")
        self.assertEqual((self.listed(), self.section("news")[0]), ([("Article 2", "2026-12-14", "new")], "updated"))
        self.assertEqual(self.site.requested, [])

    def test_a_backfill_is_not_news_and_each_later_report_is_news_on_one_night(self):
        self.nights_without_them(14, 15)
        added = self.night(16)["added"]
        self.assertEqual([added[source]["documents"] for source in COLLECT], [1, 101])
        self.assertEqual(self.listed(), [])
        self.assertIn(("Weekly Petroleum Status Report, week ending December 4, 2026", "2026-12-09", "collected_late"),
                      self.listed("recent"))
        self.site.petroleum(date(2026, 12, 11), date(2026, 12, 16))
        self.night(17)
        self.assertEqual(self.listed(), [("Weekly Petroleum Status Report, week ending December 11, 2026",
                                          "2026-12-16", "new")])
        self.assertEqual(self.news()["new"][0]["publisher"], "EIA · Weekly Petroleum Status Report")
        self.site.storage(date(2026, 12, 11), date(2026, 12, 17))
        self.night(18)
        self.assertEqual(self.listed(), [("Weekly Natural Gas Storage Report, week ending December 11, 2026",
                                          "2026-12-17", "new")])
        added = self.night(19)["added"]
        self.assertEqual([added[source]["documents"] for source in COLLECT], [0, 0])
        self.assertEqual(self.listed(), [])

    def test_a_corrected_report_is_a_revision_under_its_release_date_for_one_night(self):
        self.nights_without_them(15)
        self.night(16)
        self.site.storage(date(2026, 12, 4), date(2026, 12, 10), stocks="3,255")
        self.night(17)
        self.assertEqual(self.listed(), [("Weekly Natural Gas Storage Report, week ending December 4, 2026",
                                          "2026-12-10", "revised")])
        self.night(18)
        self.assertEqual(self.listed(), [])

    def test_a_refusal_leaves_the_other_sources_and_the_last_good_items_and_the_next_night_catches_up(self):
        self.nights_without_them(15)
        self.night(16)
        before, through = self.passages()["eia_petroleum"], self.checkpoint("eia_petroleum")
        self.site.petroleum(date(2026, 12, 11), date(2026, 12, 16))
        self.collectors.articles = [test_news.article(date(2026, 12, 16), "2", "Brent prices fell.")]
        working, self.site = self.site, lambda url: (_ for _ in ()).throw(HTTPError(url, 403, "Forbidden", None, None))
        record = self.night(17)
        self.assertEqual(record["status"], "partial")
        for source in COLLECT:
            self.assertIn("403", record["added"][source]["error"])
        self.assertEqual(record["added"]["eia_news"]["documents"], 1)
        self.assertEqual((self.passages()["eia_petroleum"], self.checkpoint("eia_petroleum")), (before, through))
        self.assertEqual(self.listed(), [("Article 2", "2026-12-16", "new")])
        self.assertIn("Weekly Petroleum Status Report, week ending December 4, 2026",
                      [title for title, *_ in self.listed("recent")])
        self.site = working
        self.assertEqual(self.night(18)["status"], "succeeded")
        self.assertEqual(self.listed(), [("Weekly Petroleum Status Report, week ending December 11, 2026",
                                          "2026-12-16", "new")])

    def test_one_report_in_another_form_leaves_the_other_collected(self):
        self.nights_without_them(15)
        self.site.pages[STORAGE] = b"<html><body>A new design</body></html>"
        record = self.night(16)
        self.assertEqual(record["status"], "partial")
        self.assertIn("A new design", record["added"]["eia_gas_storage"]["error"])
        self.assertIsNone(self.checkpoint("eia_gas_storage"))
        self.assertEqual({source: len(found) for source, found in self.passages().items() if source in COLLECT},
                         {"eia_petroleum": 101})

    def test_without_its_credit_line_the_licence_gate_refuses_a_source_before_any_request(self):
        registry = json.loads(daily.REGISTRY.read_text())
        for entry in registry["sources"]:
            if entry["id"] in COLLECT:
                entry.pop("credit")
        path = self.paths.archive.parent / "sources.json"
        path.write_text(json.dumps(registry))
        record = self.night(14, registry=path)
        for source in COLLECT:
            self.assertIn("LicenceError", record["added"][source]["error"])
        self.assertEqual(self.site.requested, [])

    def test_the_growth_limits_and_the_spend_cap_hold_for_them(self):
        self.nights_without_them(15)
        served = bundle.status(self.paths.bundle_root)["current"]
        with patch.multiple("scripts.daily.growth", ALERT_PASSAGES=1, PAUSE_PASSAGES=2):
            paused = self.night(16)
        error = test_daily_run.step(paused, "export")["error"]
        self.assertIn("GrowthPaused", error)
        self.assertIn(PETROLEUM, error)
        self.assertEqual(test_daily_run.step(paused, "embed")["outcome"], "not run")
        capped = self.night(17, spend_cap=0.000001)
        self.assertEqual((capped["status"], test_daily_run.step(capped, "embed")["outcome"]), ("capped", "capped"))
        self.assertEqual(bundle.status(self.paths.bundle_root)["current"], served)

    def test_the_reports_can_be_searched_and_cited_and_other_passages_stay_as_they_were(self):
        self.nights_without_them(15)
        before = self.passages()
        searches = json.loads((Path(daily.__file__).parent / "sanity_searches.json").read_text())
        record = self.night(16, sanity_searches=[s for s in searches if s["publisher"] in ("eia_news", *COLLECT)])
        found = test_daily_run.step(record, "check")["detail"]["sanity_searches"]
        self.assertEqual(sorted(found["top_passage"]), ["eia_gas_storage", "eia_news", "eia_petroleum"])
        after = self.passages()
        self.assertEqual(after["eia_news"], before["eia_news"])
        text, = after["eia_gas_storage"].values()
        self.assertIn("U.S. Energy Information Administration (EIA), Weekly Natural Gas Storage Report", text)
        self.assertIn("Working gas in storage was 3,200 Bcf", text)
        self.assertIn("published 10 December 2026", text)
        self.assertFalse(any("Distillate 110.0" in text for text in after["eia_petroleum"].values()))
        offered = Search.model_json_schema()["properties"]["source_id"]
        for source, name in (("eia_gas_storage", "Weekly Natural Gas Storage Report"), ("eia_petroleum", "Weekly Petroleum Status Report")):
            self.assertIn(source, json.dumps(offered))
            self.assertIn(name, offered["description"])
        entry, = (entry for entry in self.api().get("/api/sources").json()["sources"] if entry["id"] == "eia_gas_storage")
        self.assertEqual(entry["latest_release"], "2026-12-10")
        self.assertIn("Energy Information Administration", entry["credit"])


class DryRunTest(unittest.TestCase):
    """The documented dry runs, on those pages."""

    def setUp(self):
        self.site = Eia()
        self.site.past_editions(2)
        self.site.storage(date(2026, 12, 11), date(2026, 12, 17))
        self.enterContext(patch.object(dry_run, "fetch", lambda url: self.site(url)))
        self.enterContext(patch.object(ingestion_cli, "paced", lambda read, seconds: read))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def command(self, *extra, source="eia_petroleum", folder="dry"):
        printed = io.StringIO()
        with redirect_stdout(printed):
            code = dry_run.main([source, "--since", "2026-12-02", "--until", "2026-12-20",
                                 "--folder", str(self.root / folder), *extra])
        return code, printed.getvalue()

    def existing(self):
        """An archive that already holds one article, with its corpus."""
        from scripts.indexing.export import export_corpus
        import tiktoken

        archive = self.root / "data" / "eia.sqlite3"
        archive.parent.mkdir()
        with closing(sqlite3.connect(archive)) as db, redirect_stdout(io.StringIO()):
            prepare_database(db)
            Collection(db, archive.parent, date.min, date.max).save(
                test_news.article(date(2026, 12, 12), "1", "Henry Hub prices rose."), b"page")
            export_corpus(archive, archive.with_name("eia.passages.sqlite3"),
                          tiktoken.encoding_for_model("text-embedding-3-small"))
        return archive

    def test_it_lists_files_sizes_passages_tokens_and_cost_beside_what_is_collected_and_changes_nothing_there(self):
        archive = self.existing()
        before = {file: file.read_bytes() for file in archive.parent.iterdir()}
        code, printed = self.command("--beside", str(archive))
        self.assertEqual(code, 0, printed)
        for url in self.site.requested:
            self.assertRegex(printed, rf"[\d,]+ bytes  {url}\n")
        self.assertIn("7 files", printed)  # three pages with a PDF each, and the archive's listing
        self.assertRegex(printed, r"3 documents, 3 passages, \d{3} tokens, \$0\.0000\d to embed")
        self.assertRegex(printed, r"eia_news +1 documents +1 passages")
        self.assertEqual({file: file.read_bytes() for file in archive.parent.iterdir()}, before)

    def test_the_storage_report_is_one_page_and_one_document(self):
        code, printed = self.command(source="eia_gas_storage")
        self.assertEqual((code, self.site.requested), (0, [STORAGE]))
        self.assertIn("2026-12-17  Weekly Natural Gas Storage Report, week ending December 11, 2026", printed)
        self.assertRegex(printed, r"1 documents, 1 passages, \d{3} tokens")

    def test_it_keeps_every_reply_and_still_reports_when_a_page_has_another_form(self):
        self.site.pages[PETROLEUM + "archive/"] = b'<html><body><a href="/new">A new design</a></body></html>'
        code, printed = self.command()
        self.assertEqual(code, 1)
        self.assertIn("eia.gov/new", printed)
        self.assertIn("1 documents, 1 passages", printed)
        kept = [file.read_bytes() for file in sorted((self.root / "dry" / "replies").iterdir())]
        self.assertEqual(kept, [self.site.pages[url] for url in self.site.requested])

    def test_it_names_the_address_that_was_refused(self):
        self.site.pages[STORAGE] = HTTPError(STORAGE, 403, "Forbidden", None, None)
        code, printed = self.command(source="eia_gas_storage")
        self.assertEqual(code, 1)
        self.assertIn(f"HTTP Error 403: Forbidden  {STORAGE}", printed)

    def test_it_refuses_a_source_whose_requests_carry_a_key_before_any_request(self):
        requested, key = [], "0A1B2C3D-4E5F-6071-8293-A4B5C6D7E8F9"

        def fetch(url):
            requested.append(url)
            raise OSError("no answer")

        self.enterContext(patch.object(dry_run, "fetch", fetch))
        self.enterContext(patch.dict("os.environ", {"BEA_API_KEY": key, "EIA_API_KEY": key}))
        for source, instead in (("bea", "scripts.ingestion.collectors.bea"), ("eia_api", "key")):
            with self.subTest(source), redirect_stdout(io.StringIO()) as printed, redirect_stderr(io.StringIO()) as refused:
                with self.assertRaises(SystemExit):
                    dry_run.main([source, "--folder", str(self.root / source)])
                self.assertIn(instead, refused.getvalue())
                self.assertNotIn(key, printed.getvalue() + refused.getvalue())
                self.assertFalse((self.root / source).exists())
        self.assertEqual(requested, [])

    def test_it_refuses_a_folder_that_holds_anything(self):
        (self.root / "dry").mkdir()
        (self.root / "dry" / "eia.sqlite3").write_bytes(b"an archive")
        with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
            self.command()
        self.assertEqual(self.site.requested, [])


# Only this file's own tests, not the inherited ones again.
for _name in dir(test_daily_run.DailyRunTest):
    if _name.startswith("test_"):
        setattr(NightlyTest, _name, None)


if __name__ == "__main__":
    unittest.main()
