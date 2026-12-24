"""What a publisher corrects, replaces or lists late, after the night that first read it: later nights read it again."""

from contextlib import closing, redirect_stdout
from datetime import date, timedelta
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from openpyxl import Workbook

from scripts.daily import report
from scripts.ingestion import cli
from scripts.ingestion.storage import prepare_database
from tests import test_daily_run
from tests.test_daily_run import TODAY, two_page_report
from tests.test_fed_projections import hold
from tests.test_forecast_files import edition

FIXTURES = Path(__file__).parent / "fixtures/collectors"
BULLETIN = "https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/april2025"
EIA = "https://www.eia.gov/todayinenergy/detail.php?id="
CLEW = "https://www.cleanenergywire.org"
CAP = "changes-energy-price-cap-between-1-january-and-31-march-2027"
STATEMENT = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"


def days(first, last):
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def gone(url, code=404):
    return HTTPError(url, code, "Not Found", {}, None)


def workbook(*rows):
    book, raw = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(raw)
    return raw.getvalue()


class Publisher:
    """A site as it stands on `today`: `pages` maps an address, or its end, to its bytes, an error to raise, or what
    gives either for a day."""

    def __init__(self, pages):
        self.pages, self.today, self.asked = pages, None, []

    def __call__(self, url):
        self.asked.append(url)
        page = next(page for end, page in self.pages.items() if url.endswith(end))
        page = page(self.today) if callable(page) else page
        if isinstance(page, Exception):
            raise page
        return page


class Nights(unittest.TestCase):
    source = None

    def setUp(self):
        self.archive = Path(self.enterContext(tempfile.TemporaryDirectory())) / "data" / "eia.sqlite3"
        self.archive.parent.mkdir()
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
        self.enterContext(patch.object(cli, "paced", lambda read, seconds: read))

    def sql(self, statement, *values):
        with closing(sqlite3.connect(self.archive)) as db, db:
            return db.execute(statement, values).fetchall()

    def nights(self, site, *nights):
        """Run these nights in turn, the first from its own day; gives what each run counted."""
        if not self.sql("SELECT 1 FROM source_refresh_state"):
            self.sql("INSERT INTO source_refresh_state VALUES (?, ?)", self.source, nights[0].isoformat())
        runs = []
        for site.today in nights:
            site.asked.clear()
            with redirect_stdout(io.StringIO()):
                runs.append(cli.refresh(self.source, None, site.today, self.archive, server=True, read=site))
        return runs

    def copies(self, url):
        """The paragraphs of each copy held of a page, oldest first."""
        return [" ".join(json.loads(paragraphs)) for paragraphs, in self.sql(
            "SELECT document_json ->> '$.paragraphs' FROM snapshots WHERE url = ? ORDER BY id", url)]

    def checkpoint(self):
        return self.sql("SELECT through_date FROM source_refresh_state WHERE source_id = ?", self.source)[0][0]


class OnsTest(Nights):
    source = "ons"

    def site(self, corrected):
        def bulletin(rate, more=""):
            return f"<main><h1>Consumer price inflation, UK: April 2025</h1><p>CPI rose by {rate}%.</p>{more}</main>".encode()

        def series(code):
            return lambda day: json.dumps({"description": {"cdid": code}, "months": [
                {"value": "3.5" if day <= corrected else "3.4"}]}).encode()

        return Publisher({
            "previousreleases": f'<li><h2><a data-gtm-search-result-release-date="20250521" href="{BULLETIN}">April</a></h2></li>'
                                '<li><h2><a data-gtm-search-result-release-date="20250116" href="/december2024">'
                                "December</a></h2></li>".encode(),
            "/previous/v1": bulletin("3.5"), "/d7g7/mm23/data": series("D7G7"), "/l55o/mm23/data": series("L55O"),
            BULLETIN: lambda day: bulletin("3.5") if day <= corrected else
            bulletin("3.4", f'<a href="{BULLETIN}/previous/v1">Previous version</a>')})

    def test_a_bulletin_corrected_two_weeks_later_is_collected_with_the_version_it_replaced(self):
        # As it happened: ONS published April 2025's rate on 21 May and corrected it on 5 June.
        site = self.site(corrected=date(2025, 6, 5))
        self.nights(site, date(2025, 5, 21), date(2025, 5, 22), date(2025, 5, 23), date(2025, 6, 5))
        self.assertEqual(self.copies(BULLETIN), ["CPI rose by 3.5%."])
        self.nights(site, date(2025, 6, 6), date(2025, 6, 7))
        self.assertEqual(self.copies(BULLETIN), ["CPI rose by 3.5%.", "CPI rose by 3.4%."])
        self.assertEqual(self.copies(BULLETIN + "/previous/v1"), ["CPI rose by 3.5%."])

    def test_an_older_bulletin_is_left_alone_and_a_window_asked_for_by_hand_stays_as_it_is(self):
        site = self.site(corrected=date(2025, 6, 5))
        self.nights(site, date(2025, 5, 21), date(2025, 5, 22), date(2025, 9, 1))
        self.nights(site, date(2025, 9, 2))
        self.assertNotIn(BULLETIN, site.asked)
        site.asked.clear()
        with redirect_stdout(io.StringIO()):
            cli.refresh("ons", date(2025, 6, 1), date(2025, 6, 10), self.archive, read=site)
        self.assertNotIn(BULLETIN, site.asked)


