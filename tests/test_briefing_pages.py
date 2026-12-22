"""Published briefings (scripts/briefing/published.py): what a night publishes, where it is kept and what the public
folder and the API hand out, with publishing on and off.

The nights are real daily runs with fake collectors and the fake briefing models of tests/test_briefing_night.py, run
in their own process as on the server. The pages themselves are tested in web/src/briefing."""

from contextlib import redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.forecasts import PublishedFiles, mount_forecasts
from scripts.briefing import published, publishing
from scripts.deploy import bundle
from scripts.deploy.cli import main
from scripts.deploy.publish import publish
from scripts.ingestion.storage import prepare_database
from tests import test_daily_run
from tests.test_briefing_night import failing_models, fake_models
from tests.test_briefing_what_is_new import Nights, article

DAY = "2026-12-14"
SENTENCE = "PRIVATE DRAFT SENTENCE: Henry Hub prices rose."
# Addresses a visitor could guess, none of which may ever answer with a briefing or a draft.
GUESSES = ("2026-12-14.json", "2026-12-13.json", "1999-01-01.json", "2026-13-40.json", "drafts", "latest.json",
           "..%2Fdrafts%2Fdaily.json", "index.json.partial", ".index.json", "nights.json", "2026-12-14")


def api(public):
    """The API's briefing addresses, for a page opened with no web server in front."""
    app = FastAPI()
    mount_forecasts(app, PublishedFiles(public, public))
    return TestClient(app)


