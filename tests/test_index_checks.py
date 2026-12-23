"""The checks between building a new public index and serving it: the passage count did not fall, every passage of
the served index is still there with the same text, the fixed sanity searches find something, and no excluded
publisher is present. Each runs on the corpus and keyword index alone, so nothing is embedded or sent anywhere.
"""

import json
from pathlib import Path
import tempfile
import unittest

from scripts.daily import checks
from scripts.deploy import bundle
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path
from scripts.sources.registry import public_publishers, unsearched_publishers

ROOT = Path(__file__).resolve().parents[1]

SERVED = {
    "eia_news:1:0": ("eia_news", "Henry Hub averaged $3.52 in January."),
    "eia_news:1:1": ("eia_news", "Natural gas storage ended winter above average."),
    "ons:2:0": ("ons", "UK consumer prices inflation rose 3.0% in the 12 months to April."),
}
SEARCHES = [{"publisher": "eia_news", "query": "natural gas storage"},
            {"publisher": "ons", "query": "consumer prices inflation"}]


def index(directory, passages):
    """A corpus and keyword index named after directory/index.sqlite3, as the public index is built."""
    directory.mkdir(parents=True)
    archive = directory / "index.sqlite3"
    snapshots = {}
    records = [Passage(key, f"Heading\n\n{text}",
                       {"snapshot_id": snapshots.setdefault(key.rsplit(":", 1)[0], len(snapshots) + 1),
                        "source_id": source, "published_on": "2026-12-01"})
               for key, (source, text) in passages.items()]
    save_corpus(corpus_path(archive), records)
    build_keyword_index(keyword_index_path(archive), corpus_path(archive))
    return bundle.Index(archive, directory / "chroma", "unused")  # the checks read no vectors


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.served = index(self.root / "served", SERVED).corpus
        self.registry = self.root / "sources.json"
        self.registry.write_text(json.dumps({"sources": [
            {"id": source, "licence": "Public domain", "credit": source, "public_index": source != "boe"}
            for source in ("eia_news", "ons", "boe")]}))

    def check(self, passages, served="default"):
        new = index(self.root / "new", passages)
        return checks.check_index(new, self.served if served == "default" else served, registry=self.registry,
                                  searches=SEARCHES)

    def assert_blocked(self, check, passages):
        with self.assertRaises(checks.CheckFailed) as caught:
            self.check(passages)
        self.assertEqual(caught.exception.check, check)
        return str(caught.exception)

    def test_an_index_with_every_served_passage_and_more_passes(self):
        result = self.check({**SERVED, "eia_news:3:0": ("eia_news", "Storage fell for a third week.")})
        self.assertEqual(set(result), set(checks.CHECKS))

    def test_a_missing_passage_id_blocks_the_switch(self):
        passages = {key: value for key, value in SERVED.items() if key != "eia_news:1:1"}
        passages["eia_news:3:0"] = ("eia_news", "Storage fell for a third week.")  # same count as served
        message = self.assert_blocked("existing_passages", passages)
        self.assertIn("eia_news:1:1", message)

    def test_changed_passage_text_blocks_the_switch(self):
        passages = {**SERVED, "eia_news:1:0": ("eia_news", "Henry Hub averaged $3.53 in January.")}
        message = self.assert_blocked("existing_passages", passages)
        self.assertIn("eia_news:1:0", message)

    def test_an_excluded_publisher_blocks_the_switch(self):
        passages = {**SERVED, "boe:3:0": ("boe", "The Monetary Policy Committee voted to cut Bank Rate.")}
        message = self.assert_blocked("excluded_publishers", passages)
        self.assertIn("boe", message)

    def test_a_smaller_passage_count_blocks_the_switch(self):
        passages = {key: value for key, value in SERVED.items() if key != "eia_news:1:0"}
        message = self.assert_blocked("passage_count", passages)
        self.assertIn("2 passages", message)

    def test_a_sanity_search_that_finds_nothing_blocks_the_switch(self):
        passages = {**SERVED, "ons:2:0": ("ons", "Gross domestic product grew 0.1% in the quarter.")}
        passages["eia_news:3:0"] = ("eia_news", "An extra passage keeps the count up.")
        with self.assertRaises(checks.CheckFailed) as caught:
            self.check(passages, served=None)
        self.assertEqual(caught.exception.check, "sanity_searches")
        self.assertIn("ons", str(caught.exception))

    def test_a_public_publisher_in_neither_index_is_listed_as_not_collected(self):
        # boe_database is public before its first collection; its search must not block every run until then.
        searches = [*SEARCHES, {"publisher": "boe_database", "query": "Official Bank Rate"}]
        registry = json.loads(self.registry.read_text())
        registry["sources"].append({"id": "boe_database", "licence": "OGL", "credit": "BoE", "public_index": True})
        self.registry.write_text(json.dumps(registry))
        for served in (self.served, None):
            with self.subTest(served=served):
                result = checks.check_index(index(self.root / f"new-{served is None}", SERVED), served,
                                            registry=self.registry, searches=searches)
                self.assertEqual(result["sanity_searches"]["not_collected"], ["boe_database"])
        # Once collected, its search runs and must find a passage.
        passages = {**SERVED, "boe_database:9:0": ("boe_database", "Interest rates rose.")}
        with self.assertRaises(checks.CheckFailed) as caught:
            checks.check_index(index(self.root / "collected", passages), self.served, registry=self.registry,
                               searches=searches)
        self.assertIn("boe_database", str(caught.exception))

    def test_before_any_index_is_served_only_the_searches_and_publishers_are_checked(self):
        result = self.check(SERVED, served=None)
        self.assertEqual(result["existing_passages"], {"compared": 0})
        self.assertIsNone(result["passage_count"]["served"])


class SanitySearchListTests(unittest.TestCase):
    def test_the_fixed_list_has_one_search_for_each_public_publisher(self):
        searches = checks.sanity_searches()
        # A source marked "searched": false (EIA's daily prices, the Treasury's averages, BEA's PCE table) holds figures
        # for the pages only and has no passages to find.
        registry = ROOT / "sources.json"
        searched = public_publishers(registry) - unsearched_publishers(registry)
        self.assertTrue({"eia_api", "hmt_forecasts", "bea"} <= unsearched_publishers(registry))
        self.assertEqual(sorted(s["publisher"] for s in searches), sorted(searched))
        self.assertTrue(all(s["query"].strip() for s in searches))

    def test_the_fixed_list_runs_keyword_only(self):
        passages = {f"{s['publisher']}:{i}:0": (s["publisher"], s["query"])
                    for i, s in enumerate(checks.sanity_searches(), 1)}
        with tempfile.TemporaryDirectory() as tmp:
            new = index(Path(tmp) / "new", passages)
            result = checks.check_index(new, None, registry=ROOT / "sources.json")
        self.assertEqual(set(result["sanity_searches"]["top_passage"]), {key.split(":")[0] for key in passages})


if __name__ == "__main__":
    unittest.main()
