from contextlib import closing
from datetime import date
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem, TableCell, TableData
from openpyxl import Workbook
import tiktoken

from scripts.index_articles import MODEL, passages
from scripts.ingestion.common import document
from scripts.ingestion.evidence import prepare_files
from scripts.ingestion.storage import prepare_database, store_article, store_asset
from scripts.research_agent import read_context


class SourceEvidenceTests(unittest.TestCase):
    def test_unfamiliar_pdf_table_is_retrievable_with_page_and_row_after_refresh(self):
        parsed = DoclingDocument(name="unfamiliar")
        prov = ProvenanceItem(page_no=8, bbox=BoundingBox(l=0, t=1, r=1, b=0), charspan=(0, 0))
        grid = [["Location", "Rainfall (mm)"], ["Station C", "17.25"]]
        cells = [TableCell(text=value, column_header=(r == 0), start_row_offset_idx=r, end_row_offset_idx=r + 1,
                           start_col_offset_idx=c, end_col_offset_idx=c + 1)
                 for r, row in enumerate(grid) for c, value in enumerate(row)]
        parsed.add_table(data=TableData(num_rows=2, num_cols=2, table_cells=cells), prov=prov)
        url = "https://publisher.example/release"
        raw = b"%PDF-test"
        with TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "test.db")) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            legacy = document("example", url, "Release", date(2025, 1, 1), "release")
            legacy["paragraphs"] = ["Original citation"]
            store_article(db, legacy, raw)
            store_asset(db, Path(tmp), "example", "report", url + ".pdf", raw, Path("."), "r.pdf",
                        {"publisher_url": url})
            with patch("scripts.ingestion.pdf.parse_pdf", return_value=parsed) as parser:
                self.assertEqual(prepare_files(db, Path(tmp)), 1)
                self.assertEqual(prepare_files(db, Path(tmp)), 0)
                self.assertEqual(parser.call_count, 1)
            records = list(passages(db, tiktoken.encoding_for_model(MODEL)))
            self.assertEqual(len(records), 1)
            self.assertIn("Rainfall (mm) / 17.25", records[0].text)
            self.assertIn("PDF p. 8", records[0].metadata["locator"])
            self.assertIn("row 2", read_context(Path(tmp) / "test.db", records[0].metadata)["text"])
            old = dict(records[0].metadata, section="body", paragraph_end=1)
            self.assertEqual(read_context(Path(tmp) / "test.db", old)["text"], "Original citation")
            self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 1)

    def test_workbook_json_and_html_rows_reach_the_index(self):
        book = Workbook()
        sheet = book.active
        sheet.title = "New measurements"
        sheet.append(["Instrument", "Reading"])
        sheet.append(["Alpha", 0])
        other = book.create_sheet("Appendix")
        other.append(["Previously unseen", "=1+2"])
        output = BytesIO()
        book.save(output)
        book.close()
        with TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "test.db")) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            for filename, data in [("source.xlsx", output.getvalue()),
                                   ("records.json", b'{"series":"A","data":[{"period":"March","value":null}]}')]:
                store_asset(db, Path(tmp), "example", "release", "https://example.org/" + filename,
                            data, Path("."), filename, {})
            self.assertEqual(prepare_files(db, Path(tmp)), 2)
            self.assertEqual(prepare_files(db, Path(tmp)), 0)
            doc = document("example", "https://example.org/table", "Report", date(2025, 2, 1), "report")
            doc["tables"] = [{"rows": [[{"text":"Station","element":"th"},{"text":"Height","element":"th"}],
                                       [{"text":"North","element":"td"},{"text":"12 m","element":"td"}]]}]
            store_article(db, doc, b"html")
            records = list(passages(db, tiktoken.encoding_for_model(MODEL)))
            for target in ["B=0", "Appendix!A1:B1", "=1+2", "series=\"A\"", "value=null", "Height / 12 m"]:
                with self.subTest(target=target):
                    record = next(r for r in records if target in r.text)
                    self.assertIn(target, read_context(Path(tmp) / "test.db", record.metadata)["text"])
            ids = [r.id for r in records]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertNotIn("published_on", next(r.metadata for r in records if "B=0" in r.text))
