"""A keyword build that was killed leaves folders beside the generations; the next build removes them, never the
current generation."""

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from uuid import uuid4

from scripts.retrieval import keyword
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path


class LeftoverTests(unittest.TestCase):
    def build(self, root, texts):
        records = [Passage(f"p{i}", text, {"snapshot_id": 1, "source_id": "ons"}) for i, text in enumerate(texts)]
        save_corpus(corpus_path(root / "a.sqlite3"), records)
        return build_keyword_index(keyword_index_path(root / "a.sqlite3"), corpus_path(root / "a.sqlite3"))

    def test_the_next_build_removes_what_a_killed_build_left_and_keeps_the_current_index_working(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.build(root, ["Gas prices fell.", "Henry Hub rose."])
            path = keyword_index_path(root / "a.sqlite3")
            folder = path.parent
            current = folder / path.read_text().strip()
            # Killed mid-build (working folder, now and as older builds named it), and killed after moving its
            # generation into place but before making it current.
            leftovers = [folder / f"{keyword.BUILDING}abc", folder / "tmpq1w2e3", folder / uuid4().hex]
            for leftover in leftovers:
                shutil.copytree(current, leftover)
            other = folder / "notes"  # anything else is not the build's to remove
            other.mkdir()

            keyword._clear_leftovers(path)
            self.assertEqual([leftover.exists() for leftover in leftovers], [False, False, False])
            self.assertTrue(current.is_dir() and other.is_dir())
            hits = keyword.search_bm25("Henry Hub", 2, index_path=path)
            self.assertEqual([hit.id for hit in hits], ["p1"])

            shutil.copytree(current, leftovers[0])
            self.build(root, ["Gas prices fell.", "Henry Hub rose.", "Oil fell."])  # an ordinary build clears too
            names = sorted(entry.name for entry in folder.iterdir() if entry.is_dir())
            self.assertEqual(names, sorted([path.read_text().strip(), "notes"]))
            self.assertEqual([hit.id for hit in keyword.search_bm25("Oil", 2, index_path=path)], ["p2"])

    def test_with_a_broken_pointer_a_failed_build_leaves_every_generation_in_place(self):
        for pointer in (None, "", "0" * 32):  # missing, empty, naming no folder
            with self.subTest(pointer=pointer), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.build(root, ["Gas prices fell."])
                path = keyword_index_path(root / "a.sqlite3")
                current, older = path.read_text().strip(), uuid4().hex
                shutil.copytree(path.parent / current, path.parent / older)
                generations = sorted([current, older])
                if pointer is None:
                    path.unlink()
                else:
                    path.write_text(pointer)
                with mock.patch.object(keyword.bm25s, "BM25", side_effect=MemoryError("killed")), \
                        self.assertRaises(MemoryError):
                    build_keyword_index(path, corpus_path(root / "a.sqlite3"))
                self.assertEqual(sorted(entry.name for entry in path.parent.iterdir()
                                        if entry.is_dir() and not entry.name.startswith(".")), generations)


if __name__ == "__main__":
    unittest.main()
