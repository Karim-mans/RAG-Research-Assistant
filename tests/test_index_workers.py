"""Every process of ours applies Chroma's pending vector writes with one worker (scripts/__init__.py)."""

import os
from pathlib import Path
import subprocess
import sys
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]

# Each entry point that opens the index, in a fresh process, as it starts.
ENTRY_POINTS = ("api.app", "scripts.daily.run", "scripts.indexing.cli", "scripts.deploy.cli",
                "scripts.rag_assistant.graph", "scripts.rag_assistant.cli", "evals.assistant.eval_all")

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


def run_in_new_process(code, **setting):
    """The last word this code prints in a new process, whose environment sets no worker count unless given one."""
    env = {key: value for key, value in os.environ.items() if key != "RAYON_NUM_THREADS"} | setting
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, check=True, capture_output=True,
                          text=True).stdout.split()[-1]


class IndexWorkersTest(unittest.TestCase):
    def test_every_entry_point_asks_for_one_worker(self):
        for module in ENTRY_POINTS:
            with self.subTest(module):
                self.assertEqual(run_in_new_process(f"import os, {module}; print(os.environ.get('RAYON_NUM_THREADS'))"), "1")

    def test_chroma_starts_one_worker_unless_told_otherwise(self):
        # Chroma sometimes starts a thread or two besides its workers: one worker gained 1 or 2 threads, eight 8 or 9.
        eight = int(run_in_new_process(WRITE, RAYON_NUM_THREADS="8"))
        self.assertGreaterEqual(eight - int(run_in_new_process(WRITE)), 4)

    def test_the_server_fixes_one_worker_whatever_its_environment_says(self):
        # The daily run uses the API's service, so this covers both. A literal, not "${RAYON_NUM_THREADS:-1}".
        service = yaml.safe_load((ROOT / "deploy/compose.yaml").read_text())["services"]["api"]
        self.assertEqual(service["environment"].get("RAYON_NUM_THREADS"), "1")


if __name__ == "__main__":
    unittest.main()
