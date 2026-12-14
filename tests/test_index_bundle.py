"""Pack the public index into a versioned bundle, install it where the app runs, and roll it back.

A folder stands in for the private bucket. The fixture index has three publishers, and its Chroma collection holds
hand-written vectors, so nothing is embedded.
"""

from contextlib import closing, redirect_stdout
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import chromadb

from scripts.deploy import bundle
from scripts.deploy.cli import main
from scripts.retrieval.corpus import Passage, corpus_path, open_corpus, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path

PASSAGES = {
    "eia_news": ["Henry Hub averaged $3.52 in January.", "Storage ended winter above average."],
    "ons": ["UK CPI rose 3.0% in the 12 months to April."],
    "boe": ["The Monetary Policy Committee voted 5-4 to cut Bank Rate."],
}


def fixture_index(root, publishers=PASSAGES):
    """Corpus, keyword generation and Chroma collection over the given publishers' passages, like a real index."""
    archive = root / "public.sqlite3"
    records = [Passage(f"{source}:{snapshot}:{i}", f"Heading\n\n{text}",
                       {"snapshot_id": snapshot, "source_id": source, "published_on": "2026-05-01"})
               for snapshot, (source, texts) in enumerate(publishers.items(), 1) for i, text in enumerate(texts)]
    save_corpus(corpus_path(archive), records)
    build_keyword_index(keyword_index_path(archive), corpus_path(archive))
    client = chromadb.PersistentClient(path=str(root / "chroma"))
    collection = client.create_collection("public-passages", configuration={"hnsw": {"space": "cosine"}})
    collection.add(ids=[r.id for r in records], documents=[r.text for r in records],
                   metadatas=[r.metadata for r in records],
                   embeddings=[[float(i + 1), 1.0, 0.5] for i in range(len(records))])
    return bundle.Index(archive, root / "chroma", "public-passages")


def registry(root, public=("eia_news", "ons")):
    path = root / "sources.json"
    sources = [{"id": s, "licence": "Public domain", "credit": s, "public_index": s in public}
               for s in ("eia_news", "ons", "boe")]
    path.write_text(json.dumps({"sources": sources}))
    return path


def passage_ids(index):
    with closing(open_corpus(index.corpus)) as db:
        return [row[0] for row in db.execute("SELECT id FROM passages ORDER BY position")]


class BundleTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "mac").mkdir()
        self.store = bundle.FolderStore(self.root / "store")
        self.server = self.root / "server"
        self.registry = registry(self.root)


