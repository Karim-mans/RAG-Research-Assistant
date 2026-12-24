"""A search reads the current copy of a document that a publisher corrected or replaced, not the older ones beside it,
and one limited to a past day reads the copy there was by then."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import tiktoken

from api.investigations import document_set
from scripts.indexing.embeddings import MODEL
from scripts.indexing.export import export_corpus
from scripts.ingestion.pdf_tables import EXTRACTOR
from scripts.ingestion.storage import prepare_database, store_article
from scripts.rag_assistant.investigator_agent.utils import tools
from scripts.retrieval.refs import passage_ref
from scripts.retrieval import hybrid
from scripts.retrieval.corpus import SearchFilters, open_corpus, save_corpus
from scripts.retrieval.hybrid import hybrid_search
from scripts.retrieval.index import SearchIndex
from scripts.retrieval.keyword import open_catalog
from tests.offline_search import passage, tiny_index

STEO = "https://www.eia.gov/outlooks/steo/archives/dec26.xlsx"
RATES = "https://www.ofgem.gov.uk/files/2026-11/rates.xlsx"
CPI = "https://www.ons.gov.uk/bulletins/consumerpriceinflation/april2025"


def copy(source, snapshot, document, body, *, collected="2026-11-19", **meta):
    """One passage of a saved copy of a document, with text of its own."""
    fields = {"document_id": document, "content_hash": body, "retrieved_at": f"{collected}T03:30:00+00:00", **meta}
    return passage(source, snapshot, 1, body, title=document.rsplit(":", 1)[-1], **fields)


def file_copy(source, snapshot, url, body, **meta):
    """One passage of a downloaded file, whose every revision has a document ID of its own."""
    return copy(source, snapshot, f"file:{source}:{url}:digest{snapshot}", body, canonical_url=url, **meta)


class CurrentCopiesTests(unittest.TestCase):
    def index(self, *records):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.keywords, self.collection = tiny_index(root, records)
        self.db = self.enterContext(closing(open_corpus(root / "archive.passages.sqlite3")))
        return root

    def search(self, query, filters=None, **options):
        """The snapshots each branch and the fused result show."""
        result = hybrid_search(self.collection, query, self.keywords, filters=filters, **options)
        return tuple(sorted({hit.metadata["snapshot_id"] for hit in hits})
                     for hits in (result.keyword, result.vector, result.fused))

    def corrected_article(self):
        return self.index(
            copy("eia_news", 1, "eia_news:101", "Natural gas storage was 3,500 billion cubic feet."),
            copy("eia_news", 2, "eia_news:102", "Coal exports from storage terminals rose."),
            copy("eia_news", 3, "eia_news:101", "Natural gas storage was 3,900 billion cubic feet."))

    def test_an_open_search_shows_a_corrected_articles_current_copy_alone(self):
        self.corrected_article()
        for filters in (None, SearchFilters("eia_news"), SearchFilters(published_through="2026-12-31")):
            with self.subTest(filters=filters):
                keyword, vector, fused = self.search("natural gas storage", filters)
                self.assertEqual(keyword, [2, 3])
                self.assertEqual(vector, [2, 3])
                self.assertEqual(fused, [2, 3])

    def test_an_older_copy_a_saved_answer_cites_still_opens(self):
        self.corrected_article()
        with open_catalog(self.keywords) as (_, db):
            keys = [key for key, in db.execute("SELECT id FROM passages ORDER BY position")]
        self.assertEqual([passage_ref(key) for key in keys], ["P1.1", "P2.1", "P3.1"])
        self.assertEqual(self.collection.get(ids=[keys[0]])["ids"], [keys[0]])

    def test_a_search_of_named_documents_reads_exactly_those(self):
        self.corrected_article()
        self.assertEqual(self.search("natural gas storage", SearchFilters(snapshots=(1,)))[2], [1])
        self.assertEqual(self.search("natural gas storage", SearchFilters(snapshots=(1, 3)))[2], [1, 3])

    def test_the_investigators_lookups_show_the_current_copy_alone(self):
        root = self.corrected_article()
        index = SearchIndex("full", root / "archive.sqlite3", self.keywords, "passages", root / "chroma")

        def lookup(tool, **asked):
            return tool.invoke(asked, config={"configurable": {"investigator_index": index,
                                                               "investigator_lookups": {"left": 1}}})
        self.assertEqual(sorted(hit["ref"] for hit in lookup(tools.search_archive, query="natural gas storage")["hits"]),
                         ["P2.1", "P3.1"])
        listed = lookup(tools.browse_catalog, publisher="eia_news")
        self.assertEqual([document["ref"] for document in listed["documents"]], ["P2.1", "P3.1"])
        listed = lookup(tools.browse_catalog, title_contains="101")
        self.assertEqual([document["ref"] for document in listed["documents"]], ["P3.1"])

    def test_a_replaced_file_is_one_document_and_each_edition_at_an_address_another(self):
        records = [file_copy("ofgem", 1, RATES, "Gas unit rate 5.93 pence", published_on="2026-11-25"),
                   file_copy("ofgem", 2, RATES, "Gas unit rate 6.12 pence", published_on=None),
                   file_copy("eia_steo", 3, STEO, "Henry Hub gas rate forecast", month="2026-11"),
                   file_copy("eia_steo", 4, STEO, "Henry Hub gas rate forecast revised", month="2026-12"),
                   file_copy("ofgem", 5, RATES + "2", "Gas unit rate for Scotland")]
        root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        save_corpus(root / "corpus.sqlite3", records)
        with closing(open_corpus(root / "corpus.sqlite3")) as db:
            self.assertEqual(SearchFilters().snapshot_ids(db), [2, 3, 4, 5])
            # The replacement has no date of its own. A search up to a day still finds the file.
            self.assertEqual(SearchFilters("ofgem", published_through="2026-12-01").snapshot_ids(db), [1, 5])

    def test_a_search_up_to_a_day_reads_the_copy_there_was_by_then(self):
        # EIA corrects an article under its first date. The archive held the new text from 10 September.
        self.index(copy("eia_news", 1, "eia_news:101", "Gas storage was 3,500 Bcf.", collected="2026-03-02"),
                   copy("eia_news", 2, "eia_news:101", "Gas storage was 3,900 Bcf.", collected="2026-09-10"),
                   copy("eia_news", 3, "eia_news:101", "Gas storage was 3,900 Bcf.", collected="2026-09-12"),
                   # Collected late, but nothing shows that it changed after its date.
                   copy("eia_news", 4, "eia_news:102", "Gas storage fell in the week."),
                   # First collected after an edit its publisher dates 1 August: no copy from before it exists.
                   copy("eia_news", 5, "eia_news:103", "Gas storage hit a record in July.", edited_on="2026-08-01"))
        for day, expected in (("2026-06-30", [1, 4]), ("2026-08-15", [1, 4, 5]), ("2026-09-10", [2, 4, 5]),
                              ("2026-12-31", [3, 4, 5])):
            with self.subTest(day):
                self.assertEqual(self.search("gas storage", SearchFilters(published_through=day)), (expected,) * 3)
        self.assertEqual(self.search("gas storage")[2], [3, 4, 5])
        index = SearchIndex("full", self.keywords, self.keywords, "passages", self.keywords)
        settings = {"investigator_index": index, "investigator_lookups": {"left": 2}, "investigator_cutoff": "2026-06-30"}
        hits = tools.search_archive.invoke({"query": "gas storage"}, config={"configurable": settings})["hits"]
        self.assertEqual(sorted(hit["ref"] for hit in hits), ["P1.1", "P4.1"])
        listed = tools.browse_catalog.invoke({"publisher": "eia_news"}, config={"configurable": settings})["documents"]
        self.assertEqual([document["ref"] for document in listed], ["P1.1", "P4.1"])

    def test_a_saved_explanation_outlives_an_edit_made_after_its_cutoff(self):
        first = copy("eia_news", 1, "eia_news:101", "Gas storage was 3,500 Bcf.", collected="2026-03-02")
        edited = copy("eia_news", 2, "eia_news:101", "Gas storage was 3,900 Bcf.", collected="2026-09-10")
        digests = []
        for records in ([first], [first, edited]):
            self.index(*records)
            index = SearchIndex("full", self.keywords, self.keywords, "passages", self.keywords)
            digests.append([document_set(index, day, None) for day in ("2026-06-30", "2026-12-31")])
        (before, later), (again, changed) = digests
        self.assertEqual(before, again)
        self.assertNotEqual(later, changed)

    def test_before_an_ons_correction_a_months_search_reads_the_version_it_replaced(self):
        bulletin = {"month": "2025-04", "published_on": "2025-05-21"}
        self.index(copy("ons", 1, "ons:april2025", "CPI rose by 3.4%", edited_on="2025-06-05", **bulletin),
                   copy("ons", 2, "ons:april2025:previous/v1", "CPI rose by 3.5%", **bulletin))
        april = {"source_id": "ons", "reference_months": ("2025-04",)}
        self.assertEqual(self.search("CPI rose", SearchFilters(**april, published_through="2025-06-04"))[2], [2])
        self.assertEqual(self.search("CPI rose", SearchFilters(**april, published_through="2025-06-05"))[2], [1])
        self.assertEqual(self.search("CPI rose", SearchFilters(**april))[2], [1])

    def test_the_versions_a_corrected_ons_bulletin_replaced_give_way_to_it(self):
        bulletin = "ons:april2025"
        records = [copy("ons", 1, bulletin, "CPI rose by 3.5%", month="2025-04", canonical_url=CPI),
                   copy("ons", 2, bulletin, "CPI rose by 3.4%", month="2025-04", canonical_url=CPI),
                   # The ONS moves the replaced versions to addresses of their own, collected after the correction.
                   copy("ons", 3, f"{bulletin}:previous/v2", "CPI rose by 3.6%", canonical_url=CPI + "/previous/v2"),
                   copy("ons", 4, f"{bulletin}:previous/v1", "CPI rose by 3.5%", canonical_url=CPI + "/previous/v1")]
        self.index(*records)
        self.assertEqual(self.search("CPI rose")[2], [2])
        self.assertEqual(self.search("CPI rose", SearchFilters(reference_months=("2025-04",)))[2], [2])
        # With only replaced versions in the index, the last of them is the newest there is.
        self.index(*records[2:])
        self.assertEqual(self.search("CPI rose")[2], [3])

    def test_a_replay_reads_the_copy_readers_had_in_place_of_every_later_one(self):
        self.index(*(copy("ons", n, "ons:april2025", f"CPI rose by 3.{n}%", month="2025-04") for n in (1, 2, 3)),
                   copy("ons", 4, "ons:may2025", "CPI rose by 3.8%", month="2025-05"))
        pairs = ((1, 2), (3, 2))
        self.assertEqual(self.search("CPI rose", SearchFilters(stand_ins=pairs))[2], [2, 4])
        # Also when the later copies are left out for their day: the replaced one's month still leads to the offered one.
        for limits in ({}, {"published_through": "2025-04-30"}):
            self.assertEqual(self.search("CPI rose", SearchFilters("ons", reference_months=("2025-04",),
                                                                   stand_ins=pairs, **limits))[2], [2])

    def test_older_copies_take_no_place_among_the_results_and_the_question_is_embedded_once(self):
        # Six older copies all match the question better than the other articles do.
        old = [copy("eia_news", n, "eia_news:101", "natural gas storage " * 5) for n in range(1, 7)]
        current = [copy("eia_news", 20, "eia_news:101", "natural gas storage " * 5),
                   *(copy("eia_news", n, f"eia_news:{n}", f"natural gas article number {n}") for n in range(21, 30))]
        self.index(*old, *current)
        for most in (hybrid.MOST_SPARE, 0):  # asking for spare results, or naming every passage to search
            with (self.subTest(most=most), patch.object(hybrid, "MOST_SPARE", most),
                  patch.object(self.collection, "query", wraps=self.collection.query) as asked):
                found = self.search("natural gas storage", candidates=5, limit=5)
                self.assertEqual([len(snapshots) for snapshots in found], [5, 5, 5])
                self.assertEqual([min(snapshots) for snapshots in found], [20, 20, 20])
                self.assertEqual(asked.call_count, 1)
                self.assertEqual("ids" in asked.call_args.kwargs, most == 0)
        ranks = [hit.vector_rank for hit in hybrid_search(self.collection, "natural gas storage", self.keywords,
                                                          candidates=5).vector]
        self.assertEqual(ranks, [1, 2, 3, 4, 5])

    def test_an_index_without_older_copies_is_searched_whole(self):
        self.index(copy("eia_news", 1, "eia_news:101", "Natural gas storage"),
                   copy("ons", 2, "ons:april2025", "Consumer prices"))
        self.assertIsNone(SearchFilters().snapshot_ids(self.db))
        with patch.object(self.collection, "query", wraps=self.collection.query) as asked:
            self.search("natural gas")
        self.assertEqual({"n_results", "query_texts", "include"}, set(asked.call_args.kwargs))


class ExportTests(unittest.TestCase):
    """What the export records of each copy, in the releases table alone, so that no passage has to be embedded again."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.root / "archive.sqlite3"
        self.db = self.enterContext(closing(sqlite3.connect(self.archive)))
        prepare_database(self.db)

    def save(self, source, document, text, *, url="https://example.org/1", published="2025-05-21", updated=None,
             kind="article", title="Gas", notices=(), **metadata):
        document = {"source": source, "url": url, "title": title, "published_on": published, "paragraphs": [text],
                    "tables": [], "correction_notices": [{"date_as_displayed": day} for day in notices],
                    "metadata": {"document_id": document, "document_type": kind, "published_at": None,
                                 "published_at_source": None, "updated_at": updated, **metadata}}
        store_article(self.db, document, b"<html>", retrieved_at="2026-11-19T03:30:00+00:00")

    def export(self):
        corpus = self.root / "corpus.sqlite3"
        export_corpus(self.archive, corpus, tiktoken.encoding_for_model(MODEL))
        return self.enterContext(closing(open_corpus(corpus)))

    def test_the_day_a_publisher_edited_a_copy_is_recorded(self):
        self.save("eia_news", "eia_news:1", "Gas fell.")
        self.save("desnz", "desnz:2", "Gas fell.", updated="2025-08-14T17:12:00+00:00")
        self.save("ons", "ons:april2025", "CPI rose by 3.4%.", notices=["5 June 2025 07:00", "3 June 2025 09:30"])
        self.save("ons", "ons:may2025", "CPI rose by 3.4%.", notices=["Correction"])  # some day before its collection
        self.save("eia_news", "eia_news:5", "Gas fell. This article was updated on June 2, 2025, to correct a figure.")
        self.save("eia_news", "eia_news:6", "Gas fell. This article was corrected to give the right figure.")
        db = self.export()
        self.assertEqual([day for day, in db.execute("SELECT edited_on FROM releases ORDER BY snapshot_id")],
                         [None, "2025-08-14", "2025-06-05", "2026-11-19", "2025-06-02", "2026-11-19"])
        self.assertNotIn("edited_on", " ".join(meta for meta, in db.execute("SELECT metadata FROM passages")))
        self.assertEqual(SearchFilters(published_through="2025-06-04").snapshot_ids(db), [1, 5])

    def test_a_version_an_ons_bulletin_replaced_is_tagged_with_its_month_in_the_releases_alone(self):
        bulletin = {"kind": "statistical_bulletin", "title": "Consumer price inflation, UK: April 2025", "release_url": CPI}
        self.save("ons", "ons:april2025", "CPI rose by 3.4%.", url=CPI, notices=["5 June 2025 07:00"], **bulletin)
        self.save("ons", "ons:april2025:previous/v1", "CPI rose by 3.5%.", url=CPI + "/previous/v1", **bulletin)
        db = self.export()
        self.assertEqual(db.execute("SELECT reference_period FROM releases ORDER BY snapshot_id").fetchall(),
                         [("2025-04",), ("2025-04",)])
        texts = [text for text, in db.execute("SELECT text FROM passages ORDER BY position")]
        self.assertIn("reports on April 2025", texts[0])
        self.assertIn("published 21 May 2025", texts[1])  # as before, so its passages stay as they were embedded
        april = SearchFilters(reference_months=("2025-04",))
        self.assertEqual(april.snapshot_ids(db), [1])

    def test_a_document_keeps_its_tags_when_its_last_passages_are_a_pdfs_tables(self):
        self.save("fed", "fed:fomcminutes20241218.htm", "The Committee discussed inflation.", published="2025-01-08",
                  title="Minutes of the Federal Open Market Committee — 2024-12-18", updated="2025-02-01T09:00:00Z",
                  url="https://www.federalreserve.gov/monetarypolicy/fomcminutes20241218.htm",
                  pdf_text_version="1", pdf_pages=["The Committee discussed inflation."], source_sha256="aa")
        with self.db:
            self.db.execute("INSERT INTO pdf_table_pages VALUES ('aa', 1, ?, ?, '[]')",
                            (EXTRACTOR, json.dumps([{"table": 1, "row": 1, "text": "Rate | 4.5"}])))
        db = self.export()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM passages").fetchone(), (2,))
        self.assertEqual(db.execute("SELECT reference_period, edited_on FROM releases").fetchall(),
                         [("2024-12", "2025-02-01")])


if __name__ == "__main__":
    unittest.main()
