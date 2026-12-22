"""Reading a Chroma store from its files must give what reading it through Chroma gives, or refuse.

Each case is run twice: once with every write still in Chroma's log (as after a night that wrote fewer than its
sync threshold) and once with the writes flushed to the vector files after every few, so deletions, replaced
vectors and the log on top of the files are all read. Flushed vectors read exactly as Chroma returns them; one still in
the log may differ in its last float32 digit, as Chroma rescales it, which the comparison's tolerance ignores.
"""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest import mock

import chromadb
import numpy as np

from scripts.deploy import bundle
from scripts.indexing import chroma_store, public
from scripts.indexing.chroma_store import Damaged, LayoutChanged, Store, metadata_digest
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval import keyword
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path

DIMENSION = 8
COUNT = 40
WITHIN = public.VECTOR_TOLERANCE / 4  # what a vector still in Chroma's log may differ by, at most


def client(path):
    return chromadb.PersistentClient(path=str(path))  # default settings, as bundle.py opens a store


def create(chroma, name, flush):
    hnsw = {"space": "cosine"}
    if flush:  # flush the log to the vector files after every two writes
        hnsw |= {"sync_threshold": 2, "batch_size": 2}
    return chroma.create_collection(name, configuration={"hnsw": hnsw})


def vectors(count, seed):
    return np.random.default_rng(seed).random((count, DIMENSION)).astype(np.float32) * 3


def passages(count=COUNT):
    return ([f"p{i}" for i in range(count)], [f"Text of passage {i}." for i in range(count)],
            [{"source_id": "ons", "n": i, "share": i / 7, "flag": i % 2 == 0} for i in range(count)])


def fill(collection, seed=0):
    ids, texts, metadatas = passages()
    collection.add(ids=ids, embeddings=vectors(COUNT, seed), documents=texts, metadatas=metadatas)


def changes(collection):
    """Every kind of write a night can make, including ones Chroma ignores."""
    more = vectors(6, 99)
    collection.upsert(ids=["p1"], embeddings=more[:1], documents=["Text of passage 1."])  # new vector, same text
    collection.update(ids=["p2"], metadatas=[{"n": None, "title": "New title"}])  # metadata only, a key removed
    collection.update(ids=["p3"], documents=["Edited text."], embeddings=more[:1] + 1)  # text, and its new vector
    collection.delete(ids=["p4", "p5"])
    collection.add(ids=["p6", "new"], embeddings=more[1:3], documents=["ignored: p6 exists", "A new passage."])
    collection.update(ids=["missing"], embeddings=more[3:4])  # ignored: no such passage
    collection.delete(ids=["new"])
    collection.upsert(ids=["new"], embeddings=more[4:5], documents=["Back again."], metadatas=[{"source_id": "ons"}])
    collection.update(ids=["p7"], embeddings=more[5:6])


def through_chroma(collection):
    rows = collection.get(include=["embeddings", "documents", "metadatas"])
    return {key: (np.asarray(vector, dtype=np.float32), text, metadata)
            for key, vector, text, metadata in zip(rows["ids"], rows["embeddings"], rows["documents"],
                                                   rows["metadatas"], strict=True)}


