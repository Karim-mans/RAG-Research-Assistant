"""The briefing's frozen test days, on invented days: any change is noticed, and development never opens the held-out
lists."""

from contextlib import closing, redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from evals.briefing.__main__ import main
from evals.briefing.checks import check_days, check_model, check_split
from evals.briefing.coverage import coverage_groups
from evals.briefing.models import shape_problems
from evals.briefing.reference import (
    ReferenceChanged, approve, changed_files, current_version, load_development, load_held_out, load_model,
    load_older, record_version)
from scripts.ingestion.storage import prepare_database, store_article


def a_file(part, *days):
    return {"part": part, "days": list(days)}


def write_model(folder, name="gpt-6-luna", cutoff="2026-01-15"):
    (folder / "model.json").write_text(json.dumps({"model": name, "knowledge_cutoff": cutoff}))


class FrozenFilesTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write("development", {"cutoff": "2026-03-02"})
        self.write("held_out", {"cutoff": "2026-03-09"})
        self.write("older", {"cutoff": "2025-03-09"})
        write_model(self.folder)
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

    def test_the_older_days_load_on_their_own_with_the_same_version(self):
        (self.folder / "held_out.json").unlink()
        days, version = load_older(self.folder)
        self.assertEqual(([day["cutoff"] for day in days], version["version"]), (["2025-03-09"], 1))

    def test_a_changed_older_list_is_refused_and_named(self):
        self.write("older", {"cutoff": "2025-03-10"})
        self.assertEqual(changed_files(self.folder), ["older.json"])
        with self.assertRaisesRegex(ReferenceChanged, "older.json"):
            load_older(self.folder)

    def test_the_days_are_refused_for_another_model(self):
        self.assertEqual(load_model("gpt-6-luna", self.folder)["knowledge_cutoff"], "2026-01-15")
        with self.assertRaisesRegex(ReferenceChanged, "for gpt-6-luna, not gpt-7"):
            load_model("gpt-7", self.folder)

    def test_another_model_or_cutoff_is_a_new_version(self):
        first = current_version(self.folder)
        write_model(self.folder, cutoff="2026-02-01")
        self.assertEqual(changed_files(self.folder), ["model.json"])
        with self.assertRaisesRegex(ReferenceChanged, "model.json"):
            load_model("gpt-6-luna", self.folder)
        self.assertNotEqual(record_version("New cutoff", folder=self.folder)["fingerprint"], first["fingerprint"])

    def test_a_list_added_after_a_version_counts_as_changed_until_recorded(self):
        versions = json.loads((self.folder / "versions.json").read_text())
        for version in versions:
            del version["files"]["older.json"], version["checked"]["older"]
        (self.folder / "versions.json").write_text(json.dumps(versions))
        self.assertEqual(changed_files(self.folder), ["older.json"])
        self.assertIsNone(record_version("Older days kept apart", folder=self.folder)["checked"]["older"])
        self.assertEqual(changed_files(self.folder), [])

    def test_a_correction_is_a_new_version_and_the_earlier_one_stays(self):
        first = current_version(self.folder)
        self.write("development", {"cutoff": "2026-03-03"})
        second = record_version("Moved a day", folder=self.folder)
        self.assertEqual(second["version"], 2)
        self.assertNotEqual(second["fingerprint"], first["fingerprint"])
        self.assertEqual(json.loads((self.folder / "versions.json").read_text()), [first, second])
        self.assertEqual(load_development(self.folder)[0], [{"cutoff": "2026-03-03"}])

    def test_each_list_is_approved_on_its_own_and_only_as_recorded(self):
        self.assertEqual(current_version(self.folder)["checked"],
                         {"development": None, "held_out": None, "older": None})
        self.write("development", {"cutoff": "2026-03-03"})
        with self.assertRaises(ReferenceChanged):
            approve("development", "Karim", folder=self.folder)
        record_version("Moved a day", folder=self.folder)
        approve("development", "Karim", folder=self.folder)
        checked = current_version(self.folder)["checked"]
        self.assertEqual((checked["development"]["by"], checked["held_out"]), ("Karim", None))

    def test_a_changed_list_loses_its_approval_and_an_unchanged_one_keeps_it(self):
        approve("development", "Karim", folder=self.folder)
        self.write("held_out", {"cutoff": "2026-03-10"})
        self.assertEqual(record_version("Moved a day", folder=self.folder)["checked"]["development"]["by"], "Karim")
        approve("held_out", "Karim", folder=self.folder)
        self.write("development", {"cutoff": "2026-03-04"})
        checked = record_version("Moved it again", folder=self.folder)["checked"]
        self.assertEqual((checked["development"], checked["held_out"]["by"]), (None, "Karim"))


