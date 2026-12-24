"""A Federal Reserve statement that is listed late, or answered once with another page, never leaves a wrong rate."""

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile

from scripts.economy.rates import write_rates
from scripts.ingestion.storage import store_article
from tests.test_corrections import FIXTURES, Nights, Publisher, gone
from tests.test_fed_projections import hold, statements
from tests.test_rates_file import goals_release

CALENDAR = (FIXTURES / "fed/fomccalendars.htm").read_text()
STATEMENT, PROJECTIONS, OCTOBER = "monetary20261209a.htm", "fomcprojtabl20261209.htm", "monetary20261028a.htm"
PRESS = "https://www.federalreserve.gov/newsevents/pressreleases/"
NOTICE = b"<html><body><main><h1>Scheduled maintenance</h1><p>Please try again in a few minutes.</p></main></body></html>"
NIGHTS = date(2026, 12, 10), date(2026, 12, 11)


def without(*names):
    page = CALENDAR
    for name in names:
        page = page.replace(name, "none")
    return page.encode()


class FedNights(Nights):
    source = "fed"

    def setUp(self):
        super().setUp()
        with closing(sqlite3.connect(self.archive)) as db:
            hold(db)  # every statement to October's and every projections page to September's
            store_article(db, goals_release(), b"")
        self.sql("INSERT INTO source_refresh_state VALUES ('fed', '2026-12-09')")

    def site(self, **pages):
        site = {name: (FIXTURES / "fed" / name).read_bytes() for name in ("fomccalendars.htm", PROJECTIONS, STATEMENT)}
        minutes = (b'<div id="article"><h3>Minutes of the Federal Open Market Committee</h3><p>The Committee discussed '
                   b"the outlook.</p></div>")
        october = "<div id='article'><p class='article__time'>October 28, 2026</p><div>{}</div></div>".format(
            "".join(f"<p>{paragraph}</p>" for paragraph in statements()[-1]["paragraphs"])).encode()
        return Publisher({**site, OCTOBER: october, **pages, ".htm": minutes})

    def rate(self, served=None):
        """The Interest rates page's US range and what went wrong, from the archive as it stands."""
        folder = Path(tempfile.mkdtemp(dir=self.archive.parent))
        with closing(sqlite3.connect(self.archive)) as db:
            problems = write_rates(db, folder, served)
        page = folder / "rates.json"
        parts = json.loads(page.read_text())["parts"] if page.exists() else []
        return next((part["rate"] for part in parts if part["country"] == "us"), None), problems

    def newest(self):
        rate, problems = self.rate()
        self.assertEqual(problems, [])
        return rate["values"][-1]["day"], rate["values"][-1]["low"], rate["values"][-1]["high"]


