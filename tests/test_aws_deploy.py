"""`deploy/aws/site.sh deploy` and `rollback`, which GitHub runs after each merge to main, against a fake `aws` and
`docker`: a deploy whose images never become healthy goes back to the images that were running, and a rollback
swaps the running and previous images. Nothing reaches AWS or builds an image.
"""

import base64
from datetime import UTC, datetime
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

# Answers the few calls site.sh makes, from files under $FAKE: parameters/NAME holds a parameter's value, a tag listed
# in $FAKE/unhealthy never becomes healthy, and every restart is logged with the image tag it starts. While
# $FAKE/daily-running exists the server refuses every restart, as the restart document does during the daily run.
# site.sh is killed at the call to Systems Manager that $FAKE/cut-at counts down to, or that it names.
FAKE_AWS = r'''#!/bin/bash
set -euo pipefail
args="$*"
arg() { local want=$1; shift; while [ $# -gt 0 ]; do [ "$1" = "$want" ] && { echo "$2"; return; }; shift; done; }
if [ "$1" = ssm ] && [ -e "$FAKE/cut-at" ]; then
  at=$(cat "$FAKE/cut-at")
  if [ "$at" = 1 ] || [ "$at" = "$2" ]; then kill -KILL 0; fi
  [[ "$at" == *-* ]] || echo $((at - 1)) > "$FAKE/cut-at"
fi
case "$1 $2" in
  "cloudformation describe-stacks")
    printf 'ServerId i-1\nBucketName site-bucket\nApiRepository 1.dkr.ecr/api\nProxyRepository 1.dkr.ecr/proxy\n'
    printf 'ParameterPrefix /rag\nArchitecture linux/arm64\nRestartDocument site-restart\n' ;;
  "ssm get-parameter")
    name=$(arg --name "$@")
    [ ! -e "$FAKE/fail-read" ] || { echo "Could not connect to the endpoint URL" >&2; exit 255; }
    cat "$FAKE/parameters/${name##*/}" 2>/dev/null || { echo "An error occurred (ParameterNotFound)" >&2; exit 254; } ;;
  "ssm put-parameter")
    name=$(arg --name "$@"); cat > "$FAKE/parameters/${name##*/}" ;;
  "ssm send-command")
    if [ "$(arg --document-name "$@")" = AWS-RunShellScript ]; then
      arg --parameters "$@" >> "$FAKE/log"; echo sent > "$FAKE/starting"; echo command-1; exit 0
    fi
    [ "$(arg --document-name "$@")" = site-restart ] || { echo "not the restart document" >&2; exit 1; }
    if [ -e "$FAKE/daily-running" ]; then echo refused > "$FAKE/starting"; echo command-1; exit 0; fi
    tag=$(cat "$FAKE/parameters/image-tag")
    bundle=$(cat "$FAKE/parameters/bundle-version" 2>/dev/null || true)
    echo "restart $tag" >> "$FAKE/log"
    [ -z "$bundle" ] || echo "serve $bundle" >> "$FAKE/log"
    printf '%s\n%s\n' "$tag" "$bundle" > "$FAKE/starting"; echo command-1 ;;
  "ssm get-command-invocation")
    if [[ "$args" == *StandardErrorContent* ]]; then echo "health check failed"; exit 0; fi
    if [[ "$args" == *ResponseCode* ]]; then [ -e "$FAKE/daily-running" ] && echo 75 || echo 1; exit 0; fi
    [ -e "$FAKE/daily-running" ] && { echo Failed; exit 0; }
    grep -qxFf "$FAKE/starting" "$FAKE/unhealthy" 2>/dev/null && echo Failed || echo Success ;;
  "ecr describe-images") exit 1 ;;
  "ecr get-login-password") echo token ;;
  "s3 cp")
    if [ "$3" = - ]; then cat > "$FAKE/server-${4##*/}"
    elif [ -e "$FAKE/fail-upload" ]; then echo "upload failed" >&2; exit 1
    else echo "upload ${4#s3://*/}" >> "$FAKE/log"; fi ;;
  *) echo "unexpected aws call: $args" >&2; exit 1 ;;
esac
'''

FAKE_DOCKER = r'''#!/bin/bash
[ "$1" = login ] && cat > /dev/null
[ "$1" = buildx ] && echo "build $*" >> "$FAKE/log"
exit 0
'''


def _server_files():
    """The server's files as git tracks them, as site.sh uploads them."""
    out = subprocess.run(["git", "ls-files", "deploy/aws/server/"], cwd=ROOT, check=True, capture_output=True, text=True)
    return out.stdout.split()


