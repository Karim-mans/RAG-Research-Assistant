"""The briefing's frozen test days, on invented days: any change is noticed, and development never opens the held-out
lists."""

from contextlib import closing, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from evals.briefing.__main__ import main
from evals.briefing.checks import check_days, check_split
from evals.briefing.reference import (
    ReferenceChanged, approve, changed_files, current_version, load_development, load_held_out, record_version)
from scripts.ingestion.storage import prepare_database, store_article


def a_file(part, *days):
    return {"part": part, "days": list(days)}


class FrozenFilesTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write("development", {"cutoff": "2026-03-02"})
        self.write("held_out", {"cutoff": "2026-03-09"})
        record_version("First lists", folder=self.folder)

    def write(self, part, *days):
        (self.folder / f"{part}.json").write_text(json.dumps(a_file(part, *days)))

    def test_development_days_load_with_their_version_and_fingerprint(self):
        days, version = load_development(self.folder)
        self.assertEqual([day["cutoff"] for day in days], ["2026-03-02"])
        self.assertEqual(version["version"], 1)
        self.assertRegex(version["fingerprint"], "^[0-9a-f]{64}$")

    def test_a_changed_list_is_refused(self):
        self.write("development", {"cutoff": "2026-03-03"})
        with self.assertRaisesRegex(ReferenceChanged, "development.json"):
            load_development(self.folder)

    def test_development_loads_without_opening_the_held_out_lists(self):
        (self.folder / "held_out.json").unlink()
        self.assertEqual(len(load_development(self.folder)[0]), 1)

    def test_a_changed_held_out_list_is_named_but_not_shown(self):
        self.write("held_out", {"cutoff": "2026-03-10"})
        self.assertEqual(changed_files(self.folder), ["held_out.json"])
        with self.assertRaises(ReferenceChanged) as refused:
            load_held_out(self.folder)
        self.assertNotIn("2026-03-10", str(refused.exception))

    def test_a_correction_is_a_new_version_and_the_earlier_one_stays(self):
        first = current_version(self.folder)
        self.write("development", {"cutoff": "2026-03-03"})
        second = record_version("Moved a day", folder=self.folder)
        self.assertEqual(second["version"], 2)
        self.assertNotEqual(second["fingerprint"], first["fingerprint"])
        self.assertEqual(json.loads((self.folder / "versions.json").read_text()), [first, second])
        self.assertEqual(load_development(self.folder)[0], [{"cutoff": "2026-03-03"}])

    def test_a_version_counts_as_checked_only_once_someone_has_approved_exactly_it(self):
        self.assertIsNone(current_version(self.folder)["checked_by"])
        self.write("development", {"cutoff": "2026-03-03"})
        with self.assertRaises(ReferenceChanged):
            approve("Karim", folder=self.folder)
        record_version("Moved a day", folder=self.folder)
        approve("Karim", folder=self.folder)
        self.assertEqual(current_version(self.folder)["checked_by"], "Karim")
        self.write("development", {"cutoff": "2026-03-04"})
        self.assertIsNone(record_version("Moved it again", folder=self.folder)["checked_by"])


QUOTE = "Stocks fell by 360 billion cubic feet, the largest weekly withdrawal on record."


def an_item(**evidence):
    return {"id": "record-withdrawal", "topic": "gas", "what": "Gas stocks fell by a record 360 Bcf.",
            "reason": "The largest weekly fall ever reported.",
            "evidence": {"publisher": "EIA", "url": "https://eia.gov/1", "published_on": "2026-02-05", "held": True,
                         "document_id": "eia_news:1", "quote": QUOTE, "availability": "estimated", **evidence}}


def not_held(**evidence):
    item = an_item(held=False, checked_on="2026-12-20", **evidence)
    del item["evidence"]["document_id"], item["evidence"]["quote"]
    return {**item, "id": "outside"}


def a_day(cutoff="2026-02-05", kinds=("storage_surprise",), items=None, **fields):
    return {"cutoff": cutoff, "kinds": list(kinds), "why": "A record week.",
            "items": [an_item()] if items is None else items, **fields}


