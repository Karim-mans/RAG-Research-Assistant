"""The public collection in its own Chroma store: moving it there, building and staging from it, and going back."""

from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import chromadb

from scripts.daily.checkout import Busy, archive_lock, write_checkout
from scripts.deploy import bundle, public_store
from scripts.deploy.fixture import PUBLIC, fixture_index
from scripts.indexing import chroma_store
from scripts.indexing.cli import MixedStore, check_separate
from scripts.retrieval.index import public_store as store_of_public, separate_public_store

FULL = "full-passages"
PRIVATE = "The Committee's minutes, never public."


def shared_store(root):
    """A built public index whose collection shares its store with a full collection holding a passage that may not
    go on a public site, as on the server before the move."""
    index = fixture_index(root, PUBLIC)
    with closing(chromadb.PersistentClient(path=str(index.chroma_dir))) as client:
        public = client.get_collection(index.collection)
        rows = public.get(include=["embeddings", "documents", "metadatas"])
        full = client.create_collection(FULL, configuration={"hnsw": {"space": "cosine"}})
        full.add(ids=rows["ids"], embeddings=rows["embeddings"], documents=rows["documents"],
                 metadatas=rows["metadatas"])
        full.add(ids=["boe:9:0"], embeddings=[[9.0, 1.0, 0.5]], documents=[PRIVATE],
                 metadatas=[{"source_id": "boe", "snapshot_id": 9, "published_on": "2026-05-01"}])
    return index


def files(path):
    return {str(file.relative_to(path)): hashlib.sha256(file.read_bytes()).hexdigest()
            for file in sorted(Path(path).rglob("*")) if file.is_file()}


def names(store):
    with closing(sqlite3.connect(Path(store) / chroma_store.DATABASE)) as db:
        return sorted(row[0] for row in db.execute("SELECT name FROM collections"))


def holds(path, text):
    return any(text.encode() in file.read_bytes() for file in Path(path).rglob("*") if file.is_file())


class MoveTests(unittest.TestCase):
    def test_the_move_makes_a_store_of_the_public_collection_alone_and_leaves_the_shared_one_as_it_was(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root)
            before = files(index.chroma_dir)
            self.assertEqual(store_of_public(index.chroma_dir), index.chroma_dir)

            counts = public_store.move(index.chroma_dir, root / "archive.sqlite3", index.collection)

            moved = separate_public_store(index.chroma_dir)
            self.assertEqual(counts, {"passages": 3, "store": str(moved)})
            self.assertEqual(store_of_public(index.chroma_dir), moved)
            self.assertEqual(names(moved), [index.collection])
            self.assertFalse(holds(moved, PRIVATE))  # the full collection's text was compacted away
            self.assertEqual(files(index.chroma_dir), before)  # kept, for going back
            public_store.same_collection(index.chroma_dir, moved, index.collection)
            for store in (index.chroma_dir, moved):  # Chroma's full-text search finds the same passages
                with closing(chromadb.PersistentClient(path=str(store))) as client:
                    found = client.get_collection(index.collection).get(where_document={"$contains": "Storage"}, include=[])
                self.assertEqual(found["ids"], ["eia_news:1:1"])
            self.assertEqual([path.name for path in root.iterdir() if path.name.startswith(".")], [])

    def test_the_move_is_refused_when_done_already_during_a_run_or_a_check_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root)
            archive = root / "archive.sqlite3"
            with archive_lock(archive), self.assertRaises(Busy):  # a nightly run is writing
                public_store.move(index.chroma_dir, archive, index.collection)
            write_checkout(archive, {"holder": "the Mac", "checked_out_at": "2026-12-22T10:00:00Z", "token": "t"})
            with self.assertRaisesRegex(public_store.MoveError, "checked out by the Mac"):
                public_store.move(index.chroma_dir, archive, index.collection)
            Path(f"{archive}.checkout.json").unlink()
            self.assertFalse(separate_public_store(index.chroma_dir).exists())
            public_store.move(index.chroma_dir, archive, index.collection)
            with self.assertRaisesRegex(public_store.MoveError, "already exists"):
                public_store.move(index.chroma_dir, archive, index.collection)

    def test_a_copy_that_differs_is_not_put_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root)
            with mock.patch.object(public_store, "same_collection", side_effect=public_store.MoveError("differs")), \
                    self.assertRaises(public_store.MoveError):
                public_store.move(index.chroma_dir, root / "archive.sqlite3", index.collection)
            self.assertFalse(separate_public_store(index.chroma_dir).exists())
            self.assertEqual([path.name for path in root.iterdir() if path.name.startswith(".")], [])

    def test_comparing_finds_a_changed_text_or_a_stray_collection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root)
            public_store.move(index.chroma_dir, root / "archive.sqlite3", index.collection)
            moved = separate_public_store(index.chroma_dir)
            with closing(chromadb.PersistentClient(path=str(moved))) as client:
                client.get_collection(index.collection).update(ids=["eia_news:1:0"], documents=["Another text."], embeddings=[[1.0, 1.0, 0.5]])
            with self.assertRaisesRegex(public_store.MoveError, "passages, text or metadata differ"):
                public_store.same_collection(index.chroma_dir, moved, index.collection)
            with closing(chromadb.PersistentClient(path=str(moved))) as client:
                client.create_collection("stray")
            with self.assertRaisesRegex(public_store.MoveError, "not public-passages alone"):
                public_store.same_collection(index.chroma_dir, moved, index.collection)


