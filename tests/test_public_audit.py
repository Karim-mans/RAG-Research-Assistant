"""The check of the public folder (scripts/deploy/audit.py): every file a visitor can fetch belongs to a listed feature,
every series in it is registered, shown and credited, and nothing private is in any of them. The folder is published
from the pages' fixtures as the server publishes it (tests/test_series_switch.py), with the invented briefings published
and the news meter on."""

from contextlib import redirect_stdout
import io
import json
import shutil
from unittest.mock import patch

from scripts.briefing import corrections, publishing
from scripts.dated_events.events_file import FILE as EVENTS, EVENT, events_file
from scripts.dated_events.review import read_reviewed
from scripts.deploy.audit import problems
from scripts.deploy.cli import main
from scripts.deploy.publish import _NAMES, NEWS
from scripts.headlines import strip
from scripts.news_attention import history, meter
from tests.fake_site import BRIEFING_FIXTURES, store_trials
from tests.test_news_attention_meter import NOW, ordinary, weeks
from tests import test_series_switch
from tests.test_series_switch import SeriesCase

# Two of Karim's approved events, as the nightly check writes them into a bundle.
APPROVED = [{**{key: event.get(key) for key in EVENT}, "available_on": event["published_on"], "reasons": []}
            for event in read_reviewed()["approved"][:2]]


class AuditCase(SeriesCase):
    def setUp(self):
        super().setUp()
        publishing.switch(self.root, on=True)
        (self.root / "briefings").mkdir(exist_ok=True)
        for path in BRIEFING_FIXTURES.glob("*.json"):
            shutil.copy(path, self.root / "briefings" / path.name)
        saved = history.empty()
        history.current(saved)["weeks"]["oil"] = weeks(*ordinary(12), (12.5, 8.0, "fell", 68.5))
        history.save(self.root / history.FILE, saved)
        meter.switch(self.root, on=True, now=NOW)
        self.private = self.root.parent / "archive" / "briefings"
        store_trials(self.private)
        (self.root / "bundles" / "two" / "forecasts" / EVENTS).write_text(json.dumps(events_file(APPROVED)))
        self.run_command("publish")

    def found(self, **options):
        return problems(self.public, self.root, private=self.private, **options)

    def current(self, name):
        return self.forecasts / self.pointer()["version"] / name

    def change(self, path, change):
        data = json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))


class FilesTests(AuditCase):
    def test_a_published_site_with_every_feature_on_passes(self):
        self.assertTrue((self.public / "briefings" / "2026-04-08.json").exists())
        self.assertTrue(json.loads((self.public / meter.FILE).read_text())["topics"])
        self.assertEqual(self.found(), [])

    def test_an_unlisted_file_fails_wherever_it_is(self):
        for path in (self.current("extra.json"), self.public / "notes.txt", self.public / "briefings" / "draft.json",
                     self.forecasts / "backup" / "index.json"):
            with self.subTest(path=path):
                path.parent.mkdir(exist_ok=True)
                path.write_text("{}")
                self.assertEqual(self.found(), [f"{path.relative_to(self.public)}: belongs to no listed feature"])
                path.unlink()

    def test_an_unlisted_file_in_a_publication_is_named_with_its_publication_whole(self):
        version = "daily-20261223T033000Z-0123456789ab"
        (self.forecasts / version).mkdir()
        (self.forecasts / version / "extra.json").write_text("{}")
        self.assertEqual(self.found(), [f"forecasts/{version}/extra.json: belongs to no listed feature"])

    def test_a_copy_still_being_written_is_not_counted_as_no_address_reaches_it(self):
        (self.forecasts / ".new").mkdir()
        (self.forecasts / ".new" / "index.json").write_text("{}")
        self.assertEqual(self.found(), [])

    def test_every_name_a_publication_may_hold_belongs_to_a_feature(self):
        for name in [*_NAMES, "report_2026_05.json"]:
            if not self.current(name).exists():
                self.current(name).write_text("{}")
        self.assertEqual(self.found(), [])

    def test_a_file_that_cannot_be_read_fails(self):
        self.current("cards.json").write_text("{")
        self.assertEqual(self.found(), ["forecasts/" + self.pointer()["version"] + "/cards.json: cannot be read"])


    def test_a_file_of_an_odd_shape_fails_with_a_line_and_the_other_files_are_still_checked(self):
        odd = [(self.current("inflation.json"), lambda data: data["parts"][0]["forecasts"].update(targets=None)),
               (self.current(EVENTS), lambda data: data.update(events=None)),
               (self.current(EVENTS), lambda data: data.update(events=["not an object"])),
               (self.current("series.json"), lambda data: data.update(series="a text")),
               (self.public / meter.FILE, lambda data: data.update(topics=["oil"])),
               (self.public / "briefings" / "2026-04-08.json", lambda data: data["items"][0].pop("figures"))]
        (self.public / "notes.txt").write_text("")
        for path, change in odd:
            with self.subTest(path=path.name):
                kept = path.read_text()
                self.change(path, change)
                found = self.found()
                path.write_text(kept)
                self.assertIn("notes.txt: belongs to no listed feature", found)
                # A series.json that credits nothing gives its lines to the files beside it.
                named = (path.parent if path.name == "series.json" else path).relative_to(self.public).as_posix()
                self.assertTrue(any(line.startswith(named) for line in found), found)

    def test_a_list_where_an_object_belongs_fails(self):
        self.current("cards.json").write_text("[]")
        self.assertEqual(self.found(), [f"forecasts/{self.pointer()['version']}/cards.json: is not a JSON object"])