class EvidenceTests(unittest.TestCase):
    """Each entry's evidence is what the archive says it was on the day."""

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.save("eia_news:1", "2026-02-05", QUOTE)

    def save(self, document_id, published, text, collected="2026-11-19", source="eia_news", **fields):
        store_article(self.db, {
            "source": source, "url": f"https://eia.gov/{document_id.split(':')[1]}", "title": "Gas",
            "published_on": published, "paragraphs": [text],
            "metadata": {"document_id": document_id, "document_type": "article", "published_at": None,
                         "published_at_source": None, "updated_at": None}, **fields},
            b"<html>", retrieved_at=f"{collected}T03:30:00+00:00")

    def problems(self, *items, **fields):
        return check_days([a_day(items=list(items), **fields)], self.db)

    def test_an_entry_resting_on_the_days_own_document_holds(self):
        self.assertEqual(self.problems(an_item(), not_held()), [])

    def test_the_level_is_the_one_the_shared_rule_gives(self):
        self.assertEqual(self.problems(an_item(availability="confirmed")),
                         ["day 1, entry 1: the availability is estimated, not confirmed"])
        self.assertEqual(self.problems(not_held(availability="confirmed")),
                         ["day 1, entry 1: the availability is estimated, not confirmed"])

    def test_a_missing_level_is_a_problem(self):
        self.assertEqual(self.problems(an_item(availability=None)),
                         ["day 1, entry 1: the availability is estimated, not None"])

    def test_a_copy_with_signs_of_a_later_edit_is_unknown(self):
        edited = an_item(availability="estimated", edit_sign="Reposted to correct a data point, no date given.")
        self.assertEqual(self.problems(edited, an_item()),
                         ["day 1, entry 1: the availability is unknown, not estimated"])

    def test_a_day_resting_mostly_on_unknown_versions_must_be_replaced(self):
        edited = an_item(availability="unknown", edit_sign="Reposted.")
        self.assertEqual(self.problems(edited, an_item()), [])
        self.assertEqual(self.problems(edited), ["day 1: most entries rest on unknown versions; replace the day"])

    def test_the_quote_must_be_in_the_copy_available_that_day(self):
        self.assertEqual(self.problems(an_item(quote="Stocks rose.")),
                         ["day 1, entry 1: the copy available that day does not hold the quote"])

    def test_a_quote_matches_whatever_its_dashes_and_apostrophes(self):
        self.save("eia_news:3", "2026-02-05", "The vote was 5–4, in last month’s report.")
        for quote in ("The vote was 5–4, in last month’s report", "The vote was 5-4, in last month's report"):
            self.assertEqual(self.problems(an_item(document_id="eia_news:3", quote=quote)), [])

    def test_news_of_another_day_is_not_this_days_news(self):
        self.assertEqual(self.problems(an_item(), cutoff="2026-02-06"),
                         ["day 1, entry 1: it was not published on the day"])
        self.assertEqual(self.problems(not_held(published_on="2026-02-06"), an_item()),
                         ["day 1, entry 1: it was not published on the day",
                          "day 1, entry 1: the availability is unknown, not estimated"])

    def test_evidence_the_archive_does_not_hold_cannot_be_marked_as_held(self):
        self.assertEqual(self.problems(an_item(document_id="eia_news:9")),
                         ["day 1, entry 1: the archive holds no such document for that day"])

    def test_a_publisher_kept_off_the_public_site_does_not_count_as_held(self):
        self.save("boe:4", "2026-02-05", "Bank Rate was held.", source="boe")
        self.assertEqual(self.problems(an_item(document_id="boe:4", quote="Bank Rate was held")),
                         ["day 1, entry 1: its publisher is not in the public index, so the briefing cannot use it"])

    def test_a_later_correction_is_quoted_from_the_archive_and_dated_after_the_day(self):
        self.save("eia_news:2", "2026-02-05", "Notice: the February figure was wrong.")
        correction = {"entry": "record-withdrawal", "corrected_on": "2026-02-12", "what": "The figure was wrong.",
                      "document_id": "eia_news:2", "quote": "the February figure was wrong"}
        self.assertEqual(self.problems(an_item(), source_corrections=[correction]), [])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "corrected_on": "2026-02-05"}]),
                         ["day 1, correction 1: it must be dated after the day"])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "quote": "no error"}]),
                         ["day 1, correction 1: the archive does not hold the quote"])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "entry": "other"}]),
                         ["day 1, correction 1: it names no entry of the day"])


