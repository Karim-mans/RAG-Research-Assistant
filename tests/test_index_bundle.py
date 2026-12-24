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
from scripts.deploy.fixture import PASSAGES, fixture_index
from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.index import serves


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

    def test_the_bundle_a_rollback_serves_outlasts_a_new_one_that_failed(self):
        # v1 is to go back to, v2 serves, and v3 was switched to, never came up and was undone: v3 is the disk's previous.
        bundle.install(self.store, "v2", self.server, registry=self.registry)
        bundle.pack(fixture_index(self.root / "mac3", {"eia_news": PASSAGES["eia_news"]}), self.store, "v3", registry=self.registry)
        bundle.install(self.store, "v3", self.server, registry=self.registry)
        bundle.switch(self.server, "v2")
        self.assertEqual(bundle.prune(self.server, rollback_to="v1"), ["v3"])
        self.assertEqual(bundle.status(self.server), {"current": "v2", "previous": "v1"})
        bundle.rollback(self.server)
        self.assert_serving(self.v1)

    def test_naming_a_bundle_that_is_served_or_gone_keeps_the_previous_one(self):
        bundle.install(self.store, "v2", self.server, registry=self.registry)
        for named in ("v2", "v0", "", None):
            self.assertEqual(bundle.prune(self.server, rollback_to=named), [])
            self.assertEqual(bundle.status(self.server), {"current": "v2", "previous": "v1"})

    def test_the_app_answers_from_the_current_bundle_and_reads_lookups_from_the_full_archive(self):
        index = bundle.served_index(self.server, self.root / "private" / "eia.sqlite3", registry=self.registry)
        current = bundle.served(self.server)
        self.assertEqual((index.name, index.keywords, index.chroma, index.collection),
                         ("public", current.keywords, current.chroma_dir, current.collection))
        self.assertEqual(index.archive, self.root / "private" / "eia.sqlite3")
        self.assertTrue(serves(index.publishers, "ons"))
        self.assertFalse(serves(index.publishers, "boe"))

    def test_the_app_refuses_a_current_bundle_whose_publisher_is_no_longer_public(self):
        # Installed while ons was public; a switch or rollback does not check the registry again, so the app does.
        with self.assertRaisesRegex(bundle.BundleError, "ons"):
            bundle.served_index(self.server, self.root / "private" / "eia.sqlite3",
                                registry=registry(self.root, public=("eia_news",)))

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

    def test_a_large_update_beside_the_full_collection_is_served_with_its_vectors_and_nothing_else(self):
        # Over Chroma's sync threshold (1,000), so its vector index is written to disk, as in the real store.
        texts = [f"EIA passage {i}." for i in range(1500)]
        update = fixture_index(self.root / "large", {"eia_news": texts})
        full = chromadb.PersistentClient(path=str(update.chroma_dir)).create_collection("full-passages")
        full.add(ids=[f"boe:9:{i}" for i in range(1500)], documents=[f"Bank of England passage {i}." for i in range(1500)],
                 embeddings=[[0.2, 0.4, float(i)] for i in range(1500)], metadatas=[{"source_id": "boe"}] * 1500)
        directory = self.server / "building"
        bundle.stage(update, directory)
        bundle.activate(self.server, directory, bundle.describe(update, "daily-3"), registry=self.registry)

        served = bundle.served(self.server)
        client = chromadb.PersistentClient(path=str(served.chroma_dir))
        self.assertEqual([c.name for c in client.list_collections()], ["public-passages"])
        nearest = client.get_collection("public-passages").query(query_embeddings=[[4.0, 1.0, 0.5]], n_results=1)
        self.assertEqual(nearest["ids"][0], [passage_ids(update)[3]])
        stored = b"".join(p.read_bytes() for p in served.chroma_dir.rglob("*") if p.is_file())
        self.assertNotIn(b"Bank of England passage", stored)

    def test_a_collection_that_held_deleted_passages_is_not_staged(self):
        # Chroma keeps a deleted passage's vector in its files, and its text until its log is purged, so a copy of
        # the files would ship a publisher just switched off. Few deletions leave both; many leave the vectors.
        for deleted in (300, 1500):
            with self.subTest(deleted=deleted):
                update = fixture_index(self.root / f"deleted-{deleted}", {"eia_news": [f"EIA {i}." for i in range(1200)]})
                client = chromadb.PersistentClient(path=str(update.chroma_dir))
                public = client.get_collection(update.collection)
                ids = [f"boe:9:{i}" for i in range(deleted)]
                public.add(ids=ids, documents=[f"Bank of England passage {i}." for i in ids],
                           embeddings=[[0.2, 0.4, float(i)] for i in range(deleted)], metadatas=[{"source_id": "boe"}] * deleted)
                public.delete(where={"source_id": "boe"})
                client.close()
                with self.assertRaisesRegex(bundle.BundleError, "deleted passages"):
                    bundle.stage(update, self.root / f"building-{deleted}")

    def test_an_update_missing_vectors_is_not_served(self):
        directory = self.server / "building"
        staged = bundle.stage(self.update, directory)
        staged.open_collection().delete(ids=[passage_ids(self.update)[-1]])
        with self.assertRaisesRegex(bundle.BundleError, "Chroma collection"):
            bundle.activate(self.server, directory, self.manifest, registry=self.registry)
        self.assertEqual(passage_ids(bundle.served(self.server)), passage_ids(self.v1))

    def test_a_vector_index_that_misses_a_stored_vector_says_what_its_search_returned(self):
        class Missing:  # a collection whose vector index answers for none of its stored vectors
            def get(self, ids, include):
                return {"ids": ids, "embeddings": [[1.0, 0.0, 0.0]]}

            def query(self, query_embeddings, n_results, include):
                return {"ids": [[]], "distances": [[]]}

        with self.assertRaisesRegex(bundle.BundleError, r"passage 'eia:2' of 2 came back as \[\]; a search for the "
                                                        r"nearest 2 returned 0, the probe not among them"):
            bundle._check_vectors(Missing(), ["eia:1", "eia:2"])
        # On a large collection the wider search stays bounded.
        asked = []
        Missing.query = lambda self, query_embeddings, n_results, include: asked.append(n_results) or \
            {"ids": [[]], "distances": [[]]}
        with self.assertRaisesRegex(bundle.BundleError, "nearest 100 returned 0"):
            bundle._check_vectors(Missing(), [f"eia:{i}" for i in range(5000)])
        self.assertEqual(asked, [1, 100])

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
            main(["prune", "--root", root, "--rollback-to", "v2"])
        self.assertEqual(bundle.status(self.server), {"current": "v1", "previous": "v2"})

    def test_switching_takes_only_an_installed_version_name(self):
        bundle.pack(fixture_index(self.root / "mac", {"ons": PASSAGES["ons"]}), self.store, "v1", registry=self.registry)
        bundle.install(self.store, "v1", self.server, registry=self.registry)
        with self.assertRaisesRegex(bundle.BundleError, "version name"):
            bundle.switch(self.server, "../v1")
        self.assertEqual(bundle.status(self.server)["current"], "v1")
