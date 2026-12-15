from contextlib import closing
from datetime import date
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem, TableCell, TableData
from openpyxl import Workbook
import tiktoken

from scripts.indexing.embeddings import MODEL
from scripts.indexing.export import passages
from scripts.ingestion.common import document
from scripts.ingestion.evidence import prepare_files
from scripts.ingestion.storage import prepare_database, store_article, store_asset
from scripts.rag_assistant.research_agent.utils.citations import cited_answer
from scripts.retrieval import refs
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path
from scripts.retrieval.reader import Reader
from scripts.rag_assistant.research_agent.utils.objects import Claim, Finish
from scripts.ingestion import pdf, pdf_tables


def reader(archive, records):
    """A reader of the archive whose keyword index holds these passages, as the indexing step builds it."""
    save_corpus(corpus_path(archive), records)
    build_keyword_index(keyword_index_path(archive), corpus_path(archive))
    return Reader(archive, keyword_index_path(archive))


def read_context(archive, record):
    return reader(archive, [record]).context(refs.passage_ref(record.id))


class SourceEvidenceTests(unittest.TestCase):
    def test_extracted_pdf_table_becomes_a_citable_passage_after_the_page_text(self):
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
            pages = [{"text": "", "method": "empty"}] * 7 + [{"text": "Station C 17.25", "method": "native"}]
            with patch.object(pdf, "parse_download", return_value=(pages, Path(tmp) / "pages.json")) as parser:
                self.assertEqual(prepare_files(db, Path(tmp)), 1)
                self.assertEqual(prepare_files(db, Path(tmp)), 0)
                self.assertEqual(parser.call_count, 1)
            records = list(passages(db, tiktoken.encoding_for_model(MODEL)))
            self.assertEqual(len(records), 1)
            hit = records[0].metadata
            self.assertIn("Station C 17.25", records[0].text)
            self.assertEqual(hit["pdf_page"], 8)
            self.assertIn("PDF p. 8", read_context(Path(tmp) / "test.db", records[0])["text"])
            old = Passage(records[0].id.rsplit(":", 1)[0] + ":1", records[0].text,
                          {**hit, "section": "body", "paragraph_end": 1})
            self.assertEqual(read_context(Path(tmp) / "test.db", old)["text"], "Original citation")
            quiet = {"report": lambda _: None}
            with patch.object(pdf, "parse_pdf", return_value=parsed) as slow:
                # Extraction for another publisher leaves this one's PDF alone.
                self.assertEqual(pdf_tables.prepare_tables(db, Path(tmp), source="other", **quiet), (0, 0))
                self.assertEqual(pdf_tables.prepare_tables(db, Path(tmp), source="example", **quiet), (8, 0))
                self.assertEqual(pdf_tables.prepare_tables(db, Path(tmp), **quiet), (0, 0))
                self.assertEqual(slow.call_count, 1)
                self.assertEqual(slow.call_args.kwargs["pages"], (1, 8))
            # The page text keeps its passage ID and the table follows it as its own passage.
            text, table = passages(db, tiktoken.encoding_for_model(MODEL))
            self.assertEqual(text, records[0])
            self.assertEqual(table.id, records[0].id.rsplit(":", 1)[0] + ":page-8-table-1.1")
            self.assertIn("Rainfall (mm) / 17.25", table.text)
            self.assertEqual((table.metadata["evidence_type"], table.metadata["pdf_page"], table.metadata["table"]),
                             ("pdf_table", 8, 1))
            self.assertEqual(table.metadata["locator"], "PDF p. 8, detected table 1, row 2")
            self.assertTrue(table.metadata["source_link"].endswith("#page=8"))
            whole = reader(Path(tmp) / "test.db", [text, table]).table(refs.passage_ref(table.id))
            self.assertEqual(whole["text"], "Location / Station C | Rainfall (mm) / 17.25")
            draft = Finish(claims=[Claim(statement="Station C had 17.25 mm.", ref="P", quote="17.25", table_value=True)],
                           limitation=None)
            self.assertIn("17.25 mm", cited_answer(draft, {"P": {**table.metadata, "text": table.text}}))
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
                    self.assertIn(target, read_context(Path(tmp) / "test.db", record)["text"])
            book = refs.passage_ref(next(r.id for r in records if "B=0" in r.text))
            cells = reader(Path(tmp) / "test.db", records)
            evidence = cells.cells(book, "New measurements", ["A1:B2"])
            self.assertIn("A2 = Alpha", evidence["text"])
            self.assertIn("B2 = 0", evidence["text"])
            self.assertEqual(evidence["locator"], "New measurements!A1:B2")
            with self.assertRaises(ValueError):
                cells.cells(book, "New measurements", ["A1:XFD100"])
            ids = [r.id for r in records]
            self.assertEqual(len(ids), len(set(ids)))
            self.assertNotIn("published_on", next(r.metadata for r in records if "B=0" in r.text))

    def test_fast_path_detects_broken_text_and_leaves_native_text_alone(self):
        page = Mock()
        page.get_objects.return_value = []
        page.get_width.return_value = page.get_height.return_value = 100
        self.assertFalse(pdf._needs_ocr(page, "Gas prices by region."))
        self.assertTrue(pdf._needs_ocr(page, "\ufffd" * 12))
        self.assertTrue(pdf._needs_ocr(page, "(cid:42)" * 6))

    def test_flattened_pdf_text_cannot_verify_a_table_claim(self):
        source = {"text": "Station C 17.25", "title": "Weather", "locator": "PDF p. 8",
                  "evidence_type": "pdf_text", "source_link": "https://example.org/doc.pdf#page=8"}
        draft = Finish(claims=[Claim(statement="Rainfall was 17.25 mm.", ref="P", quote="17.25", table_value=True)],
                       limitation=None)
        with self.assertRaises(ValueError):
            cited_answer(draft, {"P": source})
