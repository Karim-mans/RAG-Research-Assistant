"""Each part of the system starts on its own: importing any of these first, in a new Python, works.

Two parts that import each other, or a name another part no longer has, can pass every other test, because an earlier
import has already loaded what is missing.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
STARTED_FIRST = ("api.app", "scripts.daily.run", "scripts.briefing.night", "scripts.briefing.checking",
                 "scripts.rag_assistant.research_agent.runner", "scripts.rag_assistant.research_agent.utils.wording")


def imported_alone(module):
    """The error of importing the module in a new Python, or an empty string."""
    run = subprocess.run([sys.executable, "-c", f"import {module}"], cwd=ROOT, capture_output=True, text=True, check=False)
    return run.stderr if run.returncode else ""


class FreshImportTests(unittest.TestCase):
    def test_each_part_can_be_imported_first(self):
        with ThreadPoolExecutor(3) as pool:
            for module, error in zip(STARTED_FIRST, pool.map(imported_alone, STARTED_FIRST), strict=True):
                with self.subTest(module=module):
                    self.assertEqual(error, "")


if __name__ == "__main__":
    unittest.main()