class SiteTest(unittest.TestCase):
    """A throwaway repository with site.sh and a fake `aws` and `docker`."""

    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fake = self.repo / ".fake"
        (self.fake / "bin").mkdir(parents=True)
        (self.fake / "parameters").mkdir()
        for name, text in (("aws", FAKE_AWS), ("docker", FAKE_DOCKER)):
            (self.fake / "bin" / name).write_text(text)
            (self.fake / "bin" / name).chmod(0o755)
        server = _server_files()
        for path in ("deploy/aws/site.sh", "deploy/compose.yaml", *server):
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, self.repo / path)
        (self.repo / "api").mkdir()
        (self.repo / "api" / "app.py").write_text("first\n")
        (self.repo / ".gitignore").write_text(".fake/\n")
        self.git("init", "-q")
        self.commit("first")
        self.parameter("image-tag", self.head())

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", message)

    def head(self):
        return self.git("rev-parse", "--short=12", "HEAD")

    def parameter(self, name, value=None):
        path = self.fake / "parameters" / name
        if value is not None:
            path.write_text(value)
        return path.read_text() if path.exists() else None

    def change_the_app(self):
        (self.repo / "api" / "app.py").write_text("second\n")
        self.commit("second")
        return self.head()

    def site(self, *command):
        env = {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "RAG_POLL_SECONDS": "0", "GITHUB_ACTIONS": "true"}
        return subprocess.run(["bash", "deploy/aws/site.sh", *command], check=False, cwd=self.repo, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                              start_new_session=True)  # killed on its own (cut_off)

    def cut_off(self, *command, at):
        """The command killed just before a call to Systems Manager: number `at`, or the first of that name. It runs
        whole if it makes no such call."""
        (self.fake / "cut-at").write_text(f"{at}\n")
        result = self.site(*command)
        (self.fake / "cut-at").unlink()
        return result

    def log(self):
        log = self.fake / "log"
        return log.read_text().splitlines() if log.exists() else []


