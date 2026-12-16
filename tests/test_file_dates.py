"""Undated files get a publication date at export: an Ofgem attachment takes its announcement's date, a BLS or ONS
series download its collection day. Passage IDs and text stay as they were."""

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

OFGEM = "https://www.ofgem.gov.uk"


def document(source, url, title, published_on, paragraph, document_type, sha256=None, **extra):
    return {"source": source, "title": title, "url": url, "published_on": published_on, "paragraphs": [paragraph],
            "tables": [], "visuals": [], "links": [], **extra,
            "metadata": {"document_id": f"{source}:{url}", "document_type": document_type, "byline": None,
                         "authors": [], "publisher_tags": [], "language": "en", "published_at": None,
                         "published_at_source": None, "updated_at": None, "publisher_document_type": None,
                         "raw_media_type": "text/html", **({"source_sha256": sha256} if sha256 else {})}}


def asset(db, source, kind, url, sha256, retrieved_at, **metadata):
    with db:
        db.execute("INSERT INTO source_assets VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (source, kind, url, sha256, f"data/{sha256}", retrieved_at, json.dumps(metadata)))


class FileDateExportTests(unittest.TestCase):
    def setUp(self):
        """An Ofgem announcement and its undated cap tables, an undated BLS series download, and an undated file
        nothing dates."""
        self.encoding = tiktoken.encoding_for_model(embeddings.MODEL)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        prepare_database(self.db)
        quarter = {"effective_from": "2026-10-01", "effective_through": "2026-12-31"}
        for doc in (
            document("ofgem", f"{OFGEM}/news/changes-energy-price-cap-between-1-october-and-31-december-2026",
                     "Changes to energy price cap", "2026-08-26", "The cap rises in October.", "cap_announcement",
                     **quarter),
            document("ofgem", f"{OFGEM}/sites/default/files/2026-08/17a-PDF-Cap-Tables.pdf",
                     "Energy price cap levels: 1 October to 31 December 2026", None, "Electricity 26.32p per kWh.",
                     "source_file", "cap-tables"),
            document("bls", "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0", "CUUR0000SA0", None,
                     "CPI-U all items 2026 October 324.1.", "source_file", "cpi-series"),
            document("ofgem", f"{OFGEM}/sites/default/files/2026-08/notes.pdf", "Notes", None, "Notes.",
                     "source_file", "unregistered"),
            document("ofgem", f"{OFGEM}/sites/default/files/2026-09/Summary-of-changes-revised.pdf",
                     "Summary of changes (revised)", None, "Revised figures.", "source_file", "revised-summary"),
        ):
            store_article(self.db, doc, b"<html></html>")
        asset(self.db, "ofgem", "pdf", f"{OFGEM}/sites/default/files/2026-08/17a-PDF-Cap-Tables.pdf", "cap-tables",
              "2026-11-19T19:45:38+00:00", **quarter)
        asset(self.db, "bls", "index_series", "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0",
              "cpi-series", "2026-11-19T19:43:34+00:00")
        asset(self.db, "ofgem", "pdf", f"{OFGEM}/sites/default/files/2026-09/Summary-of-changes-revised.pdf",
              "revised-summary", "2026-11-19T19:45:39+00:00", **quarter)

    def export(self, name):
        corpus = self.tmp / name
        save_corpus(corpus, export.passages(self.db, self.encoding))
        with closing(open_corpus(corpus)) as saved:
            rows = saved.execute("SELECT position, id, text, snapshot_id, metadata FROM passages").fetchall()
            dates = dict(saved.execute("SELECT snapshot_id, published_on FROM releases"))
            before_october = SearchFilters(published_through="2026-09-30").snapshot_ids(saved)
        return rows, dates, before_october

    def test_an_attachment_takes_its_announcements_date_and_a_series_its_collection_day(self):
        _, dates, before_october = self.export("dated.sqlite3")
        self.assertEqual(dates, {1: "2026-08-26", 2: "2026-08-26", 3: "2026-11-19", 4: None, 5: "2026-09-30"})
        self.assertEqual(sorted(before_october), [1, 2, 5])

    def test_a_file_uploaded_after_its_announcement_month_is_dated_no_earlier_than_its_upload_month(self):
        # A revised file in a later upload folder was not there on the announcement day; the last day of its folder's
        # month is the earliest date a cutoff can be sure it existed.
        _, dates, _ = self.export("dated.sqlite3")
        self.assertEqual(dates[5], "2026-09-30")
        with closing(open_corpus(self.tmp / "dated.sqlite3")) as saved:
            self.assertNotIn(5, SearchFilters(published_through="2026-09-29").snapshot_ids(saved))

    def test_the_date_the_collector_recorded_with_a_file_comes_first(self):
        asset(self.db, "ofgem", "pdf", f"{OFGEM}/sites/default/files/2026-08/notes.pdf", "unregistered",
              "2026-11-19T19:45:39+00:00", effective_from="2027-01-01", published_on="2026-08-27")
        _, dates, _ = self.export("dated.sqlite3")
        self.assertEqual(dates[4], "2026-08-27")

    def test_only_the_dates_change(self):
        rows, _, _ = self.export("dated.sqlite3")
        with patch.object(export, "file_dates", lambda db: {}):
            undated, dates, _ = self.export("undated.sqlite3")
        self.assertEqual(dates, {1: "2026-08-26", 2: None, 3: None, 4: None, 5: None})
        # Positions, IDs, text and snapshots are byte-identical; the metadata gains only the date.
        self.assertEqual([row[:4] for row in rows], [row[:4] for row in undated])
        for dated, plain in zip(rows, undated):
            gained = json.loads(dated[4]).items() - json.loads(plain[4]).items()
            self.assertLessEqual({key for key, _ in gained}, {"published_on"})
        self.assertNotIn("published 26 August", rows[1][2])


if __name__ == "__main__":
    unittest.main()
