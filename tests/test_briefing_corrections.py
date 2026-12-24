"""Correcting, withdrawing and restoring a published briefing (scripts/briefing/corrections.py), its history, and the
series off switch on every version, seen as Karim runs the commands and as a visitor fetches the files.

The commands are `python -m scripts.deploy briefings correct|withdraw|restore|show`; the files are read through the
API's briefing addresses, as a page with no web server in front reads them. The pages are tested in
web/src/briefing/Briefing.test.tsx, and a publisher's own revision in tests/test_briefing_pages.py."""

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts.briefing import published
from scripts.deploy import bundle
from scripts.sources.permissions import permissions
from scripts.deploy.cli import main
from tests.test_briefing_pages import api

DAY = "2026-04-08"
FIXTURE = Path(__file__).resolve().parents[1] / "web" / "src" / "briefing" / "fixtures" / f"{DAY}.json"
FORECASTS = Path(__file__).resolve().parents[1] / "web" / "src" / "forecast" / "fixtures"
FIRST = "US natural gas storage ended the winter above its five-year average, EIA reported on 7 April 2026."


class BriefingCase(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder, self.root, self.public = folder, folder / "bundles", folder / "public"
        (self.root / published.STORE).mkdir(parents=True)
        shutil.copy(FIXTURE, self.root / published.STORE / FIXTURE.name)
        self.client = api(self.public)
        published.write_public(self.root, self.public)  # as the server's start does

    def command(self, *arguments, fails=False):
        said, problem = io.StringIO(), io.StringIO()
        with redirect_stdout(said), redirect_stderr(problem):
            try:
                main(["briefings", *arguments, "--root", str(self.root), "--public", str(self.public)])
            except SystemExit as stop:
                self.assertTrue(fails and stop.code, problem.getvalue())
                return problem.getvalue()
        self.assertFalse(fails, said.getvalue())
        return said.getvalue()

    def fetch(self, name):
        reply = self.client.get(f"/api/briefings/{name}")
        self.assertEqual(reply.status_code, 200, name)
        return reply.json()

    def corrected_items(self, text, name="corrected.json"):
        """The briefing as `show` prints it, with its first sentence changed by hand, saved for `correct`."""
        briefing = json.loads(self.command("show", DAY))
        briefing["items"][0]["sentences"][0]["text"] = text
        path = self.folder / name
        path.write_text(json.dumps(briefing))
        return path

    def listed(self):
        return {entry["date"]: entry for entry in self.fetch("index.json")["briefings"]}



class CorrectionsTest(BriefingCase):
    def test_a_correction_is_a_new_version_with_its_note_and_the_earlier_one_stays_readable(self):
        self.assertEqual(self.fetch(f"{DAY}.json")["items"][0]["sentences"][0]["text"], FIRST)
        path = self.corrected_items("US natural gas storage ended the winter below its five-year average.")
        self.command("correct", DAY, "--file", str(path), "--note", "Storage ended below the average, not above.")
        shown = self.fetch(f"{DAY}.json")
        self.assertEqual(shown["version"], 2)
        self.assertEqual(shown["items"][0]["sentences"][0]["text"], "US natural gas storage ended the winter below its five-year average.")
        (change,) = shown["history"]
        self.assertEqual((change["version"], change["change"], change["note"]),
                         (2, "corrected", "Storage ended below the average, not above."))
        self.assertTrue(change["at"])
        # The first version keeps its own address and its own words.
        first = self.fetch(f"{DAY}.v1.json")
        self.assertEqual((first["version"], first["items"][0]["sentences"][0]["text"]), (1, FIRST))
        self.assertEqual(self.listed()[DAY]["version"], 2)
        # The command's own version address answers as a day that never had one: the current version is the day's.
        never = self.client.get("/api/briefings/1999-01-01.json")
        for name in (f"{DAY}.v2.json", f"{DAY}.v3.json", f"{DAY}.v0.json", f"{DAY}.v01.json"):
            reply = self.client.get(f"/api/briefings/{name}")
            self.assertEqual((reply.status_code, reply.content), (never.status_code, never.content), name)


    def test_a_withdrawn_briefing_shows_the_reason_at_its_address_and_the_list_and_topics_agree(self):
        self.command("correct", DAY, "--file", str(self.corrected_items("Storage ended below average.")),
                     "--note", "Below, not above.")
        self.command("withdraw", DAY, "--reason", "It rested on a misread table.")
        shown = self.fetch(f"{DAY}.json")
        self.assertEqual((shown["version"], shown["items"], shown["documents"]), (3, [], {}))
        self.assertEqual(shown["withdrawn"]["reason"], "It rested on a misread table.")
        self.assertEqual([change["change"] for change in shown["history"]], ["corrected", "withdrawn"])
        # No earlier version shows the text either, and the list names it withdrawn with no items or topics.
        for name in (f"{DAY}.v1.json", f"{DAY}.v2.json"):
            earlier = self.fetch(name)
            self.assertEqual((earlier["items"], earlier["withdrawn"]["reason"]), ([], "It rested on a misread table."))
        entry = self.listed()[DAY]
        self.assertEqual((entry["withdrawn"], entry["items"], entry["topics"]), (True, 0, []))
        self.assertFalse([path for path in self.public.rglob("*.json") if FIRST.encode() in path.read_bytes()])
        # The store keeps every word.
        self.assertIn(FIRST, json.loads(self.command("show", DAY, "--version", "1"))["items"][0]["sentences"][0]["text"])

    def test_restoring_brings_back_the_chosen_version_as_a_new_one(self):
        self.command("correct", DAY, "--file", str(self.corrected_items("Storage ended below average.")),
                     "--note", "Below, not above.")
        self.command("withdraw", DAY, "--reason", "Withdrawn while it is checked.")
        self.command("restore", DAY, "--version", "1")
        shown = self.fetch(f"{DAY}.json")
        self.assertEqual((shown["version"], shown["items"][0]["sentences"][0]["text"]), (4, FIRST))
        self.assertNotIn("withdrawn", shown)
        self.assertEqual(shown["history"][-1]["change"], "restored")
        self.assertEqual(shown["history"][-1]["from_version"], 1)
        self.assertEqual(self.fetch(f"{DAY}.v2.json")["items"][0]["sentences"][0]["text"], "Storage ended below average.")
        self.assertEqual(self.listed()[DAY]["topics"], ["electricity", "gas"])

    def test_a_change_saved_whose_public_copy_failed_is_published_by_running_it_again(self):
        written = published.write_public
        calls = []

        def fails_once(*arguments):
            calls.append(arguments)
            if len(calls) == 1:
                raise OSError("disk full")
            return written(*arguments)

        corrected = str(self.corrected_items("Storage ended below average."))
        public = self.public / published.STORE / f"{DAY}.json"
        # Each change, the text it takes off the site and the text it puts there.
        for arguments, gone, shown in (
                (("correct", DAY, "--file", corrected, "--note", "Below, not above."), FIRST, "Storage ended below average."),
                (("withdraw", DAY, "--reason", "Misread."), "Storage ended below average.", "Misread."),
                (("restore", DAY, "--version", "1"), "\"withdrawn\": {", FIRST)):
            with self.subTest(arguments=arguments):
                calls.clear()
                with patch("scripts.deploy.cli.published.write_public", fails_once):
                    self.assertIn("Run this again", self.command(*arguments, fails=True))
                    self.assertNotIn(shown, public.read_text())  # saved, yet the site still shows the old version
                    said = self.command(*arguments)
                self.assertIn("The public copy was written again", said)
                self.assertIn(shown, public.read_text())
                self.assertNotIn(gone, public.read_text())
        # One version per change, however many runs it took.
        shown = self.fetch(f"{DAY}.json")
        self.assertEqual(([change["change"] for change in shown["history"]], shown["version"]),
                         (["corrected", "withdrawn", "restored"], 4))
        self.assertEqual(shown["items"][0]["sentences"][0]["text"], FIRST)

    def test_a_change_that_cannot_be_made_writes_nothing_and_one_already_made_only_the_same_public_copy(self):
        before = sorted(path.read_bytes() for path in self.folder.rglob("*.json"))
        path = self.corrected_items(FIRST)  # the same text: nothing to correct
        for arguments in (("correct", DAY, "--file", str(path), "--note", "None."), ("restore", DAY, "--version", "1")):
            with self.subTest(arguments=arguments):
                self.assertIn("Nothing to change in the store", self.command(*arguments))
        cases = [("correct", DAY, "--file", str(self.corrected_items("Changed.", "changed.json")), "--note", " "),
                 ("correct", "2026-04-09", "--file", str(path), "--note", "No such day."),
                 ("withdraw", DAY), ("restore", DAY, "--version", "7")]
        broken = self.folder / "broken.json"
        broken.write_text(json.dumps({"items": [{"id": "item-1"}]}))
        cases.append(("correct", DAY, "--file", str(broken), "--note", "Broken."))
        unknown = json.loads(self.command("show", DAY))
        unknown["items"][0]["claims"]["claim-1-1"]["citations"][0]["document"] = "snapshot-99"
        (self.folder / "unknown.json").write_text(json.dumps(unknown))
        cases.append(("correct", DAY, "--file", str(self.folder / "unknown.json"), "--note", "Another document."))
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.command(*arguments, fails=True)
        for name in ("corrected.json", "changed.json", "broken.json", "unknown.json"):
            (self.folder / name).unlink()
        self.assertEqual(sorted(path.read_bytes() for path in self.folder.rglob("*.json")), before)



class OffSwitchTest(BriefingCase):
    """The series off switch (`python -m scripts.deploy series off ID`) on briefings, through the files themselves."""

    def setUp(self):
        super().setUp()
        directory = self.root / "bundles" / "one"
        shutil.copytree(FORECASTS, directory / "forecasts")
        (directory / "manifest.json").write_text(bundle.Manifest("one", "passages", 0, "", "", ()).to_json())
        bundle.switch(self.root, "one")

    def series(self, state, series_id):
        with redirect_stdout(io.StringIO()):
            main(["series", state, series_id, "--root", str(self.root), "--public", str(self.public)])

    def test_an_item_resting_on_a_series_switched_off_is_a_notice_in_every_version_until_it_is_on_again(self):
        self.command("correct", DAY, "--file", str(self.corrected_items("Storage ended below average.")),
                     "--note", "Below, not above.")
        before = {name: self.fetch(name) for name in (f"{DAY}.json", f"{DAY}.v1.json")}
        self.series("off", "RNGWHHD")  # a series of EIA's, so EIA's text may not be quoted either
        for name in (f"{DAY}.json", f"{DAY}.v1.json"):
            shown = self.fetch(name)
            with self.subTest(name=name):
                # Henry Hub's figure (item 2) and the EIA article (item 1) go; Ofgem's cap (item 3) stays.
                self.assertEqual([bool(item.get("withheld")) for item in shown["items"]], [True, True, False])
                self.assertEqual([item["sentences"] for item in shown["items"][:2]], [[], []])
                self.assertEqual(list(shown["documents"]), ["snapshot-2"])
                raw = (self.public / published.STORE / name).read_text()
                for item in before[name]["items"][:2]:
                    for sentence in item["sentences"]:
                        self.assertNotIn(sentence["text"], raw)
        self.assertEqual(self.listed()[DAY]["topics"], ["electricity", "gas"])  # item 3 is about both
        # The store keeps the items, and switching the series on again brings them back.
        self.assertTrue(json.loads(self.command("show", DAY))["items"][0]["sentences"])
        self.series("on", "RNGWHHD")
        for name, shown in before.items():
            self.assertEqual(self.fetch(name), shown)

    def test_a_daily_figure_goes_with_the_outlook_series_it_is_shown_beside(self):
        # The night states Henry Hub's daily price only while its outlook series may be shown too (what_is_new.feed_rule).
        self.series("off", "NGHHUUS")
        shown = self.fetch(f"{DAY}.json")
        self.assertEqual([bool(item.get("withheld")) for item in shown["items"]], [True, True, False])

    def test_another_publishers_text_and_an_item_of_figures_on_no_known_series_follow_the_same_rule(self):
        record = json.loads(self.command("show", DAY))
        allowed = permissions(self.root)
        self.assertEqual(published.series_of(record["items"][1], allowed), {"RNGWHHD", "NGHHUUS"})
        self.assertEqual(published.series_of(record["items"][2], allowed), set())
        # Ofgem no longer public takes only its own item.
        shown = published.public_copy(record, replace(allowed, public=allowed.public - {"ofgem"}))
        self.assertEqual([bool(item.get("withheld")) for item in shown["items"]], [False, False, True])
        self.assertNotIn("snapshot-2", shown["documents"])
        odd = {**record["items"][1], "figures": {"observed-NOSUCH-2026-04-02-v1": "1 unit"}}
        self.assertFalse(published.public_copy({**record, "items": [odd]}, allowed)["items"][0]["sentences"])


if __name__ == "__main__":
    unittest.main()
