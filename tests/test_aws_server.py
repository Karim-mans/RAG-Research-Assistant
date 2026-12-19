"""While the daily run is going (deploy/aws/server/daily.sh), the site is stopped on purpose: the heartbeat counts it
healthy so the SiteDown alarm stays quiet, and neither a restart sent from the Mac or GitHub nor a retried start
brings the API up beside the run. Against a fake `aws`, `curl` and `systemctl`; nothing reaches AWS."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

from tests.test_aws_template import _TemplateLoader

DEPLOY = Path(__file__).resolve().parents[1] / "deploy" / "aws"
SERVER = DEPLOY / "server"
FAKE_LOGGER = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n'
FAKE_CURL = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n[ -e "$FAKE/site-up" ] && echo 200 || echo 000\n'


class DailyRunGuardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = self.root / "fake"
        (self.fake / "bin").mkdir(parents=True)
        for name, text in (("aws", FAKE_LOGGER), ("curl", FAKE_CURL), ("systemctl", FAKE_LOGGER), ("cp", FAKE_LOGGER)):
            (self.fake / "bin" / name).write_text(text)
            (self.fake / "bin" / name).chmod(0o755)
        self.pid_file = self.root / "rag-daily.pid"

    def daily_run_going(self):
        self.pid_file.write_text(f"{os.getpid()}\n")  # a process that is alive

    def daily_run_ended(self):
        ended = subprocess.Popen(["true"])
        ended.wait()
        self.pid_file.write_text(f"{ended.pid}\n")  # what a killed run leaves behind

    def run_bash(self, *args):
        env = {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "RAG_DAILY_PID_FILE": str(self.pid_file), "RAG_SITE_DOMAIN_FILE": str(self.root / "no-domain"),
               "RAG_PAUSED_FILE": str(self.root / "paused"),
               "RAG_BUCKET": "b", "RAG_PARAMETERS": "/rag", "RAG_API_REPOSITORY": "r/api",
               "RAG_PROXY_REPOSITORY": "r/proxy"}
        return subprocess.run(["bash", *args], env=env, capture_output=True, text=True, timeout=60, check=False)

    def log(self):
        log = self.fake / "log"
        return log.read_text().splitlines() if log.exists() else []

    def metrics(self):
        return [line for line in self.log() if line.startswith("aws cloudwatch put-metric-data")]

    def test_the_heartbeat_counts_the_site_healthy_while_the_daily_run_has_stopped_it(self):
        self.daily_run_going()
        self.assertEqual(self.run_bash(str(SERVER / "heartbeat.sh")).returncode, 0)
        self.assertEqual(len(self.metrics()), 1)

    def test_the_heartbeat_still_counts_the_site_healthy_while_the_run_restarts_it(self):
        self.pid_file.write_text(f"{os.getpid()} restarting\n")
        self.assertEqual(self.run_bash(str(SERVER / "heartbeat.sh")).returncode, 0)
        self.assertEqual(len(self.metrics()), 1)

    def test_a_site_that_is_down_with_no_daily_run_is_not_counted(self):
        self.daily_run_ended()
        self.assertEqual(self.run_bash(str(SERVER / "heartbeat.sh")).returncode, 0)
        self.assertEqual(self.metrics(), [])

    def test_the_heartbeat_ends_the_pause_of_a_killed_run_and_leaves_a_going_runs(self):
        paused = self.root / "paused"
        paused.write_text("05:05 UTC\n")
        self.daily_run_going()
        self.run_bash(str(SERVER / "heartbeat.sh"))
        self.assertTrue(paused.exists())
        self.daily_run_ended()
        self.run_bash(str(SERVER / "heartbeat.sh"))
        self.assertFalse(paused.exists())

    def restart_command(self):
        template = yaml.load((DEPLOY / "template.yaml").read_text(), Loader=_TemplateLoader)
        steps = template["Resources"]["RestartSite"]["Properties"]["Content"]["mainSteps"]
        (step,) = steps
        script = "\n".join(step["inputs"]["runCommand"])
        return script.replace("/opt/rag/server/", f"{SERVER}/")

    def test_a_restart_sent_during_the_daily_run_is_refused_with_its_own_status(self):
        self.daily_run_going()
        result = self.run_bash("-c", self.restart_command())
        self.assertEqual(result.returncode, 75)
        self.assertEqual([line for line in self.log() if line.startswith("systemctl")], [])

    def test_a_restart_with_no_daily_run_restarts_the_site(self):
        self.daily_run_ended()
        self.assertEqual(self.run_bash("-c", self.restart_command()).returncode, 0)
        self.assertEqual([line for line in self.log() if line.startswith("systemctl")],
                         ["systemctl restart rag-assistant"])

    def test_a_start_retried_during_the_daily_run_waits_for_it(self):
        self.daily_run_going()
        result = self.run_bash(str(SERVER / "start.sh"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("daily run", result.stderr)
        self.assertEqual(self.log(), [])


    def test_the_start_the_daily_run_asks_for_when_it_ends_goes_ahead(self):
        self.pid_file.write_text(f"{os.getpid()} restarting\n")
        result = self.run_bash(str(SERVER / "start.sh"))  # fails later, at the server's own paths
        self.assertNotIn("daily run", result.stderr)
        self.assertTrue([line for line in self.log() if line.startswith("cp ")])

    def test_a_restart_sent_while_the_run_restarts_the_site_is_still_refused(self):
        self.pid_file.write_text(f"{os.getpid()} restarting\n")
        self.assertEqual(self.run_bash("-c", self.restart_command()).returncode, 75)


if __name__ == "__main__":
    unittest.main()
