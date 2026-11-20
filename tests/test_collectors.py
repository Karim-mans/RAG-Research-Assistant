from contextlib import closing
from datetime import date
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, TableCell, TableData

from scripts.ingest import refresh
from scripts.ingestion import bls, fed, pdf, steo
from scripts.ingestion.common import Collection, document
from scripts.ingestion.storage import prepare_database, store_asset


def report_table(title, headers, rows):
    doc = DoclingDocument(name="report")
    prov = ProvenanceItem(page_no=7, bbox=BoundingBox(l=0, t=1, r=1, b=0), charspan=(0, 0))
    doc.add_text(label=DocItemLabel.SECTION_HEADER, text=title, prov=prov)
    cells = [TableCell(text=text, column_header=(r == 0), start_row_offset_idx=r,
                       end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1)
             for r, row in enumerate([headers, *rows]) for c, text in enumerate(row)]
    doc.add_table(data=TableData(num_rows=len(rows) + 1, num_cols=len(headers), table_cells=cells), prov=prov)
    return doc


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

    def test_bls_preserves_unavailable_monthly_and_annual_comparisons(self):
        month = "Seasonally adjusted percent change.Mar. 2025- Apr. 2025"
        year = "Unadjusted percent change.Apr. 2024- Apr. 2025"
        rows = [["0.4", "All items...", "–"], ["–", "Energy...", "4.2"],
                ["0.0", "All items less food and energy...", "3.2"]]
        title = "Table 1. Consumer Price Index for All Urban Consumers"
        report = report_table(title, [month, "Expenditure category", year], rows)
        rates = {r["measure"]: r for r in bls.published_rates(report, date(2025, 4, 1))}
        self.assertIsNone(rates["All items"]["year_change_nsa_percent"])
        self.assertIsNone(rates["Energy"]["month_change_sa_percent"])
        self.assertEqual(rates["Energy"]["year_change_nsa_percent"], 4.2)
        self.assertEqual(rates["All items less food and energy"]["month_change_sa_percent"], 0.0)
        for headers in ([month, "Category", month], ["Unknown", "Category", year]):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                bls.published_rates(report_table(title, headers, rows), date(2025, 4, 1))

    def test_steo_uses_year_headings_even_when_quarter_columns_follow_them(self):
        brent, gas = [label for _, label in steo.SERIES.values()]
        doc = report_table("Table 2. Energy Prices", ["Year.2025", "Label", "2025.Q4"],
                           [["67.87", brent, "60.00"], ["4.27", gas, "4.42"]])
        prices = list(steo.annual_prices(doc))
        self.assertEqual([(p[0], p[3], p[4]) for p in prices],
                         [("BREPUUS", "2025", 67.87), ("NGHHUUS", "2025", 4.27)])
        self.assertTrue(all("PDF p.7" in p[-1] for p in prices))

    def test_steo_handles_merged_quarterly_year_labels(self):
        brent, gas = [label for _, label in steo.SERIES.values()]
        headers = ["Series", "2025 2026.Q1", "2027.Q1", "Year.2025", "Year.2026", "Year.2027"]
        rows = [[brent, "75", "84", "69", "95", "79"], [gas, "4", "5", "3", "4", "5"]]
        title = "Table 2. Energy Prices"
        prices = list(steo.annual_prices(report_table(title, headers, rows)))
        self.assertEqual([(p[3], p[4]) for p in prices[:3]], [("2025", 69), ("2026", 95), ("2027", 79)])
        with self.assertRaisesRegex(ValueError, "Missing annual price columns"):
            list(steo.annual_prices(report_table(title, headers[:-1], [row[:-1] for row in rows])))

    def test_bls_refresh_links_the_shared_extraction_to_a_legacy_snapshot(self):
        day = date(2025, 5, 13)
        legacy = document("bls", "https://example.org/cpi.htm", "CPI", day, "cpi_release")
        rate = {"measure": "Energy", "month_change_sa_percent": 0.7, "year_change_nsa_percent": -3.7}
        legacy.update(reference_month="2025-04", paragraphs=["Original passage"], cpi_rates=[dict(rate, source_table="Table A")])
        updated = dict(legacy, paragraphs=["New layout"], cpi_rates=[dict(rate, source_table="Table 1")],
                       metadata=dict(legacy["metadata"], parsed_file="report.json"))
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = Collection(db, Path("."), day, day)
            run.save(legacy, b"published PDF")
            identity = db.execute("SELECT id, content_hash FROM snapshots").fetchone()
            bls.save_release(run, updated, b"published PDF")
            self.assertEqual(db.execute("SELECT id, content_hash FROM snapshots").fetchall(), [identity])
            self.assertEqual(db.execute("SELECT document_json->>'$.metadata.parsed_file' FROM snapshots").fetchone(),
                             ("report.json",))
            self.assertEqual((run.processed, run.added), (2, 1))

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
