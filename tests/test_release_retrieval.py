from contextlib import closing, redirect_stdout
from io import StringIO
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from evals.benchmarks.cpi_coverage import CASES, TRUTH, EvidenceSeen, check, edition_openings
from scripts.indexing.export import asset_editions
from scripts.ingestion.storage import SOURCE_ASSETS_SQL
from scripts.rag_assistant.research_agent.utils.citations import cited_answer, cited_parts, render, verified_source
from scripts.rag_assistant.research_agent.utils.objects import CitedAnswer, Citation, Claim, Finish
from scripts.retrieval.corpus import Passage, SearchFilters, open_corpus, save_corpus
from scripts.retrieval.hybrid import hybrid_search
from scripts.sources.cpi import monthly_metadata
from tests.offline_search import tiny_index


def edition(sid, source, month, text, **meta):
    """One passage of an edition that reports on month (None for an untagged publication)."""
    tags = {"reference_period": month} if month else {}
    return Passage(f"{source}:{sid}:hash:1", text, {"source_id": source, "snapshot_id": sid, "title": f"Release {sid}",
                   "canonical_url": f"https://example.org/{sid}", "published_on": "2026-01-01", **tags, **meta})


class ReferenceMonthTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        records = [edition(1, "bls", "2025-01", "US consumer prices rose in January", published_on="2025-02-12"),
                   edition(2, "bls", "2025-02", "US consumer prices rose in February", published_on="2025-03-12"),
                   edition(3, "ons", "2025-01", "UK consumer prices rose in January", published_on="2025-02-19"),
                   edition(4, "eia_steo", "2025-01", "Henry Hub forecast for January", published_on="2025-01-14"),
                   edition(5, "eia_news", None, "News about January consumer prices", published_on="2025-01-20")]
        self.keywords, _ = tiny_index(root, records)
        self.corpus = root / "archive.passages.sqlite3"
        self.db = self.enterContext(closing(open_corpus(self.corpus)))

    def test_months_select_the_editions_that_report_on_them(self):
        self.assertEqual(sorted(SearchFilters(reference_months=("2025-01",)).snapshot_ids(self.db)), [1, 3, 4])
        self.assertEqual(SearchFilters("bls", reference_months=("2025-01", "2025-02")).snapshot_ids(self.db), [1, 2])
        # Publication dates still apply: the February edition was published in March.
        self.assertEqual(SearchFilters("bls", published_through="2025-02-28",
                                       reference_months=("2025-01", "2025-02")).snapshot_ids(self.db), [1])
        self.assertEqual(SearchFilters("eia_news", reference_months=("2025-01",)).snapshot_ids(self.db), [])
        with self.assertRaisesRegex(ValueError, "YYYY-MM"):
            SearchFilters(reference_months=("January 2025",))

    def test_an_edition_standing_in_for_a_later_one_is_searched_in_its_place_and_labelled_with_its_month(self):
        # A replay of a day before ONS corrected its January bulletin (3): the edition readers had (6) stands in.
        records = [edition(3, "ons", "2025-01", "UK consumer prices rose in January", published_on="2025-02-19"),
                   edition(6, "ons", None, "UK consumer prices rose in January, first edition",
                           published_on="2025-02-19")]
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        keywords, _ = tiny_index(root, records)
        with closing(open_corpus(root / "archive.passages.sqlite3")) as db:
            filters = SearchFilters("ons", reference_months=("2025-01",), stand_ins=((3, 6),))
            self.assertEqual(filters.snapshot_ids(db), [6])
            self.assertEqual(sorted(SearchFilters(published_through="2025-02-28", stand_ins=((3, 6),))
                                    .snapshot_ids(db)), [6])
            self.assertEqual(SearchFilters(stand_ins=((3, 6),)).snapshot_ids(db), [6])  # never unfiltered
            self.assertEqual(sorted(SearchFilters("ons").snapshot_ids(db)), [3, 6])  # unchanged without stand-ins
            # An offered copy this index does not hold never takes a document out of its search.
            self.assertEqual(SearchFilters("ons", reference_months=("2025-01",), stand_ins=((3, 99),))
                             .snapshot_ids(db), [3])
        # An offered copy keeps a month of its own; only an untagged one borrows the replaced copy's.
        self.assertEqual(SearchFilters(stand_ins=((3, 6), (4, 5))).periods({3: "2025-01", 4: "2025-06", 5: "2025-05"}),
                         {3: "2025-01", 4: "2025-06", 5: "2025-05", 6: "2025-01"})
        collection = Mock()
        collection.count.return_value = 2
        collection.query.return_value = {"ids": [["ons:6:hash:1"]], "documents": [["first edition"]],
                                         "metadatas": [[{"snapshot_id": 6, "source_id": "ons"}]], "distances": [[0.2]]}
        result = hybrid_search(collection, "consumer prices January", keywords, filters=filters)
        self.assertEqual(collection.query.call_args.kwargs["ids"], ["ons:6:hash:1"])
        self.assertEqual([hit.id for hit in result.keyword], ["ons:6:hash:1"])
        self.assertEqual({hit.metadata["reference_period"] for hit in result.fused}, {"2025-01"})

    def test_a_vector_only_search_refuses_stand_ins_it_cannot_apply(self):
        with self.assertRaisesRegex(ValueError, "keyword index"):
            hybrid_search(Mock(), "consumer prices", None, filters=SearchFilters(stand_ins=((3, 6),)))

    def test_hybrid_search_stays_within_the_edition_and_labels_its_month(self):
        collection = Mock()
        collection.count.return_value = 5
        collection.query.return_value = {"ids": [["bls:1:hash:1"]], "documents": [["US consumer prices rose in January"]],
                                         "metadatas": [[{"snapshot_id": 1, "source_id": "bls"}]], "distances": [[0.2]]}
        result = hybrid_search(collection, "consumer prices", self.keywords,
                               filters=SearchFilters("bls", reference_months=("2025-01",)))
        # The vector branch is restricted by passage ID, which Chroma answers far faster than a metadata filter.
        self.assertEqual(collection.query.call_args.kwargs["ids"], ["bls:1:hash:1"])
        self.assertNotIn("where", collection.query.call_args.kwargs)
        self.assertEqual([hit.id for hit in result.keyword], ["bls:1:hash:1"])
        self.assertEqual({hit.metadata["reference_period"] for hit in result.fused}, {"2025-01"})
        # No edition for the month: neither branch searches anything.
        collection.query.reset_mock()
        result = hybrid_search(collection, "consumer prices", self.keywords,
                               filters=SearchFilters("bls", reference_months=("2025-03",)))
        self.assertEqual(result.fused, [])
        collection.query.assert_not_called()

    def test_registered_files_are_tagged_with_their_edition_month_unless_ambiguous(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertEqual(asset_editions(db), {})
            db.execute(SOURCE_ASSETS_SQL)
            for digest, month in [("a", "2025-01"), ("b", "2025-02"), ("b", "2025-03"), ("c", None)]:
                meta = {"edition": month} if month else {}
                db.execute("INSERT INTO source_assets VALUES (?,?,?,?,?,?,?)",
                           ("eia_steo", "report", f"https://example.org/{digest}/{month}", digest, "x", "t", json.dumps(meta)))
            self.assertEqual(asset_editions(db), {"a": "2025-01"})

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
        ons = dict(doc, source="ons", url="https://www.ons.gov.uk/bulletins/consumerpriceinflation/january2026",
                   title="Consumer price inflation, UK: January 2026", metadata={"document_type": "statistical_bulletin"})
        self.assertEqual(monthly_metadata(ons), expected)
        # A superseded version is not the month's edition, so a month search finds only the current one.
        superseded = dict(ons, url=ons["url"] + "/previous/v1")
        self.assertEqual(monthly_metadata(superseded), {"release_family": "consumer_price_index"})

    def test_offline_coverage_audit_reads_each_month_and_reports_the_gap(self):
        found, gaps = edition_openings(self.db, "bls", ["2025-02", "2025-01", "2025-03"])
        self.assertEqual(list(found), ["P2.1", "P1.1"])
        self.assertEqual(found["P2.1"]["reference_period"], "2025-02")
        self.assertEqual(gaps, "2025-03: no indexed edition from bls reports on this month")

    def september_corpus(self):
        """A corpus holding only the September 2025 BLS edition; October 2025 is missing from the archive."""
        records = [Passage("bls:cpi_10242025.htm:1:hash:1", "Available release", {
            "source_id": "bls", "snapshot_id": 1, "canonical_url": TRUTH[("bls", "2025-09")], "title": "September edition"})]
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "test.sqlite3"
        save_corpus(path, records)
        return self.enterContext(closing(open_corpus(path)))

    GAP_NOTE = "2025-10: no indexed edition from bls reports on this month"

    def test_live_eval_requires_retrieved_editions_in_answer_and_disclosure_of_gap(self):
        case = CASES[-1]
        url = TRUTH[("bls", "2025-09")]
        db = self.september_corpus()
        seen = EvidenceSeen()
        seen.observe({"P1.1": {"text": "Available release", "source_id": "bls", "reference_period": "2025-09"},
                      "message": self.GAP_NOTE})
        with redirect_stdout(StringIO()):
            self.assertTrue(check(case, db, seen))
            self.assertFalse(check(case, db, seen, outcome="insufficient_evidence"))
            claims = [{"statement": "September was 3.0%.", "citations": [{"ref": "P1.1", "quote": "3.0"}]}]
            source = {"title": "September edition", "date": "2025-10-24", "snapshot_id": 1, "locator": "p. 1",
                      "url": url + "#section"}
            gap = "No October 2025 edition in the archive."
            for cited, passed in ((CitedAnswer(claims, gap), False), (CitedAnswer(claims, None, {"P1.1": source}), False),
                                  (CitedAnswer(claims, gap, {"P1.1": source}), True)):
                self.assertEqual(check(case, db, seen, outcome="cited_answer", cited=cited), passed)
                # The same answer saved as text only, before the cited answer, reads the same way.
                old_row = {"outcome": "cited_answer", "actual_answer": render(cited)}
                self.assertEqual(check(case, db, seen, outcome="cited_answer", cited=cited_parts(old_row)), passed)

    def test_an_expansion_ref_counts_as_its_passage_and_a_key_that_is_not_a_ref_is_ignored(self):
        case = CASES[-1]
        db = self.september_corpus()
        seen = EvidenceSeen()
        # The model read only the neighbouring paragraphs of the September passage. A key that is not a ref, even
        # one labelled with the missing month, is not evidence and must not hide the gap.
        seen.observe({"P1.1-context": {"text": "Available release", "source_id": "bls", "reference_period": "2025-09"},
                      "P1.1x": {"text": "Not a passage", "source_id": "bls", "reference_period": "2025-10"},
                      "message": self.GAP_NOTE})
        self.assertEqual(seen.refs, {"P1.1-context"})
        with redirect_stdout(StringIO()):
            self.assertTrue(check(case, db, seen))

    def test_cross_release_claim_checks_and_prints_both_sources(self):
        found, _ = edition_openings(self.db, "bls", ["2025-01", "2025-02"])
        for source in found.values():
            source["locator"] = "PDF p. 1"
        earlier, later = found
        other = Citation(ref=earlier, quote=found[earlier]["text"])
        claim = Claim(statement="Both releases are available.", ref=later, quote=found[later]["text"],
                      additional_sources=[other])
        draft = Finish(claims=[claim], limitation=None)
        self.assertIn(f"[{later}] [{earlier}]", cited_answer(draft, found))
        other.quote = "a quote that is absent"
        with self.assertRaisesRegex(ValueError, "exact supporting quote"):
            cited_answer(draft, found)

    def test_a_table_value_needs_a_table_row(self):
        found = {"P1.page-3-table-1.1": {"text": "Henry Hub | 2025 / $3.50", "evidence_type": "pdf_table"},
                 "P1.page-3.1": {"text": "Henry Hub | 2025 / $3.50", "evidence_type": "pdf_text"}}
        verified_source(Citation(ref="P1.page-3-table-1.1", quote="2025 / $3.50", table_value=True), "Henry Hub was $3.50.", found)
        with self.assertRaisesRegex(ValueError, "verified table row"):
            verified_source(Citation(ref="P1.page-3.1", quote="2025 / $3.50", table_value=True), "Henry Hub was $3.50.", found)

    def test_vector_only_search_applies_the_publisher_filter(self):
        collection = Mock()
        collection.count.return_value = 10
        collection.query.return_value = {k: [[]] for k in ("ids", "documents", "metadatas", "distances")}
        hybrid_search(collection, "consumer prices", None, filters=SearchFilters(source_id="bls"))
        self.assertEqual(collection.query.call_args.kwargs["where"], {"source_id": "bls"})
        with self.assertRaisesRegex(ValueError, "keyword index"):
            hybrid_search(collection, "prices", None, filters=SearchFilters(reference_months=("2025-01",)))
