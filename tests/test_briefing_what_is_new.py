"""What is new tonight (scripts/briefing): the list a briefing could be about, with the figures it may state, and the
publishing setting that keeps briefings private.

The nights are real daily runs with fake collectors (tests/test_daily_run.py), at 03:30 UTC in December 2026. The list
is read from the record the night saves in the briefing store."""

from contextlib import closing
from datetime import UTC, date, datetime
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.briefing import publishing
from scripts.briefing.what_is_new import outlook_changes
from scripts.rag_assistant.research_agent.utils.figures import ObservedFigure, as_figures, evidence
from scripts.sources.permissions import Permissions, series_terms
from scripts.daily import run as daily
from scripts.sources.permissions import switch
from tests import test_daily_run, test_forecast_cards, test_section_status
from tests import test_news
from tests.test_news import dated


def article(day, slug, text):
    """An EIA article with a document ID of its own (the fake's address alone gives every article the same one)."""
    doc = test_daily_run.article(day, slug, text)
    doc["metadata"]["document_id"] = f"eia_news:{slug}"
    return doc


class Nights(unittest.TestCase):
    """Borrows the daily run harness without inheriting its tests."""
    setUp = test_daily_run.DailyRunTest.setUp
    steps = test_daily_run.DailyRunTest.steps
    run_daily = test_daily_run.DailyRunTest.run_daily
    no_waiting = test_daily_run.DailyRunTest.no_waiting
    night = test_section_status.SectionStatusTest.night
    archived = test_news.NewsTest.archived

    def saved(self, record):
        """The briefing store's record of one night."""
        return json.loads((self.paths.archive.parent / "briefings" / "nights" / f"{record['version']}.json").read_text())

    def listed(self, record):
        return [(entry["title"], entry["class"]) for entry in self.saved(record)["documents"]]

    def left_out(self, record):
        return {entry["title"]: entry["rule"] for entry in self.saved(record)["left_out"] if entry["kind"] == "document"}

    def observed(self, series_id, day, value, hour, version_day, frequency="daily"):
        """A value of EIA's data API saved between nights, as the collector saves it (latest and every version)."""
        request = f"route/data/?facets[series][]={series_id}&start={day}"
        seen = datetime(2026, 12, version_day, hour, tzinfo=UTC).isoformat()
        with closing(sqlite3.connect(self.paths.archive)) as db, db:
            db.execute("INSERT INTO latest_observations VALUES (?, ?, ?, ?, ?) ON CONFLICT(series_id, frequency, "
                       "observed_on) DO UPDATE SET value = excluded.value, request = excluded.request",
                       (series_id, day, frequency, value, request))
            db.execute("INSERT INTO observation_versions VALUES (?, ?, ?, ?, ?, ?)",
                       (series_id, day, frequency, value, request, seen))

    def figures(self, record):
        return {entry["id"]: entry for entry in self.saved(record)["figures"]}


