from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.ingestion import pdf, pdf_tables
from scripts.sources.filings.statements import index_path, prepare_filing_tables, registrant_name, statement_heading
from scripts.sources.filings.panels import aligned_panels
from scripts.ingestion.storage import prepare_database, store_article
from scripts.rag_assistant.research_agent.utils.citations import verified_source
from scripts.rag_assistant.research_agent.utils.objects import Citation
from scripts.sources.filings.lookup import resolve_filings, statement_evidence
from scripts.retrieval.corpus import SearchFilters


class FilingTableTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.archive = root / "filings.sqlite3"
        self.docs = []
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
            for company, period in [("North Group", "2023Q1"), ("North Group", "2023Q2"), ("West", "2023Q2")]:
                name = f"{company}_{period}_10Q"
                page = ("Condensed consolidated statements of income\n(In millions)\n"
                        "Year 2022 2023\nRevenue 10 12\nOperating income 2 3\nNet income 1 2")
                raw = name.encode()
                digest = sha256(raw).hexdigest()
                doc = {"source": "company_filings", "url": f"https://example.org/{period}/{company}.pdf",
                       "title": name, "published_on": None, "paragraphs": ["Title", page],
                       "metadata": {"document_id": name, "source_sha256": digest, "published_at": None}}
                store_article(db, doc, raw)
                pdf.write_json(pdf_tables.cache_path(root, digest, 2),
                               {"rows": [{"table": 1, "row": 3, "text": "Operating income | 2022 / 2 | 2023 / 3"}],
                                "notes": []})
                self.docs.append({"company": company, "doc_name": name, "doc_period": "2023"})
        prepare_filing_tables(self.archive, self.docs)
        self.db = self.enterContext(closing(sqlite3.connect(index_path(self.archive))))
        self.db.row_factory = sqlite3.Row

    def test_verified_rows_keep_scope_units_and_physical_page(self):
        filings, message = resolve_filings(self.db, "North", "2023Q2", {1, 2, 3})
        self.assertEqual(message, "")
        self.assertEqual([f["snapshot"] for f in filings], [2])
        found, missing = statement_evidence(self.db, filings, ["operating income", "inventories"], "income")
        self.assertEqual(missing, ["inventories"])
        ref, row = next(iter(found.items()))
        self.assertEqual(ref, "P2.page-2.1-t1r3")
        self.assertIn("(In millions)", row["text"])
        self.assertTrue(row["source_link"].endswith("#page=2"))
        self.assertIs(verified_source(Citation(ref=ref, quote="Operating income | 2022 / 2", table_value=True),
                                      "Operating income was 2 million in 2022.", found), row)
        self.assertFalse(statement_evidence(self.db, filings, ["operating income"], "cash_flow")[0])

    def test_missing_period_preserves_issuer_and_archive_scope(self):
        filings, message = resolve_filings(self.db, "North Group", "2024Q1", {1, 3})
        self.assertEqual([f["snapshot"] for f in filings], [1])
        self.assertIn("2024Q1", message)
        self.assertFalse(resolve_filings(self.db, "West", None, {1, 2})[0])
        self.assertFalse(resolve_filings(self.db, "unknown company", None, {1, 2, 3})[0])
        with closing(sqlite3.connect(":memory:")) as catalog:
            catalog.execute("CREATE TABLE releases(snapshot_id,source_id,published_on)")
            catalog.executemany("INSERT INTO releases VALUES(?,?,?)",
                                [(1, "bls", "2023-01-01"), (2, "company_filings", "2023-02-01")])
            self.assertEqual(SearchFilters("company_filings", snapshots=(1, 2)).snapshot_ids(catalog), [2])

    def test_contents_and_prose_are_skipped_and_ready_indexes_are_reused(self):
        self.assertIsNone(statement_heading("Table of Contents\nBalance sheets ...... 45\nStatements of income .... 46"))
        self.assertIsNone(statement_heading("See the consolidated statements of income for details.\nA 1 2\nB 2 3\nC 3 4"))
        with patch.object(pdf_tables, "cached", side_effect=AssertionError("already prepared")):
            prepare_filing_tables(self.archive, self.docs)

    def test_statement_page_without_extracted_rows_stops_the_build(self):
        index_path(self.archive).unlink()
        pdf_tables.cache_path(self.archive.parent, sha256(b"West_2023Q2_10Q").hexdigest(), 2).unlink()
        with self.assertRaisesRegex(ValueError, "Extract the PDF tables before indexing statements: West_2023Q2_10Q p. 2"):
            prepare_filing_tables(self.archive, self.docs)

    def test_issuer_variants_respect_scope_and_cover_page(self):
        self.db.execute("UPDATE filings SET registrant='Former Brand, Inc.' WHERE company='North Group'")
        for company in ("North Group Holdings, Inc.", "Former Brand"):
            matches, _ = resolve_filings(self.db, company, "2023Q2", None)
            self.assertEqual([r["snapshot"] for r in matches], [2])
        matches, _ = resolve_filings(self.db, "Ticker", "2023Q1", {1, 3}, "How did North Group do?")
        self.assertEqual([r["snapshot"] for r in matches], [1])
        self.assertFalse(resolve_filings(self.db, "Ticker", None, None, "Compare West and North Group")[0])
        self.assertEqual(registrant_name("File No. 123 ____ FORMER BRAND, INC.\n(Exact name of registrant"), "FORMER BRAND, INC.")

    def test_misaligned_currency_and_standalone_headings_are_excluded(self):
        page = "Net income $ (5) $ 2\nAdjustments to net income:\nDepreciation 4 3"
        table = {"notes": [], "rows": [{"text": text} for text in
                 ["Net income | 2023 / $ $ | 2022 / 2", "Adjustments to net income: | 2023 / (5)",
                  "Depreciation | 2023 / 4 | 2022 / 3"]]}
        self.assertEqual(aligned_panels(page, table)["rows"], [table["rows"][2]])
        heading = statement_heading("SCHEDULE I FINANCIAL INFORMATION OF PARENT\nBalance sheets\nA 1 2\nB 2 3\nC 3 4")
        self.assertIn("PARENT", heading[1])

    def test_repeated_periods_are_aligned_only_when_the_printed_cells_match(self):
        table = {"rows": [{"text": "Sales | Rail / 2024 / 10 | Bus / 2024 / (5)"}], "notes": []}
        page = ("Three months ended June 30, Rail Bus\n(in millions) 2024 2023 Change 2024 2023 Change\n"
                "Sales 10 11 (a) (5) 22 20 10\nCosts 4 3 1 7 6")
        rows = aligned_panels(page, table)["rows"]
        self.assertEqual(len(rows), 1)
        self.assertIn("Rail / Change / (5) | Bus / 2024 / 22", rows[0]["text"])
        self.assertEqual(aligned_panels(page.replace("Rail Bus", "Rail Ferry"), table)["rows"], [])
