from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import tiktoken

from scripts.indexing import embeddings, export
from scripts.ingestion.storage import prepare_database, store_article
from scripts.retrieval.corpus import SearchFilters, open_corpus, save_corpus
from scripts.sources.meetings import MEETING_FAMILY, meeting_metadata

FED = "https://www.federalreserve.gov"
BOE = "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes"


def doc(source, title, url, **extra):
    return {"source": source, "title": title, "url": url, **extra}


def tags(month):
    return {"release_family": MEETING_FAMILY, "reference_period": month}


class MeetingMonthTests(unittest.TestCase):
    def test_fed_documents_take_the_meeting_month_whenever_they_were_published(self):
        minutes = doc("fed", "Minutes of the Federal Open Market Committee — 2024-12-18",
                      f"{FED}/monetarypolicy/fomcminutes20241218.htm", published_on="2025-01-08")
        self.assertEqual(meeting_metadata(minutes), tags("2024-12"))
        statement = doc("fed", "FOMC policy statement — 2025-01-29", f"{FED}/newsevents/pressreleases/monetary20250129a.htm")
        self.assertEqual(meeting_metadata(statement), tags("2025-01"))
        projections = doc("fed", "FOMC economic projections — 2025-03-19", f"{FED}/monetarypolicy/fomcprojtabl20250319.htm")
        self.assertEqual(meeting_metadata(projections), tags("2025-03"))
        # The collector's meeting day alone is enough, and it must agree with the title and URL.
        self.assertEqual(meeting_metadata(dict(minutes, meeting_ended_on="2024-12-18")), tags("2024-12"))
        self.assertEqual(meeting_metadata(dict(minutes, meeting_ended_on="2025-01-08")), {})

    def test_bank_of_england_documents_take_the_month_in_their_title_and_url(self):
        short = doc("boe", "Bank Rate reduced to 4.5% - February 2025", f"{BOE}/2025/february-2025")
        self.assertEqual(meeting_metadata(short), tags("2025-02"))
        long = doc("boe", "Bank rate increased to 4% - November 2026 Monetary Policy Summary and Minutes",
                   f"{BOE}/2026/november-2026")
        self.assertEqual(meeting_metadata(long), tags("2026-11"))

    def test_disagreeing_unknown_or_other_documents_stay_untagged(self):
        self.assertEqual(meeting_metadata(doc("boe", "Bank Rate maintained at 4% - May 2025", f"{BOE}/2025/june-2025")), {})
        self.assertEqual(meeting_metadata(doc("boe", "Inflation Report", f"{BOE}/2025/may-2025-report")), {})
        self.assertEqual(meeting_metadata(doc("fed", "Beige Book", f"{FED}/monetarypolicy/beigebook202501.htm")), {})
        self.assertEqual(meeting_metadata(doc("ons", "Bank Rate maintained at 4% - May 2025", f"{BOE}/2025/may-2025")), {})


def meeting_document(source, document_id, title, url, published_on, paragraph):
    return {"source": source, "title": title, "url": url, "published_on": published_on, "paragraphs": [paragraph],
            "tables": [], "visuals": [], "links": [],
            "metadata": {"document_id": document_id, "document_type": "meeting", "byline": None, "authors": [],
                         "publisher_tags": [], "language": "en", "published_at": None, "published_at_source": None,
                         "updated_at": None, "publisher_document_type": None, "raw_media_type": "text/html"}}


class MeetingExportTests(unittest.TestCase):
    def setUp(self):
        """An archive of a December meeting's Fed minutes, published in January, and a BoE summary."""
        self.encoding = tiktoken.encoding_for_model(embeddings.MODEL)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        prepare_database(self.db)
        for document in (
            meeting_document("fed", "fed:fomcminutes20241218.htm", "Minutes of the Federal Open Market Committee — 2024-12-18",
                             f"{FED}/monetarypolicy/fomcminutes20241218.htm", "2025-01-08", "The Committee discussed inflation."),
            meeting_document("boe", "boe:march-2025", "Bank Rate maintained at 4.5% - March 2025",
                             f"{BOE}/2025/march-2025", "2025-03-20", "The MPC voted to maintain Bank Rate."),
        ):
            store_article(self.db, document, b"<html></html>")

    def export(self, name):
        corpus = self.tmp / name
        save_corpus(corpus, export.passages(self.db, self.encoding))
        with closing(open_corpus(corpus)) as saved:
            rows = saved.execute("SELECT position, id, text, snapshot_id, metadata FROM passages").fetchall()
            releases = saved.execute("SELECT snapshot_id, source_id, release_family, reference_period FROM releases "
                                     "ORDER BY snapshot_id").fetchall()
            months = SearchFilters(reference_months=("2024-12",)).snapshot_ids(saved)
        return rows, releases, months

    def test_export_tags_meetings_in_the_releases_table_and_leaves_passages_unchanged(self):
        rows, releases, months = self.export("tagged.sqlite3")
        self.assertEqual(releases, [(1, "fed", MEETING_FAMILY, "2024-12"), (2, "boe", MEETING_FAMILY, "2025-03")])
        self.assertEqual(months, [1])
        with patch.object(export, "meeting_metadata", lambda _: {}):
            untagged_rows, untagged_releases, _ = self.export("untagged.sqlite3")
        self.assertEqual(untagged_releases, [(1, "fed", None, None), (2, "boe", None, None)])
        # Positions, IDs, text, snapshots and the metadata JSON are byte-identical with and without the tags.
        self.assertEqual(rows, untagged_rows)
        self.assertEqual(len(rows), 2)
        self.assertNotIn("reports on", rows[0][2])
        self.assertNotIn("reference_period", json.loads(rows[0][4]))
