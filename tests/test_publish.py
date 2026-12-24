"""The publish step: the served bundle's public files, and nothing else, under a version of their own that one small
pointer names, so a page that is open through a switch, a rollback or a killed run never mixes two publications."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from filelock import FileLock

from scripts.deploy import bundle
from scripts.deploy.cli import main
from scripts.deploy.publish import POINTER, publish
from scripts.sources.registry import REGISTRY

PUBLIC = {"index.json", "cards.json", "documents.json", "NGHHUUS.json", "report_2026_03.json"}
HOUR = 3600


class PublishTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.public = folder / "index", folder / "public"
        self.forecasts = self.public / "forecasts"

    def install(self, version, files):
        """Install a bundle holding these forecast files; None is a bundle from before there were any."""
        directory = self.root / "bundles" / version
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text(bundle.Manifest(version, "passages", 0, "", "", ()).to_json())
        (directory / "index.passages.sqlite3").write_text("private")
        if files is not None:
            (directory / "forecasts").mkdir()
            for name in files:
                (directory / "forecasts" / name).write_text(json.dumps(
                    {"says": f"{version} {name}", **({"publishers": []} if name == "documents.json" else {})}))

    def serve(self, version, files):
        self.install(version, files)
        bundle.switch(self.root, version)

    def deploy(self, *arguments):
        with redirect_stdout(io.StringIO()):
            main([arguments[0], "--root", str(self.root), *arguments[1:]])

    def publish(self, *options):
        """Run the step and return the version it leaves the pointer at."""
        self.deploy("publish", "--public", str(self.public), *options)
        return self.version()

    def version(self):
        return json.loads((self.forecasts / POINTER).read_text())["version"]

    def files(self, version=None):
        """What each of the bundle's files says to a page that read this version (by default the one the pointer names)."""
        return {path.name: json.loads(path.read_text())["says"]
                for path in (self.forecasts / (version or self.version())).iterdir() if path.name != "series.json"}

    def versions(self):
        return {path.name for path in self.forecasts.iterdir() if path.is_dir()}

    def superseded(self, version, hours):
        """Make a version look as if another took its place this long ago."""
        then = os.stat(self.forecasts / version).st_mtime - hours * HOUR
        os.utime(self.forecasts / version, (then, then))


class ContentTests(PublishTest):
    def test_only_the_public_files_of_the_served_bundle_are_published(self):
        self.serve("one", PUBLIC | {"forecast-passages.json", "notes.txt", "report_2026_13.json"})
        version = self.publish()
        self.assertEqual(self.files(), {name: f"one {name}" for name in PUBLIC})
        self.assertEqual({path.name for path in self.forecasts.iterdir()}, {POINTER, version})
        self.assertEqual({path.name for path in self.public.iterdir()}, {"forecasts", "headlines.json", "news-attention.json", "briefings"})
        # Publishing briefings is off, so their folder holds an empty list and nothing else.
        self.assertEqual([path.name for path in (self.public / "briefings").iterdir()], ["index.json"])

    def test_a_bundle_without_forecast_files_publishes_none(self):
        self.serve("one", {"index.json"})
        self.publish()
        self.serve("two", None)
        self.publish()
        self.assertEqual(self.files(), {})

    def test_a_link_in_the_bundle_is_never_followed(self):
        self.serve("one", {"index.json"})
        (self.root / "bundles/one/forecasts/cards.json").symlink_to("../index.passages.sqlite3")
        self.publish()
        self.assertEqual(self.files(), {"index.json": "one index.json"})

    def test_nothing_is_published_from_a_publisher_kept_off_the_public_index(self):
        self.serve("one", {"index.json"})
        before = self.publish()
        sources = json.loads(REGISTRY.read_text())
        next(s for s in sources["sources"] if s["id"] == "eia_steo")["public_index"] = False
        registry = self.root / "sources.json"
        registry.write_text(json.dumps(sources))
        self.assertNotEqual(self.publish("--registry", str(registry)), before)
        self.assertEqual(self.files(), {})