class WhatIsNewTest(Nights):
    def test_a_new_and_a_revised_document_are_listed_and_one_collected_late_is_left_out_with_its_rule(self):
        first = article(date(2026, 11, 2), "old", "Storage rose by 10 Bcf.")
        self.archived(first, 12)
        self.night(13)
        self.archived({**first, "paragraphs": ["Storage rose by 12 Bcf."]}, 13)
        self.archived(article(date(2026, 11, 20), "late", "Brent prices fell in November."), 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        record = self.night(14)
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertEqual(sorted(self.listed(record)), [("Article 1", "new"), ("Article old", "revised")])
        self.assertEqual(self.left_out(record), {"Article late": "collected_late"})
        saved = self.saved(record)
        entry = next(e for e in saved["documents"] if e["title"] == "Article 1")
        self.assertEqual(entry["id"], f"snapshot-{entry['snapshot_id']}")
        self.assertEqual((entry["source_id"], entry["published_on"]), ("eia_news", "2026-12-13"))
        self.assertEqual(saved["state"], "listed")
        self.assertEqual(saved["publishing"], "off")

    def test_an_official_document_is_listed_with_how_the_listed_copy_opens(self):
        old, new = (f"Gas storage in the region rose by {n} Bcf in the week to the first of May." for n in (10, 12))
        first = article(date(2026, 11, 2), "old", old)
        self.archived(first, 12)
        self.night(13)
        self.archived({**first, "paragraphs": ["Energy office", new]}, 13)
        self.archived(article(date(2026, 12, 13), "bare", "A table follows."), 13)
        listed = {entry["title"]: entry for entry in self.saved(self.night(14))["documents"]}
        self.assertEqual(listed["Article old"]["opening"], new)
        self.assertNotIn("opening", listed["Article bare"])  # no prose

    def test_what_a_briefing_listed_is_not_listed_again_and_what_came_in_between_is(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.night(14)
        self.collectors.articles = []
        self.archived(article(date(2026, 12, 14), "2", "Brent prices fell."), 14, hour=15)
        record = self.night(15)
        self.assertEqual(self.listed(record), [("Article 2", "new")])
        self.assertEqual(self.listed(self.night(16)), [])

    def test_a_night_whose_index_was_not_served_does_not_count_as_briefed(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        with patch.object(daily.bundle, "activate", side_effect=OSError("disk full")):
            failed = self.night(14)
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(self.listed(failed), [("Article 1", "new")])
        self.assertEqual(self.listed(self.night(15)), [("Article 1", "new")])

    def test_a_briefing_whose_news_list_failed_still_counts_so_its_stories_are_not_listed_again(self):
        # The briefing keeps its own recovery: the news list's (news.FAILED) only concerns that list.
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        with patch("scripts.daily.news.write_news", side_effect=RuntimeError("news list broke")):
            broken = self.night(14)
        self.assertEqual(broken["status"], "partial", broken["steps"])
        self.assertEqual(self.listed(broken), [("Article 1", "new")])
        self.collectors.articles = []
        self.assertEqual(self.listed(self.night(15)), [])

    def test_a_briefing_that_failed_while_the_news_list_succeeded_leaves_its_stories_to_the_next_night(self):
        def broken(listing):
            raise RuntimeError("picking failed")

        briefed = self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        failed = self.night(14, briefing_next=broken)
        self.assertEqual(failed["status"], "partial", failed["steps"])
        self.collectors.articles = []
        record = self.night(15)
        self.assertEqual(self.listed(record), [("Article 1", "new")])
        # Figures and outlook changes count from the last briefing that did not fail, as the documents do.
        self.assertEqual(self.saved(record)["since"], self.saved(briefed)["cutoff"])

    def test_a_night_the_money_stopped_leaves_its_stories_to_the_next_night(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        capped = self.night(14, briefing_next=lambda listing: {"state": "capped", "problems": ["the cap stopped it"]})
        self.assertEqual(capped["status"], "partial", capped["steps"])
        self.collectors.articles = []
        self.assertEqual(self.listed(self.night(15)), [("Article 1", "new")])

    def test_a_briefing_drafted_with_a_problem_still_counts_so_its_stories_are_not_listed_again(self):
        # A night that drafted its briefing while one question failed ends the step partial, with an error; it made a
        # briefing all the same, so the next night must not list its stories again.
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        drafted = self.night(14)
        path = self.paths.records / f"{drafted['version']}.json"
        record = json.loads(path.read_text())
        step = test_daily_run.step(record, "briefing")
        step["error"] = "Briefing made with problems: a question failed"
        step["detail"]["briefing"] = {"state": "drafted", "problems": ["a question failed"]}
        path.write_text(json.dumps(record))
        self.collectors.articles = []
        self.assertEqual(self.listed(self.night(15)), [])

    def test_a_quiet_night_ends_before_any_model_call_or_search(self):
        self.night(13)

        def forbidden(*args, **kwargs):
            raise AssertionError("a quiet night called a model or searched")

        with patch("scripts.retrieval.search.shown_passages", forbidden), \
                patch("scripts.rag_assistant.research_agent.runner.run_question", forbidden), \
                patch("openai.OpenAI", forbidden):
            record = self.night(14, briefing_next=forbidden)
        self.assertEqual(record["status"], "succeeded", record["steps"])
        self.assertEqual(test_daily_run.step(record, "briefing")["detail"]["state"], "quiet")
        saved = self.saved(record)
        self.assertEqual((saved["state"], saved["documents"], saved["figures"], saved["outlook_changes"]),
                         ("quiet", [], [], []))

    def test_a_night_with_something_new_hands_the_list_on(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        handed = []
        record = self.night(14, briefing_next=handed.append)
        self.assertEqual([entry["title"] for entry in handed[0]["documents"]], ["Article 1"])
        self.assertEqual(test_daily_run.step(record, "briefing")["detail"]["state"], "listed")

    def test_a_failing_briefing_is_reported_and_the_index_still_switches(self):
        self.night(13)

        def broken(listing):
            raise RuntimeError("picking failed")

        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        record = self.night(14, briefing_next=broken)
        self.assertEqual(record["status"], "partial")
        self.assertIn("picking failed", test_daily_run.step(record, "briefing")["error"])
        self.assertEqual(daily.bundle.status(self.paths.bundle_root)["current"], record["version"])

    def test_new_daily_and_weekly_values_become_checked_figures_and_code_works_out_their_moves(self):
        self.night(13)
        for day, value in (("2026-12-10", 4.12), ("2026-12-11", 4.05)):
            self.observed("NGHHUUS", day, value, 2, 13)  # before the night of the 13th: not new on the 14th
        self.observed("NGWGPUS", "2026-12-05", 3500., 2, 13, "weekly")
        self.observed("NGHHUUS", "2026-12-04", 4.30, 2, 13)
        self.observed("NGHHUUS", "2026-12-11", 4.07, 10, 13)  # EIA revised the 11th after the night
        self.observed("NGHHUUS", "2026-12-12", 3.98, 10, 13)
        self.observed("NGWGPUS", "2026-12-12", 3420., 10, 13, "weekly")
        figures = self.figures(self.night(14))
        new = {key: (f["day"], f["value"], f["version"]) for key, f in figures.items()
               if f["type"] == "observed" and f["new"]}
        self.assertEqual(new, {"observed-RNGWHHD-2026-12-11-v2": ("2026-12-11", 4.07, 2),
                               "observed-RNGWHHD-2026-12-12-v1": ("2026-12-12", 3.98, 1),
                               "observed-NW2_EPG0_SWO_R48_BCF-2026-12-12-v1": ("2026-12-12", 3420., 1)})
        price = figures["observed-RNGWHHD-2026-12-12-v1"]
        self.assertEqual((price["source_id"], price["unit"], price["frequency"], price["first_seen"]),
                         ("eia_api", "$/MMBTU", "daily", "2026-12-13T10:00:00+00:00"))
        self.assertEqual(price["request"], "route/data/?facets[series][]=NGHHUUS&start=2026-12-12")
        self.assertEqual(figures["observed-RNGWHHD-2026-12-11-v2"]["replaces"], 4.05)
        # A week's move in storage, and a day's and a week's move in the price, each from two listed values.
        week = figures["change-NW2_EPG0_SWO_R48_BCF-2026-12-05-v1-2026-12-12-v1"]
        self.assertEqual((week["value"], week["unit"]), (-80., "BCF"))
        self.assertEqual(week["inputs"], ["observed-NW2_EPG0_SWO_R48_BCF-2026-12-05-v1",
                                          "observed-NW2_EPG0_SWO_R48_BCF-2026-12-12-v1"])
        self.assertFalse(figures["observed-NW2_EPG0_SWO_R48_BCF-2026-12-05-v1"]["new"])
        # A move is known by the day its newer value was first seen: a date, never a phrase.
        newer = figures["observed-NW2_EPG0_SWO_R48_BCF-2026-12-12-v1"]["first_seen"][:10]
        self.assertEqual(week["known_by"], newer)
        self.assertEqual(figures["change-RNGWHHD-2026-12-11-v2-2026-12-12-v1"]["value"], -0.09)
        self.assertEqual(figures["change-RNGWHHD-2026-12-04-v1-2026-12-12-v1"]["value"], -0.32)
        self.assertEqual(figures["change-RNGWHHD-2026-12-11-v2-2026-12-12-v1"]["inputs"][0], "observed-RNGWHHD-2026-12-11-v2")
        # Handed to a run, a value is stated with its day, unit, version and where it was read.
        stated = evidence([ObservedFigure(**{k: v for k, v in price.items() if k not in ("id", "type", "new", "replaces")})])
        self.assertEqual(stated["figure-1"]["text"],
                         "Daily Henry Hub natural gas spot price (RNGWHHD) for 2026-12-12: 3.98 $/MMBTU, a past daily "
                         "value (version 1, first seen 2026-12-13); EIA open data API, "
                         "route/data/?facets[series][]=NGHHUUS&start=2026-12-12")

    def test_a_value_for_a_day_older_than_the_collector_rereads_is_collected_late(self):
        self.night(13)
        self.observed("BREPUUS", "2026-10-01", 70.1, 10, 13)  # a backfill
        self.observed("BREPUUS", "2026-12-12", 61.2, 10, 13)
        record = self.night(14)
        self.assertEqual([f["id"] for f in self.saved(record)["figures"] if f["type"] == "observed"],
                         ["observed-RBRTE-2026-12-12-v1"])
        late = [(e["id"], e["rule"]) for e in self.saved(record)["left_out"] if e["kind"] == "observed"]
        self.assertEqual(late, [("observed-RBRTE-2026-10-01-v1", "collected_late")])

    def test_a_switched_off_series_is_never_on_the_list_or_among_the_figures(self):
        self.night(13)
        self.observed("NGHHUUS", "2026-12-12", 3.98, 10, 13)
        self.observed("BREPUUS", "2026-12-12", 61.2, 10, 13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.archived(dated("ofgem", "Cap levels", date(2026, 12, 13)), 13, hour=10)
        switch(self.paths.bundle_root, ["RNGWHHD"], off=True)
        record = self.night(14)
        saved = self.saved(record)
        self.assertEqual([f["series_id"] for f in saved["figures"]], ["RBRTE"])
        self.assertNotIn("RNGWHHD", json.dumps(saved["figures"]) + json.dumps(saved["documents"]))
        # EIA's text is withheld while any of its series may not be quoted, so its article is left out too.
        self.assertEqual(self.listed(record), [("Cap levels", "new")])
        self.assertEqual(self.left_out(record), {"Article 1": "switched_off"})
        off = [e for e in saved["left_out"] if e["kind"] == "observed"]
        self.assertEqual([(e["series_id"], e["day"], e["rule"]) for e in off], [("RNGWHHD", "2026-12-12", "switched_off")])

    def test_outside_headlines_and_other_outlets_never_reach_the_list(self):
        self.night(13)
        self.archived(dated("carbon", "Carbon Brief analysis", date(2026, 12, 13)), 13, hour=10)
        self.archived(dated("guardian", "Gas prices soar", date(2026, 12, 13)), 13, hour=10)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        record = self.night(14)
        self.assertEqual(self.listed(record), [("Article 1", "new")])
        self.assertEqual(self.left_out(record), {"Carbon Brief analysis": "not_public", "Gas prices soar": "not_public"})

    def outlet(self, slug, title, day, paragraphs, *links, archived=13, hour=10, labelled=()):
        """A Clean Energy Wire article as its collector saves it."""
        doc = dated("clew", title, day)
        doc |= {"url": f"https://www.cleanenergywire.org/news/{slug}", "paragraphs": paragraphs,
                "links": [{"label": label, "url": link} for label, link in labelled.items()] if labelled else
                [{"label": "source", "url": link} for link in links]}
        doc["metadata"]["document_id"] = f"clew:{slug}"
        self.archived(doc, archived, hour=hour)

    def test_an_outlet_allowed_in_briefings_is_listed_by_kind_and_stays_out_of_the_official_news(self):
        self.night(13)
        self.outlet("german-grid-fees", "German grid fees to fall", date(2026, 12, 13), ["Grid fees will fall by 6%."])
        self.outlet("brief-13-december-26", "In brief | 13 December", date(2026, 12, 13), ["One story.", "Another story."])
        record = self.night(14)
        listed = {entry["title"]: entry for entry in self.saved(record)["documents"]}
        self.assertEqual({title: entry["reporting"] for title, entry in listed.items()},
                         {"German grid fees to fall": "original", "In brief | 13 December": "roundup"})
        self.assertEqual(listed["In brief | 13 December"]["opening"], "One story. Another story.")
        news = json.loads((self.paths.bundle_root / "current" / "forecasts" / "news.json").read_text())
        self.assertNotIn("clew", {item["source_id"] for item in news["new"] + news["recent"]})

    def test_an_outlets_report_of_an_official_release_names_it_or_is_left_out_once_the_release_was_listed(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.collectors.articles[0]["title"] = "Henry Hub prices rose in November"
        release = self.collectors.articles[0]["url"]
        self.outlet("same-night", "US gas price at Henry Hub climbs", date(2026, 12, 13), ["EIA said prices rose."], release)
        saved = self.saved(self.night(14))
        ids = {entry["title"]: entry["id"] for entry in saved["documents"]}
        [report] = [entry for entry in saved["documents"] if entry["source_id"] == "clew"]
        self.assertEqual(report["reports_on"], ids["Henry Hub prices rose in November"])
        self.collectors.articles = []
        self.outlet("night-after", "Why Henry Hub gas prices climbed", date(2026, 12, 14), ["EIA said."], release, archived=14)
        record = self.night(15)
        self.assertEqual(self.listed(record), [])
        self.assertEqual(self.left_out(record), {"Why Henry Hub gas prices climbed": "official_release_listed_before"})


    def test_an_outlets_report_of_a_release_no_briefing_listed_is_kept(self):
        # EIA is switched off on the night its article arrives, so that night leaves the article out.
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        self.collectors.articles[0]["title"] = "Henry Hub prices rose in November"
        release = self.collectors.articles[0]["url"]
        switch(self.paths.bundle_root, ["RNGWHHD"], off=True)
        self.assertEqual(self.left_out(self.night(14)), {"Henry Hub prices rose in November": "switched_off"})
        switch(self.paths.bundle_root, ["RNGWHHD"], off=False)
        self.collectors.articles = []
        self.outlet("night-after", "Why Henry Hub prices climbed", date(2026, 12, 14), ["EIA said prices rose."], release, archived=14)
        self.outlet("brief-14-december-26", "In brief | 14 December", date(2026, 12, 14), ["EIA: Gas dearer", "A rise."],
                    archived=14, labelled={"Gas dearer": release})
        record = self.night(15)
        self.assertEqual(self.left_out(record), {})
        listed = {entry["title"]: entry for entry in self.saved(record)["documents"]}
        self.assertEqual(set(listed), {"Why Henry Hub prices climbed", "In brief | 14 December"})
        self.assertNotIn("reports_on", listed["Why Henry Hub prices climbed"])  # the release is not on tonight's list
        self.assertEqual(listed["In brief | 14 December"]["opening"], "EIA: Gas dearer A rise.")

    def test_a_report_of_a_listed_release_is_left_out_though_a_same_worded_copy_of_the_release_came_since(self):
        self.night(13)
        first = article(date(2026, 12, 13), "1", "Henry Hub prices rose.")
        first["title"] = "Henry Hub prices rose in November"
        self.collectors.articles = [first]
        self.assertEqual(self.listed(self.night(14)), [("Henry Hub prices rose in November", "new")])
        self.collectors.articles = []
        self.archived({**first, "source_labels": ["Gas"]}, 14)  # another copy with the same words
        self.outlet("night-after", "Why Henry Hub prices climbed", date(2026, 12, 14), ["EIA said."], first["url"], archived=14)
        self.assertEqual(self.left_out(self.night(15)), {"Henry Hub prices rose in November": "unchanged",
                                                         "Why Henry Hub prices climbed": "official_release_listed_before"})

    def test_a_roundup_loses_only_the_story_whose_release_an_earlier_night_listed(self):
        self.night(13)
        self.collectors.articles = [article(date(2026, 12, 13), "1", "Henry Hub prices rose.")]
        release = self.collectors.articles[0]["url"]

        links = {"Gas dearer": release, "Firm sold": "https://example.org/2"}

        def roundup(day):
            self.outlet(f"brief-{day}-december-26", f"In brief | {day} December", date(2026, 12, day),
                        ["EIA: Gas dearer", "A rise.", "Reuters: Firm sold", "A sale."], archived=day, labelled=links)
        roundup(13)
        saved = self.saved(self.night(14))
        ids = {entry["title"]: entry["id"] for entry in saved["documents"]}
        [first] = [entry for entry in saved["documents"] if entry["source_id"] == "clew"]
        self.assertEqual(first["tells"], [{"release": ids["Article 1"], "text": "EIA: Gas dearer A rise."}])
        self.collectors.articles = []
        roundup(14)
        [second] = self.saved(self.night(15))["documents"]
        self.assertEqual((second["opening"], second["told_before"]), ("Reuters: Firm sold A sale.", ["EIA: Gas dearer A rise."]))


class OutlookChangesTest(unittest.TestCase):
    """A new outlook's Latest changes cards, built from two tiny STEO editions as the forecasts step builds them."""
    setUp = test_forecast_cards.CardTests.setUp
    save = test_forecast_cards.CardTests.save
    written = test_forecast_cards.CardTests.written
    add = test_forecast_cards.CardTests.add
    build = test_forecast_cards.CardTests.build

    def changes(self, previous, *off):
        self.add("2026-01", "2026-01-10", NGWGPUS=[100.] * 36)
        self.add("2026-02", "2026-02-10", NGHHUUS=[102.] * 12 + [96.] * 12 + [500.] * 12,
                 NGWGPUS=[100.] * 11 + [90.] + [100.] * 24)
        self.build()
        perms = Permissions(series_terms(), frozenset(off))
        return outlook_changes(self.db, self.out / "cards.json", previous, perms)

    def test_an_edition_the_last_briefing_lacked_brings_its_changes_with_checked_cells_and_worked_out_moves(self):
        changes, figures, left, newest = self.changes({"newest_edition": "2026-01"})
        self.assertEqual(newest, "2026-02")
        self.assertEqual([(c["id"], c["series_id"], c["year"]) for c in changes],
                         [("outlook-NGWGPUS-2026-2026-01-2026-02", "NGWGPUS", "2026"),
                          ("outlook-NGHHUUS-2027-2026-01-2026-02", "NGHHUUS", "2027")])
        self.assertEqual(left, [])
        by_id = {f["id"]: f for f in figures}
        storage = [by_id[key] for key in changes[0]["figures"]]
        self.assertEqual([(f["type"], f["value"], f["unit"]) for f in storage],
                         [("computed", -10, "billion cubic feet"), ("computed", -10, "%"),
                          ("outlook_cell", 100., "billion cubic feet"), ("outlook_cell", 90., "billion cubic feet")])
        cell = storage[3]
        self.assertEqual((cell["id"], cell["edition"], cell["target_period"], cell["kind"]),
                         ("outlook-cell-NGWGPUS-2026-02-2026-12", "2026-02", "2026-12", "forecast"))
        # The cells are the outlook's own checked figures, which an investigation reads unchanged.
        self.assertEqual(as_figures([{k: v for k, v in cell.items() if k not in ("id", "type", "new")}])[0].cell,
                         cell["cell"])

    def test_an_edition_already_briefed_brings_nothing(self):
        self.assertEqual(self.changes({"newest_edition": "2026-02"})[:3], ([], [], []))

    def test_a_briefing_that_saw_no_edition_does_not_make_every_later_card_new(self):
        changes, *_ = self.changes({"newest_edition": None})
        self.assertEqual(changes, [])  # no card was new the night it was first served here

    def test_a_switched_off_outlook_series_is_left_out_with_its_figures(self):
        changes, figures, left, _ = self.changes({"newest_edition": "2026-01"}, "NGHHUUS")
        self.assertEqual([c["series_id"] for c in changes], ["NGWGPUS"])
        self.assertNotIn("NGHHUUS", json.dumps(figures))
        self.assertEqual([(e["series_id"], e["rule"]) for e in left], [("NGHHUUS", "switched_off")])
        self.assertNotIn("headline", left[0])


class PublishingSettingTest(unittest.TestCase):
    def test_publishing_is_off_unless_the_setting_says_on(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertFalse(publishing.is_on(root))  # missing
        path = root / publishing.SETTING
        for unreadable in ("{not json", '{"on": "yes"}', '{"on": 1}', "[]", '"on"'):
            path.write_text(unreadable)
            self.assertFalse(publishing.is_on(root), unreadable)
        path.write_bytes(b"\xff\xfe")
        self.assertFalse(publishing.is_on(root))
        for looser in ('{"on": true, "by": "someone"}', '{"on": 1}'):
            path.write_text(looser)
            self.assertFalse(publishing.is_on(root), looser)
        path.write_text('{"on": true}')
        self.assertTrue(publishing.is_on(root))


if __name__ == "__main__":
    unittest.main()
