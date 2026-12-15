"""The reader for passage refs: a cited passage read again from the snapshot it was made from."""

from contextlib import closing
from datetime import date
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from openpyxl import Workbook
import tiktoken

from scripts.indexing.embeddings import MODEL
from scripts.indexing.export import passages
from scripts.ingestion.common import document
from scripts.ingestion.evidence import prepare_files
from scripts.ingestion.storage import prepare_database, store_article, store_asset
from scripts.retrieval import refs
from scripts.retrieval.corpus import corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path
from scripts.retrieval.reader import Reader


def workbook():
    book = Workbook()
    sheet = book.active
    sheet.title = "Prices"
    sheet.append(["Month", "Henry Hub"])
    sheet.append(["January", 3.52])
    output = BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def archive_with_a_table(folder):
    """An archive with a three-paragraph article and a PDF whose page 1 holds a two-row table, exported and indexed
    as the indexing step does. Returns the archive and its passages."""
    from unittest.mock import patch
    import json
    from scripts.ingestion import pdf, pdf_tables

    archive = folder / "eia.sqlite3"
    with closing(sqlite3.connect(archive)) as db:
        db.row_factory = sqlite3.Row
        prepare_database(db)
        article = document("eia_news", "https://example.org/news", "Storage report", date(2026, 11, 2), "news")
        article["paragraphs"] = [f"Paragraph {n} of the report." for n in range(1, 4)]
        store_article(db, article, b"<html></html>")
        store_asset(db, folder, "eia_steo", "release", "https://example.org/steo.pdf", b"%PDF-test", Path("."),
                    "steo.pdf", {})
        pages = [{"text": "Henry Hub outlook", "method": "native"}]
        with patch.object(pdf, "parse_download", return_value=(pages, folder / "pages.json")):
            prepare_files(db, folder)
        saved = json.loads(db.execute("SELECT document_json FROM snapshots WHERE url LIKE '%pdf'").fetchone()[0])
        rows = [{"table": 1, "row": 1, "text": "Month / Price"}, {"table": 1, "row": 2, "text": "January / 3.52"}]
        pdf_tables.save_pages(db, saved["metadata"]["source_sha256"], {1: {"rows": rows, "notes": []}})
        records = list(passages(db, tiktoken.encoding_for_model(MODEL)))
    save_corpus(corpus_path(archive), records)
    build_keyword_index(keyword_index_path(archive), corpus_path(archive))
    return archive, records