class SwitchTests(PublishTest):
    def test_the_pointer_follows_a_switch_and_a_rollback_and_an_open_pages_files_stay_as_they_were(self):
        self.serve("one", {"index.json", "report_2026_03.json"})
        one = self.publish()
        self.serve("two", {"index.json", "cards.json"})
        two = self.publish()
        self.assertEqual(self.files(), {"index.json": "two index.json", "cards.json": "two cards.json"})
        first = {"index.json": "one index.json", "report_2026_03.json": "one report_2026_03.json"}
        self.assertEqual(self.files(one), first)
        bundle.rollback(self.root)
        self.assertEqual(self.publish(), one)
        self.assertEqual(self.files(), first)
        self.assertEqual(self.files(two), {"index.json": "two index.json", "cards.json": "two cards.json"})

    def test_publishing_the_same_files_again_changes_nothing(self):
        self.serve("one", {"index.json"})
        first = self.publish()
        self.assertEqual((self.publish(), self.versions()), (first, {first}))

    def test_a_switch_and_a_rollback_publish_by_themselves_where_the_public_folder_is_set(self):
        self.install("one", {"index.json"})
        self.install("two", {"index.json"})
        with patch.dict(os.environ, {"RAG_API_PUBLIC_DIR": str(self.public)}):
            self.deploy("switch", "one")
            self.assertEqual(self.files(), {"index.json": "one index.json"})
            self.deploy("switch", "two")
            self.assertEqual(self.files(), {"index.json": "two index.json"})
            self.deploy("rollback")
            self.assertEqual(self.files(), {"index.json": "one index.json"})


class RetentionTests(PublishTest):
    def publish_in_turn(self, *bundles):
        versions = []
        for name in bundles:
            self.serve(name, {"index.json"})
            versions.append(self.publish())
        return versions

    def test_every_publication_is_kept_for_48_hours_after_another_took_its_place(self):
        one, two, three = self.publish_in_turn("one", "two", "three")
        self.superseded(one, 47)
        self.publish()
        self.assertEqual(self.versions(), {one, two, three})
        self.superseded(one, 2)
        self.publish()
        self.assertEqual(self.versions(), {two, three})

    def test_the_time_counts_from_when_it_was_replaced_not_from_when_it_was_published(self):
        one, = self.publish_in_turn("one")
        self.superseded(one, 500)  # served for weeks
        two, three = self.publish_in_turn("two", "three")
        self.assertEqual(self.versions(), {one, two, three})

    def test_the_current_and_the_previous_publication_stay_however_old(self):
        one, two = self.publish_in_turn("one", "two")
        self.superseded(one, 500)
        self.superseded(two, 500)
        self.publish()
        self.assertEqual(self.versions(), {one, two})

    def registry_with(self, label):
        """The registry of a release that names a series differently, so its publications hold another series.json."""
        sources = json.loads(REGISTRY.read_text())
        next(s for s in sources["sources"] if s["id"] == "eia_steo")["series"][0]["label"] = label
        registry = self.root / "sources.json"
        registry.write_text(json.dumps(sources))
        return "--registry", str(registry)

    def test_a_release_that_publishes_the_same_bundle_differently_leaves_open_pages_their_version_for_48_hours(self):
        two = self.publish_in_turn("one", "two")[1]
        self.superseded(two, 500)  # served for weeks
        files = self.files(two)
        release = self.registry_with("Another name")
        renamed = self.publish(*release)
        self.assertNotEqual(renamed, two)
        self.assertEqual(self.files(two), files)
        self.superseded(two, 47)
        self.assertEqual(self.publish(*release), renamed)
        self.assertIn(two, self.versions())
        self.superseded(two, 2)
        self.publish(*release)
        self.assertNotIn(two, self.versions())

    def test_going_back_to_the_release_before_leaves_the_version_in_between_for_48_hours(self):
        one, = self.publish_in_turn("one")
        between = self.publish(*self.registry_with("Another name"))
        self.superseded(between, 500)
        self.assertEqual(self.publish(), one)
        self.assertEqual(self.versions(), {one, between})

    def test_releases_in_a_row_leave_no_copy_that_no_page_can_have_opened(self):
        one, two, three = self.publish_in_turn("one", "two", "three")
        self.publish(*self.registry_with("Another name"))
        self.assertEqual(len(self.versions() - {one, two, three}), 2)  # the current and the previous one, made again

    def test_the_files_of_a_release_that_had_no_versions_are_cleared_like_an_old_publication(self):
        self.forecasts.mkdir(parents=True)
        old = self.forecasts / "index.json"
        old.write_text(json.dumps({"from": "before"}))
        one, = self.publish_in_turn("one")
        self.assertTrue(old.exists())
        os.utime(old, (0, 0))
        self.publish()
        self.assertEqual({path.name for path in self.forecasts.iterdir()}, {POINTER, one})


