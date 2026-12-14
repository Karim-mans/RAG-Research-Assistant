"""The keyword index opened from a read-only folder, as the server mounts the served index, and the lock that keeps a
rebuild from deleting a generation a reader is still using."""

import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import threading
import unittest

import bm25s

from scripts.retrieval.keyword import TOKEN_OPTIONS, build_keyword_index, keyword_hits, open_keyword_index
from tests.offline_search import passage, tiny_index

RECORDS = [passage("eia_news", 1, 1, "Working gas in storage rose 5 percent."),
           passage("eia_news", 2, 1, "Diesel prices fell in March.")]


def search(keywords, words):
    tokens = bm25s.tokenize([words], return_ids=False, **TOKEN_OPTIONS)[0]
    with open_keyword_index(keywords) as (model, db):
        return [hit.id for hit in keyword_hits(model, db, tokens, 5)]


class ReadOnlyIndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.keywords, _ = tiny_index(self.root, RECORDS)

    def read_only(self):
        """Make the index's folders read-only, as a read-only mount is; the build's lock files go first, since a
        mounted index holds only what the bundle copied."""
        for lock in self.keywords.parent.glob("*.lock"):
            lock.unlink()
        folders = [self.keywords.parent, *(p for p in self.keywords.parent.iterdir() if p.is_dir())]
        for folder in folders:
            folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
            self.addCleanup(folder.chmod, stat.S_IRWXU)

    # Root may write a folder whatever its mode, so a mode cannot make the folder read-only for root.
    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write a read-only folder")
    def test_a_read_only_index_is_searched_without_creating_a_lock_file(self):
        self.read_only()
        self.assertEqual(search(self.keywords, "storage"), ["eia_news:1:h:1"])
        self.assertEqual(list(self.keywords.parent.glob("*.lock")), [])

    def test_a_rebuild_waits_for_a_reader_before_deleting_the_generation_it_reads(self):
        corpus = self.root / "archive.passages.sqlite3"
        with open_keyword_index(self.keywords) as (_, db):
            generation = self.keywords.parent / self.keywords.read_text().strip()
            rebuild = threading.Thread(target=build_keyword_index, args=(self.keywords, corpus))
            rebuild.start()
            rebuild.join(1)
            # The rebuild is waiting on the reader (were it slow to reach the lock, this would pass without proving it,
            # never fail falsely): the generation it reads is still there and still answers.
            self.assertTrue(rebuild.is_alive())
            self.assertTrue(generation.is_dir())
            self.assertEqual(db.execute("SELECT COUNT(*) FROM passages").fetchone()[0], 2)
        rebuild.join(10)
        self.assertFalse(rebuild.is_alive())
        self.assertFalse(generation.exists())
        self.assertEqual(search(self.keywords, "diesel"), ["eia_news:2:h:1"])


if __name__ == "__main__":
    unittest.main()
