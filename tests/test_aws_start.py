"""The server's scripts together (deploy/aws/server: start.sh, daily.sh, heartbeat.sh) against a fake `docker`, `aws`,
`curl` and `systemctl`: a nightly run, a deploy, a new bundle and an API that will not start all leave the web server
up, and the heartbeat says what is wrong. Nothing reaches AWS or starts a container; what the web server itself answers
with the API stopped is checked in tests/web_server_container.py."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unittest

import yaml

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
SERVER = DEPLOY / "aws" / "server"
LOGGER = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n'
# Parameters are files under $FAKE/parameters; one that was never set reads as empty.
FAKE_AWS = LOGGER + r'''
arg() { local want=$1; shift; while [ $# -gt 0 ]; do [ "$1" = "$want" ] && { echo "$2"; return; }; shift; done; }
name=$(arg --name "$@")
case "$1 $2" in
  "sns publish")  # $FAKE/no-email: the emails that hold its text cannot be sent, or none when it is empty
    [ ! -e "$FAKE/no-email" ] || [[ "$*" != *"$(cat "$FAKE/no-email")"* ]] || exit 1 ;;
  "s3 sync")
    # From the bucket ($FAKE/bucket) as the real command decides it: a file of the same size counts as the same when
    # the bucket's is newer, or, with --exact-timestamps, only when the times are equal too.
    [ -d "$FAKE/bucket" ] || exit 0
    target=${*: -1}
    for file in "$FAKE"/bucket/*; do
      here=$target/${file##*/}
      if [ -e "$here" ] && [ "$(wc -c < "$file")" = "$(wc -c < "$here")" ] && [ ! "$here" -nt "$file" ]; then
        [[ "$*" == *--exact-timestamps* ]] && [ "$file" -nt "$here" ] || continue
      fi
      cat "$file" > "$FAKE/incoming" && touch -r "$file" "$FAKE/incoming" && mv "$FAKE/incoming" "$here"
    done
    for here in "$target"/*; do [ -e "$FAKE/bucket/${here##*/}" ] || rm "$here"; done ;;
  "ssm get-parameter") cat "$FAKE/parameters/${name##*/}" 2>/dev/null || echo value ;;
  "ssm put-parameter") arg --value "$@" > "$FAKE/parameters/${name##*/}" ;;
  "s3api list-objects-v2") [ ! -e "$FAKE/no-listing" ] || exit 254; cat "$FAKE/newest-copy" 2>/dev/null || echo None ;;
  "ssm get-parameters")
    name=$(arg --names "$@")
    [ ! -e "$FAKE/unread-${name##*/}" ] || exit 254
    [[ "$*" == *site-domain* ]] && echo None || cat "$FAKE/parameters/${name##*/}" 2>/dev/null || echo ;;
esac
exit 0
'''
# A running container is a file $FAKE/running/SERVICE holding its image; every start and stop of one goes to
# $FAKE/containers. `up` with no service named starts both, the API first. $FAKE/api-broken: the API never gets healthy.
# $FAKE/proxy-broken: the web server does not start. `compose run` does to the disk what the command in it would.
FAKE_DOCKER = LOGGER + r'''
event() { echo "$*" >> "$FAKE/containers"; }
start() {  # start SERVICE IMAGE FORCED
  if [ -e "$FAKE/running/$1" ] && [ "$(cat "$FAKE/running/$1")" = "$2" ] && [ -z "$3" ]; then return; fi
  event "start $1"
  echo "$2" > "$FAKE/running/$1"
}
[ "$1" = login ] && cat > /dev/null
[ "$1" = images ] && cat "$FAKE/images" 2>/dev/null
[ "$1" = compose ] || exit 0
command=$2; shift 2
case "$command" in
  stop|down|restart|rm)
    [ $# -gt 0 ] || set -- api proxy
    for service in "$@"; do event "$command $service"; rm -f "$FAKE/running/$service"; done ;;
  up)
    forced=; services=
    while [ $# -gt 0 ]; do
      case "$1" in --wait-timeout) shift ;; --force-recreate) forced=yes ;; -*) ;; *) services="$services $1" ;; esac
      shift
    done
    for service in ${services:-api proxy}; do
      if [ "$service" = api ]; then
        if [ -e "$FAKE/api-broken" ]; then event "fail api"; rm -f "$FAKE/running/api"; exit 1; fi
        start api "$RAG_API_IMAGE" "$forced"
      elif [ -e "$FAKE/proxy-broken" ]; then event "fail proxy"; rm -f "$FAKE/running/proxy"; exit 1
      else
        start proxy "$RAG_PROXY_IMAGE" "$forced"
      fi
    done ;;
  run)
    serve() { mkdir -p "$RAG_DATA/index/bundles/$1"; ln -sfn "bundles/$1" "$RAG_DATA/index/current"; }
    while [ $# -gt 0 ]; do
      case "$1" in
        switch|install) serve "$2" ;;
        publish)
          version=$(basename "$(readlink "$RAG_DATA/index/current")")
          mkdir -p "$RAG_PUBLIC/forecasts/$version"
          echo '{}' > "$RAG_PUBLIC/forecasts/$version/index.json"
          printf '{"version": "%s", "previous": null}' "$version" > "$RAG_PUBLIC/forecasts/current.json" ;;
        scripts.daily) [ ! -e "$FAKE/night-bundle" ] || serve "$(cat "$FAKE/night-bundle")" ;;
      esac
      shift
    done ;;
esac
exit 0
'''
# The web server: nothing answers without it; it serves the page and the public files, and passes the health check on.
FAKE_CURL = LOGGER + r'''
path=/${*: -1}; path=/${path#*://*/}
[ -e "$FAKE/running/proxy" ] || { printf 000; exit 7; }
case "$path" in
  /api/health) [ -e "$FAKE/running/api" ] && printf 200 || printf 502 ;;
  /api/forecasts/*) [ -s "$RAG_PUBLIC/forecasts/${path#/api/forecasts/}" ] && printf 200 || printf 404 ;;
  /) [ -e "$FAKE/page-broken" ] && printf 404 || printf 200 ;;
esac
'''
# `systemctl restart rag-assistant` is the start script, as on the server. $FAKE/starting: that start is still going.
FAKE_SYSTEMCTL = LOGGER + '''[ "$*" != "restart rag-assistant" ] || exec bash "$SERVER/start.sh"
[ "$*" != "is-active rag-assistant" ] || { [ -e "$FAKE/starting" ] && echo activating || echo active; }
'''
# The room left in MB on the disk asked about: $FAKE/free-system for /, $FAKE/free-data for the rest.
FAKE_DF = '''#!/bin/bash
[ "${*: -1}" = / ] && disk=system || disk=data
free=$(cat "$FAKE/free-$disk") || exit 1
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/disk 41152736 1 $((free * 1024)) 1% /"
'''
FAKE_INSTALL = '#!/bin/bash\nfor path in "$@"; do case "$path" in /*) mkdir -p "$path" ;; esac; done\n'


class ServerTest(unittest.TestCase):
    """A server already serving images "one" with bundle "v1"."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake, self.data = self.root / "fake", self.root / "data"
        self.public = self.data / "public"
        for folder in ("bin", "parameters", "running"):
            (self.fake / folder).mkdir(parents=True)
        for folder in ("chroma", "archive", "store"):
            (self.data / folder).mkdir(parents=True)
        (self.data / "archive" / "eia.sqlite3").write_text("archive")
        tools = {"aws": FAKE_AWS, "docker": FAKE_DOCKER, "curl": FAKE_CURL, "systemctl": FAKE_SYSTEMCTL,
                 "install": FAKE_INSTALL, "df": FAKE_DF}
        self.free(data=11000, system=6000)
        for name in ("cp", "chown", "flock", "swapon", "swapoff", "mkswap"):
            tools[name] = LOGGER
        tools["fallocate"] = LOGGER + 'touch "$3"\n'
        for name, text in tools.items():
            (self.fake / "bin" / name).write_text(text)
            (self.fake / "bin" / name).chmod(0o755)
        self.server = SERVER
        self.publish(images="one", bundle="v1")
        result = self.script("start.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.containers()  # what follows starts from here

    def free(self, **megabytes):
        for disk, left in megabytes.items():
            (self.fake / f"free-{disk}").write_text(f"{left}\n")

    def publish(self, *, images=None, bundle=None):
        """What site.sh names in Parameter Store before it restarts the site."""
        for name, value in (("image-tag", images), ("bundle-version", bundle)):
            if value:
                (self.fake / "parameters" / name).write_text(value + "\n")

    def script(self, name, *arguments):
        env = {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "SERVER": str(self.server), "RAG_BUCKET": "b", "RAG_PARAMETERS": "/rag", "RAG_API_REPOSITORY": "r/api",
               "RAG_PROXY_REPOSITORY": "r/proxy", "RAG_SITE_DATA": str(self.data), "RAG_DAILY_DATA": str(self.data),
               "RAG_PUBLIC": str(self.public), "RAG_SITE_DOMAIN_FILE": str(self.root / "site-domain"),
               "RAG_DAILY_PID_FILE": str(self.root / "daily.pid"), "RAG_DAILY_LOCK": str(self.root / "daily.lock"),
               "RAG_DISK_MARKS": str(self.root / "disk-marks")}
        return subprocess.run(["bash", str(self.server / name), *arguments], env=env, capture_output=True, text=True, timeout=60,
                              check=False)

    def containers(self):
        """The starts and stops of containers since the last call."""
        log = self.fake / "containers"
        events = log.read_text().splitlines() if log.exists() else []
        log.unlink(missing_ok=True)
        return events

    def running(self):
        return {path.name: path.read_text().strip() for path in (self.fake / "running").iterdir()}

    def healthy_minutes(self):
        """How many healthy minutes one heartbeat reports."""
        log = self.fake / "log"
        log.unlink(missing_ok=True)
        result = self.script("heartbeat.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        return sum(line.startswith("aws cloudwatch put-metric-data") for line in log.read_text().splitlines())

    def assert_failed_not_paused(self):
        """Visitors get the error, not a promised return, and the alarm hears nothing."""
        self.assertFalse((self.public / "paused").exists())
        self.assertEqual(self.healthy_minutes(), 0)

    def break_the_api(self, broken=True):
        flag = self.fake / "api-broken"
        if broken:
            flag.touch()
        else:
            flag.unlink()


class StartTests(ServerTest):
    def test_an_empty_data_disk_gets_the_newest_nights_archive_and_the_macs_only_before_the_first_night(self):
        archive = self.data / "archive" / "eia.sqlite3"
        for newest, fetched in (("backups/2026-12-20/eia.sqlite3\n", "s3://b/backups/2026-12-20/eia.sqlite3"),
                                ("None\n", "s3://b/archive/eia.sqlite3")):
            archive.unlink()
            (self.fake / "newest-copy").write_text(newest)
            self.script("start.sh")
            (line,) = [line for line in (self.fake / "log").read_text().splitlines()
                       if line.startswith("aws s3 cp") and "eia.sqlite3" in line]
            self.assertIn(fetched, line)
            (self.fake / "log").unlink()
            archive.write_text("archive")

    def test_a_listing_that_fails_does_not_bring_back_the_macs_old_archive(self):
        (self.data / "archive" / "eia.sqlite3").unlink()
        (self.fake / "no-listing").touch()
        self.assertNotEqual(self.script("start.sh").returncode, 0)
        self.assertNotIn("archive/eia.sqlite3 ", (self.fake / "log").read_text())

    def test_the_server_keeps_the_bundle_a_rollback_would_serve(self):
        prune = "docker compose exec -T api python -m scripts.deploy prune --root /srv/rag/index"
        for named, unread, expected in ((None, False, [prune]), ("v0", False, [f"{prune} --rollback-to v0"]), ("v0", True, [])):
            with self.subTest(named=named, unread=unread):
                if named:
                    (self.fake / "parameters" / "previous-bundle-version").write_text(named + "\n")
                if unread:
                    (self.fake / "unread-previous-bundle-version").touch()
                (self.fake / "log").unlink()
                self.assertEqual(self.script("start.sh").returncode, 0)
                self.assertEqual([line for line in (self.fake / "log").read_text().splitlines() if " prune --root" in line], expected)

    def test_a_new_bundle_recreates_only_the_api(self):
        self.publish(bundle="v2")
        result = self.script("start.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.containers(), ["stop api", "start api"])

    def test_the_images_a_rollback_serves_stay_on_the_server_while_new_ones_are_tried(self):
        for previous in ("one", "one new-untried zero"):  # as site.sh names them after a deploy, and during it
            with self.subTest(previous=previous):
                (self.fake / "images").write_text("two\none\nzero\n")
                (self.fake / "parameters" / "previous-image-tag").write_text(previous + "\n")
                self.publish(images="two")
                (self.fake / "log").unlink()
                self.assertEqual(self.script("start.sh").returncode, 0)
                removed = [line for line in (self.fake / "log").read_text().splitlines() if "docker rmi" in line]
                self.assertEqual(removed, ["docker rmi r/api:zero", "docker rmi r/proxy:zero"])

    def test_the_web_server_starts_while_the_api_does_not(self):
        (self.fake / "running" / "api").unlink()
        (self.fake / "running" / "proxy").unlink()
        self.break_the_api()
        self.assertNotEqual(self.script("start.sh").returncode, 0)
        self.assertEqual(self.running(), {"proxy": "r/proxy:one"})

    def test_compose_itself_does_not_make_the_web_server_wait_for_the_api(self):
        services = yaml.safe_load((DEPLOY / "compose.yaml").read_text())["services"]
        self.assertNotIn("depends_on", services["proxy"])

    def test_a_web_server_that_will_not_start_fails_the_start_but_not_the_new_bundle_s_api(self):
        # A retry finds the bundle already switched, so it would leave an API still on the old one as it is.
        (self.fake / "proxy-broken").touch()
        self.publish(bundle="v2")
        self.assertNotEqual(self.script("start.sh").returncode, 0)
        self.assertEqual(self.containers(), ["stop api", "fail proxy", "start api"])

    def test_an_api_that_will_not_start_leaves_the_web_server_up_and_the_next_start_recovers(self):
        for change, undo in (({"images": "two"}, {"images": "one"}), ({"bundle": "v2"}, {"bundle": "v1"})):
            with self.subTest(change=change):
                self.publish(**change)  # a deploy or a new bundle
                self.break_the_api()
                self.assertNotEqual(self.script("start.sh").returncode, 0)
                self.assertIn("proxy", self.running())
                self.assert_failed_not_paused()
                self.publish(**undo)  # the rollback, whose API will not start either
                self.assertNotEqual(self.script("start.sh").returncode, 0)
                self.assertEqual(self.running(), {"proxy": "r/proxy:one"})
                self.assert_failed_not_paused()
                self.break_the_api(False)
                self.assertEqual(self.script("start.sh").returncode, 0)
                self.assertEqual(self.running(), {"api": "r/api:one", "proxy": "r/proxy:one"})
                self.assertEqual(json.loads((self.public / "forecasts" / "current.json").read_text())["version"], "v1")
                self.assertNotIn("stop proxy", self.containers())
                self.assertEqual(self.healthy_minutes(), 1)

    def test_a_deploy_keeps_the_nightly_run_s_installed_units_current(self):
        (self.fake / "log").unlink()
        self.assertEqual(self.script("start.sh").returncode, 0)
        self.assertTrue([line for line in (self.fake / "log").read_text().splitlines()
                         if line.startswith("cp ") and "daily-run.service" in line])


class ServerFilesTests(ServerTest):
    """A server whose files came from the bucket, where a deploy or a rollback puts a release's files (site.sh)."""

    def setUp(self):
        super().setUp()
        self.server, self.bucket = self.root / "server", self.fake / "bucket"
        self.bucket.mkdir()
        self.releases = 0
        self.release({path.name: path.read_text() for path in SERVER.iterdir()})
        shutil.copytree(self.bucket, self.server)

    def release(self, files):
        """Every file goes to the bucket again at each release, changed or not."""
        self.releases += 1
        for name, text in files.items():
            (self.bucket / name).write_text(text)
            os.utime(self.bucket / name, (1_700_000_000 + 60 * self.releases,) * 2)

    def start(self):
        """As the server's service starts the site: its own sync, as the template wrote it, and then the script."""
        (command,) = re.findall(r"ExecStartPre=/usr/bin/(aws .*)", (DEPLOY / "aws" / "template.yaml").read_text())
        command = command.replace("${Bucket}", "b").replace("/opt/rag/server/", f"{self.server}/")
        subprocess.run(["bash", "-c", command], check=True,
                       env={**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake)})
        result = self.script("start.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_a_changed_script_of_the_same_length_is_applied_and_so_is_its_rollback(self):
        before = {path.name: path.read_text() for path in self.bucket.iterdir()}
        after = {**before, "start.sh": before["start.sh"].replace("Serving images", "SERVING images"),
                 "heartbeat.sh": before["heartbeat.sh"].replace("healthy", "HEALTHY")}
        for files, says in ((after, "SERVING images one"), (before, "Serving images one")):
            with self.subTest(says=says):
                self.release(files)
                self.assertIn(says, self.start())
                self.assertEqual({path.name: path.read_text() for path in self.server.iterdir()}, files)

    def test_a_release_s_new_script_arrives_and_one_no_longer_in_the_bucket_goes(self):
        self.release({"rag-new.timer": "[Timer]\n"})
        self.start()
        self.assertTrue((self.server / "rag-new.timer").exists())
        (self.bucket / "rag-new.timer").unlink()
        self.start()
        self.assertFalse((self.server / "rag-new.timer").exists())

    def test_files_that_cannot_be_fetched_stop_the_start_with_the_site_as_it_was(self):
        (self.fake / "bin" / "aws").write_text('#!/bin/bash\n[ "$1 $2" != "s3 sync" ]\n')
        self.assertNotEqual(self.script("start.sh").returncode, 0)
        self.assertEqual(self.containers(), [])


class NightlyRunTests(ServerTest):
    def test_a_nightly_run_that_switches_the_bundle_stops_and_starts_only_the_api(self):
        (self.fake / "night-bundle").write_text("v2")
        result = self.script("daily.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.containers(), ["stop api", "start api"])
        self.assertEqual(json.loads((self.public / "forecasts" / "current.json").read_text())["version"], "v2")

    def test_an_api_that_will_not_start_after_the_run_leaves_the_web_server_up_and_the_pause_over(self):
        self.break_the_api()
        self.script("daily.sh")
        self.assertEqual(self.containers(), ["stop api", "fail api"])
        self.assertEqual(self.running(), {"proxy": "r/proxy:one"})
        self.assert_failed_not_paused()


class HeartbeatTests(ServerTest):
    """The pages count at any time of the day: the API answers its health check without them."""

    def test_the_minute_counts_while_the_pages_are_served(self):
        self.assertEqual(self.healthy_minutes(), 1)

    def test_a_dead_web_server_is_not_counted(self):
        (self.fake / "running" / "proxy").unlink()
        self.assertEqual(self.healthy_minutes(), 0)

    def test_a_page_that_is_not_served_is_not_counted(self):
        (self.fake / "page-broken").touch()
        self.assertEqual(self.healthy_minutes(), 0)

    def test_a_missing_data_file_is_not_counted(self):
        index = self.public / "forecasts" / "v1" / "index.json"
        index.rename(index.with_name("cards.json"))
        self.assertEqual(self.healthy_minutes(), 0)
        index.parent.rename(self.public / "forecasts" / "gone")
        self.assertEqual(self.healthy_minutes(), 0)
        (self.public / "forecasts" / "current.json").unlink()
        self.assertEqual(self.healthy_minutes(), 0)

    def test_a_bundle_with_no_forecast_files_still_counts(self):
        (self.public / "forecasts" / "v1" / "index.json").unlink()
        self.assertEqual(self.healthy_minutes(), 1)

    def test_with_no_api_or_no_room_for_a_question_the_minute_is_not_counted(self):
        self.free(data=99)  # each question is saved, so none is answered, while the health check is fine
        self.assertEqual(self.healthy_minutes(), 0)
        self.free(data=100)
        self.assertEqual(self.healthy_minutes(), 1)
        (self.fake / "free-data").unlink()  # room that cannot be read is not a full disk
        self.assertEqual(self.healthy_minutes(), 1)
        (self.fake / "running" / "api").unlink()
        self.assertEqual(self.healthy_minutes(), 0)


class HeartbeatDuringTheRunTests(HeartbeatTests):
    """The API is stopped on purpose, so the heartbeat asks only for what should still be there."""

    def setUp(self):
        super().setUp()
        (self.fake / "running" / "api").unlink()
        (self.root / "daily.pid").write_text(f"{os.getpid()}\n")

    def test_with_no_api_or_no_room_for_a_question_the_minute_is_not_counted(self):
        for left in (99, 11000):  # neither is needed for the pages, and the run reports a full disk itself
            self.free(data=left)
            self.assertEqual(self.healthy_minutes(), 1)

    def test_the_minute_counts_until_the_site_is_back(self):
        (self.root / "daily.pid").write_text(f"{os.getpid()} restarting\n")
        self.assertEqual(self.healthy_minutes(), 1)


class DiskWatchTests(ServerTest):
    """deploy/aws/server/disk-watch.sh, which emails while a disk still has some room."""

    def emails(self, *, status=0):
        """The disks and the room left that one check emails about, or tries to."""
        (self.fake / "log").unlink(missing_ok=True)
        result = self.script("disk-watch.sh")
        self.assertEqual(result.returncode, status, result.stderr)
        log = self.fake / "log"
        return re.findall(r"--subject The server's disk (\S+) is getting full: (\d+) MB left", log.read_text() if log.exists() else "")

    def setUp(self):
        super().setUp()
        self.quiet = self.limit()

    def limit(self):
        """The room below which the data disk is emailed about between runs: what a run needs, and 2,000 MB."""
        return int(self.script("run-needs.sh", str(self.data)).stdout) + 2000

    def test_a_disk_with_room_sends_nothing(self):
        self.assertEqual(self.emails(), [])
        self.free(data=self.quiet, system=2000)
        self.assertEqual(self.emails(), [])

    def test_the_email_comes_earlier_as_the_index_grows(self):
        self.free(data=self.quiet)
        with open(self.data / "index" / "current" / "corpus.sqlite3", "wb") as bundle:
            bundle.write(b"x" * 8 * 2**20)
        self.assertEqual(self.emails(), [(str(self.data), str(self.quiet))])
        self.assertAlmostEqual(self.limit(), self.quiet + 8, delta=1)

    def test_each_disk_that_gets_full_is_emailed_once_a_day(self):
        self.free(data=self.quiet - 1)
        self.assertEqual(self.emails(), [(str(self.data), str(self.quiet - 1))])
        self.free(data=1200)
        self.assertEqual(self.emails(), [])
        self.free(system=1999)
        self.assertEqual(self.emails(), [("/", "1999")])
        self.assertEqual(self.emails(), [])
        for hours, emails in ((23, []), (25, [(str(self.data), "1200"), ("/", "1999")])):
            for mark in (self.root / "disk-marks").iterdir():
                os.utime(mark, (time.time() - hours * 3600,) * 2)
            self.assertEqual(self.emails(), emails)

    def test_a_run_that_starts_in_between_does_not_make_it_a_second_email_that_day(self):
        self.free(data=900, system=400)  # low enough for an email both between runs and during one
        both = [(str(self.data), "900"), ("/", "400")]
        self.assertEqual(self.emails(), both)
        (self.root / "daily.pid").write_text(f"{os.getpid()}\n")
        self.assertEqual(self.emails(), [])
        shutil.rmtree(self.root / "disk-marks")
        self.assertEqual(self.emails(), both)
        (self.root / "daily.pid").unlink()
        self.assertEqual(self.emails(), [])

    def test_the_room_a_night_a_deploy_or_a_new_bundle_takes_for_a_while_is_not_reported_but_a_nearly_full_disk_is(self):
        def night():
            (self.root / "daily.pid").write_text(f"{os.getpid()}\n")
        for busy in (night, (self.fake / "starting").touch):
            with self.subTest(busy=busy):
                busy()
                self.free(data=1000, system=900)  # /data at a night's lowest, the system disk with a third release's images
                self.assertEqual(self.emails(), [])
                self.free(data=999, system=499)
                self.assertEqual(self.emails(), [(str(self.data), "999"), ("/", "499")])
                shutil.rmtree(self.root / "disk-marks")
                (self.root / "daily.pid").unlink(missing_ok=True)

    def test_an_email_that_could_not_be_sent_is_tried_again_and_does_not_hold_up_the_other_disk_s(self):
        self.free(data=500, system=400)
        for refused, again in ((f"disk {self.data} is", [(str(self.data), "500")]), ("disk / is", [("/", "400")])):
            with self.subTest(refused=refused):
                (self.fake / "no-email").write_text(refused)
                self.assertEqual(self.emails(status=1), [(str(self.data), "500"), ("/", "400")])
                (self.fake / "no-email").unlink()
                self.assertEqual(self.emails(), again)
                shutil.rmtree(self.root / "disk-marks")

    def test_a_disk_whose_room_cannot_be_read_does_not_hold_up_the_other(self):
        self.free(data=500, system=400)
        for unread, told in (("data", [("/", "400")]), ("system", [(str(self.data), "500")])):
            with self.subTest(unread=unread):
                (self.fake / f"free-{unread}").rename(self.fake / "aside")
                self.assertEqual(self.emails(status=1), told)
                (self.fake / "aside").rename(self.fake / f"free-{unread}")
                shutil.rmtree(self.root / "disk-marks")

    def test_the_email_fits_and_names_a_section_the_guide_has(self):
        self.free(data=500)
        self.emails()
        (email,) = [line for line in (self.fake / "log").read_text().splitlines() if line.startswith("aws sns publish")]
        self.assertLessEqual(len("The server's disk /data is getting full: 10240 MB left"), 100)  # SNS's limit
        section = re.search(r'docs/aws\.md, "([^"]+)"', email).group(1)
        self.assertTrue(f"\n### {section}\n" in (DEPLOY.parent / "docs" / "aws.md").read_text(), section)


if __name__ == "__main__":
    unittest.main()