class SeriesTests(AuditCase):
    registry = test_series_switch.RegistryTests.registry

    def test_a_series_with_no_entry_in_the_registry_fails_where_it_is_held(self):
        registry = self.registry(lambda e: None if e["id"] == "RNGWHHD" else e)
        found = self.found(registry=registry)
        self.assertIn(f"forecasts/{self.pointer()['version']}/RNGWHHD.json: holds RNGWHHD, which has no entry in the "
                      "registry", found)
        self.assertIn("briefings/2026-04-08.json: holds a figure, observed-RNGWHHD-2026-04-02-v1, of no registered "
                      "series", found)

    def test_a_series_shown_without_a_credit_fails(self):
        self.change(self.current("series.json"), lambda data: next(
            s for s in data["series"] if s["id"] == "NGHHUUS").update(credit=None))
        self.assertEqual(self.found(), [f"forecasts/{self.pointer()['version']}/{name}: holds NGHHUUS, with no credit in "
                                        "series.json" for name in ("NGHHUUS.json", "cards.json", "events.json", "forecasters.json")
                                        if "NGHHUUS" in self.current(name).read_text()])

    def test_a_comparison_named_with_none_of_its_values_needs_no_credit_but_a_scored_one_does(self):
        # Before Bank Rate is first collected: its block is empty, and the Treasury's forecasts name it as what they
        # will be compared with, unscored.
        self.change(self.current("rates.json"), lambda data: data["parts"][0].update(rate=None))
        self.change(self.current("series.json"), lambda data: next(
            s for s in data["series"] if s["id"] == "IUDBEDR").update(credit=None))
        self.assertEqual(self.found(), [])
        # Scored, the comparison carries errors worked out from its values.
        self.change(self.current("rates.json"), lambda data: data["parts"][0]["forecasts"]["accuracy"].update(scored=True))
        self.assertEqual(self.found(), [f"forecasts/{self.pointer()['version']}/rates.json: holds IUDBEDR, with no "
                                        "credit in series.json"])

    def test_a_series_switched_off_but_still_in_a_file_fails(self):
        (self.root / "series-off.json").write_text(json.dumps({"off": ["BREPUUS"]}))  # decided, but not yet published
        found = self.found()
        self.assertIn(f"forecasts/{self.pointer()['version']}/BREPUUS.json: holds BREPUUS, which may not be shown now",
                      found)
        self.assertIn(f"{meter.FILE}: holds BREPUUS, which may not be shown now", found)
        self.run_command("series", "off", "BREPUUS")
        self.assertEqual(self.found(), [])


