"""The first server night of Clean Energy Wire on an archive that already holds its older articles: it starts where the
archive is, asks for little, and adds nothing twice."""

from contextlib import closing, redirect_stdout
from datetime import date, timedelta
from email.message import Message
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts.daily import run as daily
from scripts.deploy import bundle
from scripts.ingestion import cli
from scripts.ingestion.collectors import clew
from scripts.ingestion.storage import prepare_database
from tests.test_daily_run import Collectors, FixedVectors, SUMMARY_USAGE, summary_client

TONIGHT = date(2026, 12, 22)
SITE = "https://www.cleanenergywire.org"
LISTED = 10  # articles on one listing page


class Site:
    """The publisher's listing, newest first, and its articles: one report and one roundup every day it is given."""

    def __init__(self, days):
        self.requested, self.articles = [], []
        for day in days:
            self.articles.append((day, f"/news/german-energy-transition-{day}", f"Energy transition on {day}",
                                  f"Germany's renewable power share and energy transition as reported on {day}."))
            slug = f"/news/brief-{day.day}-{day:%B-%y}".lower()
            self.articles.append((day, slug, f"In brief | {day}", f"Reuters: What happened in the power market on {day}."))
        self.articles.sort(reverse=True)

    def __call__(self, url):
        self.requested.append(url)
        path = url.removeprefix(SITE)
        if path.split("?")[0] == "/news":
            page = int(path.partition("page=")[2] or 0)
            rows = "".join(f'<div class="views-row"><time datetime="{day}T09:00:00Z"></time><h2><a href="{address}">{title}'
                           "</a></h2></div>" for day, address, title, _ in self.articles[page * LISTED:(page + 1) * LISTED])
            more = f'<a rel="next" href="?page={page + 1}">Next</a>' if len(self.articles) > (page + 1) * LISTED else ""
            return f"<html><body>{rows}{more}</body></html>".encode()
        text = next(text for _, address, _, text in self.articles if address == path)
        return f'<article><div class="field--name-field-global-text"><p>{text}</p></div></article>'.encode()


def days_to(last, count, step=1):
    return [last - timedelta(days=n * step) for n in range(count)]