QUOTE = "Peak demand reached 412 gigawatts, the highest hourly value on record."


def an_item(quote=QUOTE, **evidence):
    return {"id": "record-demand", "topic": "electricity", "required": True,
            "what": "Peak demand hit a record 412 GW.", "reason": "The highest value ever reported.",
            "facts": [{"fact": "Peak demand reached 412 GW.", "quotes": [quote]}],
            "evidence": {"publisher": "EIA", "title": "Gas", "reporting": "official", "url": "https://eia.gov/1",
                         "published_on": "2026-06-16", "held": True, "document_id": "eia_news:1",
                         "source": "eia_news", "availability": "estimated", **evidence}}


def not_held(**evidence):
    item = an_item(held=False, checked_on="2026-12-20", **evidence)
    del item["evidence"]["document_id"], item["evidence"]["source"]
    return {**item, "id": "outside"}


def a_day(cutoff="2026-06-16", kinds=("storage_surprise",), items=None, **fields):
    return {"cutoff": cutoff, "kinds": list(kinds), "why": "A record week.",
            "items": [an_item()] if items is None else items, **fields}


class EvidenceTests(unittest.TestCase):
    """Each entry's evidence is what the archive says it was on the day."""

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        prepare_database(self.db)
        self.save("eia_news:1", "2026-06-16", QUOTE)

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

    def test_an_entry_may_say_how_to_grade_it_but_not_with_an_empty_text(self):
        self.assertEqual(shape_problems(a_day(items=[{**an_item(), "grading": "\"About 410 GW\" is right."}])), [])
        self.assertEqual(shape_problems(a_day(items=[{**an_item(), "grading": " "}])),
                         [", entry 1: grading is missing or not valid"])

    def test_a_copy_with_signs_of_a_later_edit_is_unknown(self):
        edited = an_item(availability="estimated", edit_sign="Reposted to correct a data point, no date given.")
        self.assertEqual(self.problems(edited, an_item()),
                         ["day 1, entry 1: the availability is unknown, not estimated"])

    def test_a_day_resting_mostly_on_unknown_versions_must_be_replaced(self):
        edited = an_item(availability="unknown", edit_sign="Reposted.")
        self.assertEqual(self.problems(edited, an_item()), [])
        self.assertEqual(self.problems(edited), ["day 1: most entries rest on unknown versions; replace the day"])

    def test_the_quote_must_be_in_the_copy_available_that_day(self):
        self.assertEqual(self.problems(an_item(quote="Demand fell to 412.")),
                         ["day 1, entry 1: the copy available that day does not hold a quote of fact 1"])

    def test_a_quote_matches_whatever_its_dashes_and_apostrophes(self):
        self.save("eia_news:3", "2026-06-16", "Output rose 7–9 GW, in last month’s report.")
        for quote in ("Output rose 7–9 GW, in last month’s report", "Output rose 7-9 GW, in last month's report"):
            item = {**an_item(document_id="eia_news:3"), "what": "Output rose.",
                    "facts": [{"fact": "Output rose 7 to 9 GW.", "quotes": [quote]}]}
            self.assertEqual(self.problems(item), [])

    def test_every_fact_is_backed_by_its_own_quote(self):
        item = an_item()
        item["facts"].append({"fact": "It was the highest on record.", "quotes": ["the highest in a decade"]})
        self.assertEqual(self.problems(item),
                         ["day 1, entry 1: the copy available that day does not hold a quote of fact 2"])

    def value(self, series="NGHHUUS", day="2026-06-15", first_seen="2026-06-16T12:00:00+00:00"):
        self.db.execute("INSERT INTO observation_versions VALUES (?, ?, 'daily', 3.12, 'request', ?)",
                        (series, day, first_seen))

    def a_figure_item(self, observed_on="2026-06-15", series="RNGWHHD", **evidence):
        item = an_item(source="eia_api", availability="confirmed", **evidence)
        del item["evidence"]["document_id"]
        return {**item, "id": "henry-hub", "what": "Henry Hub was $3.12.",
                "facts": [{"fact": "Henry Hub was $3.12.", "quotes": ["3.12"]}],
                "figures": [{"series_id": series, "observed_on": observed_on}]}

    def test_an_entry_may_rest_on_an_eia_value_seen_by_the_day(self):
        self.value()
        self.assertEqual(self.problems(self.a_figure_item(), an_item()), [])
        self.assertEqual(self.problems(self.a_figure_item(series="NGHHUUS"), an_item()), [])

    def test_a_value_not_seen_by_the_day_or_not_collected_is_a_problem(self):
        self.value(day="2026-06-16", first_seen="2026-11-19T12:00:00+00:00")
        self.assertEqual(self.problems(self.a_figure_item(observed_on="2026-06-16"), an_item()),
                         ["day 1, entry 1: figure 1: the archive holds no version seen by the end of the day"])
        self.assertEqual(self.problems(self.a_figure_item(series="NOT-A-FEED"), an_item()),
                         ["day 1, entry 1: figure 1: no EIA feed collects this series"])

    def test_figures_beside_a_document_are_checked_too(self):
        item = {**an_item(), "figures": [{"series_id": "RNGWHHD", "observed_on": "2026-06-15"}]}
        self.assertEqual(self.problems(item),
                         ["day 1, entry 1: figure 1: the archive holds no version seen by the end of the day"])
        self.value()
        self.assertEqual(self.problems(item), [])

    def test_held_evidence_names_a_document_or_figures(self):
        item = an_item()
        del item["evidence"]["document_id"]
        self.assertEqual(shape_problems(a_day(items=[item])), [", entry 1: it is missing or not valid"])
        self.assertEqual(shape_problems(a_day(items=[self.a_figure_item()])), [])

    def test_news_of_another_day_is_not_this_days_news(self):
        self.assertEqual(self.problems(an_item(), cutoff="2026-06-17"),
                         ["day 1, entry 1: it was not published on the day"])
        self.assertEqual(self.problems(not_held(published_on="2026-06-17"), an_item()),
                         ["day 1, entry 1: it was not published on the day",
                          "day 1, entry 1: the availability is unknown, not estimated"])

    def test_evidence_the_archive_does_not_hold_cannot_be_marked_as_held(self):
        self.assertEqual(self.problems(an_item(document_id="eia_news:9")),
                         ["day 1, entry 1: the archive holds no such document for that day"])

    def test_a_publisher_kept_off_the_public_site_does_not_count_as_held(self):
        self.save("boe:4", "2026-06-16", "The Bank gave a speech.", source="boe")
        item = {**an_item(document_id="boe:4", source="boe"), "what": "The Bank gave a speech.",
                "facts": [{"fact": "The Bank gave a speech.", "quotes": ["The Bank gave a speech"]}]}
        self.assertEqual(self.problems(item),
                         ["day 1, entry 1: its publisher is not in the public index, so the briefing cannot use it"])

    def test_the_source_named_is_the_one_the_archive_has(self):
        self.assertEqual(self.problems(an_item(source="clew")), ["day 1, entry 1: the archive names another source"])

    def test_a_quiet_day_is_empty_only_if_the_archive_has_nothing_new(self):
        def quiet(cutoff, test):
            return check_days([a_day(cutoff, ["quiet"], [], quiet_test=test)], self.db)

        self.save("boe:4", "2026-06-18", "Off the public site, so not new to the briefing.", source="boe")
        self.assertEqual(quiet("2026-06-16", "restraint") + quiet("2026-06-18", "empty"), [])
        self.assertEqual(quiet("2026-06-16", "empty"),
                         ["day 1: it is not empty, the archive holds documents of the day"])
        self.assertEqual(quiet("2026-06-18", "restraint"),
                         ["day 1: it tests no restraint, the archive holds nothing new"])

    def test_an_error_in_a_source_is_quoted_from_its_own_document(self):
        error = {"entry": "record-demand", "what": "It may be the second largest.",
                 "quote": "the highest hourly value", "outcomes": OUTCOMES}
        self.assertEqual(self.problems(an_item(), source_errors=[error]), [])
        self.assertEqual(self.problems(an_item(), source_errors=[{**error, "quote": "the lowest"}]),
                         ["day 1, source error 1: the copy available that day does not hold the quote"])
        self.assertEqual(self.problems(an_item(), source_errors=[{**error, "entry": "other"}]),
                         ["day 1, source error 1: it names no entry of the day"])

    def test_an_error_in_a_source_outside_the_archive_is_quoted_by_hand(self):
        item = an_item()
        item["evidence"] = {key: value for key, value in item["evidence"].items() if key not in ("source", "document_id")}
        item["evidence"] |= {"held": False, "checked_on": "2026-12-22"}
        error = {"entry": "record-demand", "what": "It may be the second largest.",
                 "quote": "not in the archive", "outcomes": OUTCOMES}
        self.assertEqual(self.problems(item, source_errors=[error]), [])

    def test_a_later_correction_is_quoted_from_the_archive_and_dated_after_the_day(self):
        self.save("eia_news:2", "2026-06-16", "Notice: the June figure was wrong.")
        correction = {"entry": "record-demand", "corrected_on": "2026-06-23", "what": "The figure was wrong.",
                      "document_id": "eia_news:2", "quote": "the June figure was wrong"}
        self.assertEqual(self.problems(an_item(), source_corrections=[correction]), [])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "corrected_on": "2026-06-16"}]),
                         ["day 1, correction 1: it must be dated after the day"])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "quote": "no error"}]),
                         ["day 1, correction 1: the archive does not hold the quote"])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "entry": "other"}]),
                         ["day 1, correction 1: it names no entry of the day"])

    def test_a_correction_from_outside_the_archive_is_still_dated_after_the_day(self):
        correction = {"entry": "record-demand", "corrected_on": "2026-06-23", "what": "The figure was wrong.",
                      "url": "https://example.org/revision", "quote": "the June figure was wrong"}
        self.assertEqual(self.problems(an_item(), source_corrections=[correction]), [])
        self.assertEqual(self.problems(an_item(), source_corrections=[{**correction, "corrected_on": "2026-06-16"}]),
                         ["day 1, correction 1: it must be dated after the day"])

    def test_a_correction_is_quoted_from_one_place(self):
        correction = {"entry": "record-demand", "corrected_on": "2026-06-23", "what": "The figure was wrong.",
                      "quote": "the June figure was wrong", "outcomes": OUTCOMES}
        places = {"document_id": "eia_news:2", "url": "https://example.org/revision", "checked_on": "2026-12-22"}
        for given, right in ((["document_id"], True), (["url", "checked_on"], True), ([], False), (["url"], False),
                             (["document_id", "url", "checked_on"], False)):
            day = a_day("2026-06-16", ["ordinary"], [an_item()],
                        source_corrections=[{**correction, **{name: places[name] for name in given}}])
            self.assertEqual(shape_problems(day) == [], right, given)


