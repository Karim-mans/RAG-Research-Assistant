"""Bank of England Database series, parsed from CSV downloads saved on 2026-12-14 (tests/fixtures/collectors/)."""

from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import tiktoken

from scripts.indexing import embeddings, export
from scripts.ingestion.collectors import boe_database
from scripts.ingestion.common import Collection
from scripts.ingestion.storage import prepare_database
from scripts.retrieval.keyword import search_bm25
from scripts.sources.registry import LicenceError, check_server_source, public_publishers
from tests.offline_search import passage, tiny_index


SAMPLES = Path(__file__).parent / "fixtures" / "collectors" / "boe_database"
ROOT = Path(__file__).resolve().parents[1]
SINCE, UNTIL = date(2025, 1, 1), date(2026, 12, 14)


def saved_downloads(requested=None):
    """Serve each series' saved CSV for the URL the collector builds, and refuse any other URL."""
    pages = {boe_database.series_url(code, SINCE, UNTIL): SAMPLES / f"{code}.csv" for code in boe_database.SERIES}

    def read(url):
        if requested is not None:
            requested.append(url)
        if url not in pages:
            raise AssertionError(f"No saved sample download for {url}")
        return pages[url].read_bytes()
    return read


def collected(db, read=None, since=SINCE):
    with tempfile.TemporaryDirectory() as tmp:
        run = Collection(db, Path(tmp), since, UNTIL, read or saved_downloads())
        boe_database.collect(run)
    return run


class BankOfEnglandDatabaseTests(unittest.TestCase):
    def test_bank_rate_is_saved_as_the_dates_it_changed_one_document_a_year(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            collected(db)
            doc = json.loads(db.execute("SELECT document_json FROM snapshots WHERE "
                                        "document_json->>'$.metadata.document_id'='boe_database:IUDBEDR:2025'").fetchone()[0])
        self.assertEqual(doc["published_on"], "2026-12-14")
        self.assertEqual(doc["tables"][0]["caption"], "Official Bank Rate (IUDBEDR), per cent")
        rows = [[cell["text"] for cell in row] for row in doc["tables"][0]["rows"]]
        # The first business day of 2025, then the four cuts of 2025 (February, May, August, December).
        self.assertEqual(rows[:3], [["Date", "Per cent"], ["02 Jan 2025", "4.75"], ["06 Feb 2025", "4.5"]])
        self.assertEqual(len(rows), 6)

    def test_monthly_series_keep_every_month(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            run = collected(db)
            documents = dict(db.execute("""SELECT document_json->>'$.metadata.document_id',
                                                  json_array_length(document_json, '$.tables[0].rows') FROM snapshots"""))
        self.assertEqual(len(documents), 2 * len(boe_database.SERIES))
        self.assertEqual(documents["boe_database:IUMBV34:2025"], 13)
        self.assertEqual(documents["boe_database:IUMBV34:2026"], 12)  # January to November
        self.assertEqual((run.processed, run.added), (14, 14))

    def test_a_second_run_with_unchanged_data_saves_nothing(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            collected(db)
            later = collected(db)
            self.assertEqual(later.added, 0)
            self.assertEqual(db.execute("SELECT count(*) FROM snapshots").fetchone()[0], 14)

    def test_a_run_early_in_the_year_reads_last_year_again_for_late_monthly_values(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            collected(db, since=date(2026, 2, 1))
            years = {row[0] for row in db.execute("SELECT document_json->>'$.metadata.document_id' FROM snapshots")}
        self.assertIn("boe_database:IUMBV34:2025", years)
        requested = []
        with closing(sqlite3.connect(":memory:")) as db, self.assertRaises(AssertionError):
            prepare_database(db)
            collected(db, saved_downloads(requested), since=date(2026, 6, 1))
        self.assertIn("Datefrom=01/Jan/2026&", requested[0])

    def test_exchange_rates_and_crown_dependency_data_are_refused(self):
        requested = []
        with self.assertRaisesRegex(boe_database.ThirdPartySeries, "XUDLUSS"):
            boe_database.download(saved_downloads(requested), "XUDLUSS", SINCE, UNTIL)
        self.assertEqual(requested, [])  # refused before downloading
        jersey = (b"SERIES,DESCRIPTION\r\nRPMZ1AB,Jersey monetary financial institutions' sterling deposits\r\n\r\n"
                  b"DATE,RPMZ1AB\r\n31 Jan 2025,1.5\r\n")
        with self.assertRaisesRegex(boe_database.ThirdPartySeries, "Jersey"):
            boe_database.download(lambda url: jersey, "RPMZ1AB", SINCE, UNTIL)

    def test_an_error_page_instead_of_a_download_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "not a Bank of England Database download"):
            boe_database.download(lambda url: b"<!DOCTYPE html><title>Sorry</title>", "IUDBEDR", SINCE, UNTIL)

    def test_a_search_for_bank_rate_finds_its_series_passage(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            collected(db)
            records = list(export.passages(db, tiktoken.encoding_for_model(embeddings.MODEL)))
        decoy = passage("eia_news", 99, 1, "Refinery runs rose as crude oil prices fell in December.")
        with tempfile.TemporaryDirectory() as tmp:
            keywords, _ = tiny_index(Path(tmp), [*records, decoy])
            hits = search_bm25("What is the official Bank Rate?", k=3, index_path=keywords)
        self.assertTrue(hits)
        self.assertEqual(hits[0].metadata["source_id"], "boe_database")
        self.assertIn("Official Bank Rate", hits[0].text)
        self.assertEqual(hits[0].metadata["evidence_type"], "html_table")


class RegistryTests(unittest.TestCase):
    def test_the_database_passes_the_licence_gate_while_the_minutes_do_not(self):
        registry = ROOT / "sources.json"
        self.assertIn("boe_database", public_publishers(registry))
        self.assertNotIn("boe", public_publishers(registry))
        check_server_source("boe_database", registry)
        with self.assertRaises(LicenceError):
            check_server_source("boe", registry)
        entry = next(s for s in json.loads(registry.read_text())["sources"] if s["id"] == "boe_database")
        self.assertEqual(entry["licence"], "Open Government Licence v3.0")
        self.assertIn("SONIA", entry["credit"])
