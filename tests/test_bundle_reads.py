"""Reading a bundle, or a store that becomes one, must not write the reading process's memory into its files.

Chroma 1.5.9 rewrites a vector index that holds no flushed vectors yet (fewer than its sync threshold of 1,000 were
ever written) each time a read applies its log, unused space included, from whatever its memory held there. The
nightly run holds text that is never public (the full archive, drafts) while it verifies and searches bundles, and
the site holds visitors' questions, so such a store is read from a private copy, and staging ships zeros, not that
unused space.
"""

from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import tempfile
import unittest
from unittest import mock

import chromadb
import numpy as np

from scripts.daily import vector_search
from scripts.deploy import bundle
from scripts.deploy.fixture import PUBLIC, fixture_index
from scripts.indexing import chroma_store
from scripts.indexing.embeddings import article_embedder
from scripts.rag_assistant.research_agent import runner

DIMENSION = 16


def store(path, count, threshold=None, name="passages"):
    """A store with a collection of `count` vectors; Chroma flushes them to its vector files every 1,000 writes."""
    hnsw = {"space": "cosine"} | ({"sync_threshold": threshold, "batch_size": threshold} if threshold else {})
    with closing(chromadb.PersistentClient(path=str(path))) as client:
        collection = client.create_collection(name, configuration={"hnsw": hnsw})
        vectors = np.random.default_rng(0).random((count, DIMENSION)).astype(np.float32)
        for start in range(0, count, 500):
            stop = min(count, start + 500)
            collection.add(ids=[f"p{i}" for i in range(start, stop)], embeddings=vectors[start:stop],
                           documents=[f"Passage {i}." for i in range(start, stop)])
    return path


def vector_files(path):
    """Every file of a store but its database, with a digest of its bytes and when it was last written: a file written
    again can hold the same bytes, since what Chroma puts past the vectors is whatever its memory happens to hold."""
    return {str(file.relative_to(path)): (hashlib.sha256(file.read_bytes()).hexdigest(), file.stat().st_mtime_ns)
            for file in sorted(Path(path).rglob("*")) if file.is_file() and file.name != chroma_store.DATABASE}


def written_by_a_read(path):
    """The vector files of a store that reading it in place writes, whether or not their bytes change."""
    files = [file for file in Path(path).rglob("*") if file.is_file() and file.name != chroma_store.DATABASE]
    for file in files:
        os.utime(file, (0, 0))
    read(path)
    return {file.name for file in files if file.stat().st_mtime_ns != 0}


def tables(path):
    """What a store's database holds, but for the lock row Chroma writes each time it opens one."""
    with closing(sqlite3.connect(Path(path) / chroma_store.DATABASE)) as db:
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        return {name: sorted(map(repr, db.execute(f'SELECT * FROM "{name}"')))
                for name in names if name != "acquire_write"}


def read(path, name="passages"):
    with closing(chromadb.PersistentClient(path=str(path))) as client:
        client.get_collection(name).count()


def segment_of(path, name):
    """The folder of a collection's vector index."""
    with closing(sqlite3.connect(Path(path) / chroma_store.DATABASE)) as db:
        (segment,) = db.execute("SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection "
                                "WHERE s.type = ? AND c.name = ?", (chroma_store.VECTOR_SEGMENT, name)).fetchone()
    return Path(path) / segment