class PackTests(BundleTest):
    def test_a_bundle_with_an_excluded_publisher_cannot_be_produced(self):
        index = fixture_index(self.root / "mac")
        with self.assertRaisesRegex(bundle.BundleError, "boe"):
            bundle.pack(index, self.store, "v1", registry=self.registry)
        self.assertEqual(self.store.versions(), [])

    def test_an_installed_bundle_serves_the_same_passages_and_vectors(self):
        index = fixture_index(self.root / "mac", {k: v for k, v in PASSAGES.items() if k != "boe"})
        manifest = bundle.pack(index, self.store, "v1", registry=self.registry)
        bundle.install(self.store, "v1", self.server, registry=self.registry)

        served = bundle.served(self.server)
        self.assertEqual(manifest.passage_count, 3)
        self.assertEqual(passage_ids(served), passage_ids(index))
        source = chromadb.PersistentClient(path=str(index.chroma_dir)).get_collection(index.collection)
        copy = chromadb.PersistentClient(path=str(served.chroma_dir)).get_collection(served.collection)
        original = source.get(include=["embeddings", "documents", "metadatas"])
        copied = copy.get(ids=original["ids"], include=["embeddings", "documents", "metadatas"])
        self.assertEqual(copied["ids"], original["ids"])
        self.assertEqual(copied["documents"], original["documents"])
        self.assertEqual(copied["metadatas"], original["metadatas"])
        self.assertEqual(copied["embeddings"].tolist(), original["embeddings"].tolist())

    def test_an_index_whose_vectors_were_embedded_from_other_text_cannot_be_packed(self):
        index = fixture_index(self.root / "mac", {"ons": PASSAGES["ons"]})
        key = passage_ids(index)[0]
        index.open_collection().update(ids=[key], documents=["Text from before a re-export."],
                                        embeddings=[[1.0, 1.0, 0.5]])
        with self.assertRaisesRegex(bundle.BundleError, "different text"):
            bundle.pack(index, self.store, "v1", registry=self.registry)

    def test_a_bundle_from_a_store_shared_with_the_full_index_holds_no_excluded_text(self):
        index = fixture_index(self.root / "mac", {k: v for k, v in PASSAGES.items() if k != "boe"})
        # The full index's collection lives in the same Chroma store, Bank of England passages included.
        full = chromadb.PersistentClient(path=str(index.chroma_dir)).create_collection("full-passages")
        full.add(ids=["boe:9:0"], documents=[PASSAGES["boe"][0]], metadatas=[{"source_id": "boe"}],
                 embeddings=[[0.2, 0.4, 0.9]])
        bundle.pack(index, self.store, "v1", registry=self.registry)

        # The text is findable as raw bytes in a store that holds it, so its absence from the bundle means something.
        source = b"".join(p.read_bytes() for p in index.chroma_dir.rglob("*") if p.is_file())
        self.assertIn(PASSAGES["boe"][0].encode(), source)
        packed = (self.store.path / "v1" / bundle.BUNDLE).read_bytes()
        self.assertNotIn(PASSAGES["boe"][0].encode(), packed)
        self.assertNotIn(b"full-passages", packed)
        bundle.install(self.store, "v1", self.server, registry=self.registry)
        collections = chromadb.PersistentClient(path=str(bundle.served(self.server).chroma_dir)).list_collections()
        self.assertEqual([c.name for c in collections], ["public-passages"])


class InstallTests(BundleTest):
    def setUp(self):
        super().setUp()
        public = {k: v for k, v in PASSAGES.items() if k != "boe"}
        self.v1 = fixture_index(self.root / "mac", public)
        bundle.pack(self.v1, self.store, "v1", registry=self.registry)
        bundle.install(self.store, "v1", self.server, registry=self.registry)
        self.v2 = fixture_index(self.root / "mac2", {**public, "ons": public["ons"] + ["CPIH rose 3.4%."]})
        bundle.pack(self.v2, self.store, "v2", registry=self.registry)

    def assert_serving(self, index):
        self.assertEqual(passage_ids(bundle.served(self.server)), passage_ids(index))

    def test_a_truncated_bundle_is_rejected_and_the_current_index_keeps_serving(self):
        tar = self.store.path / "v2" / bundle.BUNDLE
        tar.write_bytes(tar.read_bytes()[:-4096])
        with self.assertRaisesRegex(bundle.BundleError, "truncated"):
            bundle.install(self.store, "v2", self.server, registry=self.registry)
        self.assert_serving(self.v1)

    def test_a_bundle_that_differs_from_its_manifest_is_rejected(self):
        manifest = self.store.path / "v2" / bundle.MANIFEST
        fields = json.loads(manifest.read_text())
        manifest.write_text(json.dumps({**fields, "passage_count": 3}))
        with self.assertRaisesRegex(bundle.BundleError, "manifest says 3"):
            bundle.install(self.store, "v2", self.server, registry=self.registry)
        self.assert_serving(self.v1)

    def test_a_publisher_no_longer_public_on_the_server_is_not_served(self):
        with self.assertRaisesRegex(bundle.BundleError, "ons"):
            bundle.install(self.store, "v2", self.server, registry=registry(self.root, public=("eia_news",)))
        self.assert_serving(self.v1)

    def test_installing_switches_and_rolling_back_switches_back(self):
        bundle.install(self.store, "v2", self.server, registry=self.registry)
        self.assert_serving(self.v2)
        bundle.rollback(self.server)
        self.assert_serving(self.v1)
        bundle.rollback(self.server)
        self.assert_serving(self.v2)

    def test_a_bundle_a_running_process_opened_stays_until_pruned(self):
        opened = bundle.served(self.server)  # v1, held by a process that has not restarted
        bundle.install(self.store, "v2", self.server, registry=self.registry)
        v3 = fixture_index(self.root / "mac3", {"eia_news": PASSAGES["eia_news"]})
        bundle.pack(v3, self.store, "v3", registry=self.registry)
        bundle.install(self.store, "v3", self.server, registry=self.registry)
        self.assertEqual(passage_ids(opened), passage_ids(self.v1))

        self.assertEqual(bundle.prune(self.server), ["v1"])
        self.assertEqual(sorted(p.name for p in (self.server / "bundles").iterdir()), ["v2", "v3"])
        bundle.rollback(self.server)
        self.assert_serving(self.v2)

    def test_there_is_nothing_to_roll_back_to_after_the_first_install(self):
        with self.assertRaisesRegex(bundle.BundleError, "no previous"):
            bundle.rollback(self.server)
        self.assert_serving(self.v1)