class ReaderTests(unittest.TestCase):
    def check_reads_as_chroma(self, flush, change):
        with tempfile.TemporaryDirectory() as tmp:
            chroma = client(tmp)
            collection = create(chroma, "passages", flush)
            fill(collection)
            change(collection)
            expected = through_chroma(collection)
            with Store(tmp) as store:
                read = store.collection("passages")
                found = read.passages()
                stored = read.vectors()
                got = stored.get(list(expected))
                records = read.records(list(expected))
            self.assertEqual(set(found), set(expected))
            for (key, (vector, text, metadata)), mine in zip(expected.items(), got, strict=True):
                self.assertEqual(found[key].text_sha256, hashlib.sha256(text.encode()).hexdigest(), key)
                self.assertEqual(found[key].metadata_sha256, metadata_digest(metadata), key)
                self.assertEqual(records[key], (text, metadata), key)
                if key in stored.pending:
                    np.testing.assert_allclose(mine, vector, rtol=0, atol=WITHIN, err_msg=key)
                else:
                    np.testing.assert_array_equal(mine, vector, err_msg=key)  # exactly what Chroma returns
            return stored

    def test_a_fresh_collection_reads_as_chroma_reads_it(self):
        for flush in (False, True):
            with self.subTest(flush=flush):
                stored = self.check_reads_as_chroma(flush, lambda collection: None)
                self.assertEqual(bool(stored.rows), flush)  # flushed to the files, or all still in the log

    def test_every_kind_of_change_reads_as_chroma_reads_it(self):
        for flush in (False, True):
            with self.subTest(flush=flush):
                self.check_reads_as_chroma(flush, changes)

    def test_writes_still_in_the_log_on_top_of_flushed_files_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            chroma = client(tmp)
            collection = create(chroma, "passages", flush=False)
            ids, texts, metadatas = passages(1200)  # past the default threshold of 1,000: flushed to the files
            collection.add(ids=ids, embeddings=vectors(1200, 1), documents=texts, metadatas=metadatas)
            changes(collection)  # below the threshold: still in the log
            expected = through_chroma(collection)
            with Store(tmp) as store:
                stored = store.collection("passages").vectors()
                self.assertTrue(stored.rows and stored.pending)
                np.testing.assert_allclose(stored.get(list(expected)), np.stack([v for v, _, _ in expected.values()]),
                                           rtol=0, atol=WITHIN)


def two_collections(root, flush):
    chroma = client(root)
    full, copy = create(chroma, "full-passages", flush), create(chroma, "public-passages", flush)
    fill(full)
    public.copy_vectors(full, copy, passages()[0])
    return chroma, full, copy


class CopyTests(unittest.TestCase):
    """The comparison from the files writes exactly what the comparison through Chroma writes."""

    def copy_both_ways(self, flush, change):
        results = []
        with tempfile.TemporaryDirectory() as tmp:
            for way in ("chroma", "files"):
                root = Path(tmp) / way
                _, full, copy = two_collections(root, flush)
                change(full, copy)
                wanted = [key for key in through_chroma(full) if key != "p9"]  # p9 is dropped from the corpus
                if way == "chroma":
                    counts = public.copy_vectors(full, copy, wanted)
                else:
                    counts = public.copy_vectors_from_files(root, full, copy, wanted)
                again = public.synchronise(full, copy, wanted, root)
                results.append((counts, through_chroma(copy), again))
        (chroma_counts, by_chroma, _), (file_counts, by_files, again) = results
        self.assertEqual(file_counts, chroma_counts)
        self.assertEqual(set(by_files), set(by_chroma))
        for key, (vector, text, metadata) in by_chroma.items():
            np.testing.assert_allclose(by_files[key][0], vector, rtol=0, atol=WITHIN, err_msg=key)
            self.assertEqual(by_files[key][1:], (text, metadata), key)
        self.assertEqual(again, {"vectors_written": 0, "metadata_updated": 0})  # nothing is written twice
        return chroma_counts

    def test_an_unchanged_night_writes_nothing(self):
        for flush in (False, True):
            with self.subTest(flush=flush):
                counts = self.copy_both_ways(flush, lambda full, copy: None)
                self.assertEqual(counts, {"vectors_written": 0, "metadata_updated": 0})

    def test_new_changed_relabelled_and_deleted_passages_are_written_alike(self):
        for flush in (False, True):
            with self.subTest(flush=flush):
                counts = self.copy_both_ways(flush, lambda full, copy: changes(full))
                # p1 and p7 new vectors, p3 new text, "new" added; p2 relabelled
                self.assertEqual(counts, {"vectors_written": 4, "metadata_updated": 1})

    def test_a_vector_changed_in_the_public_collection_alone_is_put_back(self):
        def drift(full, copy):
            vector = copy.get(ids=["p8"], include=["embeddings"])["embeddings"][0]
            vector[0] += 1e-4
            copy.update(ids=["p8"], embeddings=[vector])
        for flush in (False, True):
            with self.subTest(flush=flush):
                self.assertEqual(self.copy_both_ways(flush, drift)["vectors_written"], 1)

    def test_a_difference_within_the_tolerance_is_not_written(self):
        def rounding(full, copy):
            vector = np.asarray(copy.get(ids=["p8"], include=["embeddings"])["embeddings"][0])
            copy.update(ids=["p8"], embeddings=[vector + 5e-7])
        for flush in (False, True):
            with self.subTest(flush=flush):
                self.assertEqual(self.copy_both_ways(flush, rounding)["vectors_written"], 0)

    def test_a_passage_missing_from_the_full_collection_stops_before_anything_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, full, copy = two_collections(Path(tmp), flush=False)
            changes(full)
            before = through_chroma(copy)
            with self.assertRaisesRegex(ValueError, "2 passages have no vector in the full collection, such as p4"):
                public.copy_vectors_from_files(Path(tmp), full, copy, [*passages()[0], "new"])
            self.assertEqual(set(through_chroma(copy)), set(before))


