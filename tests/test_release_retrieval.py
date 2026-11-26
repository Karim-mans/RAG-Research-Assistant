from contextlib import closing, redirect_stdout
from io import StringIO
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from evals.benchmarks.release_coverage import CASES, TRUTH, EvidenceSeen, check
from scripts.rag_assistant.research_agent.utils.citations import cited_answer
from scripts.rag_assistant.research_agent.utils.objects import Citation, Claim, Finish
from scripts.sources.cpi import monthly_metadata
from scripts.retrieval.corpus import Passage, SearchFilters, open_corpus, save_corpus
from scripts.retrieval.hybrid import hybrid_search
from scripts.sources.releases import release_openings


class MonthlyReleaseTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        records = []
        for year in (2025, 2026):
            for i, month in enumerate(("January", "February", "March"), 1):
                sid = year * 100 + i
                title = f"Consumer Price Index — {month} {year}"
                meta = {"source_id": "bls", "title": title, "snapshot_id": sid, "canonical_url": f"https://example.org/{sid}",
                        "published_on": f"{year}-0{i+1}-12"}
                for part in (1, 2):
                    records.append(Passage(f"bls:{sid}:page-{part}.1", f"{title} page {part}", meta))
        meta = dict(records[0].metadata, source_id="ons", snapshot_id=1)
        records.append(Passage("ons:1:body.1", "UK release", meta))
        path = root / "passages.sqlite3"
        save_corpus(path, records)
        self.db = open_corpus(path)
        self.addCleanup(self.db.close)

    def test_early_year_comparison_returns_six_local_citable_openings_in_order(self):
        months = [f"{year}-0{month}" for year in (2026, 2025) for month in (1, 2, 3)]
        found, gaps = release_openings(self.db, SearchFilters(source_id="bls"), "consumer price index", months)
        self.assertEqual(gaps, "")
        self.assertEqual(list(found), [f"P{month.replace('-', '')}.page-1.1" for month in months])
        self.assertTrue(all(p["source_id"] == "bls" for p in found.values()))

    def test_missing_reference_months_and_publication_cutoff_remain_explicit(self):
        filters = SearchFilters(source_id="bls", published_through="2025-03-31")
        found, gaps = release_openings(self.db, filters, "Consumer Price Index", ["2025-02", "2025-03", "2026-02"])
        self.assertEqual(list(found), ["P202502.page-1.1"])
        self.assertIn("2025-03: no matching title", gaps)
        self.assertIn("2026-02: no matching title", gaps)
        with self.assertRaises(ValueError):
            release_openings(self.db, SearchFilters(), "Consumer Price Index", ["2025-02"])

    def test_trust_publisher_period_and_handle_conflicts_and_series(self):
        doc = {"source": "bls", "title": "New release title", "url": "https://www.bls.gov/news.release/archives/cpi_02132026.htm",
               "published_on": "2026-02-13", "metadata": {"document_type": "cpi_release",
               "pdf_pages": ["Embargo: February 13, 2026\nCONSUMER PRICE INDEX – JANUARY 2026\nThe index rose."]}}
        expected = {"release_family": "consumer_price_index", "reference_period": "2026-01"}
        self.assertEqual(monthly_metadata(doc), expected)
        self.assertEqual(monthly_metadata(dict(doc, title="Consumer Price Index — March 2026")),
                         {"release_family": "consumer_price_index"})
        series = dict(doc, url="https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0",
                      metadata={"document_type": "source_file"})
        self.assertEqual(monthly_metadata(series), {})
        ons = dict(doc, source="ons", url="https://www.ons.gov.uk/bulletins/consumerpriceinflation/january2026/previous/v1",
                   metadata={"document_type": "statistical_bulletin"})
        self.assertEqual(monthly_metadata(ons), expected)

    def test_stored_period_survives_renamed_title_and_selects_current_ons_edition(self):
        current = "https://www.ons.gov.uk/bulletins/consumerpriceinflation/april2025"
        releases = [(1, "ons", current), (2, "ons", current + "/previous/v1"), (3, "bls", "https://www.bls.gov/release")]
        records = [Passage(f"p{sid}:1", "Published figures", {"source_id": source, "snapshot_id": sid, "title": "Renamed series",
                   "published_on": "2025-05-20", "release_family": "consumer_price_index", "reference_period": "2025-04",
                   "canonical_url": url}) for sid, source, url in releases]
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        save_corpus(path, records)
        with closing(open_corpus(path)) as db:
            for publisher, expected_ref in [("ons", "P1.1"), ("bls", "P3.1")]:
                hits, gaps = release_openings(db, SearchFilters(source_id=publisher), None, ["2025-04"],
                                             release_family="consumer_price_index")
                self.assertEqual(list(hits), [expected_ref])
                self.assertEqual(hits[expected_ref]["reference_period"], "2025-04")
                self.assertFalse(gaps)
            hits, gaps = release_openings(db, SearchFilters("ons", published_through="2025-05-01"), None,
                                         ["2025-04"], release_family="consumer_price_index")
            self.assertFalse(hits)
            self.assertIn("2025-04", gaps)

    def test_old_catalog_still_finds_cpi_editions_by_title(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.db.backup(db)
            db.execute("DROP INDEX by_release_period")
            db.execute("ALTER TABLE releases DROP COLUMN reference_period")
            db.execute("ALTER TABLE releases DROP COLUMN release_family")
            hits, gaps = release_openings(db, SearchFilters("bls"), None, ["2025-01"], release_family="consumer_price_index")
            self.assertEqual(list(hits), ["P202501.page-1.1"])
            self.assertEqual(gaps, "")

    def test_live_eval_requires_retrieved_editions_in_answer_and_disclosure_of_gap(self):
        case = CASES[-1]
        url = TRUTH[("bls", "2025-09")]
        records = [Passage("bls:1:body.1", "Available release", {"source_id": "bls", "snapshot_id": 1,
                           "canonical_url": url, "title": "September edition"})]
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        save_corpus(path, records)
        seen = EvidenceSeen()
        seen.observe({"P1.body.1": {"text": "Available release", "source_id": "bls", "reference_period": "2025-09"},
                      "message": "2025-10: no matching title or edition"})
        with closing(open_corpus(path)) as db, redirect_stdout(StringIO()):
            self.assertTrue(check(case, db, seen))
            self.assertFalse(check(case, db, seen, outcome="insufficient_evidence"))
            gap = "Evidence gap: No October 2025 edition in the archive."
            self.assertFalse(check(case, db, seen, outcome="cited_answer", answer=gap))
            self.assertFalse(check(case, db, seen, outcome="cited_answer", answer=url))
            self.assertTrue(check(case, db, seen, outcome="cited_answer", answer=gap + "\n" + url))

    def test_cross_release_claim_checks_and_prints_both_sources(self):
        found, _ = release_openings(self.db, SearchFilters(source_id="bls"), "Consumer Price Index", ["2025-01", "2026-01"])
        for source in found.values():
            source["locator"] = "PDF p. 1"
        earlier, later = found
        other = Citation(ref=earlier, quote=found[earlier]["text"])
        claim = Claim(statement="Both January releases are available.", ref=later, quote=found[later]["text"],
                      additional_sources=[other])
        draft = Finish(claims=[claim], limitation=None)
        self.assertIn(f"[{later}] [{earlier}]", cited_answer(draft, found))
        other.quote = "a quote that is absent"
        with self.assertRaisesRegex(ValueError, "exact supporting quote"):
            cited_answer(draft, found)

    def test_vector_only_search_applies_the_publisher_filter(self):
        collection = Mock()
        collection.count.return_value = 10
        collection.query.return_value = {k: [[]] for k in ("ids", "documents", "metadatas", "distances")}
        hybrid_search(collection, "consumer prices", None, filters=SearchFilters(source_id="bls"))
        self.assertEqual(collection.query.call_args.kwargs["where"], {"source_id": "bls"})