class DeployTests(SiteTest):
    def test_a_healthy_deploy_serves_the_new_images_and_remembers_the_old_ones(self):
        old = self.parameter("image-tag")
        new = self.change_the_app()
        result = self.site("deploy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.parameter("image-tag"), self.parameter("previous-image-tag")), (new, old))
        self.assertEqual([line for line in self.log() if line.startswith("restart")], [f"restart {new}"])

    def test_images_that_never_become_healthy_are_replaced_by_the_ones_that_were_running(self):
        old = self.parameter("image-tag")
        new = self.change_the_app()
        (self.fake / "unhealthy").write_text(new + "\n")
        result = self.site("deploy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("health check failed", result.stdout + result.stderr)
        self.assertEqual(self.parameter("image-tag"), old)
        self.assertEqual([line for line in self.log() if line.startswith("restart")],
                         [f"restart {new}", f"restart {old}"])

    def test_a_failed_deploy_also_puts_back_the_server_files_that_were_running(self):
        old = self.parameter("image-tag")
        start = self.repo / "deploy" / "aws" / "server" / "start.sh"
        start.write_text(start.read_text() + "\n# a broken change\n")
        new = self.change_the_app()
        (self.fake / "unhealthy").write_text(new + "\n")
        self.assertNotEqual(self.site("deploy").returncode, 0)
        self.assertEqual((self.fake / "server-start.sh").read_text(), self.git("show", f"{old}:deploy/aws/server/start.sh") + "\n")

    def test_a_deploy_uploads_every_server_file(self):
        self.change_the_app()
        self.assertEqual(self.site("deploy").returncode, 0)
        uploaded = sorted(p.name.removeprefix("server-") for p in self.fake.glob("server-*"))
        expected = sorted(["compose.yaml", *(Path(p).name for p in _server_files())])
        self.assertEqual(uploaded, expected)

    def test_an_older_commit_whose_tests_finish_late_does_not_replace_a_newer_one(self):
        older = self.change_the_app()
        (self.repo / "api" / "app.py").write_text("third\n")
        self.commit("third")
        newer = self.head()
        self.parameter("image-tag", newer)
        self.git("checkout", "-q", older)
        result = self.site("deploy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.parameter("image-tag"), self.log()), (newer, []))

    def test_rollback_serves_the_previous_images_and_can_be_undone(self):
        old = self.parameter("image-tag")
        new = self.change_the_app()
        self.assertEqual(self.site("deploy").returncode, 0)
        self.assertEqual(self.site("rollback").returncode, 0)
        self.assertEqual((self.parameter("image-tag"), self.parameter("previous-image-tag")), (old, new))
        self.assertEqual(self.log()[-1], f"restart {old}")

    def test_a_deploy_during_the_daily_run_changes_nothing_on_the_server(self):
        # The run restarts the site when it ends, on whatever the parameters then name: unverified new images
        # would come up with nothing to roll them back.
        old = self.parameter("image-tag")
        self.parameter("previous-image-tag", "older")
        start = self.repo / "deploy" / "aws" / "server" / "start.sh"
        start.write_text(start.read_text() + "\n# a change\n")
        self.change_the_app()
        (self.fake / "daily-running").touch()
        result = self.site("deploy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("daily run", result.stderr)
        self.assertNotIn("site is down", result.stderr)
        self.assertEqual((self.parameter("image-tag"), self.parameter("previous-image-tag")), (old, "older"))
        self.assertEqual((self.fake / "server-start.sh").read_text(), self.git("show", f"{old}:deploy/aws/server/start.sh") + "\n")

    def test_a_rollback_during_the_daily_run_changes_nothing(self):
        old = self.parameter("image-tag")
        new = self.change_the_app()
        self.assertEqual(self.site("deploy").returncode, 0)
        (self.fake / "daily-running").touch()
        self.assertNotEqual(self.site("rollback").returncode, 0)
        self.assertEqual((self.parameter("image-tag"), self.parameter("previous-image-tag")), (new, old))
        self.assertEqual((self.fake / "server-start.sh").read_text(), self.git("show", f"{new}:deploy/aws/server/start.sh") + "\n")

    def test_a_merge_that_changes_nothing_the_site_runs_does_not_restart_it(self):
        served = self.parameter("image-tag")
        (self.repo / "notes.md").write_text("docs only\n")
        self.commit("docs")
        result = self.site("deploy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log(), [])
        self.assertEqual(self.parameter("image-tag"), served)

    def test_a_failed_deploy_leaves_the_images_a_rollback_serves_as_they_were(self):
        old = self.parameter("image-tag")
        self.parameter("previous-image-tag", "older")
        (self.fake / "unhealthy").write_text(self.change_the_app() + "\n")
        self.assertNotEqual(self.site("deploy").returncode, 0)
        self.assertEqual((self.parameter("image-tag"), self.parameter("previous-image-tag")), (old, "older"))

    def test_with_no_earlier_images_there_is_nothing_to_roll_back_to(self):
        old = self.parameter("image-tag")
        self.assertNotEqual(self.site("rollback").returncode, 0)
        (self.fake / "unhealthy").write_text(self.change_the_app() + "\n")
        self.assertNotEqual(self.site("deploy").returncode, 0)  # nor after a first deploy that failed
        restarts = self.log()
        result = self.site("rollback")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No previous images", result.stderr)
        self.assertEqual((self.parameter("image-tag"), self.log()), (old, restarts))

    def test_images_published_and_started_by_hand_can_be_rolled_back(self):
        old = self.parameter("image-tag")
        new = self.change_the_app()
        self.assertEqual(self.site("images").returncode, 0)
        self.assertEqual(self.site("restart").returncode, 0)
        self.assertEqual((self.parameter("image-tag"), self.parameter("previous-image-tag")), (new, old))

    def write(self, *paths):
        for path in paths:
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            with (self.repo / path).open("a") as file:
                file.write("changed\n")

    PAGE_TESTS = ("web/src/App.test.tsx", "web/src/replay/replay.test.ts", "web/src/test-setup.ts",
                  "web/e2e/smoke.spec.ts", "web/playwright.config.ts")

    def test_a_merge_that_changes_only_the_pages_tests_does_not_restart_the_site(self):
        served = self.parameter("image-tag")
        self.write(*self.PAGE_TESTS)
        self.commit("page tests")
        result = self.site("deploy")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log(), [])
        self.assertEqual(self.parameter("image-tag"), served)

    def test_anything_else_the_site_is_built_from_is_deployed_with_or_without_page_tests(self):
        for path in ("web/src/App.tsx", "web/src/forecast/fixtures/RWTC.json", "web/src/testing.ts", "web/index.html",
                     "web/package-lock.json", "web/tsconfig.json", "web/vite.config.ts", "deploy/Caddyfile",
                     "deploy/aws/server/start.sh", "scripts/a.test.ts", "sources.json"):
            for tests in ((), self.PAGE_TESTS):
                with self.subTest(path=path, tests=bool(tests)):
                    self.write(path, *tests)
                    self.commit("change")
                    result = self.site("deploy")
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(self.parameter("image-tag"), self.head())

    def test_a_page_test_merged_after_a_change_that_was_never_deployed_deploys_both(self):
        self.change_the_app()
        self.write("web/src/App.test.tsx")
        self.commit("page test")
        self.assertEqual(self.site("deploy").returncode, 0)
        self.assertEqual(self.parameter("image-tag"), self.head())

    def test_a_page_file_renamed_to_a_test_is_deployed(self):
        self.write("web/src/Old.tsx")
        self.commit("page")
        self.assertEqual(self.site("deploy").returncode, 0)
        self.git("mv", "web/src/Old.tsx", "web/src/Old.test.tsx")
        self.commit("rename")
        self.assertEqual(self.site("deploy").returncode, 0)
        self.assertEqual(self.parameter("image-tag"), self.head())


class CutOffDeployTests(SiteTest):
    """A deploy whose run on GitHub ends before the server has answered: "good" served, "older" before it, and "new"
    was being deployed. Nobody saw whether "new" works."""

    def setUp(self):
        super().setUp()
        for path in _server_files():  # only what the tests read, as each is uploaded at every deploy
            if not path.endswith("/start.sh"):
                (self.repo / path).unlink()
        self.commit("older")
        self.older = self.head()
        self.good, self.new = self.change("good"), self.change("new")
        self.names(self.good, self.older)

    def change(self, text):
        (self.repo / "api" / "app.py").write_text(f"{text}\n")
        self.commit(text)
        return self.head()

    def names(self, *values):
        """What is named to serve and to go back to, set first if given."""
        for name, value in zip(("image-tag", "previous-image-tag"), values, strict=False):
            self.parameter(name, value)
        return self.parameter("image-tag"), self.parameter("previous-image-tag")

    def cut_off_while_waiting(self):
        self.names(self.good, self.older)
        self.assertNotEqual(self.cut_off("deploy", at="get-command-invocation").returncode, 0)
        self.assertEqual(self.log()[-1], f"restart {self.new}")

    def test_wherever_it_is_cut_off_a_rollback_goes_back_one_release_and_the_next_deploy_forgets_the_untried_one(self):
        fixed = self.change("fixed")
        served = set()
        for at in range(1, 30):
            self.names(self.good, self.older)
            self.git("checkout", "-q", self.new)
            result = self.cut_off("deploy", at=at)
            if result.returncode == 0:
                break
            left = self.names()
            served.add(left[0])
            with self.subTest(at=at, left=left):
                self.assertEqual(self.site("rollback").returncode, 0)
                self.assertEqual(self.parameter("image-tag"), self.good if left[0] == self.new else self.older)
                self.names(*left)
                self.git("checkout", "-q", fixed)
                self.assertEqual(self.site("deploy").returncode, 0)
                self.assertEqual(self.names(), (fixed, self.good))
        self.assertEqual(self.names(), (self.new, self.good))
        self.assertEqual(served, {self.good, self.new})  # cut off on both sides of the switch

    def test_a_rollback_after_it_can_be_undone(self):
        self.cut_off_while_waiting()
        for expected in ((self.good, self.new), (self.new, self.good)):
            self.assertEqual(self.site("rollback").returncode, 0)
            self.assertEqual(self.names(), expected)

    def test_a_next_deploy_that_fails_too_goes_back_to_the_images_that_worked(self):
        self.cut_off_while_waiting()
        broken = self.change("broken")
        (self.fake / "unhealthy").write_text(broken + "\n")
        self.assertNotEqual(self.site("deploy").returncode, 0)
        self.assertEqual(self.names(), (self.good, self.older))
        self.assertEqual(self.log()[-2:], [f"restart {broken}", f"restart {self.good}"])

    def test_the_same_deploy_run_again_or_a_merge_of_docs_tries_the_images_again(self):
        for docs in (False, True):
            with self.subTest(docs=docs):
                self.cut_off_while_waiting()
                if docs:
                    (self.repo / "notes.md").write_text("docs only\n")
                    self.commit("docs")
                self.assertEqual(self.site("deploy").returncode, 0)
                self.assertEqual(self.names(), (self.head(), self.good))
                self.assertEqual(self.log()[-1], f"restart {self.head()}")

    def test_a_restart_that_works_settles_it(self):
        self.cut_off_while_waiting()
        self.assertEqual(self.site("restart").returncode, 0)
        self.assertEqual(self.names(), (self.new, self.good))

    def test_a_deploy_or_rollback_refused_during_the_daily_run_changes_nothing(self):
        self.cut_off_while_waiting()
        left = self.names()
        (self.fake / "daily-running").touch()
        self.change("fixed")
        for command in ("deploy", "rollback"):
            self.assertNotEqual(self.site(command).returncode, 0)
            self.assertEqual(self.names(), left)
            self.assertEqual((self.fake / "server-start.sh").read_text(), self.git("show", f"{self.new}:deploy/aws/server/start.sh") + "\n")


class SecretsTests(SiteTest):
    """`site.sh secrets`: the provider keys come from .env, the dashboard password is typed (hidden)."""

    def secrets(self, typed):
        env_file = self.fake / "env"
        env_file.write_text("OPENAI_API_KEY=sk-openai\nCOHERE_API_KEY=co-key\nEIA_API_KEY=eia-key\nBEA_API_KEY=bea-key\n")
        env = {**os.environ, "PATH": f"{self.fake / 'bin'}:{os.environ['PATH']}", "FAKE": str(self.fake),
               "GITHUB_ACTIONS": "true", "RAG_ENV_FILE": str(env_file)}
        return subprocess.run(["bash", "deploy/aws/site.sh", "secrets"], check=False, cwd=self.repo, env=env,
                              input=typed, capture_output=True, text=True, timeout=60)

    def test_the_typed_dashboard_password_is_stored_and_never_printed(self):
        result = self.secrets("a-long-password\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parameter("dashboard-password"), "a-long-password")
        self.assertNotIn("a-long-password", result.stdout + result.stderr)

    def test_the_provider_eia_and_bea_keys_are_stored_and_never_printed(self):
        result = self.secrets("\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, key in (("openai-api-key", "sk-openai"), ("cohere-api-key", "co-key"), ("eia-api-key", "eia-key"),
                          ("bea-api-key", "bea-key")):
            self.assertEqual(self.parameter(name), key)
            self.assertNotIn(key, (result.stdout + result.stderr).replace(name, ""))

    def test_pressing_enter_keeps_the_stored_dashboard_password(self):
        self.parameter("dashboard-password", "the-old-one")
        result = self.secrets("\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parameter("dashboard-password"), "the-old-one")


class ExplanationsSwitchTests(SiteTest):
    """`site.sh explanations-on` and `explanations-off`: the parameter the nightly run reads."""

    def test_the_switch_stores_on_or_off_for_the_next_run(self):
        for command, value in (("explanations-on", "on"), ("explanations-off", "off")):
            with self.subTest(command=command):
                result = self.site(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.parameter("daily-explanations"), value)


class BriefingTrialsSwitchTests(SiteTest):
    """`site.sh briefing-trials-on` and `briefing-trials-off`: the parameter the nightly run reads."""

    def test_the_switch_stores_the_day_it_was_turned_on_or_off_and_touches_nothing_else(self):
        sent_before = len([line for line in self.log() if "send-command" in line])
        for command, value in (("briefing-trials-on", datetime.now(UTC).date().isoformat()), ("briefing-trials-off", "off")):
            with self.subTest(command=command):
                result = self.site(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.parameter("daily-briefing-trials"), value)
        self.assertEqual(len([line for line in self.log() if "send-command" in line]), sent_before)


class NewsAttentionSwitchTests(SiteTest):
    """`site.sh news-on` and `news-off`: the parameter the nightly run reads for the weekly news history, and the
    meter's own decision on the server, which every publish reads."""

    def test_the_switch_stores_on_or_off_for_the_next_run_and_sets_the_meter_at_once(self):
        for command, value in (("news-on", "on"), ("news-off", "off"), ("news-on", "on")):
            with self.subTest(command=command, value=value):
                sent_before = len(self.log())
                result = self.site(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.parameter("daily-news-attention"), value)
                (sent,) = self.log()[sent_before:]
                self.assertIn(f"bash /opt/rag/server/series.sh news-meter {value}", sent)


class SeriesTests(SiteTest):
    """`site.sh series off ID`: run on the server at once, with no restart, deploy or new index."""

    def test_one_command_runs_the_servers_script_and_restarts_nothing(self):
        result = self.site("series", "off", "RNGWHHD", "RBRTE")
        self.assertEqual(result.returncode, 0, result.stderr)
        (sent,) = self.log()
        self.assertIn("bash /opt/rag/server/series.sh off RNGWHHD RBRTE", sent)

    def test_anything_but_a_state_and_series_ids_is_refused_before_it_reaches_the_server(self):
        for arguments in ((), ("of", "RNGWHHD"), ("off", "RNGWHHD; reboot"), ("off", "$(reboot)")):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.site("series", *arguments).returncode, 2)
        self.assertEqual(self.log(), [])


class HeadlinesTests(SiteTest):
    """`site.sh headlines on|off ID`: the series command's script, for an outlet of the headline strip."""

    def test_one_command_switches_an_outlet_and_restarts_nothing(self):
        result = self.site("headlines", "off", "carbon")
        self.assertEqual(result.returncode, 0, result.stderr)
        (sent,) = self.log()
        self.assertIn("bash /opt/rag/server/series.sh headlines off carbon", sent)

    def test_anything_but_a_state_and_outlet_ids_is_refused_before_it_reaches_the_server(self):
        for arguments in ((), ("of", "carbon"), ("off", "carbon; reboot")):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.site("headlines", *arguments).returncode, 2)
        self.assertEqual(self.log(), [])


class AnswerTests(SiteTest):
    """`site.sh answer remove|add ADDRESS`: the series command's script, for one shared answer."""

    ID = "0f9d1c2e-5a4b-4c3d-8e7f-112233445566"

    def test_the_address_of_the_page_or_its_id_takes_an_answer_down_and_restarts_nothing(self):
        for address in (self.ID, f"https://site.example/answers/{self.ID}", f"http://localhost:8080/answers/{self.ID}/?a=1#top"):
            for action in ("remove", "add"):
                with self.subTest(address=address, action=action):
                    sent_before = len(self.log())
                    result = self.site("answer", action, address)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    (sent,) = self.log()[sent_before:]
                    self.assertTrue(json.loads(sent)["commands"][0].endswith(
                        f"bash /opt/rag/server/series.sh answer {action} {self.ID}"), sent)

    def test_anything_but_a_change_of_one_answer_is_refused_before_it_reaches_the_server(self):
        for arguments in ((), ("remove",), ("drop", self.ID), ("remove", ""), ("remove", "--help"), ("remove", "a b"),
                          ("remove", "x; reboot"), ("remove", "$(reboot)"), ("remove", "https://site.example/answers/x`reboot`"),
                          ("remove", self.ID, self.ID)):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.site("answer", *arguments).returncode, 2)
        self.assertEqual(self.log(), [])


class BriefingsTests(SiteTest):
    """`site.sh briefings on|off|status`: the series command's script, for the briefing's publishing setting."""

    def test_one_command_switches_publishing_and_restarts_nothing(self):
        result = self.site("briefings", "on")
        self.assertEqual(result.returncode, 0, result.stderr)
        (sent,) = self.log()
        self.assertIn("bash /opt/rag/server/series.sh briefings on", sent)

    def test_a_correction_file_goes_through_the_bucket_into_the_private_store_and_the_note_reaches_it_unchanged(self):
        corrected = self.repo / "corrected.json"
        corrected.write_text('{"items": []}')
        note = 'Below, not above; "rm -rf /" $(reboot) `reboot`'
        result = self.site("briefings", "correct", "2026-04-08", "--file", str(corrected), "--note", note)
        self.assertEqual(result.returncode, 0, result.stderr)
        upload, sent = self.log()
        self.assertRegex(upload, r"^upload backups/briefing-corrections/2026-04-08-[0-9]{8}T[0-9]{6}Z\.json$")
        name = upload.rsplit("/", 1)[1]
        script = json.loads(sent)["commands"][0]
        self.assertIn(f"s3://$RAG_BUCKET/backups/briefing-corrections/{name} /data/archive/briefings/corrections/{name}", script)
        self.assertIn(f"series.sh briefings correct 2026-04-08 --file /srv/rag/archive/briefings/corrections/{name}",
                      script)
        self.assertNotIn("reboot", script)  # the note travels encoded, so nothing in it runs
        encoded = re.search(r"--note \"\$\(printf %s ([A-Za-z0-9+/=]+) \| base64 -d\)\"", script).group(1)
        self.assertEqual(base64.b64decode(encoded).decode(), note)

    def test_withdraw_restore_and_show_run_on_the_server(self):
        for arguments, expected in ((("withdraw", "2026-04-08", "--reason", "Misread."), "briefings withdraw 2026-04-08 --reason"),
                                    (("restore", "2026-04-08", "--version", "2"), "briefings restore 2026-04-08 --version 2"),
                                    (("show", "2026-04-08"), "briefings show 2026-04-08"),
                                    (("show", "2026-04-08", "--version", "1"), "briefings show 2026-04-08 --version 1")):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.site("briefings", *arguments).returncode, 0)
                self.assertIn(f"bash /opt/rag/server/series.sh {expected}", self.log()[-1])

    def test_anything_but_a_known_change_of_a_day_is_refused_before_it_reaches_the_server(self):
        for arguments in (("withdraw", "2026-4-8", "--reason", "x"), ("withdraw", "2026-04-08"),
                          ("restore", "2026-04-08", "--version", "two"), ("restore", "2026-04-08"),
                          ("correct", "2026-04-08", "--note", "x"), ("correct", "2026-04-08", "--file", "/nope", "--note", "x"),
                          ("show", "2026-04-08; reboot"), ("drop", "2026-04-08")):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.site("briefings", *arguments).returncode, 2)
        self.assertEqual(self.log(), [])

    def test_anything_but_one_state_is_refused_before_it_reaches_the_server(self):
        for arguments in ((), ("of",), ("on", "now"), ("on; reboot",)):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.site("briefings", *arguments).returncode, 2)
        self.assertEqual(self.log(), [])