class LayoutTests(unittest.TestCase):
    """Anything other than the tested layout is refused before a write, and the build goes through Chroma."""

    def refused(self, alter, message):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full, copy = two_collections(root, flush=True)
            changes(full)
            with closing(sqlite3.connect(root / chroma_store.DATABASE)) as db:
                alter(root, db)
                db.commit()
            with self.assertRaisesRegex(LayoutChanged, message):
                with Store(root) as store:
                    store.collection("full-passages").vectors()
                    store.collection("public-passages").vectors()
            wanted = list(through_chroma(full))
            counts = public.synchronise(full, copy, wanted, root)
            self.assertIn("could not be read directly", counts["notice"])
            self.assertEqual(counts["vectors_written"], 4)
            self.assertEqual(set(through_chroma(copy)), set(wanted))

    def test_another_chroma_version_is_refused(self):
        with mock.patch.object(chroma_store, "TESTED_CHROMA", "0.0.0"):
            self.refused(lambda root, db: None, "only for 0.0.0")

    def test_a_missing_column_is_refused(self):
        # As if Chroma had renamed a column it reads (renaming one here would break Chroma itself too).
        expected = chroma_store.COLUMNS["embeddings"] | {"vector_digest"}
        with mock.patch.dict(chroma_store.COLUMNS, {"embeddings": expected}):
            self.refused(lambda root, db: None, "no column vector_digest")

    def test_another_vector_file_format_is_refused(self):
        def reformat(root, db):
            segment = db.execute("SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection "
                                 "WHERE c.name = 'full-passages' AND s.scope = 'VECTOR'").fetchone()[0]
            header = root / segment / "header.bin"
            header.write_bytes((2).to_bytes(4, "little") + header.read_bytes()[4:])
        self.refused(reformat, "has format 2")

    def test_metadata_behind_the_log_is_refused(self):
        self.refused(lambda root, db: db.execute("UPDATE max_seq_id SET seq_id = 0"), "has not applied")

    def test_vectors_that_do_not_match_the_listed_passages_are_read_through_chroma(self):
        # Damaged files would show this, but so would a log or label behaviour misread here; Chroma knows better.
        def forget(root, db):  # a passage with a vector that the metadata no longer lists
            db.execute("DELETE FROM embeddings WHERE embedding_id = 'p8' AND segment_id IN "
                       "(SELECT id FROM segments WHERE scope = 'METADATA')")
        self.refused(forget, "lists .* passages but its vector files and log hold")

    def test_list_valued_metadata_is_refused(self):
        def add_list(root, db):
            row = db.execute("SELECT id FROM embeddings LIMIT 1").fetchone()[0]
            db.execute("INSERT INTO embedding_metadata_array(id, key, string_value) VALUES (?, 'tags', 'a')", (row,))
        self.refused(add_list, "list-valued metadata")


