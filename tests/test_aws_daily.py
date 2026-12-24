"""The server's daily run script (deploy/aws/server/daily.sh) against a fake `aws`, `docker`, `systemctl` and swap
tools: whatever the run did, the failure email goes out and the site is restarted, and the archive copy the run
took goes to the bucket. Nothing reaches AWS or starts a container."""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

SERVER = Path(__file__).resolve().parents[1] / "deploy" / "aws" / "server"
LOGGER = '#!/bin/bash\necho "$(basename "$0") $*" >> "$FAKE/log"\n'
# Parameters answer "value"; every call is logged.
# The optional EIA and BEA keys are asked for with get-parameters; $FAKE/eia-key and $FAKE/bea-key hold them once stored.
FAKE_AWS = LOGGER + r'''
[ "$1 $2" = "sns publish" ] && [[ "${@: -1}" == file://* ]] && message="${@: -1}" && cp "${message#file://}" "$FAKE/last-email"
[ -e "$FAKE/no-images" ] && [[ "$*" == *"/rag/image-tag"* ]] && exit 254
[ -e "$FAKE/no-email" ] && [ "$1 $2" = "sns publish" ] && exit 1
[ -e "$FAKE/no-bundle-name" ] && [[ "$*" == *"/rag/bundle-version"* ]] && exit 254
[ "$1 $2" = "ssm get-parameter" ] && echo value
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/eia-api-key"* ]] && { cat "$FAKE/eia-key" 2>/dev/null || echo; }
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/bea-api-key"* ]] && { cat "$FAKE/bea-key" 2>/dev/null || echo; }
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/daily-explanations"* ]] \
  && { cat "$FAKE/explanations" 2>/dev/null || echo off; }
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/daily-news-attention"* ]] \
  && { cat "$FAKE/news-attention" 2>/dev/null || echo off; }
[ "$1 $2" = "ssm get-parameters" ] && [[ "$*" == *"/rag/daily-briefing-trials"* ]] \
  && { cat "$FAKE/briefing-trials" 2>/dev/null || echo off; }
exit 0
'''
# `docker compose run` is the run itself: it exits with $FAKE/run-status and, if $FAKE/takes-backup exists, leaves
# the archive copy its backup step makes.
FAKE_DOCKER = LOGGER + r'''
[ "$2" = stop ] && [ -e "$FAKE/api-will-not-stop" ] && exit 1
[ "$1 $2" = "stop --time" ] && { touch "$FAKE/container-stopped"; exit 0; }
if [ "$2" = run ] && [ -e "$FAKE/runs-on" ]; then  # as the real one: only `docker stop` ends the container
  trap '' TERM
  touch "$FAKE/container-started"
  until [ -e "$FAKE/container-stopped" ]; do sleep 0.05; done
  sleep 0.3
  echo "container gone" >> "$FAKE/log"
  exit 137
fi
[ "$2" = stop ] && cat "$RAG_DATA/public/paused" > "$FAKE/paused-at-stop"
if [ "$2" = run ]; then
  printf %s "$EIA_API_KEY" > "$FAKE/run-eia-key"
  printf %s "$BEA_API_KEY" > "$FAKE/run-bea-key"
  echo "$*" > "$FAKE/run-arguments"
  cp "$FAKE/swaps" "$FAKE/swaps-during-run"
  if [ -e "$FAKE/takes-backup" ]; then
    mkdir -p "$RAG_DATA/archive/backups"
    touch "$RAG_DATA/archive/backups/daily-20261216T033000Z-before-daily.sqlite3"
  fi
  exit "$(cat "$FAKE/run-status")"
fi
exit 0
'''
# The nightly timer is on unless $FAKE/switched-off exists, and installed unless $FAKE/not-installed does.
FAKE_SYSTEMCTL = LOGGER.replace("\n", '\n[ "$1" = is-enabled ] && { [ ! -e "$FAKE/switched-off" ]; exit; }\n'
                                 '[ "$1" = cat ] && { [ ! -e "$FAKE/not-installed" ]; exit; }\n', 1)