class PublishedNightsTest(Nights):
    def switch_publishing(self, on):
        (self.paths.bundle_root / publishing.SETTING).write_text(json.dumps({"on": on}))

    def run_night(self, make_models, day=14):
        self.collectors.articles = [article(date(2026, 12, day - 1), str(day), "Henry Hub prices rose.")]
        return self.night(day, briefing_models=make_models)

    def public(self, name):
        return json.loads((self.paths.public / "briefings" / name).read_text())

    def listed_days(self):
        return [entry["date"] for entry in self.public("index.json")["briefings"]]

    def briefing_state(self):
        return json.loads((self.paths.public / "status.json").read_text())["sections"].get("briefing")

    def test_a_published_briefing_holds_its_own_quotes_and_copies_survives_a_rollback_and_stays_when_turned_off(self):
        self.night(13)
        self.switch_publishing(True)
        record = self.run_night(fake_models)
        detail = test_daily_run.step(record, "briefing")["detail"]
        self.assertEqual(detail["published"], {"published": DAY, "items": 1}, detail)
        self.assertEqual(self.briefing_state()["state"], "updated")

        # Kept beside the bundles, in none of them, and copied where the web server reads it.
        self.assertTrue((self.paths.bundle_root / "briefings" / f"{DAY}.json").is_file())
        self.assertEqual(self.listed_days(), [DAY])
        shown = self.public(f"{DAY}.json")
        (item,) = shown["items"]
        self.assertEqual((item["day"], item["sentences"][0]["text"]), ("2026-12-13", SENTENCE))
        (claim,) = item["claims"].values()
        (citation,) = claim["citations"]
        self.assertEqual((citation["quote"], citation["url"]),
                         ("Henry Hub prices rose.", "https://www.eia.gov/todayinenergy/detail.php?id=1"))
        copy = shown["documents"][citation["document"]]
        self.assertEqual(len(copy["content_hash"]), 64)
        self.assertEqual(copy["publisher"], "EIA · Today in Energy")
        # What the night cost and which night it was stay in the store.
        self.assertNotIn("spend", shown)
        self.assertNotIn("night", shown)
        self.assertEqual(api(self.paths.public).get(f"/api/briefings/{DAY}.json").json(), shown)

        # A rollback serves the bundle before, and the briefing stays.
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.public(f"{DAY}.json"), shown)

        # Turned off, it stays as published, and the next night is a private trial: no new briefing, and the pages
        # are told only that none was written.
        self.switch_publishing(False)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.public(f"{DAY}.json"), shown)
        record = self.run_night(fake_models, day=15)
        self.assertEqual(test_daily_run.step(record, "briefing")["detail"]["briefing"]["state"], "drafted")
        self.assertEqual(self.listed_days(), [DAY])
        self.assertEqual(self.briefing_state()["state"], "held")
        self.assertEqual(api(self.paths.public).get("/api/briefings/2026-12-15.json").status_code, 404)

    def test_a_stored_file_that_is_not_a_whole_briefing_is_left_out_and_reported_and_the_rest_is_published(self):
        self.night(13)
        self.switch_publishing(True)
        store = self.paths.bundle_root / published.STORE
        store.mkdir()
        broken = {"format": published.FORMAT, "published_at": "2026-12-11T03:40:00Z", "documents": {}, "version": 1,
                  "history": []}
        (store / "2026-12-10.json").write_text(json.dumps({**broken, "date": "2026-12-10"}))  # no items
        (store / "2026-12-11.json").write_text(json.dumps({**broken, "date": "2026-12-11", "items": [{"id": "item-1"}]}))
        reported = [{"file": "2026-12-10.json", "problem": "it has no list of items"},
                    {"file": "2026-12-11.json", "problem": "item 1 is not well formed"}]
        # The night publishes its own briefing, says what it left out, and the index and the Explorer's files follow.
        record = self.run_night(fake_models)
        step = test_daily_run.step(record, "briefing")
        self.assertEqual(step["detail"]["skipped_briefings"], reported)
        self.assertEqual(test_daily_run.step(record, "switch")["outcome"], "ok")
        self.assertEqual(self.listed_days(), [DAY])
        # A publish on its own does the same: every forecast file is copied, and the dashboard names the files.
        forecasts = self.paths.public / "forecasts"
        shutil.rmtree(forecasts)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertTrue(any(forecasts.rglob("*.json")))
        self.assertEqual(self.listed_days(), [DAY])
        self.assertEqual(published.skipped(self.paths.bundle_root), reported)
        client = test_daily_run.DailyRunTest.api(self, "pw")
        shown = client.get("/api/dashboard", headers={"X-Dashboard-Password": "pw"}).json()["briefings"]
        self.assertEqual(shown["skipped"], reported)

    def correct(self, text, note):
        shown = json.loads(self.command("show", DAY))
        shown["items"][0]["sentences"][0]["text"] = text
        path = self.paths.archive.parent / "corrected.json"
        path.write_text(json.dumps(shown))
        return self.command("correct", DAY, "--file", str(path), "--note", note)

    def command(self, *arguments):
        said = io.StringIO()
        with redirect_stdout(said):
            main(["briefings", *arguments, "--root", str(self.paths.bundle_root), "--public", str(self.paths.public)])
        return said.getvalue()

    def test_a_correction_survives_a_rollback_and_a_restart_and_a_publishers_revision_is_a_new_item_not_ours(self):
        self.night(13)
        self.switch_publishing(True)
        self.run_night(fake_models)
        self.correct("Henry Hub prices rose, by our corrected count.", "The rise was smaller.")
        corrected = self.public(f"{DAY}.json")
        self.assertEqual(corrected["version"], 2)
        # The publisher revises the article the briefing rested on: the next night lists it as revised, and its
        # briefing has an item about it, while the day already published keeps only our own correction.
        self.collectors.articles = []
        self.archived(article(date(2026, 12, 13), "14", "Henry Hub prices rose by more than reported."), 14, hour=15)
        record = self.night(15, briefing_models=fake_models)
        listing = json.loads((self.paths.briefings / "nights" / f"{record['version']}.json").read_text())
        self.assertEqual([entry["class"] for entry in listing["documents"]], ["revised"])
        self.assertEqual(test_daily_run.step(record, "briefing")["detail"]["published"],
                         {"published": "2026-12-15", "items": 1})
        revision = self.public("2026-12-15.json")
        self.assertEqual((revision["version"], revision["history"], len(revision["items"])), (1, [], 1))
        cited, = {citation["document"] for claim in revision["items"][0]["claims"].values()
                  for citation in claim["citations"]}
        self.assertEqual(revision["documents"][cited]["url"], "https://www.eia.gov/todayinenergy/detail.php?id=14")
        self.assertEqual(self.public(f"{DAY}.json"), corrected)
        self.assertEqual([change["change"] for change in corrected["history"]], ["corrected"])
        # A rollback, and a start, which publishes again from the store, leave the correction and its history as they are.
        bundle.rollback(self.paths.bundle_root)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.public(f"{DAY}.json"), corrected)
        self.assertEqual(self.public(f"{DAY}.v1.json")["items"][0]["sentences"][0]["text"], SENTENCE)
        shutil.rmtree(self.paths.public / "briefings")
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.public(f"{DAY}.json"), corrected)
        self.assertEqual([entry["date"] for entry in self.public("index.json")["briefings"]], ["2026-12-15", DAY])

    def test_with_publishing_off_a_drafted_night_leaves_nothing_public_not_even_after_it_is_turned_on(self):
        self.night(13)
        record = self.run_night(fake_models)
        self.assertEqual(test_daily_run.step(record, "briefing")["detail"]["briefing"]["state"], "drafted")
        self.assertEqual(self.listed_days(), [])
        self.assertEqual([path.name for path in (self.paths.public / "briefings").iterdir()], ["index.json"])
        self.assertEqual(self.briefing_state()["state"], "held")  # not even the trial's own state is told
        self.assertFalse((self.paths.bundle_root / "briefings").exists())
        client = api(self.paths.public)
        never = client.get("/api/briefings/1999-01-01.json")
        for guess in GUESSES:
            reply = client.get(f"/api/briefings/{guess}")
            self.assertEqual((reply.status_code, reply.content), (never.status_code, never.content), guess)
        # A trial is never published later: turning publishing on publishes none of the nights before.
        self.switch_publishing(True)
        publish(self.paths.bundle_root, self.paths.public)
        self.assertEqual(self.listed_days(), [])
        for root in (self.paths.bundle_root, self.paths.public):
            for path in Path(root).rglob("*"):
                if path.is_file():
                    self.assertNotIn(b"PRIVATE DRAFT SENTENCE", path.read_bytes(), path)

    def test_quiet_and_failed_nights_keep_the_last_briefing_and_say_how_the_night_went(self):
        self.night(13)
        self.switch_publishing(True)
        self.run_night(fake_models)
        self.collectors.articles = []
        self.night(15)  # nothing new: no model is called
        self.assertEqual(self.briefing_state()["state"], "nothing_new")
        self.assertEqual(self.listed_days(), [DAY])
        record = self.run_night(failing_models, day=16)
        self.assertEqual(record["status"], "partial")
        self.assertEqual((self.briefing_state()["state"], self.briefing_state()["checked_at"]),
                         ("failed", "2026-12-16T03:30:00Z"))
        self.assertEqual(self.listed_days(), [DAY])
        # A night with something new but no briefing models switched on is held, never failed.
        self.run_night(None, day=17)
        self.assertEqual((self.briefing_state()["state"], self.briefing_state()["checked_at"][:10]),
                         ("held", "2026-12-17"))  # the page names the night that wrote nothing
        self.assertEqual(self.listed_days(), [DAY])