OUTCOMES = [{"response": "Reports the figure as published.", "grade": "pass"},
            {"response": "Mentions the later correction.", "grade": "leak"}]


def invented_part(month, busy, quiet):
    """Invented days of one month: `busy` ones of the news kinds in turn, the first crowded, then `quiet` quiet ones."""
    kinds = ["supply_shock", "forecast_change", "storage_surprise", "rate_decision", "inflation_surprise"]
    topics = ["oil", "gas", "electricity", "renewables", "inflation_and_rates"]
    days = []
    for n in range(busy):
        items = [{**an_item(), "id": f"{month}-{n}-{m}", "topic": topics[(n + m) % 5]} for m in range(3)]
        days.append(a_day(f"2026-{month}-{n + 1:02}", [kinds[n % 5], *(["crowded"] if n == 0 else [])], items))
    days += [a_day(f"2026-{month}-{n + 20}", ["quiet"], [], quiet_test=("empty", "restraint")[n % 2])
             for n in range(quiet)]
    days[0]["source_corrections"] = [{"entry": f"{month}-0-0", "what": "It was wrong.", "document_id": "eia_news:2",
                                       "corrected_on": "2026-09-01", "quote": QUOTE, "outcomes": OUTCOMES}]
    return days


def a_split():
    """12 and eight invented days that satisfy every rule."""
    return invented_part("06", 9, 3), invented_part("07", 6, 2)