class ChromaRewritesTests(unittest.TestCase):
    def test_reading_an_unflushed_store_in_place_rewrites_its_vector_files(self):
        # Why the rest exists: if a Chroma upgrade stops doing this, this test says so.
        with tempfile.TemporaryDirectory() as tmp:
            written = written_by_a_read(store(Path(tmp) / "small", 150))
            self.assertLessEqual({"data_level0.bin", "length.bin"}, written)
            # The same read of a store whose vectors were flushed writes none, so the line above can fail.
            self.assertEqual(written_by_a_read(store(Path(tmp) / "flushed", 150, threshold=2)), set())

    def test_only_a_store_with_unflushed_vectors_is_found_to_rewrite_on_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertTrue(chroma_store.rewrites_on_read(store(root / "small", 150), "passages"))
            self.assertFalse(chroma_store.rewrites_on_read(store(root / "flushed", 1000), "passages"))
            self.assertFalse(chroma_store.rewrites_on_read(store(root / "flushed-and-logged", 1400), "passages"))
            self.assertFalse(chroma_store.rewrites_on_read(store(root / "flushed-early", 150, threshold=2), "passages"))
            with closing(chromadb.PersistentClient(path=str(root / "empty"))) as client:
                client.create_collection("passages")
            self.assertFalse(chroma_store.rewrites_on_read(root / "empty", "passages"))
            (root / "broken").mkdir()
            (root / "broken" / chroma_store.DATABASE).write_bytes(b"not a database")
            self.assertTrue(chroma_store.rewrites_on_read(root / "broken", "passages"))  # unsure: read a copy
            self.assertFalse(chroma_store.rewrites_on_read(root / "small", "absent"))  # Chroma refuses to open it

    def test_a_flushed_collection_beside_a_small_one_is_read_in_place_and_leaves_the_small_one_alone(self):
        # As the Mac's full store, which holds an old collection of 13 vectors that were never flushed.
        with tempfile.TemporaryDirectory() as tmp:
            path = store(Path(tmp) / "mixed", 1400)
            store(path, 13, name="old-v1")
            small = segment_of(path, "old-v1")
            files, held = vector_files(path), tables(path)
            self.assertFalse(chroma_store.rewrites_on_read(path, "passages"))
            self.assertTrue(chroma_store.rewrites_on_read(path, "old-v1"))
            with mock.patch.object(chroma_store.shutil, "copytree") as copytree, \
                    mock.patch.object(chroma_store.shutil, "copy2") as copy2:
                opened = chroma_store.readable(path, "passages")
            self.assertEqual(opened, path)
            copytree.assert_not_called()
            copy2.assert_not_called()
            read(opened)  # in place
            self.assertEqual({key: value for key, value in vector_files(path).items()
                              if key.startswith(small.name)},
                             {key: value for key, value in files.items() if key.startswith(small.name)})
            self.assertEqual(tables(path), held)

    def test_a_small_collections_copy_holds_the_database_and_its_own_vector_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = store(Path(tmp) / "mixed", 1400)
            store(path, 13, name="old-v1")
            files = vector_files(path)
            opened = chroma_store.readable(path, "old-v1")
            self.assertNotEqual(opened, path)
            self.assertEqual(sorted(folder.name for folder in opened.iterdir() if folder.is_dir()),
                             [segment_of(path, "old-v1").name])
            read(opened, "old-v1")
            self.assertEqual(vector_files(path), files)

    def test_a_copy_larger_than_the_limit_is_refused_clearly(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = store(Path(tmp) / "small", 150)
            files = vector_files(path)
            with mock.patch.object(chroma_store, "COPY_LIMIT", 1024), \
                    self.assertRaisesRegex(chroma_store.CopyTooLarge, "more than the 1,024 allowed"):
                chroma_store.readable(path, "passages")
            self.assertEqual(vector_files(path), files)

    def test_reading_through_readable_leaves_any_store_as_it_was(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, count in (("small", 150), ("flushed", 1400)):
                with self.subTest(name):
                    path = store(Path(tmp) / name, count)
                    files, held = vector_files(path), tables(path)
                    opened = chroma_store.readable(path, "passages")
                    self.assertEqual(opened == path, name == "flushed")  # only a small store is copied
                    read(opened)
                    self.assertEqual((vector_files(path), tables(path)), (files, held))
                    self.assertEqual(chroma_store.readable(path, "passages"), opened)  # one copy per state of the store


class StagingTests(unittest.TestCase):
    def test_staging_ships_zeros_past_the_vectors_not_what_a_process_left_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = fixture_index(root / "built")  # four passages: never flushed
            with closing(chromadb.PersistentClient(path=str(index.chroma_dir))) as client:
                client.get_collection(index.collection).count()  # Chroma rewrites the files from its memory
            segment = next(path for path in index.chroma_dir.iterdir() if path.is_dir())
            data = segment / "data_level0.bin"
            data.write_bytes(b"PRIVATE DRAFT " * (data.stat().st_size // 14) + b"\0" * (data.stat().st_size % 14))
            staged = bundle.stage(index, root / "staged")
            copied = staged.chroma_dir / segment.name
            _, _, _, count = struct.unpack("<IQQQ", (copied / "header.bin").read_bytes()[:28])
            self.assertEqual(count, 0)
            for name in ("data_level0.bin", "length.bin"):
                self.assertEqual(set((copied / name).read_bytes()), {0}, name)

    def test_zeroing_keeps_the_vectors_of_a_flushed_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = store(Path(tmp) / "flushed", 1000)
            before = vector_files(path)
            for segment in (folder for folder in path.iterdir() if folder.is_dir()):
                chroma_store.zero_unused(segment)
            self.assertEqual(vector_files(path), before)  # nothing lies past its vectors


class ServedBundleTests(unittest.TestCase):
    """Every read of a served bundle, by the nightly run or the site, leaves its files and tables as verified."""

    def test_verifying_checking_and_serving_a_bundle_change_nothing_in_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = fixture_index(root / "built", PUBLIC)
            store_dir = bundle.FolderStore(root / "store")
            bundle.pack(index, store_dir, "v1")
            bundle.install(store_dir, "v1", root / "index")
            served = bundle.served(root / "index")
            files, held = vector_files(served.chroma_dir), tables(served.chroma_dir)
            manifest = bundle.Manifest.from_json((served.archive.parent / bundle.MANIFEST).read_text())

            bundle.verify(served.archive.parent, manifest)  # as activate and the switch do
            bundle.check_vector_index(served)  # as the check step does
            ids = chromadb.PersistentClient(path=str(chroma_store.readable(served.chroma_dir, served.collection))).get_collection(
                served.collection).get(include=[])["ids"]
            vector_search._missed(served, ids)  # as the check step searches the served bundle
            self.assertEqual((vector_files(served.chroma_dir), tables(served.chroma_dir)), (files, held))

    def test_the_site_opens_the_served_collection_without_writing_to_it(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"OPENAI_API_KEY": "unused"}):
            root = Path(tmp)
            index = fixture_index(root / "built", embedding_function=article_embedder())  # as the site's bundles
            target = root / "served"
            shutil.copytree(index.chroma_dir, target)
            files, held = vector_files(target), tables(target)

            class Served:
                chroma = target
                collection = index.collection
            runner.local_collection(Served).get(include=["embeddings"])  # as the API loads it
            self.assertEqual((vector_files(target), tables(target)), (files, held))


if __name__ == "__main__":
    unittest.main()