class EiaNewsTest(Nights):
    source = "eia_news"

    def site(self, articles, pages):
        listing = "<ul>" + "".join(f"<li><span class='date'>{day:%B} {day.day}, {day.year}</span><h2><a href='detail.php?id="
                                   f"{number}'>Title</a></h2></li>" for number, day in articles.items()) + "</ul>"
        return Publisher({"my=2026": listing.encode(), **{f"id={number}": page for number, page in pages.items()}})

    def page(self, text, day):
        return (f'<div class="tie-article"><span class="date">{day:%B} {day.day}, {day.year}</span><h1>Title</h1>'
                f"<p>{text}</p></div>").encode()

    def test_an_article_corrected_within_two_weeks_is_saved_again_once(self):
        first = date(2026, 12, 1)
        site = self.site({1: first}, {1: lambda day: self.page(
            "Exports rose 5%." if day < date(2026, 12, 9) else "Exports rose 6%. This article was updated.", first)})
        runs = self.nights(site, *days(first, date(2026, 12, 12)))
        self.assertEqual(self.copies(EIA + "1"), ["Exports rose 5%.", "Exports rose 6%. This article was updated."])
        self.assertEqual([run.added for run in runs], [1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0])

    def test_a_held_article_that_cannot_be_read_again_keeps_its_copy_and_does_not_fail_the_night(self):
        first, second = date(2026, 12, 1), date(2026, 12, 9)
        article = self.page("Exports rose 5% as three terminals opened on the Gulf Coast.", first)
        for wrong in (gone(EIA + "1"), gone(EIA + "1", 403), URLError("timed out"),
                      b"<html><body><h1>Down for maintenance</h1></body></html>",
                      self.page("Sorry.", first), self.page("Exports rose 5% as three terminals opened.", second)):
            with self.subTest(wrong=str(wrong)[:60]):
                self.setUp()
                site = self.site({1: first}, {1: article})
                self.nights(site, first, date(2026, 12, 2))
                site = self.site({1: first, 2: second},
                                 {1: wrong, 2: self.page("Imports fell.", second)})
                run, = self.nights(site, date(2026, 12, 10))
                self.assertEqual(self.copies(EIA + "1"), ["Exports rose 5% as three terminals opened on the Gulf Coast."])
                self.assertEqual(self.copies(EIA + "2"), ["Imports fell."])
                self.assertEqual(self.checkpoint(), "2026-12-10")
                self.assertEqual(len(run.notes), 1)
                self.assertIn(EIA + "1", run.notes[0])
                self.assertIn("copy held", run.notes[0])

    def test_a_new_article_that_cannot_be_read_still_fails_the_source_and_keeps_its_place(self):
        first, second = date(2026, 12, 1), date(2026, 12, 9)
        self.nights(self.site({1: first}, {1: self.page("Exports rose 5%.", first)}), first, date(2026, 12, 2))
        for wrong in (gone(EIA + "2"), URLError("timed out"), b"<html><body>Sorry</body></html>"):
            with self.subTest(wrong=str(wrong)[:60]), self.assertRaisesRegex(RuntimeError, "id=2"):
                self.nights(self.site({1: first, 2: second}, {1: self.page("Exports rose 5%.", first), 2: wrong}),
                            date(2026, 12, 10))
            self.assertEqual(self.checkpoint(), "2026-12-02")

    def test_a_site_that_stops_answering_is_not_asked_for_every_held_page(self):
        out = {number: date(2026, 12, number) for number in range(1, 9)}
        pages = {number: self.page("Exports rose 5%.", day) for number, day in out.items()}
        self.nights(self.site(out, pages), date(2026, 12, 1), date(2026, 12, 9))
        down = self.site(out, dict.fromkeys(pages, URLError("timed out")))
        run, = self.nights(down, date(2026, 12, 10))
        self.assertEqual(len([url for url in down.asked if "detail.php" in url]), 1)
        self.assertEqual(len(run.notes), 1)


