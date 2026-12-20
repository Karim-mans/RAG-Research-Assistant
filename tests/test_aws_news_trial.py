"""The server's news-trial script (deploy/aws/server/news-trial.sh) against a fake `aws` and `docker`: it runs the
trial in its own small container, without the site's keys and without touching the site or the daily run. Nothing
reaches AWS or GDELT or starts a container."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SERVER = Path(__file__).resolve().parents[1] / "deploy" / "aws" / "server"
LOGGER = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n'
FAKE_AWS = LOGGER + '[ "$1 $2" = "ssm get-parameter" ] && echo abc123\nexit 0\n'


class NewsTrialScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "bin").mkdir()
        for name in ("aws", "docker", "install", "systemctl"):
            (self.root / "bin" / name).write_text(FAKE_AWS if name == "aws" else LOGGER)
            (self.root / "bin" / name).chmod(0o755)

    def run_script(self, command):
        env = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.root),
               "RAG_PARAMETERS": "/rag", "RAG_API_REPOSITORY": "r/api", "OPENAI_API_KEY": "a-key"}
        result = subprocess.run(["bash", str(SERVER / "news-trial.sh"), command], env=env, capture_output=True,
                                text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return (self.root / "log").read_text().splitlines()

    def test_a_night_runs_in_its_own_small_container_of_the_served_image(self):
        calls = self.run_script("night")
        container, = [call for call in calls if call.startswith("docker")]
        self.assertTrue(container.startswith("docker run --rm "), container)
        self.assertIn("--memory 128m", container)
        self.assertIn("/data/news-trial:/trial r/api:abc123", container)
        self.assertTrue(container.endswith("python -m scripts.news_attention night --log /trial/trial.jsonl"))

    def test_it_reads_no_key_and_leaves_the_site_and_the_daily_run_alone(self):
        calls = self.run_script("night")
        self.assertEqual([call for call in calls if call.startswith("aws")],
                         ["aws ssm get-parameter --name /rag/image-tag --query Parameter.Value --output text"])
        self.assertFalse([call for call in calls if call.startswith("systemctl") or "-e " in call or "key" in call])

    def test_no_start_of_the_site_switches_the_trial_on(self):
        self.assertEqual([path.name for path in SERVER.glob("rag-*") if "news" in path.name], [])
        self.assertIn("news-trial.sh night", (SERVER / "news-trial.service").read_text())


if __name__ == "__main__":
    unittest.main()
