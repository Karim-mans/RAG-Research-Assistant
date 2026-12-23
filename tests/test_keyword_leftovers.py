"""A keyword build that was killed leaves folders beside the generations; the next build removes them, never the
current generation."""

from pathlib import Path
import shutil
import tempfile
import unittest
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

    def test_a_first_build_with_no_current_generation_clears_leftovers_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = keyword_index_path(root / "a.sqlite3").parent
            (folder / f"{keyword.BUILDING}x").mkdir(parents=True)
            (folder / uuid4().hex).mkdir()
            self.build(root, ["Gas prices fell."])
            self.assertEqual(len([entry for entry in folder.iterdir() if entry.is_dir()]), 1)


if __name__ == "__main__":
    unittest.main()