class ActivateTests(BundleTest):
    """The daily index update (spec 6) builds an index in place and serves it through the same check."""

    def setUp(self):
        super().setUp()
        self.v1 = fixture_index(self.root / "mac", {"eia_news": PASSAGES["eia_news"]})
        bundle.pack(self.v1, self.store, "v1", registry=self.registry)
        bundle.install(self.store, "v1", self.server, registry=self.registry)
        self.update = fixture_index(self.root / "built", {k: v for k, v in PASSAGES.items() if k != "boe"})
        self.manifest = bundle.describe(self.update, "daily-2")

    def test_a_complete_update_is_served(self):
        directory = self.server / "building"
        bundle.stage(self.update, directory)
        bundle.activate(self.server, directory, self.manifest, registry=self.registry)
        self.assertEqual(passage_ids(bundle.served(self.server)), passage_ids(self.update))

    def test_an_update_missing_vectors_is_not_served(self):
        directory = self.server / "building"
        staged = bundle.stage(self.update, directory)
        staged.open_collection().delete(ids=[passage_ids(self.update)[-1]])
        with self.assertRaisesRegex(bundle.BundleError, "Chroma collection"):
            bundle.activate(self.server, directory, self.manifest, registry=self.registry)
        self.assertEqual(passage_ids(bundle.served(self.server)), passage_ids(self.v1))

    def test_an_update_whose_passage_text_differs_from_its_manifest_is_not_served(self):
        directory = self.server / "building"
        bundle.stage(self.update, directory)
        before = replace(self.manifest, passage_text_sha256=bundle.describe(self.v1, "v1").passage_text_sha256)
        with self.assertRaisesRegex(bundle.BundleError, "passage IDs, but their text differs"):
            bundle.activate(self.server, directory, before, registry=self.registry)
        self.assertEqual(passage_ids(bundle.served(self.server)), passage_ids(self.v1))

class CommandTests(BundleTest):
    def test_pack_install_and_roll_back_from_the_command_line(self):
        index = fixture_index(self.root / "mac", {"eia_news": PASSAGES["eia_news"]})
        store, root = str(self.store.path), str(self.server)
        registry = ["--registry", str(self.registry)]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "unused"}), redirect_stdout(io.StringIO()):
            pack = ["pack", "--archive", str(index.archive), "--chroma-dir", str(index.chroma_dir),
                    "--collection", index.collection, "--store", store, *registry]
            main(pack + ["--version", "v1"])
            main(pack + ["--version", "v2"])
            main(["install", "v1", "--store", store, "--root", root, *registry])
            main(["install", "v2", "--store", store, "--root", root, *registry])
            main(["rollback", "--root", root])
            main(["prune", "--root", root])
        self.assertEqual(bundle.status(self.server), {"current": "v1", "previous": "v2"})

    def test_switching_takes_only_an_installed_version_name(self):
        bundle.pack(fixture_index(self.root / "mac", {"ons": PASSAGES["ons"]}), self.store, "v1", registry=self.registry)
        bundle.install(self.store, "v1", self.server, registry=self.registry)
        with self.assertRaisesRegex(bundle.BundleError, "version name"):
            bundle.switch(self.server, "../v1")
        self.assertEqual(bundle.status(self.server)["current"], "v1")
