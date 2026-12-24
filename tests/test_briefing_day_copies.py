"""A replayed test day goes by one rule for which copy of a document readers had: what its list offers, its research can
find, and what neither may use is never graded as a story the briefing missed."""

from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest

import tiktoken

from evals.briefing import copies, replay, run
from evals.briefing.demo import save_copy
from scripts.indexing.embeddings import MODEL
from scripts.indexing.export import export_corpus
from scripts.ingestion.storage import prepare_database
from scripts.retrieval.corpus import SearchFilters

DAY = date(2026, 6, 16)
COLLECTED = "2026-11-19T08:00:00+00:00"


class DayCopiesTests(unittest.TestCase):
    """The archive as it is, passages exported from it as the index's are, and days replayed from both."""

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive, self.corpus = root / "archive.sqlite3", root / "passages.sqlite3"
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)

    def save(self, snapshot, document, text, *, day=DAY, collected=COLLECTED, **more):
        save_copy(self.archive, snapshot, document.partition(":")[0], document, day.isoformat(), collected, [text],
                  document_type="article", tables=[], **more)

    def replayed(self, day):
        """(the snapshots the day's list offers, the day's documents its research can find)."""
        with closing(sqlite3.connect(self.archive)) as db:
            listing = replay.replay_list(db, self.corpus, day, {"eia_news", "ons", "desnz"}, version="test")
        filters = copies.DayFilters.of(SearchFilters(published_through=day.isoformat()),
                                       stand_ins=tuple(map(tuple, listing["stand_ins"])),
                                       later=frozenset(listing["later_copies"]))
        with closing(sqlite3.connect(self.corpus)) as db:
            found = set(filters.snapshot_ids(db)) & {snapshot for snapshot, in db.execute(
                "SELECT snapshot_id FROM releases WHERE published_on = ?", (day.isoformat(),))}
        self.left = {entry["id"]: entry["rule"] for entry in listing["left_out"]}
        return sorted(item["snapshot_id"] for item in listing["documents"]), sorted(found)

    def export(self):
        export_corpus(self.archive, self.corpus, tiktoken.encoding_for_model(MODEL))

    def test_a_day_offers_exactly_the_documents_its_research_can_find(self):
        updated = "Gas fell. This article was updated"
        self.save(1, "eia_news:1", "Gas storage fell.")
        self.save(2, "eia_news:2", f"{updated} to correct a figure.")
        self.save(3, "eia_news:3", f"{updated} on June 18, 2026, to correct a figure.")
        self.save(4, "eia_news:4", f"{updated} on June 16, 2026, to correct a figure.")
        self.save(5, "eia_news:5", f"{updated} to correct a chart.", collected="2026-06-16T20:00:00+00:00")
        self.save(6, "eia_news:6", "Oil fell.")
        self.save(7, "eia_news:6", "Oil rose.", collected="2026-12-01T08:00:00+00:00")
        self.save(8, "desnz:8", "Prices rose.", updated_at="2026-08-14T17:12:00+00:00")
        bulletin = "https://www.ons.gov.uk/bulletins/cpi/may2026"
        self.save(9, "ons:may2026", "CPI rose by 3.4%.", url=bulletin, notices=[("5 July 2026 07:00", "An error.")])
        self.save(10, "ons:may2026:previous/v1", "CPI rose by 3.5%.", url=f"{bulletin}/previous/v1")
        self.save(11, "eia_news:11", "Coal fell.", day=DAY - timedelta(1))
        self.export()
        offered, found = self.replayed(DAY)
        self.assertEqual(offered, [1, 4, 5, 6, 10])
        self.assertEqual(found, offered)
        self.assertEqual({name: self.left[f"snapshot-{name}"] for name in (2, 3, 8)},
                         dict.fromkeys((2, 3, 8), "availability_unknown"))
        self.assertEqual(self.replayed(DAY - timedelta(1)), ([11], [11]))

    def test_text_edited_on_a_day_its_publisher_does_not_give_is_a_leak_until_the_archive_held_it(self):
        self.save(1, "eia_news:1", "Gas fell. This article was corrected to give the right figure.")
        with closing(sqlite3.connect(self.archive)) as db, closing(copies.dated_copies(db)) as dated:
            self.assertEqual(copies.problems(dated, 1, DAY),
                             ["not shown to be available by the cutoff (its level on the day is unknown)"])
            self.assertEqual(copies.problems(dated, 1, date(2026, 11, 19)), [])

    def test_a_story_whose_only_evidence_was_edited_at_an_unknown_time_is_not_evaluable(self):
        """Also when the reference list missed the publisher's note: the day's list and searches leave the article out,
        so the briefing is never blamed for it."""
        self.save(1, "eia_news:1", "Gas fell. This article was updated to correct a figure.")
        self.save(2, "eia_news:2", "Gas fell.")
        entry = {"evidence": {"document_id": "eia_news:1", "availability": "estimated"}}
        with closing(sqlite3.connect(self.archive)) as db, closing(copies.dated_copies(db)) as dated:
            self.assertEqual(run.entry_level(entry, dated, DAY), "unknown")
            self.assertEqual(run.entry_level({**entry, "same_evidence": ["eia_news:2"]}, dated, DAY), "estimated")
            for evidence in ({"document_id": "eia_news:2", "availability": "estimated"},
                             {"document_id": "eia_news:none", "availability": "confirmed"},
                             {"availability": "confirmed"}, {"document_id": "eia_news:2", "availability": "unknown"}):
                with self.subTest(evidence):
                    self.assertEqual(run.entry_level({"evidence": evidence}, dated, DAY), evidence["availability"])


if __name__ == "__main__":
    unittest.main()
