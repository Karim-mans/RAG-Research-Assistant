from contextlib import closing
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from typing import ClassVar
import unittest
from unittest.mock import patch

import chromadb
import numpy as np
from chromadb.config import Settings

from scripts.indexing.embeddings import index_passages
from scripts.indexing.public import build_public_index, drop_collection, matching_collection
from scripts.retrieval.corpus import SearchFilters, corpus_path, open_corpus, read_passages, save_corpus
from scripts.retrieval.index import INDEXES, serves
from scripts.retrieval.keyword import keyword_index_path, search_bm25
from scripts.sources.registry import public_publishers
from tests.offline_search import WordCounts, passage, tiny_index


ROOT = Path(__file__).resolve().parents[1]


class DropCollectionTests(unittest.TestCase):
    """Removing a collection with its vector folder, beside others that must keep theirs."""

    def setUp(self):
        self.store = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folders = {}
        with closing(chromadb.PersistentClient(path=str(self.store))) as client:
            for name in ("full", "public", "another"):
                before = self.on_disk()
                collection = client.create_collection(name, embedding_function=None, configuration={
                    "hnsw": {"batch_size": 2, "sync_threshold": 3}})  # small, so the vector index is written to disk
                for number in range(8):
                    collection.add(ids=[f"{name}-{number}"], embeddings=[[number, 1.0]], documents=[name])
                (self.folders[name],) = self.on_disk() - before

    def on_disk(self):
        return {path.name for path in self.store.iterdir() if path.is_dir()}

    def contents(self):
        return {name: {path.name: path.read_bytes() for path in (self.store / self.folders[name]).iterdir()}
                for name in ("full", "another")}

    def test_only_the_dropped_collection_s_folder_goes(self):
        (self.store / "00000000-0000-0000-0000-000000000000").mkdir()  # nobody's, but not this collection's either
        kept, others = self.contents(), self.on_disk() - {self.folders["public"]}
        drop_collection(self.store, "public")
        self.assertEqual(self.on_disk(), others)
        self.assertEqual(self.contents(), kept)
        with closing(chromadb.PersistentClient(path=str(self.store))) as client:
            self.assertEqual({each.name for each in client.list_collections()}, {"full", "another"})
            for name in ("full", "another"):
                found = client.get_collection(name, embedding_function=None).query(query_embeddings=[[7.0, 1.0]],
                                                                                   n_results=1)
                self.assertEqual(found["ids"], [[f"{name}-7"]])

    def test_a_collection_that_is_not_there_changes_nothing(self):
        kept, folders = self.contents(), self.on_disk()
        drop_collection(self.store, "never-built")
        self.assertEqual((self.contents(), self.on_disk()), (kept, folders))

    def test_a_delete_that_fails_removes_no_folder(self):
        folders = self.on_disk()
        with patch("chromadb.api.client.Client.delete_collection", side_effect=RuntimeError("locked")), \
                self.assertRaises(RuntimeError):
            drop_collection(self.store, "public")
        self.assertEqual(self.on_disk(), folders)

    def test_a_folder_the_store_still_names_after_the_delete_stays(self):
        folders = self.on_disk()
        with patch("chromadb.api.client.Client.delete_collection"):  # says it deleted, and did not
            drop_collection(self.store, "public")
        self.assertEqual(self.on_disk(), folders)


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
    """Through Chroma, as when the store's files cannot be read directly; the subclass below compares from the files."""

    FROM_FILES = False
    RECORDS: ClassVar[list] = [
        passage("ons", 1, 1, "UK consumer prices rose 3.0 percent.", month="2025-04"),
        passage("boe", 2, 1, "The Monetary Policy Committee voted seven to two to hold Bank Rate."),
        passage("boe", 2, 2, "Members noted that Bank Rate restriction was easing."),
        passage("eia_news", 3, 1, "Henry Hub natural gas spot prices averaged 3.52 dollars."),
        passage("ons", 4, 1, "Bank Rate expectations shaped mortgage costs in May.", month="2025-05"),
    ]

    def store(self, root):
        return root / "chroma" if self.FROM_FILES else None

    def build_public_index(self, root, *args):
        counts = build_public_index(*args, store=self.store(root))
        self.assertNotIn("notice", counts)  # the files were read as tested, or not read at all
        return counts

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
        counts = self.build_public_index(root, corpus_path(root / "archive.sqlite3"), full, public_corpus, public_keywords,
                                         public, public_publishers(registry))
        return keywords, full, public, public_corpus, public_keywords, counts

    def test_the_public_index_holds_every_allowed_passage_unchanged_and_no_excluded_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full_corpus = corpus_path(root / "archive.sqlite3")
            _, full, public, public_corpus, public_keywords, counts = self.build(root)
            self.assertEqual(counts, {"kept": 3, "left_out": 2, "vectors_written": 3, "metadata_updated": 0})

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
        for _ in range(2):
            counts = self.build_public_index(root, corpus_path(root / "archive.sqlite3"), full,
                                             corpus_path(root / "public.sqlite3"),
                                             keyword_index_path(root / "public.sqlite3"), public, {"ons", "eia_news"})
        self.assertEqual((counts["kept"], counts["left_out"]), (3, 2))
        self.assertEqual(sorted(public.get(include=[])["ids"]), ["eia_news:3:h:1", "ons:1:h:1", "ons:4:h:1"])

    def rebuilt(self, change=None, records=None):
        """Build the public index, change the full one, and build again: the second build's counts, its writes to
        the public collection as Chroma logged them ({passage ID: whether a vector was written}), and what each
        collection then holds."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full, public, public_corpus, public_keywords, _ = self.build(root)
            if change:
                change(full)
            if records:
                save_corpus(corpus_path(root / "archive.sqlite3"), records)
            with closing(sqlite3.connect(root / "chroma/chroma.sqlite3")) as db:
                before = db.execute("SELECT max(seq_id) FROM embeddings_queue").fetchone()[0]
                counts = self.build_public_index(root, corpus_path(root / "archive.sqlite3"), full, public_corpus,
                                                 public_keywords, public, {"ons", "eia_news"})
                logged = dict(db.execute("SELECT id, vector IS NOT NULL FROM embeddings_queue WHERE seq_id > ?", (before,)))
                again = self.build_public_index(root, corpus_path(root / "archive.sqlite3"), full, public_corpus,
                                                public_keywords, public, {"ons", "eia_news"})
            # Whatever changed has been taken over, so no passage is written again every night.
            self.assertEqual((again["vectors_written"], again["metadata_updated"]), (0, 0))
            held = []
            for collection in (public, full):
                rows = collection.get(include=["embeddings", "documents", "metadatas"])
                held.append({key: (vector, text, meta) for key, vector, text, meta in
                             zip(rows["ids"], rows["embeddings"], rows["documents"], rows["metadatas"], strict=True)})
            return counts, logged, *held

    def test_rebuilding_an_unchanged_index_writes_nothing(self):
        counts, logged, _, _ = self.rebuilt()
        self.assertEqual(logged, {})
        self.assertEqual((counts["vectors_written"], counts["metadata_updated"]), (0, 0))

    def test_a_metadata_change_updates_the_metadata_and_leaves_the_vector_alone(self):
        def relabel(full):
            # A new title; Chroma removes a metadata key that is set to None.
            full.update(ids=["ons:1:h:1"], metadatas=[{"title": "Consumer prices", "section": None}])
        counts, logged, public, full = self.rebuilt(relabel)
        self.assertEqual(logged, {"ons:1:h:1": 0})  # logged without a vector
        self.assertEqual((counts["vectors_written"], counts["metadata_updated"]), (0, 1))
        self.assertEqual(public["ons:1:h:1"][2]["title"], "Consumer prices")
        self.assertNotIn("section", public["ons:1:h:1"][2])
        self.assertEqual(public["ons:1:h:1"][1:], full["ons:1:h:1"][1:])

    def test_a_changed_text_is_written_and_metadata_dropped_with_it_does_not_linger(self):
        def edit(full):
            full.update(ids=["ons:1:h:1"], documents=["UK consumer prices rose 3.1 percent."],
                        metadatas=[{"section": None}])
        _, logged, public, full = self.rebuilt(edit)
        self.assertEqual(logged, {"ons:1:h:1": 1})
        self.assertEqual(public["ons:1:h:1"][1:], full["ons:1:h:1"][1:])  # or every later build would rewrite it

    def test_a_key_dropped_by_the_export_along_with_a_text_change_leaves_both_collections(self):
        # The whole path: the export's new record is embedded into the full collection, then copied.
        old = self.RECORDS[0]
        new = replace(old, text="UK consumer prices rose 3.1 percent.",
                      metadata={key: value for key, value in old.metadata.items() if key != "published_on"})
        counts, logged, public, full = self.rebuilt(lambda full: index_passages(full, [new]),
                                                    [new, *self.RECORDS[1:]])
        self.assertNotIn("published_on", full[new.id][2])
        self.assertNotIn("published_on", public[new.id][2])
        self.assertEqual(public[new.id][1], "UK consumer prices rose 3.1 percent.")
        self.assertEqual((logged, counts["vectors_written"]), ({new.id: 1}, 1))

    def test_a_slightly_different_embedding_of_the_same_text_is_written(self):
        def embed_again(full):
            vector = full.get(ids=["ons:1:h:1"], include=["embeddings"])["embeddings"][0]
            vector[0] += 1e-4  # about what a second embedding call for the same text can differ by
            full.update(ids=["ons:1:h:1"], embeddings=[vector])
        counts, logged, public, full = self.rebuilt(embed_again)
        self.assertEqual(logged, {"ons:1:h:1": 1})
        self.assertEqual((counts["vectors_written"], counts["metadata_updated"]), (1, 0))
        self.assertTrue(np.allclose(public["ons:1:h:1"][0], full["ons:1:h:1"][0], rtol=0, atol=1e-6))

    def test_a_new_passage_is_the_only_one_written_and_a_dropped_one_is_removed(self):
        new = passage("ons", 5, 1, "Services inflation eased in June.", month="2025-06")
        records = [record for record in self.RECORDS if record.id != "eia_news:3:h:1"] + [new]
        def add(full):
            full.add(ids=[new.id], documents=[new.text], metadatas=[new.metadata])
        counts, logged, public, _ = self.rebuilt(add, records)
        self.assertEqual(logged, {"eia_news:3:h:1": 0, "ons:5:h:1": 1})  # a deletion carries no vector
        self.assertEqual(counts["vectors_written"], 1)
        self.assertEqual(set(public), {"ons:1:h:1", "ons:4:h:1", "ons:5:h:1"})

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
                                   keyword_index_path(root / "public.sqlite3"), public, {"ons", "eia_news"},
                                   store=self.store(root))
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
                                   keyword_index_path(root / "public.sqlite3"), public, {"ons", "eia_news"},
                                   store=self.store(root))
            self.assertEqual(public.get(ids=["boe:2:h:1"], include=[])["ids"], [])


class BuildPublicIndexFromFilesTests(BuildPublicIndexTests):
    """The same builds, comparing the collections from the store's files: the same counts, writes and contents."""

    FROM_FILES = True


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