class PrivateTests(AuditCase):
    def test_a_trial_briefing_fails_by_its_format_or_by_its_text(self):
        draft = next((self.private / "drafts").glob("*.json"))
        shutil.copy(draft, self.public / "briefings" / "2026-04-09.json")
        self.assertIn("briefings/2026-04-09.json: is a private trial briefing", self.found())
        (self.public / "briefings" / "2026-04-09.json").unlink()
        trial = json.loads(draft.read_text())
        trial["items"][0]["sentences"][0]["text"] = "A sentence only a trial night wrote."
        draft.write_text(json.dumps(trial))
        self.change(self.public / "briefings" / "2026-04-01.json",
                    lambda data: data["items"][0]["sentences"][0].update(text="A sentence only a trial night wrote."))
        self.assertEqual(self.found(), ["briefings/2026-04-01.json: holds a sentence or claim of a trial briefing that "
                                        "was never published"])

    def test_a_trial_sentence_with_a_quote_a_backslash_or_a_tab_fails_and_so_does_a_trial_claim(self):
        draft = next((self.private / "drafts").glob("*.json"))
        for text in ('Gas "fell" by a third.', "Gas fell by a third\\half.", "Gas fell\tby a third.",
                     "A claim only a trial night stated."):
            with self.subTest(text=text):
                trial = json.loads(draft.read_text())
                if text.startswith("A claim"):
                    next(iter(trial["items"][0]["claims"].values()))["statement"] = text
                else:
                    trial["items"][0]["sentences"][0]["text"] = text
                draft.write_text(json.dumps(trial))
                public = self.public / "briefings" / "2026-04-01.json"
                kept = public.read_text()
                self.change(public, lambda data, text=text: data["items"][0]["sentences"][0].update(text=text))
                self.assertEqual(self.found(), ["briefings/2026-04-01.json: holds a sentence or claim of a trial "
                                                "briefing that was never published"])
                public.write_text(kept)

    def test_a_corrected_briefing_whose_earlier_version_stays_public_passes(self):
        record = json.loads((self.root / "briefings" / "2026-04-08.json").read_text())
        record["items"][0]["sentences"][0]["text"] = "The corrected sentence."
        corrected = self.root.parent / "corrected.json"
        corrected.write_text(json.dumps(record))
        self.run_command("briefings", "correct", "2026-04-08", "--file", str(corrected), "--note", "A figure was wrong.")
        self.assertTrue((self.public / "briefings" / "2026-04-08.v1.json").is_file())
        self.assertEqual(self.found(), [])

    def test_an_event_karim_did_not_approve_or_one_changed_since_fails(self):
        self.assertEqual(len(json.loads(self.current(EVENTS).read_text())["events"]), 2)
        approved = [{**event, "label": "As approved"} for event in APPROVED]
        self.assertEqual(self.found(approved=approved),
                         [f"forecasts/{self.pointer()['version']}/events.json: event {event['id']} is not as Karim "
                          "approved it" for event in approved])
        self.assertEqual(self.found(approved=[]),
                         [f"forecasts/{self.pointer()['version']}/events.json: event {event['id']} is not as Karim "
                          "approved it" for event in approved])

    def test_an_approved_event_published_without_a_series_switched_off_passes_and_an_added_one_fails(self):
        both = next(event for event in read_reviewed()["approved"] if len(event["commodities"]) > 1)
        event = {**{key: both.get(key) for key in EVENT}, "available_on": both["published_on"], "reasons": []}
        (self.root / "bundles" / "two" / "forecasts" / EVENTS).write_text(json.dumps(events_file([event])))
        self.run_command("series", "off", both["commodities"][1])
        self.assertEqual(json.loads(self.current(EVENTS).read_text())["events"][0]["commodities"], both["commodities"][:1])
        self.assertEqual(self.found(), [])
        self.change(self.current(EVENTS), lambda data: data["events"][0].update(commodities=["RNGWHHD"]))
        self.assertIn(f"forecasts/{self.pointer()['version']}/{EVENTS}: event {both['id']} is not as Karim approved it",
                      self.found())

    def test_a_named_forecasters_figure_fails(self):
        self.change(self.current("inflation.json"), lambda data: data["parts"][0]["forecasts"]["targets"][0].update(
            {"Example Bank": {"value": 98.7654, "read_from": "row 11"}}))
        self.assertEqual(self.found(), [f"forecasts/{self.pointer()['version']}/inflation.json: holds a forecast row "
                                        "other than the average, highest and lowest (Example Bank)"])

    def test_bank_of_england_minutes_or_any_document_kept_off_the_public_index_fail_but_a_link_does_not(self):
        minutes = {"source_id": "boe", "publisher": "boe", "title": "Monetary Policy Summary and minutes",
                   "url": "https://www.bankofengland.co.uk/monetary-policy-summary-and-minutes/2026/november-2026",
                   "published_on": "2026-11-06", "class": "new", "collected_on": "2026-11-07"}
        self.change(self.current(NEWS), lambda data: data["new"].append(minutes))
        # Bank Rate's figures link to the decisions they come from: a link is no document.
        self.change(self.current("rates.json"), lambda data: data["parts"][0]["rate"].update(url=minutes["url"]))
        self.change(self.public / "briefings" / "2026-04-01.json", lambda data: next(iter(
            data["documents"].values())).update(source_id="boe"))
        self.assertEqual(self.found(), [
            "briefings/2026-04-01.json: holds a document of boe, which is kept off the public index",
            f"forecasts/{self.pointer()['version']}/{NEWS}: holds a document of boe, which is kept off the public index"])

    def test_a_key_fails_by_its_form_its_name_or_its_value_and_the_value_is_never_said(self):
        self.change(self.current("cards.json"), lambda data: data.update(note="sk-proj-" + "a1B2" * 8))
        self.change(self.current("index.json"), lambda data: data.update(dashboard_password="hunter2hunter2"))
        self.change(self.current(NEWS), lambda data: data["new"][0].update(title="cohere-made-up-value-123"))
        with patch.dict("os.environ", {"COHERE_API_KEY": "cohere-made-up-value-123"}):
            found = self.found()
        version = self.pointer()["version"]
        self.assertEqual(found, [f"forecasts/{version}/cards.json: holds what looks like a key",
                                 f"forecasts/{version}/index.json: holds a field named dashboard_password",
                                 f"forecasts/{version}/{NEWS}: holds the value of COHERE_API_KEY"])
        self.assertNotIn("hunter2", " ".join(found))


    def test_a_google_style_key_fails_by_its_form(self):
        self.change(self.current("cards.json"), lambda data: data.update(note="AIza" + "Sy0-b_C" * 5))
        self.assertEqual(self.found(), [f"forecasts/{self.pointer()['version']}/cards.json: holds what looks like a key"])

    def test_no_key_and_no_long_unknown_name_is_printed_wherever_it_sits(self):
        key, made_up = "sk-proj-" + "a1B2" * 8, "cohere-made-up-value-123"
        unknown = "a-private-note-from-the-desk-of-someone"
        (self.public / f"{key}.json").write_text("{}")
        (self.public / f"{made_up}.json").write_text("{}")
        self.current(f"{unknown}.json").write_text("{}")
        self.change(self.current(NEWS), lambda data: data["new"][0].update(source_id=made_up))
        self.change(self.current("cards.json"), lambda data: data.update(series_id=unknown))
        self.change(self.current("inflation.json"), lambda data: data["parts"][0]["forecasts"]["targets"][0].update(
            {unknown: {"value": 1.0}}))
        with patch.dict("os.environ", {"COHERE_API_KEY": made_up}):
            said = "\n".join(self.found())
        for secret in (key, made_up, unknown):
            self.assertNotIn(secret, said)
        self.assertIn("[a key]", said)
        self.assertIn("[the value of COHERE_API_KEY]", said)
        self.assertIn("a-privat… (39 characters)", said)


