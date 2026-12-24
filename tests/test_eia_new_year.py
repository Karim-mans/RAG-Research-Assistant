"""EIA lists the articles of a new year on a page of their own, which is empty until the first one."""

from contextlib import closing
from datetime import date, datetime, timezone
from email.utils import format_datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.ingestion.cli import refresh
from scripts.ingestion.storage import prepare_database

LAST_YEAR = [date(2026, 12, 29), date(2026, 12, 31)]
NEW_YEAR = [date(2027, 1, day) for day in (4, 5, 6, 7, 8, 11, 12)]


def number(day):
    return day.toordinal()


def listing(days):
    return ("<ul>" + "".join(f"<li><span class='date'>{day:%B} {day.day}, {day.year}</span><h2><a href='detail.php?id="
                             f"{number(day)}'>Title</a></h2></li>" for day in days) + "</ul>").encode()


def feed(days, dated=True):
    def stamp(day):
        full = format_datetime(datetime(day.year, day.month, day.day, 14, tzinfo=timezone.utc))
        return full if dated else full.replace(f" {day.year}", "")
    return ("<rss><channel>" + "".join(f"<item><title>Title</title><link>https://www.eia.gov/todayinenergy/detail.php?id="
                                       f"{number(day)}</link><pubDate>{stamp(day)}</pubDate></item>" for day in days)
            + "</channel></rss>").encode()


def article(url):
    day = date.fromordinal(int(url.rpartition("=")[2]))
    return (f'<div class="tie-article"><span class="date">{day:%B} {day.day}, {day.year}</span><h1>Title</h1>'
            f"<p>Henry Hub prices rose.</p></div>").encode()


class NewYearTests(unittest.TestCase):
    """The nights of 1 to 13 January, each run on its own day, an article being out from the night after it."""

    def night(self, db, night, listed, feeds, dated):
        """Run one night. listed and feeds say which of the articles out by then the year's list and the feed show."""
        out = [day for day in NEW_YEAR if day < night]

        def read(url):
            if url.endswith("my=2026"):
                return listing(LAST_YEAR)
            if url.endswith("my=2027"):
                return listing(listed(night, out))
            return feed(LAST_YEAR + feeds(night, out), dated) if url.endswith(".xml") else article(url)

        class Tonight(date):
            today = classmethod(lambda cls: night)

        with patch("scripts.ingestion.cli.fetch", read), patch("scripts.ingestion.cli.date", Tonight):
            refresh("eia_news", None, night, db, server=True)

    def nights(self, listed=lambda night, out: out, feeds=lambda night, out: out, dated=True,
               empty="No article entries in the 2027 archive"):
        """Run every night; return those that failed, finding no list, and the new-year articles collected by the end."""
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "records.sqlite3"
            with closing(sqlite3.connect(db)) as archive:
                prepare_database(archive)
                with archive:
                    archive.execute("INSERT INTO source_refresh_state VALUES ('eia_news', '2026-12-31')")
            failed = []
            for day in range(1, 14):
                try:
                    self.night(db, date(2027, 1, day), listed, feeds, dated)
                except ValueError as error:
                    self.assertRegex(str(error), empty)
                    failed.append(day)
            with closing(sqlite3.connect(db)) as archive:
                days = [date.fromisoformat(day) for day, in archive.execute(
                    "SELECT published_on FROM document_metadata WHERE published_on > '2026-12-31' ORDER BY published_on")]
        return failed, days

    def test_the_nights_before_the_first_article_pass_and_every_article_is_collected(self):
        self.assertEqual(self.nights(), ([], NEW_YEAR))

    def test_a_list_empty_for_one_night_loses_nothing(self):
        broken = {"listed": lambda night, out: [] if night.day == 6 else out}
        self.assertEqual(self.nights(**broken), ([6], NEW_YEAR))
        self.assertEqual(self.nights(**broken, dated=False), ([6], NEW_YEAR))  # some feed items leave out the year
        # With nothing in the feed either, the night passes, and a later one still collects what it missed.
        self.assertEqual(self.nights(**broken, feeds=lambda night, out: []), ([], NEW_YEAR))

    def test_a_list_filled_days_late_loses_nothing(self):
        late = {"listed": lambda night, out: [day for day in out if night >= date(2027, 1, 9)]}
        self.assertEqual(self.nights(**late), ([5, 6, 7, 8], NEW_YEAR))
        self.assertEqual(self.nights(**late, feeds=late["listed"]), ([], NEW_YEAR))

    def test_a_new_years_list_that_shows_last_years_articles_counts_as_empty(self):
        shown = {"listed": lambda night, out: out if night >= date(2027, 1, 9) else LAST_YEAR}
        self.assertEqual(self.nights(**shown), ([5, 6, 7, 8], NEW_YEAR))

    def test_a_list_still_empty_after_the_tenth_fails(self):
        nothing = {"listed": lambda night, out: [], "feeds": lambda night, out: []}
        self.assertEqual(self.nights(**nothing), ([11, 12, 13], []))

    def test_an_empty_list_for_last_year_fails_too(self):
        with patch(f"{__name__}.LAST_YEAR", []):
            failed, _ = self.nights(empty="No article entries in the 2026 archive")
        self.assertEqual(failed, list(range(1, 14)))


if __name__ == "__main__":
    unittest.main()
