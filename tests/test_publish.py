"""The publish step: the served bundle's public files, and nothing else, in the folder the web server hands out."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.deploy import bundle
from scripts.deploy.cli import main
from scripts.sources.registry import REGISTRY

PUBLIC = {"index.json", "cards.json", "documents.json", "NGHHUUS.json", "report_2026_03.json"}


class PublishTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.public = folder / "index", folder / "public"

    def serve(self, version, files):
        """Serve a bundle holding these forecast files; None is a bundle from before there were any."""
        directory = self.root / "bundles" / version
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text(bundle.Manifest(version, "passages", 0, "", "", ()).to_json())
        (directory / "index.passages.sqlite3").write_text("private")
        if files is not None:
            (directory / "forecasts").mkdir()
            for name in files:
                (directory / "forecasts" / name).write_text(f"{version} {name}")
        bundle.switch(self.root, version)

    def publish(self, *options):
        with redirect_stdout(io.StringIO()):
            main(["publish", "--root", str(self.root), "--public", str(self.public), *options])
        return {str(path.relative_to(self.public)): path.read_text() for path in self.public.rglob("*") if path.is_file()}

    def test_only_the_public_files_of_the_served_bundle_are_published(self):
        self.serve("one", PUBLIC | {"forecast-passages.json", "notes.txt", "report_2026_13.json"})
        self.assertEqual(self.publish(), {f"forecasts/{name}": f"one {name}" for name in PUBLIC})

    def test_the_files_follow_a_switch_and_a_rollback_and_none_of_the_other_bundle_stay(self):
        self.serve("one", {"index.json", "report_2026_03.json"})
        self.publish()
        self.serve("two", {"index.json", "cards.json"})
        self.assertEqual(self.publish(), {"forecasts/index.json": "two index.json", "forecasts/cards.json": "two cards.json"})
        bundle.rollback(self.root)
        self.assertEqual(self.publish(), {"forecasts/index.json": "one index.json",
                                          "forecasts/report_2026_03.json": "one report_2026_03.json"})

    def test_a_bundle_without_forecast_files_publishes_none(self):
        self.serve("one", {"index.json"})
        self.publish()
        self.serve("two", None)
        self.assertEqual(self.publish(), {})

    def test_a_link_in_the_bundle_is_never_followed(self):
        self.serve("one", {"index.json"})
        (self.root / "bundles/one/forecasts/cards.json").symlink_to("../index.passages.sqlite3")
        self.assertEqual(self.publish(), {"forecasts/index.json": "one index.json"})

    def test_nothing_is_published_from_a_publisher_kept_off_the_public_index(self):
        self.serve("one", {"index.json"})
        sources = json.loads(REGISTRY.read_text())
        next(s for s in sources["sources"] if s["id"] == "eia_steo")["public_index"] = False
        registry = self.root / "sources.json"
        registry.write_text(json.dumps(sources))
        self.assertEqual(self.publish("--registry", str(registry)), {})

    def test_files_a_killed_publish_had_set_aside_come_back_before_the_next_one_starts(self):
        self.serve("one", {"index.json"})
        self.publish()
        (self.public / "forecasts").rename(self.public / ".forecasts-old")  # killed between its two renames
        with patch("scripts.deploy.publish.shutil.copyfile", side_effect=OSError("no disk space")), \
                self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.publish()
        self.assertEqual((self.public / "forecasts/index.json").read_text(), "one index.json")

    def test_with_no_bundle_served_the_published_files_stay_and_the_step_fails(self):
        self.serve("one", {"index.json"})
        self.publish()
        (self.root / "current").unlink()
        with self.assertRaises(SystemExit) as stopped, redirect_stderr(io.StringIO()) as said:
            self.publish()
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("No bundle", said.getvalue())
        self.assertEqual((self.public / "forecasts/index.json").read_text(), "one index.json")


if __name__ == "__main__":
    unittest.main()