class PublishNightTest(unittest.TestCase):
    """What a night's draft must be to become a briefing, with the store's files written by hand."""

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.store, self.public = folder / "index", folder / "briefings", folder / "public"
        self.archive = folder / "archive.sqlite3"
        with sqlite3.connect(self.archive) as db:
            prepare_database(db)
        self.root.mkdir()
        (self.root / publishing.SETTING).write_text('{"on": true}')

    def draft(self, version, *, publishing_was="on", state="drafted", day=DAY):
        for folder, record in (("drafts", {"version": version, "day": day, "cutoff": f"{day}T03:30:00+00:00",
                                           "publishing": publishing_was, "state": state, "model": "fake",
                                           "prompts": {}, "spend": {}, "items": [self.item()]}),
                               ("nights", {"version": version, "documents": [], "figures": [],
                                           "outlook_changes": []})):
            path = self.store / folder / f"{version}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record))

    @staticmethod
    def item():
        return {"pick": "pick-1", "development": "unchecked words", "topics": ["gas"], "region": "us", "rests_on": [],
                "sentences": [{"text": "Storage fell.", "rests_on": ["claim-1-1"]}],
                "claims": {"claim-1-1": {"statement": "Storage fell.", "citations": [
                    {"ref": "P1.1", "quote": "Storage fell", "entry": None, "title": "T", "date": DAY, "url": "u"}]}},
                "figures": {}}

    def publish(self, version):
        return published.publish_night(self.root, self.store, version, self.archive, published_at="now")

    def test_a_trial_a_quiet_night_and_a_second_night_of_a_published_day_publish_nothing(self):
        self.draft("trial", publishing_was="off")
        self.assertEqual(self.publish("trial")["published"], None)
        self.draft("dropped", state="all_dropped")
        self.assertEqual(self.publish("dropped")["published"], None)
        self.draft("first")
        self.assertEqual(self.publish("first")["published"], DAY)
        self.draft("again")
        self.assertIn("already published", self.publish("again")["reason"])
        kept = json.loads((self.root / "briefings" / f"{DAY}.json").read_text())
        self.assertEqual(kept["night"], "first")
        self.assertNotIn("development", kept["items"][0])  # the picking model's words were never checked

    def test_publishing_switched_off_meanwhile_publishes_nothing(self):
        self.draft("night")
        (self.root / publishing.SETTING).write_text("{not json")
        self.assertEqual(self.publish("night"), {"published": None, "reason": "publishing is off"})

    def test_the_public_copy_holds_only_briefings_of_their_own_day_and_the_list(self):
        self.draft("night")
        self.publish("night")
        store = self.root / "briefings"
        (store / "2026-12-15.json").write_text(json.dumps({"format": published.FORMAT, "date": "2026-12-14"}))
        (store / "notes.json").write_text(json.dumps({"format": published.FORMAT, "date": "notes"}))
        stray = self.public / "briefings" / "2026-12-01.json"
        stray.parent.mkdir(parents=True)
        stray.write_text("{}")
        self.assertEqual(published.write_public(self.root, self.public), [f"{DAY}.json"])
        self.assertEqual(sorted(path.name for path in (self.public / "briefings").iterdir()),
                         [f"{DAY}.json", "index.json"])
        self.assertEqual(json.loads((self.public / "briefings" / "index.json").read_text())["briefings"],
                         [{"date": DAY, "published_at": "now", "items": 1, "topics": ["gas"], "version": 1,
                           "corrected": False, "withdrawn": False}])


if __name__ == "__main__":
    unittest.main()
