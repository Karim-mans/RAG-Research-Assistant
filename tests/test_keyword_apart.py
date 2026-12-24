"""The keyword index built in a child process: the same index as one built in place, and a failure fails the step."""

import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from scripts.retrieval import keyword
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, build_keyword_index_apart, keyword_index_path


def die(path, corpus_file, unless_unchanged):
    os._exit(9)  # as the system ends a process that runs out of memory


def generation(path):
    """A generation's files and their digests (its folder's name is random)."""
    folder = path.parent / path.read_text().strip()
    return {file.name: hashlib.sha256(file.read_bytes()).hexdigest() for file in sorted(folder.iterdir())}


class BuildApartTests(unittest.TestCase):
    def corpus(self, root, texts):
        records = [Passage(f"p{i}", text, {"snapshot_id": 1, "source_id": "ons"}) for i, text in enumerate(texts)]
        save_corpus(corpus_path(root / "a.sqlite3"), records)
        return corpus_path(root / "a.sqlite3")

    def test_the_index_built_apart_is_the_one_built_in_place(self):
        texts = ["Gas prices fell.", "Oil rose.", "Henry Hub spot prices averaged three dollars."]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corpus = self.corpus(root, texts)
            here, apart = keyword_index_path(root / "here.sqlite3"), keyword_index_path(root / "apart.sqlite3")
            self.assertEqual(build_keyword_index(here, corpus), 3)
            self.assertEqual(build_keyword_index_apart(apart, corpus), 3)
            self.assertEqual(generation(apart), generation(here))
            hits = keyword.search_bm25("Henry Hub", 3, index_path=apart)
            self.assertEqual([hit.id for hit in hits], ["p2"])
            first = apart.read_text()
            self.assertEqual(build_keyword_index_apart(apart, corpus, unless_unchanged=True), 3)
            self.assertEqual(apart.read_text(), first)  # unchanged: kept

    def test_an_error_in_the_child_fails_the_build_and_keeps_the_current_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corpus = self.corpus(root, ["Gas prices fell."])
            path = keyword_index_path(root / "a.sqlite3")
            build_keyword_index(path, corpus)
            before = path.read_text()
            corpus.unlink()
            corpus.mkdir()  # cannot be opened as a database
            with self.assertRaises(Exception) as raised:
                build_keyword_index_apart(path, corpus)
            self.assertNotIsInstance(raised.exception, RuntimeError)  # the child's own error, passed on
            self.assertEqual(path.read_text(), before)

    def test_a_child_that_is_killed_fails_the_build_and_keeps_the_current_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            corpus = self.corpus(root, ["Gas prices fell."])
            path = keyword_index_path(root / "a.sqlite3")
            build_keyword_index(path, corpus)
            before = path.read_text()
            with self.assertRaisesRegex(RuntimeError, "stopped without finishing"):
                build_keyword_index_apart(path, corpus, build=die)
            self.assertEqual(path.read_text(), before)


if __name__ == "__main__":
    unittest.main()
