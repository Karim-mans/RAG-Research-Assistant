"""Every process of ours applies Chroma's pending vector writes with one worker (scripts/__init__.py)."""

import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]

# Each entry point that opens the index, in a fresh process, as it starts.
ENTRY_POINTS = ("api.app", "scripts.daily.run", "scripts.indexing.cli", "scripts.deploy.cli",
                "scripts.rag_assistant.graph")

# Write to a store, then count the threads the process gained by it.
WRITE = """
import tempfile, chromadb, psutil
import scripts
with tempfile.TemporaryDirectory() as tmp:
    client = chromadb.PersistentClient(path=tmp)
    collection = client.create_collection("passages")
    before = psutil.Process().num_threads()
    collection.add(ids=[str(i) for i in range(200)], embeddings=[[float(i), 1.0, 2.0] for i in range(200)])
    collection.query(query_embeddings=[[1.0, 1.0, 2.0]], n_results=1)
    print(psutil.Process().num_threads() - before)
    client.close()
"""


def fresh(code, **setting):
    """What this code prints in a new process, whose environment sets no worker count unless one is given."""
    env = {key: value for key, value in os.environ.items() if key != "RAYON_NUM_THREADS"} | setting
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True, capture_output=True,
                          text=True).stdout.split()[-1]


class IndexWorkersTest(unittest.TestCase):
    def test_every_entry_point_asks_for_one_worker(self):
        for module in ENTRY_POINTS:
            with self.subTest(module):
                self.assertEqual(fresh(f"import os, {module}; print(os.environ.get('RAYON_NUM_THREADS'))"), "1")

    def test_chroma_starts_one_worker_unless_told_otherwise(self):
        # Chroma starts a thread or two besides its workers, so eight workers are told apart by the difference.
        self.assertGreaterEqual(int(fresh(WRITE, RAYON_NUM_THREADS="8")) - int(fresh(WRITE)), 6)


if __name__ == "__main__":
    unittest.main()