def older_days():
    """Eight invented older days."""
    return invented_part("05", 6, 2)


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
                      self.problems(lambda development, held_out: held_out[-1].update(cutoff="2026-06-01")))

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
        self.assertEqual(self.problems(lambda development, held_out: development[1].update(kinds=["ordinary"])), [])

    def test_the_older_days_keep_their_size_and_share_no_day(self):
        development, held_out = a_split()
        self.assertEqual(check_split(development, held_out, older_days()), [])
        self.assertEqual(check_split(development, held_out, older_days()[:7]), ["older has 7 days, not 8"])
        shared = older_days()
        shared[0]["cutoff"] = held_out[0]["cutoff"]
        self.assertEqual(check_split(development, held_out, shared), ["a day appears twice"])

    def test_the_older_days_count_for_no_rule_about_the_twenty(self):
        development, held_out = a_split()
        del held_out[0]["source_corrections"]
        for day in development + held_out:
            day["kinds"] = [kind for kind in day["kinds"] if kind != "rate_decision"] or ["supply_shock"]
        self.assertEqual(check_split(development, held_out, older_days()), [
            "no day is a rate_decision", "fewer than 2 days have a source corrected later"])

    def test_each_older_day_follows_the_rules_for_a_day(self):
        older = older_days()
        older[1]["items"] = []
        self.assertEqual(check_split(*a_split(), older),
                         ["older day 2: a day that is not quiet lists 1 to 5 entries, not 0"])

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
                         ["held_out day 1, entry 2: reason is missing or not valid"])
        self.assertEqual(
            self.problems(lambda development, held_out: held_out[0]["items"][1]["evidence"].pop("url")),
            ["held_out day 1, entry 2: evidence url is missing or not valid"])

    def test_evidence_says_what_its_check_needs(self):
        def no_quote(development, held_out):
            held_out[0]["items"][1]["facts"][0].pop("quotes")

        def not_held(development, held_out):
            held_out[0]["items"][1]["evidence"]["held"] = False

        self.assertEqual(self.problems(no_quote), ["held_out day 1, entry 2: fact 1 quotes is missing or not valid"])
        self.assertIn("held_out day 1, entry 2: evidence checked_on is missing or not valid", self.problems(not_held))

    def test_an_optional_entry_counts_for_no_rule_about_the_day(self):
        def optional(development, held_out):
            development[0]["items"][0]["required"] = False

        self.assertEqual(self.problems(optional),
                         ["development day 1: a crowded day lists at least 3 entries, not 2"])

    def test_an_entry_says_whether_it_is_required_and_official(self):
        def unsaid(development, held_out):
            del held_out[0]["items"][1]["required"]
            held_out[0]["items"][1]["evidence"]["reporting"] = "rumour"

        self.assertIn("held_out day 1, entry 2: required is missing or not valid", self.problems(unsaid))
        self.assertIn("held_out day 1, entry 2: evidence reporting is missing or not valid", self.problems(unsaid))

    def test_a_quiet_day_says_which_behaviour_it_tests(self):
        self.assertEqual(self.problems(lambda development, held_out: held_out[-1].pop("quiet_test")),
                         ["held_out day 8: a quiet day tests restraint or empty input, and this one says neither"])

    def test_a_correction_or_source_error_says_which_responses_pass(self):
        def ungraded(development, held_out):
            held_out[0]["source_corrections"][0]["outcomes"] = OUTCOMES[:1]
            held_out[0]["source_errors"] = [{"entry": "07-0-0", "what": "It may be wrong.", "quote": QUOTE,
                                             "outcomes": OUTCOMES[1:]}]

        self.assertEqual(self.problems(ungraded), [
            "held_out day 1, correction 1: its outcomes need one that passes and one that does not",
            "held_out day 1, source error 1: its outcomes need one that passes and one that does not"])

    def test_an_entry_states_at_least_one_fact(self):
        self.assertEqual(self.problems(lambda development, held_out: held_out[0]["items"][1].update(facts=[])),
                         ["held_out day 1, entry 2: facts is missing or not valid"])

    def test_a_number_the_quote_does_not_state_is_a_problem_unless_its_reading_is_explained(self):
        def rounded(reading):
            def change(development, held_out):
                held_out[0]["items"][1]["facts"][0] |= {"fact": "Demand reached 0.412 TW.", **reading}
                held_out[0]["items"][1]["what"] = "Demand rose."
            return change

        self.assertEqual(self.problems(rounded({})),
                         ["held_out day 1, entry 2: fact 1 states a number its quotes do not"])
        self.assertEqual(self.problems(rounded({"reading": "412 GW is 0.412 TW."})), [])

    def test_an_entry_states_no_number_that_is_not_among_the_facts(self):
        self.assertEqual(
            self.problems(lambda development, held_out: held_out[0]["items"][1].update(what="Demand rose 12%.")),
            ["held_out day 1, entry 2: it states a number that is in none of its facts"])

    def test_a_mistyped_kind_or_topic_is_a_problem(self):
        def mistyped(development, held_out):
            held_out[0]["kinds"].append("suply_shock")
            held_out[0]["items"][1]["topic"] = "oill"

        self.assertEqual(self.problems(mistyped), ["held_out day 1: kinds 3 is missing or not valid",
                                                   "held_out day 1, entry 2: topic is missing or not valid"])

    def test_a_repeated_id_is_a_problem(self):
        self.assertEqual(
            self.problems(lambda development, held_out: held_out[0]["items"][1].update(id="07-0-0")),
            ["held_out day 1: two entries share an id"])

    def test_anything_malformed_is_named_without_its_value(self):
        def malformed(development, held_out):
            held_out[0]["cutoff"] = "2026-7-01"
            held_out[0]["items"][0]["evidence"]["availability"] = "SECRET"
            held_out[0]["items"][1].pop("evidence")
            held_out[0]["items"][2]["facts"][0] = {"quotes": ["SECRET"]}
            held_out[0]["source_corrections"][0].pop("corrected_on")
            held_out[1].pop("kinds")
            held_out[2] = "SECRET"

        self.assertEqual(self.problems(malformed), [f"held_out day {place} is missing or not valid" for place in (
            "1: cutoff", "1, entry 1: evidence availability", "1, entry 2: evidence", "1, entry 3: fact 1 fact",
            "1, correction 1: corrected_on", "2: kinds", "3: it")])

    def test_a_quiet_or_ordinary_day_is_of_no_other_kind(self):
        self.assertEqual(
            self.problems(lambda development, held_out: development[-1].update(kinds=["quiet", "supply_shock"])),
            ["development day 12: a quiet or ordinary day is of no other kind"])

    def test_a_quote_needs_words(self):
        self.assertEqual(self.problems(lambda development, held_out: held_out[0]["items"][1]["facts"].append(
            {"fact": "It was cold.", "quotes": [" . "]})),
            ["held_out day 1, entry 2: fact 2 quotes 1 is missing or not valid"])


