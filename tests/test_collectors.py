from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from docling_core.types.doc import DocItemLabel, DoclingDocument

from scripts.ingest import refresh
from scripts.ingestion import bls, fed, pdf, steo
from scripts.ingest_ons_cpi import read_bulletin
from scripts.ingestion.common import Collection
from scripts.ingestion.storage import prepare_database, store_asset


class CollectorTest(unittest.TestCase):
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

    def test_bls_downloads_release_with_no_expected_pdf_structure(self):
        day = date(2025, 5, 13)
        archive = b'<a href="/news.release/archives/cpi_05132025.htm">New release title</a>'
        raw = b"%PDF-release"
        source = {"publisher": "BLS", "series_ids": [], "access": [{"role": "Backfill", "url": "https://example.org/"}]}
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            run = Collection(db, Path(tmp), day, day, lambda url: raw if url.endswith(".pdf") else archive)
            with patch.object(bls, "source_entry", return_value=source), patch.object(pdf, "parse_download",
                    return_value=(DoclingDocument(name="report"), Path(tmp) / "doc.json")):
                bls.collect(run)
            row = db.execute("SELECT metadata_json->>'$.title', local_path FROM source_assets").fetchone()
            self.assertEqual(row[0], "New release title")
            self.assertEqual(Path(row[1]).read_bytes(), raw)

    def test_steo_ingests_a_report_without_a_selected_metric_or_workbook(self):
        listing = b"<table><tr><td>April 2025</td><td>04/10/2025</td><td><a href='report.pdf'>Report</a></td></tr></table>"
        day = date(2025, 4, 10)
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            run = Collection(db, Path(tmp), day, day, lambda url: b"%PDF-text" if url.endswith(".pdf") else listing)
            with patch.object(pdf, "parse_download", return_value=(DoclingDocument(name="release"), Path(tmp) / "parsed.json")):
                steo.collect(run)
            self.assertEqual(db.execute("SELECT edition,kind FROM steo_assets").fetchone(), ("2025-04", "report"))

    def test_ons_accepts_a_bulletin_without_the_expected_title_or_rate_phrasing(self):
        raw = b"<main><h1>A newly titled release</h1><p>The measurement method changed.</p></main>"
        url = "https://example.org/releases/42"
        doc, _ = read_bulletin(raw, url, url, date(2025, 5, 1))
        self.assertEqual(doc["paragraphs"], ["The measurement method changed."])
        self.assertEqual(doc["published_on"], "2025-05-01")

    def test_parsed_pdf_reuses_identical_bytes_and_keeps_revisions(self):
        doc = DoclingDocument(name="report")
        url = "https://example.org/report.pdf"
        with tempfile.TemporaryDirectory() as tmp, patch.object(pdf, "parse_pdf", return_value=doc) as parse:
            _, first = pdf.parse_download(b"first", url, Path(tmp))
            cached, same = pdf.parse_download(b"first", url, Path(tmp))
            _, second = pdf.parse_download(b"second", url, Path(tmp))
            self.assertEqual((same, cached.name, parse.call_count), (first, "report", 2))
            self.assertNotEqual(first, second)
            self.assertTrue(first.is_file() and second.is_file())

    def test_image_only_pdf_retries_with_ocr_before_caching(self):
        scan = DoclingDocument(name="scan")
        scan.add_picture()
        recognized = DoclingDocument(name="scan")
        recognized.add_text(label=DocItemLabel.TEXT, text="Energy report")
        with tempfile.TemporaryDirectory() as tmp, patch.object(pdf, "parse_pdf", side_effect=[scan, recognized]) as parse:
            _, path = pdf.parse_download(b"scanned", "https://example.org/scan.pdf", Path(tmp))
            self.assertTrue(parse.call_args.kwargs["ocr"])
            self.assertEqual(DoclingDocument.load_from_json(path).texts[0].text, "Energy report")

    def test_asset_revision_keeps_both_files_and_retries_deduplicate(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            def save(raw):
                return store_asset(db, Path(tmp), "ofgem", "rate_workbook", "https://example.org/rates",
                                   raw, Path("ofgem"), "rates.xlsx", {"effective_from": "2025-04-01"})[0]
            original = save(b"edition one")
            revised = save(b"edition two")
            self.assertEqual(revised, save(b"edition two"))
            self.assertEqual(original.read_bytes(), b"edition one")
            self.assertEqual(revised.read_bytes(), b"edition two")
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets").fetchone()[0], 2)

    def test_existing_pdf_asset_gains_a_parsed_file_on_refresh(self):
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            args = (db, Path(tmp), "ofgem", "cap_table", "https://example.org/r.pdf",
                    b"same PDF", Path("ofgem"), "r.pdf")
            store_asset(*args, {"archive_label": "Price caps"})
            store_asset(*args, {"parsed_file": "r.pdf.json"})
            rows = db.execute("""SELECT metadata_json->>'$.archive_label', metadata_json->>'$.parsed_file'
                                 FROM source_assets""").fetchall()
            self.assertEqual(rows, [("Price caps", "r.pdf.json")])