class DamageTests(unittest.TestCase):
    """Files laid out as tested but missing, cut short or contradicting each other stop the build before a write:
    Chroma would read the same files, so there is nothing to fall back to."""

    def stopped(self, damage, message, drop=()):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full, copy = two_collections(root, flush=True)
            changes(full)
            wanted = [key for key in through_chroma(full) if key not in drop]
            with closing(sqlite3.connect(root / chroma_store.DATABASE)) as db:
                segment = db.execute("SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection "
                                     "WHERE c.name = 'full-passages' AND s.scope = 'VECTOR'").fetchone()[0]
                damage(root / segment, db)
                db.commit()
            before = through_chroma(copy)
            with self.assertRaisesRegex(Damaged, message):
                public.synchronise(full, copy, wanted, root)
            self.assertEqual(set(through_chroma(copy)), set(before))  # nothing written

    def test_a_vector_file_cut_short_stops(self):
        def cut(folder, db):
            data = folder / "data_level0.bin"
            data.write_bytes(data.read_bytes()[:100])
        self.stopped(cut, "shorter than their header says")

    def test_a_missing_vector_file_stops(self):
        self.stopped(lambda folder, db: (folder / "length.bin").unlink(), "has no length.bin")

    def test_a_missing_or_cut_id_map_stops(self):
        self.stopped(lambda folder, db: (folder / "index_metadata.pickle").unlink(), "ID map .* missing")
        self.stopped(lambda folder, db: (folder / "index_metadata.pickle").write_bytes(b"\x80\x04"), "ID map")

    def test_a_cut_or_missing_header_stops(self):
        self.stopped(lambda folder, db: (folder / "header.bin").write_bytes(b"\x01\x00"), "header .* cut short")
        self.stopped(lambda folder, db: (folder / "header.bin").unlink(), "has files but no header.bin")

    def test_a_missing_link_list_file_stops(self):
        self.stopped(lambda folder, db: (folder / "link_lists.bin").unlink(), "has no link_lists.bin")

    def test_a_stray_hidden_file_is_not_an_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            two_collections(root, flush=False)
            with closing(sqlite3.connect(root / chroma_store.DATABASE)) as db:
                segment = db.execute("SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection "
                                     "WHERE c.name = 'full-passages' AND s.scope = 'VECTOR'").fetchone()[0]
            (root / segment).mkdir(exist_ok=True)
            for name in [path.name for path in (root / segment).iterdir()]:
                (root / segment / name).unlink()
            (root / segment / ".DS_Store").write_bytes(b"Finder")
            with Store(root) as store:
                store.collection("full-passages").vectors()  # read from the log, as an index not yet written