class CleanEnergyWireTest(Nights):
    source = "clew"

    def test_an_article_corrected_the_next_day_is_saved_again(self):
        out = date(2026, 12, 15)
        site = Publisher({
            "/news": f'<div class="views-row"><time datetime="{out}T09:00:00Z"></time><h2><a href="/news/a">Title</a></h2>'
                     '</div><div class="views-row"><time datetime="2026-01-02T09:00:00Z"></time><h2><a href="/news/b">Old'
                     "</a></h2></div>".encode(),
            "/news/a": lambda day: '<article><div class="field--name-field-global-text"><p>Wind power rose {}.</p></div>'
                                   "</article>".format("4%" if day < date(2026, 12, 18) else "5%").encode()})
        self.nights(site, *days(out, date(2026, 12, 18)))
        self.assertEqual(self.copies(CLEW + "/news/a"), ["Wind power rose 4%.", "Wind power rose 5%."])
        self.nights(site, date(2026, 12, 20))
        self.nights(site, date(2026, 12, 21))
        self.assertNotIn(CLEW + "/news/a", site.asked)


class FedTest(Nights):
    source = "fed"
    calendar = (FIXTURES / "fed/fomccalendars.htm").read_text()

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.archive)) as db:
            hold(db)

    def site(self, **pages):
        site = {name: (FIXTURES / "fed" / name).read_bytes()
                for name in ("fomccalendars.htm", "fomcprojtabl20261209.htm", "monetary20261209a.htm")}
        earlier = b'<div id="article"><p>The Federal Open Market Committee set the target range.</p></div>'
        return Publisher({**site, **pages, ".htm": earlier})

    def test_a_statement_listed_after_its_night_is_collected_when_it_appears(self):
        site = self.site()
        early = self.calendar.replace("monetary20261209a.htm", "none").replace("fomcprojtabl20261209.htm", "none")
        site.pages["fomccalendars.htm"] = lambda day: (early if day < date(2026, 12, 14) else self.calendar).encode()
        self.nights(site, *days(date(2026, 12, 9), date(2026, 12, 13)))
        self.assertEqual(self.copies(STATEMENT), [])
        self.nights(site, date(2026, 12, 14), date(2026, 12, 15))
        self.assertEqual(len(self.copies(STATEMENT)), 1)
        self.assertIn("target range", self.copies(STATEMENT)[0])

    def test_a_corrected_projections_page_is_saved_again(self):
        site, name = self.site(), "fomcprojtabl20261209.htm"
        whole = site.pages[name]
        self.assertIn(b"3.4", whole)
        site.pages[name] = lambda day: whole.replace(b"3.4", b"3.9", 1) if day < date(2026, 12, 12) else whole
        runs = self.nights(site, *days(date(2026, 12, 9), date(2026, 12, 14)))
        self.assertEqual([run.added for run in runs][1:], [0, 0, 1, 0, 0])


