from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts.ingestion.cli import refresh
from scripts.ingestion import pdf
from scripts.ingestion.collectors import eia_news, eia_steo, fed, ons
from scripts.ingestion.collectors.ons import read_bulletin
from scripts.ingestion.common import Collection
from scripts.ingestion.evidence import unprepared_files
from scripts.ingestion.storage import asset_path, prepare_database, store_article, store_asset


class CollectorTest(unittest.TestCase):
    def test_a_late_steo_workbook_is_picked_up_after_the_release_checkpoint(self):
        from tests.test_forecast_files import edition

        row = b"<table><tr><td>January 2026</td><td>01/13/2026</td><td><a href='jan26.pdf'>Report</a>"
        files = {"outlook.php": row + b"</td></tr></table>", "jan26.pdf": b"%PDF-example"}
        pages = [{"text": "The natural gas price forecast rose.", "method": "native"}]
        with tempfile.TemporaryDirectory() as tmp, \
                patch("scripts.ingestion.cli.fetch", lambda url: files[url.split("/")[-1]]), \
                patch.object(pdf, "parse_download", return_value=(pages, Path(tmp) / "report.json")):
            db = Path(tmp) / "archive.sqlite3"
            refresh("eia_steo", None, date(2026, 1, 14), db, server=True)
            del files["jan26.pdf"]  # the saved report need not be downloaded again
            files["outlook.php"] = row + b"<a href='jan26_base.xlsx'>Data</a></td></tr></table>"
            files["jan26_base.xlsx"] = edition("2026-01", "2025-12", [1., 2., 3.])
            day = date(2026, 1, 16)
            self.assertEqual(refresh("eia_steo", day, day, db, server=True).processed, 0)
            self.assertEqual(refresh("eia_steo", None, day, db, server=True).processed, 1)
            del files["jan26_base.xlsx"]
            self.assertEqual(refresh("eia_steo", None, day, db, server=True).processed, 0)

    def test_resume_after_failure_revisits_last_completed_day(self):
        starts = []

        def collect(run):
            starts.append(run.since)
            if len(starts) == 2:
                raise OSError("interrupted download")

        with tempfile.TemporaryDirectory() as tmp, patch.object(fed, "collect", collect):
            db = Path(tmp) / "records.sqlite3"
            refresh("fed", None, date(2025, 1, 3), db)
            with self.assertRaises(OSError):
                refresh("fed", None, date(2025, 1, 7), db)
            refresh("fed", date(2025, 1, 20), date(2025, 1, 22), db)
            refresh("fed", None, date(2025, 1, 7), db)
            self.assertEqual(starts, [date(2025, 1, 1), date(2025, 1, 3), date(2025, 1, 20), date(2025, 1, 3)])

    def test_eia_news_waits_quietly_for_the_first_article_of_a_new_year(self):
        def listing(*items):
            return ("<ul>" + "".join(f"<li><span class='date'>{day}</span><h2><a href='detail.php?id={n}'>Title</a></h2></li>"
                                     for day, n in items) + "</ul>").encode()

        site = {"my=2026": listing(("December 31, 2026", 1)), "my=2027": listing(),
                "id=2": b"""<div class="tie-article"><span class="date">January 5, 2027</span><h1>Title</h1>
                            <p>Henry Hub prices rose.</p></div>"""}

        def night(day, since=None):
            with patch("scripts.ingestion.cli.fetch", lambda url: site[url.split("?")[1]]):
                return refresh("eia_news", since, date(2027, 1, day), db, server=True).added

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "records.sqlite3"
            with closing(sqlite3.connect(db)) as archive:
                prepare_database(archive)
                with archive:
                    archive.execute("INSERT INTO source_refresh_state VALUES ('eia_news', '2026-12-31')")
            site["id=1"] = site["id=2"].replace(b"January 5, 2027", b"December 31, 2026")
            self.assertEqual([night(1), night(2), night(4, since=date(2027, 1, 2))], [1, 0, 0])
            site["my=2027"] = listing(("January 5, 2027", 2))
            self.assertEqual(night(5), 1)
            # An empty list is still an error once EIA is sure to have published, or when last year's is empty too.
            site["my=2027"] = listing()
            with self.assertRaisesRegex(ValueError, "No article entries in the 2027 archive"):
                night(11)
            site["my=2026"] = listing()
            with self.assertRaisesRegex(ValueError, "No article entries in the 2026 archive"):
                night(6)

    def test_fed_minutes_are_selected_by_publication_date(self):
        calendar = b"""<div class="fomc-meeting"><strong>Minutes</strong>
                       <a href="/monetarypolicy/fomcminutes20241218.htm">HTML</a>
                       (Released January 8, 2025)</div>"""
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            raw = b'<div id="article"><p>Minutes of the December meeting.</p></div>'
            run = Collection(db, Path("."), date(2025, 1, 8), date(2025, 1, 8),
                             lambda url: raw if "minutes2024" in url else calendar)
            fed.collect(run)
            fed.collect(run)
            self.assertEqual((run.processed, run.added), (2, 1))
            self.assertEqual(db.execute("SELECT published_on FROM document_metadata").fetchone()[0], "2025-01-08")

    def test_steo_ingests_a_report_without_a_selected_metric_or_workbook(self):
        listing = b"<table><tr><td>April 2025</td><td>04/10/2025</td><td><a href='report.pdf'>Report</a></td></tr></table>"
        day = date(2025, 4, 10)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path(tmp), day, day, lambda url: b"%PDF-text" if url.endswith(".pdf") else listing)
            with patch.object(pdf, "parse_download", side_effect=AssertionError("Collection must not parse PDFs")):
                eia_steo.collect(run)
            row = db.execute("""SELECT kind, metadata_json->>'$.edition', metadata_json->>'$.released_on'
                                FROM source_assets WHERE source_id='eia_steo' AND kind='report'""").fetchone()
            self.assertEqual(row, ("report", "2025-04", "2025-04-10"))

    def test_feed_collection_leaves_the_resume_checkpoint_unchanged(self):
        windows = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(eia_news, "recent", lambda run: windows.append(run.since)):
            db = Path(tmp) / "records.sqlite3"
            refresh("eia_news", None, date(2025, 1, 3), db, recent=True)
            with self.assertRaisesRegex(ValueError, "no current feed"):
                refresh("fed", None, date(2025, 1, 3), db, recent=True)
            with closing(sqlite3.connect(db)) as saved:
                self.assertIsNone(saved.execute("SELECT * FROM source_refresh_state").fetchone())
        self.assertEqual(windows, [date.min])

    def test_ons_collects_each_release_edition_through_the_shared_collection(self):
        listing = b"""<li><h2><a data-gtm-search-result-release-date="20250521"
                      href="/bulletins/consumerpriceinflation/april2025">April</a></h2></li>"""
        current = b"""<main><h1>Consumer price inflation, UK: April 2025</h1><p>CPI rose by 3.5%.</p>
                      <a href="/bulletins/consumerpriceinflation/april2025/previous/v1">Previous</a></main>"""
        original = b"<main><h1>Consumer price inflation, UK: April 2025</h1><p>CPI rose by 3.4%.</p></main>"

        def read(url):
            if url.endswith("/previousreleases"):
                return listing
            if "/timeseries/" in url:
                return json.dumps({"description": {"cdid": url.split("/")[-3].upper()}}).encode()
            return original if url.endswith("/previous/v1") else current

        day = date(2025, 5, 21)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path(tmp), day, day, read)
            ons.collect(run)
            ons.collect(run)
            self.assertEqual((run.processed, run.added), (4, 2))
            self.assertEqual(db.execute("SELECT document_id, published_on FROM document_metadata ORDER BY 1").fetchall(),
                             [("ons:april2025", "2025-05-21"), ("ons:april2025:previous/v1", "2025-05-21")])
            rows = db.execute("""SELECT metadata_json->>'$.series_id', local_path FROM source_assets
                                 WHERE source_id='ons' AND kind='index_series' ORDER BY 1""").fetchall()
            self.assertEqual([series for series, _ in rows], ["D7G7", "L55O"])
            for series, path in rows:
                self.assertEqual(json.loads(asset_path(path, Path(tmp)).read_bytes())["description"]["cdid"], series)

    def test_ons_accepts_a_bulletin_without_the_expected_title_or_rate_phrasing(self):
        raw = b"<main><h1>A newly titled release</h1><p>The measurement method changed.</p></main>"
        url = "https://example.org/releases/42"
        doc, _ = read_bulletin(raw, url, url, date(2025, 5, 1))
        self.assertEqual(doc["paragraphs"], ["The measurement method changed."])
        self.assertEqual(doc["published_on"], "2025-05-01")

    def test_pdf_text_is_cached_by_revision_and_ocr_is_page_specific(self):
        import pypdfium2 as pdfium
        from io import BytesIO

        def source(sizes):
            output = BytesIO()
            with pdfium.PdfDocument.new() as document:
                for size in sizes:
                    document.new_page(size, size).close()
                document.save(output)
            return output.getvalue()

        raw = source([100, 200])
        with tempfile.TemporaryDirectory() as tmp, patch.object(pdf, "_ocr_page", side_effect=["Page A", "Page B", "C"]) as ocr:
            pages, path = pdf.parse_download(raw, "source.pdf", Path(tmp))
            self.assertEqual(pages, [{"text": "Page A", "method": "ocr"}, {"text": "Page B", "method": "ocr"}])
            self.assertEqual(pdf.parse_download(raw, "other-name.pdf", Path(tmp)), (pages, path))
            self.assertEqual([call.args[1] for call in ocr.call_args_list], [1, 2])
            _, revised = pdf.parse_download(source([120]), "source.pdf", Path(tmp))
            self.assertNotEqual(revised, path)

    def test_asset_paths_survive_moving_an_archive(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            data = Path(tmp) / "data"
            original, _, _ = store_asset(db, data, "ons", "index_series", "https://example.org/series",
                                         b"{}", Path("research_sources/ons"), "D7G7.json", {})
            stored = db.execute("SELECT local_path FROM source_assets").fetchone()[0]
            self.assertEqual(Path(stored), original.relative_to(tmp))
            moved = data.rename(Path(tmp) / "mounted")
            for path in (stored, original):
                self.assertEqual(asset_path(path, moved).read_bytes(), b"{}")

    def test_asset_revision_keeps_both_files_and_retries_deduplicate(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            def save(raw):
                return store_asset(db, Path(tmp), "ofgem", "rate_workbook", "https://example.org/rates",
                                   raw, Path("ofgem"), "rates.xlsx", {"effective_from": "2025-04-01"})[0]
            original = save(b"edition one")
            revised = save(b"edition two")
            self.assertEqual(revised, save(b"edition two"))
            self.assertEqual(original.read_bytes(), b"edition one")
            self.assertEqual(revised.read_bytes(), b"edition two")
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets").fetchone()[0], 2)

    def test_a_field_the_collector_no_longer_derives_is_not_a_revision_when_the_page_markup_varies(self):
        bulletin = "https://www.ons.gov.uk/bulletins/consumerpriceinflation/october2026"
        new = {"source": "ons", "url": bulletin, "title": "CPI", "published_on": "2026-11-18",
               "paragraphs": ["CPI rose by 3.6%."], "tables": [], "visuals": [], "links": [],
               "metadata": {"document_id": "ons:october2026", "published_at": None}}
        legacy = dict(new, annual_rates={"CPI": {"percent": 3.6}})
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            self.assertTrue(store_article(db, legacy, b"<script>token-1</script>"))
            # The publisher's page carries a new script token on every request.
            self.assertFalse(store_article(db, new, b"<script>token-2</script>"))
            self.assertTrue(store_article(db, dict(new, paragraphs=["CPI rose by 3.7%."]), b"<script>token-3</script>"))
            self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 2)

    def test_repeated_asset_registration_keeps_the_original_record(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            args = (db, Path(tmp), "ofgem", "cap_table", "https://example.org/r.pdf",
                    b"same PDF", Path("ofgem"), "r.pdf")
            _, _, first = store_asset(*args, {"archive_label": "Price caps"})
            store_asset(*args, {"archive_label": "Renamed link"})
            rows = db.execute("SELECT metadata_json->>'$.archive_label', retrieved_at FROM source_assets").fetchall()
            self.assertEqual(rows, [("Price caps", first)])

    def test_each_run_prepares_downloaded_files_for_indexing(self):
        pending = []

        def collect(run):
            run.asset("fed", "projections", "https://example.org/sep.json", b'{"rate": 4.25}', Path("fed"), "sep.json",
                      title="Projections")
            pending.append(unprepared_files(run.db))

        with tempfile.TemporaryDirectory() as tmp, patch.object(fed, "collect", collect):
            db_path = Path(tmp) / "records.sqlite3"
            refresh("fed", date(2025, 1, 1), date(2025, 1, 2), db_path)
            with closing(sqlite3.connect(db_path)) as db:
                self.assertEqual(unprepared_files(db), 0)
                self.assertEqual(db.execute("""SELECT source_id, title, document_type FROM document_metadata""").fetchall(),
                                 [("fed", "Projections", "source_file")])
        self.assertEqual(pending, [1])

    def test_failed_preparation_still_records_the_collection_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "records.sqlite3"
            with patch.object(fed, "collect", lambda run: None), \
                    patch("scripts.ingestion.cli.prepare_files", side_effect=ValueError("unreadable file")):
                with self.assertRaisesRegex(ValueError, "unreadable"):
                    refresh("fed", date(2025, 1, 1), date(2025, 1, 2), db_path)
            with closing(sqlite3.connect(db_path)) as db:
                self.assertEqual(db.execute("SELECT * FROM source_refresh_state").fetchall(), [("fed", "2025-01-02")])