def a_split():
    """12 and eight invented days that satisfy every rule."""
    kinds = ["supply_shock", "forecast_change", "storage_surprise", "rate_decision", "inflation_surprise"]
    topics = ["oil", "gas", "electricity", "renewables", "inflation_and_rates"]

    def part(month, busy, quiet):
        days = []
        for n in range(busy):
            items = [{**an_item(), "id": f"{month}-{n}-{m}", "topic": topics[(n + m) % 5]} for m in range(3)]
            days.append(a_day(f"2026-{month}-{n + 1:02}", [kinds[n % 5], *(["crowded"] if n == 0 else [])], items))
        days += [a_day(f"2026-{month}-{n + 20}", ["quiet"], []) for n in range(quiet)]
        days[0]["source_corrections"] = [{"entry": f"{month}-0-0"}]
        return days
    return part("02", 9, 3), part("03", 6, 2)


class SplitTests(unittest.TestCase):
    def problems(self, change):
        development, held_out = deepcopy(a_split())
        change(development, held_out)
        return check_split(development, held_out)

    def test_twelve_and_eight_days_of_every_kind_hold(self):
        self.assertEqual(self.problems(lambda development, held_out: None), [])

    def test_the_parts_have_twelve_and_eight_different_days(self):
        self.assertIn("development has 11 days, not 12", self.problems(lambda development, held_out: development.pop()))
        self.assertIn("a day appears twice",
                      self.problems(lambda development, held_out: held_out[-1].update(cutoff="2026-02-01")))

    def test_both_parts_have_quiet_days_and_every_topic(self):
        def no_quiet(development, held_out):
            for day in held_out[-2:]:
                day.update(kinds=["supply_shock"], items=[{**an_item(), "id": day["cutoff"]}])

        def no_oil(development, held_out):
            for item in (item for day in development for item in day["items"]):
                item["topic"] = "gas"

        self.assertEqual(self.problems(no_quiet), ["held_out has no quiet day"])
        self.assertEqual(self.problems(no_oil), [f"development has no entry on {topic}" for topic in (
            "oil", "electricity", "renewables", "inflation_and_rates")])

    def test_both_parts_have_a_crowded_day_with_at_least_three_entries(self):
        self.assertEqual(self.problems(lambda development, held_out: held_out[0]["kinds"].remove("crowded")),
                         ["held_out has no crowded day"])
        self.assertEqual(self.problems(lambda development, held_out: held_out[1]["kinds"].append("crowded")), [])
        self.assertEqual(self.problems(lambda development, held_out: development[0]["items"].pop()),
                         ["development day 1: a crowded day lists at least 3 entries, not 2"])

    def test_every_kind_of_day_is_among_the_twenty(self):
        def no_rates(development, held_out):
            for day in development + held_out:
                day["kinds"] = [kind for kind in day["kinds"] if kind != "rate_decision"] or ["supply_shock"]
        self.assertEqual(self.problems(no_rates), ["no day is a rate_decision"])

    def test_at_least_two_days_had_a_source_corrected_later(self):
        self.assertEqual(self.problems(lambda development, held_out: held_out[0].pop("source_corrections")),
                         ["fewer than 2 days have a source corrected later"])

    def test_a_quiet_day_lists_nothing_and_another_day_one_to_five_entries(self):
        self.assertEqual(self.problems(lambda development, held_out: development[-1].update(items=[an_item()])),
                         ["development day 12: a quiet day lists 0 entries, not 1"])
        self.assertEqual(self.problems(lambda development, held_out: development[1].update(items=[])),
                         ["development day 2: a day that is not quiet lists 1 to 5 entries, not 0"])

    def test_every_entry_says_what_why_and_where(self):
        self.assertEqual(self.problems(lambda development, held_out: held_out[0]["items"][1].update(reason="")),
                         ["held_out day 1, entry 2: reason is missing"])
        self.assertEqual(
            self.problems(lambda development, held_out: held_out[0]["items"][1]["evidence"].pop("url")),
            ["held_out day 1, entry 2: url is missing"])

    def test_evidence_says_what_its_check_needs(self):
        def no_quote(development, held_out):
            held_out[0]["items"][1]["evidence"].pop("quote")

        def not_held(development, held_out):
            held_out[0]["items"][1]["evidence"]["held"] = False

        self.assertEqual(self.problems(no_quote), ["held_out day 1, entry 2: quote is missing"])
        self.assertEqual(self.problems(not_held), ["held_out day 1, entry 2: checked_on is missing"])

    def test_a_mistyped_kind_or_topic_and_a_repeated_id_are_problems(self):
        def mistyped(development, held_out):
            held_out[0]["kinds"].append("suply_shock")
            held_out[0]["items"][1]["topic"] = "oill"
            held_out[0]["items"][1]["id"] = held_out[0]["items"][0]["id"]

        problems = self.problems(mistyped)
        for problem in ("held_out day 1 has an unknown kind", "held_out day 1, entry 2: unknown topic",
                        "held_out day 1: two entries share an id"):
            self.assertIn(problem, problems)