class OutlookTest(Nights):
    source = "eia_steo"

    def test_a_workbook_replaced_at_its_address_is_collected_and_a_notice_is_not_read_again(self):
        first, second = (edition("2026-12", "2026-11", [value] * 13) for value in (2., 3.))
        site = Publisher({
            "outlook.php": b"""<table><tr><td>December 2026</td><td>12/08/2026</td><td><a href="dec26.pdf">Report</a></td>
                <td><a href="dec26_base.xlsx">Tables</a> <a href="changes.php">Notice</a></td></tr></table>""",
            "dec26.pdf": two_page_report("We expect prices to rise."), "changes.php": b"<p>The series list has changed.</p>",
            "dec26_base.xlsx": lambda day: first if day < date(2026, 12, 11) else second})
        self.nights(site, *days(date(2026, 12, 8), date(2026, 12, 12)))
        self.assertNotIn("https://www.eia.gov/outlooks/steo/changes.php", site.asked)
        held = dict(self.sql("SELECT kind, count(*) FROM source_assets GROUP BY kind"))
        self.assertEqual((held["workbook"], held["report"], held["notice"]), (2, 1, 1))
        self.nights(site, date(2026, 12, 23))
        self.nights(site, date(2026, 12, 24))
        self.assertEqual([url.rpartition("/")[2] for url in site.asked], ["outlook.php"])

    def test_a_held_file_that_cannot_be_read_again_is_kept(self):
        listing = (b'<table><tr><td>December 2026</td><td>12/08/2026</td><td><a href="dec26_base.xlsx">Tables</a></td></tr>'
                   b"</table>")
        good = edition("2026-12", "2026-11", [2.] * 13)
        for wrong in (gone("dec26_base.xlsx"), b"<html><body>We'll be right back</body></html>"):
            with self.subTest(wrong=str(wrong)):
                self.setUp()
                site = Publisher({"outlook.php": listing, "dec26_base.xlsx": lambda day, wrong=wrong:
                                  good if day < date(2026, 12, 9) else wrong})
                runs = self.nights(site, date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10))
                self.assertEqual([len(run.notes) for run in runs], [0, 1, 1])
                self.assertEqual(self.checkpoint(), "2026-12-10")
                self.assertEqual(self.sql("SELECT count(*) FROM source_assets WHERE kind = 'workbook'"), [(1,)])


