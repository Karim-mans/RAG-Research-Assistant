from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.ingestion.storage import SOURCE_ASSETS_SQL
from scripts.rag_assistant.research_agent.utils.citations import verified_source
from scripts.rag_assistant.research_agent.utils.objects import Citation, MonthlyReleases
from scripts.rag_assistant.research_agent.utils.evidence import read_monthly_releases
from scripts.retrieval.corpus import Passage, SearchFilters, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path


class SteoRetrievalTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = root / "test.sqlite3"
        self.keywords = keyword_index_path(self.archive)
        self.filters = SearchFilters("eia_steo")
        assets = [
            (1, "2025-01", "2025-02-01", "report", "report.pdf", "U.S. energy market indicators: January gas prices"),
            (2, "2025-02", "2025-02-18", "report", "report.pdf", "U.S. energy market indicators: February gas prices"),
            (3, "2025-02", "2025-02-18", "workbook", "base.xlsx", "Dates!A1: forecast cutoff"),
            (4, "2025-02", "2025-02-18", "notice", "notice.pdf", "Dates forecast cutoff and gas prices"),
        ]
        records = []
        with closing(sqlite3.connect(self.archive)) as db, db:
            db.execute(SOURCE_ASSETS_SQL)
            for sid, month, day, kind, name, text in assets:
                url = "https://example.org/" + name
                db.execute("INSERT INTO source_assets VALUES (?,?,?,?,?,?,?)",
                           ("eia_steo", kind, url, str(sid), name, day, json.dumps({"edition": month, "released_on": day})))
                meta = dict(snapshot_id=sid, source_id="eia_steo", canonical_url=url, published_on=day, title=name)
                records.append(Passage(f"asset:{sid}:1", text, meta))
            records.append(Passage("asset:5:1", "January gas prices", dict(meta, snapshot_id=5, source_id="eia_news")))
        self.records, self.corpus = records, root / "passages.sqlite3"
        save_corpus(self.corpus, records)
        build_keyword_index(self.keywords, self.corpus)

    def lookup(self, months, section=None, *, query="gas prices", filters=None):
        request = MonthlyReleases(months=months, steo_section=section)
        return read_monthly_releases(self.keywords, filters or self.filters, request, query=query, archive=self.archive)

    def test_each_requested_edition_uses_its_own_report_and_preserves_missing_months(self):
        found, gap = self.lookup(["2025-02", "2025-01", "2025-01", "2025-03"], "overview")
        self.assertEqual(list(found), ["P2.1", "P1.1"])
        self.assertEqual([p["reference_period"] for p in found.values()], ["2025-02", "2025-01"])
        self.assertIn("2025-03: no matching", gap)
        found, gap = self.lookup(["2025-01", "2025-02"], "report", filters=SearchFilters("eia_steo", published_through="2025-02-10"))
        self.assertEqual(list(found), ["P1.1"])
        self.assertIn("2025-02: no matching", gap)

    def test_workbook_keeps_legacy_evidence_type_and_distinguishes_a_keyword_miss(self):
        found, gap = self.lookup(["2025-02"], "workbook", query="forecast cutoff")
        self.assertEqual(list(found), ["P3.1"])
        self.assertEqual(found["P3.1"]["evidence_type"], "workbook")
        self.assertFalse(gap)
        found, gap = self.lookup(["2025-02"], "workbook", query="zoology")
        self.assertFalse(found)
        self.assertIn("indexed edition found", gap)

    def test_archive_without_registry_uses_publication_month(self):
        for change in ("DELETE FROM source_assets WHERE source_id='eia_steo'", "DROP TABLE source_assets"):
            with closing(sqlite3.connect(self.archive)) as db, db:
                db.execute(change)
            found, gap = self.lookup(["2025-02"], "workbook", query="cutoff")
            self.assertEqual(list(found), ["P3.1"], change)
            self.assertFalse(gap)

    def test_overview_returns_the_extracted_indicator_table_or_else_the_page_text(self):
        # January's indicator page has an extracted table. February's has only its page text.
        page = {"evidence_type": "pdf_text", "pdf_page": 3}
        records = [Passage(r.id, r.text, {**r.metadata, **page}) if r.metadata["snapshot_id"] in (1, 2) else r
                   for r in self.records]
        table = {**records[0].metadata, "evidence_type": "pdf_table", "table": 1}
        records.append(Passage("asset:1:page-3-table-1.1", "report.pdf · PDF p. 3, table 1\n\nHenry Hub | 2025 / $3.50", table))
        save_corpus(self.corpus, records)
        build_keyword_index(self.keywords, self.corpus)
        found, _ = self.lookup(["2025-01", "2025-02"], "overview")
        self.assertIn("P1.page-3-table-1.1", found)
        self.assertNotIn("P1.1", found)
        self.assertEqual(found["P2.1"]["evidence_type"], "pdf_text")
        verified_source(Citation(ref="P1.page-3-table-1.1", quote="2025 / $3.50", table_value=True),
                        "Henry Hub was $3.50.", found)
        with self.assertRaisesRegex(ValueError, "verified table row"):
            verified_source(Citation(ref="P2.1", quote="February gas prices", table_value=True), "Gas rose.", found)
