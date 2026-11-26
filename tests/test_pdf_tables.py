from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem, TableCell, TableData

from scripts.ingestion import pdf, pdf_tables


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

    def test_runs_split_on_gaps_ocr_changes_and_size(self):
        runs = list(pdf_tables.page_runs([1, 2, 3, 5, 6, 7, 8], {6, 7}, size=2))
        self.assertEqual(runs, [[1, 2], [3], [5], [6, 7], [8]])

    def test_tables_are_numbered_within_their_page(self):
        pages = pdf.table_pages(document(3, 3, 4))
        self.assertEqual([r["table"] for r in pages[3]["rows"]], [1, 2])
        self.assertEqual([r["table"] for r in pages[4]["rows"]], [1])

    def test_one_conversion_covers_a_run_and_cached_pages_are_skipped(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf.write_json(pdf_tables.cache_path(root, self.digest, 2), {"rows": [], "notes": ["earlier"]})
            with patch.object(pdf, "parse_pdf", return_value=document(1, 3, 4)) as convert:
                self.assertEqual(pdf_tables.extract_tables(b"%PDF", self.digest, root, 4), (3, 0))
            self.assertEqual([c.kwargs["pages"] for c in convert.call_args_list], [(1, 1), (3, 4)])
            self.assertEqual(pdf_tables.lookup(root, self.digest, 2)["notes"], ["earlier"])
            self.assertIn("Row on page 4", pdf_tables.lookup(root, self.digest, 4)["rows"][0]["text"])
            with patch.object(pdf, "parse_pdf", side_effect=AssertionError("all pages cached")):
                self.assertEqual(pdf_tables.extract_tables(b"%PDF", self.digest, root, 4), (0, 0))

    def test_a_failed_page_is_retried_alone_and_left_uncached(self):
        def convert(stream, *, pages, ocr):
            if pages[0] <= 2 <= pages[1]:
                raise RuntimeError("unreadable page")
            return document(*range(pages[0], pages[1] + 1))

        with TemporaryDirectory() as tmp, self.assertLogs(pdf_tables.logger, "WARNING"):
            root = Path(tmp)
            with patch.object(pdf, "parse_pdf", side_effect=convert) as parse:
                self.assertEqual(pdf_tables.extract_tables(b"%PDF", self.digest, root, 3, ocr_pages=[3]), (2, 1))
            self.assertEqual([c.kwargs["pages"] for c in parse.call_args_list], [(1, 2), (1, 1), (2, 2), (3, 3)])
            self.assertTrue(parse.call_args_list[-1].kwargs["ocr"])
            self.assertIsNone(pdf_tables.cached(root, self.digest, 2))
            self.assertEqual(pdf_tables.lookup(root, self.digest, 2), {"rows": [], "notes": [pdf_tables.NOT_EXTRACTED]})
