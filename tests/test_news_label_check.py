"""Checking the news labels by hand (evals/news_labels): the sample, the sheet to fill in and the comparison.

The archives are made up: every title and text is invented, and only the publishers' names are real."""

from collections import Counter
from contextlib import closing, redirect_stdout
import csv
from datetime import date, timedelta
from io import StringIO
from itertools import pairwise
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from evals.news_labels.__main__ import main
from evals.news_labels.sample import development
from scripts.ingestion.common import document
from scripts.ingestion.storage import prepare_database, store_article
from scripts.sources import news_labels

PRIVATE = "do-not-open-before-labelling.json"
EIA_TITLES = ("Crude oil output rose", "Natural gas storage fell", "Electricity demand grew", "Wind output grew",
              "Coal exports fell", "Global oil and natural gas demand grew", "Brazil built solar plants")
UK_TITLES = ("New reactor approved", "Offshore wind lease signed", "Gas field plan published", "Board member appointed")
# One title for each word group of the recheck that the titles above do not name.
RECHECK_TITLES = ("Great British Energy board appointed", "Fusion plant site chosen", "Grants for electric cars extended",
                  "Grid upgrade approved")


def archive(path, sources):
    """An archive with so many documents of each publisher, dated on days of their own."""
    with closing(sqlite3.connect(path)) as db:
        prepare_database(db)
        for source, titles, count in sources:
            for n in range(count):
                doc = document(source, f"https://example.org/{source}/{n}", f"{titles[n % len(titles)]} ({n})",
                               date(2026, 1, 1) + timedelta(days=n), "release")
                doc["paragraphs"] = [f"The opening words of document {n}."]
                store_article(db, doc, b"page", retrieved_at="2026-12-01T00:00:00+00:00")
    return path


class SampleCase(unittest.TestCase):
    """Two made-up archives, and the commands run on them."""

    UK = (UK_TITLES, 80)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.archives = [
            archive(self.root / "main.sqlite3", [
                ("eia_news", EIA_TITLES, 210), ("eia_gas_storage", ["Weekly Natural Gas Storage Report"], 12),
                ("eia_petroleum", ["Weekly Petroleum Status Report"], 12),
                ("eia_steo", ["Short-Term Energy Outlook"], 12), ("fed", ["Minutes"], 12), ("bls", ["Consumer Price Index"], 12),
                ("ons", ["Consumer price inflation, UK"], 12), ("ofgem", ["Energy price cap will fall"], 12),
                ("commons_library", ["Interest rates"], 12), ("clew", ["Outlet story"], 12)]),
            archive(self.root / "uk.sqlite3", [("desnz", *self.UK)])]

    def run_command(self, *args):
        with redirect_stdout(StringIO()) as out:
            code = main([str(arg) for arg in args])
        return code, out.getvalue()

    def sample(self, name="one", *extra, archives=None):
        folder = self.root / name
        given = [arg for path in archives or self.archives for arg in ("--archive", path)]
        self.printed = self.run_command("sample", *given, "--out", folder, *extra)[1]
        return folder

    def fill(self, folder, change=lambda items: None):
        """A sheet filled with the rules' own labels, but for what `change` does to them."""
        sheet, private = read(folder / "sheet.json"), read(folder / PRIVATE)
        for item, own in zip(sheet["items"], private["items"]):
            item.update(topics=own["topics"], region=own["region"])
        change(sheet["items"])
        path = self.root / "filled.json"
        path.write_text(json.dumps(sheet))
        return path

    def compare(self, change=lambda items: None, folder=None):
        folder = folder or self.sample()
        code, self.printed = self.run_command("compare", folder, self.fill(folder, change))
        return code, read(folder / "comparison.json")

    def refused(self, folder, filled, words):
        with self.assertRaises(SystemExit) as stopped:
            self.run_command("compare", folder, filled)
        self.assertIn(words, str(stopped.exception))
        self.assertFalse((folder / "comparison.json").exists())


