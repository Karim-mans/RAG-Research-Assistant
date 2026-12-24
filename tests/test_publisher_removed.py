"""Taking a searched publisher off the site, step by step as docs/aws.md tells it, with the real nightly run, bundle and
publish steps and fake collectors (tests/test_daily_run.py). Ofgem stops being public."""

from contextlib import closing, redirect_stdout
from datetime import date
import io
import json
import shutil
import unittest
from unittest.mock import patch

import chromadb

from scripts.daily import run as daily
from scripts.daily.checks import RESTORED
from scripts.deploy import bundle
from scripts.deploy.publish import FORECASTS, pointed, publish
from scripts.indexing.cli import build_public
from scripts.indexing.public import drop_collection
from scripts.ingestion.collectors import ofgem
from scripts.sources.registry import REGISTRY
from tests import test_daily_run
from tests.test_daily_run import article, step

CAP = "The price cap rises in January."


class PublisherRemovedTests(unittest.TestCase):
    steps = test_daily_run.DailyRunTest.steps
    no_waiting = staticmethod(test_daily_run.DailyRunTest.no_waiting)

    def setUp(self):
        test_daily_run.DailyRunTest.setUp(self)
        self.enterContext(patch.object(ofgem, "collect", self.collect_ofgem))
        sources = json.loads(REGISTRY.read_text())
        next(source for source in sources["sources"] if source["id"] == "ofgem")["public_index"] = False
        self.after = self.paths.archive.parent / "sources-after.json"
        self.after.write_text(json.dumps(sources))
        self.collectors.articles = [article(date(2026, 12, 14), "1", "Henry Hub prices rose.")]
        self.assertEqual(self.night(14)["status"], "succeeded")
        self.assertEqual(self.publishers(), {"eia_news", "ofgem"})

    def collect_ofgem(self, run):
        doc = article(date(2026, 12, 14), "cap", CAP)
        doc.update(source="ofgem", url="https://www.ofgem.gov.uk/cap")
        if run.includes(date(2026, 12, 14)):
            run.save(doc, b"<html>cap</html>")

    def night(self, day, registry=REGISTRY, paused=()):
        steps = self.steps(date(2026, 12, day))
        steps.registry = registry
        steps.sources = tuple(source for source in steps.sources if source not in paused)
        with redirect_stdout(io.StringIO()):
            return daily.run(steps, sleep=self.no_waiting)

    def publishers(self):
        current = self.paths.bundle_root / "current" / bundle.MANIFEST
        return set(json.loads(current.read_text())["publishers"])

    def publish(self, registry):
        with redirect_stdout(io.StringIO()):
            return publish(self.paths.bundle_root, self.paths.public, registry=registry)

    def titles(self):
        return [path for path in (self.paths.public / FORECASTS).rglob("*.json") if "Article cap" in path.read_text()]

    def bundle_from_the_mac(self, *, drop=True):
        """`--build-public` with the changed registry on a copy of the archive's folder, then `site.sh bundle`."""
        mac = self.paths.archive.parent.with_name("mac")
        shutil.rmtree(mac, ignore_errors=True)
        shutil.copytree(self.paths.archive.parent, mac)
        archive, chroma = mac / self.paths.archive.name, mac / "chroma"
        index = self.steps().built()
        if drop:
            drop_collection(chroma, index.collection)
        with redirect_stdout(io.StringIO()), closing(chromadb.PersistentClient(path=str(chroma))) as client:
            build_public(client, archive, self.steps().embedder, self.after)
        store = bundle.FolderStore(mac / "store")
        bundle.pack(bundle.Index(daily.public_name(archive), chroma, index.collection), store, "mac", registry=self.after)
        bundle.install(store, "mac", self.paths.bundle_root)

    def test_the_steps_take_the_publisher_out_for_good(self):
        self.assertTrue(self.titles())
        self.bundle_from_the_mac()
        self.assertEqual(self.publishers(), {"eia_news"})
        self.assertEqual(self.publish(REGISTRY), [])  # a bundle from the Mac holds no page files
        self.publish(self.after)  # the deploy
        self.assertEqual(self.titles(), [])
        bundle.served_index(self.paths.bundle_root, self.paths.archive, registry=self.after)  # the API starts
        (self.paths.bundle_root / RESTORED).write_text("by-hand\n")
        record = self.night(15, self.after, paused=("ofgem",))
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertTrue(list((self.paths.public / FORECASTS / pointed(self.paths.public)["version"]).iterdir()))
        self.assertEqual((self.publishers(), self.titles()), ({"eia_news"}, []))
        self.assertEqual(self.night(16, self.after, paused=("ofgem",))["status"], "succeeded")

    def test_the_night_itself_cannot_leave_the_publisher_out(self):
        self.assertEqual(step(self.night(15, self.after, paused=("ofgem",)), "check")["outcome"], "failed")
        self.assertEqual(self.publishers(), {"eia_news", "ofgem"})

    def test_a_night_between_the_bundle_and_the_deploy_puts_the_publisher_back(self):
        self.bundle_from_the_mac()
        self.night(15)
        self.assertEqual(self.publishers(), {"eia_news", "ofgem"})

    def test_a_public_collection_that_held_the_publisher_cannot_be_packed(self):
        with self.assertRaisesRegex(bundle.BundleError, "deleted passages"):
            self.bundle_from_the_mac(drop=False)

    def test_without_the_note_the_night_after_the_deploy_cannot_switch(self):
        self.bundle_from_the_mac()
        record = self.night(15, self.after, paused=("ofgem",))
        self.assertEqual(record["status"], "failed")
        self.assertIn("deleted passages", json.dumps(record["steps"]))

    def test_after_the_steps_the_bundle_before_cannot_be_served(self):
        self.bundle_from_the_mac()
        bundle.rollback(self.paths.bundle_root)
        with self.assertRaisesRegex(bundle.BundleError, "ofgem"):
            bundle.served_index(self.paths.bundle_root, self.paths.archive, registry=self.after)


if __name__ == "__main__":
    unittest.main()
