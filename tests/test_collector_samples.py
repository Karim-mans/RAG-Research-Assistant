"""Each daily collector parses pages saved from the live publisher on 2026-12-14 (tests/fixtures/collectors/)."""

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.ingestion.collectors import bls, commons_library, eia_news, fed, ons
from scripts.ingestion.common import Collection
from scripts.ingestion.storage import asset_path, prepare_database


SAMPLES = Path(__file__).parent / "fixtures" / "collectors"
BLS_API = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_PAGES = {f"{BLS_API}{code}?startyear=2025&endyear=2026": f"{code}.json"
             for code in ("CUUR0000SA0", "CUUR0000SA0E", "CUUR0000SA0L1E")}


def saved_pages(source, pages):
    """A reader that serves saved files by URL and refuses anything else, so no test reaches the network."""
    def read(url):
        if url not in pages:
            raise AssertionError(f"No saved sample page for {url}")
        return (SAMPLES / source / pages[url]).read_bytes()
    return read


class CollectorSampleTest(unittest.TestCase):
    def test_fed_december_meeting_is_saved_once_although_email_links_change_per_request(self):
        calendar = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        statement = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20261209a.htm"
        projections = "https://www.federalreserve.gov/monetarypolicy/fomcprojtabl20261209.htm"
        pages = {calendar: "fomccalendars.htm", statement: "monetary20261209a.htm",
                 projections: "fomcprojtabl20261209.htm"}
        day = date(2026, 12, 9)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path(tmp), day, day, saved_pages("fed", pages))
            fed.collect(run)
            # The site obfuscates email links with a key that changes on every request.
            pages[statement] = "monetary20261209a.second.htm"
            fed.collect(run)
            self.assertEqual((run.processed, run.added), (4, 2))
            saved = dict(db.execute("""SELECT document_json->>'$.metadata.document_type',
                                              document_json->>'$.meeting_ended_on' FROM snapshots""").fetchall())
            self.assertEqual(saved, {"policy_statement": "2026-12-09", "economic_projections": "2026-12-09"})
            text = " ".join(db.execute("SELECT document_json->>'$.paragraphs' FROM snapshots "
                                       "WHERE document_json->>'$.metadata.document_type'='policy_statement'").fetchone())
            self.assertIn("Federal Open Market Committee", text)

    def test_fed_pages_already_in_the_archive_are_not_saved_again_when_read_the_same_way(self):
        # Two pages as the archive holds them (fixtures/collectors/fed/archived/): the saved document and the page it
        # was read from, saved on 2026-11-19 by an earlier version of the collector. A backfill that meets them again
        # must find nothing new; the statement's saved copy still has its obfuscated email link.
        archived = SAMPLES / "fed" / "archived"
        calendar = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        pages, links = {}, ""
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            for name in ("monetary20260128a", "fomcprojtabl20260318"):
                saved = json.loads((archived / f"{name}.json").read_text())
                url = saved["document"]["url"]
                pages[url] = f"archived/{name}.htm"
                links += f'<a href="{url}">{name}</a>'
                db.execute("INSERT INTO snapshots (url, retrieved_at, content_hash, document_json, raw_html) "
                           "VALUES (?, '2026-11-19T19:55:02+00:00', ?, ?, ?)",
                           (url, saved["content_hash"], json.dumps(saved["document"], ensure_ascii=False),
                            (archived / f"{name}.htm").read_bytes()))
            db.commit()
            page = Path(tmp) / "calendar.htm"
            page.write_text(f'<html><body><div class="fomc-meeting">{links}</div></body></html>')
            pages[calendar] = str(page)
            before = db.execute("SELECT id, content_hash, document_json FROM snapshots ORDER BY id").fetchall()
            run = Collection(db, Path(tmp), date(2026, 1, 1), date(2026, 3, 31), saved_pages("fed", pages))
            fed.collect(run)
            self.assertEqual((run.processed, run.added), (2, 0))
            self.assertEqual(db.execute("SELECT id, content_hash, document_json FROM snapshots ORDER BY id").fetchall(),
                             before)

    def test_eia_news_archive_entry_is_read_as_a_dated_article(self):
        archive = "https://www.eia.gov/todayinenergy/archive.php?my=2026"
        article = "https://www.eia.gov/todayinenergy/detail.php?id=68584"
        pages = {archive: "archive-2026.htm", article: "detail-68584.htm"}
        day = date(2026, 12, 7)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path(tmp), day, day, saved_pages("eia_news", pages))
            eia_news.collect(run)
            self.assertEqual((run.processed, run.added), (1, 1))
            doc_id, title, published, paragraphs = db.execute(
                """SELECT document_json->>'$.metadata.document_id', document_json->>'$.title',
                          document_json->>'$.published_on', json_array_length(document_json, '$.paragraphs')
                   FROM snapshots""").fetchone()
            self.assertEqual((doc_id, published), ("eia_news:68584", "2026-12-07"))
            self.assertTrue(title.startswith("Pacific Northwest refineries"))
            self.assertGreater(paragraphs, 3)

    def test_eia_news_feed_items_take_their_article_id_from_the_archive(self):
        feed, archive = "https://www.eia.gov/rss/todayinenergy.xml", "https://www.eia.gov/todayinenergy/archive.php"
        read = saved_pages("eia_news", {feed: "todayinenergy.xml", f"{archive}?my=2026": "archive-2026.htm"})
        items = {stamp.date().isoformat(): url for stamp, _, url in eia_news.feed_articles(read, feed, archive)}
        self.assertEqual(len(items), 18)
        # The saved feed links the 25 November item to the 24 November article, and gives the 19 November item no ID.
        self.assertEqual(items["2026-11-25"], f"{eia_news.ARTICLE}?id=68524")
        self.assertEqual(items["2026-11-24"], f"{eia_news.ARTICLE}?id=68504")
        self.assertTrue(items["2026-11-19"].removeprefix(f"{eia_news.ARTICLE}?id=").isdigit())

    def test_bls_series_are_read_from_the_data_api_alone(self):
        day = date(2026, 12, 10)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            # The reader refuses every address but the API's, so no release page is asked for.
            run = Collection(db, Path(tmp), day, day, saved_pages("bls", BLS_PAGES))
            bls.collect(run)
            self.assertEqual(run.files, 3)
            rows = db.execute("""SELECT metadata_json->>'$.series_id', local_path FROM source_assets
                                 WHERE source_id='bls' ORDER BY 1""").fetchall()
            self.assertEqual([code for code, _ in rows], ["CUUR0000SA0", "CUUR0000SA0E", "CUUR0000SA0L1E"])
            latest = json.loads(asset_path(rows[0][1], Path(tmp)).read_bytes())["Results"]["series"][0]["data"][0]
            self.assertEqual((latest["year"], latest["periodName"], latest["value"]), ("2026", "November", "336.040"))

    def test_bls_figures_are_saved_again_only_when_one_changes(self):
        day = date(2026, 12, 10)
        saved = saved_pages("bls", BLS_PAGES)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)

            def collect_with(old, new):
                run = Collection(db, Path(tmp), day, day, lambda url: saved(url).replace(old, new))
                bls.collect(run)
                return run
            self.assertEqual(collect_with(b"", b"").files, 3)
            # The API reports how long each request took, so two replies with the same figures differ.
            again = collect_with(b'"responseTime":', b'"responseTime":9')
            self.assertEqual((again.files, again.processed), (0, 69))  # 3 series of 23 months
            self.assertEqual(collect_with(b"336.040", b"336.041").files, 1)

    def test_bls_month_without_a_figure_is_read_as_missing(self):
        raw = (SAMPLES / "bls" / "CUUR0000SA0.json").read_bytes()
        values = bls.monthly_values(bls.parse(raw, "CUUR0000SA0"))
        self.assertEqual((values["2025-09"], values["2025-10"], values["2025-11"]), (324.8, None, 324.122))
        for broken in (b'"value":"n/a"', b'"value":"nan"', b'"value":""'):
            with self.subTest(broken), self.assertRaisesRegex(ValueError, "CUUR0000SA0.*2026-11"):
                bls.monthly_values(bls.parse(raw.replace(b'"value":"336.040"', broken), "CUUR0000SA0"))

    def test_bls_window_resumes_from_the_coverage_start_so_the_yearly_rate_can_be_worked_out(self):
        asked = []

        def read(url):
            asked.append(url)
            return (SAMPLES / "bls" / f"{url.split('/')[-1].split('?')[0]}.json").read_bytes()
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            day = date(2026, 12, 10)
            bls.collect(Collection(db, Path(tmp), day, day, read, reconcile_since=date(2025, 1, 1)))
        self.assertEqual(asked[0], f"{BLS_API}CUUR0000SA0?startyear=2024&endyear=2026")

    def test_bls_refusal_is_reported_in_its_own_words(self):
        refusal = json.dumps({"status": "REQUEST_NOT_PROCESSED", "Results": {},
                              "message": ["the daily threshold for total number of requests has been reached"]})
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            day = date(2026, 12, 10)
            with self.assertRaisesRegex(ValueError, "daily threshold"):
                bls.collect(Collection(db, Path(tmp), day, day, lambda url: refusal.encode()))
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets").fetchone(), (0,))

    def test_ons_listing_leads_to_the_october_bulletin_and_both_series(self):
        base = "https://www.ons.gov.uk/economy/inflationandpriceindices"
        pages = {f"{base}/bulletins/consumerpriceinflation/previousreleases": "previousreleases.htm",
                 f"{base}/bulletins/consumerpriceinflation/october2026": "october2026.htm",
                 f"{base}/timeseries/d7g7/mm23/data": "d7g7.json",
                 f"{base}/timeseries/l55o/mm23/data": "l55o.json"}
        day = date(2026, 11, 18)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path(tmp), day, day, saved_pages("ons", pages))
            ons.collect(run)
            self.assertEqual((run.processed, run.added, run.files), (1, 1, 2))
            doc_id, title, published, tables = db.execute(
                """SELECT document_json->>'$.metadata.document_id', document_json->>'$.title',
                          document_json->>'$.published_on', json_array_length(document_json, '$.tables')
                   FROM snapshots""").fetchone()
            self.assertEqual((doc_id, published), ("ons:october2026", "2026-11-18"))
            self.assertIn("October 2026", title)
            self.assertGreater(tables, 0)

    def test_commons_library_saves_the_rate_and_inflation_briefings_from_the_topic_feed(self):
        feed = "https://commonslibrary.parliament.uk/topic/economy-business/economy-economy/economic-policy/feed/"
        pages = {feed: "economic-policy-feed.xml", f"{feed}?paged=2": "economic-policy-feed-2.xml"}
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path(tmp), date(2026, 11, 1), date(2026, 12, 14),
                             saved_pages("commons_library", pages))
            commons_library.collect(run)
            # Page 1 reaches 20 November, so page 2 is read; it ends in July, so page 3 is not. Budget, debt and
            # sanctions briefings in the same topic are out of scope.
            self.assertEqual((run.processed, run.added), (3, 3))
            saved = {row[0]: row[1:] for row in db.execute(
                """SELECT document_json->>'$.metadata.document_id', document_json->>'$.published_on',
                          document_json->>'$.title' FROM snapshots""")}
            self.assertEqual(saved, {
                "commons_library:sn02802": ("2026-12-10", "Interest rates and monetary policy: Economic indicators"),
                "commons_library:sn02794": ("2026-12-03", "Inflation international comparisons: Economic indicators"),
                "commons_library:sn02792": ("2026-11-20", "Inflation in the UK: Economic indicators"),
            })
            text = " ".join(db.execute("SELECT document_json->>'$.paragraphs' FROM snapshots "
                                       "WHERE document_json->>'$.metadata.document_id'='commons_library:sn02802'")
                            .fetchone())
            self.assertIn("raised interest rates by 0.25 of a percentage point", text)
            licence = db.execute("SELECT DISTINCT document_json->>'$.metadata.license_url' FROM snapshots").fetchall()
            self.assertEqual(licence, [("https://www.parliament.uk/site-information/copyright-parliament/"
                                        "open-parliament-licence/",)])
            # Collecting the same feed again saves nothing new.
            commons_library.collect(run)
            self.assertEqual(run.added, 3)


if __name__ == "__main__":
    unittest.main()