class SiteFilesTests(unittest.TestCase):
    def test_everything_the_images_copy_counts_as_a_change_to_the_site(self):
        # A path copied into an image but missing from SITE_FILES would be changed without a deploy.
        script = (ROOT / "deploy" / "aws" / "site.sh").read_text()
        site_files = re.search(r"SITE_FILES=\(([^)]*)\)", script).group(1).split()
        copied = [source for dockerfile in ("api.Dockerfile", "proxy.Dockerfile")
                  for line in (ROOT / "deploy" / dockerfile).read_text().splitlines()
                  if line.startswith("COPY ") and "--from=" not in line
                  for source in line.split()[1:-1]]
        self.assertTrue(copied)
        uncovered = [source for source in copied
                     if not any(source.rstrip("/") == f or source.startswith(f.rstrip("/") + "/") for f in site_files)]
        self.assertEqual(uncovered, [])

    def test_no_page_file_imports_what_a_deploy_ignores(self):
        # Were a page file to import a test's code, a change to it would reach visitors only with the next deploy.
        ignored = re.compile(r"""["'][^"'\n]*(\.test(\.tsx?)?|/test-setup(\.ts)?|/e2e/[^"'\n]*|/playwright\.config(\.ts)?)["']""")
        pages = [path for path in (ROOT / "web" / "src").rglob("*.ts*")
                 if not re.search(r"\.test\.tsx?$", path.name) and path.name != "test-setup.ts"]
        self.assertTrue(pages)
        self.assertEqual([str(path) for path in (*pages, ROOT / "web" / "index.html") if ignored.search(path.read_text())], [])


