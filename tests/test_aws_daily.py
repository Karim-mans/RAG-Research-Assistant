"""The server's daily run script (deploy/aws/server/daily.sh) against a fake `aws`, `docker`, `systemctl` and swap
tools: whatever the run did, the failure email goes out and the site is restarted, and the archive copy the run
took goes to the bucket. Nothing reaches AWS or starts a container."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SERVER = Path(__file__).resolve().parents[1] / "deploy" / "aws" / "server"
LOGGER = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n'
# Parameters answer "value"; every call is logged.
# The optional EIA and BEA keys are asked for with get-parameters; $FAKE/eia-key and $FAKE/bea-key hold them once stored.
FAKE_AWS = LOGGER + r'''
[ -e "$FAKE/no-bundle-name" ] && [[ "$*" == *"/rag/bundle-version"* ]] && exit 254
[ "$1 $2" = "ssm get-parameter" ] && echo value
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/eia-api-key"* ]] && { cat "$FAKE/eia-key" 2>/dev/null || echo; }
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/bea-api-key"* ]] && { cat "$FAKE/bea-key" 2>/dev/null || echo; }
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/daily-explanations"* ]] \
  && { cat "$FAKE/explanations" 2>/dev/null || echo off; }
exit 0
'''
# `docker compose run` is the run itself: it exits with $FAKE/run-status and, if $FAKE/takes-backup exists, leaves
# the archive copy its backup step makes.
FAKE_DOCKER = LOGGER + r'''
[ "$2" = stop ] && cat "$RAG_DATA/public/paused" > "$FAKE/paused-at-stop"
if [ "$2" = run ]; then
  printf %s "$EIA_API_KEY" > "$FAKE/run-eia-key"
  printf %s "$BEA_API_KEY" > "$FAKE/run-bea-key"
  echo "$*" > "$FAKE/run-arguments"
  if [ -e "$FAKE/takes-backup" ]; then
    mkdir -p "$RAG_DATA/archive/backups"
    touch "$RAG_DATA/archive/backups/daily-20261216T033000Z-before-daily.sqlite3"
  fi
  exit "$(cat "$FAKE/run-status")"
fi
exit 0
'''


class DailyScriptTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = self.root / "fake"
        self.data = self.root / "data"
        (self.fake / "bin").mkdir(parents=True)
        (self.data / "chroma").mkdir(parents=True)
        (self.data / "archive").mkdir()
        (self.data / "index").mkdir()
        tools = {"aws": FAKE_AWS, "docker": FAKE_DOCKER}
        for name in ("systemctl", "flock", "swapon", "swapoff", "fallocate", "mkswap"):
            tools[name] = LOGGER
        for name, text in tools.items():
            (self.fake / "bin" / name).write_text(text)
            (self.fake / "bin" / name).chmod(0o755)

    def run_daily(self, status, **settings):
        (self.fake / "run-status").write_text(str(status))
        env = {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "RAG_BUCKET": "site-bucket", "RAG_PARAMETERS": "/rag", "RAG_API_REPOSITORY": "r/api",
               "RAG_PROXY_REPOSITORY": "r/proxy", "RAG_DAILY_DATA": str(self.data),
               "RAG_DAILY_PID_FILE": str(self.root / "daily.pid"), "RAG_DAILY_LOCK": str(self.root / "daily.lock"), **settings}
        return subprocess.run(["bash", str(SERVER / "daily.sh")], env=env, capture_output=True, text=True, timeout=60,
                              check=False)

    def log(self):
        return (self.fake / "log").read_text().splitlines()

    def emails(self):
        return [line for line in self.log() if line.startswith("aws sns publish")]

    def test_a_run_that_stops_before_its_backup_still_emails_and_brings_the_site_back(self):
        result = self.run_daily(2)
        self.assertEqual(result.returncode, 2, result.stderr)
        (email,) = self.emails()
        self.assertIn("Daily ingestion stopped without a report", email)
        self.assertEqual(self.log()[-1], "systemctl restart rag-assistant")

    def test_the_archive_copy_the_run_took_goes_to_the_bucket(self):
        (self.fake / "takes-backup").touch()
        result = self.run_daily(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        (upload,) = [line for line in self.log() if line.startswith("aws s3 cp")]
        self.assertIn("daily-20261216T033000Z-before-daily.sqlite3 s3://site-bucket/backups/", upload)
        self.assertTrue(upload.endswith("/eia.sqlite3"))
        self.assertEqual(self.emails(), [])

    def test_a_failed_run_that_took_its_backup_emails_and_still_uploads_the_copy(self):
        (self.fake / "takes-backup").touch()
        self.assertEqual(self.run_daily(1).returncode, 1)
        self.assertEqual(len(self.emails()), 1)
        self.assertEqual(len([line for line in self.log() if line.startswith("aws s3 cp")]), 1)

    def test_the_stored_eia_key_reaches_the_run_and_is_never_printed(self):
        (self.fake / "eia-key").write_text("stored-eia-key\n")
        result = self.run_daily(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.fake / "run-eia-key").read_text(), "stored-eia-key")
        self.assertNotIn("stored-eia-key", result.stdout + result.stderr + "\n".join(self.log()))

    def test_the_stored_bea_key_reaches_the_run_and_is_never_printed(self):
        result = self.run_daily(0)
        self.assertEqual((self.fake / "run-bea-key").read_text(), "")  # optional, like EIA's
        (self.fake / "bea-key").write_text("stored-bea-key\n")
        result = self.run_daily(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.fake / "run-bea-key").read_text(), "stored-bea-key")
        self.assertNotIn("stored-bea-key", result.stdout + result.stderr + "\n".join(self.log()))

    def test_the_explanations_switch_reaches_the_run_and_is_off_until_set(self):
        self.run_daily(0)
        self.assertIn("RAG_DAILY_EXPLANATIONS=off", (self.fake / "run-arguments").read_text())
        (self.fake / "explanations").write_text("on\n")
        self.run_daily(0)
        self.assertIn("RAG_DAILY_EXPLANATIONS=on", (self.fake / "run-arguments").read_text())

    def test_growth_past_the_limits_is_allowed_only_when_the_run_by_hand_says_so(self):
        self.run_daily(0)
        self.assertIn("RAG_DAILY_ALLOW_GROWTH=off", (self.fake / "run-arguments").read_text())
        self.run_daily(0, RAG_DAILY_ALLOW_GROWTH="on")
        self.assertIn("RAG_DAILY_ALLOW_GROWTH=on", (self.fake / "run-arguments").read_text())

    def test_the_web_server_is_told_about_when_the_run_ends_until_the_site_is_back(self):
        (self.fake / "bin" / "date").write_text(
            '#!/bin/bash\n[ "$*" = "-u +%H:%M" ] && { cat "$FAKE/clock"; exit; }\nexec /bin/date "$@"\n')
        (self.fake / "bin" / "date").chmod(0o755)
        # The restart sees the mark still there: the site is not back before it ends.
        (self.fake / "bin" / "systemctl").write_text(
            LOGGER + '[ "$1" = restart ] && cp "$RAG_DATA/public/paused" "$FAKE/paused-at-restart"\nexit 0\n')
        for started, returns in (("03:30", "05:05 UTC"), ("08:09", "09:45 UTC"), ("23:02", "00:40 UTC")):
            for status in (0, 1):
                with self.subTest(started=started, status=status):
                    (self.fake / "clock").write_text(started)
                    self.assertEqual(self.run_daily(status).returncode, status)
                    for moment in ("paused-at-stop", "paused-at-restart"):
                        self.assertEqual((self.fake / moment).read_text(), returns + "\n")
                    self.assertFalse((self.data / "public" / "paused").exists())

    def test_a_run_goes_ahead_without_an_eia_key_so_it_can_report_it(self):
        result = self.run_daily(0)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.fake / "run-eia-key").read_text(), "")

    def test_a_run_whose_ingestion_succeeded_but_whose_api_did_not_come_back_emails_and_fails(self):
        (self.fake / "bin" / "systemctl").write_text(LOGGER + '[ "$1" = restart ] && exit 1\nexit 0\n')
        result = self.run_daily(0)
        self.assertEqual(result.returncode, 1, result.stderr)
        (email,) = self.emails()
        self.assertIn("the API did not come back after the run", email)

    def test_a_run_that_cannot_note_the_bundle_served_does_not_start(self):
        (self.fake / "no-bundle-name").touch()
        result = self.run_daily(0)
        self.assertEqual(result.returncode, 2, result.stderr)
        (email,) = self.emails()
        self.assertIn("Daily ingestion skipped: the served bundle could not be noted", email)
        self.assertFalse([line for line in self.log() if line.startswith("docker")])  # the API was never stopped
        self.assertNotIn("systemctl restart rag-assistant", self.log())
        self.assertFalse((self.root / "daily.pid").exists())


if __name__ == "__main__":
    unittest.main()