class RemoveExcludedTests(unittest.TestCase):
    def test_chroma_is_asked_to_delete_only_when_the_files_show_an_excluded_passage(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, copy = two_collections(Path(tmp), flush=False)
            with mock.patch.object(copy, "delete", wraps=copy.delete) as delete:
                public.remove_excluded(copy, {"ons"}, Path(tmp))
                delete.assert_not_called()
                copy.update(ids=["p1"], metadatas=[{"source_id": "boe"}])
                copy.update(ids=["p2"], metadatas=[{"source_id": None}])  # no publisher counts as excluded
                public.remove_excluded(copy, {"ons"}, Path(tmp))
                delete.assert_called_once()
            self.assertEqual(copy.get(ids=["p1"], include=[])["ids"], [])


class DescribeTests(unittest.TestCase):
    def test_a_bundle_is_described_alike_from_the_files_and_through_chroma(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, full, _ = two_collections(root / "chroma", flush=True)
            changes(full)
            rows = through_chroma(full)
            records = [Passage(key, text, {**metadata, "snapshot_id": 1, "source_id": "ons"})
                       for key, (_, text, metadata) in rows.items()]
            save_corpus(corpus_path(root / "index.sqlite3"), records)
            build_keyword_index(keyword_index_path(root / "index.sqlite3"), corpus_path(root / "index.sqlite3"))
            index = bundle.Index(root / "index.sqlite3", root / "chroma", "full-passages")
            from_files = bundle.describe(index, "v1")
            with mock.patch.object(bundle, "_stored_contents", return_value=None):
                self.assertEqual(bundle.describe(index, "v1"), from_files)
            full.update(ids=["p1"], documents=["Changed after export."], embeddings=vectors(1, 5))
            with self.assertRaisesRegex(bundle.BundleError, "different text"):
                bundle.describe(index, "v1")
            with mock.patch.object(chroma_store.Collection, "passages", side_effect=Damaged("cut short")), \
                    self.assertRaisesRegex(bundle.BundleError, "files are damaged, so it is not served: cut short"):
                bundle.describe(index, "v1")  # not read through Chroma instead


class KeywordReuseTests(unittest.TestCase):
    def build(self, root, texts, **options):
        records = [Passage(f"p{i}", text, {"snapshot_id": 1, "source_id": "ons"}) for i, text in enumerate(texts)]
        save_corpus(corpus_path(root / "a.sqlite3"), records)
        build_keyword_index(keyword_index_path(root / "a.sqlite3"), corpus_path(root / "a.sqlite3"), **options)
        return keyword_index_path(root / "a.sqlite3").read_text()

    def test_an_unchanged_corpus_keeps_its_generation_and_any_change_builds_a_new_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = self.build(root, ["Gas prices fell.", "Oil rose."])
            self.assertEqual(self.build(root, ["Gas prices fell.", "Oil rose."], unless_unchanged=True), first)
            self.assertNotEqual(self.build(root, ["Gas prices fell.", "Oil rose."]), first)  # asked to rebuild
            second = keyword_index_path(root / "a.sqlite3").read_text()
            self.assertNotEqual(self.build(root, ["Gas prices fell.", "Oil rose!"], unless_unchanged=True), second)

    def test_a_generation_built_another_way_is_built_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = self.build(root, ["Gas prices fell."])
            with mock.patch.object(keyword, "_recipe", return_value="another"):
                self.assertNotEqual(self.build(root, ["Gas prices fell."], unless_unchanged=True), first)
            current = keyword_index_path(root / "a.sqlite3")
            before = current.read_text()
            (current.parent / before / keyword.RECIPE).unlink()  # as built before recipes were saved
            self.assertNotEqual(self.build(root, ["Gas prices fell."], unless_unchanged=True), before)

    def test_a_damaged_generation_is_built_again(self):
        texts = ["Gas prices fell.", "Oil rose.", "Henry Hub spot prices averaged three dollars."]

        def cut(path):
            path.write_bytes(path.read_bytes()[:-8])

        def recount(path):
            params = json.loads(path.read_text())
            path.write_text(json.dumps(params | {"num_docs": params["num_docs"] + 1}))

        damages = {name: (lambda path: path.unlink()) for name in keyword.MODEL_FILES}
        damages |= {"data.csc.index.npy cut": cut, "indptr.csc.index.npy cut": cut,
                    "vocab.index.json garbled": lambda path: path.write_text("{not json"),
                    "params.index.json recounted": recount,
                    "params.index.json listed": lambda path: path.write_text("[]")}
        for damage, change in damages.items():
            with self.subTest(damage), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                first = self.build(root, texts)
                change(keyword_index_path(root / "a.sqlite3").parent / first / damage.split()[0])
                again = self.build(root, texts, unless_unchanged=True)
                self.assertNotEqual(again, first)
                self.assertEqual(self.build(root, texts, unless_unchanged=True), again)  # whole now: kept
                hits = keyword.search_bm25("Henry Hub", 3, index_path=keyword_index_path(root / "a.sqlite3"))
                self.assertEqual([hit.id for hit in hits], ["p2"])


if __name__ == "__main__":
    unittest.main()