class SwitchedOffTests(AuditCase):
    """What a decision took down must not be public: the publish step does it, and the check catches a step that did
    not."""

    def publish_headlines(self):
        strip.save(self.root, {"eia_news": {"refreshed_at": NOW, "headlines": [
            {"title": "Henry Hub rose", "url": "https://www.eia.gov/todayinenergy/1", "at": NOW}]}})
        strip.switch(self.root, ["eia_news"], on=True, now=NOW)
        self.run_command("publish")
        self.assertTrue(json.loads((self.public / strip.HEADLINES).read_text())["outlets"])
        self.assertEqual(self.found(), [])

    def test_an_outlet_switched_off_but_still_public_fails(self):
        self.publish_headlines()
        strip.switch(self.root, ["eia_news"], on=False, now=NOW)  # decided, but not yet published
        self.assertEqual(self.found(), [f"{strip.HEADLINES}: shows eia_news, whose headlines are switched off"])

    def test_headlines_still_public_while_a_series_may_not_be_quoted_fail(self):
        self.publish_headlines()
        (self.root / "series-off.json").write_text(json.dumps({"off": ["BREPUUS"]}))
        self.assertIn(f"{strip.HEADLINES}: shows headlines while a series may not be quoted", self.found())

    def test_the_meter_switched_off_but_still_public_fails(self):
        meter.switch(self.root, on=False, now=NOW)
        self.assertEqual(self.found(), [f"{meter.FILE}: shows the news meter, which is switched off"])

    def test_a_withdrawn_briefing_whose_text_is_still_public_fails_in_every_version(self):
        kept = (self.public / "briefings" / "2026-04-08.json").read_text()
        corrections.withdraw(self.root, "2026-04-08", reason="A figure was wrong.", at=NOW)
        self.run_command("publish")
        self.assertEqual(self.found(), [])
        for name in ("2026-04-08.json", "2026-04-08.v1.json"):  # a publish step that failed to take the text down
            (self.public / "briefings" / name).write_text(kept)
        self.assertEqual(self.found(), [f"briefings/{name}: shows the text of a briefing that was withdrawn"
                                        for name in ("2026-04-08.json", "2026-04-08.v1.json")])


