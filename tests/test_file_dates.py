"""Undated files get a publication date at export, best evidence first: the date an Ofgem file states (a letter's
date, a workbook's latest version), the date the collector recorded with it, its cap period's announcement; a BLS or
ONS series download takes its collection day. Passage IDs and text stay as they were."""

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
from scripts.sources.file_dates import stated_date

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


LETTER = "To all market participants and interested parties Email: retailpriceregulation@ofgem.gov.uk\nDate: {}"
VERSIONS = ["A=Version | B=Date | C=Changes", "B=v1.29 | C=2026-02-25 00:00:00 | D=Cap period 16a.",
            "B=v1.30 | C=2026-05-27 00:00:00 | D=Cap period 16b."]


class FileDateExportTests(unittest.TestCase):
    def setUp(self):
        """One cap period's files, modelled on the archive's July to September 2026 ones: the announcement, cap tables
        that state no date, a rates model whose version log dates its release, the original summary letter (27 May) and
        the republished one under revised consumption values (1 July), both in the June upload folder; plus a BLS
        series download and an Ofgem file nothing dates."""
        self.encoding = tiktoken.encoding_for_model(embeddings.MODEL)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.row_factory = sqlite3.Row
        prepare_database(self.db)
        quarter = {"effective_from": "2026-07-01", "effective_through": "2026-09-30"}
        files = f"{OFGEM}/sites/default/files"
        documents = [
            ("ofgem", f"{OFGEM}/news/changes-energy-price-cap-between-1-july-and-30-september-2026", "2026-05-27",
             ["The cap rises in July."], "cap_announcement", None),
            ("ofgem", f"{files}/2026-05/Energy-price-cap-levels.pdf", None, ["Electricity 26.32p per kWh."],
             "source_file", "cap-tables"),
            ("ofgem", f"{files}/2026-05/Default-tariff-cap-level-v1.30.xlsx", None, [*VERSIONS, "B=Gas | C=7.97"],
             "source_file", "rates-model"),
            ("ofgem", f"{files}/2026-06/Summary-of-changes.pdf", None, [LETTER.format("27 May 2026"), "Changes."],
             "source_file", "summary"),
            ("ofgem", f"{files}/2026-06/Summary-of-changes-revised-TDCV.pdf", None,
             [LETTER.format("1 July 2026"), "This letter is published in addition to the letter published on 27 May "
              "2026."], "source_file", "revised-summary"),
            ("bls", "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0", None, ["CPI-U October 324.1."],
             "source_file", "cpi-series"),
            ("ofgem", f"{files}/2026-06/notes.pdf", None, ["Notes."], "source_file", "unregistered"),
        ]
        for source, url, day, paragraphs, kind, digest in documents:
            doc = document(source, url, url.rsplit("/", 1)[1], day, "", kind, digest,
                           **(quarter if kind == "cap_announcement" else {}))
            store_article(self.db, {**doc, "paragraphs": paragraphs}, b"<html></html>")
            if digest and source == "ofgem" and digest != "unregistered":
                asset(self.db, "ofgem", "pdf", url, digest, "2026-11-19T19:45:38+00:00", **quarter)
        asset(self.db, "bls", "index_series", "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0",
              "cpi-series", "2026-11-19T19:43:34+00:00")

    def export(self, name):
        corpus = self.tmp / name
        save_corpus(corpus, export.passages(self.db, self.encoding))
        with closing(open_corpus(corpus)) as saved:
            rows = saved.execute("SELECT position, id, text, snapshot_id, metadata FROM passages").fetchall()
            dates = dict(saved.execute("SELECT snapshot_id, published_on FROM releases"))
            by_june = SearchFilters(published_through="2026-06-30").snapshot_ids(saved)
        return rows, dates, by_june

    def test_each_file_takes_the_best_date_it_has(self):
        _, dates, _ = self.export("dated.sqlite3")
        self.assertEqual(dates, {
            1: "2026-05-27",  # the announcement's own date
            2: "2026-05-27",  # cap tables state none: the announcement of their cap period
            3: "2026-05-27",  # the rates model's latest dated version
            4: "2026-05-27",  # the letter's own date, though it sits in the June folder
            5: "2026-07-01",  # the republished letter's own date, not the announcement's
            6: "2026-11-19",  # a series download: its collection day
            7: None})         # nothing dates it, so a cutoff leaves it out

    def test_a_cutoff_before_a_republication_does_not_see_it(self):
        _, _, by_june = self.export("dated.sqlite3")
        self.assertEqual(sorted(by_june), [1, 2, 3, 4])

    def test_the_date_the_collector_recorded_comes_before_the_cap_periods_announcement(self):
        asset(self.db, "ofgem", "pdf", f"{OFGEM}/sites/default/files/2026-06/notes.pdf", "unregistered",
              "2026-11-19T19:45:39+00:00", effective_from="2027-01-01", published_on="2026-06-02")
        _, dates, _ = self.export("dated.sqlite3")
        self.assertEqual(dates[7], "2026-06-02")

    def test_a_file_found_after_its_announcement_takes_the_day_it_was_collected(self):
        # The nightly collector records announced_on, not published_on, for a file linked after the announcement or
        # replaced at its URL: it may not have been public on announcement day, so the announcement cannot date it.
        asset(self.db, "ofgem", "pdf", f"{OFGEM}/sites/default/files/2026-06/notes.pdf", "unregistered",
              "2026-11-19T19:45:39+00:00", effective_from="2026-07-01", effective_through="2026-09-30",
              announced_on="2026-05-27")
        _, dates, by_june = self.export("dated.sqlite3")
        self.assertEqual(dates[7], "2026-11-19")
        self.assertNotIn(7, by_june)

    def test_only_the_dates_change(self):
        rows, _, _ = self.export("dated.sqlite3")
        with patch.object(export, "file_date", lambda doc, dates: None):
            undated, dates, _ = self.export("undated.sqlite3")
        self.assertEqual(dates, {1: "2026-05-27", 2: None, 3: None, 4: None, 5: None, 6: None, 7: None})
        # Positions, IDs, text and snapshots are byte-identical; the metadata gains only the date.
        self.assertEqual([row[:4] for row in rows], [row[:4] for row in undated])
        for dated, plain in zip(rows, undated):
            gained = json.loads(dated[4]).items() - json.loads(plain[4]).items()
            self.assertLessEqual({key for key, _ in gained}, {"published_on"})
        self.assertNotIn("published 1 July", str(rows))


class StatedDateTests(unittest.TestCase):
    def test_a_letter_date_with_or_without_a_comma(self):
        for line, day in ((LETTER.format("21 November, 2025"), "2025-11-21"), (LETTER.format("1 July 2026"), "2026-07-01")):
            with self.subTest(line=line):
                self.assertEqual(stated_date({"source": "ofgem", "paragraphs": [line]}), day)

    def test_a_workbook_version_log_gives_its_latest_version(self):
        self.assertEqual(stated_date({"source": "ofgem", "paragraphs": VERSIONS}), "2026-05-27")

    def test_dates_inside_the_text_are_not_publication_dates(self):
        text = ["The cap applies from 1 July 2026, as announced on 27 May 2026."]
        self.assertIsNone(stated_date({"source": "ofgem", "paragraphs": text}))
        self.assertIsNone(stated_date({"source": "eia_news", "paragraphs": [LETTER.format("1 July 2026")]}))

    def test_a_date_label_inside_the_text_is_not_the_letters_date(self):
        text = ["The new rates apply from the Effective Date: 1 October 2026.", LETTER.format("26 August 2026")]
        self.assertEqual(stated_date({"source": "ofgem", "paragraphs": text}), "2026-08-26")


if __name__ == "__main__":
    unittest.main()