class StagingTests(unittest.TestCase):
    def test_a_bundle_staged_from_the_own_store_matches_one_staged_from_the_shared_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root / "built")
            shared = bundle.describe(bundle.stage(index, root / "shared"), "v1")
            public_store.move(index.chroma_dir, root / "built" / "archive.sqlite3", index.collection)
            moved = bundle.Index(index.archive, separate_public_store(index.chroma_dir), index.collection)
            before = files(moved.chroma_dir)
            with mock.patch.object(chromadb, "PersistentClient", side_effect=AssertionError("Chroma opened")):
                staged = bundle.stage(moved, root / "own")  # compacted from the files, no collection deleted
            self.assertEqual(files(moved.chroma_dir), before)
            self.assertEqual(bundle.describe(staged, "v1"), shared)
            self.assertEqual(names(staged.chroma_dir), [index.collection])
            self.assertFalse(holds(staged.chroma_dir, PRIVATE))

    def test_staging_the_own_store_refuses_the_logged_text_of_a_deleted_passage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root / "built")
            public_store.move(index.chroma_dir, root / "built" / "archive.sqlite3", index.collection)
            moved = bundle.Index(index.archive, separate_public_store(index.chroma_dir), index.collection)
            with closing(chromadb.PersistentClient(path=str(moved.chroma_dir))) as client:
                client.get_collection(index.collection).delete(ids=["eia_news:1:0"])
            with self.assertRaisesRegex(bundle.BundleError, "deleted passages"):
                bundle.stage(moved, root / "staged")

    def test_an_own_store_holding_another_collection_is_refused_by_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            with closing(chromadb.PersistentClient(path=tmp)) as client:
                client.create_collection("public-passages")
                check_separate(client, "public-passages")
                client.create_collection(FULL)
                with self.assertRaisesRegex(MixedStore, FULL):
                    check_separate(client, "public-passages")


class UndoTests(unittest.TestCase):
    def test_undo_sets_the_own_store_aside_and_the_shared_one_is_used_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            index = shared_store(root)
            archive = root / "archive.sqlite3"
            public_store.move(index.chroma_dir, archive, index.collection)
            moved = separate_public_store(index.chroma_dir)
            retired = public_store.undo(index.chroma_dir, archive)
            self.assertFalse(moved.exists())
            self.assertEqual(names(retired), [index.collection])  # kept, not deleted
            self.assertEqual(store_of_public(index.chroma_dir), index.chroma_dir)
            with self.assertRaisesRegex(public_store.MoveError, "already kept"):
                public_store.undo(index.chroma_dir, archive)
            public_store.move(index.chroma_dir, archive, index.collection)  # and it can be moved again
            self.assertEqual(store_of_public(index.chroma_dir), moved)


if __name__ == "__main__":
    unittest.main()