class BundleTests(SiteTest):
    """`site.sh bundle VERSION` (already packed) and `rollback-bundle`: a new index is uploaded and served, a bundle
    the site cannot come up on, or one whose upload failed, is never left serving."""

    def setUp(self):
        super().setUp()
        self.store = self.repo / ".fake" / "bundles"
        self.enterContext(patch.dict(os.environ, {"RAG_BUNDLE_STORE": str(self.store)}))
        self.names("v1", "v0")

    def names(self, *values):
        """The bundles named to serve and to go back to, set first if given."""
        for name, value in zip(("bundle-version", "previous-bundle-version"), values, strict=False):
            self.parameter(name, value)
        return self.parameter("bundle-version"), self.parameter("previous-bundle-version")

    def pack(self, version):
        (self.store / version).mkdir(parents=True)
        for name in ("bundle.tar", "manifest.json"):
            (self.store / version / name).write_text(version)

    def bundle(self, version):
        self.pack(version)
        return self.site("bundle", version)

    def test_a_new_bundle_is_uploaded_manifest_last_and_served(self):
        result = self.bundle("v2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.parameter("bundle-version"), self.parameter("previous-bundle-version")), ("v2", "v1"))
        self.assertEqual([line for line in self.log() if line.startswith(("upload", "serve"))],
                         ["upload bundles/v2/bundle.tar", "upload bundles/v2/manifest.json", "serve v2"])

    def test_an_incomplete_upload_is_never_served(self):
        (self.fake / "fail-upload").touch()
        self.assertNotEqual(self.bundle("v2").returncode, 0)
        self.assertEqual(self.parameter("bundle-version"), "v1")
        self.assertEqual([line for line in self.log() if line.startswith("restart")], [])

    def test_a_bundle_the_site_cannot_come_up_on_is_replaced_by_the_running_one(self):
        (self.fake / "unhealthy").write_text("v2\n")
        self.assertNotEqual(self.bundle("v2").returncode, 0)
        self.assertEqual((self.parameter("bundle-version"), self.parameter("previous-bundle-version")), ("v1", "v0"))
        self.assertEqual([line for line in self.log() if line.startswith("serve")], ["serve v2", "serve v1"])

    def test_a_parameter_that_cannot_be_read_stops_the_bundle_before_it_is_served(self):
        # A failed read is not a parameter that was never set: taken as "no images yet", the bundle was marked as
        # served with no restart and no record of the bundle to go back to (2026-12-15).
        (self.fake / "fail-read").touch()
        self.assertNotEqual(self.bundle("v2").returncode, 0)
        self.assertEqual(self.parameter("bundle-version"), "v1")
        self.assertEqual([line for line in self.log() if line.startswith(("serve", "restart"))], [])

    def test_a_bundle_published_during_the_daily_run_is_not_served(self):
        # Otherwise the run, ending, would record the bundle it serves over the one published.
        (self.fake / "daily-running").touch()
        result = self.bundle("v2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("daily run", result.stderr)
        self.assertEqual((self.parameter("bundle-version"), self.parameter("previous-bundle-version")), ("v1", "v0"))

    def test_a_bundle_rollback_during_the_daily_run_changes_nothing(self):
        self.assertEqual(self.bundle("v2").returncode, 0)
        (self.fake / "daily-running").touch()
        self.assertNotEqual(self.site("rollback-bundle").returncode, 0)
        self.assertEqual((self.parameter("bundle-version"), self.parameter("previous-bundle-version")), ("v2", "v1"))

    def test_before_any_images_a_bundle_is_published_without_a_restart(self):
        (self.fake / "parameters" / "image-tag").unlink()
        result = self.bundle("v2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parameter("bundle-version"), "v2")
        self.assertEqual([line for line in self.log() if line.startswith("restart")], [])

    def test_with_no_previous_bundle_rolling_back_changes_nothing(self):
        for previous in (None, "v1"):  # "v1": what a first new bundle that failed leaves
            with self.subTest(previous=previous):
                (self.fake / "parameters" / "previous-bundle-version").unlink(missing_ok=True)
                self.names("v1", *filter(None, [previous]))
                self.assertNotEqual(self.site("rollback-bundle").returncode, 0)
                self.assertEqual((self.names(), self.log()), (("v1", previous), []))

    def test_a_bundle_command_cut_off_anywhere_leaves_the_bundle_that_was_running_to_go_back_to(self):
        self.pack("v2")
        served = set()
        for at in range(1, 30):
            self.names("v1", "v0")
            if self.cut_off("bundle", "v2", at=at).returncode == 0:
                break
            left = self.names()
            served.add(left[0])
            with self.subTest(at=at, left=left):
                self.assertIn(left, (("v1", "v0"), ("v1", "v1"), ("v2", "v1")))
        self.assertEqual(self.names(), ("v2", "v1"))
        self.assertEqual(served, {"v1", "v2"})  # cut off on both sides of the switch

    def test_going_back_to_a_bundle_the_site_cannot_serve_ends_on_the_one_that_was_running(self):
        # Left named, it would fail every later start: the next deploy's and the one after the nightly run.
        (self.fake / "unhealthy").write_text("v0\n")
        result = self.site("rollback-bundle")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("going back to v1", result.stderr)
        self.assertEqual(self.names(), ("v1", "v0"))
        self.assertEqual([line for line in self.log() if line.startswith("serve")], ["serve v0", "serve v1"])

    def test_rolling_the_bundle_back_twice_returns_to_where_it_started(self):
        self.assertEqual(self.bundle("v2").returncode, 0)
        self.assertEqual(self.site("rollback-bundle").returncode, 0)
        self.assertEqual((self.parameter("bundle-version"), self.parameter("previous-bundle-version")), ("v1", "v2"))
        self.assertEqual(self.site("rollback-bundle").returncode, 0)
        self.assertEqual((self.parameter("bundle-version"), self.parameter("previous-bundle-version")), ("v2", "v1"))
        self.assertEqual(self.parameter("image-tag"), self.head())


class HeartbeatTests(unittest.TestCase):
    """deploy/aws/server/heartbeat.sh against a fake `curl` and `aws`: a healthy minute is counted, a failed health
    check sends nothing, so the alarm sees missing data."""

    def beat(self, healthy, domain=None):
        fake = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (fake / "curl").write_text(f'#!/bin/bash\necho "$*" >> "$(dirname "$0")/checks"\nprintf {healthy}\n')
        (fake / "aws").write_text('#!/bin/bash\necho "$*" >> "$(dirname "$0")/calls"\n')
        for name in ("curl", "aws"):
            (fake / name).chmod(0o755)
        # start.sh writes the site's domain here; an empty file means the site is private.
        (fake / "site-domain").write_text(domain or "")
        (fake / "forecasts").mkdir()
        (fake / "forecasts" / "current.json").write_text('{"version": "v1", "previous": null}')
        result = subprocess.run(check=False, args=["bash", str(ROOT / "deploy" / "aws" / "server" / "heartbeat.sh")],
                                env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}",
                                     "RAG_PUBLIC": str(fake), "RAG_SITE_DOMAIN_FILE": str(fake / "site-domain")},
                                capture_output=True)
        self.assertEqual(result.returncode, 0)
        self.checks = (fake / "checks").read_text().splitlines()
        calls = fake / "calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def test_a_healthy_site_counts_one_minute(self):
        (call,) = self.beat(healthy=200)
        self.assertTrue(call.startswith("cloudwatch put-metric-data --namespace RAGAssistant --metric-name Healthy"))

    def test_an_unhealthy_site_sends_nothing(self):
        self.assertEqual(self.beat(healthy=503), [])
        self.assertEqual(self.beat(healthy="000"), [])  # Nothing answered.

    def test_a_redirect_is_not_healthy(self):
        self.assertEqual(self.beat(healthy=308), [])

    def test_a_private_site_is_checked_over_plain_http_on_the_server(self):
        self.beat(healthy=200)
        self.assertEqual([check.split()[-1] for check in self.checks],
                         ["http://127.0.0.1/", "http://127.0.0.1/api/forecasts/v1/index.json", "http://127.0.0.1/api/health"])

    def test_a_site_with_a_domain_is_checked_over_https_at_that_name_on_the_server(self):
        (call,) = self.beat(healthy=200, domain="askenergy.example\n")
        self.assertTrue(call.startswith("cloudwatch put-metric-data"))
        # Through the proxy on this machine, but under the domain's name, so its certificate is checked too.
        for check, path in zip(self.checks, ("/", "/api/forecasts/v1/index.json", "/api/health"), strict=True):
            self.assertTrue(check.endswith(f"--resolve askenergy.example:443:127.0.0.1 https://askenergy.example{path}"), check)
            self.assertNotIn("--insecure", check)


if __name__ == "__main__":
    unittest.main()
