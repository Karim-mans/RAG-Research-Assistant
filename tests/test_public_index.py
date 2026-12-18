from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import ClassVar
import unittest

import chromadb
import numpy as np
from chromadb.config import Settings

from scripts.indexing.public import build_public_index, matching_collection
from scripts.retrieval.corpus import SearchFilters, corpus_path, open_corpus, read_passages
from scripts.retrieval.index import INDEXES, serves
from scripts.retrieval.keyword import keyword_index_path, search_bm25
from scripts.sources.registry import public_publishers
from tests.offline_search import WordCounts, passage, tiny_index


ROOT = Path(__file__).resolve().parents[1]


class PublicPublisherTests(unittest.TestCase):
    def test_the_bank_of_england_is_the_one_archived_publisher_left_out(self):
        allowed = public_publishers(ROOT / "sources.json")
        self.assertNotIn("boe", allowed)
        for source in ("eia_news", "eia_steo", "bls", "ons", "fed", "ofgem", "clew"):
            self.assertIn(source, allowed)

    def test_the_public_index_serves_the_publishers_marked_public_and_the_full_index_all(self):
        public, full = INDEXES["public"], INDEXES["full"]
        self.assertEqual(public.publishers, public_publishers(ROOT / "sources.json"))
        self.assertFalse(serves(public.publishers, "boe"))
        self.assertTrue(serves(public.publishers, "eia_news"))
        self.assertTrue(serves(full.publishers, "boe"))

    def test_an_unmarked_publisher_is_left_out(self):
        licence = {"licence": "Public domain", "credit": "Source"}
        registry = {"sources": [{"id": "a", "public_index": True, **licence}, {"id": "b", "public_index": False, **licence},
                                {"id": "c", **licence}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps(registry))
            self.assertEqual(public_publishers(path), {"a"})

    def test_every_registry_entry_says_whether_it_is_public(self):
        sources = json.loads((ROOT / "sources.json").read_text())["sources"]
        self.assertTrue(all(isinstance(source.get("public_index"), bool) for source in sources))


class PublicIndexRegistrationTests(unittest.TestCase):
    def test_the_public_index_is_named_and_kept_beside_the_full_one(self):
        full, public = INDEXES["full"], INDEXES["public"]
        self.assertEqual(public.chroma, full.chroma)
        self.assertEqual(public.keywords.parent.parent, full.keywords.parent.parent)
        self.assertNotEqual(public.keywords, full.keywords)
        self.assertNotEqual(public.collection, full.collection)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class BuildPublicIndexTests(unittest.TestCase):
    RECORDS: ClassVar[list] = [
        passage("ons", 1, 1, "UK consumer prices rose 3.0 percent.", month="2025-04"),
        passage("boe", 2, 1, "The Monetary Policy Committee voted seven to two to hold Bank Rate."),
        passage("boe", 2, 2, "Members noted that Bank Rate restriction was easing."),
        passage("eia_news", 3, 1, "Henry Hub natural gas spot prices averaged 3.52 dollars."),
        passage("ons", 4, 1, "Bank Rate expectations shaped mortgage costs in May.", month="2025-05"),
    ]

    def build(self, root):
        keywords, full = tiny_index(root, self.RECORDS)
        client = chromadb.PersistentClient(path=str(root / "chroma"), settings=Settings(anonymized_telemetry=False))
        public = matching_collection(client, full, "public", WordCounts())  # cosine, as the full collection
        public_corpus = corpus_path(root / "public.sqlite3")
        public_keywords = keyword_index_path(root / "public.sqlite3")
        licence = {"licence": "Public domain", "credit": "Source"}
        registry = root / "sources.json"
        registry.write_text(json.dumps({"sources": [{"id": "ons", "public_index": True, **licence},
                                                    {"id": "eia_news", "public_index": True, **licence},
                                                    {"id": "boe", "public_index": False, **licence}]}))
        counts = build_public_index(corpus_path(root / "archive.sqlite3"), full, public_corpus, public_keywords,
                                    public, public_publishers(registry))
        return keywords, full, public, public_corpus, public_keywords, counts

    def test_the_public_index_holds_every_allowed_passage_unchanged_and_no_excluded_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full_corpus = corpus_path(root / "archive.sqlite3")
            _, full, public, public_corpus, public_keywords, counts = self.build(root)
            self.assertEqual(counts, {"kept": 3, "left_out": 2, "vectors_written": 3})

            with closing(open_corpus(full_corpus)) as db:
                expected = [p for p in read_passages(db) if p.metadata["source_id"] != "boe"]
            with closing(open_corpus(public_corpus)) as db:
                kept = list(read_passages(db))
                # Edition months survive, so month-filtered searches still work on the public index.
                self.assertEqual(SearchFilters(reference_months=("2025-05",)).snapshot_ids(db), [4])
                self.assertEqual(SearchFilters(source_id="boe").snapshot_ids(db), [])
            self.assertEqual(kept, expected)

            ids = [p.id for p in expected]
            copied = public.get(ids=ids, include=["embeddings", "documents", "metadatas"])
            original = full.get(ids=ids, include=["embeddings", "documents", "metadatas"])
            self.assertEqual(public.count(), 3)
            order = {key: i for i, key in enumerate(original["ids"])}
            for i, key in enumerate(copied["ids"]):
                j = order[key]
                # Chroma's cosine store rescales a vector on insert, so the last float32 bit may change.
                self.assertTrue(np.allclose(copied["embeddings"][i], original["embeddings"][j], rtol=0, atol=1e-6))
                self.assertEqual(copied["documents"][i], original["documents"][j])
                self.assertEqual(copied["metadatas"][i], original["metadatas"][j])

            hits = search_bm25("Monetary Policy Committee Bank Rate", 10, index_path=public_keywords)
            self.assertEqual([hit.id for hit in hits], ["ons:4:h:1"])

    def test_building_leaves_the_full_index_untouched_and_can_be_repeated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full_corpus = corpus_path(root / "archive.sqlite3")
            keywords, full = tiny_index(root, self.RECORDS)
            before = (digest(full_corpus), keywords.read_text(), full.count())
            self.build_again(root, full)
            self.assertEqual((digest(full_corpus), keywords.read_text(), full.count()), before)
            hits = search_bm25("Monetary Policy Committee", 10, index_path=keywords)
            self.assertEqual({hit.id for hit in hits}, {"boe:2:h:1"})

    def build_again(self, root, full):
        client = chromadb.PersistentClient(path=str(root / "chroma"), settings=Settings(anonymized_telemetry=False))
        public = matching_collection(client, full, "public", WordCounts())
        public.add(ids=["boe:2:h:1"], documents=["left over from an older build"])
        written = []
        for _ in range(2):
            counts = build_public_index(corpus_path(root / "archive.sqlite3"), full, corpus_path(root / "public.sqlite3"),
                                        keyword_index_path(root / "public.sqlite3"), public, {"ons", "eia_news"})
            written.append(counts.pop("vectors_written"))
        self.assertEqual(counts, {"kept": 3, "left_out": 2})
        self.assertEqual(written, [3, 0])  # a repeated build writes no vector it already holds
        self.assertEqual(sorted(public.get(include=[])["ids"]), ["eia_news:3:h:1", "ons:1:h:1", "ons:4:h:1"])

    def test_a_rebuild_writes_only_new_changed_or_re_embedded_passages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full, public, public_corpus, public_keywords, _ = self.build(root)
            self.assertEqual(public.count(), 3)
            # A re-embedded passage, a passage whose metadata changed, and one whose text changed; one stays as it is.
            vector = full.get(ids=["ons:1:h:1"], include=["embeddings"])["embeddings"][0]
            full.update(ids=["ons:1:h:1"], embeddings=[[-value for value in vector]])
            full.update(ids=["ons:4:h:1"], metadatas=[{**full.get(ids=["ons:4:h:1"])["metadatas"][0], "title": "New"}])
            full.update(ids=["eia_news:3:h:1"], documents=["Henry Hub natural gas spot prices averaged 3.61 dollars."])
            writes = []
            real_upsert = public.upsert
            def recorded(**rows):
                writes.extend(rows["ids"])
                return real_upsert(**rows)
            public.upsert = recorded
            counts = build_public_index(corpus_path(root / "archive.sqlite3"), full, public_corpus, public_keywords,
                                        public, {"ons", "eia_news"})
            self.assertEqual(sorted(writes), ["eia_news:3:h:1", "ons:1:h:1", "ons:4:h:1"])
            self.assertEqual(counts["vectors_written"], 3)
            writes.clear()
            counts = build_public_index(corpus_path(root / "archive.sqlite3"), full, public_corpus, public_keywords,
                                        public, {"ons", "eia_news"})
            self.assertEqual((writes, counts["vectors_written"]), ([], 0))
            copied = public.get(ids=["ons:1:h:1", "ons:4:h:1", "eia_news:3:h:1"],
                                include=["embeddings", "documents", "metadatas"])
            held = dict(zip(copied["ids"], zip(copied["embeddings"], copied["documents"], copied["metadatas"])))
            self.assertTrue(np.allclose(held["ons:1:h:1"][0], [-value for value in vector], rtol=0, atol=1e-6))
            self.assertEqual(held["ons:4:h:1"][2]["title"], "New")
            self.assertIn("3.61 dollars", held["eia_news:3:h:1"][1])

    def test_a_failed_rebuild_still_removes_vectors_of_a_publisher_no_longer_public(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full = tiny_index(root, self.RECORDS)
            client = chromadb.PersistentClient(path=str(root / "chroma"), settings=Settings(anonymized_telemetry=False))
            public = matching_collection(client, full, "public", WordCounts())
            public.add(ids=["boe:2:h:1"], documents=["from a build when the Bank was still public"])
            full.delete(ids=["ons:4:h:1"])  # a kept passage not embedded yet
            with self.assertRaises(ValueError):
                build_public_index(corpus_path(root / "archive.sqlite3"), full, corpus_path(root / "public.sqlite3"),
                                   keyword_index_path(root / "public.sqlite3"), public, {"ons", "eia_news"})
            self.assertEqual(public.get(ids=["boe:2:h:1"], include=[])["ids"], [])


    def test_a_failed_export_still_removes_vectors_of_a_publisher_no_longer_public(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full = tiny_index(root, self.RECORDS)
            client = chromadb.PersistentClient(path=str(root / "chroma"), settings=Settings(anonymized_telemetry=False))
            public = matching_collection(client, full, "public", WordCounts())
            boe = full.get(ids=["boe:2:h:1"], include=["embeddings", "documents", "metadatas"])
            public.add(ids=boe["ids"], embeddings=boe["embeddings"], documents=boe["documents"], metadatas=boe["metadatas"])
            with self.assertRaises(sqlite3.OperationalError):
                build_public_index(root / "missing.passages.sqlite3", full, corpus_path(root / "public.sqlite3"),
                                   keyword_index_path(root / "public.sqlite3"), public, {"ons", "eia_news"})
            self.assertEqual(public.get(ids=["boe:2:h:1"], include=[])["ids"], [])


class MatchingCollectionTests(unittest.TestCase):
    def test_the_public_collection_searches_with_the_full_collections_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = chromadb.PersistentClient(path=tmp, settings=Settings(anonymized_telemetry=False))
            full = client.create_collection("full", embedding_function=WordCounts(),
                                            configuration={"hnsw": {"space": "cosine", "ef_search": 500}})
            # An older build, made before the search setting was copied.
            client.create_collection("public", embedding_function=WordCounts(), configuration={"hnsw": {"space": "cosine"}})
            public = matching_collection(client, full, "public", WordCounts())
            self.assertEqual(public.configuration["hnsw"]["ef_search"], 500)
            fresh = matching_collection(client, full, "fresh", WordCounts())
            self.assertEqual((fresh.configuration["hnsw"]["space"], fresh.configuration["hnsw"]["ef_search"]),
                             ("cosine", 500))


if __name__ == "__main__":
    unittest.main()