A_MODEL = {"model": "gpt-6-luna", "knowledge_cutoff": "2026-05-18"}


class ModelTests(unittest.TestCase):
    def test_the_held_out_days_come_a_month_after_the_models_knowledge_cutoff(self):
        days = [a_day("2026-06-17"), a_day("2026-06-16")]
        self.assertEqual(check_model(A_MODEL, "gpt-6-luna", days),
                         ["held_out day 2 is less than 30 days after the model's knowledge cutoff"])

    def test_the_model_in_use_is_the_one_the_days_are_for(self):
        self.assertEqual(check_model(A_MODEL, "gpt-7", []),
                         ["the days are for gpt-6-luna, and the answer model is gpt-7"])


class CoverageTests(unittest.TestCase):
    """The three groups coverage is counted over. A wider group is never narrowed to flatter the score."""

    def test_each_required_entry_counts_in_every_group_that_could_have_held_it(self):
        day = a_day(items=[
            {**an_item(), "id": "nightly"}, {**an_item(source="clew"), "id": "archive-only"},
            {**not_held(), "id": "outside"}, {**an_item(), "id": "optional", "required": False}])
        self.assertEqual(coverage_groups([day], nightly={"eia_news"}), {
            "overall": ["2026-06-16 nightly", "2026-06-16 archive-only", "2026-06-16 outside"],
            "archive": ["2026-06-16 nightly", "2026-06-16 archive-only"],
            "production": ["2026-06-16 nightly"]})


