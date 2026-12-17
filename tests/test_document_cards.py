"""One public document per card, even when it has several passages or revisions."""
from contextlib import closing
from datetime import date
from pathlib import Path
import tempfile
import unittest

from scripts.daily.documents import document_cards
from scripts.indexing.summaries import with_summary
from scripts.retrieval.corpus import Passage, open_corpus, save_corpus


def passage(snapshot, source="eia_news", slug="story", day="2026-12-14", summary=None, part=1):
    text = "Title\nContext\n\nFull passage must stay out of the cards"
    return Passage(f"p{snapshot}.{part}", with_summary(text, summary) if summary else text,
                   {"snapshot_id": snapshot, "source_id": source, "document_id": slug,
                    "title": f"Title {snapshot}", "canonical_url": f"https://example.org/{slug}",
                    "retrieved_at": day + "T03:20:00+00:00", "published_on": "2026-12-02"})


class DocumentCardsTest(unittest.TestCase):
    def build(self, *passages):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "catalog.sqlite3"
        save_corpus(path, passages)
        with closing(open_corpus(path)) as db:
            return document_cards(db, date(2026, 12, 14))

    def test_groups_only_public_arrivals_and_keeps_the_latest_version_once(self):
        data = self.build(passage(1, day="2026-12-13", slug="old"), passage(2, summary="Superseded"),
                          passage(3, "ofgem", "price-cap", summary="Not EIA"), passage(4, "boe", "excluded"),
                          passage(5, summary="Current"), passage(5, part=2), passage(6, "unknown", "unknown"))
        self.assertEqual(data["collected_on"], "2026-12-14")
        eia, ofgem = data["publishers"]
        self.assertEqual([eia["id"], ofgem["id"]], ["eia_news", "ofgem"])
        self.assertTrue(eia["credit"])
        self.assertEqual(eia["documents"], [{"title": "Title 5", "url": "https://example.org/story",
                                            "published_on": "2026-12-02", "summary": "Current"}])
        self.assertIsNone(ofgem["documents"][0]["summary"])
        self.assertNotIn("Full passage", str(data))

    def test_no_old_fallback_and_no_unsafe_links(self):
        bad = passage(2)
        bad.metadata["canonical_url"] = "javascript:alert(1)"
        self.assertEqual(self.build(passage(1, day="2026-12-13"), bad)["publishers"], [])

    def test_undated_document_without_a_summary_stays_undated(self):
        doc = passage(1)
        del doc.metadata["published_on"]
        card, = self.build(doc)["publishers"][0]["documents"]
        self.assertIsNone(card["published_on"])
        self.assertIsNone(card["summary"])