class CommandTests(unittest.TestCase):
    """The free check someone runs before recording a version, on a split whose one document is in the archive."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "archive.sqlite3"
        self.parts = dict(zip(("development", "held_out"), a_split()))
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
            for day in (day for days in self.parts.values() for day in days):
                document_id = f"eia_news:{day['cutoff']}"
                store_article(db, {
                    "source": "eia_news", "url": f"https://eia.gov/{day['cutoff']}", "title": "Gas",
                    "published_on": day["cutoff"], "paragraphs": [QUOTE],
                    "metadata": {"document_id": document_id, "document_type": "article", "published_at": None,
                                 "published_at_source": None, "updated_at": None}},
                    b"<html>", retrieved_at="2026-11-19T03:30:00+00:00")
                for item in day["items"]:
                    item["evidence"] |= {"document_id": document_id, "published_on": day["cutoff"]}
                for correction in day.get("source_corrections", []):
                    correction |= {"corrected_on": "2026-06-01", "document_id": document_id, "quote": QUOTE}
            db.commit()
        self.before = self.archive.read_bytes()
        self.write()

    def write(self):
        for part, days in self.parts.items():
            (self.folder / f"{part}.json").write_text(json.dumps(a_file(part, *days)))

    def run_command(self, *arguments):
        with redirect_stdout(io.StringIO()) as printed:
            code = main([*arguments, "--archive", str(self.archive)], folder=self.folder)
        return code, printed.getvalue()

    def test_lists_that_hold_are_recorded_and_the_archive_is_only_read(self):
        self.assertEqual(self.run_command("--record", "First lists")[0], 0)
        self.assertEqual(current_version(self.folder)["note"], "First lists")
        self.assertEqual(self.archive.read_bytes(), self.before)

    def test_lists_that_do_not_hold_are_not_recorded(self):
        self.parts["development"][0]["items"][0]["evidence"]["availability"] = "confirmed"
        self.write()
        code, printed = self.run_command("--record", "First lists")
        self.assertEqual(code, 1)
        self.assertIn("development day 1, entry 1: the availability is estimated, not confirmed", printed)
        self.assertFalse((self.folder / "versions.json").exists())

    def test_a_list_changed_since_its_version_is_reported(self):
        self.run_command("--record", "First lists")
        self.parts["held_out"][0]["why"] = "Another reason."
        self.write()
        code, printed = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("held_out.json differs from version 1", printed)

    def test_the_everyday_check_reads_the_development_days_only(self):
        self.run_command("--record", "First lists")
        (self.folder / "held_out.json").unlink()
        self.assertEqual(self.run_command()[0], 1)  # gone is a change, noticed without reading a list
        self.parts["held_out"] = ["not a list of days"]
        self.write()
        self.assertIn("held_out.json differs from version 1", self.run_command()[1])

    def test_nothing_of_a_held_out_list_is_printed(self):
        self.parts["held_out"][0]["items"][0] ["what"] = "SECRET"
        self.parts["held_out"][0]["items"][1]["evidence"]["quote"] = "SECRET"
        self.parts["held_out"][1]["items"][0]["evidence"]["published_on"] = "2026-01-31"
        self.write()
        printed = self.run_command("--record", "First lists")[1]
        self.assertIn("held_out day 1, entry 2", printed)
        self.assertNotIn("SECRET", printed)
        self.assertNotIn("2026-", printed)

    def test_a_list_with_a_field_missing_is_reported_rather_than_read_against_the_archive(self):
        self.parts["development"][0]["items"][0]["evidence"].pop("published_on")
        self.write()
        code, printed = self.run_command("--record", "First lists")
        self.assertEqual((code, printed), (1, "development day 1, entry 1: published_on is missing\n"))


class CommittedListsTests(unittest.TestCase):
    def test_the_committed_lists_are_the_recorded_version(self):
        self.assertEqual(changed_files(), [])


if __name__ == "__main__":
    unittest.main()