# $FAKE/disk-full holds how many more files there is room for.
FAKE_FALLOCATE = LOGGER + r'''touch "$3"
[ -e "$FAKE/disk-full" ] || exit 0
room=$(cat "$FAKE/disk-full")
[ "$room" -gt 0 ] && echo $((room - 1)) > "$FAKE/disk-full"
'''
# The swap files that are on are the lines of $FAKE/swaps. As the real ones: a file that is on cannot be switched on
# again, nor one that is off switched off.
FAKE_SWAPON = LOGGER + r'''[[ "$1" == --show=* ]] && { cat "$FAKE/swaps"; exit; }
! grep -qxF "$1" "$FAKE/swaps" && [ -s "$1" ] && echo "$1" >> "$FAKE/swaps"
'''
FAKE_SWAPOFF = LOGGER + r'''[ ! -e "$FAKE/swap-in-use" ] || [ "$1" != "$(cat "$FAKE/swap-in-use")" ] || exit 1
grep -qxF "$1" "$FAKE/swaps" || exit 1
{ grep -vxF "$1" "$FAKE/swaps" || true; } > "$FAKE/swaps.new"
mv "$FAKE/swaps.new" "$FAKE/swaps"
'''
FAKE_MKSWAP = LOGGER + 'echo swap > "$1"\n'
# The data disk has as many MB free as $FAKE/free says; without the file, plenty.
FAKE_DF = LOGGER + r'''echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/nvme1n1 41152736 1 $(( $(cat "$FAKE/free" 2>/dev/null || echo 20000) * 1024 )) 1% /data"
'''


