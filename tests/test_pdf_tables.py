from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch

from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem, TableCell, TableData

from scripts.ingestion import pdf, pdf_tables
from scripts.ingestion.storage import prepare_database


def document(*pages):
    """A parsed document with one single-row table on each given page."""
    parsed = DoclingDocument(name="report")
    for page in pages:
        grid = [["Item", "Value"], [f"Row on page {page}", str(page)]]
        cells = [TableCell(text=value, column_header=(r == 0), start_row_offset_idx=r, end_row_offset_idx=r + 1,
                           start_col_offset_idx=c, end_col_offset_idx=c + 1)
                 for r, row in enumerate(grid) for c, value in enumerate(row)]
        prov = ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=1, r=1, b=0), charspan=(0, 0))
        parsed.add_table(data=TableData(num_rows=2, num_cols=2, table_cells=cells), prov=prov)
    return parsed


class PdfTableTests(unittest.TestCase):
    digest = "a" * 64

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)

    def rows(self, page):
        return dict(pdf_tables.saved_rows(self.db, self.digest)).get(page)

    def test_runs_split_on_gaps_ocr_changes_and_size(self):
        runs = list(pdf_tables.page_runs([1, 2, 3, 5, 6, 7, 8], {6, 7}, size=2))
        self.assertEqual(runs, [[1, 2], [3], [5], [6, 7], [8]])

    def test_tables_are_numbered_within_their_page(self):
        pages = pdf.table_pages(document(3, 3, 4))
        self.assertEqual([r["table"] for r in pages[3]["rows"]], [1, 2])
        self.assertEqual([r["table"] for r in pages[4]["rows"]], [1])

    def test_one_conversion_covers_a_run_and_saved_pages_are_skipped(self):
        earlier = {"rows": [{"table": 1, "row": 2, "text": "Earlier | 2024 / 1"}], "notes": []}
        pdf_tables.save_pages(self.db, self.digest, {2: earlier})
        with patch.object(pdf, "parse_pdf", return_value=document(1, 3, 4)) as convert:
            self.assertEqual(pdf_tables.extract_tables(b"%PDF", self.digest, self.db, 4), (3, 0))
        self.assertEqual([c.kwargs["pages"] for c in convert.call_args_list], [(1, 1), (3, 4)])
        self.assertEqual(self.rows(2), earlier["rows"])
        self.assertIn("Row on page 4", self.rows(4)[0]["text"])
        with patch.object(pdf, "parse_pdf", side_effect=AssertionError("all pages saved")):
            self.assertEqual(pdf_tables.extract_tables(b"%PDF", self.digest, self.db, 4), (0, 0))
        # Rows from another extractor version are extracted again rather than reused.
        with patch.object(pdf_tables, "EXTRACTOR", "older"):
            self.assertEqual(pdf_tables.extracted_pages(self.db, self.digest), set())

    def test_a_failed_page_is_retried_alone_and_left_unsaved(self):
        def convert(stream, *, pages, ocr):
            if pages[0] <= 2 <= pages[1]:
                raise RuntimeError("unreadable page")
            return document(*range(pages[0], pages[1] + 1))

        with self.assertLogs(pdf_tables.logger, "WARNING"), patch.object(pdf, "parse_pdf", side_effect=convert) as parse:
            self.assertEqual(pdf_tables.extract_tables(b"%PDF", self.digest, self.db, 3, ocr_pages=[3]), (2, 1))
        self.assertEqual([c.kwargs["pages"] for c in parse.call_args_list], [(1, 2), (1, 1), (2, 2), (3, 3)])
        self.assertTrue(parse.call_args_list[-1].kwargs["ocr"])
        self.assertEqual(pdf_tables.extracted_pages(self.db, self.digest), {1, 3})
        self.assertIsNone(self.rows(2))