class FirstNight(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = daily.Paths(root / "data" / "eia.sqlite3", root / "data" / "chroma", root / "served", root / "public")
        self.paths.archive.parent.mkdir()
        with closing(sqlite3.connect(self.paths.archive)) as db:
            prepare_database(db)
        self.enterContext(patch.object(cli, "paced", lambda read, seconds: read))

    def sql(self, statement, *values):
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            return db.execute(statement, values).fetchall()

    def archived(self, days, *, checkpoint=None, roundup_label="news_roundup"):
        """An archive filled by hand before the server collected this source, with the label its roundups had then."""
        with redirect_stdout(io.StringIO()):
            cli.refresh("clew", None, max(days), self.paths.archive, read=Site(days))
        self.sql("UPDATE snapshots SET document_json = json_set(document_json, '$.metadata.document_type', ?) "
                 "WHERE url LIKE '%/news/brief-%'", roundup_label)
        self.sql("DELETE FROM source_refresh_state")
        if checkpoint:
            self.sql("INSERT INTO source_refresh_state VALUES ('clew', ?)", checkpoint.isoformat())

    def night(self, site, day=TONIGHT):
        with redirect_stdout(io.StringIO()):
            return cli.refresh("clew", None, day, self.paths.archive, server=True, read=site)

    def checkpoint(self):
        return dict(self.sql("SELECT source_id, through_date FROM source_refresh_state")).get("clew")

    def test_without_a_checkpoint_it_starts_at_the_newest_article_held_and_adds_only_new_ones(self):
        old = days_to(TONIGHT - timedelta(days=4), 300)
        for label in ("news_roundup", "news_article"):
            with self.subTest(label=label):
                self.sql("DELETE FROM snapshots")
                self.archived(old, roundup_label=label)
                before = self.sql("SELECT id, document_json FROM snapshots ORDER BY id")
                site = Site(days_to(TONIGHT, 4) + old)
                run = self.night(site)
                # The newest day held and the three before it are read again, for changes.
                self.assertEqual((run.added, run.processed), (8, 16))
                self.assertLessEqual(len(site.requested), 18)
                self.assertEqual(self.sql("SELECT id, document_json FROM snapshots ORDER BY id")[:len(before)], before)
                self.assertEqual(self.checkpoint(), TONIGHT.isoformat())

    def test_a_checkpoint_is_followed_and_articles_held_after_it_are_not_saved_again(self):
        old = days_to(TONIGHT - timedelta(days=4), 60)
        self.archived(old, checkpoint=TONIGHT - timedelta(days=20))
        run = self.night(Site(days_to(TONIGHT, 4) + old))
        self.assertEqual((run.added, run.processed), (8, 48))

    def test_a_long_gap_or_an_empty_archive_is_caught_up_for_two_months_at_most_and_the_gap_is_reported(self):
        self.archived(days_to(TONIGHT - timedelta(days=200), 5), checkpoint=TONIGHT - timedelta(days=200))
        site = Site(days_to(TONIGHT, 205))
        run = self.night(site)
        self.assertEqual(run.added, 122)
        self.assertEqual(run.not_collected, "2026-06-06 to 2026-10-22")
        self.assertEqual(self.checkpoint(), TONIGHT.isoformat())
        self.sql("DELETE FROM snapshots")
        self.sql("DELETE FROM source_refresh_state")
        self.assertEqual(self.night(Site(days_to(TONIGHT, 205))).added, 122 + 6)  # with the three days read again

    def test_a_night_broken_off_leaves_what_it_missed_to_the_next(self):
        """The newest articles are saved first, so the start may not be worked out from them again."""
        old = days_to(TONIGHT - timedelta(days=4), 30)
        self.archived(old)
        site = Site(days_to(TONIGHT, 4) + old)

        def failing(url):
            if len(site.requested) == 4:
                raise OSError("connection lost")
            return site(url)
        with self.assertRaises(OSError):
            self.night(failing)
        self.assertEqual(self.night(site).added, 8 - 3)

    def test_a_night_stops_at_its_limits_and_keeps_its_place(self):
        self.archived(days_to(TONIGHT - timedelta(days=9), 5))
        start = (TONIGHT - timedelta(days=9)).isoformat()
        site = Site(days_to(TONIGHT, 14))
        with patch.object(clew, "MAX_REQUESTS", 6), self.assertRaisesRegex(RuntimeError, "6 requests"):
            self.night(site)
        self.assertEqual((len(site.requested), self.checkpoint()), (6, start))
        with patch.object(clew, "MAX_SECONDS", -1), self.assertRaisesRegex(RuntimeError, "seconds"):
            self.night(site)

    def busy_night(self, tries, retry_after=None, **limits):
        """A night over 14 new days on a site that refuses each address until its last of `tries`. Returns (requests
        sent, seconds waited, the error the night stopped with or None). Nothing is sent and no time passes."""
        self.archived(days_to(TONIGHT - timedelta(days=9), 5))
        site, sent, clock = Site(days_to(TONIGHT, 14)), [], [1000.0]

        def answer(request, timeout):
            sent.append(url := request.full_url)
            if sent.count(url) < tries:
                headers = Message()
                if retry_after:
                    headers["Retry-After"] = str(retry_after)
                raise HTTPError(url, 503, "Service Unavailable", headers, io.BytesIO(b"busy"))
            return io.BytesIO(site(url))

        def sleep(seconds):
            clock[0] += seconds
        with patch("scripts.ingestion.common.urlopen", answer), patch("scripts.ingestion.common.time.sleep", sleep), \
                patch("scripts.ingestion.common.time.monotonic", lambda: clock[0]), patch.multiple(clew, REQUEST_INTERVAL=1, **limits), \
                patch.dict("scripts.ingestion.common._closed", clear=True):
            try:
                self.night(None)
            except RuntimeError as error:
                return len(sent), clock[0] - 1000, error
        return len(sent), clock[0] - 1000, None

    def test_a_try_again_counts_as_a_request(self):
        sent, _, stopped = self.busy_night(tries=3, MAX_REQUESTS=8)
        self.assertEqual(sent, 8)
        self.assertIn("8 requests", str(stopped))
        self.assertIn("503", str(stopped))  # what the site last said is kept
        self.assertEqual(self.checkpoint(), (TONIGHT - timedelta(days=9)).isoformat())

    def test_a_wait_that_would_pass_the_longest_run_is_not_begun(self):
        sent, waited, stopped = self.busy_night(tries=2, retry_after=60, MAX_SECONDS=150)
        self.assertEqual((sent, waited), (5, 120))  # two addresses waited for, the third refused and left
        self.assertIn("150 seconds", str(stopped))

    def test_a_site_that_answers_at_the_second_try_is_read_within_the_limits(self):
        sent, _, stopped = self.busy_night(tries=2)
        self.assertIsNone(stopped)
        self.assertLess(sent, clew.MAX_REQUESTS)

    def test_a_changed_text_is_still_a_revision(self):
        old = days_to(TONIGHT, 2)
        self.archived(old)
        site = Site(old)
        site.articles = [(day, address, title, text + " Updated.") for day, address, title, text in site.articles]
        self.assertEqual(self.night(site).added, 4)

    def test_a_local_collection_still_goes_back_to_the_coverage_start(self):
        with redirect_stdout(io.StringIO()):
            run = cli.refresh("clew", None, TONIGHT, self.paths.archive, read=Site(days_to(TONIGHT, 100)))
        self.assertEqual(run.added, 200)

    def test_the_whole_night_adds_no_passage_twice_and_lists_nothing_old(self):
        for fake in Collectors(sources=("eia_news",)).patches():
            self.enterContext(fake)
        old = days_to(TONIGHT - timedelta(days=33), 40)
        self.archived(old)

        def whole_night(day, sources):
            steps = daily.Steps(self.paths, today=day, embedder=FixedVectors(), summary_client=summary_client(SUMMARY_USAGE),
                                spend_cap=1.0, sources=sources, sanity_searches=[])
            with redirect_stdout(io.StringIO()):
                record = daily.run(steps)
            self.assertEqual(record["status"], "succeeded", record["steps"])
            with closing(sqlite3.connect(bundle.served(self.paths.bundle_root).corpus)) as db:
                texts = [text for text, in db.execute("SELECT text FROM passages")]
            self.assertEqual(len(texts), len(set(texts)))
            return record, len(texts)
        _, before = whole_night(TONIGHT - timedelta(days=1), ("eia_news",))
        self.enterContext(patch.object(cli, "fetch", Site(days_to(TONIGHT, 33) + old)))
        record, after = whole_night(TONIGHT, ("eia_news", "clew"))
        self.assertEqual((record["added"]["clew"]["documents"], after - before), (66, 66))
        # A catch-up is a month of reports, and only the last week's are shown as new.
        listed = json.loads((self.paths.bundle_root / "current" / "forecasts" / "documents.json").read_text())
        dates = [each["published_on"] for group in listed["publishers"] for each in group["documents"]]
        self.assertEqual((len(dates), min(dates)), (16, (TONIGHT - timedelta(days=7)).isoformat()))


if __name__ == "__main__":
    unittest.main()