class FailureTests(PublishTest):
    def test_a_publish_that_fails_leaves_the_earlier_publication_and_the_next_one_finishes(self):
        self.serve("one", {"index.json"})
        one = self.publish()
        self.serve("two", {"index.json"})
        with patch("scripts.deploy.publish._write", side_effect=OSError("no disk space")), \
                self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.publish()
        self.assertEqual((self.version(), self.files()), (one, {"index.json": "one index.json"}))
        self.publish()
        self.assertEqual(self.files(), {"index.json": "two index.json"})

    def test_with_no_bundle_served_the_published_files_stay_and_the_step_fails(self):
        self.serve("one", {"index.json"})
        self.publish()
        (self.root / "current").unlink()
        with self.assertRaises(SystemExit) as stopped, redirect_stderr(io.StringIO()) as said:
            self.publish()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("No bundle", said.getvalue())
        self.assertEqual(self.files(), {"index.json": "one index.json"})

    def test_a_publication_a_power_cut_damaged_is_written_again(self):
        self.serve("one", {"index.json"})
        one = self.publish()
        (self.forecasts / one / "index.json").write_text("")
        (self.forecasts / POINTER).write_text("")
        self.assertEqual(self.publish(), one)
        self.assertEqual(self.files(), {"index.json": "one index.json"})

    def test_a_pointer_that_cannot_be_read_gives_every_publication_its_48_hours_again(self):
        self.serve("one", {"index.json"})
        one = self.publish()
        self.superseded(one, 500)  # served for weeks
        (self.forecasts / POINTER).write_text("")
        self.serve("two", {"index.json"})
        two = self.publish()
        self.assertEqual(self.versions(), {one, two})

    def test_a_publish_that_waited_for_another_publishes_the_bundle_served_by_then(self):
        self.serve("one", {"index.json"})
        self.install("two", {"index.json"})
        lock = FileLock(str(self.root / ".publish.lock"))
        with ThreadPoolExecutor(1) as other:
            with lock:
                waiting = other.submit(publish, self.root, self.public)
                time.sleep(0.2)
                bundle.switch(self.root, "two")
            waiting.result(timeout=20)
        self.assertEqual(self.files(), {"index.json": "two index.json"})

    def killed_at(self, step):
        """Switch to bundle two and publish it in a process that dies, with no cleanup, just before its step-th
        change to the disk. False once it finished before reaching that step."""
        child = os.fork()
        if not child:
            left = step

            def hook(event, arguments):
                nonlocal left
                writes = event in ("os.mkdir", "os.rename", "os.symlink", "os.remove", "os.rmdir", "os.utime") or (
                    event == "open" and isinstance(arguments[2], int) and arguments[2] & (os.O_WRONLY | os.O_RDWR))
                if writes:
                    left -= 1
                    if not left:
                        os._exit(9)

            try:
                sys.addaudithook(hook)
                bundle.switch(self.root, "two")
                publish(self.root, self.public)
                os._exit(0)
            finally:
                os._exit(1)
        status = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
        self.assertIn(status, (0, 9))
        return status == 9

    def test_killed_at_any_moment_one_complete_publication_serves_and_the_next_start_finishes_the_job(self):
        self.serve("one", {"index.json", "cards.json"})
        self.install("two", {"index.json", "cards.json", "documents.json"})
        one = {"index.json": "one index.json", "cards.json": "one cards.json"}
        two = {name: f"two {name}" for name in ("index.json", "cards.json", "documents.json")}
        seen, step = set(), 1
        while True:
            bundle.switch(self.root, "one")
            publish(self.root, self.public)
            for version in self.versions() - {self.version()}:  # as on a first switch to two, not a return to it
                for path in (self.forecasts / version).iterdir():
                    path.unlink()
                (self.forecasts / version).rmdir()
            old = self.forecasts / "old"  # due to be deleted, which is the last thing a publish does
            old.mkdir()
            (old / "index.json").write_text('{"says": "old"}')
            os.utime(old, (0, 0))
            if not self.killed_at(step):
                break
            with self.subTest(step=step):
                switched, published = bundle.status(self.root)["current"], self.files()
                self.assertIn(published, (one, two))
                seen.add((switched, "one" if published == one else "two"))
                publish(self.root, self.public)
                self.assertEqual(self.files(), one if switched == "one" else two)
                self.assertFalse([path for path in self.forecasts.iterdir() if path.name.startswith(".")])
            step += 1
        # The kills fell before the switch, between it and the new publication, and after that.
        self.assertEqual(seen, {("one", "one"), ("two", "one"), ("two", "two")})


if __name__ == "__main__":
    unittest.main()