class ReaderTest(unittest.TestCase):
    """A small archive with one article and one workbook, exported and indexed as the indexing step does."""

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.archive = folder / "eia.sqlite3"
        with closing(sqlite3.connect(self.archive)) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            article = document("eia_news", "https://example.org/news", "Storage report", date(2026, 11, 2), "news")
            article["paragraphs"] = [f"Paragraph {n} of the report." for n in range(1, 6)]
            store_article(db, article, b"<html></html>")
            store_asset(db, folder, "eia_steo", "release", "https://example.org/steo.xlsx", workbook(),
                        Path("."), "steo.xlsx", {})
            prepare_files(db, folder)
            # A document summary goes into the passage heading; the reader must hand back the text without it.
            snapshot = db.execute("SELECT id, content_hash FROM snapshots WHERE url LIKE '%news'").fetchone()
            db.execute("INSERT INTO document_summaries VALUES (?, ?, 'model', 'Stocks fell.', '2026-12-01')",
                       tuple(snapshot))
            db.commit()
            records = list(passages(db, tiktoken.encoding_for_model(MODEL)))
        save_corpus(corpus_path(self.archive), records)
        build_keyword_index(keyword_index_path(self.archive), corpus_path(self.archive))
        self.records = records
        self.reader = Reader(self.archive, keyword_index_path(self.archive))

    def ref(self, text):
        return refs.passage_ref(next(r.id for r in self.records if text in r.text))

    def test_neighbouring_paragraphs_add_one_paragraph_on_each_side(self):
        records = [r for r in self.records if "Paragraph" in r.text]
        self.assertEqual(len(records), 1, "the five short paragraphs fit one passage")
        context = self.reader.context(self.ref("Paragraph 1"))
        self.assertEqual(context["text"], "\n\n".join(f"Paragraph {n} of the report." for n in range(1, 6)))
        self.assertEqual((context["paragraph_start"], context["paragraph_end"]), (1, 5))

    def test_the_passage_comes_back_without_its_summary_line(self):
        stored = next(r.text for r in self.records if "Paragraph 1" in r.text)
        self.assertIn("Summary: Stocks fell.", stored)
        passage = self.reader.passage(self.ref("Paragraph 1"))
        self.assertNotIn("Stocks fell", passage["text"])
        self.assertIn("Paragraph 1 of the report.", passage["text"])
        self.assertNotIn("Stocks fell", self.reader.context(self.ref("Paragraph 1"))["text"])

    def test_a_reading_carries_its_editions_reference_month_as_search_does(self):
        ref = self.ref("Paragraph 1")
        self.assertNotIn("reference_period", self.reader.context(ref))
        directory = keyword_index_path(self.archive).parent / keyword_index_path(self.archive).read_text().strip()
        with closing(sqlite3.connect(directory / "passages.sqlite3")) as db:
            db.execute("UPDATE releases SET reference_period = '2026-10' WHERE snapshot_id = ?", (refs.parse(ref).snapshot_id,))
            db.commit()
        self.assertEqual(self.reader.context(ref)["reference_period"], "2026-10")

    def test_workbook_cells_are_read_from_the_saved_workbook(self):
        cells = self.reader.cells(self.ref("Henry Hub"), "Prices", ["A1:B2"])
        self.assertEqual(cells["text"], "A1 = Month\nB1 = Henry Hub\nA2 = January\nB2 = 3.52")
        self.assertEqual((cells["evidence_type"], cells["locator"]), ("workbook_cells", "Prices!A1:B2"))
        with self.assertRaisesRegex(ValueError, "at most 64 cells"):
            self.reader.cells(self.ref("Henry Hub"), "Prices", ["A1:Z100"])

    def test_an_expansion_ref_reads_the_passage_it_expands(self):
        ref = self.ref("Paragraph 1")
        self.assertEqual(self.reader.passage(ref + "-context"), self.reader.passage(ref))

    def test_a_ref_with_no_passage_is_refused(self):
        for ref in ("P999.1", "not a ref"):
            with self.subTest(ref), self.assertRaisesRegex(ValueError, "No passage"):
                self.reader.passage(ref)

    def test_a_snapshot_whose_content_changed_is_refused(self):
        with closing(sqlite3.connect(self.archive)) as db:
            db.execute("UPDATE snapshots SET content_hash = 'changed'")
            db.commit()
        with self.assertRaisesRegex(ValueError, "does not match a saved snapshot"):
            self.reader.context(self.ref("Paragraph 1"))

    def test_a_publisher_the_index_does_not_serve_is_refused(self):
        public = Reader(self.archive, keyword_index_path(self.archive), frozenset({"eia_steo"}))
        self.assertEqual(public.cells(self.ref("Henry Hub"), "Prices", ["B2"])["text"], "B2 = 3.52")
        for read in (public.passage, public.context):
            with self.subTest(read.__name__), self.assertRaisesRegex(ValueError, "does not serve eia_news documents"):
                read(self.ref("Paragraph 1"))

    def test_an_index_without_a_keyword_index_cannot_read_refs(self):
        with self.assertRaisesRegex(ValueError, "no passage catalog"):
            Reader(self.archive, None).passage(self.ref("Paragraph 1"))


class OriginalExcerptTest(unittest.TestCase):
    """The parsed and original excerpts around a passage, and its neighbours, read through the archive's corpus."""

    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.archive = folder / "eia.sqlite3"
        raw = b"<html><body><p>Stocks fell.</p><p>Prices rose.</p><p>Demand held.</p></body></html>"
        with closing(sqlite3.connect(self.archive)) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            article = document("eia_news", "https://example.org/news", "Storage report", date(2026, 11, 2), "news")
            article["paragraphs"] = ["Stocks fell.", "Prices rose.", "Demand held."]
            store_article(db, article, raw)
            db.commit()
            self.records = list(passages(db, tiktoken.encoding_for_model(MODEL)))
        save_corpus(corpus_path(self.archive), self.records)
        # No keyword index: the investigator reads refs from the archive's corpus.
        self.reader = Reader(self.archive, None, corpus=corpus_path(self.archive))
        self.ref = refs.passage_ref(self.records[0].id)

    def test_the_original_html_is_aligned_to_the_parsed_paragraphs(self):
        excerpt = self.reader.excerpt(self.ref)
        self.assertEqual([p["text"] for p in excerpt["paragraphs"]], ["Stocks fell.", "Prices rose.", "Demand held."])
        self.assertEqual(excerpt["original"], {"location": "archived HTML",
                                               "text": "Stocks fell.\n\nPrices rose.\n\nDemand held."})

    def test_a_section_lists_the_passage_among_its_neighbours(self):
        section = self.reader.section(self.ref)
        self.assertEqual([refs.passage_ref(key) for key, _ in section], [self.ref])
        self.assertEqual(section[0][1], self.reader.passage(self.ref))

    def test_a_publisher_without_a_collector_of_its_own_uses_the_common_table_rules(self):
        from scripts.ingestion.collectors import eia_news, ons
        from scripts.ingestion.common import table_rows
        from scripts.retrieval.reader import table_rules

        self.assertIs(table_rules("eia_news"), eia_news.saved_table_rows)
        self.assertIs(table_rules("ons"), ons.saved_table_rows)
        for source in ("bls", "guardian", "no.such", None):
            with self.subTest(source):
                self.assertIs(table_rules(source), table_rows)