class CommandTests(AuditCase):
    def test_the_command_lists_the_problems_and_fails_or_says_the_folder_passed(self):
        said = io.StringIO()
        with redirect_stdout(said):
            main(["audit", "--root", str(self.root), "--public", str(self.public), "--private", str(self.private)])
        self.assertIn("passed", said.getvalue())
        (self.public / "notes.txt").write_text("")
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stopped, \
                patch("sys.stderr", new_callable=io.StringIO) as error:
            main(["audit", "--root", str(self.root), "--public", str(self.public), "--private", str(self.private)])
        self.assertEqual(stopped.exception.code, 1)
        self.assertIn("notes.txt: belongs to no listed feature", error.getvalue())


class FolderTests(AuditCase):
    def test_a_folder_that_is_missing_or_not_a_folder_fails(self):
        file = self.root.parent / "a-file"
        file.write_text("")
        for name, missing in (("public", self.root.parent / "pubilc"), ("public", file),
                              ("root", self.root.parent / "idnex"), ("private", self.root.parent / "archive" / "x")):
            with self.subTest(name=name, missing=missing):
                folders = {"public": self.public, "root": self.root, "private": self.private, name: missing}
                found = problems(folders["public"], folders["root"], private=folders["private"])
                self.assertEqual(found, [f"--{name} {missing}: is not a folder"])

    def test_a_root_with_no_bundle_pointer_fails(self):
        (self.root / "current").unlink()
        self.assertEqual(self.found(), [f"--root {self.root}: has no current bundle, so it is not the app's folder"])

    def test_a_private_folder_with_no_drafts_fails(self):
        shutil.rmtree(self.private / "drafts")
        self.assertEqual(self.found(), [f"--private {self.private}: has no drafts folder, so no trial could be looked for"])

    def test_without_the_private_folder_the_command_says_trials_were_not_looked_for(self):
        said = io.StringIO()
        with redirect_stdout(said):
            main(["audit", "--root", str(self.root), "--public", str(self.public)])
        self.assertIn("trial briefings, which were not looked for", said.getvalue())
        self.assertNotIn("nothing private was found", said.getvalue())

    def test_an_empty_public_folder_or_one_without_the_pointer_fails(self):
        (self.forecasts / "current.json").unlink()
        self.assertEqual(self.found(), ["forecasts/current.json: is missing, so no publication is served"])
        empty = self.root.parent / "empty"
        empty.mkdir()
        self.assertEqual(problems(empty, self.root, private=self.private),
                         ["forecasts/current.json: is missing, so no publication is served"])

    def test_the_passing_line_says_how_many_files_were_checked(self):
        said = io.StringIO()
        with redirect_stdout(said):
            main(["audit", "--root", str(self.root), "--public", str(self.public), "--private", str(self.private)])
        count = sum(1 for path in self.public.rglob("*") if path.is_file() and not any(
            part.startswith(".") for part in path.relative_to(self.public).parts))
        self.assertIn(f"passed: {count} files checked", said.getvalue())

    def test_each_draft_that_cannot_be_read_fails_so_no_trial_goes_unlooked_for(self):
        drafts = self.private / "drafts"
        (drafts / "daily-20260410T033000Z.json").write_text("{")
        (drafts / "daily-20260411T033000Z.json").write_text(json.dumps({"items": "not a list"}))
        self.assertEqual(self.found(), [f"--private {self.private}: drafts/{name} cannot be read, so its trial was not "
                                        "looked for" for name in ("daily-20260410T033000Z.json",
                                                                  "daily-20260411T033000Z.json")])