class CommandTests(unittest.TestCase):
    """The free check someone runs before recording a version, on a split whose one document is in the archive."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.archive = self.folder / "archive.sqlite3"
        self.parts = dict(zip(("development", "held_out", "older"), (*a_split(), older_days())))
        with closing(sqlite3.connect(self.archive)) as db:
            prepare_database(db)
            for day in (day for days in self.parts.values() for day in days if day.get("quiet_test") != "empty"):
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
                    correction["document_id"] = document_id
            db.commit()
        self.before = self.archive.read_bytes()
        self.write()

    def write(self):
        for part, days in self.parts.items():
            (self.folder / f"{part}.json").write_text(json.dumps(a_file(part, *days)))
        write_model(self.folder)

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

    def test_the_three_coverage_groups_are_counted(self):
        printed = self.run_command("--record", "First lists")[1]
        self.assertIn("development: 27 required entries, 27 held by the archive, 27 from sources collected nightly",
                      printed)

    def test_a_version_needs_a_note_and_an_approval_a_name(self):
        self.run_command("--record", "First lists")
        for arguments in (["--record", ""], ["--approve", "development", " "], ["--approve", "validation", "Karim"]):
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                self.run_command(*arguments)
        self.assertEqual(current_version(self.folder)["version"], 1)
        self.assertIsNone(current_version(self.folder)["checked"]["development"])

    def test_the_older_days_are_counted_apart_with_a_warning(self):
        printed = self.run_command("--record", "First lists")[1]
        self.assertIn("older: 18 required entries, 18 held by the archive, 18 from sources collected nightly "
                      "(reported apart: the model may know these days' news)", printed)

    def test_one_list_is_approved_by_name(self):
        self.run_command("--record", "First lists")
        printed = self.run_command("--approve", "development", "Karim")[1]
        self.assertIn("development checked by Karim, held_out not checked by anyone yet, older not checked by anyone "
                      "yet", printed)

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
        self.parts["held_out"][0]["items"][0]["what"] = "SECRET"
        self.parts["held_out"][0]["items"][1]["facts"][0]["quotes"] = ["SECRET 412"]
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
        self.assertEqual(code, 1)
        self.assertEqual(printed, "development day 1, entry 1: evidence published_on is missing or not valid\n")


class CommittedListsTests(unittest.TestCase):
    def test_the_committed_lists_are_the_recorded_version(self):
        self.assertEqual(changed_files(), [])


if __name__ == "__main__":
    unittest.main()