class LabelCheckTest(SampleCase):
    def test_the_sample_is_50_documents_with_enough_of_every_group_and_is_the_same_each_time(self):
        before = [path.read_bytes() for path in self.archives]
        folder = self.sample()
        again = self.sample("again")
        for name in ("sheet.json", "sheet.csv", PRIVATE):
            self.assertEqual((folder / name).read_bytes(), (again / name).read_bytes())
        self.assertEqual([path.read_bytes() for path in self.archives], before)
        private = read(folder / PRIVATE)
        items = private["items"]
        self.assertEqual(len({item["key"] for item in items}), 50)
        publishers = Counter(item["source_id"] for item in items)
        topics = Counter(topic for item in items for topic in item["topics"])
        regions = Counter(item["region"] for item in items)
        for source in ("eia_news", "eia_gas_storage", "eia_petroleum", "eia_steo", "fed", "bls", "ons", "ofgem", "commons_library",
                       "desnz"):
            self.assertGreaterEqual(publishers[source], 2, source)
        for topic in ("oil", "gas", "electricity", "renewables"):
            self.assertGreaterEqual(topics[topic], 8, topic)
        for region in ("us", "uk", "global"):
            self.assertGreaterEqual(regions[region], 8, region)
        self.assertGreaterEqual(sum(len(item["topics"]) > 1 for item in items), 5)
        self.assertGreaterEqual(sum(not item["topics"] for item in items), 5)
        self.assertEqual(private["too_small"], [])
        # An outlet is not in the news list, and the documents the rules were written on are never drawn.
        self.assertEqual(publishers["clew"], 0)
        self.assertFalse([item["key"] for item in items if development(item["key"])])

    def test_a_group_with_too_few_documents_is_named_with_its_count_and_never_filled_up(self):
        small = archive(self.root / "small.sqlite3", [("eia_news", ["Crude oil output rose"], 40), ("fed", ["Minutes"], 12)])
        folder = self.sample(archives=[small])
        private = read(folder / PRIVATE)
        self.assertLess(len(private["items"]), 50)
        short = {group["group"]: (group["chosen"], group["needed"]) for group in private["too_small"]}
        self.assertEqual(short["publisher eia_petroleum"], (0, 2))
        self.assertEqual(short["topic gas"], (0, 8))
        self.assertEqual(short["region uk"], (0, 8))
        self.assertEqual(short["several topics"], (0, 5))
        self.assertEqual(short["all items"], (len(private["items"]), 50))
        self.assertNotIn("publisher fed", short)
        self.assertIn("publisher eia_petroleum: 0 of 2", self.printed)

    def test_the_sheet_says_nothing_of_the_rules_labels(self):
        folder = self.sample()
        sheet, private = read(folder / "sheet.json"), read(folder / PRIVATE)
        self.assertEqual(set(sheet), {"format", "sample", "explanation", "items"})
        for item in sheet["items"]:
            self.assertEqual(set(item), {"number", "publisher", "title", "published_on", "extract", "link", "topics", "region"})
            self.assertEqual((item["topics"], item["region"]), (None, None))
        self.assertIn("not open", private["note"])
        self.assertEqual(sorted(path.name for path in folder.iterdir()), [PRIVATE, "sheet.csv", "sheet.json"])
        # The order is another one than that of the choice: neither publishers nor groups stand together.
        publishers = [item["publisher"] for item in sheet["items"]]
        self.assertGreater(sum(a != b for a, b in pairwise(publishers)), 20)

    def test_the_csv_holds_the_same_as_the_json(self):
        folder = self.sample()
        sheet = read(folder / "sheet.json")
        with open(folder / "sheet.csv", encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file))
        start = next(n for n, row in enumerate(rows) if row[:1] == ["number"])
        self.assertEqual(rows[0][:2], ["sample", sheet["sample"]])
        self.assertEqual([row[:2] for row in rows[1:start]], [list(pair) for pair in sheet["explanation"]])
        self.assertEqual([dict(zip(rows[start], row)) for row in rows[start + 1:]],
                         [{name: "" if value is None else str(value) for name, value in item.items()} for item in sheet["items"]])

    def test_a_second_sample_is_fresh(self):
        first = self.sample()
        second = self.sample("two", "--exclude", first)
        keys = [{item["key"] for item in read(folder / PRIVATE)["items"]} for folder in (first, second)]
        self.assertEqual((len(keys[1]), keys[0] & keys[1]), (50, set()))
        third = {item["key"] for item in read(self.sample("three", "--exclude", second) / PRIVATE)["items"]}
        self.assertEqual(third & (keys[0] | keys[1]), set())  # what the second left out stays out

    def test_a_sample_is_never_written_over(self):
        folder = self.sample()
        with self.assertRaises(SystemExit):
            self.sample()
        self.assertTrue((folder / "sheet.json").is_file())

    # The comparison

    def test_the_same_labels_pass(self):
        code, result = self.compare()
        self.assertEqual((code, result["verdict"], result["differences"]), (0, "passed", []))
        self.assertIn("50 of 50", self.printed)

    def test_a_filled_csv_is_read_too(self):
        folder = self.sample()
        private = read(folder / PRIVATE)
        with open(folder / "sheet.csv", encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file))
        start = next(n for n, row in enumerate(rows) if row[:1] == ["number"])
        for row, own in zip(rows[start + 1:], private["items"]):
            row[-2:] = [", ".join(own["topics"]).title() or "none", own["region"].upper()]
        filled = self.root / "filled.csv"
        with open(filled, "w", newline="") as file:
            csv.writer(file).writerows(rows)
        self.assertEqual(self.run_command("compare", folder, filled)[0], 0)

    def test_an_incomplete_sheet_or_one_of_another_sample_is_refused(self):
        folder = self.sample()
        self.refused(folder, folder / "sheet.json", "number 1 has no topics")
        self.refused(folder, folder / "sheet.csv", "number 1 has no topics")
        self.refused(folder, self.fill(folder, lambda items: items[4].update(region=None)), "number 5 has no region")
        self.refused(folder, self.fill(folder, lambda items: items[4].update(topics=["coal"])), "number 5")
        self.refused(folder, self.fill(folder, lambda items: items.pop()), "number 50 is missing")
        self.refused(folder, self.fill(folder, lambda items: items[4].update(title="Another")), "number 5")
        garbled = self.root / "garbled.csv"
        garbled.write_bytes((folder / "sheet.csv").read_bytes().decode("utf-8-sig").encode("cp1252", "replace"))
        self.refused(folder, garbled, "UTF-8")
        other = self.sample("two", "--exclude", folder)
        self.refused(folder, self.fill(other), "another sample")

    def test_the_persons_labels_are_saved_first_and_cannot_be_changed_after_the_comparison(self):
        folder = self.sample()
        with patch("evals.news_labels.__main__.compare", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.run_command("compare", folder, self.fill(folder))
        self.assertEqual(len(read(folder / "labels.json")["items"]), 50)
        self.assertEqual(self.compare(folder=folder)[0], 0)
        with self.assertRaises(SystemExit) as stopped:
            self.compare(lambda items: items[0].update(region="global" if items[0]["region"] != "global" else "us"), folder)
        self.assertIn("already saved", str(stopped.exception))

    def test_three_wrong_regions_fail_and_two_do_not(self):
        def wrong(count):
            def change(items):
                for item in [item for item in items if item["region"] == "us"][:count]:
                    item["region"] = "global"
            return change
        self.assertEqual(self.compare(wrong(2))[1]["verdict"], "passed")
        code, result = self.compare(wrong(3), self.sample("two"))
        self.assertEqual((code, result["verdict"], len(result["differences"])), (1, "failed", 3))
        self.assertIn("47 of 50", self.printed)

    def test_one_uk_item_labelled_us_fails(self):
        code, result = self.compare(lambda items: next(i for i in items if i["region"] == "us").update(region="uk"))
        self.assertEqual((code, result["verdict"]), (1, "failed"))
        self.assertIn("UK and US", self.printed)

    def test_a_topic_below_80_percent_fails_though_the_total_passes(self):
        def change(items):  # the person finds these not about oil, where the rules do: a quarter of oil's, few of all
            oil = [item for item in items if "oil" in item["topics"]]
            for item in oil[:len(oil) // 4 + 1]:
                item["topics"] = [topic for topic in item["topics"] if topic != "oil"]
        _, result = self.compare(change)
        self.assertEqual(result["verdict"], "failed")
        failed = [rule["rule"] for rule in result["rules"] if rule["state"] == "failed"]
        self.assertIn("oil", failed)
        self.assertNotIn("gas", failed)

    def test_missing_labels_count_as_well_as_wrong_ones(self):
        def change(items):  # topics the rules did not give
            for item in [item for item in items if "gas" not in item["topics"]][:20]:
                item["topics"] = [*item["topics"], "gas"]
        _, result = self.compare(change)
        self.assertEqual(result["topics"]["gas"]["right"], result["topics"]["gas"]["given"])
        self.assertEqual(result["verdict"], "failed")

    def test_a_short_sample_cannot_pass_and_a_small_group_is_named_beside_the_verdict(self):
        small = archive(self.root / "small.sqlite3", [("eia_news", EIA_TITLES, 40), ("desnz", UK_TITLES, 20)])
        code, result = self.compare(folder=self.sample(archives=[small]))
        self.assertEqual((code, result["verdict"]), (1, "undecided"))
        self.assertIn("fewer than 50", self.printed)
        without_weekly = archive(self.root / "most.sqlite3", [
            (source, titles, count) for source, titles, count in (
                ("eia_news", EIA_TITLES, 210), ("desnz", UK_TITLES, 80), ("fed", ["Minutes"], 12))])
        code, result = self.compare(folder=self.sample("two", archives=[without_weekly]))
        self.assertEqual((code, result["verdict"]), (0, "passed, but not checked on every group"))
        self.assertIn("publisher eia_petroleum", self.printed)

    def test_rules_changed_since_the_sample_was_drawn_are_not_the_ones_compared(self):
        folder = self.sample()
        with patch.dict(news_labels.HOME, {"fed": "uk"}):
            self.refused(folder, self.fill(folder), "rules have changed")


class RecheckTest(SampleCase):
    """The recheck after the rules for electricity and renewables were corrected: 20 fresh items that name them."""

    UK = (UK_TITLES + RECHECK_TITLES, 160)

    def recheck(self, name="re", archives=None):
        first = self.root / "first"
        if not first.exists():
            self.sample("first", archives=archives)
        return self.sample(name, "--recheck", "--exclude", first, archives=archives)

    def test_it_draws_20_fresh_items_with_enough_of_each_fix_over_both_publishers(self):
        folder = self.recheck()
        private = read(folder / PRIVATE)
        items = private["items"]
        first = {item["key"] for item in read(self.root / "first" / PRIVATE)["items"]}
        self.assertEqual(len({item["key"] for item in items}), 20)
        self.assertFalse({item["key"] for item in items} & first)
        self.assertFalse([item["key"] for item in items if development(item["key"])])
        titles = Counter(item["title"].split(" (")[0] for item in items)
        self.assertGreaterEqual(titles["Wind output grew"] + titles["Brazil built solar plants"]
                                + titles["Offshore wind lease signed"], 4)
        self.assertGreaterEqual(titles["Great British Energy board appointed"], 3)
        self.assertGreaterEqual(titles["Fusion plant site chosen"], 3)
        self.assertGreaterEqual(titles["Grants for electric cars extended"], 3)
        self.assertGreaterEqual(titles["Electricity demand grew"] + titles["Grid upgrade approved"], 4)
        # Every item names a fix's words: none of the titles that name none is drawn.
        self.assertFalse(set(titles) & {"Crude oil output rose", "Gas field plan published", "New reactor approved",
                                        "Board member appointed", "Coal exports fell"})
        self.assertEqual({item["source_id"] for item in items}, {"eia_news", "desnz"})
        self.assertEqual((private["check"], private["too_small"]), ("recheck", []))
        self.assertIn("at least 3 fusion", private["rule"])
        self.assertEqual((folder / "sheet.json").read_bytes(), (self.recheck("again") / "sheet.json").read_bytes())

    def test_a_word_group_with_too_few_items_is_named(self):
        without = archive(self.root / "without.sqlite3", [("desnz", UK_TITLES, 80)])
        private = read(self.recheck(archives=[self.archives[0], without]) / PRIVATE)
        short = {group["group"]: (group["chosen"], group["needed"]) for group in private["too_small"]}
        self.assertEqual(short["fusion"], (0, 3))
        self.assertEqual(short["Great British Energy"], (0, 3))
        self.assertNotIn("renewable source", short)

    def test_it_needs_the_first_check_to_leave_out(self):
        with self.assertRaises(SystemExit) as stopped:
            self.sample("re", "--recheck")
        self.assertIn("--exclude", str(stopped.exception))
        self.assertFalse((self.root / "re").exists())

    def test_the_choice_does_not_depend_on_the_rules_labels(self):
        keys = {item["key"] for item in read(self.recheck() / PRIVATE)["items"]}
        with patch("evals.news_labels.sample.labels", return_value={"topics": [], "region": "us"}):
            again = {item["key"] for item in read(self.recheck("again") / PRIVATE)["items"]}
        self.assertEqual(keys, again)

    def test_the_same_labels_pass_and_the_verdict_names_what_was_checked(self):
        code, result = self.compare(folder=self.recheck())
        self.assertEqual(code, 0)
        self.assertEqual(result["verdict"], "passed")
        self.assertIn("oil, gas and region rest on the first check", result["checked"])
        self.assertIn("oil, gas and region rest on the first check", self.printed)
        self.assertEqual([rule["rule"] for rule in result["rules"]],
                         ["region", "no UK and US mix-up", "all topics", "electricity", "renewables"])
        self.assertIn("20 of 20", self.printed)

    def test_two_wrong_regions_fail_and_one_does_not(self):
        def wrong(count):
            def change(items):
                for item in [item for item in items if item["region"] == "us"][:count]:
                    item["region"] = "global"
            return change
        self.assertEqual(self.compare(wrong(1), self.recheck())[0], 0)
        code, result = self.compare(wrong(2), self.recheck("two"))
        self.assertEqual((code, result["verdict"]), (1, "failed"))

    def test_electricity_below_80_percent_fails(self):
        def change(items):
            for item in [item for item in items if "electricity" in item["topics"]][:2]:
                item["topics"] = [topic for topic in item["topics"] if topic != "electricity"]
            for item in [item for item in items if "electricity" not in item["topics"]][:2]:
                item["topics"] = [*item["topics"], "electricity"]
        _, result = self.compare(change, self.recheck())
        failed = [rule["rule"] for rule in result["rules"] if rule["state"] == "failed"]
        self.assertIn("electricity", failed)
        self.assertEqual(result["verdict"], "failed")

    def test_a_short_recheck_cannot_pass(self):
        small = archive(self.root / "small.sqlite3", [("eia_news", EIA_TITLES, 60), ("desnz", UK_TITLES, 20)])
        code, result = self.compare(folder=self.recheck(archives=[small]))
        self.assertEqual((code, result["verdict"]), (1, "undecided"))
        self.assertIn("fewer than 20", self.printed)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
