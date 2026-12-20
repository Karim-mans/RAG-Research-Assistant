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


class SeriesScriptTests(unittest.TestCase):
    def test_the_off_switch_runs_beside_the_site_and_stops_or_restarts_nothing(self):
        for given, command in ((["off", "RNGWHHD"], "series off RNGWHHD"),
                               (["headlines", "off", "carbon"], "headlines off carbon")):
            with self.subTest(command=command):
                self.check(given, command)

    def check(self, given, command):
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder)
            for name, text in (("aws", "#!/bin/bash\necho tag-1\n"), ("systemctl", FAKE_LOGGER),
                               ("docker", FAKE_LOGGER + 'echo "$RAG_API_IMAGE $RAG_PUBLIC" >> "$FAKE/log"\n')):
                (fake / name).write_text(text)
                (fake / name).chmod(0o755)
            env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "FAKE": folder, "RAG_PARAMETERS": "/rag",
                   "RAG_API_REPOSITORY": "r/api", "RAG_PROXY_REPOSITORY": "r/proxy"}
            result = subprocess.run(["bash", str(SERVER / "series.sh"), *given], env=env, check=False,
                                    capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((fake / "log").read_text().splitlines(), [
                f"docker compose run --rm --no-deps -T api python -m scripts.deploy {command} "
                "--root /srv/rag/index --public /srv/public", "r/api:tag-1 /data/public"])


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


class RecordBundleTests(unittest.TestCase):
    """deploy/aws/server/record-bundle.sh, which the end of a nightly run and every start call: the bundle a run
    switched to becomes the one to serve, even when the run was killed before it could say so."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "bin").mkdir()
        (self.root / "index").mkdir()
        aws = self.root / "bin" / "aws"
        aws.write_text('''#!/bin/bash
name=$(sed -n 's/.*--name \\/rag\\/\\([^ ]*\\).*/\\1/p' <<< "$*")
case "$2" in
  get-parameter) cat "$FAKE/$name" ;;
  put-parameter) [ ! -e "$FAKE/refuse" ] && echo "${@: -1}" > "$FAKE/$name" ;;
esac
''')
        aws.chmod(0o755)
        self.put("bundle-version", "one")

    def put(self, name, value):
        (self.root / name).write_text(value + "\n")

    def named(self, name="bundle-version"):
        path = self.root / name
        return path.read_text().strip() if path.exists() else None

    def serve(self, bundle):
        (self.root / "index" / "current").unlink(missing_ok=True)
        (self.root / "index" / "current").symlink_to(f"bundles/{bundle}")

    def record(self, *args):
        env = {**os.environ, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.root),
               "RAG_PARAMETERS": "/rag"}
        return subprocess.run(["bash", str(SERVER / "record-bundle.sh"), str(self.root), *args], env=env,
                              capture_output=True, text=True, timeout=60, check=False)

    def test_the_bundle_a_killed_run_switched_to_is_recorded_by_the_next_start(self):
        self.serve("one")
        self.assertEqual(self.record("--run-starts").returncode, 0)
        self.serve("two")  # and then the run is killed
        self.assertEqual(self.record().returncode, 0)
        self.assertEqual((self.named(), self.named("previous-bundle-version")), ("two", "one"))

    def test_a_start_with_no_run_before_it_serves_what_was_asked_for(self):
        self.serve("one")
        self.put("bundle-version", "two")  # a new bundle or a rollback from the Mac
        self.assertEqual(self.record().returncode, 0)
        self.assertEqual((self.named(), self.named("previous-bundle-version")), ("two", None))

    def test_a_bundle_asked_for_after_the_run_was_killed_wins(self):
        self.serve("one")
        self.record("--run-starts")
        self.serve("two")
        self.put("bundle-version", "three")
        self.record()
        self.assertEqual(self.named(), "three")
        self.put("bundle-version", "one")  # and later choices are not held against the old run
        self.record()
        self.assertEqual(self.named(), "one")

    def test_a_record_that_fails_is_tried_again_by_the_next_start(self):
        self.serve("one")
        self.record("--run-starts")
        self.serve("two")
        (self.root / "refuse").touch()
        self.assertNotEqual(self.record().returncode, 0)
        (self.root / "refuse").unlink()
        self.assertEqual(self.record().returncode, 0)
        self.assertEqual(self.named(), "two")

    def test_a_run_that_could_not_note_the_name_still_records_its_switch_at_its_end(self):
        self.serve("one")
        (self.root / "bundle-version").rename(self.root / "hidden")  # the lookup at the run's start fails
        self.assertNotEqual(self.record("--run-starts").returncode, 0)
        (self.root / "hidden").rename(self.root / "bundle-version")
        self.serve("two")
        self.assertEqual(self.record("--run-ends").returncode, 0)
        self.assertEqual((self.named(), self.named("previous-bundle-version")), ("two", "one"))

    def test_without_a_note_only_a_run_s_end_records_what_is_served(self):
        self.serve("one")
        self.put("bundle-version", "two")  # asked for from the Mac; the start has yet to switch
        self.assertEqual(self.record().returncode, 0)
        self.assertEqual(self.named(), "two")
        self.serve("two")
        self.assertEqual(self.record("--run-ends").returncode, 0)  # nothing to change when they agree
        self.assertEqual((self.named(), self.named("previous-bundle-version")), ("two", None))

    def test_the_start_records_before_it_reads_which_bundle_to_serve_and_the_run_notes_it_before_it_begins(self):
        start, daily = ((SERVER / name).read_text() for name in ("start.sh", "daily.sh"))
        self.assertLess(start.index("record-bundle.sh"), start.index("bundle_version=$(parameter bundle-version)"))
        self.assertLess(daily.index("record-bundle.sh\" \"$data\" --run-starts"), daily.index("docker compose run"))
        self.assertIn('record-bundle.sh" "$data" --run-ends', daily)


if __name__ == "__main__":
    unittest.main()