class ServerScripts(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = self.root / "fake"
        self.data = self.root / "data"
        (self.fake / "bin").mkdir(parents=True)
        (self.data / "chroma").mkdir(parents=True)
        (self.data / "archive").mkdir()
        (self.data / "index").mkdir()
        (self.fake / "swaps").touch()
        tools = {"aws": FAKE_AWS, "docker": FAKE_DOCKER}
        tools |= {"flock": LOGGER, "swapon": FAKE_SWAPON, "swapoff": FAKE_SWAPOFF, "mkswap": FAKE_MKSWAP}
        tools |= {"systemctl": FAKE_SYSTEMCTL, "fallocate": FAKE_FALLOCATE, "df": FAKE_DF}
        for name, text in tools.items():
            (self.fake / "bin" / name).write_text(text)
            (self.fake / "bin" / name).chmod(0o755)

    def environment(self, **settings):
        return {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "RAG_BUCKET": "site-bucket", "RAG_PARAMETERS": "/rag", "RAG_API_REPOSITORY": "r/api",
               "RAG_PROXY_REPOSITORY": "r/proxy", "RAG_DAILY_DATA": str(self.data),
               "RAG_DAILY_PID_FILE": str(self.root / "daily.pid"), "RAG_DAILY_LOCK": str(self.root / "daily.lock"), **settings}

    def script(self, name, **settings):
        return subprocess.run(["bash", str(SERVER / name)], env=self.environment(**settings), capture_output=True,
                              text=True, timeout=60, check=False)

    def run_daily(self, status, **settings):
        (self.fake / "run-status").write_text(str(status))
        return self.script("daily.sh", **settings)

    def log(self):
        return (self.fake / "log").read_text().splitlines()

    def emails(self):
        return [line for line in self.log() if line.startswith("aws sns publish")]

    @property
    def ended(self):
        return self.data / "daily-run-ended"


class DailyScriptTests(ServerScripts):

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

    def test_the_news_attention_switch_reaches_the_run_and_is_off_until_set(self):
        self.run_daily(0)
        self.assertIn("RAG_DAILY_NEWS_ATTENTION=off", (self.fake / "run-arguments").read_text())
        (self.fake / "news-attention").write_text("on\n")
        self.run_daily(0)
        self.assertIn("RAG_DAILY_NEWS_ATTENTION=on", (self.fake / "run-arguments").read_text())

    def test_the_briefing_trials_switch_reaches_the_run_and_is_off_until_set(self):
        self.run_daily(0)
        self.assertIn("RAG_DAILY_BRIEFING_TRIALS=off", (self.fake / "run-arguments").read_text())
        (self.fake / "briefing-trials").write_text("2026-12-27\n")
        self.run_daily(0)
        self.assertIn("RAG_DAILY_BRIEFING_TRIALS=2026-12-27", (self.fake / "run-arguments").read_text())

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

    def assert_did_not_start(self, doing):
        (self.fake / "log").unlink(missing_ok=True)
        self.assertNotEqual(self.run_daily(0).returncode, 0)
        (email,) = self.emails()
        self.assertIn("--subject Daily ingestion did not start", email)
        self.assertIn(doing, (self.fake / "last-email").read_text())
        self.assertFalse([line for line in self.log() if line.startswith("docker")])  # the site was never touched
        self.assertNotIn("systemctl restart rag-assistant", self.log())
        self.assertFalse((self.root / "daily.pid").exists())
        self.assertTrue(self.ended.exists())  # Karim has been told, so the morning's check need not say it again

    def test_a_run_without_a_vector_store_emails(self):
        (self.data / "chroma").rmdir()
        self.assert_did_not_start("while looking for the vector store")

    def test_a_run_that_cannot_read_a_parameter_emails(self):
        (self.fake / "no-images").touch()
        self.assert_did_not_start("while reading the site's parameters")

    def test_a_run_with_no_room_for_its_swap_emails_every_night_until_there_is(self):
        for room, made in ((0, []), (1, ["swapfile"])):  # for neither file, then for one of the two
            with self.subTest(room=room):
                (self.fake / "disk-full").write_text(f"{room}\n")
                for _ in range(2):  # what the first left half made does not pass for a swap file on the second
                    self.assert_did_not_start("is the disk full?")
                self.assertEqual([path.name for path in self.data.glob("swapfile*")], made)
                self.assertEqual(self.swaps(), [])
        (self.fake / "disk-full").unlink()
        self.assertEqual(self.run_daily(0).returncode, 0)

    def fill(self, name, megabytes):
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * megabytes * 2**20)

    def assert_needs(self, megabytes):
        """The run starts with this much free, give or take 5 MB, and with less it does not."""
        for free, starts in ((megabytes - 5, False), (megabytes + 5, True)):
            with self.subTest(free=free):
                (self.fake / "free").write_text(str(free))
                (self.fake / "log").unlink(missing_ok=True)
                result = self.run_daily(0)
                self.assertEqual((result.returncode, "systemctl restart rag-assistant" in self.log()),
                                 (0, True) if starts else (2, False), result.stderr)

    def test_a_run_whose_new_index_would_not_fit_does_not_start(self):
        self.fill("index/bundles/v1/chroma/chroma.sqlite3", 10)
        self.fill("index/bundles/v1/corpus.sqlite3", 10)
        self.fill("index/bundles/v0/corpus.sqlite3", 10)  # the bundle before: there already, so no part of the need
        (self.data / "index/current").symlink_to("bundles/v1")
        self.fill("chroma/chroma.sqlite3", 20)
        self.fill("chroma/0a1b/data_level0.bin", 10)  # only the store's database is copied a second time
        self.assert_needs(540)  # the served bundle, that database, and 500 for the night

        (self.fake / "log").unlink()
        (self.fake / "free").write_text("400")
        self.assertEqual(self.run_daily(0).returncode, 2)
        (email,) = self.emails()
        self.assertIn("--subject Daily ingestion skipped: the data disk is too full", email)
        text = (self.fake / "last-email").read_text()
        self.assertRegex(text, r"has 400 MB free at .* a run needs about 54\d MB")
        self.assertTrue("\n### When a disk is getting full\n" in (SERVER.parents[2] / "docs/aws.md").read_text())
        self.assertIn("When a disk is getting full", text)
        self.assertFalse([line for line in self.log() if line.startswith("docker")])  # the site was never touched
        self.assertEqual(self.swaps(), [])
        self.assertFalse((self.root / "daily.pid").exists())
        self.assertTrue(self.ended.exists())  # Karim has been told, so the morning's check need not say it again

    def test_what_a_killed_run_left_staged_does_not_keep_the_next_ones_from_starting(self):
        self.fill("index/bundles/v1/corpus.sqlite3", 20)
        (self.data / "index/current").symlink_to("bundles/v1")
        self.fill("chroma/chroma.sqlite3", 20)
        self.fill("index/.staging-a/corpus.sqlite3", 15)
        self.fill("index/.staging-b/chroma-full/chroma.sqlite3", 15)
        self.assert_needs(510)  # the next run deletes both before it needs the room

    def test_a_server_with_no_index_yet_can_run(self):
        self.assert_needs(500)

    def swaps(self, moment="swaps"):
        return [Path(line).name for line in (self.fake / moment).read_text().splitlines()]

    def test_both_swap_files_are_on_for_the_run_and_off_however_it_ends(self):
        for status in (0, 1, 137):
            with self.subTest(status=status):
                self.assertEqual(self.run_daily(status).returncode != 0, status != 0)
                self.assertEqual(self.swaps("swaps-during-run"), ["swapfile", "swapfile-extra"])
                self.assertEqual(self.swaps(), [])
                log = self.log()  # off before the API, which needs none of it, loads its index again
                self.assertLess(log.index(f"swapoff {self.data}/swapfile-extra"), log.index("systemctl restart rag-assistant"))
                (self.fake / "log").unlink()
        self.assertEqual(sorted(path.name for path in self.data.glob("swapfile*")), ["swapfile", "swapfile-extra"])

    def test_the_swap_files_already_there_are_used_as_they_are_also_one_that_is_on(self):
        for name in ("swapfile", "swapfile-extra"):
            (self.data / name).write_text("made earlier")
        for on in ("swapfile", "swapfile-extra"):  # by hand, or by a run that was killed outright
            with self.subTest(on=on):
                (self.fake / "swaps").write_text(f"{self.data}/{on}\n")
                self.assertEqual(self.run_daily(0).returncode, 0)
                self.assertEqual(sorted(self.swaps("swaps-during-run")), ["swapfile", "swapfile-extra"])
                self.assertEqual(self.swaps(), [])
                self.assertEqual((self.data / on).read_text(), "made earlier")
        self.assertFalse([line for line in self.log() if line.startswith(("fallocate", "mkswap"))])

    def test_a_run_that_stops_before_the_site_is_touched_switches_both_off_too(self):
        (self.fake / "no-bundle-name").touch()
        self.assertEqual(self.run_daily(0).returncode, 2)
        self.assertEqual(len([line for line in self.log() if line.startswith(f"swapon {self.data}")]), 2)
        self.assertEqual(self.swaps(), [])

    def test_a_swap_file_that_will_not_go_off_leaves_neither_the_other_on_nor_the_site_down(self):
        (self.fake / "swap-in-use").write_text(f"{self.data}/swapfile")
        self.assertEqual(self.run_daily(0).returncode, 0)
        self.assertEqual(self.swaps(), ["swapfile"])
        self.assertIn("systemctl restart rag-assistant", self.log())

    def test_a_run_that_cannot_stop_the_api_emails_and_restarts_the_site(self):
        (self.fake / "api-will-not-stop").touch()
        self.assertNotEqual(self.run_daily(0).returncode, 0)
        (email,) = self.emails()
        self.assertIn("Daily ingestion stopped without a report", email)
        self.assertIn("while stopping the API", (self.fake / "last-email").read_text())
        self.assertIn("systemctl restart rag-assistant", self.log())

    def test_a_run_told_to_stop_ends_its_container_before_the_api_starts_again(self):
        (self.fake / "runs-on").touch()
        run = subprocess.Popen(["bash", str(SERVER / "daily.sh")], env=self.environment(), stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
        self.addCleanup(run.stdout.close)
        self.addCleanup(run.kill)
        deadline = time.monotonic() + 30
        while not (self.fake / "container-started").exists():
            self.assertLess(time.monotonic(), deadline, "the run's container never started")
            time.sleep(0.05)
        run.send_signal(signal.SIGTERM)
        self.assertNotEqual(run.wait(timeout=30), 0)
        log = self.log()
        self.assertLess(log.index("container gone"), log.index("systemctl restart rag-assistant"))
        (email,) = self.emails()
        self.assertIn("Daily ingestion was stopped", email)

    def test_a_night_is_marked_ended_only_while_the_timer_is_on_and_its_email_went_out(self):
        (self.fake / "switched-off").touch()  # a run by hand
        self.run_daily(0)
        self.assertFalse(self.ended.exists())
        (self.fake / "switched-off").unlink()
        (self.fake / "no-email").touch()
        self.run_daily(1)
        self.assertFalse(self.ended.exists())
        (self.fake / "no-email").unlink()
        self.run_daily(1)
        self.assertTrue(self.ended.exists())


class MorningCheckTests(ServerScripts):
    """deploy/aws/server/daily-watch.sh, which emails when no night has ended since 03:30 UTC."""

    def setUp(self):
        super().setUp()
        (self.fake / "log").touch()
        # The night began an hour ago, whatever the time now. Just after midnight UTC an hour ago was yesterday.
        self.night = max(datetime.now(UTC) - timedelta(hours=1), datetime.now(UTC).replace(hour=0, minute=0, second=0))

    def morning(self):
        result = self.script("daily-watch.sh", RAG_DAILY_NIGHT=f"{self.night:%H:%M}")
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.emails()

    def last_ended(self, when):
        self.ended.write_text(f"{when:%Y-%m-%dT%H:%M:%SZ}\n")

    def test_a_night_that_ended_is_not_reported(self):
        self.last_ended(datetime.now(UTC))
        self.assertEqual(self.morning(), [])

    def test_a_night_that_never_ran_is_reported(self):
        self.last_ended(self.night - timedelta(hours=20))
        (email,) = self.morning()
        self.assertIn("Daily ingestion did not run last night", email)

    def test_a_server_replaced_without_its_timer_is_reported_as_that(self):
        self.last_ended(self.night - timedelta(hours=20))
        (self.fake / "switched-off").touch()
        (self.fake / "not-installed").touch()
        (email,) = self.morning()
        self.assertIn("site.sh daily-on", email)

    def test_a_run_switched_off_on_purpose_is_not_reported(self):
        self.last_ended(self.night - timedelta(hours=20))
        (self.fake / "switched-off").touch()
        self.assertEqual(self.morning(), [])
        (self.fake / "switched-off").unlink()  # on again: the nights it was off are not missed ones
        self.assertEqual(self.morning(), [])

    def test_the_first_morning_only_starts_the_count(self):
        self.assertEqual(self.morning(), [])
        self.assertTrue(self.ended.exists())

    def test_a_run_still_going_is_not_reported(self):
        self.last_ended(self.night - timedelta(hours=20))
        (self.root / "daily.pid").write_text(f"{os.getpid()}\n")
        self.assertEqual(self.morning(), [])


if __name__ == "__main__":
    unittest.main()
