from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from scripts.cards.new_today import new_today_cards, write_new_today
from scripts.ingestion.common import document
from scripts.ingestion.storage import prepare_database, store_article

MONDAY_RUN = {"version": "daily-20261214T033000Z", "day": "2026-12-14", "status": "succeeded",
              "started_at": "2026-12-14T03:30:00+00:00", "ended_at": "2026-12-14T04:10:00+00:00"}
TUESDAY_RUN = {"version": "daily-20261215T033000Z", "day": "2026-12-15", "status": "succeeded",
               "started_at": "2026-12-15T03:30:00+00:00", "ended_at": "2026-12-15T04:05:00+00:00"}


class NewTodayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.archive = self.tmp / "archive.sqlite3"
        self.records = self.tmp / "daily-runs"
        self.records.mkdir()
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)

    def collect(self, source, slug, title, day, retrieved_at, text="Text."):
        doc = document(source, f"https://example.org/{slug}", title, day, "article")
        doc["paragraphs"] = [text]
        with closing(sqlite3.connect(self.archive)) as db:
            store_article(db, doc, b"html", retrieved_at=retrieved_at)
            return db.execute("SELECT max(id), content_hash FROM snapshots").fetchone()

    def summarize(self, snapshot, summary):
        with closing(sqlite3.connect(self.archive)) as db, db:
            db.execute("INSERT INTO document_summaries VALUES (?, ?, 'model', ?, 'stamp')", (*snapshot, summary))

    def record(self, run, **changes):
        run = dict(run, **changes)
        (self.records / f"{run['version']}.json").write_text(json.dumps(run))

    def cards(self):
        return new_today_cards(self.archive, self.records)

    def test_documents_the_latest_run_collected_grouped_by_publisher(self):
        self.collect("eia_news", "old", "Old article", date(2026, 12, 12), "2026-12-14T03:40:00+00:00")
        gas = self.collect("eia_news", "gas", "Gas storage rose", date(2026, 12, 14), "2026-12-15T03:41:00+00:00")
        self.summarize(gas, "Working gas in storage rose 3% in the week.")
        self.collect("fed", "minutes", "Minutes of the FOMC", date(2026, 12, 15), "2026-12-15T03:50:00+00:00")
        self.record(MONDAY_RUN)
        self.record(TUESDAY_RUN)
        cards = self.cards()
        self.assertEqual((cards["run"], cards["day"]), ("daily-20261215T033000Z", "2026-12-15"))
        self.assertEqual(cards["publishers"], [
            {"source_id": "eia_news", "publisher": "EIA · Today in Energy",
             "credit": "Source: U.S. Energy Information Administration (EIA)",
             "documents": [{"title": "Gas storage rose", "published_on": "2026-12-14",
                            "url": "https://example.org/gas",
                            "summary": "Working gas in storage rose 3% in the week."}]},
            {"source_id": "fed", "publisher": "Federal Reserve Board",
             "credit": "Source: Board of Governors of the Federal Reserve System",
             "documents": [{"title": "Minutes of the FOMC", "published_on": "2026-12-15",
                            "url": "https://example.org/minutes"}]}])

    def test_nothing_appears_from_a_failed_run(self):
        self.collect("eia_news", "monday", "Monday article", date(2026, 12, 13), "2026-12-14T03:40:00+00:00")
        self.collect("eia_news", "tuesday", "Tuesday article", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.record(MONDAY_RUN)
        self.record(TUESDAY_RUN, status="failed")
        cards = self.cards()
        # The failed run's article is not served yet, so the cards stay Monday's.
        self.assertEqual(cards["run"], "daily-20261214T033000Z")
        self.assertEqual([d["title"] for group in cards["publishers"] for d in group["documents"]], ["Monday article"])

    def test_a_failed_runs_documents_appear_with_the_next_successful_run(self):
        self.collect("eia_news", "tuesday", "Tuesday article", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.collect("eia_news", "wednesday", "Wednesday article", date(2026, 12, 15), "2026-12-16T03:40:00+00:00")
        self.record(MONDAY_RUN)
        self.record(TUESDAY_RUN, status="failed")
        self.record(TUESDAY_RUN, version="daily-20261216T033000Z", day="2026-12-16",
                    started_at="2026-12-16T03:30:00+00:00", ended_at="2026-12-16T04:00:00+00:00")
        cards = self.cards()
        self.assertEqual(cards["run"], "daily-20261216T033000Z")
        self.assertEqual([d["title"] for group in cards["publishers"] for d in group["documents"]],
                         ["Wednesday article", "Tuesday article"])

    def test_the_first_successful_run_counts_only_what_it_collected(self):
        # The archive already held its backfill before the server's first run; that is not new today.
        self.collect("eia_news", "backfill", "Backfilled article", date(2025, 3, 1), "2026-11-19T10:00:00+00:00")
        self.collect("eia_news", "gas", "Gas", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.record(TUESDAY_RUN)
        self.assertEqual([d["title"] for group in self.cards()["publishers"] for d in group["documents"]], ["Gas"])

    def test_no_cards_before_any_run_has_succeeded(self):
        self.collect("eia_news", "gas", "Gas", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.record(TUESDAY_RUN, status="capped")
        self.assertEqual(self.cards(), {"run": None, "day": None, "publishers": []})

    def test_a_revision_of_an_older_document_is_not_new_but_a_document_the_mac_added_is(self):
        self.collect("eia_news", "gas", "Gas", date(2026, 12, 10), "2026-12-11T03:40:00+00:00")
        self.collect("eia_news", "gas", "Gas (corrected)", date(2026, 12, 10), "2026-12-15T03:40:00+00:00",
                     text="Corrected text.")
        # Saved by a Mac refresh in the afternoon between the two runs.
        self.collect("eia_steo", "dec26.pdf", "Short-Term Energy Outlook, December 2026", date(2026, 12, 9),
                     "2026-12-14T15:00:00+00:00")
        self.record(MONDAY_RUN)
        self.record(TUESDAY_RUN)
        self.assertEqual([(group["source_id"], [d["title"] for d in group["documents"]])
                          for group in self.cards()["publishers"]],
                         [("eia_steo", ["Short-Term Energy Outlook, December 2026"])])

    def test_publishers_left_out_of_the_public_index_never_appear(self):
        self.collect("boe", "minutes", "Monetary Policy Summary", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.collect("guardian", "story", "Energy story", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.record(TUESDAY_RUN)
        self.assertEqual(self.cards()["publishers"], [])

    def test_sources_kept_out_of_search_never_appear(self):
        # BEA's saved PCE table would otherwise be a card titled "T20804" linking to BEA's API address.
        self.collect("bea", "api-data", "T20804", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.collect("fed", "minutes", "Minutes of the FOMC", date(2026, 12, 15), "2026-12-15T03:50:00+00:00")
        self.record(TUESDAY_RUN)
        self.assertEqual([group["source_id"] for group in self.cards()["publishers"]], ["fed"])

    def test_only_eia_news_carries_a_summary_and_only_for_unchanged_content(self):
        gas = self.collect("eia_news", "gas", "Gas", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.summarize((gas[0], "an older content hash"), "Stale summary.")
        fed = self.collect("fed", "minutes", "Minutes", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.summarize(fed, "Fed summary.")
        self.record(TUESDAY_RUN)
        documents = [d for group in self.cards()["publishers"] for d in group["documents"]]
        self.assertEqual([sorted(d) for d in documents], [["published_on", "title", "url"]] * 2)

    def test_the_cards_file_holds_the_cards(self):
        self.collect("eia_news", "gas", "Gas", date(2026, 12, 14), "2026-12-15T03:40:00+00:00")
        self.record(TUESDAY_RUN)
        out = self.tmp / "bundle" / "new-today.json"
        write_new_today(self.archive, self.records, out)
        self.assertEqual(json.loads(out.read_text()), self.cards())
        self.assertEqual(list(out.parent.iterdir()), [out])

    def test_a_partial_run_served_its_index_so_it_counts_as_the_latest_run(self):
        self.collect("fed", "minutes", "Minutes of the FOMC", date(2026, 12, 15), "2026-12-15T03:50:00+00:00")
        self.record(MONDAY_RUN)
        self.record(TUESDAY_RUN, status="partial")
        cards = self.cards()
        self.assertEqual(cards["run"], "daily-20261215T033000Z")
        self.assertEqual([d["title"] for p in cards["publishers"] for d in p["documents"]], ["Minutes of the FOMC"])


if __name__ == "__main__":
    unittest.main()