class LateOrWrongTest(FedNights):
    def test_another_page_at_the_statements_address_is_not_saved_and_the_next_night_reads_it(self):
        january = (FIXTURES / "fed/archived/monetary20260128a.htm").read_bytes()
        for wrong in (NOTICE, january, b""):
            with self.subTest(wrong=wrong[:40]):
                self.setUp()
                site = self.site(**{STATEMENT: lambda day, wrong=wrong: wrong if day == NIGHTS[0] else
                                    (FIXTURES / "fed" / STATEMENT).read_bytes()})
                with self.assertRaisesRegex(ValueError, STATEMENT):
                    self.nights(site, NIGHTS[0])
                self.assertEqual(self.copies(PRESS + STATEMENT), [])
                self.assertEqual(self.checkpoint(), "2026-12-09")
                # The other pages of that night are collected all the same.
                self.assertEqual(self.sql("SELECT count(*) FROM snapshots WHERE url LIKE ?", "%" + PROJECTIONS), [(1,)])
                self.nights(site, NIGHTS[1])
                self.assertEqual(self.newest(), ("2026-12-09", 4.0, 4.25))

    def test_projections_without_their_tables_and_minutes_without_their_text_are_not_saved(self):
        for name in (PROJECTIONS, "fomcminutes20261028.htm"):
            with self.subTest(name=name):
                self.setUp()
                with self.assertRaisesRegex(ValueError, name):
                    self.nights(self.site(**{name: NOTICE}), NIGHTS[0])
                self.assertEqual(self.sql("SELECT count(*) FROM snapshots WHERE url LIKE ?", "%" + name), [(0,)])
                self.assertEqual(self.newest()[0], "2026-12-09")

    def test_a_release_on_the_goals_that_sets_no_rate_is_still_collected(self):
        goals = """<div id="article"><p class="article__time">December 09, 2026</p><h3>Federal Open Market Committee reaffirms
            its "Statement on Longer-Run Goals and Monetary Policy Strategy"</h3><p>The Committee reaffirmed it.</p></div>"""
        self.nights(self.site(**{STATEMENT: goals.encode()}), NIGHTS[0])
        self.assertEqual(len(self.copies(PRESS + STATEMENT)), 1)
        self.assertEqual(self.newest(), ("2026-10-28", 3.75, 4.0))

    def test_a_statement_missing_from_the_calendar_is_told_and_collected_whenever_it_appears(self):
        site = self.site(**{"fomccalendars.htm": lambda day: without(STATEMENT) if day < date(2027, 3, 1) else
                            CALENDAR.encode()})
        early, on_time, late = self.nights(site, date(2026, 12, 9), date(2026, 12, 10), date(2027, 1, 25))
        self.assertEqual(early.notes, [])  # the meeting ended that day
        self.assertEqual(len(on_time.notes), 1)
        self.assertIn("2026-12-09", on_time.notes[0])
        self.assertEqual(late.notes, on_time.notes)
        self.nights(site, date(2027, 2, 28))  # more than two months later
        self.assertEqual(self.newest()[0], "2026-10-28")
        self.nights(site, date(2027, 3, 1))
        self.assertEqual(self.newest(), ("2026-12-09", 4.0, 4.25))

    def test_older_releases_already_held_are_not_read_again(self):
        site = self.site()
        self.nights(site, *NIGHTS)  # the first also collects what was not held
        self.assertEqual({url.rpartition("/")[2] for url in site.asked} - {"fomccalendars.htm"},
                         {STATEMENT, PROJECTIONS, OCTOBER, "fomcminutes20261028.htm"})

    def test_a_calendar_that_links_no_release_fails_the_source(self):
        page = CALENDAR.replace("/monetary", "/policy").replace("/fomcminutes", "/record").replace("/fomcprojtabl", "/sep")
        with self.assertRaisesRegex(ValueError, "No releases"):
            self.nights(self.site(**{"fomccalendars.htm": page.encode()}), NIGHTS[0])

    def test_a_lost_connection_ends_the_night_and_the_next_one_collects_the_rest(self):
        site = self.site(**{PROJECTIONS: lambda day: gone(PROJECTIONS, 503) if day == NIGHTS[0] else
                            (FIXTURES / "fed" / PROJECTIONS).read_bytes()})
        with self.assertRaises(OSError):
            self.nights(site, NIGHTS[0])
        self.assertEqual(self.checkpoint(), "2026-12-09")
        self.nights(site, NIGHTS[1])
        self.assertEqual(self.newest()[0], "2026-12-09")


class MissingDecisionTest(FedNights):
    """The page is written from every statement held, so one between two others can be missing."""

    def january(self, verb, low, high):
        doc = json.loads(json.dumps(statements()[-1]).replace("2026-10-28", "2027-01-27").replace("20261028", "20270127"))
        doc["paragraphs"] = [f"The Committee decided to {verb} the target range for the federal funds rate {low} to {high} "
                             "percent."]
        with closing(sqlite3.connect(self.archive)) as db:
            store_article(db, doc, b"")

    def test_a_rate_kept_or_moved_from_another_range_than_the_one_held_stops_the_us_part(self):
        # October's statement kept 3-3/4 to 4 percent; December's rise to 4 to 4-1/4 percent is not held.
        for change in (("maintain", "at 4", "4-1/4"), ("raise", "by 1/4 percentage point to 4-1/4", "4-1/2"),
                       ("lower", "by 1/4 percentage point to 3-3/4", "4"), ("lower", "to 4", "4-1/4")):
            with self.subTest(change=change):
                self.setUp()
                served = {"parts": [{"country": "us", "rate": {"values": ["what is shown"]}, "projections": None}]}
                self.january(*change)
                rate, (problem,) = self.rate(served)
                self.assertRegex(problem, "^US part: .*monetary20270127a.*monetary20261028a.*missing")
                self.assertEqual(rate, {"values": ["what is shown"]})

    def test_a_move_from_the_range_held_is_read(self):
        for change, now in ((("maintain", "at 3-3/4", "4"), (3.75, 4.0)),
                            (("raise", "by 1/2 percentage point to 4-1/4", "4-1/2"), (4.25, 4.5)),
                            (("lower", "to 3-1/2", "3-3/4"), (3.5, 3.75))):
            with self.subTest(change=change):
                self.setUp()
                self.january(*change)
                self.assertEqual(self.newest(), ("2027-01-27", *now))
                self.assertEqual(set(self.rate()[0]["values"][-1]), {"day", "decision", "low", "high", "middle", "url"})