class OfgemTest(Nights):
    source = "ofgem"
    out = date(2026, 11, 25)

    def article(self, text):
        return (f'<main><h1>Changes to energy price cap</h1><time datetime="{self.out}"></time><div class="c-wysiwyg">'
                f"<p>{text}</p></div></main>").encode()

    def site(self, **pages):
        return Publisher({
            "default-tariff-levels": b"""<section><h2>1 January to 31 March 2027</h2>
                <a href="/rates.xlsx">Energy price cap levels: rates model</a><a href="/levels.xlsx">Energy price cap levels</a>
                <a href="/annex-9.xlsx">Final levelised cap rates model (Annex 9)</a>
                <a href="/summary.xlsx">Summary of changes to energy price cap</a></section>""",
            **dict.fromkeys(("levels.xlsx", "annex-9.xlsx", "summary.xlsx"), workbook(["Unit rate", 5.93])),
            "sitemap.xml": b"<urlset><url><loc>https://www.ofgem.gov.uk/press-release/energy-price-cap-january-2027</loc>"
                           b"</url></urlset>",
            CAP: self.article("Electricity costs 26.32p per kWh."), "rates.xlsx": workbook(["Unit rate", 26.32]),
            "energy-price-cap-january-2027": self.article("The energy price cap will rise."), **pages})

    ANNOUNCEMENT = "https://www.ofgem.gov.uk/news/" + CAP
    RELEASE = "https://www.ofgem.gov.uk/press-release/energy-price-cap-january-2027"

    def test_a_corrected_announcement_and_press_release_are_saved_again(self):
        fixed = date(2026, 12, 2)
        site = self.site(**{
            CAP: lambda day: self.article(f"Electricity costs {'26.32p' if day < fixed else '27.69p'} per kWh."),
            "energy-price-cap-january-2027": lambda day: self.article(
                f"The energy price cap will rise {'2%' if day < fixed else '4%'}.")})
        self.nights(site, *days(self.out, date(2026, 12, 4)))
        self.assertEqual(self.copies(self.ANNOUNCEMENT),
                         ["Electricity costs 26.32p per kWh.", "Electricity costs 27.69p per kWh."])
        self.assertEqual(self.copies(self.RELEASE),
                         ["The energy price cap will rise 2%.", "The energy price cap will rise 4%."])
        self.assertNotIn("https://www.ofgem.gov.uk/sitemap.xml", site.asked)  # the press release's address is known

    def test_an_announcement_listed_after_its_night_is_collected_with_its_press_release(self):
        site = self.site()
        listing = site.pages["default-tariff-levels"]
        before = b"<section><h2>1 October to 31 December 2026</h2></section>"
        site.pages["default-tariff-levels"] = lambda day: listing if day >= date(2026, 11, 28) else before
        site.pages["changes-energy-price-cap-between-1-october-and-31-december-2026"] = \
            self.article("October rates.").replace(b"2026-11-25", b"2026-08-27")
        self.nights(site, *days(self.out, date(2026, 11, 29)))
        self.assertEqual(self.copies(self.ANNOUNCEMENT), ["Electricity costs 26.32p per kWh."])
        self.assertEqual(self.copies(self.RELEASE), ["The energy price cap will rise."])
        # The file was not seen until after the announcement, so it is dated by the day it was collected.
        (metadata,), = self.sql("SELECT metadata_json FROM source_assets WHERE url LIKE '%rates.xlsx'")
        self.assertEqual(json.loads(metadata).get("announced_on"), "2026-11-25")

    def test_a_registered_file_whose_original_is_not_on_this_machine_stops_no_night(self):
        # The server's archive came from the Mac with the text of every file but not all the originals.
        self.nights(self.site(), self.out, date(2026, 11, 26))
        shutil.rmtree(self.archive.parent / "research_sources")
        for run in self.nights(self.site(), date(2026, 11, 28), date(2026, 11, 29)):
            self.assertEqual((run.added, run.notes), (0, []))
        self.assertEqual(self.checkpoint(), "2026-11-29")

    def test_held_pages_and_files_that_cannot_be_read_again_are_kept(self):
        for wrong in ({CAP: gone(CAP)}, {"energy-price-cap-january-2027": gone("release")}, {"rates.xlsx": gone("rates.xlsx")},
                      {CAP: b"<html><body>Sorry</body></html>"}, {"rates.xlsx": b"<html><body>Sorry</body></html>"}):
            with self.subTest(wrong=str(wrong)):
                self.setUp()
                self.nights(self.site(), self.out, date(2026, 11, 26))
                run, = self.nights(self.site(**wrong), date(2026, 11, 28))
                self.assertEqual(len(run.notes), 1)
                self.assertEqual(self.checkpoint(), "2026-11-28")
                self.assertEqual(len(self.copies(self.ANNOUNCEMENT)), 1)


class NoticeTest(unittest.TestCase):
    """What a collector notes reaches the night's record and its email, though nothing failed."""

    setUp, steps, run_daily = (vars(test_daily_run.DailyRunTest)[name] for name in ("setUp", "steps", "run_daily"))
    no_waiting = vars(test_daily_run.DailyRunTest)["no_waiting"]

    def night(self, day, *notes):
        from scripts.ingestion.collectors import ons

        def collect(run):
            for text in notes:
                run.note(text)

        self.collectors.articles = [test_daily_run.article(day, day.isoformat(), f"Henry Hub prices rose on {day}.")]
        with patch.object(ons, "collect", collect):
            return self.run_daily(day)

    def test_a_note_is_emailed_once_and_again_each_monday_while_it_stands(self):
        monday = TODAY - timedelta(days=TODAY.weekday()) + timedelta(days=7)
        said = "April's page could not be read again. The copy held stays."
        record = self.night(monday + timedelta(days=1), said)
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertEqual(record["added"]["ons"]["notes"], [said])
        subject, body = report.alert(record)
        self.assertIn("with a notice", subject)
        self.assertIn(said, body)
        record = self.night(monday + timedelta(days=2), said)
        self.assertEqual(record["added"]["ons"]["notes"], [said])
        self.assertIsNone(report.alert(record))
        record = self.night(monday + timedelta(days=3), said, "Another page is gone.")
        self.assertNotIn(said, report.alert(record)[1])
        self.assertIn("Another page is gone.", report.alert(record)[1])
        self.assertIn(said, report.alert(self.night(monday + timedelta(days=7), said))[1])
        self.assertNotIn("notes", self.night(monday + timedelta(days=8))["added"]["ons"])
